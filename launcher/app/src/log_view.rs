//! Preinfection Desk's two-tab inspector. Lives in the launcher layout, so it
//! can stay open without intercepting clicks or holding a second Launcher.
use super::wide::icon_button;
use super::*;

const LIMIT: usize = 3000;
const PAGE: usize = 100;

#[derive(Default)]
pub(super) struct LogPanel {
    pub(super) visible: bool,
    expanded: bool,
    sessions: bool,
    selected: Option<String>,
    archived: Vec<Value>,
    current: VecDeque<Value>,
    run: Option<String>,
    scroll: ScrollHandle,
    shown: usize,
    dirty: bool,
}

// One row per restore attempt, even while switching tabs or reading an archive.
fn download_line(transfer: &Value) -> Option<Value> {
    let id = transfer["id"].as_str()?;
    let done = transfer["done"].as_u64()?;
    let total = transfer["total"].as_u64()?;
    if total == 0 || done > total {
        return None;
    }
    let phase = transfer["phase"].as_str()?;
    let (title, level) = match phase {
        "prepare" => ("Preparing download", "info"),
        "cache" => ("Checking saved files", "info"),
        "download" => ("Downloading macOS", "info"),
        "mount" => ("Opening disk image", "info"),
        "stage" => ("Installing macOS files", "info"),
        "complete" => ("macOS files imported", "success"),
        "cancelled" => ("Download cancelled", "warn"),
        "failed" => ("macOS import failed", "error"),
        _ => return None,
    };
    let progress = done as f64 / total as f64;
    let percent = if done == total {
        100.
    } else {
        (progress * 100.).min(99.9)
    };
    let (unit, scale) = if total >= 1_000_000_000 {
        ("GB", 1e9)
    } else if total >= 1_000_000 {
        ("MB", 1e6)
    } else {
        ("KB", 1e3)
    };
    let counts = format!(
        "{:.2} / {:.2} {unit} · {percent:.1}%",
        done as f64 / scale,
        total as f64 / scale
    );
    let detail = if phase == "download" {
        let rate = match transfer["speed"].as_u64() {
            Some(0) => "0 KB/s · Waiting for data".to_string(),
            Some(speed) => {
                let rate = if speed >= 1_000_000 {
                    format!("{:.1} MB/s", speed as f64 / 1e6)
                } else if speed >= 1000 {
                    format!("{:.1} KB/s", speed as f64 / 1e3)
                } else {
                    format!("{speed} B/s")
                };
                if let Some(seconds) = transfer["eta"].as_u64() {
                    let remaining = match seconds {
                        0..=59 => format!("{seconds}s"),
                        60..=3599 => format!("{}m {:02}s", seconds / 60, seconds % 60),
                        _ => format!("{}h {:02}m", seconds / 3600, seconds / 60 % 60),
                    };
                    format!("{rate} · {remaining} left")
                } else {
                    rate
                }
            }
            None => "Measuring speed…".to_string(),
        };
        format!("{counts}\n{rate}")
    } else {
        counts
    };
    Some(json!({"t":transfer["t"],"src":"setup","level":level,"transfer":id,
                "title":title,"detail":detail,"progress":progress,"text":format!("{title}\n{detail}")}))
}

impl LogPanel {
    pub(super) fn resize(&mut self, expanded: bool) {
        if expanded != self.expanded {
            self.expanded = expanded;
            self.visible = expanded;
        }
    }

    fn push(&mut self, line: Value) {
        if self.current.len() == LIMIT {
            self.current.pop_front();
        }
        self.current.push_back(line);
        if self.selected.is_none() {
            self.dirty = true;
        }
    }

    pub(super) fn note(&mut self, level: &str, text: impl AsRef<str>) {
        self.push(json!({"t":now_ms() as u64,"level":level,"src":"launcher","text":text.as_ref()}));
    }

    fn begin_run(&mut self, run: &Value) {
        if let Some(id) = run.as_str() {
            if self.run.as_deref().is_some_and(|prev| prev != id) {
                self.current.clear();
            }
            self.run = Some(id.into());
        }
    }

