"""Composite a decoded QuartzCore commit's real rasters by its real layer tree (arm64_ca_decode). Read only; no Apple code edited.

Geometry, read from CA::Render::Layer::show 0x18de14894: position +56/+64 (88-byte block offset 40); bounds origin +72/+80 and size
+88/+96 (block 56..87); opacity byte +36 (block 20) / 255; flags u64 +40 (block 24): bit 40 masksToBounds, 43 hidden,
44 geometryFlipped; anchor from the extended block +192/+200, else (0.5, 0.5), or (0, 0) when byte +51 (block 35) bit 2 is set.
Image formats (format_opacity_at_value 0x18de0024c, format_red_component_at_value 0x18de0031c): 1 = 4 bytes with opacity in byte 3
(BGRA premultiplied: INFERRED from CA's usual storage); 9 = A8, opacity only, no color channels.

NOT drawn, and reported: transforms, backdrop/SDF/portal layers and filters, background colors, window material. A8 contents are colored by the
Texture tint (Image::show names it); the blend (coverage * tint) is inferred. Contents orientation follows CALayer
contentsAreFlipped as documented (flipped when an odd number of superlayers are geometryFlipped), which cancels the flip of the
layer's own space, so row 0 of an image is always at the screen top. Port Shmem pixels follow a 256-byte header (size field check).
Translation-only: placement = position - anchor * size, minus the parent's bounds origin.
"""
import struct


def layer_geometry(L):
    b = bytes.fromhex(L['block'])
    px, py = struct.unpack_from('<2d', b, 40); bx, by, bw, bh = struct.unpack_from('<4d', b, 56)
    f = struct.unpack_from('<Q', b, 24)[0]; ext = L.get('ext')
    if ext: ax, ay = struct.unpack('<2d', bytes.fromhex(ext['bytes192']))
    else: ax = ay = 0.0 if b[35] & 4 else 0.5
    return dict(pos=(px, py), bounds=(bx, by, bw, bh), anchor=(ax, ay), opacity=b[20] / 255,
                masks=bool(f >> 40 & 1), hidden=bool(f >> 43 & 1), flipped=bool(f >> 44 & 1))


