//! The full-window layout, used when the window is wide. It is a port of
//! preinfection desk (remote-desk-ui/app.jsx, warm theme): the same sidebar,
//! tab bar with status strip and window buttons, page head, cards, toggle
//! rows, tables, and segmented controls.
//! Every value shown comes from the backend (`state`, `stats`).

use super::*;

pub const MIN_WIDTH: f32 = 1080.;

// app.css [data-theme=warm], plus the desk's fixed text colours.
fn main_bg() -> Hsla {
    rgb(0x151413).into()
}
fn side() -> Hsla {
    rgb(0x1b1a19).into()
}
fn raised() -> Hsla {
    rgb(0x2a2826).into()
}
fn line() -> Hsla {
    rgb(0x282624).into()
}
fn line2() -> Hsla {
    rgb(0x383532).into()
}
fn field() -> Hsla {
    rgb(0x1b1a19).into()
}
fn card_bg() -> Hsla {
    rgb(0x1e1d1c).into()
}
fn hov() -> Hsla {
    rgb(0x232220).into()
}
fn ink() -> Hsla {
    rgb(0xfafafa).into()
}
fn mute() -> Hsla {
    rgb(0xa3a3a3).into()
}
fn faint() -> Hsla {
    rgb(0x8b8b8b).into()
}
fn red_text() -> Hsla {
    rgb(0xf0a39b).into()
}

const SIDEBAR_W: f32 = 264.;
const BAR_H: f32 = 52.;
const STRIP_W: f32 = 200.;
const SEG_W: f32 = 94.;

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Page {
    Overview,
    Projects,
    Sessions,
}

impl Page {
    const ALL: [Page; 3] = [Page::Overview, Page::Projects, Page::Sessions];
    fn label(self) -> &'static str {
        match self {
            Page::Overview => "Xcode",
            Page::Projects => "Projects",
            Page::Sessions => "Sessions",
        }
    }
    fn icon(self) -> &'static str {
        match self {
            Page::Overview => "icons/hammer.svg",
            Page::Projects => "icons/folder.svg",
            Page::Sessions => "icons/clock.svg",
        }
    }
    fn filters(self) -> &'static [&'static str] {
        match self {
            Page::Overview => &[],
            Page::Projects => &["All", "This week"],
            Page::Sessions => &["All", "Ended", "Crashed"],
        }
    }
}

/// What a button does; one handler maps it to the backend call.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Do {
    Retry,
    RefreshSpace,
    PickXip,
    License,
    Setup,
    Launch,
    Show,
    Quit,
    ForceQuit,
    CancelStart,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Kind {
    Outline,
    Primary,
    Danger,
}

fn icon(path: &'static str, size: f32, color: Hsla) -> Svg {
    svg().path(path).size(px(size)).flex_none().text_color(color)
}

fn dot(size: f32, color: Hsla) -> Div {
    div().size(px(size)).flex_none().rounded_full().bg(color)
}

/// The desk's Button: rounded-md, h-9 px-4 text-sm.
fn button(id: impl Into<ElementId>, kind: Kind, enabled: bool) -> Stateful<Div> {
    let d = h_flex()
        .id(id)
        .justify_center()
        .gap_2()
        .h(px(36.))
        .px(px(16.))
        .rounded(px(6.))
        .border_1()
        .border_color(line2())
        .text_size(px(15.))
        .font_weight(FontWeight::MEDIUM);
    let d = match kind {
        Kind::Primary => d
            .bg(ink())
            .text_color(main_bg())
            .border_color(ink())
            .when(enabled, |d| d.hover(|s| s.bg(rgb(0xe1dfdc)))),
        Kind::Outline => d.text_color(ink()).when(enabled, |d| d.hover(|s| s.bg(raised()))),
        Kind::Danger => d
            .text_color(red_text())
            .when(enabled, |d| d.hover(|s| s.bg(rgb(0x3a2523)))),
    };
    if enabled {
        d.cursor_pointer().active(|s| s.opacity(0.9))
    } else {
        d.opacity(0.5)
    }
}

/// Ghost icon button, like the desk's size="icon".
pub(super) fn icon_button(id: impl Into<ElementId>, path: &'static str, size: f32, glyph: f32) -> Stateful<Div> {
    div()
        .id(id)
        .size(px(size))
        .flex_none()
        .flex()
        .items_center()
        .justify_center()
        .rounded(px(6.))
        .cursor_pointer()
        .hover(|s| s.bg(raised()))
        .child(svg().path(path).size(px(glyph)).text_color(mute()))
}

