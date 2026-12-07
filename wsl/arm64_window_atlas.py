"""Pack independent QuartzCore windows into a single native readback."""
ATLAS_SIZE = (2048, 1600)


def pack_windows(windows, width, height):
    """Keep the foremost windows first when the available render target fills."""
    rows = []
    shelves = []
    for window in reversed(windows):
        w, h = int(window['width']), int(window['height'])
        if not 0 < w <= width or not 0 < h <= height:
            continue
        for shelf in shelves:
            y, shelf_height, x = shelf
            if h <= shelf_height and x + w <= width:
                break
        else:
            y = sum(shelf[1] for shelf in shelves)
            if y + h > height:
                continue
            shelf = [y, h, 0]
            shelves.append(shelf)
            x = 0
        shelf[2] += w
        rows.append(dict(window=window['window'], context=window['context'],
                         x=x, y=y, width=w, height=h))
    return list(reversed(rows))