    pub(super) fn ingest(&mut self, event: &Value) {
        self.begin_run(&event["run"]);
        if let Some(lines) = event["lines"].as_array() {
            for line in lines {
                self.push(line.clone());
            }
        }
    }

    // Ordinary steps log only transitions. A transfer keeps a stable position
    // even if a warning or cancellation request arrives between updates.
    pub(super) fn record_changes(&mut self, before: &Value, after: &Value) {
        let old = &before["xcode"];
        let x = &after["xcode"];
        self.begin_run(&x["run"]);
        let transfer = &after["setup"]["transfer"];
        if transfer != &before["setup"]["transfer"]
            && let Some(line) = download_line(transfer)
        {
            if let Some(existing) = self
                .current
                .iter_mut()
                .rev()
                .find(|v| v["transfer"] == line["transfer"])
            {
                *existing = line;
                if self.selected.is_none() {
                    self.dirty = true;
                }
            } else {
                self.push(line);
            }
        }
        if let Some(steps) = after["setup"]["steps"].as_array() {
            for step in steps {
                let prev = before["setup"]["steps"]
                    .as_array()
                    .and_then(|list| list.iter().find(|s| s["id"] == step["id"]));
                if prev.is_some_and(|s| {
                    s["status"] == step["status"] && s["error"] == step["error"] && s["note"] == step["note"]
                }) {
                    continue;
                }
                let label = step_label(step["id"].as_str().unwrap_or(""));
                match step["status"].as_str() {
                    Some("done") => {
                        let short = match step["id"].as_str() {
                            Some("system") => "macOS 27.2",
                            _ => label,
                        };
                        self.note(
                            "info",
                            match step["id"].as_str() {
                                Some("license") => "Xcode licence accepted".into(),
                                Some("wsl") => "Ubuntu 24.04 on WSL".into(),
                                _ => format!("{short} ready"),
                            },
                        );
                    }
                    Some("running") => self.note("info", format!("Setting up {label}")),
                    Some("needs") if step["note"].is_string() => {
                        self.note("info", step["note"].as_str().unwrap_or_default())
                    }
                    Some(status @ ("failed" | "needs" | "blocked")) => {
                        let reason = step["error"].as_str().unwrap_or("Check setup");
                        self.note(
                            if status == "failed" { "error" } else { "warn" },
                            format!("{label} · {reason}"),
                        );
                    }
                    _ => {}
                }
            }
        }
        if after["ready"] == true && before["ready"] != true && x["status"] == "stopped" {
            self.note("success", "Ready to open Xcode");
        }
        if old["status"] != x["status"] || old["phase"] != x["phase"] {
            match x["status"].as_str() {
                Some("starting") => self.note("info", phase_label(x["phase"].as_str().unwrap_or(""))),
                Some("running") => self.note("success", "Xcode running"),
                Some("stopping") => self.note("info", "Closing Xcode"),
                Some("stopped") if old["status"].is_string() => self.note("info", "Xcode closed"),
                Some("crashed") => self.note("error", "Xcode stopped unexpectedly"),
                _ => {}
            }
        }
        if old["error"] != x["error"]
            && let Some(e) = x["error"].as_str().filter(|s| !s.is_empty())
        {
            self.note("error", e);
        }
    }

    fn lines(&self) -> impl DoubleEndedIterator<Item = &Value> + ExactSizeIterator {
        // Keep the live buffer in place while reading a saved run.
        let len = if self.selected.is_some() {
            self.archived.len()
        } else {
            self.current.len()
        };
        (0..len).map(|i| {
            if self.selected.is_some() {
                &self.archived[i]
            } else {
                &self.current[i]
            }
        })
    }

