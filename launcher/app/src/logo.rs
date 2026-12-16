//! The Lumenwing wordmark, drawn from the original vector in `assets/header.svg`.
//!
//! The path data is read from that file at compile time and painted with GPUI
//! paths: a stroke that draws itself letter by letter, a fill that comes in
//! behind it, and a band of light that sweeps across the filled letters.

use std::sync::OnceLock;

use gpui_kit::*;

const SVG: &str = include_str!("../../../assets/header.svg");

#[derive(Clone, Copy)]
enum Seg {
    Line(f32, f32),
    Cubic(f32, f32, f32, f32, f32, f32),
}

struct Contour {
    start: (f32, f32),
    segs: Vec<Seg>,
    /// Flattened outline with cumulative length, for the drawing stroke.
    points: Vec<(f32, f32, f32)>,
    min_x: f32,
}

struct Shape {
    contours: Vec<Contour>,
    min: (f32, f32),
    size: (f32, f32),
}

fn shape() -> &'static Shape {
    static SHAPE: OnceLock<Shape> = OnceLock::new();
    SHAPE.get_or_init(|| {
        let d = SVG.split(" d=\"").nth(1).and_then(|s| s.split('"').next()).unwrap_or("");
        parse(&fix_g(d))
    })
}

/// In header.svg the "g" is a mirrored "p" with two small blocks for a tail,
/// which reads as cut off at launcher sizes. Here the stem ends in a real
/// curved descender instead, matching the bowl's left edge.
fn fix_g(d: &str) -> String {
    const STEM: &str = "M7200 200H7053V-61";
    const BLOCKS: &str = "M6896 200H7053V138H6896ZM6896 138H7016V80H6896Z";
    if !d.contains(STEM) || !d.contains(BLOCKS) {
        return d.to_string();
    }
    let hook = "M7200 40C7200 150 7160 210 7060 210H6950C6890 210 6858 182 6856 130H7000C7036 130 7053 112 7053 70V-61";
    d.replacen(BLOCKS, "", 1).replacen(STEM, hook, 1)
}

fn parse(d: &str) -> Shape {
    // Tokenise: command letters and numbers (the file uses absolute M H V L C Z).
    let mut tokens: Vec<String> = Vec::new();
    let mut num = String::new();
    for ch in d.chars() {
        if ch.is_ascii_alphabetic() {
            if !num.is_empty() {
                tokens.push(std::mem::take(&mut num));
            }
            tokens.push(ch.to_string());
        } else if ch == '-' {
            if !num.is_empty() {
                tokens.push(std::mem::take(&mut num));
            }
            num.push(ch);
        } else if ch.is_ascii_digit() || ch == '.' {
            num.push(ch);
        } else if !num.is_empty() {
            tokens.push(std::mem::take(&mut num));
        }
    }
    if !num.is_empty() {
        tokens.push(num);
    }

    let mut contours: Vec<Contour> = Vec::new();
    let (mut cx, mut cy) = (0f32, 0f32);
    let mut cmd = 'M';
    let mut i = 0;
    let n = |i: &mut usize| -> f32 {
        let v = tokens.get(*i).and_then(|t| t.parse::<f32>().ok()).unwrap_or(0.);
        *i += 1;
        v
    };
    while i < tokens.len() {
        if let Some(c) = tokens[i].chars().next().filter(|c| c.is_ascii_alphabetic()) {
            cmd = c;
            i += 1;
            if cmd == 'Z' || cmd == 'z' {
                continue;
            }
        }
        match cmd {
            'M' => {
                cx = n(&mut i);
                cy = n(&mut i);
                contours.push(Contour { start: (cx, cy), segs: Vec::new(), points: Vec::new(), min_x: cx });
                cmd = 'L';
            }
            'L' => {
                cx = n(&mut i);
                cy = n(&mut i);
                if let Some(c) = contours.last_mut() {
                    c.segs.push(Seg::Line(cx, cy));
                }
            }
            'H' => {
                cx = n(&mut i);
                if let Some(c) = contours.last_mut() {
                    c.segs.push(Seg::Line(cx, cy));
                }
            }
            'V' => {
                cy = n(&mut i);
                if let Some(c) = contours.last_mut() {
                    c.segs.push(Seg::Line(cx, cy));
                }
            }
            'C' => {
                let (a, b, c2, d2) = (n(&mut i), n(&mut i), n(&mut i), n(&mut i));
                cx = n(&mut i);
                cy = n(&mut i);
                if let Some(c) = contours.last_mut() {
                    c.segs.push(Seg::Cubic(a, b, c2, d2, cx, cy));
                }
            }
            _ => i += 1,
        }
    }

    let (mut min_x, mut min_y, mut max_x, mut max_y) = (f32::MAX, f32::MAX, f32::MIN, f32::MIN);
    for c in &mut contours {
        let mut pts = vec![c.start];
        let mut last = c.start;
        for s in &c.segs {
            match *s {
                Seg::Line(x, y) => {
                    pts.push((x, y));
                    last = (x, y);
                }
                Seg::Cubic(x1, y1, x2, y2, x, y) => {
                    for k in 1..=12 {
                        let t = k as f32 / 12.;
                        let u = 1. - t;
                        let px = u * u * u * last.0 + 3. * u * u * t * x1 + 3. * u * t * t * x2 + t * t * t * x;
                        let py = u * u * u * last.1 + 3. * u * u * t * y1 + 3. * u * t * t * y2 + t * t * t * y;
                        pts.push((px, py));
                    }
                    last = (x, y);
                }
            }
        }
        pts.push(c.start);
        let mut acc = 0.;
        let mut prev = pts[0];
        for p in pts {
            acc += ((p.0 - prev.0).powi(2) + (p.1 - prev.1).powi(2)).sqrt();
            prev = p;
            c.points.push((p.0, p.1, acc));
            min_x = min_x.min(p.0);
            max_x = max_x.max(p.0);
            min_y = min_y.min(p.1);
            max_y = max_y.max(p.1);
            c.min_x = c.min_x.min(p.0);
        }
    }
    Shape { contours, min: (min_x, min_y), size: (max_x - min_x, max_y - min_y) }
}