def composite(result, read_attachment, width=None, height=None):
    """result: arm64_ca_decode.decode(...). read_attachment(att) -> bytes. Returns (premultiplied BGRA bytes, W, H, report)."""
    import numpy as np
    objs = {}; root = None
    for c in result['commands']:
        if c['op'] == 7: root = c['layer_id']
        if c['op'] == 2 and c.get('object'): objs[c['id']] = c['object']

    def resolve(o):
        return objs.get(o['ref']) if isinstance(o, dict) and 'ref' in o else o

    R = objs.get(root)
    if not R: raise ValueError('commit names no root layer object')
    g0 = layer_geometry(R); W = int(width or g0['bounds'][2]); H = int(height or g0['bounds'][3])
    if W <= 0 or H <= 0 or W * H > 7680 * 4320:
        raise ValueError(f'unsupported compositor frame size: {W}x{H}')
    out = np.zeros((H, W, 4), np.float32); report = dict(drawn=[], skipped=[])

    def pixel_source(shm):
        if not isinstance(shm, dict): return None
        if shm.get('port'):
            # Port Shmem: its size field is 256 + rowbytes * height exactly in r49 (3 of 3), so pixels follow a 256-byte header.
            data = read_attachment(shm['port']); return data[256:256 + (shm['size'] - 256)] if shm.get('size') else data[256:]
        data = shm.get('data') or {}
        if data.get('attachment'): return read_attachment(data['attachment'])
        if data.get('inline') is not None: return data['inline']
        if isinstance(data.get('data'), dict) and data['data'].get('inline') is not None: return data['data']['inline']
        return None

    def draw_image(img, rect, clip, op, flipped):
        if img.get('type') != 'Image': report['skipped'].append(f"contents {img.get('type')} not drawn"); return
        fmt, iw, ih, rb = img['format'], img['width'], img['height'], img['rowbytes'][0]
        # 1: BGRA (red byte 2, opacity byte 3); 11: RGBA (red byte 0, opacity byte 3), per format_red_component_at_value and
        # format_opacity_at_value; premultiplied INFERRED. 9: A8.
        if fmt not in (1, 9, 11): report['skipped'].append(f'image format {fmt} not drawn'); return
        bpp = 1 if fmt == 9 else 4
        # Row 0 at the screen top: CA puts row 0 at the layer's local max-y and compensates when contentsAreFlipped (odd number of
        # flipped superlayers); both flip with the same parity, so on screen row 0 is always at the top (derivation, see module doc).
        x0, y0, x1, y1 = rect; cx0, cy0, cx1, cy1 = clip
        if x1 <= x0 or y1 <= y0: return
        dx0 = max(int(np.floor(max(x0, cx0))), 0); dx1 = min(int(np.ceil(min(x1, cx1))), W)
        dy0 = max(int(np.floor(max(y0, cy0))), 0); dy1 = min(int(np.ceil(min(y1, cy1))), H)
        if dx0 >= dx1 or dy0 >= dy1: return
        if iw <= 0 or ih <= 0 or rb < iw * bpp:
            report['skipped'].append(f'image {iw}x{ih}: invalid row layout'); return
        src = pixel_source(img['shmem'])
        if src is None: report['skipped'].append(f'image {iw}x{ih}: no pixel source'); return
        if len(src) < rb * (ih - 1) + iw * bpp:
            report['skipped'].append(f'image {iw}x{ih}: truncated pixel source'); return
        xs = ((np.arange(dx0, dx1) + 0.5 - x0) / (x1 - x0) * iw).astype(int).clip(0, iw - 1)
        ys = ((y1 - (np.arange(dy0, dy1) + 0.5)) / (y1 - y0) * ih).astype(int).clip(0, ih - 1)  # image row 0 at the rect's top
        # Sample both axes before converting to float, so clipped layers only
        # allocate and convert pixels that can actually reach the frame.
        pixels = np.ndarray((ih, iw, bpp), dtype=np.uint8, buffer=src, strides=(rb, bpp, 1))
        sample = pixels[ys[:, None], xs]
        if fmt == 9:
            # A8 coverage multiplied by the decoded premultiplied tint (inferred).
            tint = img['texture'].get('extra')
            if tint: r_, g_, b_, a_ = struct.unpack('<4f', bytes.fromhex(tint)[:16])
            else: r_ = g_ = b_ = 0.0; a_ = 1.0; report['skipped'].append('A8 image without tint shown black')
            alpha = (sample.astype(np.float32) / 255) * a_
            patch = alpha * np.array([b_, g_, r_, 1], dtype=np.float32)
        else:
            patch = (sample if fmt == 1 else sample[..., [2, 1, 0, 3]]).astype(np.float32)
            patch /= 255
        patch *= op
        dst = out[H - dy1:H - dy0, dx0:dx1][::-1]  # window y up -> frame rows top-down
        dst *= 1 - patch[..., 3:4]
        dst += patch
        report['drawn'].append(f'image {iw}x{ih} fmt{fmt} -> window ({x0:.0f},{y0:.0f})-({x1:.0f},{y1:.0f}) y-up, visible rows {dy0}-{dy1}')

    def visit(L, ox, oy, ys, clip, opacity, parity):
        # (ox, oy, ys): the parent's coordinate space in window coordinates (y up): a parent point (x, y) is (ox + x, oy + ys * y).
        g = layer_geometry(L)
        if g['hidden']: return
        (px, py), (bx, by, bw, bh), (ax, ay) = g['pos'], g['bounds'], g['anchor']
        lx = px - ax * bw; ly = py - ay * bh
        wa = oy + ys * ly; wb = oy + ys * (ly + bh)
        rect = (ox + lx, min(wa, wb), ox + lx + bw, max(wa, wb))
        op = opacity * g['opacity']
        inner = clip
        if g['masks']: inner = (max(clip[0], rect[0]), max(clip[1], rect[1]), min(clip[2], rect[2]), min(clip[3], rect[3]))
        ext = L.get('ext') or {}
        if ext.get('subclass'): report['skipped'].append(f"{ext['subclass'].get('type')} layer not drawn")
        if ext.get('transform') or ext.get('sublayerTransform'): report['skipped'].append('a layer transform was ignored')
        if ext.get('array96') or ext.get('array104'): report['skipped'].append('filters not applied')
        contents = resolve(L.get('contents'))
        if contents and op > 0: draw_image(contents, rect, inner, op, parity)
        # Sublayer space: bounds origin at the layer rect's corner; flipped: y runs down from the rect's top.
        if g['flipped']: cox, coy, cs = ox + lx - bx, oy + ys * (ly + bh), -ys
        else: cox, coy, cs = ox + lx - bx, oy + ys * ly, ys
        coy -= cs * by
        for s in L.get('sublayers') or []:
            S = objs.get(s['ref'])
            if not S or S.get('type') != 'Layer': report['skipped'].append(f"sublayer {s['ref']:#x} not a decoded Layer"); continue
            visit(S, cox, coy, cs, inner, op, parity ^ g['flipped'])

    visit(R, 0.0, 0.0, 1.0, (0.0, 0.0, float(W), float(H)), 1.0, False)
    return np.clip(out * 255 + 0.5, 0, 255).astype(np.uint8).tobytes(), W, H, report
