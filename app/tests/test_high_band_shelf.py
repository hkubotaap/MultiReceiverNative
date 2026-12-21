# Copyright (C) 2026 AMBE+2 PC reference codec contributors
# SPDX-License-Identifier: GPL-3.0-only
# See LICENSE and NOTICE.md at the project root.

"""HR-HIGHBAND-SHELF-v1, the optional rendering variant (impl/HIGH_BAND_SHELF.md).

It is not derived from the spec: the curve and the +2.5 dB height are measured from
mbelib-neo, so these tests fix the shape, the OFF-by-default contract and Python/C
agreement. They do not claim the variant matches any DVSI product (U-014).
"""
import math
import unittest

import numpy as np

from vendor.ambe2 import HIGH_BAND_GAIN, SHELF_PROFILE_ID, Decoder, Encoder, fast
from vendor.ambe2.bitio import InputInvalid
from vendor.ambe2.decoder import enhance, high_band_shelf, shelf_gain

# A flat all-voiced model at b0=60 (159.864 Hz, L=23): harmonics 1..15 sit below the
# shelf and 16..23 inside it, so one frame exercises both sides. Built here rather
# than hard-coded so the frame stays tied to the in-tree quantiser.
FRAME = Encoder().encode_model(60, np.full(23, 300.0), np.ones(23), "DIBIT36").data
ZERO = bytes(7)


def shelf_at(hz, gain=HIGH_BAND_GAIN):
    """Reference curve read straight off the definition, one frequency at a time."""
    omega = 2 * math.pi * hz / 8000
    return float(high_band_shelf(omega, 1, gain)[0])


class ShelfCurveTest(unittest.TestCase):
    def test_breakpoints(self):
        self.assertEqual(shelf_at(2000.0), 1.0)
        self.assertEqual(shelf_at(2500.0), 1.0)
        self.assertAlmostEqual(shelf_at(2750.0), 1.0 + (HIGH_BAND_GAIN - 1.0) * 0.5)
        self.assertAlmostEqual(shelf_at(3000.0), HIGH_BAND_GAIN)
        self.assertAlmostEqual(shelf_at(3300.0), HIGH_BAND_GAIN)
        self.assertAlmostEqual(shelf_at(3600.0), HIGH_BAND_GAIN)
        self.assertAlmostEqual(shelf_at(3700.0), 1.0 + (HIGH_BAND_GAIN - 1.0) * 0.5)
        self.assertEqual(shelf_at(3800.0), 1.0)
        self.assertEqual(shelf_at(3950.0), 1.0)

    def test_monotonic_and_bounded(self):
        hz = np.linspace(0, 4000, 4001)
        curve = np.array([shelf_at(x) for x in hz])
        self.assertGreaterEqual(curve.min(), 1.0)
        self.assertAlmostEqual(curve.max(), HIGH_BAND_GAIN)
        rising, falling = curve[hz <= 3000], curve[hz >= 3600]
        self.assertTrue(np.all(np.diff(rising) >= -1e-12))
        self.assertTrue(np.all(np.diff(falling) <= 1e-12))

    def test_unit_gain_is_identity(self):
        omega = 2 * math.pi * 0.025
        self.assertTrue(np.array_equal(high_band_shelf(omega, 40, 1.0), np.ones(40)))

    def test_shelf_gain_argument(self):
        self.assertEqual(shelf_gain(False), 1.0)
        self.assertEqual(shelf_gain(None), 1.0)
        self.assertEqual(shelf_gain(True), HIGH_BAND_GAIN)
        self.assertEqual(shelf_gain(2.0), 2.0)
        for bad in (0.5, 4.5, -1.0, "1.5", float("nan"), float("inf")):
            with self.assertRaises(InputInvalid):
                shelf_gain(bad)


