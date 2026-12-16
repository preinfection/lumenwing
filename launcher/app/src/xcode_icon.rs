//! Reads the Xcode icon from the user's own Xcode.app at run time.
//! Apple's artwork is never stored in this repository: the PNG inside
//! Xcode.icns is copied to a local cache under %LOCALAPPDATA%.

use std::path::{Path, PathBuf};

const DEFAULT_XCODE: &str = r"\\wsl.localhost\Ubuntu-24.04\root\macrun-apps\Xcode27_2";

fn cache_path() -> Option<PathBuf> {
    let base = std::env::var_os("LOCALAPPDATA")?;
    Some(PathBuf::from(base).join("Lumenwing").join("launcher-ui").join("xcode-icon.png"))
}

/// Cached icon, if one was extracted before.
pub fn cached() -> Option<PathBuf> {
    cache_path().filter(|p| p.is_file())
}

/// Largest PNG image inside an .icns file.
fn largest_png(icns: &[u8]) -> Option<&[u8]> {
    if icns.len() < 8 || &icns[..4] != b"icns" {
        return None;
    }
    let mut best: Option<&[u8]> = None;
    let mut at = 8;
    while at + 8 <= icns.len() {
        let len = u32::from_be_bytes(icns[at + 4..at + 8].try_into().ok()?) as usize;
        if len < 8 || at + len > icns.len() {
            break;
        }
        let data = &icns[at + 8..at + len];
        if data.starts_with(b"\x89PNG\r\n\x1a\n") && best.is_none_or(|b| data.len() > b.len()) {
            best = Some(data);
        }
        at += len;
    }
    best
}

/// Files under /root in WSL are not readable through \\wsl.localhost for a normal
/// Windows user, so read them the way the backend does: `wsl.exe -u root`.
fn read_as_wsl_root(path: &Path) -> Option<Vec<u8>> {
    let text = path.to_string_lossy().replace('/', "\\");
    let lower = text.to_lowercase();
    let rest = ["\\\\wsl.localhost\\", "\\\\wsl$\\"]
        .iter()
        .find_map(|p| lower.starts_with(p).then(|| &text[p.len()..]))?;
    let (distro, linux) = rest.split_once('\\')?;
    let linux = format!("/{}", linux.replace('\\', "/"));
    let mut cmd = std::process::Command::new("wsl.exe");
    cmd.args(["-d", distro, "-u", "root", "--exec", "cat", "--", &linux]);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }
    let out = cmd.stderr(std::process::Stdio::null()).output().ok()?;
    (out.status.success() && !out.stdout.is_empty()).then_some(out.stdout)
}

/// Extracts the icon from `<xcode folder>\Xcode.app\Contents\Resources\Xcode.icns`.
/// `xcode_folder` is settings.paths.xcode from the backend, when known.
pub fn extract(xcode_folder: Option<&str>) -> Option<PathBuf> {
    let folder = xcode_folder.filter(|s| !s.is_empty()).unwrap_or(DEFAULT_XCODE);
    let icns = Path::new(folder).join(r"Xcode.app\Contents\Resources\Xcode.icns");
    let bytes = std::fs::read(&icns).ok().or_else(|| read_as_wsl_root(&icns))?;
    let png = largest_png(&bytes)?;
    let out = cache_path()?;
    std::fs::create_dir_all(out.parent()?).ok()?;
    let tmp = out.with_extension("tmp");
    std::fs::write(&tmp, png).ok()?;
    std::fs::rename(&tmp, &out).ok()?;
    Some(out)
}
