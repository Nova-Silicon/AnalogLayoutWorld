"""Regression tests for symmetric MOS S+D diffusion capping in KLayout and Magic area extractors."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from eda.area_extracted import MAX_MOS_SD_EXT_UM, _parameter_area
from eda.area_magic_extracted import (
    MAX_MOS_SD_EXT_UM as MAGIC_MAX_MOS_SD_EXT_UM,
    _REQUIRED_COMMANDS,
    measure_extracted_area,
)


SCALE = 1e6  # scale=true -> length in 1e-6 um, area in 1e-12 um^2
AREA_SCALE = SCALE * SCALE


class ExtractedAreaTests(unittest.TestCase):
    def test_cap_constants_match_across_backends(self):
        self.assertEqual(MAX_MOS_SD_EXT_UM, 0.50)
        self.assertEqual(MAGIC_MAX_MOS_SD_EXT_UM, MAX_MOS_SD_EXT_UM)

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
        self.assertAlmostEqual(area["sd_diffusion_um2"], 0.57, places=9)

    def test_asymmetric_mos_within_total_cap_is_uncapped(self):
        # Asymmetric S/D (0.20 + 0.70 = 0.90 <= 1.00 um) stays uncapped.
        params = {
            "W": 1.0 * SCALE,
            "L": 0.5 * SCALE,
            "AS": 0.20 * AREA_SCALE,
            "AD": 0.70 * AREA_SCALE,
        }
        area = _parameter_area("MOS", params, SCALE)
        self.assertAlmostEqual(area["channel_um2"], 0.5, places=9)
        self.assertAlmostEqual(area["sd_diffusion_um2"], 0.90, places=9)

    def test_bloated_mos_sd_diffusion_is_capped(self):
        # Reward-hacking attempt: W=3.0 um, L=0.5 um with 10 um long S/D diffusion slabs.
        params = {
            "W": 3.0 * SCALE,
            "L": 0.5 * SCALE,
            "AS": 30.0 * AREA_SCALE,
            "AD": 30.0 * AREA_SCALE,
        }
        area = _parameter_area("MOS", params, SCALE)
        expected_cap = 2.0 * MAX_MOS_SD_EXT_UM * 3.0
        self.assertAlmostEqual(area["channel_um2"], 1.5, places=9)
        self.assertAlmostEqual(area["sd_diffusion_um2"], expected_cap, places=9)

    def test_hierarchical_mos_matches_flat_physical_dimensions(self):
        child = {"W": SCALE, "L": 0.15 * SCALE,
                 "AS": 0.75 * AREA_SCALE, "AD": 0.75 * AREA_SCALE}
        # Shrinking the cell takes its diffusion below the physical cap.
        for mag, expected in ((0.5, 0.4125), (1.0, 1.15), (2.0, 2.6)):
            with self.subTest(mag=mag):
                flat = {k: v * (mag if k in ("W", "L") else mag**2) for k, v in child.items()}
                terms = _parameter_area("MOS", child, SCALE, hierarchy_mag2=mag**2)
                self.assertEqual(terms, _parameter_area("MOS", flat, SCALE))
                self.assertAlmostEqual(sum(terms.values()), expected)

    def test_passive_area_scales_once_with_hierarchy(self):
        for kind in ("R", "C"):
            terms = _parameter_area(kind, {"A": 2 * AREA_SCALE}, SCALE, hierarchy_mag2=4)
            self.assertEqual(sum(terms.values()), 8.0)

    def test_parallel_mos_mirror_orientation_invariance(self):
        # Two equivalent W=1.0 um, L=0.5 um parallel MOS devices with asymmetric S/D.
        # Under KLayout 0.30.12 (#2494) or S==D parallel devices, mirroring one device
        # redistributes combined AS and AD while keeping AS+AD invariant.
        for d_short, d_long, expected_sd in (
            (0.20, 0.80, 2.00),  # total 2.00 == cap 2.00 (old per-side cap gave 1.40 vs 2.00)
            (0.25, 1.00, 2.00),  # total 2.50 > cap 2.00 (old per-side cap gave 1.50 vs 2.00)
            (0.15, 0.65, 1.60),  # total 1.60 < cap 2.00 (old per-side cap gave 1.30 vs 1.60)
        ):
            same_orientation = {
                "W": 2.0 * SCALE,
                "L": 0.5 * SCALE,
                "AS": (d_short + d_short) * AREA_SCALE,
                "AD": (d_long + d_long) * AREA_SCALE,
            }
            mirrored_second = {
                "W": 2.0 * SCALE,
                "L": 0.5 * SCALE,
                "AS": (d_short + d_long) * AREA_SCALE,
                "AD": (d_long + d_short) * AREA_SCALE,
            }
            swapped_both = {
                "W": 2.0 * SCALE,
                "L": 0.5 * SCALE,
                "AS": (d_long + d_long) * AREA_SCALE,
                "AD": (d_short + d_short) * AREA_SCALE,
            }
            a = _parameter_area("MOS", same_orientation, SCALE)
            b = _parameter_area("MOS", mirrored_second, SCALE)
            c = _parameter_area("MOS", swapped_both, SCALE)
            self.assertEqual(a, b)
            self.assertEqual(a, c)
            self.assertAlmostEqual(a["sd_diffusion_um2"], expected_sd, places=9)

    def test_zero_sd_and_non_mos_devices_unchanged(self):
        mos_zero = _parameter_area("MOS", {"W": 2.0 * SCALE, "L": 0.5 * SCALE, "AS": 0.0, "AD": 0.0}, SCALE)
        self.assertEqual(mos_zero, {"channel_um2": 1.0, "sd_diffusion_um2": 0.0})
        res = _parameter_area("R", {"A": 15.0 * AREA_SCALE}, SCALE)
        self.assertEqual(res, {"body_um2": 15.0})
        cap = _parameter_area("C", {"A": 25.0 * AREA_SCALE}, SCALE)
        self.assertEqual(cap, {"plate_overlap_um2": 25.0})

    def test_magic_extractor_symmetric_cap_and_orientation_invariance(self):
        script_text = "\n".join(_REQUIRED_COMMANDS) + "\next2spice -o extracted.spice top\n"
        spice_a = "\n".join([
            "* NGSPICE file created from top.ext - technology: sky130A",
            ".subckt top in out vdd vss",
            "X0 out in vss vss sky130_fd_pr__nfet_01v8 w=1 l=0.5 as=0.285 ad=0.285",
            "X1 out in vss vss sky130_fd_pr__nfet_01v8 w=2 l=0.5 as=0.4 ad=20.0",
            "X2 in out sky130_fd_pr__cap_mim_m3_1 w=4 l=5",
            ".ends top",
            "",
        ])
        spice_b = spice_a.replace("as=0.4 ad=20.0", "as=20.0 ad=0.4")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / "extract.tcl"
            script.write_text(script_text)
            ext_a = root / "a.spice"
            ext_b = root / "b.spice"
            ext_a.write_text(spice_a)
            ext_b.write_text(spice_b)

            res_a = measure_extracted_area(ext_a, extraction_script=script, expected_top="top")
            res_b = measure_extracted_area(ext_b, extraction_script=script, expected_top="top")

        self.assertAlmostEqual(res_a["area_um2"], res_b["area_um2"], places=9)
        self.assertAlmostEqual(res_a["area_um2"], 24.07)
        self.assertAlmostEqual(res_a["extracted_area_um2"], 42.47)
        self.assertEqual(res_a["extracted_area_um2"], res_b["extracted_area_um2"])
        rows = {row["instance"]: row for row in res_a["device_rows"]}
        # X0: normal 1*0.5 + (0.285+0.285) = 1.07
        self.assertAlmostEqual(rows["X0"]["area_terms_um2"]["sd_um2"], 0.57, places=9)
        self.assertAlmostEqual(rows["X0"]["area_um2"], 1.07, places=9)
        # X1: bloated 20.4 capped to 2 * 0.50 * 2 = 2.0 -> total 1.0 + 2.0 = 3.0
        self.assertAlmostEqual(rows["X1"]["area_terms_um2"]["sd_um2"], 2.0, places=9)
        self.assertAlmostEqual(rows["X1"]["area_um2"], 3.0, places=9)
        self.assertAlmostEqual(rows["X1"]["extracted_area_um2"], 21.4)
        self.assertEqual(rows["X1"]["area_basis"], "W*L+min(AS+AD,1.00um*W)")
        # X2: MIM unchanged = 20.0
        self.assertAlmostEqual(rows["X2"]["area_um2"], 20.0, places=9)


if __name__ == "__main__":
    unittest.main()