class EnhanceTest(unittest.TestCase):
    def test_enhance_default_is_the_spec_path(self):
        M = np.linspace(400.0, 20.0, 30)
        omega, L = 2 * math.pi * 0.0199, 30
        base = enhance(M, omega, L, 75000.0)
        same = enhance(M, omega, L, 75000.0, 1.0)
        for a, b in zip(base, same):
            self.assertTrue(np.array_equal(np.atleast_1d(a), np.atleast_1d(b)))

    def test_shelf_scales_E_only(self):
        """E is multiplied by the curve; RM0 and SE stay the pre-enhancement values."""
        M = np.linspace(400.0, 20.0, 30)
        omega, L = 2 * math.pi * 0.0199, 30
        E0, SE0, RM00 = enhance(M, omega, L, 75000.0)
        E1, SE1, RM01 = enhance(M, omega, L, 75000.0, HIGH_BAND_GAIN)
        self.assertEqual((SE0, RM00), (SE1, RM01))
        self.assertTrue(np.allclose(E1 / E0, high_band_shelf(omega, L, HIGH_BAND_GAIN)))

    def test_low_harmonics_untouched(self):
        M = np.full(23, 100.0)
        omega, L = 2 * math.pi * 0.02, 23          # 160 Hz pitch: l <= 15 is below 2500 Hz
        E0, _, _ = enhance(M, omega, L, 75000.0)
        E1, _, _ = enhance(M, omega, L, 75000.0, HIGH_BAND_GAIN)
        self.assertTrue(np.array_equal(E0[:15], E1[:15]))
        self.assertGreater(E1[18] / E0[18], 1.3)


class DecoderOptionTest(unittest.TestCase):
    def frames(self, decoder):
        return np.concatenate([decoder.decode(FRAME, "DIBIT36").pcm for _ in range(6)])

    def test_default_is_off_and_unchanged(self):
        self.assertEqual(Decoder().shelf, 1.0)
        self.assertTrue(np.array_equal(self.frames(Decoder()), self.frames(Decoder(shelf=False))))

    def test_default_meta_has_no_render_profile(self):
        meta = Decoder().decode(FRAME, "DIBIT36").meta
        self.assertNotIn("render_profile", meta)
        self.assertNotIn("shelf", meta)

    def test_enabled_meta_identifies_the_variant(self):
        meta = Decoder(shelf=True).decode(FRAME, "DIBIT36").meta
        self.assertEqual(meta["render_profile"], SHELF_PROFILE_ID)
        self.assertEqual(meta["shelf"], HIGH_BAND_GAIN)
        self.assertEqual(meta["profile"], "HR-PUBLIC-ALLFRAMES-v1")

    def test_enabled_changes_the_pcm(self):
        self.assertFalse(np.array_equal(self.frames(Decoder()), self.frames(Decoder(shelf=True))))

    def test_rejects_invalid_gain(self):
        for bad in (0.5, 4.5, "x", float("nan")):
            with self.assertRaises(InputInvalid):
                Decoder(shelf=bad)

    def test_other_actions_still_render(self):
        """SILENCE goes through enhance(); REPEAT reuses the stored shelved E."""
        d = Decoder(shelf=True)
        first = d.decode(ZERO, "INFO49", declared_clean=True)
        repeat = d.decode(missing=True)
        for r in (first, repeat):
            self.assertIn(r.meta["action"], ("VOICE", "SILENCE", "REPEAT", "ZERO_TONE"))
            self.assertTrue(np.all(np.isfinite(r.pcm_float)))


@unittest.skipUnless(fast.available(), "C port not built")
class CPortTest(unittest.TestCase):
    def frames(self, decoder):
        return np.concatenate([decoder.decode(FRAME, "DIBIT36").pcm for _ in range(12)])

    def test_constant_matches_python(self):
        self.assertEqual(fast._load().ambe2_high_band_gain(), HIGH_BAND_GAIN)

    def test_default_off_matches_python(self):
        self.assertTrue(np.array_equal(self.frames(Decoder()), self.frames(fast.Decoder())))

    def test_shelf_on_matches_python(self):
        a = self.frames(Decoder(shelf=True))
        b = self.frames(fast.Decoder(shelf=True))
        self.assertEqual(int(np.abs(a.astype(int) - b.astype(int)).max()), 0)

    def test_reset_keeps_the_gain(self):
        d = fast.Decoder(shelf=True)
        d.decode(FRAME, "DIBIT36")
        d.reset()
        self.assertEqual(d.decode(FRAME, "DIBIT36").meta["shelf"], HIGH_BAND_GAIN)

    def test_rejects_invalid_gain(self):
        for bad in (0.5, 4.5, "x", float("nan")):
            with self.assertRaises(InputInvalid):
                fast.Decoder(shelf=bad)


if __name__ == "__main__":
    unittest.main()
