//! The launcher window: Xcode at the top, one primary action, recent projects.
//! Every value shown comes from the backend's `state`, `stats`, `log` and
//! `toast` messages (launcher/backend/PROTOCOL.md).

use std::{
    collections::{HashSet, VecDeque},
    path::PathBuf,
    sync::Arc,
    time::{SystemTime, UNIX_EPOCH},
};

use futures::{StreamExt as _, channel::mpsc};
use gpui_kit::prelude::FluentBuilder as _;
use gpui_kit::{
    component::{
        ActiveTheme as _, Icon, IconName, Sizable as _, StyledExt as _, WindowExt as _,
        button::{Button, ButtonVariant, ButtonVariants as _},
        h_flex,
        progress::Progress,
        spinner::Spinner,
        tooltip::Tooltip,
        v_flex,
    },
    *,
};
use serde_json::{Value, json};

use crate::{
    backend::{Backend, Msg},
    logo,
    notices::{self, Kind as Notice},
    settings::SettingsView,
    xcode_icon,
};

#[path = "log_view.rs"]
mod log_view;
mod wide;
use log_view::LogPanel;

pub struct Launcher {
    backend: Option<Arc<Backend>>,
    connection: u64,
    pub state: Value,
    pub stats: Value,
    log: LogPanel,
    icon: Option<PathBuf>,
    icon_checked: bool,
    failure: Option<String>,
    busy: HashSet<&'static str>,
    settings: Option<Entity<SettingsView>>,
    preferences: bool,
    request_error: Option<(&'static str, String)>,
    _appearance: Option<Subscription>,
    /// Development aid: LUMENWING_UI_OPEN=settings|log opens that view once state arrives.
    open_on_start: Option<String>,
    started: std::time::Instant,
    splash_out: Option<std::time::Instant>,
    splash_done: bool,
    hover: Option<usize>,
    hl_from: f32,
    hl_to: f32,
    hl_gen: u64,
    pill_hover: Option<&'static str>,
    page: wide::Page,
    nav_from: f32,
    nav_to: f32,
    nav_gen: u64,
    filter: usize,
    seg_from: f32,
    seg_to: f32,
    seg_gen: u64,
    nav_w_from: f32,
    nav_w_to: f32,
    recent_open: bool,
}

pub(crate) fn page_motion() -> Animation {
    Animation::new(std::time::Duration::from_millis(185)).with_easing(ease_out_quint())
}
pub(crate) fn page_reveal(d: Div, t: f32) -> Div {
    d.opacity(0.35 + 0.65 * t).top(px(5. * (1. - t)))
}

pub fn now_ms() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as f64)
        .unwrap_or(0.)
}

pub fn ago(ms: f64) -> String {
    let s = ((now_ms() - ms) / 1000.).max(0.);
    match s {
        s if s < 60. => "now".into(),
        s if s < 3600. => format!("{} min ago", (s / 60.) as u64),
        s if s < 86400. => format!("{} h ago", (s / 3600.) as u64),
        s => format!("{} d ago", (s / 86400.) as u64),
    }
}

fn duration(ms: f64) -> String {
    let m = (ms / 60000.).max(0.) as u64;
    if m < 1 {
        "under a minute".into()
    } else if m < 60 {
        format!("{m} min")
    } else {
        format!("{} h {} min", m / 60, m % 60)
    }
}

pub fn bytes(n: f64) -> String {
    if n >= 1024f64.powi(3) {
        format!("{:.1} GB", n / 1024f64.powi(3))
    } else {
        format!("{:.0} MB", n / 1024f64.powi(2))
    }
}

/// Shortens a Windows path for display: `C:\Users\me\x` → `~\x`.
pub fn short_path(p: &str) -> String {
    if let Some(home) = std::env::var_os("USERPROFILE") {
        let home = home.to_string_lossy().to_string();
        if !home.is_empty() && p.to_lowercase().starts_with(&home.to_lowercase()) {
            return format!("~{}", &p[home.len()..]);
        }
    }
    p.to_string()
}

fn phase_label(id: &str) -> &'static str {
    match id {
        "host" => "Starting the viewer",
        "kernel" => "Booting the kernel",
        "cache" => "Loading the shared cache",
        "frameworks" => "Loading frameworks",
        "appkit" => "Starting AppKit",
        "window" => "Opening the window",
        _ => "Starting",
    }
}

fn step_label(id: &str) -> &'static str {
    match id {
        "wsl" => "Ubuntu 24.04 on WSL",
        "emulator" => "Emulator",
        "presenter" => "Windows viewer",
        "xcode" => "Xcode 27.2",
        "system" => "macOS 27.2 system files",
        "license" => "Xcode licence",
        _ => "Component",
    }
}

fn issue_hint(raw: &str) -> String {
    let lower = raw.to_lowercase();
    if lower.contains("windows viewer exited") {
        return "Xcode may still be running. Export your saved changes before quitting the session.".into();
    }
    if lower.contains("windows bridge") || lower.contains("viewer dll") {
        "Check the viewer folder in Settings › Storage, then run Set Up again.".into()
    } else if lower.contains("build_task_link_native") {
        "Choose Set Up to build the two missing Ubuntu helpers.".into()
    } else if lower.contains("stdio.mjs") {
        "Extract the whole launcher ZIP. Keep Lumenwing.exe beside the launcher folder.".into()
    } else if lower.contains("node.js") {
        "Install Node.js 22 or later, then reopen Lumenwing.".into()
    } else if lower.contains("ubuntu-24.04") && lower.contains("wsl") {
        "Check that Ubuntu 24.04 is installed and starts in WSL 2, then retry setup.".into()
    } else if raw.trim().is_empty() {
        "Check the log for more information.".into()
    } else {
        let first = raw.trim().lines().next().unwrap_or("").trim();
        if first.chars().count() > 135 {
            format!("{}…", first.chars().take(132).collect::<String>())
        } else {
            first.to_string()
        }
    }
}