/// The desk's Switch: h-5 w-9, white track with a black knob when on.
fn switch(id: (&'static str, usize), on: bool, enabled: bool) -> Stateful<Div> {
    let knob = div()
        .absolute()
        .top(px(2.))
        .size(px(16.))
        .rounded_full()
        .bg(if on { rgb(0x151413) } else { rgb(0xe5e1da) })
        .with_animation(
            (id.0, id.1 * 2 + on as usize),
            Animation::new(std::time::Duration::from_millis(300)).with_easing(ease_out_quint()),
            move |d, t| {
                let (a, b) = if on { (2., 18.) } else { (18., 2.) };
                d.left(px(a + (b - a) * t))
            },
        );
    div()
        .id(id)
        .relative()
        .w(px(36.))
        .h(px(20.))
        .flex_none()
        .rounded_full()
        .bg(if on { ink() } else { line2() })
        .when(!enabled, |d| d.opacity(0.5))
        .child(knob)
}

fn card() -> Div {
    div()
        .relative()
        .rounded(px(8.))
        .border_1()
        .border_color(line())
        .bg(card_bg())
}

fn grow<E: Styled>(mut e: E, by: f32) -> E {
    e.style().flex_grow = Some(by);
    e.style().flex_shrink = Some(1.);
    e
}

fn text_width(window: &Window, text: &'static str, size: f32) -> f32 {
    let run = TextRun {
        len: text.len(),
        font: font("Geist"),
        color: ink(),
        background_color: None,
        underline: None,
        strikethrough: None,
    };
    window
        .text_system()
        .shape_line(text.into(), px(size), &[run], None)
        .width
        .as_f32()
}

impl Launcher {
    fn go(&mut self, page: Page, cx: &mut Context<Self>) {
        if self.preferences {
            self.preferences = false;
            cx.notify();
        }
        if page == self.page {
            return;
        }
        self.nav_gen += 1;
        self.page = page;
        self.filter = 0;
        self.seg_from = 0.;
        self.seg_to = 0.;
        self.seg_gen += 1;
        cx.notify();
    }

    fn set_filter(&mut self, ix: usize, cx: &mut Context<Self>) {
        if ix == self.filter {
            return;
        }
        self.seg_from = self.filter as f32 * SEG_W;
        self.seg_to = ix as f32 * SEG_W;
        self.seg_gen += 1;
        self.filter = ix;
        cx.notify();
    }

    fn live(&self) -> bool {
        matches!(self.status(), "starting" | "running" | "stopping")
    }

    fn run(&mut self, what: Do, window: &mut Window, cx: &mut Context<Self>) {
        match what {
            Do::Retry => {
                self.connect(window, cx);
                cx.notify();
            }
            Do::RefreshSpace => self.act("storage.refresh", Value::Null, window, cx),
            Do::PickXip => self.pick_xip(window, cx),
            Do::License => self.review_license(window, cx),
            Do::Setup => self.act("setup.run", Value::Null, window, cx),
            Do::Launch => self.act("xcode.launch", json!({}), window, cx),
            Do::Show => self.act("xcode.show", Value::Null, window, cx),
            Do::Quit => self.confirm_stop(false, window, cx),
            Do::ForceQuit => self.confirm_stop(true, window, cx),
            Do::CancelStart => self.act("xcode.stop", Value::Null, window, cx),
        }
    }

    /// The next thing to do, with its label: the same rules as the compact layout.
    fn next_step(&self) -> (&'static str, Option<Do>) {
        if self.failure.is_some() {
            return ("Try Again", Some(Do::Retry));
        }
        if self.state.is_null() {
            return ("Checking…", None);
        }
        if !self.ready() {
            if self
                .state
                .pointer("/setup/running")
                .and_then(Value::as_bool)
                .unwrap_or(false)
            {
                return ("Setting Up", None);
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
                return if self.is_busy("storage.refresh") {
                    ("Checking…", None)
                } else {
                    ("Check again", Some(Do::RefreshSpace))
                };
            }
            let has_xip = self.state.pointer("/setup/xip").is_some_and(|v| !v.is_null());
            return match next_id {
                "xcode" if !has_xip => ("Choose .xip…", Some(Do::PickXip)),
                "license" => ("Review Licence", Some(Do::License)),
                _ if self.is_busy("setup.run") => ("Set Up", None),
                _ => ("Set Up", Some(Do::Setup)),
            };
        }
        match self.status() {
            "starting" => ("Starting", None),
            "running" => ("Show Xcode", Some(Do::Show)),
            "stopping" => ("Quitting", None),
            _ if self.is_busy("xcode.launch") => ("Open Xcode", None),
            _ => ("Open Xcode", Some(Do::Launch)),
        }
    }

    fn act_button(
        &self,
        id: &'static str,
        label: &'static str,
        what: Option<Do>,
        kind: Kind,
        cx: &mut Context<Self>,
    ) -> Stateful<Div> {
        button(id, kind, what.is_some())
            .child(label)
            .when_some(what, |d, what| {
                d.on_click(cx.listener(move |this, _, window, cx| this.run(what, window, cx)))
            })
    }

    pub(super) fn wide(&mut self, reveal: f32, window: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        let width = window.viewport_size().width.as_f32();
        let target = if self.docked() { 1.0_f32 } else { 0. };
        // Animate only the reveal, keeping the log's text width stable and
        // retargeting the same spring if the user reverses direction.
        let fraction = gpui_kit::base::spring(
            "dock-reveal",
            target,
            gpui_kit::base::Spring::new(std::time::Duration::from_millis(210)).with_epsilon(0.002),
            window,
            cx,
        )
        .clamp(0., 1.);
        let full_dock = (width * 0.27).clamp(288., 416.);
        let dock = full_dock * fraction;
        let strip = STRIP_W + (full_dock - 132. - STRIP_W) * fraction;
        let side_width = SIDEBAR_W + ((width * 0.18).clamp(196., SIDEBAR_W) - SIDEBAR_W) * fraction;
        let center = match self.page {
            Page::Overview => self.overview(width - side_width - dock, cx).into_any_element(),
            Page::Projects => self.projects_page(cx).into_any_element(),
            Page::Sessions => self.sessions_page(cx).into_any_element(),
        };
        h_flex()
            .size_full()
            .items_stretch()
            .bg(main_bg())
            .text_color(ink())
            .font_family("Geist")
            .opacity(reveal)
            .child(self.sidebar(side_width, cx))
            .child(
                v_flex()
                    .relative()
                    .flex_1()
                    .min_w_0()
                    .child(self.tab_bar(strip, window, cx))
                    .child(
                        h_flex()
                            .flex_1()
                            .items_stretch()
                            .min_h_0()
                            .child(
                                v_flex()
                                    .flex_1()
                                    .min_w_0()
                                    .overflow_hidden()
                                    .relative()
                                    .child(if self.preferences {
                                        div()
                                            .flex_1()
                                            .min_h_0()
                                            .child(self.settings.clone().unwrap())
                                            .into_any_element()
                                    } else {
                                        v_flex()
                                            .flex_1()
                                            .min_h_0()
                                            .when_some(self.message(cx), |d, m| {
                                                d.child(
                                                    div()
                                                        .flex_none()
                                                        .w_full()
                                                        .max_w(px(1180.))
                                                        .mx_auto()
                                                        .px(px(32.))
                                                        .pt(px(24.))
                                                        .child(m),
                                                )
                                            })
                                            .child(
                                                div()
                                                    .id(("page", self.page as usize))
                                                    .flex_1()
                                                    .min_h_0()
                                                    .overflow_y_scroll()
                                                    .child(div().max_w(px(1180.)).mx_auto().pb(px(48.)).child(center)),
                                            )
                                            .into_any_element()
                                    })
                                    .with_animation(
                                        ("page-in", if self.preferences { 3 } else { self.page as usize }),
                                        super::page_motion(),
                                        super::page_reveal,
                                    ),
                            )
                            .when(fraction > 0., |d| {
                                d.child(
                                    v_flex()
                                        .w(px(dock))
                                        .flex_none()
                                        .overflow_hidden()
                                        .opacity(fraction)
                                        .child(
                                            v_flex().w(px(full_dock)).h_full().flex_none().child(self.log_panel(cx)),
                                        ),
                                )
                            }),
                    ),
            )
    }

    // ── Sidebar ─────────────────────────────────────────────────────────

    fn side_row(&self, id: &'static str, path: &'static str, label: &'static str, active: bool) -> Stateful<Div> {
        h_flex()
            .id(id)
            .relative()
            .h(px(40.))
            .w_full()
            .px(px(10.))
            .gap(px(10.))
            .rounded(px(6.))
            .text_size(px(15.5))
            .cursor_pointer()
            .text_color(if active { ink() } else { mute() })
            .hover(|s| s.text_color(ink()))
            .when(active, |d| {
                d.child(
                    div()
                        .absolute()
                        .left_0()
                        .top(px(10.))
                        .w(px(2.))
                        .h(px(20.))
                        .rounded_full()
                        .bg(ink()),
                )
            })
            .child(icon(path, 18., if active { ink() } else { mute() }))
            .child(div().flex_1().min_w_0().truncate().child(label))
    }

    fn sidebar(&self, width: f32, cx: &mut Context<Self>) -> impl IntoElement {
        let projects = self
            .state
            .get("projects")
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default();
        let total = projects.len();
        let open = self.str_at("/xcode/project").to_string();
        let active = self.live();
        let recent: Vec<_> = projects
            .into_iter()
            .take(8)
            .enumerate()
            .map(|(ix, p)| {
                let name = p.get("name").and_then(Value::as_str).unwrap_or("").to_string();
                let path = p.get("path").and_then(Value::as_str).unwrap_or("").to_string();
                let opened = p.get("opened").and_then(Value::as_f64).map(ago).unwrap_or_default();
                let is_open = active && name == open;
                h_flex()
                    .id(("recent", ix))
                    .relative()
                    .h(px(32.))
                    .w_full()
                    .px(px(10.))
                    .gap(px(10.))
                    .rounded(px(6.))
                    .text_size(px(15.5))
                    .cursor_pointer()
                    .text_color(if is_open { ink() } else { mute() })
                    .hover(|s| s.bg(raised()).text_color(ink()))
                    .when(is_open, |d| {
                        d.child(
                            div()
                                .absolute()
                                .left_0()
                                .top(px(10.))
                                .w(px(2.))
                                .h(px(20.))
                                .rounded_full()
                                .bg(ink()),
                        )
                    })
                    .child(dot(6., if is_open { ink() } else { rgb(0x444444).into() }))
                    .child(
                        div()
                            .flex_1()
                            .min_w_0()
                            .truncate()
                            .when(is_open, |d| d.font_weight(FontWeight::MEDIUM))
                            .child(name),
                    )
                    .child(
                        div()
                            .flex_none()
                            .text_size(px(15.))
                            .text_color(faint())
                            .child(if is_open { "now".to_string() } else { opened }),
                    )
                    .on_click(cx.listener(move |this, _, window, cx| this.open_project(path.clone(), window, cx)))
            })
            .collect();
        let open_group = self.recent_open;
        let chevron = icon("icons/chevron-right.svg", 12., faint()).with_animation(
            ("recent-chevron", open_group as usize),
            Animation::new(std::time::Duration::from_millis(300)).with_easing(ease_out_quint()),
            move |s, t| {
                let (a, b) = if open_group { (0., 90.) } else { (90., 0.) };
                s.with_transformation(Transformation::rotate(percentage((a + (b - a) * t) / 360.)))
            },
        );
        let version = {
            let v = self.str_at("/version/lumenwing");
            if v.is_empty() {
                String::new()
            } else {
                format!("Lumenwing {v}")
            }
        };

        v_flex()
            .w(px(width))
            .flex_none()
            .bg(side())
            .border_r_1()
            .border_color(line())
            .child(
                h_flex()
                    .h(px(BAR_H))
                    .flex_none()
                    .px(px(22.))
                    .window_control_area(WindowControlArea::Drag)
                    .child(logo::wordmark_crisp(px(23.), ink())),
            )
            .child(
                v_flex()
                    .id("side-body")
                    .flex_1()
                    .min_h_0()
                    .overflow_y_scroll()
                    .px(px(12.))
                    .pt(px(8.))
                    .pb(px(12.))
                    .gap(px(2.))
                    .child(
                        self.side_row(
                            "side-xcode",
                            "icons/house.svg",
                            "Home",
                            self.page == Page::Overview && !self.preferences,
                        )
                        .on_click(cx.listener(|this, _, _, cx| this.go(Page::Overview, cx))),
                    )
                    .child(
                        self.side_row("side-open", "icons/plus.svg", "Open Project…", false)
                            .on_click(cx.listener(|this, _, window, cx| this.pick_project(window, cx))),
                    )
                    .child(
                        self.side_row(
                            "side-log",
                            "icons/file-text.svg",
                            if self.docked() { "Hide log" } else { "Show log" },
                            false,
                        )
                        .on_click(cx.listener(|this, _, window, cx| this.open_log(window, cx))),
                    )
                    .child(
                        v_flex()
                            .mt(px(16.))
                            .child(
                                h_flex()
                                    .id("recent-head")
                                    .group("recent-head")
                                    .h(px(28.))
                                    .px(px(10.))
                                    .gap_1()
                                    .text_size(px(15.))
                                    .text_color(faint())
                                    .cursor_pointer()
                                    .hover(|s| s.text_color(mute()))
                                    .child(chevron)
                                    .child(div().flex_1().child("Recent"))
                                    .child(
                                        div()
                                            .invisible()
                                            .group_hover("recent-head", |s| s.visible())
                                            .child(total.to_string()),
                                    )
                                    .on_click(cx.listener(|this, _, _, cx| {
                                        this.recent_open = !this.recent_open;
                                        cx.notify();
                                    })),
                            )
                            .when(open_group, |d| {
                                d.when(total == 0, |d| {
                                    d.child(
                                        div()
                                            .px(px(10.))
                                            .py(px(6.))
                                            .text_size(px(15.))
                                            .text_color(faint())
                                            .child("Nothing yet"),
                                    )
                                })
                                .children(recent)
                            }),
                    )
                    .when(total > 0, |d| {
                        d.child(
                            h_flex()
                                .id("view-all")
                                .mt(px(8.))
                                .h(px(32.))
                                .px(px(10.))
                                .gap(px(6.))
                                .text_size(px(15.))
                                .text_color(mute())
                                .cursor_pointer()
                                .hover(|s| s.text_color(ink()))
                                .child("View all")
                                .child(icon("icons/arrow-right.svg", 14., mute()))
                                .on_click(cx.listener(|this, _, _, cx| this.go(Page::Projects, cx))),
                        )
                    }),
            )
            .child(
                h_flex()
                    .h(px(64.))
                    .flex_none()
                    .px(px(16.))
                    .gap_1()
                    .border_t_1()
                    .border_color(line())
                    .child(
                        self.side_row("side-settings", "icons/settings.svg", "Settings", self.preferences)
                            .when(self.preferences, |d| d.bg(raised()))
                            .tooltip(move |w, c| Tooltip::new(version.clone()).build(w, c))
                            .on_click(cx.listener(|this, _, w, c| {
                                if !this.state.is_null() || this.preferences {
                                    this.open_settings(w, c);
                                }
                            })),
                    ),
            )
    }

    // ── Tab bar, status strip, window buttons ───────────────────────────

    fn tab_bar(&mut self, strip: f32, window: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        // Tabs size to their text like the desk's; measure them so the underline can slide.
        let widths: Vec<f32> = Page::ALL
            .iter()
            .map(|p| 32. + 17. + 8. + text_width(window, p.label(), 15.5))
            .collect();
        let mut lefts = Vec::new();
        let mut x = 0.;
        for w in &widths {
            lefts.push(x);
            x += w;
        }
        let ix = Page::ALL.iter().position(|p| *p == self.page).unwrap_or(0);
        let target = (lefts[ix], widths[ix]);
        if self.nav_to != target.0 || self.nav_w_to != target.1 {
            if self.nav_w_to == 0. {
                // First layout: no slide.
                self.nav_from = target.0;
                self.nav_w_from = target.1;
            } else {
                self.nav_from = self.nav_to;
                self.nav_w_from = self.nav_w_to;
            }
            self.nav_to = target.0;
            self.nav_w_to = target.1;
        }
        let current = self.page;
        let prefs = self.preferences;
        let tabs = Page::ALL.into_iter().enumerate().map(|(i, page)| {
            let on = page == current && !prefs;
            h_flex()
                .id(("tab", i))
                .w(px(widths[i]))
                .h_full()
                .px(px(14.))
                .gap_2()
                .cursor_pointer()
                .text_size(px(15.5))
                .text_color(if on { ink() } else { mute() })
                .hover(|s| s.text_color(ink()))
                .child(icon(page.icon(), 17., if on { ink() } else { mute().opacity(0.6) }))
                .child(page.label())
                .on_click(cx.listener(move |this, _, _, cx| this.go(page, cx)))
        });
        let (from, to, wf, wt) = (self.nav_from, self.nav_to, self.nav_w_from, self.nav_w_to);
        let underline = div()
            .absolute()
            .bottom(px(-1.))
            .h(px(2.))
            .rounded_full()
            .bg(ink())
            .with_animation(
                ("tab-line", self.nav_gen as usize),
                Animation::new(std::time::Duration::from_millis(400)).with_easing(ease_out_quint()),
                move |d, t| d.left(px(from + (to - from) * t + 14.)).w(px(wf + (wt - wf) * t - 28.)),
            );

        let (strip_text, strip_icon, strip_color) = self.strip();

        h_flex()
            .h(px(BAR_H))
            .flex_none()
            .items_stretch()
            .border_b_1()
            .border_color(line())
            .pl(px(12.))
            .child(
                h_flex()
                    .relative()
                    .h_full()
                    .children(tabs)
                    .when(!prefs, |d| d.child(underline)),
            )
            .child(div().flex_1().h_full().window_control_area(WindowControlArea::Drag))
            .child(
                h_flex().h_full().pr(px(8.)).child(
                    icon_button(
                        "bar-log",
                        if self.docked() {
                            "icons/panel-right-close.svg"
                        } else {
                            "icons/panel-right-open.svg"
                        },
                        32.,
                        18.,
                    )
                    .tooltip(|window, cx| Tooltip::new("Toggle log panel").build(window, cx))
                    .on_click(cx.listener(|this, _, window, cx| this.open_log(window, cx))),
                ),
            )
            .child(
                h_flex()
                    .w(px(strip))
                    .flex_none()
                    .h_full()
                    .pl(px(if strip < 178. { 10. } else { 16. }))
                    .gap_2()
                    .border_l_1()
                    .border_color(line())
                    .bg(gpui_kit::hsla(0., 0., 1., 0.06))
                    .window_control_area(WindowControlArea::Drag)
                    .text_size(px(15.))
                    .font_weight(FontWeight::MEDIUM)
                    .text_color(strip_color)
                    .child(match strip_icon {
                        Some(p) => icon(p, 14., strip_color).into_any_element(),
                        None => dot(8., strip_color).into_any_element(),
                    })
                    .child(div().truncate().child(strip_text)),
            )
            .child(Self::window_buttons(window))
    }

    fn window_buttons(window: &Window) -> impl IntoElement {
        let maximized = window.is_maximized();
        let win = |id: &'static str, path: &'static str, size: f32, area: WindowControlArea, close: bool| {
            div()
                .id(id)
                .group(id)
                .w(px(44.))
                .h_full()
                .flex()
                .items_center()
                .justify_center()
                .window_control_area(area)
                .map(|d| {
                    if close {
                        d.hover(|s| s.bg(rgb(0xc42b1c)))
                    } else {
                        d.hover(|s| s.bg(raised()))
                    }
                })
                .child(
                    svg()
                        .path(path)
                        .size(px(size))
                        .text_color(mute())
                        .group_hover(id, |s| s.text_color(if close { rgb(0xffffff).into() } else { ink() })),
                )
        };
        h_flex()
            .h_full()
            .flex_none()
            .child(win("win-min", "icons/minus.svg", 16., WindowControlArea::Min, false))
            .child(win(
                "win-max",
                if maximized {
                    "icons/copy.svg"
                } else {
                    "icons/square.svg"
                },
                14.,
                WindowControlArea::Max,
                false,
            ))
            .child(win("win-close", "icons/x.svg", 16., WindowControlArea::Close, true))
    }

    pub(super) fn compact_bar(&self, reveal: f32, window: &Window, cx: &mut Context<Self>) -> impl IntoElement {
        h_flex()
            .h(px(48.))
            .flex_none()
            .pl(px(18.))
            .gap(px(8.))
            .opacity(reveal)
            .child(
                h_flex()
                    .flex_1()
                    .h_full()
                    .window_control_area(WindowControlArea::Drag)
                    .child(logo::wordmark_crisp(px(21.), cx.theme().foreground)),
            )
            .child(
                icon_button("compact-log", "icons/file-text.svg", 36., 18.)
                    .tooltip(|w, c| Tooltip::new("Log").build(w, c))
                    .on_click(cx.listener(|this, _, w, c| this.open_log(w, c))),
            )
            .child(
                h_flex()
                    .id("compact-settings")
                    .h(px(36.))
                    .px(px(10.))
                    .gap_2()
                    .rounded(px(8.))
                    .text_size(px(15.))
                    .text_color(cx.theme().foreground)
                    .child(icon(
                        if self.preferences || self.log.visible {
                            "icons/arrow-left.svg"
                        } else {
                            "icons/settings.svg"
                        },
                        18.,
                        cx.theme().foreground,
                    ))
                    .child(if self.preferences || self.log.visible {
                        "Back"
                    } else {
                        "Settings"
                    })
                    .when(!self.state.is_null() || self.preferences || self.log.visible, |d| {
                        d.cursor_pointer()
                            .hover(|s| s.bg(raised()).text_color(ink()))
                            .on_click(cx.listener(|this, _, w, c| {
                                if this.log.visible {
                                    this.open_log(w, c)
                                } else {
                                    this.open_settings(w, c)
                                }
                            }))
                    }),
            )
            .child(Self::window_buttons(window))
    }

    /// The status strip at the top right, like the desk's "Ready to connect".
    fn strip(&self) -> (&'static str, Option<&'static str>, Hsla) {
        if self.failure.is_some() {
            return ("Backend stopped", Some("icons/circle-x.svg"), red_text());
        }
        if self.state.is_null() {
            return ("Connecting", Some("icons/loader-circle.svg"), faint());
        }
        if !self.str_at("/xcode/error").is_empty() {
            return ("Session error", Some("icons/circle-x.svg"), red_text());
        }
        if !self.ready() {
            let running = self
                .state
                .pointer("/setup/running")
                .and_then(Value::as_bool)
                .unwrap_or(false);
            if !running && self.problem().is_some() {
                return ("Setup blocked", Some("icons/circle-alert.svg"), red_text());
            }
            return (
                if running { "Setting up" } else { "Setup required" },
                Some("icons/wrench.svg"),
                mute(),
            );
        }
        match self.status() {
            "starting" => ("Starting Xcode", None, ink()),
            "running" => ("Xcode is open", None, ink()),
            "stopping" => ("Quitting Xcode", None, mute()),
            "crashed" => ("Xcode stopped", Some("icons/circle-x.svg"), red_text()),
            _ => ("Ready to open", Some("icons/circle-check.svg"), ink()),
        }
    }

    // ── Page pieces ─────────────────────────────────────────────────────

    fn page_head(&self, title: &'static str, right: AnyElement) -> impl IntoElement {
        h_flex()
            .justify_between()
            .gap_4()
            .px(px(32.))
            .pt(px(28.))
            .child(div().text_size(px(26.)).font_weight(FontWeight::SEMIBOLD).child(title))
            .child(right)
    }

    fn segmented(&self, cx: &mut Context<Self>) -> impl IntoElement {
        let current = self.filter;
        let options = self.page.filters().iter().enumerate().map(|(ix, label)| {
            let on = ix == current;
            div()
                .id(("seg", ix))
                .w(px(SEG_W))
                .h_full()
                .flex()
                .items_center()
                .justify_center()
                .text_size(px(15.))
                .font_weight(FontWeight::MEDIUM)
                .cursor_pointer()
                .text_color(if on { ink() } else { mute() })
                .hover(|s| s.text_color(ink()))
                .child(*label)
                .on_click(cx.listener(move |this, _, _, cx| this.set_filter(ix, cx)))
        });
        let (from, to) = (self.seg_from, self.seg_to);
        let thumb = div()
            .absolute()
            .top_0()
            .h_full()
            .w(px(SEG_W))
            .rounded(px(6.))
            .bg(raised())
            .with_animation(
                ("seg-thumb", self.seg_gen as usize),
                Animation::new(std::time::Duration::from_millis(400)).with_easing(ease_out_quint()),
                move |d, t| d.left(px(from + (to - from) * t)),
            );
        div()
            .p(px(3.))
            .rounded(px(8.))
            .border_1()
            .border_color(line())
            .bg(field())
            .child(h_flex().relative().h(px(28.)).child(thumb).children(options))
    }

    // ── Xcode page (the desk's "This PC") ───────────────────────────────

    fn overview(&self, width: f32, cx: &mut Context<Self>) -> impl IntoElement {
        // Interpolate the header spacing while the inspector moves, so crossing
        // its compact breakpoint cannot make the title and buttons jump.
        let room = ((width - 590.) / 90.).clamp(0., 1.);
        let fit = |small: f32, large: f32| small + (large - small) * room;
        let setup = !self.state.is_null() && !self.ready();
        let running = self.state["setup"]["running"] == true;
        let (action, what) = self.next_step();
        let version = self.str_at("/version/xcode");
        let version = if version.is_empty() { "27.2" } else { version };
        let build = self.str_at("/version/build");
        let metadata = if build.is_empty() {
            "ARM64".to_string()
        } else {
            format!("Build {build}   ·   ARM64")
        };
        let (status, color) = self.status_line(cx);
        let status = if self.live() && self.str_at("/xcode/error").is_empty() {
            if self.status() == "starting" {
                phase_label(self.str_at("/xcode/phase")).to_string()
            } else {
                self.strip().0.to_string()
            }
        } else {
            status
        };
        let color = if color == cx.theme().danger { red_text() } else { mute() };
        let icon_el = match &self.icon {
            Some(path) => img(path.clone()).size(px(112.)).flex_none().into_any_element(),
            None => h_flex()
                .size(px(102.))
                .flex_none()
                .rounded(px(24.))
                .justify_center()
                .bg(raised())
                .child(icon("icons/hammer.svg", 48., mute()))
                .into_any_element(),
        };
        let actions = v_flex()
            .flex_none()
            .w(px(fit(158., 186.)))
            .gap(px(10.))
            .child(
                self.act_button("hero-next", action, what, Kind::Primary, cx)
                    .w_full()
                    .h(px(44.))
                    .rounded(px(10.))
                    .text_size(px(16.)),
            )
            .when(running, |d| {
                d.child(
                    button("cancel-setup", Kind::Outline, true)
                        .w_full()
                        .child("Cancel setup")
                        .on_click(cx.listener(|this, _, w, c| this.act("setup.cancel", Value::Null, w, c))),
                )
            })
            .when(!setup && self.ready() && !self.live() && self.failure.is_none(), |d| {
                d.child(
                    button("hero-open-project", Kind::Outline, true)
                        .h(px(42.))
                        .w_full()
                        .rounded(px(10.))
                        .child(icon("icons/folder-open.svg", 17., mute()))
                        .child("Open project")
                        .on_click(cx.listener(|this, _, w, c| this.pick_project(w, c))),
                )
            });
        let live = self.live() && self.failure.is_none();
        let header = h_flex()
            .gap(px(fit(12., 22.)))
            .px(px(fit(16., 28.)))
            .py(px(30.))
            .rounded(px(14.))
            .bg(card_bg())
            .border_1()
            .border_color(line2())
            .child(icon_el)
            .child(
                v_flex()
                    .flex_1()
                    .min_w_0()
                    .gap(px(5.))
                    .child(
                        div()
                            .text_size(px(fit(26., 32.)))
                            .font_weight(FontWeight::SEMIBOLD)
                            .child(format!("Xcode {version}")),
                    )
                    .child(div().text_size(px(15.)).text_color(mute()).child(metadata))
                    .child(
                        h_flex()
                            .mt(px(8.))
                            .gap_2()
                            .child(dot(
                                8.,
                                if self.problem().is_some() {
                                    red_text()
                                } else if self.ready() {
                                    rgb(0x88ceaa).into()
                                } else {
                                    faint()
                                },
                            ))
                            .child(
                                div()
                                    .flex_1()
                                    .truncate()
                                    .text_size(px(15.))
                                    .text_color(color)
                                    .child(status),
                            ),
                    ),
            )
            .when(!live, |d| d.child(actions));
        let progress = self.state["xcode"]["progress"].as_f64().unwrap_or(0.) as f32;
        v_flex()
            .px(px(fit(20., 32.)))
            .pt(px(30.))
            .gap(px(26.))
            .child(header)
            .when(live, |d| {
                d.when(self.status() == "starting", |d| {
                    d.child(Progress::new("wide-start").value(progress * 100.).h(px(4.)))
                })
                .child(self.session_card(cx))
            })
            .when(!self.state.is_null() && self.failure.is_none(), |d| {
                d.child(
                    v_flex()
                        .gap(px(14.))
                        .child(
                            h_flex()
                                .justify_between()
                                .child(
                                    div()
                                        .font_weight(FontWeight::SEMIBOLD)
                                        .text_size(px(20.))
                                        .child(if setup { "Setup" } else { "Quick settings" }),
                                )
                                .when(!setup, |d| {
                                    d.child(
                                        h_flex()
                                            .id("preferences-link")
                                            .gap_2()
                                            .text_size(px(15.))
                                            .text_color(mute())
                                            .cursor_pointer()
                                            .hover(|s| s.text_color(ink()))
                                            .child("All settings")
                                            .child(icon("icons/arrow-right.svg", 16., mute()))
                                            .on_click(cx.listener(|this, _, w, c| this.open_settings(w, c))),
                                    )
                                }),
                        )
                        .child(if setup {
                            self.setup_card().into_any_element()
                        } else {
                            self.toggle_card(cx).into_any_element()
                        }),
                )
            })
    }

    fn session_card(&self, cx: &mut Context<Self>) -> Div {
        let base = card().min_w_0().p(px(22.)).flex().flex_col();
        let project = self.str_at("/xcode/project");
        let project = if project.is_empty() {
            "Xcode".to_string()
        } else {
            project.to_string()
        };
        let since = self
            .state
            .pointer("/xcode/started")
            .and_then(Value::as_f64)
            .map(|t| format!("for {}", duration(now_ms() - t)))
            .unwrap_or_default();
        let num = |k: &str| self.stats.get(k).and_then(Value::as_f64);
        let tile = |value: String, unit: &'static str| {
            v_flex()
                .flex_1()
                .items_center()
                .py(px(8.))
                .rounded(px(6.))
                .border_1()
                .border_color(line())
                .child(div().text_size(px(16.)).font_weight(FontWeight::SEMIBOLD).child(value))
                .child(div().text_size(px(14.)).text_color(faint()).child(unit))
        };
        let dash = || "—".to_string();
        let buttons = match self.status() {
            "running" => h_flex()
                .gap_2()
                .child(
                    self.act_button("live-show", "Show Xcode", Some(Do::Show), Kind::Outline, cx)
                        .flex_1(),
                )
                .child(
                    self.act_button("live-quit", "Quit", Some(Do::Quit), Kind::Danger, cx)
                        .flex_1(),
                ),
            "starting" => h_flex().child(
                self.act_button("live-cancel", "Cancel", Some(Do::CancelStart), Kind::Danger, cx)
                    .flex_1(),
            ),
            _ => h_flex().child(
                self.act_button("live-force", "Force Quit", Some(Do::ForceQuit), Kind::Danger, cx)
                    .flex_1(),
            ),
        };
        base.child(
            div()
                .mt(px(8.))
                .text_size(px(15.))
                .font_weight(FontWeight::MEDIUM)
                .truncate()
                .child(project),
        )
        .child(div().text_size(px(15.)).text_color(faint()).child(since))
        .child(
            h_flex()
                .mt(px(16.))
                .gap_2()
                .child(tile(num("fps").map(|v| format!("{v:.0}")).unwrap_or_else(dash), "fps"))
                .child(tile(
                    num("cpu").map(|v| format!("{v:.0}")).unwrap_or_else(dash),
                    "% cpu",
                ))
                .child(tile(
                    num("memory")
                        .map(|m| format!("{:.1}", m / 1_073_741_824.))
                        .unwrap_or_else(dash),
                    "GB",
                )),
        )
        .child(div().flex_1().min_h(px(16.)))
        .child(buttons)
    }

    /// The desk's toggle rows, bound to the real settings.
    fn toggle_card(&self, cx: &mut Context<Self>) -> impl IntoElement {
        let locked =
            self.session_active() || self.state.is_null() || self.is_busy("settings.set") || self.disconnected();
        let flag = |k: &str| {
            self.state
                .pointer(&format!("/settings/{k}"))
                .and_then(Value::as_bool)
                .unwrap_or(false)
        };
        let services = flag("services");
        let items: [(&'static str, &'static str, &'static str, bool, bool); 4] = [
            (
                "icons/zap.svg",
                "Start renderer early",
                "prestart",
                flag("prestart"),
                !locked,
            ),
            (
                "icons/layers.svg",
                "Reuse build caches",
                "reuseCaches",
                flag("reuseCaches"),
                !locked,
            ),
            ("icons/server.svg", "System services", "services", services, !locked),
            (
                "icons/folder-open.svg",
                "Open and save dialogs",
                "filePanels",
                flag("filePanels"),
                !locked && services,
            ),
        ];
        let rows: Vec<_> =
            items
                .into_iter()
                .enumerate()
                .map(|(ix, (path, label, key, on, enabled))| {
                    h_flex()
                        .id(("toggle-row", ix))
                        .h(px(56.))
                        .px(px(20.))
                        .gap_3()
                        .text_size(px(15.))
                        .when(ix > 0, |d| d.border_t_1().border_color(line()))
                        .when(enabled, |d| {
                            d.cursor_pointer().hover(|s| s.bg(hov())).on_click(cx.listener(
                                move |this, _, window, cx| this.act("settings.set", json!({ key: !on }), window, cx),
                            ))
                        })
                        .child(icon(path, 18., mute()))
                        .child(div().flex_1().child(label))
                        .child(switch(("toggle", ix), on, enabled))
                })
                .collect();
        card().overflow_hidden().children(rows)
    }

    /// Setup steps in the same row style, while setup isn't finished.
    fn setup_card(&self) -> impl IntoElement {
        let steps = self
            .state
            .pointer("/setup/steps")
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default();
        let rows = steps.into_iter().enumerate().map(|(ix, s)| {
            let id = s.get("id").and_then(Value::as_str).unwrap_or("").to_string();
            let status = s.get("status").and_then(Value::as_str).unwrap_or("missing").to_string();
            let progress = s.get("progress").and_then(Value::as_f64).unwrap_or(0.);
            let error = s.get("error").and_then(Value::as_str).unwrap_or("").to_string();
            let mark = match status.as_str() {
                "done" => icon("icons/check.svg", 16., mute()).into_any_element(),
                "running" => icon("icons/loader-circle.svg", 16., ink())
                    .with_animation(
                        ("step-spin", ix),
                        Animation::new(std::time::Duration::from_millis(900)).repeat(),
                        |s, t| s.with_transformation(Transformation::rotate(percentage(t))),
                    )
                    .into_any_element(),
                "failed" => icon("icons/circle-x.svg", 16., red_text()).into_any_element(),
                "needs" => icon("icons/circle-alert.svg", 16., ink()).into_any_element(),
                "blocked" => icon("icons/circle-alert.svg", 16., red_text()).into_any_element(),
                _ => h_flex()
                    .w(px(16.))
                    .flex_none()
                    .justify_center()
                    .child(dot(6., rgb(0x444444).into()))
                    .into_any_element(),
            };
            let right = match status.as_str() {
                "running" if progress > 0. => format!("{:.0}%", progress * 100.),
                "done" => "Done".to_string(),
                "pending" | "needs" | "blocked" => s["note"].as_str().unwrap_or("").to_owned(),
                _ => String::new(),
            };
            let note = error.clone();
            h_flex()
                .id(("setup-row", ix))
                .h(px(56.))
                .px(px(20.))
                .gap_3()
                .text_size(px(15.))
                .when(ix > 0, |d| d.border_t_1().border_color(line()))
                .child(mark)
                .child(
                    div()
                        .flex_none()
                        .text_color(if status == "done" { mute() } else { ink() })
                        .child(step_label(&id)),
                )
                .child(
                    div()
                        .flex_1()
                        .min_w_0()
                        .text_size(px(15.))
                        .text_right()
                        .truncate()
                        .text_color(if status == "failed" { red_text() } else { faint() })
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
                        .hover(|s| s.bg(raised()))
                        .on_click(move |_, w, c| Self::show_issue(step_label(&id), &note, w, c))
                })
        });
        card().overflow_hidden().children(rows)
    }

    // ── Projects and Sessions (the desk's History table) ────────────────

    fn table_head(cols: &[(&'static str, f32, bool)]) -> impl IntoElement {
        h_flex()
            .px(px(20.))
            .py(px(12.))
            .gap_4()
            .border_b_1()
            .border_color(line())
            .text_size(px(15.))
            .text_color(faint())
            .children(cols.iter().map(|(label, by, right)| {
                grow(div().flex_basis(px(0.)).min_w_0(), *by)
                    .when(*right, |d| d.text_right())
                    .child(*label)
            }))
    }

    fn cell(by: f32, right: bool, color: Hsla, text: String) -> Div {
        grow(div().flex_basis(px(0.)).min_w_0().truncate().text_color(color), by)
            .when(right, |d| d.text_right())
            .child(text)
    }

    fn empty_card(text: &'static str) -> impl IntoElement {
        card()
            .h(px(160.))
            .flex()
            .items_center()
            .justify_center()
            .text_size(px(15.))
            .text_color(faint())
            .child(text)
    }

    fn projects_page(&self, cx: &mut Context<Self>) -> impl IntoElement {
        let now = now_ms();
        let week = self.filter == 1;
        let projects: Vec<Value> = self
            .state
            .get("projects")
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default()
            .into_iter()
            .filter(|p| {
                !week
                    || p.get("opened")
                        .and_then(Value::as_f64)
                        .is_some_and(|t| now - t <= 7. * 86_400_000.)
            })
            .collect();
        let open = self.str_at("/xcode/project").to_string();
        let active = self.live();
        let cols = [
            ("Name", 1.2, false),
            ("Folder", 1.8, false),
            ("Opened", 0.8, false),
            ("", 0.4, true),
        ];
        let body = if projects.is_empty() {
            Self::empty_card(if week {
                "Nothing opened this week"
            } else {
                "Projects you open show up here"
            })
            .into_any_element()
        } else {
            let rows: Vec<_> = projects
                .into_iter()
                .enumerate()
                .map(|(ix, p)| {
                    let name = p.get("name").and_then(Value::as_str).unwrap_or("").to_string();
                    let path = p.get("path").and_then(Value::as_str).unwrap_or("").to_string();
                    let id = p.get("id").and_then(Value::as_str).unwrap_or("").to_string();
                    let opened = p.get("opened").and_then(Value::as_f64).map(ago).unwrap_or_default();
                    let is_open = active && name == open;
                    let open_path = path.clone();
                    h_flex()
                        .id(("project", ix))
                        .group("project")
                        .h(px(44.))
                        .px(px(14.))
                        .gap_4()
                        .rounded(px(6.))
                        .text_size(px(15.))
                        .cursor_pointer()
                        .hover(|s| s.bg(raised()))
                        .child(Self::cell(1.2, false, ink(), name))
                        .child(Self::cell(1.8, false, mute(), short_path(&path)))
                        .child(Self::cell(
                            0.8,
                            false,
                            mute(),
                            if is_open { "Open now".into() } else { opened },
                        ))
                        .child(
                            grow(h_flex().flex_basis(px(0.)).justify_end(), 0.4).child(
                                div().invisible().group_hover("project", |s| s.visible()).child(
                                    icon_button(("project-remove", ix), "icons/x.svg", 28., 14.)
                                        .tooltip(|window, cx| Tooltip::new("Remove from Recent").build(window, cx))
                                        .on_click(cx.listener(move |this, _, window, cx| {
                                            cx.stop_propagation();
                                            this.act("projects.remove", json!({ "id": id }), window, cx);
                                        })),
                                ),
                            ),
                        )
                        .on_click(cx.listener(move |this, _, window, cx| {
                            if is_open {
                                this.act("xcode.show", Value::Null, window, cx);
                            } else {
                                this.open_project(open_path.clone(), window, cx);
                            }
                        }))
                })
                .collect();
            card()
                .overflow_hidden()
                .child(Self::table_head(&cols))
                .child(v_flex().p(px(6.)).children(rows))
                .into_any_element()
        };
        v_flex()
            .child(self.page_head("Projects", self.segmented(cx).into_any_element()))
            .child(div().px(px(32.)).pt(px(24.)).child(body))
    }

    fn sessions_page(&self, cx: &mut Context<Self>) -> impl IntoElement {
        let all = self
            .state
            .get("runs")
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default();
        let n = all.len();
        let filter = self.filter;
        let runs: Vec<Value> = all
            .into_iter()
            .filter(|r| {
                let crashed = r.get("end").and_then(Value::as_str) == Some("crashed");
                match filter {
                    1 => !crashed,
                    2 => crashed,
                    _ => true,
                }
            })
            .collect();
        let cols = [
            ("Project", 1.4, false),
            ("When", 1.0, false),
            ("Length", 0.9, false),
            ("End", 0.6, true),
        ];
        let body = if runs.is_empty() {
            Self::empty_card(if n == 0 { "No sessions yet" } else { "No sessions match" }).into_any_element()
        } else {
            let rows: Vec<_> = runs
                .into_iter()
                .enumerate()
                .map(|(ix, r)| {
                    let project = r
                        .get("project")
                        .and_then(Value::as_str)
                        .filter(|s| !s.is_empty())
                        .unwrap_or("Xcode")
                        .to_string();
                    let started = r.get("started").and_then(Value::as_f64);
                    let ended = r.get("ended").and_then(Value::as_f64);
                    let run = r["id"].as_str().map(str::to_owned);
                    let crashed = r.get("end").and_then(Value::as_str) == Some("crashed");
                    let length = match (started, ended) {
                        (Some(a), Some(b)) => duration(b - a),
                        _ => String::new(),
                    };
                    h_flex()
                        .id(("run", ix))
                        .h(px(44.))
                        .px(px(14.))
                        .gap_4()
                        .rounded(px(6.))
                        .text_size(px(15.))
                        .cursor_pointer()
                        .hover(|s| s.bg(raised()))
                        .child(Self::cell(1.4, false, ink(), project))
                        .child(Self::cell(1.0, false, mute(), started.map(ago).unwrap_or_default()))
                        .child(Self::cell(0.9, false, mute(), length))
                        .child(Self::cell(
                            0.6,
                            true,
                            if crashed { red_text() } else { ink() },
                            if crashed { "Crashed".into() } else { "Ended".into() },
                        ))
                        .on_click(cx.listener(move |this, _, window, cx| this.select_log(run.clone(), window, cx)))
                })
                .collect();
            card()
                .overflow_hidden()
                .child(Self::table_head(&cols))
                .child(v_flex().p(px(6.)).children(rows))
                .into_any_element()
        };
        v_flex()
            .child(self.page_head("Sessions", self.segmented(cx).into_any_element()))
            .child(div().px(px(32.)).pt(px(24.)).child(body))
    }
}