    fn copy_text(&self) -> String {
        self.lines()
            .map(|line| {
                format!(
                    "{} [{}] {}  {}",
                    stamp(&line["t"]),
                    line["level"].as_str().unwrap_or("info"),
                    line["src"].as_str().unwrap_or(""),
                    line["text"].as_str().unwrap_or("")
                )
            })
            .collect::<Vec<_>>()
            .join("\r\n")
    }
}

// Display backend epoch milliseconds using the same timezone as the desktop.
fn stamp(value: &Value) -> String {
    let Some(ms) = value.as_u64() else { return String::new() };
    #[cfg(windows)]
    {
        use windows_sys::Win32::{
            Foundation::{FILETIME, SYSTEMTIME},
            System::Time::{FileTimeToSystemTime, SystemTimeToTzSpecificLocalTime},
        };
        let ticks = ms.saturating_add(11644473600000).saturating_mul(10000);
        let ft = FILETIME {
            dwLowDateTime: ticks as u32,
            dwHighDateTime: (ticks >> 32) as u32,
        };
        let (mut utc, mut local) = (SYSTEMTIME::default(), SYSTEMTIME::default());
        // SAFETY: The inputs and separate output buffers live through both calls.
        // A null time zone selects the current system zone.
        if unsafe {
            FileTimeToSystemTime(&ft, &mut utc) != 0
                && SystemTimeToTzSpecificLocalTime(std::ptr::null(), &utc, &mut local) != 0
        } {
            return format!("{:02}:{:02}:{:02}", local.wHour, local.wMinute, local.wSecond);
        }
    }
    format!("{:02}:{:02}:{:02}Z", ms / 3600000 % 24, ms / 60000 % 60, ms / 1000 % 60)
}

impl Launcher {
    pub(crate) fn docked(&self) -> bool {
        self.log.expanded && self.log.visible
    }

    pub(super) fn open_log(&mut self, _window: &mut Window, cx: &mut Context<Self>) {
        self.log.visible = !self.log.visible;
        if self.log.visible {
            self.log.sessions = false;
        }
        cx.notify();
    }

    pub(super) fn select_log(&mut self, run: Option<String>, window: &mut Window, cx: &mut Context<Self>) {
        self.log.visible = true;
        self.log.sessions = false;
        self.log.selected = run.clone();
        self.log.archived.clear();
        self.log.scroll = ScrollHandle::new();
        self.log.shown = PAGE;
        self.log.dirty = true;
        if let Some(id) = run {
            self.call("runs.log", json!({"id":id}), window, cx, move |this, v, _, cx| {
                if this.log.selected.as_deref() == Some(&id) {
                    this.log.archived = v.as_array().cloned().unwrap_or_default();
                    this.log.dirty = true;
                    cx.notify();
                }
            });
        }
        cx.notify();
    }

    fn log_sessions(&self, cx: &mut Context<Self>) -> Div {
        let row = |i: usize, id: Option<String>, title: String, detail: String| {
            let active = self.log.selected == id;
            v_flex()
                .id(("log-choice", i))
                .flex_none()
                .px_3()
                .py_2()
                .gap_1()
                .rounded(px(6.))
                .cursor_pointer()
                .when(active, |d| d.bg(rgb(0x2a2826)))
                .hover(|d| d.bg(rgb(0x302e2c)))
                .child(div().truncate().text_size(px(15.)).child(title))
                .child(
                    div()
                        .truncate()
                        .text_color(rgb(0xa3a3a3))
                        .text_size(px(13.))
                        .child(detail),
                )
                .on_click(cx.listener(move |this, _, w, c| this.select_log(id.clone(), w, c)))
        };
        div().flex_1().min_h_0().child(
            v_flex()
                .id("log-history")
                .size_full()
                .overflow_y_scroll()
                .p_2()
                .gap_1()
                .child(row(
                    0,
                    None,
                    "Current".into(),
                    format!("{} entries", self.log.current.len()),
                ))
                .children(
                    self.state["runs"]
                        .as_array()
                        .into_iter()
                        .flatten()
                        .enumerate()
                        .filter_map(|(i, r)| {
                            let id = r["id"].as_str()?.to_string();
                            let title = r["project"]
                                .as_str()
                                .filter(|s| !s.is_empty())
                                .unwrap_or("Xcode")
                                .to_string();
                            let when = r["started"].as_f64().map(ago).unwrap_or_default();
                            let end = if r["end"] == "crashed" { "Crashed" } else { "Ended" };
                            Some(row(
                                i + 1,
                                Some(id),
                                title,
                                format!("{end} · {when} · {}", stamp(&r["started"])),
                            ))
                        }),
                ),
        )
    }

