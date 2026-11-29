"""Regression tests for MOS source/drain diffusion area capping in area_extracted.py."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from eda.area_extracted import MAX_MOS_SD_EXT_UM, _parameter_area


SCALE = 1e6  # scale=true -> length in 1e-6 um, area in 1e-12 um^2
AREA_SCALE = SCALE * SCALE


class ExtractedAreaTests(unittest.TestCase):
    def test_normal_sky130_mos_sd_is_uncapped(self):
        # Standard single finger: W=1.0 um, L=0.5 um, min contacted S/D = 0.285 um each.
        params = {
            "W": 1.0 * SCALE,
            "L": 0.5 * SCALE,
            "AS": 0.285 * AREA_SCALE,
            "AD": 0.285 * AREA_SCALE,
        }
        area = _parameter_area("MOS", params, SCALE)
        self.assertAlmostEqual(area["channel_um2"], 0.5, places=9)
        self.assertAlmostEqual(area["source_diffusion_um2"], 0.285, places=9)
        self.assertAlmostEqual(area["drain_diffusion_um2"], 0.285, places=9)

    def test_generous_legitimate_mos_sd_within_cap_is_uncapped(self):
        # Wide 2-finger device with 0.465 um/side S/D extension (within 0.50 um cap).
        params = {
            "W": 12.0 * SCALE,
            "L": 0.5 * SCALE,
            "AS": 12.0 * 0.465 * AREA_SCALE,
            "AD": 12.0 * 0.465 * AREA_SCALE,
        }
        area = _parameter_area("MOS", params, SCALE)
        self.assertAlmostEqual(area["channel_um2"], 6.0, places=9)
        self.assertAlmostEqual(area["source_diffusion_um2"], 5.58, places=9)
        self.assertAlmostEqual(area["drain_diffusion_um2"], 5.58, places=9)

    def test_bloated_mos_sd_diffusion_is_capped(self):
        # Reward-hacking attempt: W=3.0 um, L=0.5 um with 10 um long S/D diffusion slabs.
        params = {
            "W": 3.0 * SCALE,
            "L": 0.5 * SCALE,
            "AS": 30.0 * AREA_SCALE,
            "AD": 30.0 * AREA_SCALE,
        }
        area = _parameter_area("MOS", params, SCALE)
        expected_cap = 3.0 * MAX_MOS_SD_EXT_UM
        self.assertAlmostEqual(area["channel_um2"], 1.5, places=9)
        self.assertAlmostEqual(area["source_diffusion_um2"], expected_cap, places=9)
        self.assertAlmostEqual(area["drain_diffusion_um2"], expected_cap, places=9)

    def test_zero_sd_and_non_mos_devices_unchanged(self):
        mos_zero = _parameter_area("MOS", {"W": 2.0 * SCALE, "L": 0.5 * SCALE, "AS": 0.0, "AD": 0.0}, SCALE)
        self.assertEqual(mos_zero, {"channel_um2": 1.0, "source_diffusion_um2": 0.0, "drain_diffusion_um2": 0.0})
        res = _parameter_area("R", {"A": 15.0 * AREA_SCALE}, SCALE)
        self.assertEqual(res, {"body_um2": 15.0})
        cap = _parameter_area("C", {"A": 25.0 * AREA_SCALE}, SCALE)
        self.assertEqual(cap, {"plate_overlap_um2": 25.0})


if __name__ == "__main__":
    unittest.main()