/// Width/height of the wordmark.
pub fn aspect() -> f32 {
    let s = shape();
    if s.size.1 > 0. { s.size.0 / s.size.1 } else { 3.5 }
}

#[derive(Clone, Copy)]
pub struct Look {
    /// 0..1: how much of the outline has been drawn.
    pub draw: f32,
    /// 0..1: opacity of the fill.
    pub fill: f32,
    pub color: Hsla,
    /// Centre of the band of light, as a fraction of the width (None = no shine).
    pub shine: Option<f32>,
    /// Fill colour under the shine.
    pub dim: Hsla,
}


/// Paints the wordmark, `height` tall, centred in `bounds`.
pub fn paint(bounds: Bounds<Pixels>, height: Pixels, look: Look, window: &mut Window) {
    let s = shape();
    if s.contours.is_empty() {
        return;
    }
    let scale = height.as_f32() / s.size.1;
    let width = s.size.0 * scale;
    let ox = bounds.origin.x.as_f32() + (bounds.size.width.as_f32() - width) / 2.;
    let oy = bounds.origin.y.as_f32() + (bounds.size.height.as_f32() - height.as_f32()) / 2.;
    let at = |x: f32, y: f32| point(px(ox + (x - s.min.0) * scale), px(oy + (y - s.min.1) * scale));

    let fill_path = || {
        let mut b = PathBuilder::fill().with_style(PathStyle::Fill(FillOptions { fill_rule: FillRule::NonZero }));
        for c in &s.contours {
            b.move_to(at(c.start.0, c.start.1));
            for seg in &c.segs {
                match *seg {
                    Seg::Line(x, y) => b.line_to(at(x, y)),
                    Seg::Cubic(x1, y1, x2, y2, x, y) => b.cubic_bezier_to(at(x, y), at(x1, y1), at(x2, y2)),
                }
            }
            b.close();
        }
        b.build().ok()
    };

    if look.fill > 0.001 {
        let base = if look.shine.is_some() { look.dim } else { look.color };
        let Some(path) = fill_path() else { return };
        window.paint_path(path.clone(), base.opacity(look.fill));
        if let Some(c) = look.shine {
            // A soft band of light: thin vertical slices of the letters, each a
            // little brighter towards the centre (smoothstep falloff, no seams).
            let half = width * 0.17;
            let centre = ox + c * width;
            let step = 1.25f32;
            let top = px(oy - 2.);
            let h = px(height.as_f32() + 4.);
            let mut x = (centre - half).max(ox);
            let end = (centre + half).min(ox + width);
            while x < end {
                let mid = x + step / 2.;
                let k = (1. - ((mid - centre).abs() / half)).clamp(0., 1.);
                let k = k * k * (3. - 2. * k);
                if k > 0.01 {
                    let mask = ContentMask { bounds: Bounds { origin: point(px(x), top), size: size(px(step), h) } };
                    let color = look.color.opacity(look.fill * k);
                    let p = path.clone();
                    window.with_content_mask(Some(mask), |window| window.paint_path(p, color));
                }
                x += step;
            }
        }
    }

    if look.draw > 0.001 && look.draw < 0.999 || (look.draw >= 0.999 && look.fill < 0.999) {
        let stroke_alpha = if look.draw >= 0.999 { 1. - look.fill } else { 1. };
        let mut b = PathBuilder::stroke(px((height.as_f32() / 26.).max(0.9))).with_style(PathStyle::Stroke(StrokeOptions {
            line_width: (height.as_f32() / 26.).max(0.9),
            line_cap: LineCap::Round,
            line_join: LineJoin::Round,
            miter_limit: 4.,
        }));
        let mut any = false;
        for c in &s.contours {
            // Letters start one after another from the left.
            let lead = (c.min_x - s.min.0) / s.size.0;
            let t = ((look.draw * 1.45 - lead * 0.45) / 1.0).clamp(0., 1.);
            if t <= 0. {
                continue;
            }
            let total = c.points.last().map(|p| p.2).unwrap_or(0.);
            let goal = total * t;
            let mut first = true;
            let mut prev = c.points[0];
            for &p in &c.points {
                if p.2 > goal {
                    let span = (p.2 - prev.2).max(0.0001);
                    let k = (goal - prev.2) / span;
                    let q = (prev.0 + (p.0 - prev.0) * k, prev.1 + (p.1 - prev.1) * k);
                    if !first {
                        b.line_to(at(q.0, q.1));
                    }
                    break;
                }
                if first {
                    b.move_to(at(p.0, p.1));
                    first = false;
                } else {
                    b.line_to(at(p.0, p.1));
                }
                prev = p;
                any = true;
            }
        }
        if any && let Ok(p) = b.build() {
            window.paint_path(p, look.color.opacity(stroke_alpha));
        }
    }
}