impl Launcher {
    pub fn new(window: &mut Window, cx: &mut Context<Self>) -> Self {
        let appearance = cx.observe_window_appearance(window, |_, window, cx| {
            crate::apply_theme(window, cx);
        });
        let mut this = Self {
            backend: None,
            connection: 0,
            state: Value::Null,
            stats: Value::Null,
            log: LogPanel::default(),
            icon: xcode_icon::cached(),
            icon_checked: false,
            failure: None,
            busy: HashSet::new(),
            settings: None,
            preferences: false,
            request_error: None,
            _appearance: Some(appearance),
            open_on_start: std::env::var("LUMENWING_UI_OPEN").ok(),
            started: std::time::Instant::now(),
            splash_out: None,
            splash_done: false,
            hover: None,
            hl_from: 0.,
            hl_to: 0.,
            hl_gen: 0,
            pill_hover: None,
            page: wide::Page::Overview,
            nav_from: 0.,
            nav_to: 0.,
            nav_gen: 0,
            filter: 0,
            seg_from: 0.,
            seg_to: 0.,
            seg_gen: 0,
            nav_w_from: 0.,
            nav_w_to: 0.,
            recent_open: true,
        };
        this.connect(window, cx);
        this
    }

    fn connect(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        self.request_error = None;
        self.log.note("info", "Checking installation");
        self.connection += 1;
        let generation = self.connection;
        self.busy.clear();
        self.state = Value::Null;
        let (tx, mut rx) = mpsc::unbounded();
        match Backend::start(tx) {
            Ok(backend) => {
                self.backend = Some(backend);
                self.failure = None;
            }
            Err(e) => {
                self.log.note("error", format!("{e:#}"));
                self.failure = Some(format!("{e:#}"));
                return;
            }
        }
        cx.spawn_in(window, async move |this, cx| {
            while let Some(msg) = rx.next().await {
                if this
                    .update_in(cx, |this, window, cx| {
                        if generation == this.connection {
                            this.on_msg(msg, window, cx);
                        }
                    })
                    .is_err()
                {
                    break;
                }
            }
        })
        .detach();
        self.call("state", Value::Null, window, cx, |this, v, _, cx| {
            if v.get("setup").is_none() {
                this.log.note("error", "Invalid status response");
                this.failure =
                    Some("The launcher received an invalid status response. Check the backend version.".into());
                this.backend = None;
                cx.notify();
                return;
            }
            this.set_state(v, cx);
        });
        cx.spawn(async move |this,cx| {
            cx.background_executor().timer(std::time::Duration::from_secs(90)).await;
            let _=this.update(cx,|this,cx| {
                if generation==this.connection && this.state.is_null() && this.failure.is_none() {
                    this.log.note("error", "Startup checks timed out");
                    this.connection+=1;
                    this.backend=None;
                    this.failure=Some("Ubuntu and Xcode checks took longer than 90 seconds. Check that Ubuntu starts in WSL 2, then try again.".into());
                    cx.notify();
                }
            });
        }).detach();
    }

    fn set_state(&mut self, v: Value, cx: &mut Context<Self>) {
        if !v.is_object() {
            return;
        }
        if self.icon.is_none() && v["version"]["build"].is_string() && !self.state["version"]["build"].is_string() {
            self.icon_checked = false;
        }
        if (v["setup"]["running"] == true && self.state["setup"]["running"] != true)
            || (v["xcode"]["status"] == "starting" && self.status() != "starting")
        {
            self.request_error = None;
        }
        self.log.record_changes(&self.state, &v);
        self.state = v;
        if !matches!(self.status(), "running" | "starting") {
            self.stats = Value::Null;
        }
        if !self.icon_checked {
            self.icon_checked = true;
            let folder = self.str_at("/settings/paths/xcode").to_string();
            let task = cx.background_spawn(async move { xcode_icon::extract(Some(&folder)) });
            cx.spawn(async move |this, cx| {
                if let Some(path) = task.await {
                    let _ = this.update(cx, |this, cx| {
                        this.icon = Some(path);
                        cx.notify();
                    });
                }
            })
            .detach();
        }
        cx.notify();
    }

    fn on_msg(&mut self, msg: Msg, window: &mut Window, cx: &mut Context<Self>) {
        match msg {
            Msg::Event(name, data) => match name.as_str() {
                "state" => self.set_state(data, cx),
                "stats" => {
                    self.stats = data;
                    cx.notify();
                }
                "log" => {
                    self.log.ingest(&data);
                    cx.notify();
                }
                "toast" => {
                    let text = data.get("text").and_then(Value::as_str).unwrap_or("").to_string();
                    if !text.is_empty() {
                        self.log.note(data["kind"].as_str().unwrap_or("info"), &text);
                        let note = match data.get("kind").and_then(Value::as_str).unwrap_or("info") {
                            "error" => {
                                if self.preferences {
                                    Self::show_issue("Action failed", &text, window, cx);
                                }
                                if text != self.str_at("/xcode/error") {
                                    self.request_error = Some(("Action failed", text));
                                }
                                cx.notify();
                                return;
                            }
                            "warn" | "warning" => Notice::Warning,
                            "success" | "ok" => Notice::Success,
                            _ => Notice::Info,
                        };
                        notices::show(note, text, cx);
                    }
                }
                _ => {}
            },
            Msg::Exited(tail) => {
                self.preferences = false;
                self.backend = None;
                self.log.note("error", "Backend disconnected");
                self.failure = Some(if tail.trim().is_empty() {
                    "The Lumenwing backend stopped. Try reconnecting.".into()
                } else {
                    format!("The Lumenwing backend stopped.\n{}", tail.trim())
                });
                cx.notify();
            }
        }
    }