    pub(super) fn log_panel(&mut self, cx: &mut Context<Self>) -> Div {
        let sessions = self.log.sessions;
        let tab = |id: &'static str, title: &'static str, history: bool| {
            let active = sessions == history;
            h_flex()
                .id(id)
                .h_full()
                .px(px(10.))
                .cursor_pointer()
                .text_size(px(15.))
                .text_color(rgb(if active { 0xfafafa } else { 0xa3a3a3 }))
                .hover(|d| d.text_color(rgb(0xfafafa)))
                .child(h_flex().relative().h_full().child(title).when(active, |d| {
                    d.child(
                        div()
                            .absolute()
                            .bottom_0()
                            .w_full()
                            .h(px(2.))
                            .rounded_full()
                            .bg(rgb(0xfafafa)),
                    )
                }))
                .on_click(cx.listener(move |this, _, _, c| {
                    this.log.sessions = history;
                    c.notify();
                }))
        };
        let bar = h_flex()
            .h(px(48.))
            .px_2()
            .gap_1()
            .flex_none()
            .child(
                icon_button("collapse-log", "icons/chevron-right.svg", 28., 17.)
                    .tooltip(|w, c| Tooltip::new("Hide panel").build(w, c))
                    .on_click(cx.listener(|this, _, w, c| this.open_log(w, c))),
            )
            .child(tab("session-tab", "Session", true))
            .child(tab("log-tab", "Log", false))
            .child(div().flex_1())
            .when(!sessions && self.log.lines().len() > 0, |d| {
                d.child(
                    icon_button("copy-log", "icons/copy.svg", 30., 16.)
                        .tooltip(|w, c| Tooltip::new("Copy log").build(w, c))
                        .on_click(cx.listener(|this, _, _, c| {
                            c.write_to_clipboard(ClipboardItem::new_string(this.log.copy_text()));
                            notices::show(Notice::Success, "Log copied", c);
                        })),
                )
            });
        let panel = v_flex()
            .flex_1()
            .min_h_0()
            .min_w_0()
            .overflow_hidden()
            .font_family("Geist")
            .bg(rgb(0x1b1a19))
            .text_color(rgb(0xfafafa))
            .when(self.docked(), |d| d.border_l_1().border_color(rgb(0x302e2c)))
            .child(bar);
        if sessions {
            return panel.child(self.log_sessions(cx).relative().with_animation(
                "sessions-in",
                page_motion(),
                page_reveal,
            ));
        }
        let log = &mut self.log;
        let total = log.lines().len();
        let start = total.saturating_sub(log.shown.max(PAGE));
        let at_end = log.scroll.max_offset().y + log.scroll.offset().y <= px(2.);
        if log.dirty && at_end {
            log.scroll.scroll_to_bottom();
        }
        log.dirty = false;
        let archive = log.selected.as_deref();
        let saved = self.state["runs"]
            .as_array()
            .into_iter()
            .flatten()
            .find(|r| r["id"].as_str() == archive);
        let mut body = v_flex()
            .id("log-lines")
            .flex_1()
            .min_h_0()
            .overflow_y_scroll()
            .track_scroll(&log.scroll)
            .px_4()
            .pt_3()
            .pb_4()
            .text_size(px(13.))
            .line_height(px(24.))
            .text_color(rgb(0xbab6b2))
            .font_family("Geist Mono")
            .on_scroll(cx.listener(|_, _, w, c| c.on_next_frame(w, |_, _, c| c.notify())));
        if start > 0 {
            body = body.child(
                div()
                    .id("more-log")
                    .cursor_pointer()
                    .text_color(rgb(0xfafafa))
                    .child(format!("Show {} earlier", start.min(PAGE)))
                    .on_click(cx.listener(|this, _, _, c| {
                        this.log.shown = this.log.shown.max(PAGE) + PAGE;
                        this.log.scroll.set_offset(point(px(0.), px(0.)));
                        c.notify();
                    })),
            );
        }
        if total == 0 {
            body = body.child(if self.busy.contains("runs.log") {
                "Reading log…"
            } else {
                "No output saved for this session."
            });
        }
        body = body.children(log.lines().skip(start).map(|line| {
            let fg = match line["level"].as_str() {
                Some("error") => 0xf0a39b,
                Some("warn" | "warning") => 0xe6be8a,
                Some("success" | "ok") => 0x96d5b3,
                _ => 0xc8c4c0,
            };
            if let Some(title) = line["title"].as_str().filter(|_| line["transfer"].is_string()) {
                return v_flex()
                    .flex_none()
                    .w_full()
                    .py_1()
                    .child(
                        h_flex()
                            .gap(px(12.))
                            .child(div().flex_none().text_color(rgb(0x938e89)).child(stamp(&line["t"])))
                            .child(div().flex_1().min_w_0().text_color(rgb(fg)).child(title.to_owned())),
                    )
                    .child(
                        div()
                            .w_full()
                            .my(px(6.))
                            .h(px(4.))
                            .rounded_full()
                            .bg(rgb(0x423e3b))
                            .child(
                                div()
                                    .h_full()
                                    .rounded_full()
                                    .bg(rgb(if fg == 0xc8c4c0 { 0xe1dfdc } else { fg }))
                                    .with_spring(
                                        format!("transfer-fill-{}", line["transfer"].as_str().unwrap_or_default()),
                                        SpringAnimation::new(SpringConfig::new(121., 22., 1.))
                                            .to(line["progress"].as_f64().unwrap_or(0.) as f32)
                                            .with_epsilon(0.00008),
                                        |bar, fraction| bar.w(relative(fraction.clamp(0., 1.))),
                                    ),
                            ),
                    )
                    .child(
                        div()
                            .w_full()
                            .text_color(rgb(0xc8c4c0))
                            .child(line["detail"].as_str().unwrap_or("").to_owned()),
                    )
                    .into_any_element();
            }
            h_flex()
                .flex_none()
                .w_full()
                .items_start()
                .gap(px(12.))
                .when(archive.is_none(), |d| {
                    d.child(div().flex_none().text_color(rgb(0x938e89)).child(stamp(&line["t"])))
                })
                .child(
                    div()
                        .flex_1()
                        .min_w_0()
                        .text_color(rgb(fg))
                        .child(line["text"].as_str().unwrap_or("").to_owned()),
                )
                .into_any_element()
        }));
        panel
            .when_some(archive, |d, _| {
                let name = saved.and_then(|r| r["project"].as_str()).unwrap_or("Xcode");
                let time = saved.map(|r| stamp(&r["started"])).unwrap_or_default();
                d.child(
                    h_flex()
                        .px_4()
                        .py_2()
                        .gap_2()
                        .text_size(px(14.))
                        .child(div().flex_1().truncate().child(format!("{name} · {time}")))
                        .child(
                            div()
                                .id("return-current")
                                .cursor_pointer()
                                .text_color(rgb(0xc8c4c0))
                                .hover(|d| d.text_color(rgb(0xffffff)))
                                .child("Current")
                                .on_click(cx.listener(|this, _, w, c| this.select_log(None, w, c))),
                        ),
                )
            })
            .child(v_flex().relative().flex_1().min_h_0().child(body).with_animation(
                "log-in",
                page_motion(),
                page_reveal,
            ))
            .when(!at_end, |d| {
                d.child(
                    h_flex().h(px(38.)).justify_center().child(
                        h_flex()
                            .id("latest-log")
                            .cursor_pointer()
                            .text_size(px(14.))
                            .gap_2()
                            .child(svg().path("icons/arrow-down.svg").size(px(15.)))
                            .child("Latest")
                            .on_click(cx.listener(|this, _, w, c| {
                                this.log.scroll.scroll_to_bottom();
                                c.on_next_frame(w, |_, _, cx| cx.notify());
                                c.notify();
                            })),
                    ),
                )
            })
    }
}