/// A wordmark element `height` tall that sizes itself to the logo's width.
pub fn wordmark(height: Pixels, look: Look) -> impl IntoElement {
    let w = height * aspect();
    canvas(|_, _, _| {}, move |bounds, _, window, _| paint(bounds, height, look, window)).w(w).h(height)
}

/// A capsule with continuous corners: round ends that ease into the straight
/// edges (Figma-style corner smoothing 0.6 on the long sides), instead of a
/// plain half-circle whose join with the edge shows as a slight kink.
fn capsule_points(w: f32, h: f32) -> Vec<(f32, f32)> {
    let r = h / 2.;
    let s = 0.6f32.min(((w / 2.) / r - 1.).max(0.));
    let p = (1. + s) * r;
    let arc = 90. * (1. - s);
    let asl = (arc / 2.).to_radians().sin() * r * 2f32.sqrt();
    let alpha = (90. - arc) / 2.;
    let p34 = r * (alpha / 2.).to_radians().tan();
    let beta = 45. * s;
    let c = p34 * beta.to_radians().cos();
    let d = c * beta.to_radians().tan();
    let b = (p - asl - c - d) / 3.;
    let a = 2. * b;
    // Top-left quarter, corner at (0,0): from the top edge down to (0, r).
    let mut q: Vec<(f32, f32)> = Vec::new();
    let (p0, p1, p2, p3) = ((p, 0.), (p - a, 0.), (p - a - b, 0.), (p - a - b - c, d));
    for i in 0..=16 {
        let t = i as f32 / 16.;
        let u = 1. - t;
        let f = |k0: f32, k1: f32, k2: f32, k3: f32| u * u * u * k0 + 3. * u * u * t * k1 + 3. * u * t * t * k2 + t * t * t * k3;
        q.push((f(p0.0, p1.0, p2.0, p3.0), f(p0.1, p1.1, p2.1, p3.1)));
    }
    let mut t0 = (p3.1 - r).atan2(p3.0 - r);
    if t0 > 0. {
        t0 -= std::f32::consts::TAU;
    }
    let t1 = -std::f32::consts::PI;
    for i in 1..=16 {
        let t = t0 + (t1 - t0) * i as f32 / 16.;
        q.push((r + r * t.cos(), r + r * t.sin()));
    }
    let mut left = q.clone();
    left.extend(q.iter().rev().skip(1).map(|&(x, y)| (x, h - y)));
    let mut all = left.clone();
    all.extend(left.iter().rev().map(|&(x, y)| (w - x, y)));
    all
}