    /// Sends one request; `done` runs with the reply value, errors stay visible.
    pub fn call(
        &mut self,
        method: &'static str,
        args: Value,
        window: &mut Window,
        cx: &mut Context<Self>,
        done: impl FnOnce(&mut Self, Value, &mut Window, &mut Context<Self>) + 'static,
    ) {
        let Some(backend) = self.backend.clone() else {
            notices::show(Notice::Error, "The Lumenwing backend is not running.", cx);
            return;
        };
        if method != "runs.log" {
            self.request_error = None;
        }
        let generation = self.connection;
        let rx = backend.call(method, args);
        self.busy.insert(method);
        cx.notify();
        cx.spawn_in(window, async move |this, cx| {
            let reply = rx
                .await
                .unwrap_or_else(|_| Err("The Lumenwing backend did not reply.".into()));
            let _ = this.update_in(cx, |this, window, cx| {
                if generation != this.connection {
                    return;
                }
                this.busy.remove(method);
                match reply {
                    Ok(v) => done(this, v, window, cx),
                    Err(e) => {
                        let title = match method {
                            "state" => {
                                this.backend = None;
                                this.failure = Some(e.clone());
                                "Could not connect"
                            }
                            "settings.set" => "Could not save settings",
                            "projects.add" | "xcode.open" => "Could not open the project",
                            "setup.xip" => "Could not import Xcode",
                            "xcode.launch" => "Could not start Xcode",
                            "runs.log" => "Could not read the session log",
                            "storage.refresh" => "Storage check failed",
                            "xcode.verify" => "Installation check failed",
                            _ => "Action failed",
                        };
                        this.log.note("error", format!("{title} · {e}"));
                        this.request_error = Some((title, e.clone()));
                        if matches!(method, "settings.set" | "storage.refresh" | "xcode.verify" | "runs.log") {
                            Self::show_issue(title, &e, window, cx);
                        }
                    }
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub fn act(&mut self, method: &'static str, args: Value, window: &mut Window, cx: &mut Context<Self>) {
        self.call(method, args, window, cx, |_, _, _, _| {});
    }

    pub fn is_busy(&self, method: &str) -> bool {
        self.busy.contains(method)
    }

    pub fn str_at(&self, ptr: &str) -> &str {
        self.state.pointer(ptr).and_then(Value::as_str).unwrap_or("")
    }

    pub fn status(&self) -> &str {
        self.str_at("/xcode/status")
    }

    pub fn session_active(&self) -> bool {
        matches!(self.status(), "starting" | "running" | "stopping")
            || self
                .state
                .pointer("/setup/running")
                .and_then(Value::as_bool)
                .unwrap_or(false)
    }

    fn ready(&self) -> bool {
        self.state.get("ready").and_then(Value::as_bool).unwrap_or(false)
    }

    fn can_open_project(&mut self, cx: &mut Context<Self>) -> bool {
        if self.ready() || matches!(self.status(), "running" | "starting" | "stopping") {
            return true;
        }
        self.preferences = false;
        self.page = wide::Page::Overview;
        self.request_error = Some((
            "Finish setup before opening a project",
            "Complete the setup steps below, then open your project.".into(),
        ));
        cx.notify();
        false
    }

    fn pick_project(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        if !self.can_open_project(cx) {
            return;
        }
        let rx = cx.prompt_for_paths(PathPromptOptions {
            files: false,
            directories: true,
            multiple: false,
            prompt: Some("Open".into()),
        });
        cx.spawn_in(window, async move |this, cx| {
            if let Ok(Ok(Some(paths))) = rx.await
                && let Some(p) = paths.into_iter().next()
            {
                let _ = this.update_in(cx, |this, window, cx| {
                    this.open_project(p.to_string_lossy().to_string(), window, cx)
                });
            }
        })
        .detach();
    }

    fn open_project(&mut self, path: String, window: &mut Window, cx: &mut Context<Self>) {
        if !self.can_open_project(cx) {
            return;
        }
        self.preferences = false;
        if matches!(self.status(), "starting" | "running" | "stopping") {
            // xcode.open shows Xcode when this project is the open one; otherwise the backend explains.
            self.act("xcode.open", json!({ "project": path }), window, cx);
            return;
        }
        self.call(
            "projects.add",
            json!({ "path": path }),
            window,
            cx,
            move |this, item, window, cx| {
                let project = item
                    .get("path")
                    .and_then(Value::as_str)
                    .map(str::to_string)
                    .unwrap_or(path);
                this.act("xcode.launch", json!({ "project": project }), window, cx);
            },
        );
    }

    fn pick_xip(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        let rx = cx.prompt_for_paths(PathPromptOptions {
            files: true,
            directories: false,
            multiple: false,
            prompt: Some("Choose Xcode_27.2.xip".into()),
        });
        cx.spawn_in(window, async move |this, cx| {
            if let Ok(Ok(Some(paths))) = rx.await
                && let Some(p) = paths.into_iter().next()
            {
                let _ = this.update_in(cx, |this, window, cx| {
                    this.act("setup.xip", json!({ "path": p.to_string_lossy() }), window, cx)
                });
            }
        })
        .detach();
    }

    fn review_license(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        self.call("license.text", Value::Null, window, cx, |_, text, window, cx| {
            let text: SharedString = text.as_str().unwrap_or("").to_string().into();
            let view = cx.entity();
            window.open_dialog(cx, move |dialog, _, cx| {
                let view = view.clone();
                let muted = cx.theme().muted_foreground;
                dialog
                    .title("Xcode and Apple SDKs Agreement")
                    .w(px(640.))
                    .child(
                        div()
                            .id("license-text")
                            .max_h(px(380.))
                            .overflow_y_scroll()
                            .text_size(px(14.))
                            .text_color(muted)
                            .child(text.clone()),
                    )
                    .footer(
                        h_flex()
                            .w_full()
                            .justify_end()
                            .gap_2()
                            .child(
                                Button::new("license-decline")
                                    .outline()
                                    .label("Decline")
                                    .w(px(108.))
                                    .on_click(|_, window, cx| window.close_dialog(cx)),
                            )
                            .child(
                                Button::new("license-accept")
                                    .primary()
                                    .label("Agree")
                                    .w(px(108.))
                                    .on_click(move |_, window, cx| {
                                        view.update(cx, |this, cx| this.act("license.accept", Value::Null, window, cx));
                                        window.close_dialog(cx);
                                    }),
                            ),
                    )
            });
        });
    }

    fn confirm_stop(&mut self, kill: bool, window: &mut Window, cx: &mut Context<Self>) {
        let view = cx.entity();
        window.open_alert_dialog(cx, move |alert, _, _| {
            let view = view.clone();
            alert
                .title(if kill { "Force quit Xcode?" } else { "Quit Xcode?" })
                .description("Save your work in Xcode first. Unsaved changes will be lost.")
                .show_cancel(true)
                .ok_text(if kill { "Force Quit" } else { "Quit" })
                .ok_variant(ButtonVariant::Danger)
                .on_ok(move |_, window, cx| {
                    view.update(cx, |this, cx| {
                        this.act(if kill { "xcode.kill" } else { "xcode.stop" }, Value::Null, window, cx)
                    });
                    true
                })
        });
    }

    fn open_settings(&mut self, _window: &mut Window, cx: &mut Context<Self>) {
        let me = cx.entity();
        self.settings
            .get_or_insert_with(|| cx.new(|cx| SettingsView::new(me, cx)));
        self.preferences = !self.preferences;
        cx.notify();
    }

    pub fn disconnected(&self) -> bool {
        self.failure.is_some() || self.backend.is_none()
    }

    pub fn show_issue(title: &str, detail: &str, window: &mut Window, cx: &mut App) {
        let title = title.to_owned();
        let detail = detail.to_owned();
        let height = (window.viewport_size().height.as_f32() - 220.).clamp(120., 360.);
        window.open_dialog(cx, move |dialog, _, _| {
            let raw = detail.clone();
            dialog
                .title(title.clone())
                .w(px(550.))
                .child(
                    div()
                        .id("issue-details")
                        .max_h(px(height))
                        .overflow_y_scroll()
                        .text_size(px(15.))
                        .line_height(px(23.))
                        .child(detail.clone()),
                )
                .footer(
                    h_flex()
                        .w_full()
                        .justify_end()
                        .gap_3()
                        .child(
                            Button::new("copy-error")
                                .outline()
                                .label("Copy details")
                                .on_click(move |_, _, c| {
                                    c.write_to_clipboard(ClipboardItem::new_string(raw.clone()));
                                    notices::show(Notice::Success, "Details copied.", c);
                                }),
                        )
                        .child(
                            Button::new("done-error")
                                .primary()
                                .label("Done")
                                .on_click(|_, w, c| w.close_dialog(c)),
                        ),
                )
        });
    }

    fn problem(&self) -> Option<(String, String)> {
        if let Some(why) = &self.failure {
            return Some(("Launcher disconnected".into(), why.clone()));
        }
        if let Some((title, why)) = &self.request_error {
            return Some((title.to_string(), why.clone()));
        }
        if self.status() == "crashed" || !self.str_at("/xcode/error").is_empty() {
            let text = self.str_at("/xcode/error");
            return Some((
                if self.status() == "crashed" {
                    "Xcode stopped unexpectedly"
                } else {
                    "Xcode needs attention"
                }
                .into(),
                if text.is_empty() {
                    "Open the session log for details.".into()
                } else {
                    text.to_string()
                },
            ));
        }
        if !self.ready() && self.state["setup"]["running"] != true {
            let step = self
                .state
                .pointer("/setup/steps")?
                .as_array()?
                .iter()
                .find(|s| s["status"] == "failed" || s["status"] == "blocked")?;
            if step["status"] == "blocked" {
                return Some(("More space needed".into(), step["error"].as_str()?.to_owned()));
            }
            return Some((
                format!("{} needs attention", step_label(step["id"].as_str().unwrap_or(""))),
                step["error"]
                    .as_str()
                    .unwrap_or("Run Set Up to check this component.")
                    .to_owned(),
            ));
        }
        None
    }

    fn message(&self, cx: &mut Context<Self>) -> Option<Div> {
        let (title, why) = self.problem()?;
        let space = title == "More space needed";
        let hint = if space { why.clone() } else { issue_hint(&why) };
        let copy = title.clone();
        Some(
            h_flex()
                .flex_none()
                .w_full()
                .rounded(px(10.))
                .border_1()
                .border_color(rgb(0x663c34))
                .bg(rgb(0x32211f))
                .px(px(18.))
                .py(px(14.))
                .gap(px(14.))
                .child(
                    svg()
                        .path("icons/circle-alert.svg")
                        .size(px(20.))
                        .flex_none()
                        .text_color(rgb(0xffa995)),
                )
                .child(
                    v_flex()
                        .flex_1()
                        .min_w_0()
                        .gap(px(4.))
                        .child(
                            div()
                                .text_color(rgb(0xffb6a6))
                                .text_size(px(16.))
                                .font_weight(FontWeight::SEMIBOLD)
                                .child(title),
                        )
                        .child(
                            div()
                                .text_color(rgb(0xf3dcd6))
                                .text_size(px(14.))
                                .line_height(px(20.))
                                .child(hint),
                        ),
                )
                .when(!space, |d| {
                    d.child(
                        Button::new("see-error")
                            .outline()
                            .label("Details")
                            .on_click(move |_, w, c| Self::show_issue(&copy, &why, w, c)),
                    )
                })
                .when(self.request_error.is_some() && self.failure.is_none(), |d| {
                    d.child(
                        Button::new("dismiss-request")
                            .ghost()
                            .small()
                            .icon(IconName::Close)
                            .tooltip("Dismiss")
                            .on_click(cx.listener(|this, _, _, cx| {
                                this.request_error = None;
                                cx.notify();
                            })),
                    )
                }),
        )
    }

    fn status_line(&self, cx: &App) -> (String, Hsla) {
        let muted = cx.theme().muted_foreground;
        let danger = cx.theme().danger;
        if self.failure.is_some() {
            return ("Disconnected".into(), danger);
        }
        if self.state.is_null() {
            return ("Checking Ubuntu and Xcode…".into(), muted);
        }
        if !self.str_at("/xcode/error").is_empty() && self.status() != "crashed" {
            return ("Session error".into(), danger);
        }
        if !self.ready() {
            let running = self
                .state
                .pointer("/setup/running")
                .and_then(Value::as_bool)
                .unwrap_or(false);
            let label = if running {
                "Setting up…"
            } else {
                match self.state["setup"]["steps"]
                    .as_array()
                    .and_then(|a| a.iter().find(|s| s["status"] != "done"))
                {
                    Some(s) if s["status"] == "blocked" => "Waiting for disk space",
                    Some(s) if s["id"] == "xcode" && s["status"] == "needs" => "Choose the Xcode archive",
                    _ => "Setup required",
                }
            };
            return (label.into(), muted);
        }
        let project = self.str_at("/xcode/project");
        let with_project = |s: &str| {
            if project.is_empty() {
                s.to_string()
            } else {
                format!("{s} · {project}")
            }
        };
        match self.status() {
            "starting" => {
                let phase = phase_label(self.str_at("/xcode/phase"));
                (with_project(phase), muted)
            }
            "running" => {
                let mut parts = vec![with_project("Running")];
                if let Some(started) = self.state.pointer("/xcode/started").and_then(Value::as_f64) {
                    parts.push(duration(now_ms() - started));
                }
                if let Some(cpu) = self.stats.get("cpu").and_then(Value::as_f64) {
                    parts.push(format!("{cpu:.0}% CPU"));
                }
                if let Some(mem) = self.stats.get("memory").and_then(Value::as_f64) {
                    parts.push(bytes(mem));
                }
                if let Some(fps) = self.stats.get("fps").and_then(Value::as_f64) {
                    parts.push(format!("{fps:.0} fps"));
                }
                (parts.join(" · "), muted)
            }
            "stopping" => ("Quitting…".into(), muted),
            "crashed" => ("Xcode stopped".into(), danger),
            _ => {
                let last = self.state.pointer("/runs/0/ended").and_then(Value::as_f64);
                (
                    last.map(|t| format!("Last opened {}", ago(t)))
                        .unwrap_or_else(|| "Ready".into()),
                    muted,
                )
            }
        }
    }

    fn shimmering(&self) -> bool {
        self.failure.is_none()
            && (self.state.is_null()
                || self
                    .state
                    .pointer("/setup/running")
                    .and_then(Value::as_bool)
                    .unwrap_or(false)
                || matches!(self.status(), "starting" | "stopping"))
    }

    fn actions(&self, cx: &mut Context<Self>) -> impl IntoElement {
        let row = h_flex().gap_3().justify_center();
        let hov = self.pill_hover;
        let p =
            |id: &'static str, label: &'static str, enabled: bool| pill(id, label, true, enabled, hov == Some(id), cx);
        let s = |id: &'static str, label: &'static str| pill(id, label, false, true, hov == Some(id), cx);
        if self.failure.is_some() {
            return row.child(
                p("retry", "Try Again", true).on_click(cx.listener(|this, _, window, cx| {
                    this.connect(window, cx);
                    cx.notify();
                })),
            );
        }
        if self.state.is_null() {
            return row.child(p("connecting", "Checking…", false));
        }
        if !self.ready() {
            let running = self
                .state
                .pointer("/setup/running")
                .and_then(Value::as_bool)
                .unwrap_or(false);
            if running {
                return row
                    .child(p("setup-running", "Setting Up", false))
                    .child(s("setup-cancel", "Cancel").on_click(
                        cx.listener(|this, _, window, cx| this.act("setup.cancel", Value::Null, window, cx)),
                    ));
            }
            let steps = self
                .state
                .pointer("/setup/steps")
                .and_then(Value::as_array)
                .cloned()
                .unwrap_or_default();
            let next = steps
                .iter()
                .find(|s| s.get("status").and_then(Value::as_str) != Some("done"));
            let next_id = next.and_then(|s| s.get("id")).and_then(Value::as_str).unwrap_or("");
            if next.is_some_and(|s| s["status"] == "blocked") {
                let enabled = !self.is_busy("storage.refresh");
                return row.child(p("recheck-storage", "Check again", enabled).when(enabled, |d| {
                    d.on_click(cx.listener(|this, _, w, c| this.act("storage.refresh", Value::Null, w, c)))
                }));
            }
            let has_xip = self.state.pointer("/setup/xip").is_some_and(|v| !v.is_null());
            let primary = match next_id {
                "xcode" if !has_xip => p("setup-xip", "Choose .xip…", true)
                    .on_click(cx.listener(|this, _, window, cx| this.pick_xip(window, cx))),
                "license" => p("setup-license", "Review Licence", true)
                    .on_click(cx.listener(|this, _, window, cx| this.review_license(window, cx))),
                _ => {
                    let enabled = !self.is_busy("setup.run");
                    p("setup-run", "Set Up", enabled).when(enabled, |d| {
                        d.on_click(cx.listener(|this, _, window, cx| this.act("setup.run", Value::Null, window, cx)))
                    })
                }
            };
            return row.child(primary);
        }
        match self.status() {
            "starting" => row.child(p("starting", "Starting", false)).child(
                s("cancel-start", "Cancel")
                    .on_click(cx.listener(|this, _, window, cx| this.act("xcode.stop", Value::Null, window, cx))),
            ),
            "running" => row
                .child(
                    p("show", "Show Xcode", true)
                        .on_click(cx.listener(|this, _, window, cx| this.act("xcode.show", Value::Null, window, cx))),
                )
                .child(
                    s("quit", "Quit").on_click(cx.listener(|this, _, window, cx| this.confirm_stop(false, window, cx))),
                ),
            "stopping" => row.child(p("quitting", "Quitting", false)).child(
                s("force", "Force Quit")
                    .on_click(cx.listener(|this, _, window, cx| this.confirm_stop(true, window, cx))),
            ),
            _ => {
                let enabled = !self.is_busy("xcode.launch");
                row.child(p("launch", "Open Xcode", enabled).when(enabled, |d| {
                    d.on_click(cx.listener(|this, _, window, cx| this.act("xcode.launch", json!({}), window, cx)))
                }))
                .child(
                    s("open-project", "Open Project…")
                        .on_click(cx.listener(|this, _, window, cx| this.pick_project(window, cx))),
                )
            }
        }
    }

    fn hero(&self, cx: &mut Context<Self>) -> impl IntoElement {
        let muted = cx.theme().muted_foreground;
        let fg = cx.theme().foreground;
        let version = {
            let v = self.str_at("/version/xcode");
            let v = if v.is_empty() { "27.2" } else { v };
            let build = self.str_at("/version/build");
            if build.is_empty() {
                format!("Version {v}")
            } else {
                format!("Version {v} ({build})")
            }
        };
        let (status, status_color) = self.status_line(cx);
        let icon = match &self.icon {
            Some(path) => img(path.clone()).size(px(ICON)).into_any_element(),
            None => h_flex()
                .size(px(ICON))
                .justify_center()
                .child(svg().path("icons/hammer.svg").size(px(58.)).text_color(muted))
                .into_any_element(),
        };
        let status_el = if self.shimmering() {
            shimmer_text("status-shimmer", status, muted, fg).into_any_element()
        } else {
            div()
                .text_color(status_color)
                .truncate()
                .child(status)
                .into_any_element()
        };
        let starting = self.status() == "starting";
        let value = self
            .state
            .pointer("/xcode/progress")
            .and_then(Value::as_f64)
            .unwrap_or(0.) as f32;
        v_flex()
            .items_center()
            .child(icon)
            .child(div().mt_3().text_2xl().font_semibold().child("Xcode"))
            .child(div().mt_1().text_size(px(16.)).text_color(muted).child(version))
            .child(
                h_flex()
                    .mt_1()
                    .h(px(20.))
                    .max_w(px(560.))
                    .text_size(px(16.))
                    .justify_center()
                    .child(status_el),
            )
            .child(div().mt_5().child(self.actions(cx)))
            // Fixed slot so the layout never jumps when the bar appears.
            .child(
                div()
                    .mt_3()
                    .h(px(2.))
                    .w(px(PILL_W * 2. + 12.))
                    .when(starting && self.failure.is_none(), |d| {
                        d.child(Progress::new("start-progress").value(value * 100.).h(px(2.)))
                    }),
            )
    }

    fn set_hover(&mut self, ix: Option<usize>, cx: &mut Context<Self>) {
        if ix == self.hover {
            return;
        }
        if let Some(i) = ix {
            let to = i as f32 * ROW_STEP;
            self.hl_from = if self.hover.is_some() { self.hl_to } else { to };
            self.hl_to = to;
            self.hl_gen += 1;
        }
        self.hover = ix;
        cx.notify();
    }

    fn list_column(&self, label: &'static str, cx: &mut Context<Self>) -> Div {
        let muted = cx.theme().muted_foreground;
        v_flex()
            .w(px(LIST_W))
            .flex_1()
            .min_h(px(150.))
            .gap_2()
            .child(div().px(px(14.)).text_size(px(14.)).text_color(muted).child(label))
    }

    fn projects(&self, cx: &mut Context<Self>) -> impl IntoElement {
        let muted = cx.theme().muted_foreground;
        let hover_bg = cx.theme().list_hover;
        let projects = self
            .state
            .get("projects")
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default();
        let open = self.str_at("/xcode/project").to_string();
        let active = matches!(self.status(), "starting" | "running" | "stopping");
        if projects.is_empty() {
            return self.list_column("Recent", cx).child(
                div()
                    .px(px(14.))
                    .pt_1()
                    .text_size(px(16.))
                    .text_color(muted)
                    .child("Projects you open appear here."),
            );
        }
        let rows: Vec<_> = projects
            .iter()
            .enumerate()
            .map(|(ix, p)| {
                let name = p.get("name").and_then(Value::as_str).unwrap_or("").to_string();
                let path = p.get("path").and_then(Value::as_str).unwrap_or("").to_string();
                let id = p.get("id").and_then(Value::as_str).unwrap_or("").to_string();
                let opened = p.get("opened").and_then(Value::as_f64);
                let is_open = active && name == open;
                let open_path = path.clone();
                let hovered = self.hover == Some(ix);
                h_flex()
                    .id(("project", ix))
                    .flex_none()
                    .h(px(ROW_H))
                    .px(px(14.))
                    .gap_4()
                    .cursor_pointer()
                    .on_hover(cx.listener(move |this, h: &bool, _, cx| {
                        if *h {
                            this.set_hover(Some(ix), cx);
                        } else if this.hover == Some(ix) {
                            this.set_hover(None, cx);
                        }
                    }))
                    .on_click(cx.listener(move |this, _, window, cx| this.open_project(open_path.clone(), window, cx)))
                    .child(
                        v_flex()
                            .flex_1()
                            .min_w_0()
                            .gap(px(2.))
                            .child(div().text_size(px(16.)).font_medium().truncate().child(name))
                            .child(
                                div()
                                    .text_size(px(14.))
                                    .text_color(muted)
                                    .truncate()
                                    .child(short_path(&path)),
                            ),
                    )
                    .child(
                        div()
                            .flex_none()
                            .text_size(px(14.))
                            .text_color(muted)
                            .when(hovered, |d| d.hidden())
                            .child(if is_open {
                                "Open".to_string()
                            } else {
                                opened.map(ago).unwrap_or_default()
                            }),
                    )
                    .when(hovered, |d| {
                        d.child(
                            Button::new(("remove", ix))
                                .ghost()
                                .xsmall()
                                .icon(IconName::Close)
                                .tooltip("Remove from Recent")
                                .on_click(cx.listener(move |this, _, window, cx| {
                                    cx.stop_propagation();
                                    this.act("projects.remove", json!({ "id": id }), window, cx);
                                })),
                        )
                    })
            })
            .collect();
        let (from, to, generation) = (self.hl_from, self.hl_to, self.hl_gen);
        let highlight = div()
            .absolute()
            .left_0()
            .right_0()
            .h(px(ROW_H))
            .rounded(px(12.))
            .bg(hover_bg)
            .when(self.hover.is_none(), |d| d.invisible())
            .with_animation(
                ("row-highlight", generation as usize),
                Animation::new(std::time::Duration::from_millis(220)).with_easing(ease_out_quint()),
                move |d, t| d.top(px(from + (to - from) * t)),
            );
        self.list_column("Recent", cx).child(
            div()
                .id("projects")
                .flex_1()
                .min_h_0()
                .overflow_y_scroll()
                .child(v_flex().relative().gap(px(ROW_GAP)).child(highlight).children(rows)),
        )
    }

    fn setup(&self, cx: &mut Context<Self>) -> impl IntoElement {
        let rows = self.setup_rows(cx);
        self.list_column("Setup", cx).child(
            v_flex()
                .id("setup")
                .flex_1()
                .min_h_0()
                .overflow_y_scroll()
                .children(rows),
        )
    }

    fn setup_rows(&self, cx: &mut Context<Self>) -> Vec<AnyElement> {
        let muted = cx.theme().muted_foreground;
        let danger = cx.theme().danger;
        let fg = cx.theme().foreground;
        let steps = self
            .state
            .pointer("/setup/steps")
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default();
        let rows = steps.into_iter().enumerate().map(move |(ix, s)| {
            let id = s.get("id").and_then(Value::as_str).unwrap_or("").to_string();
            let status = s.get("status").and_then(Value::as_str).unwrap_or("missing").to_string();
            let progress = s.get("progress").and_then(Value::as_f64).unwrap_or(0.);
            let error = s.get("error").and_then(Value::as_str).unwrap_or("").to_string();
            let mark = match status.as_str() {
                "done" => Icon::new(IconName::Check).small().text_color(muted).into_any_element(),
                "running" => Spinner::new().small().into_any_element(),
                "failed" => Icon::new(IconName::CircleX)
                    .small()
                    .text_color(danger)
                    .into_any_element(),
                "needs" | "blocked" => Icon::new(IconName::CircleAlert)
                    .small()
                    .text_color(fg)
                    .into_any_element(),
                _ => div().size(px(6.)).rounded_full().bg(muted).into_any_element(),
            };
            let right = match status.as_str() {
                "running" if progress > 0. => format!("{:.0}%", progress * 100.),
                "pending" | "needs" | "blocked" => s["note"].as_str().unwrap_or("").to_string(),
                _ => String::new(),
            };
            let label_color = if status == "done" { muted } else { fg };
            let note = error.clone();
            h_flex()
                .id(("step", ix))
                .flex_none()
                .h(px(36.))
                .px(px(14.))
                .gap_4()
                .child(h_flex().w(px(16.)).flex_none().justify_center().child(mark))
                .child(
                    div()
                        .flex_none()
                        .text_size(px(16.))
                        .text_color(label_color)
                        .child(step_label(&id)),
                )
                .child(
                    div()
                        .flex_1()
                        .min_w_0()
                        .text_size(px(14.))
                        .text_right()
                        .truncate()
                        .text_color(if status == "failed" { danger } else { muted })
                        .child(if status == "failed" {
                            "View error  ›".to_string()
                        } else if error.is_empty() || status == "blocked" {
                            right
                        } else {
                            error
                        }),
                )
                .when(!note.is_empty(), move |d| {
                    d.cursor_pointer()
                        .hover(|s| s.bg(muted.opacity(0.12)))
                        .on_click(move |_, w, c| Self::show_issue(step_label(&id), &note, w, c))
                })
        });
        rows.map(IntoElement::into_any_element).collect()
    }

    /// The opening: the wordmark draws itself, fills in, and a band of light
    /// sweeps across it until the backend has answered; then the window fades in.
    fn splash(&self, e: f32, out: f32) -> impl IntoElement {
        let draw = ease_in_out(((e - 0.1) / 1.1).clamp(0., 1.));
        let fill = ease_in_out(((e - 0.9) / 0.55).clamp(0., 1.));
        let shine = (e > SHINE_AT).then(|| {
            let p = ((e - SHINE_AT) % SHINE_PERIOD) / SHINE_PERIOD;
            -0.25 + p * 1.5
        });
        let dim = 1. - 0.5 * ((e - SHINE_AT) / 0.45).clamp(0., 1.);
        let look = logo::Look {
            draw,
            fill,
            color: hsla(0., 0., 1., 1.),
            shine,
            dim: hsla(0., 0., 1., dim),
        };
        div()
            .absolute()
            .top_0()
            .left_0()
            .size_full()
            .bg(black())
            .opacity(1. - out)
            .flex()
            .items_center()
            .justify_center()
            .child(logo::wordmark(px(26.), look))
    }
}

const ICON: f32 = 116.;
const PILL_W: f32 = 152.;
const LIST_W: f32 = 552.;
const ROW_H: f32 = 52.;
const ROW_GAP: f32 = 4.;
const ROW_STEP: f32 = ROW_H + ROW_GAP;
const SHINE_AT: f32 = 1.55;
const SHINE_PERIOD: f32 = 1.9;
const SPLASH_MIN: f32 = SHINE_AT + SHINE_PERIOD * 0.85;
const FADE: f32 = 0.5;

/// A capsule button: one solid shape whose ends are exact half-circles
/// (no border ring, so the curve stays clean at every size).
fn pill(
    id: &'static str,
    label: &'static str,
    primary: bool,
    enabled: bool,
    hovered: bool,
    cx: &Context<Launcher>,
) -> Stateful<Div> {
    let fg = cx.theme().foreground;
    let bg = cx.theme().background;
    let (fill, hover, text) = if primary {
        (fg, fg.opacity(0.86), bg)
    } else {
        (cx.theme().secondary, cx.theme().secondary_hover, fg)
    };
    let color = if hovered && enabled { hover } else { fill };
    div()
        .id(id)
        .relative()
        .flex_none()
        .w(px(logo::PILL_SIZE.0))
        .h(px(logo::PILL_SIZE.1))
        .child(
            svg()
                .path(logo::CAPSULE)
                .absolute()
                .top_0()
                .left_0()
                .size_full()
                .text_color(color),
        )
        .text_color(text)
        .text_size(px(16.))
        .font_medium()
        .flex()
        .items_center()
        .justify_center()
        .child(div().relative().child(label))
        .on_hover(cx.listener(move |this, h: &bool, _, cx| {
            let next = if *h {
                Some(id)
            } else if this.pill_hover == Some(id) {
                None
            } else {
                this.pill_hover
            };
            if next != this.pill_hover {
                this.pill_hover = next;
                cx.notify();
            }
        }))
        .when(!enabled, |d| d.opacity(0.4))
        .when(enabled, |d| d.cursor_pointer().active(|s| s.opacity(0.8)))
}

/// Text with a soft band of light sweeping across it on a loop
/// (after Motion Primitives' "Text Shimmer").
fn shimmer_text(id: &'static str, text: String, base: Hsla, light: Hsla) -> impl IntoElement {
    let text: SharedString = text.into();
    div().with_animation(
        id,
        Animation::new(std::time::Duration::from_millis(1900)).repeat(),
        move |d, t| {
            let chars: Vec<(usize, char)> = text.char_indices().collect();
            let n = chars.len().max(1) as f32;
            let centre = -0.3 + t * 1.6;
            let highlights = chars.iter().enumerate().map(|(i, (at, ch))| {
                let x = (i as f32 + 0.5) / n;
                let k = (1. - ((x - centre).abs() / 0.22)).clamp(0., 1.);
                let k = k * k * (3. - 2. * k);
                let color = Hsla {
                    h: light.h,
                    s: base.s + (light.s - base.s) * k,
                    l: base.l + (light.l - base.l) * k,
                    a: base.a + (light.a - base.a) * k,
                };
                (
                    *at..*at + ch.len_utf8(),
                    HighlightStyle {
                        color: Some(color),
                        ..Default::default()
                    },
                )
            });
            d.child(StyledText::new(text.clone()).with_highlights(highlights.collect::<Vec<_>>()))
        },
    )
}

impl Render for Launcher {
    fn render(&mut self, window: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        if !self.state.is_null()
            && let Some(which) = self.open_on_start.take()
        {
            cx.defer_in(window, move |this, window, cx| match which.as_str() {
                "settings" => this.open_settings(window, cx),
                "log" => {
                    this.log.visible = true;
                    cx.notify();
                }
                _ => {}
            });
        }

        // Opening timeline.
        let e = self.started.elapsed().as_secs_f32();
        let answered = !self.state.is_null() || self.failure.is_some() || e >= 7.;
        if answered && e >= SPLASH_MIN && self.splash_out.is_none() {
            self.splash_out = Some(std::time::Instant::now());
        }
        let out = self
            .splash_out
            .map(|t| (t.elapsed().as_secs_f32() / FADE).clamp(0., 1.))
            .unwrap_or(0.);
        if out >= 1. {
            self.splash_done = true;
        }
        if !self.splash_done {
            window.request_animation_frame();
        }
        let reveal = ease_in_out(out);

        let show_setup = !self.state.is_null() && !self.ready() && self.failure.is_none();
        let expanded = window.viewport_size().width >= px(wide::MIN_WIDTH);
        self.log.resize(expanded);
        if expanded {
            return v_flex()
                .relative()
                .size_full()
                .bg(cx.theme().background)
                .text_color(cx.theme().foreground)
                .child(self.wide(reveal, window, cx))
                .when(!self.splash_done, |d| d.child(self.splash(e, out)))
                .child(notices::layer(cx))
                .into_any_element();
        }
        let body = v_flex()
            .id("compact-content")
            .overflow_y_scroll()
            .flex_1()
            .min_h_0()
            .items_center()
            .pt(px(16.))
            .pb_5()
            .gap(px(16.))
            .opacity(reveal)
            .mt(px(10. * (1. - reveal)))
            .child(self.hero(cx))
            .when_some(self.message(cx), |d, m| {
                d.child(div().flex_none().w(px(LIST_W)).child(m))
            })
            .when(!self.state.is_null() && self.failure.is_none(), |d| {
                d.child(if show_setup {
                    self.setup(cx).into_any_element()
                } else {
                    self.projects(cx).into_any_element()
                })
            });

        v_flex()
            .relative()
            .size_full()
            .bg(cx.theme().background)
            .text_color(cx.theme().foreground)
            .child(self.compact_bar(reveal, window, cx))
            .child(
                v_flex()
                    .relative()
                    .flex_1()
                    .min_h_0()
                    .child(if self.log.visible {
                        self.log_panel(cx).into_any_element()
                    } else if self.preferences {
                        v_flex()
                            .flex_1()
                            .min_h_0()
                            .child(div().flex_1().min_h_0().child(self.settings.clone().unwrap()))
                            .into_any_element()
                    } else {
                        body.into_any_element()
                    })
                    .with_animation(
                        (
                            "compact-in",
                            if self.log.visible { 2 } else { self.preferences as usize },
                        ),
                        page_motion(),
                        page_reveal,
                    ),
            )
            .when(!self.splash_done, |d| d.child(self.splash(e, out)))
            .child(notices::layer(cx))
            .into_any_element()
    }
}
