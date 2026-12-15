"""Compare recorded Xcode debugger layouts. Run in WSL with PYTHONPATH=wsl.

Only reads copies of QuartzCore transactions. This is a diagnostic scanner,
not a command stream decoder. The general decoder cannot yet read all
animation objects. Look for wide SetObject/Layer candidates, then require
decodable Layer objects, stable identities, matching layer names and links.
The interpretations of the incremental update bits are empirical. Only use
with trusted, unmodified Xcode 27.2 captures.
"""
import argparse
import hashlib
import json
import re
import struct
from pathlib import Path

from arm64_ca_composite import layer_geometry
from arm64_ca_decode import Stream


def candidates(data, parts):
    for match in re.finditer(rb'\x02.{10}\0\0\x1e', data, re.S):
        offset = match.start()
        if offset + 110 > len(data):
            continue
        uid, generation = struct.unpack_from('<QI', data, offset + 1)
        if not uid or not generation:
            continue
        stream = Stream(data, parts)
        stream.at = offset + 13
        try:
            obj = stream.obj()
            mask = stream.i32()
        except (ValueError, IndexError, OverflowError, TypeError, struct.error):
            continue
        if obj.get('type') == 'Layer':
            yield uid, generation, mask, obj


def update(nodes, changes, index):
    for uid, generation, mask, obj in changes:
        name = (obj.get('name') or {}).get('text')
        if name:
            nodes[uid] = dict(name=name, generation=generation, updates=[])
        node = nodes.get(uid)
        if not node or generation != node['generation']:
            continue
        if obj.get('sublayers'):
            node['children'] = [s['ref'] for s in obj['sublayers'] if isinstance(s, dict) and 'ref' in s]
        if not mask & 0x18:
            continue
        g = layer_geometry(obj)
        entry = dict(index=index, mask=hex(mask))
        if mask & 8:
            node['position'] = entry['position'] = g['pos']
        if mask & 16:
            node['size'] = entry['size'] = g['bounds'][2:]
        node['updates'].append(entry)


def one(iterator, label):
    rows = list(iterator)
    if len(rows) != 1:
        raise ValueError(f'Expected one {label}, got {len(rows)}')
    return rows[0]


def geometry(nodes):
    def find(name, parent=None):
        pool = nodes if parent is None else parent.get('children', [])
        return one((nodes[k] for k in pool if nodes.get(k, {}).get('name') == name), name)
    panel = find('IDEDebuggerAreaContainer')
    background = find('DVTUserInterfaceKit.DVTWorkspaceBackgroundView', panel)
    debug_view = find('IDEDebugAreaBorderedView', background)
    bar = find('DVTBorderedView_ControlledBy_IDEKit_IDEBottomBar')
    controls = find('DVTControlBar', bar)
    buttons = [nodes[k] for k in controls['children'] if nodes.get(k, {}).get('name') == 'DVTImageButton']
    buttons.sort(key=lambda b: b['position'][0])
    if len(buttons) < 5:
        raise ValueError('No recognizable debugger toolbar')
    # Second button in this Xcode layout, independently identified in the screenshots.
    button = buttons[1]
    left = sum(layer['position'][0] for layer in (bar, controls, button))
    top = sum(layer['position'][1] for layer in (bar, controls, button))
    rect = (left, top, left + button['size'][0], top + button['size'][1])
    layout = {key: {k: v for k, v in node.items() if k != 'children'} for key, node in
              (('panel',panel), ('background',background), ('debug_view',debug_view),
               ('bar',bar), ('controls',controls), ('button',button))}
    layout['button_rect_estimate'] = rect
    layout['panel_begins_at_bar_bottom'] = panel['position'][1] == bar['position'][1] + bar['size'][1]
    layout['panel_content_y'] = panel['position'][1] + background['position'][1]
    return layout


def check_pair(rows, window, number, rect):
    filtered = [r for r in rows if r.get('window') == window and r.get('event_number') == number
                and r.get('action') == 'delivered']
    if [r.get('event') for r in filtered] != ['left-down', 'left-up']:
        raise ValueError('No unique delivered press and release')
    if filtered[0]['owner'] != filtered[1]['owner']:
        raise ValueError('Press and release had different owners')
    a, b, c, d = rect
    return [dict(action=r['event'], x=r['x'], y=r['y'], when=r['at'], latency_ms=r['latency_ms'],
                 inside_estimate=a <= r['x'] < c and b <= r['y'] < d) for r in filtered]


def inspect(source, window, limit, number):
    root = source/'capture'
    header = json.loads((root/'capture-format.json').read_bytes())
    if limit >= header['valid_count']:
        raise ValueError('Requested commit beyond the valid boundary')
    nodes = {}
    for index in range(header.get('first_manifest_index', 0), limit+1):
        c = json.loads((root/f'{index}-commit.json').read_bytes())
        if index != c['index'] or c['source_epoch'] != header['source_epoch']:
            raise ValueError('Mismatched capture identity')
        if (c.get('window_mapping') or {}).get('window') != window:
            continue
        head, *parts = c['parts']
        path = root/head['file']
        if path.resolve().parent != root.resolve() or path.stat().st_size > 8*1024*1024:
            raise ValueError('Invalid stream')
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != head['sha256']:
            raise ValueError('Changed stream')
        update(nodes, candidates(raw, parts), index)
    result = geometry(nodes)
    rows = (json.loads(s) for s in (source/'input/input-log.jsonl').read_text().splitlines() if s)
    result['click'] = check_pair(rows, window, number, result['button_rect_estimate'])
    result.update(source=source.name, window=window, through=limit, event_number=number)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('window', type=int)
    parser.add_argument('through', type=int)
    parser.add_argument('event_number', type=int)
    args = parser.parse_args()
    print(json.dumps(inspect(args.source, args.window, args.through, args.event_number), indent=2))
