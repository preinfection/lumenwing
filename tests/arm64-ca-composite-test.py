"""Small synthetic fixtures for the decoded Core Animation compositor."""
import pathlib
import struct
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'wsl'))
from arm64_ca_composite import composite


def layer(width, height, *, x=0, y=0, anchor_zero=True, opacity=255, **extra):
    block = bytearray(88)
    block[20] = opacity
    block[35] = 4 if anchor_zero else 0
    struct.pack_into('<6d', block, 40, x, y, 0, 0, width, height)
    return dict(type='Layer', block=block.hex(), **extra)


def image(fmt, width, height, stride, data, tint=None):
    return dict(type='Image', format=fmt, width=width, height=height,
                rowbytes=[stride], shmem={'data': {'inline': data}},
                texture={'extra': tint})


def render(root, *children):
    commands = [dict(op=7, layer_id=1)]
    commands += [dict(op=2, id=i, object=obj)
                 for i, obj in enumerate((root, *children), 1)]
    return composite(dict(commands=commands), lambda att: att['data'])


class CompositeTests(unittest.TestCase):
    def test_clipped_padded_bgra_keeps_source_orientation(self):
        red = bytes((0, 0, 255, 255))
        blue = bytes((255, 0, 0, 255))
        green = bytes((0, 255, 0, 255))
        white = bytes((255, 255, 255, 255))
        child = layer(2, 2, x=-1, contents=image(1, 2, 2, 12, red+blue+b'pad!'+green+white))
        frame, w, h, report = render(layer(1, 2, sublayers=[{'ref': 2}]), child)
        self.assertEqual((w, h, frame), (1, 2, blue+white))
        self.assertFalse(report['skipped'])

    def test_rgba_and_a8_blend_in_tree_order(self):
        root = layer(1, 1, contents=image(11, 1, 1, 4, bytes((255, 0, 0, 255))),
                     sublayers=[{'ref': 2}])
        child = layer(1, 1, contents=image(9, 1, 1, 1, bytes((128,)),
                                          struct.pack('<4f', 0, 1, 0, 1).hex()))
        self.assertEqual(render(root, child)[0], bytes((0, 128, 127, 255)))

    def test_invalid_or_short_raster_preserves_other_layers(self):
        red = bytes((0, 0, 255, 255))
        for bad, reason in ((image(1, 1, 1, 3, red), 'invalid row layout'),
                            (image(1, 1, 1, 4, red[:3]), 'truncated pixel source')):
            with self.subTest(reason=reason):
                root = layer(1, 1, contents=image(1, 1, 1, 4, red), sublayers=[{'ref': 2}])
                frame, _, _, report = render(root, layer(1, 1, contents=bad))
                self.assertEqual(frame, red)
                self.assertTrue(any(reason in entry for entry in report['skipped']))

    def test_outside_layer_never_reads_attachment(self):
        child = layer(1, 1, x=1, contents=dict(
            image(1, 1, 1, 4, b''), shmem={'port': 'missing'}))
        frame, _, _, _ = render(layer(1, 1, sublayers=[{'ref': 2}]), child)
        self.assertEqual(frame, bytes(4))

    def test_invalid_frame_dimensions_are_rejected(self):
        for sizes in [(-2, 10), (100000, 100000)]:
            with self.subTest(sizes=sizes), self.assertRaisesRegex(ValueError, 'frame size'):
                render(layer(*sizes))


if __name__ == '__main__':
    unittest.main()
