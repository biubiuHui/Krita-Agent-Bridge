"""Check BGRA compositing byte-for-byte without loading Krita."""
from pathlib import Path
import random
from runpy import run_path
import unittest


math_ops = run_path(str(Path(__file__).resolve().parents[1] / "krita_agent_bridge" / "pixel_math.py"))
_blend = math_ops["_blend"]
changed_pixels = math_ops["changed_pixels"]


class PaintBoundsTests(unittest.TestCase):
    def test_minimal_patch_reconstructs_exact_bytes(self):
        rng = random.Random(13)
        for stride in (1, 2, 4, 8, 16):
            for w, h in ((1, 1), (17, 1), (3, 11), (19, 12)):
                before = rng.randbytes(w * h * stride)
                self.assertIsNone(changed_pixels(before, before, w, stride))
                for count in (1, 2, 7, 30):
                    after = bytearray(before)
                    edits = rng.sample(range(len(before)), min(count, len(before)))
                    for i in edits:
                        after[i] ^= 1
                    bounds, old, new = changed_pixels(before, bytes(after), w, stride)
                    xs = [i // stride % w for i in edits]
                    ys = [i // (stride * w) for i in edits]
                    self.assertEqual(bounds, (min(xs), min(ys), max(xs)-min(xs)+1, max(ys)-min(ys)+1))
                    x, y, width, height = bounds
                    for data, expected in ((before, old), (after, new)):
                        rows = [(j * w + x) * stride for j in range(y, y + height)]
                        self.assertEqual(b"".join(data[k:k + width * stride] for k in rows), expected)


def reference(old, new, coverage, alpha):
    """Scalar reference retaining the original integer rounding and hidden colors."""
    result = bytearray(old)
    for i in range(0, len(old), 4):
        weight = 255 if coverage is None else coverage[i // 4]
        if not weight:
            continue
        if weight == 255:
            end = i + (4 if alpha == "replace" else 3)
            result[i:end] = new[i:end]
            continue
        a, b = 255 - weight, weight
        if alpha == "replace":
            a *= old[i + 3]
            b *= new[i + 3]
            result[i + 3] = (a + b + 127) // 255
        total = a + b
        if total:
            for channel in range(i, i + 3):
                result[channel] = (old[channel] * a + new[channel] * b + total // 2) // total
    return bytes(result)


class BlendTests(unittest.TestCase):
    def check_modes(self, old, new, coverage):
        for mode in ("replace", "preserve"):
            self.assertEqual(_blend(old, new, coverage, mode), reference(old, new, coverage, mode))

    def test_hidden_colors_and_rounding(self):
        mask = bytes(range(256))
        for a in (0, 1, 128, 254, 255):
            for b in (0, 1, 128, 254, 255):
                old = bytes((239, 0, 97, a)) * len(mask)
                new = bytes((1, 255, 93, b)) * len(mask)
                self.check_modes(old, new, mask)

    def test_uniform_blocks(self):
        old = bytes((5, 9, 11, 0)) * 513
        for new_alpha in (0, 1, 127, 255):
            new = bytes((37, 42, 2, new_alpha)) * 513
            self.check_modes(old, new, None)
            for value in (0, 1, 128, 254, 255):
                self.check_modes(old, new, bytes([value]) * 513)

    def test_random_and_mixed_blocks(self):
        rng = random.Random(42)
        mask = bytes(128) + bytes([255]) * 128 + bytes([128]) * 128 + rng.randbytes(513)
        for length in (1, 63, 64, 65, 257, len(mask)):
            old = rng.randbytes(4 * length)
            new = rng.randbytes(4 * length)
            self.check_modes(old, new, mask[:length])
            self.check_modes(old, new, rng.randbytes(length))
            self.check_modes(old, old, rng.randbytes(length))
            opaque_old, opaque_new = bytearray(old), bytearray(new)
            opaque_old[3::4] = opaque_new[3::4] = bytes([255]) * length
            self.check_modes(bytes(opaque_old), bytes(opaque_new), rng.randbytes(length))


if __name__ == "__main__":
    unittest.main()
