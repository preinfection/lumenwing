//! Client for `launcher/backend/stdio.mjs` (see launcher/backend/PROTOCOL.md).
//!
//! One hidden Node child per launcher. Requests and replies are UTF-8 JSON, one
//! object per line, matched by integer id. Events arrive interleaved. Closing
//! stdin detaches the backend and leaves any Xcode session running.

use std::{
    collections::{HashMap, VecDeque},
    io::{BufRead, BufReader, Write},
    path::{Path, PathBuf},
    process::{Child, ChildStdin, Command, Stdio},
    sync::{
        Arc, Mutex,
        atomic::{AtomicI64, Ordering},
    },
};

use anyhow::{Context as _, Result, anyhow};
use futures::channel::{mpsc, oneshot};
use serde_json::{Value, json};

pub enum Msg {
    Event(String, Value),
    /// The backend process ended; the text is the end of its stderr.
    Exited(String),
}

type Reply = Result<Value, String>;

pub struct Backend {
    stdin: Mutex<Option<ChildStdin>>,
    next: AtomicI64,
    pending: Arc<Mutex<HashMap<i64, oneshot::Sender<Reply>>>>,
    child: Mutex<Child>,
}

/// Finds stdio.mjs: LUMENWING_BACKEND, then `launcher/backend/stdio.mjs` or
/// `backend/stdio.mjs` next to the executable or any folder above it, then the
/// same search from the working directory.
pub fn find_script() -> Option<PathBuf> {
    if let Ok(p) = std::env::var("LUMENWING_BACKEND") {
        let p = PathBuf::from(p);
        if p.is_file() {
            return Some(p);
        }
    }
    let mut starts = Vec::new();
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            starts.push(dir.to_path_buf());
        }
    }
    if let Ok(cwd) = std::env::current_dir() {
        starts.push(cwd);
    }
    for start in starts {
        let mut dir: Option<&Path> = Some(&start);
        while let Some(d) = dir {
            for rel in ["launcher/backend/stdio.mjs", "backend/stdio.mjs"] {
                let p = d.join(rel);
                if p.is_file() {
                    return Some(p);
                }
            }
            dir = d.parent();
        }
    }
    None
}

impl Backend {
    pub fn start(events: mpsc::UnboundedSender<Msg>) -> Result<Arc<Self>> {
        let script = find_script().ok_or_else(|| {
            anyhow!("Lumenwing's backend (launcher/backend/stdio.mjs) was not found next to the launcher.")
        })?;
        let node = std::env::var("LUMENWING_NODE").unwrap_or_else(|_| "node".into());
        let mut cmd = Command::new(&node);
        cmd.arg(&script)
            .current_dir(script.parent().unwrap_or(Path::new(".")))
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            cmd.creation_flags(CREATE_NO_WINDOW);
        }
        let mut child = cmd
            .spawn()
            .with_context(|| format!("Node.js 22 or newer is required ({node} could not be started)."))?;
        let stdin = child.stdin.take();
        let stdout = child.stdout.take().context("backend stdout")?;
        let stderr = child.stderr.take().context("backend stderr")?;

        let pending: Arc<Mutex<HashMap<i64, oneshot::Sender<Reply>>>> = Default::default();
        let tail: Arc<Mutex<VecDeque<String>>> = Default::default();

        {
            let tail = tail.clone();
            std::thread::spawn(move || {
                for line in BufReader::new(stderr).lines().map_while(|l| l.ok()) {
                    let mut t = tail.lock().unwrap();
                    t.push_back(line);
                    if t.len() > 12 {
                        t.pop_front();
                    }
                }
            });
        }
        {
            let pending = pending.clone();
            std::thread::spawn(move || {
                for line in BufReader::new(stdout).lines().map_while(|l| l.ok()) {
                    let Ok(msg) = serde_json::from_str::<Value>(&line) else { continue };
                    if let Some(event) = msg.get("event").and_then(Value::as_str) {
                        let data = msg.get("data").cloned().unwrap_or(Value::Null);
                        if events.unbounded_send(Msg::Event(event.to_string(), data)).is_err() {
                            break;
                        }
                    } else if let Some(id) = msg.get("id").and_then(Value::as_i64) {
                        let reply = match msg.get("error") {
                            Some(e) if !e.is_null() => {
                                Err(e.as_str().map(str::to_string).unwrap_or_else(|| e.to_string()))
                            }
                            _ => Ok(msg.get("value").cloned().unwrap_or(Value::Null)),
                        };
                        if let Some(tx) = pending.lock().unwrap().remove(&id) {
                            let _ = tx.send(reply);
                        }
                    }
                }
                for (_, tx) in pending.lock().unwrap().drain() {
                    let _ = tx.send(Err("The Lumenwing backend stopped.".into()));
                }
                std::thread::sleep(std::time::Duration::from_millis(150));
                let text = tail.lock().unwrap().iter().cloned().collect::<Vec<_>>().join("\n");
                let _ = events.unbounded_send(Msg::Exited(text));
            });
        }

        Ok(Arc::new(Self {
            stdin: Mutex::new(stdin),
            next: AtomicI64::new(1),
            pending,
            child: Mutex::new(child),
        }))
    }

    pub fn call(&self, method: &str, args: Value) -> oneshot::Receiver<Reply> {
        let (tx, rx) = oneshot::channel();
        let id = self.next.fetch_add(1, Ordering::Relaxed);
        let mut req = json!({ "id": id, "method": method });
        if !args.is_null() {
            req["args"] = args;
        }
        self.pending.lock().unwrap().insert(id, tx);
        let line = format!("{req}\n");
        let ok = match self.stdin.lock().unwrap().as_mut() {
            Some(stdin) => stdin.write_all(line.as_bytes()).and_then(|_| stdin.flush()).is_ok(),
            None => false,
        };
        if !ok {
            if let Some(tx) = self.pending.lock().unwrap().remove(&id) {
                let _ = tx.send(Err("The Lumenwing backend is not running.".into()));
            }
        }
        rx
    }

    /// Closes stdin: the backend detaches and any Xcode session keeps running.
    pub fn detach(&self) {
        self.stdin.lock().unwrap().take();
    }
}

impl Drop for Backend {
    fn drop(&mut self) {
        self.detach();
        // The backend exits by itself once stdin closes; reap it if it already has.
        let _ = self.child.lock().map(|mut c| c.try_wait());
    }
}
