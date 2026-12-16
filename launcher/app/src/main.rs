//! Lumenwing: sets up, starts and manages Xcode 27.2 on Windows.
//! The UI is gpui-kit; all state comes from launcher/backend/stdio.mjs.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod backend;
mod launcher;
mod logo;
mod notices;
mod settings;
mod xcode_icon;

use gpui_kit::{
    component::{Theme, ThemeMode, TitleBar},
    *,
};

pub fn apply_theme(window: &mut Window, cx: &mut App) {
    let mode = match window.appearance() {
        WindowAppearance::Light | WindowAppearance::VibrantLight => ThemeMode::Light,
        _ => ThemeMode::Dark,
    };
    Theme::change(mode, Some(window), cx);
    // The title bar blends into the window: same colour, no divider.
    let theme = Theme::global_mut(cx);
    if mode == ThemeMode::Dark {
        // preinfection desk's "warm" theme ([data-theme=warm] in its app.css):
        // main #151413, side #1b1a19, card #1e1d1c, hover #232220,
        // raised #2a2826, lines #282624 / #383532; accent #fafafa.
        let c = |hex: u32| -> Hsla { rgb(hex).into() };
        theme.background = c(0x151413);
        theme.sidebar = c(0x1b1a19);
        theme.sidebar_border = c(0x282624);
        theme.popover = c(0x1b1a19);
        theme.border = c(0x282624);
        theme.input = c(0x383532);
        theme.list_hover = c(0x232220);
        theme.list_active = c(0x2a2826);
        theme.secondary = c(0x2a2826);
        theme.secondary_hover = c(0x383532);
        theme.muted = c(0x1e1d1c);
        theme.muted_foreground = c(0xa3a3a3);
        theme.foreground = c(0xfafafa);
        theme.primary = c(0xfafafa);
        theme.primary_foreground = c(0x151413);
        theme.scrollbar_thumb = c(0x383532);
    }
    theme.font_family = "Geist".into();
    theme.title_bar = theme.background;
    theme.title_bar_border = gpui_kit::transparent_black();
}

/// Keeps one launcher per user: the backend allows a single controlling client.
fn single_instance() -> Option<std::fs::File> {
    let dir = std::path::PathBuf::from(std::env::var_os("LOCALAPPDATA")?)
        .join("Lumenwing")
        .join("launcher-ui");
    std::fs::create_dir_all(&dir).ok()?;
    let mut options = std::fs::OpenOptions::new();
    options.create(true).truncate(false).write(true);
    #[cfg(windows)]
    {
        use std::os::windows::fs::OpenOptionsExt;
        options.share_mode(0);
    }
    options.open(dir.join("instance.lock")).ok()
}

fn main() {
    let Some(_lock) = single_instance() else {
        eprintln!("Lumenwing is already open.");
        return;
    };
    gpui_kit::application().with_assets(logo::Assets).run(|cx| {
        gpui_kit::init(cx);
        notices::init(cx);
        // Geist for the UI, Geist Mono for numbers.
        cx.text_system()
            .add_fonts(vec![
                std::borrow::Cow::Borrowed(include_bytes!("../assets/fonts/Geist-Regular.ttf").as_slice()),
                std::borrow::Cow::Borrowed(include_bytes!("../assets/fonts/Geist-Medium.ttf").as_slice()),
                std::borrow::Cow::Borrowed(include_bytes!("../assets/fonts/Geist-SemiBold.ttf").as_slice()),
                std::borrow::Cow::Borrowed(include_bytes!("../assets/fonts/GeistMono-Medium.ttf").as_slice()),
            ])
            .ok();
        cx.on_window_closed(|cx, _| {
            if cx.windows().is_empty() {
                cx.quit();
            }
        })
        .detach();
        // Development aid: LUMENWING_UI_SIZE=1600x900 opens the window at that size.
        let (w, h) = std::env::var("LUMENWING_UI_SIZE")
            .ok()
            .and_then(|v| {
                v.split_once('x')
                    .and_then(|(w, h)| Some((w.parse().ok()?, h.parse().ok()?)))
            })
            .unwrap_or_else(|| {
                let Some(display) = cx.primary_display() else {
                    return (1080., 680.);
                };
                let area = display.visible_bounds().size;
                (
                    (area.width.as_f32() - 48.).clamp(640., 1240.),
                    (area.height.as_f32() - 56.).clamp(480., 780.),
                )
            });
        let bounds = Bounds::centered(None, size(px(w), px(h)), cx);
        let options = WindowOptions {
            window_bounds: Some(WindowBounds::Windowed(bounds)),
            window_min_size: Some(size(px(640.), px(480.))),
            titlebar: Some(TitlebarOptions {
                title: Some("Lumenwing".into()),
                ..TitleBar::title_bar_options()
            }),
            ..TitleBar::window_options()
        };
        gpui_kit::open_window(options, cx, |window, cx| {
            apply_theme(window, cx);
            cx.new(|cx| launcher::Launcher::new(window, cx))
        })
        .detach_and_log_err(cx);
    });
}
