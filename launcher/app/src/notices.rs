//! Launcher notifications. The base stack handles hover, focus, stacking and
//! timeouts. Each toast has a full-size dismiss button in the message row.
use gpui_kit::{
    base::{Toast, ToastManager, ToastMotion, ToastOptions, ToastStack, ToastStackState, ToastTransitionStatus},
    component::button::{Button, ButtonVariants as _},
    *,
};
use std::time::Duration;

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Success,
    Info,
    Warning,
    Error,
}

impl Kind {
    fn icon(self) -> (&'static str, u32) {
        match self {
            Self::Success => ("icons/circle-check.svg", 0x6ada9c),
            Self::Info => ("icons/info.svg", 0xabcdfa),
            Self::Warning => ("icons/triangle-alert.svg", 0xe6be8a),
            Self::Error => ("icons/circle-alert.svg", 0xf0a39b),
        }
    }
}

fn motion() -> ToastMotion {
    ToastMotion {
        duration: Duration::from_millis(240),
        exit_duration: Duration::from_millis(185),
        expanded_gap: px(8.),
        collapsed_peek: px(9.),
        ..ToastMotion::sonner()
    }
}

struct Notices {
    items: ToastManager<usize, (Kind, SharedString)>,
    stack: ToastStackState,
    focus: FocusHandle,
    serial: usize,
    ticking: bool,
}

// The launcher owns one window. Its dialogs and settings share the same stack.
struct Overlay(Entity<Notices>);
impl Global for Overlay {}

pub fn init(cx: &mut App) {
    let view = cx.new(|cx| Notices {
        items: ToastManager::new(motion()),
        stack: ToastStackState::default(),
        focus: cx.focus_handle().tab_stop(true),
        serial: 0,
        ticking: false,
    });
    cx.set_global(Overlay(view));
}

pub fn layer(cx: &App) -> impl IntoElement + use<> {
    deferred(div().absolute().inset_0().child(cx.global::<Overlay>().0.clone())).with_priority(32)
}

pub fn show(kind: Kind, text: impl Into<SharedString>, cx: &mut App) {
    let text = text.into();
    cx.global::<Overlay>().0.clone().update(cx, move |this, cx| {
        // Repeated clicks on Copy renew the same message.
        let existing = this
            .items
            .iter()
            .find(|(_, v, _)| v.0 == kind && v.1 == text)
            .map(|(id, _, _)| *id);
        let id = existing.unwrap_or_else(|| {
            this.serial += 1;
            this.serial
        });
        let timeout = if matches!(kind, Kind::Error | Kind::Warning) {
            8
        } else {
            4
        };
        this.items.push(
            id,
            (kind, text),
            ToastOptions {
                timeout: Some(Duration::from_secs(timeout)),
            },
            cx.background_executor().now(),
        );
        cx.notify();
        if this.ticking {
            return;
        }
        this.ticking = true;
        cx.spawn(async move |view, cx| {
            loop {
                cx.background_executor().timer(Duration::from_millis(40)).await;
                let running = view.update(cx, |this, cx| {
                    let changes = this
                        .items
                        .advance(cx.background_executor().now(), this.stack.is_expanded());
                    // An empty stack has no pointer listener to clear its hover
                    // state. Start the next stack with a fresh hit area.
                    if this.items.is_empty() {
                        this.stack = ToastStackState::default();
                    }
                    if changes.changed {
                        cx.notify();
                    }
                    this.ticking = !this.items.is_empty();
                    this.ticking
                });
                if !matches!(running, Ok(true)) {
                    break;
                }
            }
        })
        .detach();
    });
}

impl Notices {
    fn dismiss(&mut self, id: usize, cx: &mut Context<Self>) {
        if self.items.dismiss(&id, cx.background_executor().now()) {
            cx.notify();
        }
    }
}

impl Render for Notices {
    fn render(&mut self, window: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        if self.items.is_empty() {
            return div().into_any_element();
        }
        let mut stack = ToastStack::new("notices", self.stack.clone())
            .motion(motion())
            .focus_handle(self.focus.clone())
            .absolute()
            .right(px(16.))
            .top(px(60.))
            .w(px(382.))
            .max_h(window.viewport_size().height - px(76.));
        for (&id, (kind, text), phase) in self.items.visible(5) {
            let (path, color) = kind.icon();
            let closing = phase == ToastTransitionStatus::Ending;
            let close = Button::new(("dismiss", id))
                .ghost()
                .accessibility_label("Dismiss notification")
                .size(px(36.))
                .p_0()
                .rounded(px(8.))
                .child(svg().path("icons/x.svg").size(px(21.)).text_color(rgb(0xeeeeee)))
                .on_click(cx.listener(move |this, _, _, cx| {
                    cx.stop_propagation();
                    this.dismiss(id, cx);
                }));
            let toast = Toast::new(("notice", id))
                .transition_status(phase)
                .occlude()
                .relative()
                .flex()
                .items_center()
                .w_full()
                .gap(px(12.))
                .pl(px(16.))
                .pr(px(8.))
                .py(px(8.))
                .bg(rgb(0x141312))
                .border_1()
                .border_color(rgb(0x383532))
                .rounded(px(10.))
                .shadow_md()
                .child(svg().path(path).size(px(18.)).flex_none().text_color(rgb(color)))
                .child(
                    div()
                        .flex_1()
                        .min_w_0()
                        .py(px(4.))
                        .font_family("Geist")
                        .text_size(px(15.))
                        .line_height(px(21.))
                        .text_color(rgb(0xfafafa))
                        .child(text.clone()),
                )
                .child(div().flex_none().child(close))
                .on_aux_click(cx.listener(move |this, event: &ClickEvent, _, cx| {
                    if event.is_middle_click() {
                        this.dismiss(id, cx);
                    }
                }))
                .with_spring(
                    ("notice-motion", id),
                    SpringAnimation::new(SpringConfig::new(1156., 68., 1.))
                        .to(if closing { 0_f32 } else { 1. })
                        .from(0.)
                        .with_epsilon(0.002),
                    |toast, t| toast.opacity(t.clamp(0., 1.)).top(px(-10. * (1. - t))),
                );
            stack = stack.item(("notice-item", id), toast);
        }
        stack.into_any_element()
    }
}
