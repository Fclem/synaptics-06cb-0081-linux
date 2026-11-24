"""Offline pixel tests. Does not import the vendor library, discover USB, or start IPC."""
from pathlib import Path
import importlib.util
import io
import unittest

import numpy as np

spec = importlib.util.spec_from_file_location('capture', Path(__file__).with_name('capture.py'))
capture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(capture)


class Pixels(unittest.TestCase):
    def test_burst_layout(self):
        # Build the wire image by rows, not by the decoder's reshape/axes.
        wire = bytearray()
        for burst in range(3):
            for y in range(112):
                for repeat in range(2):
                    wire.extend(b'\xff' * 8)
                    wire.extend((0 if burst == 0 else x + y + 4 * burst + 2 * repeat)
                                for x in range(112))
        expected = np.add.outer(np.arange(112), np.arange(112)) + 7
        for suffix in (b'', bytes([255]) * 120):
            np.testing.assert_array_equal(capture.decode(wire + suffix), expected)
        for bad in (None, wire[:120], wire[:-1], wire + bytes(1), wire + bytes(121)):
            with self.assertRaises(capture.Refused):
                capture.decode(bad)

    def test_ridge_coverage_and_normalization(self):
        stripes = np.tile(np.array([-40, 40], dtype=np.float32), (112, 56))
        self.assertTrue(capture.well_covered(stripes))
        self.assertEqual(capture.normalized(stripes), b'\x00\xff' * (112 * 56))
        stripes[:56, :] = 0
        self.assertFalse(capture.well_covered(stripes))
        self.assertFalse(capture.well_covered(np.full_like(stripes, 40)))

    def test_contact_requires_stability_and_lift(self):
        blank = np.zeros((112, 112), dtype=np.float32)
        touch = np.tile(np.array([-40, 40], dtype=np.float32), (112, 56))
        # A covered start, a brief touch, and a brief lift must not become
        # enrollment samples. A sustained second contact after lift must.
        sequence = ([touch] * 3 + [blank] * 3 + [touch, blank] +
                    [touch] * 4 + [blank, touch] + [blank] * 3 + [touch] * 3)
        out = io.BytesIO()
        with self.assertRaises(StopIteration):
            capture.stream(iter(sequence).__next__, blank, out)
        frame = b'F' + b'\x00\xff' * (112 * 56)
        self.assertEqual(out.getvalue(), b'R' + frame + b'U' + frame)


if __name__ == '__main__':
    unittest.main()