#[cfg(test)]
mod tests {
    use super::{LIMIT, LogPanel};
    use serde_json::{Value, json};
    #[test]
    fn live_stats_replace_one_row_and_keep_warnings() {
        let mut panel = LogPanel::default();
        let state = |id: &str, n: u64, phase: &str| {
            json!({"setup":{"transfer":{"id":id,"t":n,
            "phase":phase,"done":n*1_000_000,"total":10_000_000_000u64,"speed":32_500_000,"eta":227}}})
        };
        let first = state("one", 100, "download");
        panel.record_changes(&Value::Null, &first);
        panel.note("warn", "Another message");
        let next = state("one", 1240, "download");
        panel.record_changes(&first, &next);
        assert_eq!(panel.current.len(), 2);
        let copy = panel.copy_text();
        assert!(copy.contains("1.24 / 10.00 GB · 12.4%"));
        assert!(copy.contains("32.5 MB/s · 3m 47s left"));
        assert!(copy.ends_with("Another message"));
        assert!(!copy.contains("0.10 /"));
        panel.selected = Some("older".into());
        let end = state("one", 1240, "cancelled");
        panel.record_changes(&next, &end);
        assert!(panel.copy_text().is_empty());
        panel.selected = None;
        assert!(panel.copy_text().contains("Download cancelled"));
        assert!(!panel.copy_text().contains("MB/s"));
        panel.record_changes(&end, &state("two", 0, "prepare"));
        assert_eq!(panel.current.len(), 3);
    }

