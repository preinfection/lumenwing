//! Full-page preferences for both launcher widths.
use crate::launcher::{Launcher, bytes, short_path};
use crate::notices::{self, Kind as Notice};
use gpui_kit::{
    component::{
        Disableable as _, IconName, Sizable as _,
        button::{Button, ButtonVariants as _},
        h_flex,
        switch::Switch,
        tooltip::Tooltip,
        v_flex,
    },
    prelude::FluentBuilder as _,
    *,
};
use serde_json::{Value, json};

pub struct SettingsView {
    launcher: Entity<Launcher>,
    group: usize,
    _observe: Subscription,
}

impl SettingsView {
    pub fn new(launcher: Entity<Launcher>, cx: &mut Context<Self>) -> Self {
        let observe = cx.observe(&launcher, |_, _, cx| cx.notify());
        Self {
            launcher,
            group: 0,
            _observe: observe,
        }
    }
}

fn set(l: &Entity<Launcher>, patch: Value, window: &mut Window, cx: &mut App) {
    l.update(cx, |l, cx| l.act("settings.set", patch, window, cx));
}

fn glyph(path: &'static str) -> Svg {
    svg().path(path).size(px(19.)).flex_none().text_color(rgb(0xbab6b1))
}
fn group() -> Div {
    v_flex()
        .flex_none()
        .rounded(px(12.))
        .border_1()
        .border_color(rgb(0x34312e))
        .bg(rgb(0x1e1d1c))
        .overflow_hidden()
}
fn row(path: &'static str, label: &'static str, hint: impl Into<String>, ctrl: impl IntoElement, first: bool) -> Div {
    let hint = hint.into();
    h_flex()
        .flex_none()
        .min_h(px(68.))
        .px(px(22.))
        .py(px(16.))
        .gap(px(16.))
        .when(!first, |d| d.border_t_1().border_color(rgb(0x302e2b)))
        .child(glyph(path))
        .child(
            v_flex()
                .flex_1()
                .min_w_0()
                .gap(px(4.))
                .child(div().text_size(px(16.)).font_weight(FontWeight::MEDIUM).child(label))
                .when(!hint.is_empty(), |d| {
                    d.child(
                        div()
                            .text_size(px(14.))
                            .line_height(px(20.))
                            .text_color(rgb(0xb2afab))
                            .child(hint),
                    )
                }),
        )
        .child(ctrl)
}