pub const PILL_SIZE: (f32, f32) = (152., 36.);

fn svg_doc(view: (f32, f32, f32, f32), d: &str) -> Vec<u8> {
    format!(
        r##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="{} {} {} {}" preserveAspectRatio="none"><path fill="#fff" fill-rule="nonzero" d="{}"/></svg>"##,
        view.0, view.1, view.2, view.3, d
    )
    .into_bytes()
}

/// The capsule as SVG, so it's drawn by resvg with full-coverage anti-aliasing
/// (GPUI's own paths only get a few grey levels on a curved edge).
fn capsule_svg() -> Vec<u8> {
    let (w, h) = PILL_SIZE;
    let mut d = String::new();
    for (i, (x, y)) in capsule_points(w, h).into_iter().enumerate() {
        d.push_str(&format!("{}{:.3} {:.3}", if i == 0 { "M" } else { "L" }, x, y));
    }
    d.push('Z');
    svg_doc((0., 0., w, h), &d)
}

/// The wordmark (with the corrected g) as SVG, for the same reason.
fn wordmark_svg() -> Vec<u8> {
    let d = SVG.split(" d=\"").nth(1).and_then(|s| s.split('"').next()).unwrap_or("");
    let s = shape();
    svg_doc((s.min.0, s.min.1, s.size.0, s.size.1), &fix_g(d))
}

pub const CAPSULE: &str = "lumenwing/capsule.svg";
pub const WORDMARK: &str = "lumenwing/wordmark.svg";
/// preinfection desk's crisp play triangle (lucide's Play blurs at small sizes).
pub const PLAY: &str = "lumenwing/play.svg";
const PLAY_SVG: &str = r##"<svg xmlns="http://www.w3.org/2000/svg" width="10" height="11.5" viewBox="0 0 10 11.5"><path d="M1 0.9v9.7a.6.6 0 0 0 .9.5l7.6-4.85a.6.6 0 0 0 0-1L1.9.4A.6.6 0 0 0 1 .9Z" fill="#000"/></svg>"##;

/// The kit's icons plus the launcher's own two shapes.
pub struct Assets;

impl AssetSource for Assets {
    fn load(&self, path: &str) -> anyhow::Result<Option<std::borrow::Cow<'static, [u8]>>> {
        match path {
            CAPSULE => Ok(Some(capsule_svg().into())),
            WORDMARK => Ok(Some(wordmark_svg().into())),
            PLAY => Ok(Some(PLAY_SVG.as_bytes().into())),
            _ => match gpui_kit::assets::Assets.load(path) {
                Ok(Some(data)) => Ok(Some(data)),
                // The full Lucide set, for the icons the kit doesn't bundle by default.
                _ => gpui_kit::assets::AllAssets.load(path),
            },
        }
    }

    fn list(&self, path: &str) -> anyhow::Result<Vec<SharedString>> {
        gpui_kit::assets::Assets.list(path)
    }
}

/// A crisp static wordmark `height` tall, tinted `color`.
pub fn wordmark_crisp(height: Pixels, color: Hsla) -> impl IntoElement {
    svg().path(WORDMARK).w(height * aspect()).h(height).text_color(color)
}