    #[test]
    fn dock_follows_layout_and_respects_manual_close() {
        let mut panel = LogPanel::default();
        panel.resize(false);
        assert!(!panel.visible);
        panel.resize(true);
        assert!(panel.visible);
        panel.visible = false;
        panel.resize(true);
        assert!(!panel.visible);
        panel.resize(false);
        panel.resize(true);
        assert!(panel.visible);
        panel.resize(false);
        assert!(!panel.visible);
    }

    #[test]
    fn only_changes_appear_in_log() {
        let mut panel = LogPanel::default();
        let mut state =
            json!({"ready":false,"setup":{"steps":[{"id":"presenter","status":"failed","error":"Missing viewer"}]}});
        panel.record_changes(&Value::Null, &state);
        panel.record_changes(&state, &state);
        assert_eq!(panel.lines().len(), 1);
        assert!(panel.copy_text().contains("Missing viewer"));
        let old = state.clone();
        state["setup"]["steps"][0]["status"] = json!("done");
        panel.record_changes(&old, &state);
        assert_eq!(panel.lines().len(), 2);
    }

    #[test]
    fn archive_is_independent_of_bounded_live_stream() {
        let mut panel = LogPanel::default();
        panel.selected = Some("older".into());
        panel.archived = vec![json!({"text":"saved"})];
        for n in 0..=LIMIT {
            panel.ingest(&json!({"run":"first","lines":[{"text":n}]}));
        }
        assert_eq!(panel.lines().len(), 1);
        assert!(panel.copy_text().contains("saved"));
        panel.selected = None;
        assert_eq!(panel.lines().len(), LIMIT);
        assert_eq!(panel.lines().next().unwrap()["text"], 1);
        panel.ingest(&json!({"run":"next","lines":[{"text":"fresh"}]}));
        assert_eq!(panel.lines().len(), 1);
        assert!(panel.copy_text().contains("fresh"));
    }
}