fn segments(
    id: &'static str,
    options: &[&'static str],
    selected: usize,
    locked: bool,
    choose: impl Fn(usize, &mut Window, &mut App) + Clone + 'static,
) -> Div {
    h_flex()
        .flex_none()
        .rounded(px(10.))
        .p(px(4.))
        .gap(px(2.))
        .border_1()
        .border_color(rgb(0x373431))
        .bg(rgb(0x151413))
        .when(locked, |d| d.opacity(0.55))
        .children(options.iter().enumerate().map(|(i, &label)| {
            let choose = choose.clone();
            h_flex()
                .id((id, i))
                .h(px(32.))
                .px(px(14.))
                .justify_center()
                .rounded(px(7.))
                .text_size(px(15.))
                .font_weight(FontWeight::MEDIUM)
                .text_color(rgb(0xbbb7b2))
                .child(label)
                .when(i == selected, |d| d.bg(rgb(0x393633)).text_color(rgb(0xffffff)))
                .when(!locked && i != selected, |d| {
                    d.cursor_pointer()
                        .hover(|s| s.bg(rgb(0x262421)).text_color(rgb(0xffffff)))
                        .on_click(move |_, w, c| choose(i, w, c))
                })
        }))
}

fn stepper(
    l: &Entity<Launcher>,
    key: &'static str,
    value: i64,
    step: i64,
    bounds: (i64, i64),
    text: String,
    locked: bool,
) -> Div {
    let button = |increase: bool| {
        let launch = l.clone();
        let next = (value + if increase { step } else { -step }).clamp(bounds.0, bounds.1);
        Button::new((key, increase as usize))
            .ghost()
            .small()
            .size(px(32.))
            .icon(if increase { IconName::Plus } else { IconName::Minus })
            .disabled(locked || value == next)
            .on_click(move |_, w, c| set(&launch, json!({ (key):next }), w, c))
    };
    h_flex()
        .flex_none()
        .border_1()
        .border_color(rgb(0x403b36))
        .rounded(px(9.))
        .p(px(3.))
        .bg(rgb(0x171615))
        .child(button(false))
        .child(
            div()
                .w(px(94.))
                .font_family("Geist Mono")
                .text_center()
                .text_size(px(15.))
                .child(text),
        )
        .child(button(true))
}

fn time_limit(m: i64) -> String {
    match (m / 60, m % 60) {
        (0, n) => format!("{n} min"),
        (h, 0) => format!("{h} h"),
        (h, n) => format!("{h} h {n} m"),
    }
}

impl Render for SettingsView {
    fn render(&mut self, window: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        let launch = self.launcher.clone();
        let l = launch.read(cx);
        let width = window.viewport_size().width.as_f32();
        let target_padding = if width < 760. || (l.docked() && width < 1240.) {
            20_f32
        } else {
            36.
        };
        let padding = gpui_kit::base::spring(
            "settings-padding",
            target_padding,
            gpui_kit::base::Spring::new(std::time::Duration::from_millis(210)),
            window,
            cx,
        );
        let l = launch.read(cx);
        let locked = l.session_active() || l.is_busy("settings.set") || l.disconnected();
        let s = &l.state["settings"];
        let flag = |key: &str| s[key].as_bool().unwrap_or(false);
        let number = |key: &str| s[key].as_i64().unwrap_or(0);
        let toggle = |key: &'static str, label: &'static str, disabled: bool| {
            let launch = launch.clone();
            Switch::new(key)
                .checked(flag(key))
                .accessibility_label(label)
                .disabled(locked || disabled)
                .on_change(move |v, w, c| set(&launch, json!({ (key):*v }), w, c))
        };
        let me = cx.entity();
        let tabs = segments(
            "preference",
            &["General", "Performance", "Storage"],
            self.group,
            false,
            move |index, _, c| {
                me.update(c, |v, c| {
                    v.group = index;
                    c.notify()
                });
            },
        );
        let verify = Button::new("verify")
            .outline()
            .label("Verify installation")
            .h(px(38.))
            .px(px(16.))
            .loading(l.is_busy("xcode.verify"))
            .disabled(locked || l.is_busy("xcode.verify"))
            .on_click({
                let launch = launch.clone();
                move |_, w, c| {
                    launch.update(c, |l, c| {
                        l.call("xcode.verify", Value::Null, w, c, |_, r, w, c| {
                            if r["ok"].as_bool() == Some(true) {
                                notices::show(Notice::Success, "Xcode 27.2 passed the installation checks.", c);
                            } else {
                                let error = r["error"]
                                    .as_str()
                                    .unwrap_or("Run Set Up again to check missing files.");
                                Launcher::show_issue("Installation check failed", error, w, c);
                            }
                        })
                    })
                }
            });
        let body = match self.group {
            0 => {
                let appearance = segments(
                    "appearance",
                    &["Light", "Dark"],
                    usize::from(s["appearance"] == "dark"),
                    locked,
                    {
                        let launch = launch.clone();
                        move |i, w, c| set(&launch, json!({"appearance":(["light","dark"][i])}), w, c)
                    },
                );
                let mode = match s["windows"].as_str() {
                    Some("single") => 1,
                    Some("first") => 2,
                    _ => 0,
                };
                let windows = segments("window-mode", &["Separate", "Single", "First only"], mode, locked, {
                    let launch = launch.clone();
                    move |i, w, c| set(&launch, json!({"windows":(["separate","single","first"][i])}), w, c)
                });
                let mode_note = [
                    "Each Xcode window opens on its own.",
                    "Show all windows together on one desktop.",
                    "Display just the first Xcode window.",
                ];
                v_flex()
                    .gap(px(20.))
                    .flex_none()
                    .child(
                        group()
                            .child(row(
                                "icons/sun.svg",
                                "Xcode appearance",
                                "Applies the next time Xcode opens.",
                                appearance,
                                true,
                            ))
                            .child(row(
                                "icons/panels-top-left.svg",
                                "Window layout",
                                mode_note[mode],
                                windows,
                                false,
                            )),
                    )
                    .child(
                        group()
                            .child(row(
                                "icons/server.svg",
                                "System services",
                                "Run the macOS services used by Xcode tools.",
                                toggle("services", "System services", false),
                                true,
                            ))
                            .child(row(
                                "icons/folder-open.svg",
                                "Open and save dialogs",
                                if flag("services") {
                                    "Use the guest file picker inside Xcode."
                                } else {
                                    "Turn on System services to enable this."
                                },
                                toggle("filePanels", "Open and save dialogs", !flag("services")),
                                false,
                            )),
                    )
                    .child(h_flex().justify_end().child(verify))
            }
            1 => {
                let mem = number("memoryGB");
                let mins = number("minutes");
                v_flex()
                    .gap(px(20.))
                    .flex_none()
                    .child(
                        group()
                            .child(row(
                                "icons/cpu.svg",
                                "Memory limit",
                                "Maximum memory available to the Xcode session.",
                                stepper(&launch, "memoryGB", mem, 1, (4, 12), format!("{mem} GB"), locked),
                                true,
                            ))
                            .child(row(
                                "icons/clock.svg",
                                "Session limit",
                                "Save your work before the session ends.",
                                stepper(&launch, "minutes", mins, 15, (5, 600), time_limit(mins), locked),
                                false,
                            )),
                    )
                    .child(
                        group()
                            .child(row(
                                "icons/zap.svg",
                                "Start renderer early",
                                "Start graphics while Xcode loads.",
                                toggle("prestart", "Start renderer early", false),
                                true,
                            ))
                            .child(row(
                                "icons/layers.svg",
                                "Reuse build caches",
                                "Keep build data available for later sessions.",
                                toggle("reuseCaches", "Reuse build caches", false),
                                false,
                            )),
                    )
            }
            _ => {
                let n = number("keepRuns");
                let storage = &l.state["storage"];
                let size = |key: &str| storage[key].as_f64().map(bytes).unwrap_or_else(|| "—".into());
                let folder =
                    |id: &'static str, label: &'static str, key: &'static str, first: bool| {
                        let launch = launch.clone();
                        let path = s["paths"][key].as_str().unwrap_or("").to_string();
                        let line = short_path(&path);
                        h_flex()
                            .id(id)
                            .px(px(22.))
                            .py(px(16.))
                            .gap(px(16.))
                            .flex_none()
                            .when(!first, |d| d.border_t_1().border_color(rgb(0x302e2b)))
                            .child(glyph("icons/folder.svg"))
                            .child(
                                v_flex()
                                    .flex_1()
                                    .min_w_0()
                                    .gap_1()
                                    .child(div().text_size(px(16.)).font_weight(FontWeight::MEDIUM).child(label))
                                    .child(
                                        div()
                                            .truncate()
                                            .text_size(px(14.))
                                            .text_color(rgb(0xb2afab))
                                            .child(line),
                                    ),
                            )
                            .tooltip(move |w, c| Tooltip::new(path.clone()).build(w, c))
                            .child(Button::new(key).outline().label("Change…").disabled(locked).on_click(
                                move |_, w, c| {
                                    let rx = c.prompt_for_paths(PathPromptOptions {
                                        files: false,
                                        directories: true,
                                        multiple: false,
                                        prompt: Some("Choose".into()),
                                    });
                                    let launch = launch.clone();
                                    w.spawn(c, async move |c| {
                                        if let Ok(Ok(Some(paths))) = rx.await
                                            && let Some(p) = paths.first()
                                        {
                                            let _ = c.update(|w, c| {
                                                set(&launch, json!({"paths":{(key):p.to_string_lossy()}}), w, c)
                                            });
                                        }
                                    })
                                    .detach();
                                },
                            ))
                    };
                let usage = h_flex().px(px(22.)).py(px(22.)).gap_2().children(
                    [
                        ("Xcode", "xcode"),
                        ("macOS files", "system"),
                        ("Sessions", "runs"),
                        ("Free space", "free"),
                    ]
                    .map(|(label, key)| {
                        v_flex()
                            .flex_1()
                            .gap_2()
                            .child(div().text_size(px(14.)).text_color(rgb(0xb2afab)).child(label))
                            .child(div().font_family("Geist Mono").text_size(px(18.)).child(size(key)))
                    }),
                );
                v_flex()
                    .flex_none()
                    .gap(px(20.))
                    .child(group().child(usage).child(row(
                        "icons/clock.svg",
                        "Session history",
                        "Limits the list of sessions. Files stay on disk.",
                        stepper(&launch, "keepRuns", n, 1, (1, 100), n.to_string(), locked),
                        false,
                    )))
                    .child(
                        group()
                            .child(folder("runs-path", "Session folder", "runs", true))
                            .child(folder("viewer-path", "Windows viewer folder", "bin", false)),
                    )
                    .child(
                        h_flex().justify_end().child(
                            Button::new("refresh-storage")
                                .outline()
                                .label("Refresh storage")
                                .h(px(38.))
                                .px(px(16.))
                                .loading(l.is_busy("storage.refresh"))
                                .disabled(l.is_busy("storage.refresh") || l.disconnected())
                                .on_click(move |_, w, c| {
                                    launch.update(c, |l, c| l.act("storage.refresh", Value::Null, w, c))
                                }),
                        ),
                    )
            }
        };
        v_flex()
            .size_full()
            .bg(rgb(0x151413))
            .text_color(rgb(0xfafafa))
            .font_family("Geist")
            .child(
                v_flex()
                    .id(("settings-scroll", self.group))
                    .size_full()
                    .overflow_y_scroll()
                    .items_center()
                    .child(
                        v_flex()
                            .flex_none()
                            .w_full()
                            .max_w(px(1030.))
                            .px(px(padding))
                            .py(px(32.))
                            .gap(px(24.))
                            .child(
                                h_flex()
                                    .justify_between()
                                    .gap_2()
                                    .child(
                                        div()
                                            .text_size(px(26.))
                                            .font_weight(FontWeight::SEMIBOLD)
                                            .child("Settings"),
                                    )
                                    .child(tabs),
                            )
                            .when(l.session_active() || l.disconnected(), |d| {
                                d.child(
                                    div()
                                        .text_size(px(15.))
                                        .text_color(rgb(0xe6be8a))
                                        .child(if l.disconnected() {
                                            "Reconnect to Lumenwing to change settings."
                                        } else if l.state["setup"]["running"] == true {
                                            "Settings unlock after setup finishes."
                                        } else {
                                            "Quit Xcode to change settings."
                                        }),
                                )
                            })
                            .child(v_flex().relative().flex_none().w_full().child(body).with_animation(
                                ("settings-in", self.group),
                                crate::launcher::page_motion(),
                                crate::launcher::page_reveal,
                            )),
                    ),
            )
    }
}
