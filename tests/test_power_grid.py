"""Regression tests for Grid pitch quantization and cell indexing in power.py.

Uses lightweight stdlib-only fakes for klayout/numpy/scipy/shapely so the test
runs in the base CI environment (which has no third-party EDA dependencies).
"""
from __future__ import annotations

import importlib
import math
from pathlib import Path
import sys
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


class _FakeBox:
    def __init__(self, left=0, bottom=0, right=0, top=0, *, empty=False):
        self.left = left
        self.bottom = bottom
        self.right = right
        self.top = top
        self._empty = empty

    def __iadd__(self, other):
        if other._empty:
            return self
        if self._empty:
            self.left, self.bottom, self.right, self.top = (
                other.left, other.bottom, other.right, other.top
            )
            self._empty = False
            return self
        self.left = min(self.left, other.left)
        self.bottom = min(self.bottom, other.bottom)
        self.right = max(self.right, other.right)
        self.top = max(self.top, other.top)
        return self

    def width(self):
        return 0 if self._empty else self.right - self.left

    def height(self):
        return 0 if self._empty else self.top - self.bottom


class _FakePoint:
    def __init__(self, x, y):
        self.x, self.y = x, y


class _FakeVector:
    def __init__(self, x, y):
        self.x, self.y = x, y


class _FakeRegion:
    """Minimal rectangle-set Region implementing exact KLayout rasterize() semantics."""

    def __init__(self, rects=()):
        self._rects = list(rects)  # [(x1, y1, x2, y2)] in integer DBU

    def is_empty(self):
        return not self._rects

    def bbox(self):
        b = _FakeBox(empty=True)
        for x1, y1, x2, y2 in self._rects:
            b += _FakeBox(x1, y1, x2, y2)
        return b

    def area(self):
        return sum((x2 - x1) * (y2 - y1) for x1, y1, x2, y2 in self._rects)

    def rasterize(self, origin, step, size, nx, ny):
        # Exact overlap area per pixel [origin.x + j*step.x, +size.x] x [origin.y + i*step.y, +size.y]
        out = [[0] * nx for _ in range(ny)]
        ox, oy = origin.x, origin.y
        sx, sy = step.x, step.y
        wx, wy = size.x, size.y
        for rx1, ry1, rx2, ry2 in self._rects:
            j0 = max(0, (rx1 - ox) // sx)
            j1 = min(nx - 1, (rx2 - ox) // sx)
            i0 = max(0, (ry1 - oy) // sy)
            i1 = min(ny - 1, (ry2 - oy) // sy)
            for i in range(i0, i1 + 1):
                py1 = oy + i * sy
                py2 = py1 + wy
                oy_len = min(ry2, py2) - max(ry1, py1)
                if oy_len <= 0:
                    continue
                for j in range(j0, j1 + 1):
                    px1 = ox + j * sx
                    px2 = px1 + wx
                    ox_len = min(rx2, px2) - max(rx1, px1)
                    if ox_len > 0:
                        out[i][j] += ox_len * oy_len
        return out


class _FakeArray:
    """Minimal 2D array supporting the subset of numpy operations used in Grid.__init__."""

    def __init__(self, data):
        self.data = data
        self.ny = len(data)
        self.nx = len(data[0]) if self.ny else 0

    def __truediv__(self, scalar):
        return _FakeArray([[v / scalar for v in row] for row in self.data])

    def __gt__(self, scalar):
        return _FakeArray([[v > scalar for v in row] for row in self.data])

    def __neg__(self):
        return _FakeArray([[-v for v in row] for row in self.data])

    def sum(self):
        return sum(sum(1 if v else 0 for v in row) for row in self.data)

    def __getitem__(self, key):
        i, j = key
        return self.data[i][j]

    def __setitem__(self, mask, values):
        it = iter(values)
        for i in range(self.ny):
            for j in range(self.nx):
                if mask.data[i][j]:
                    self.data[i][j] = next(it)


def _install_fake_deps():
    kdb = types.ModuleType("klayout.db")
    kdb.Box = lambda *a, **kw: _FakeBox(*a, **kw) if a or kw else _FakeBox(empty=True)
    kdb.Point = _FakePoint
    kdb.Vector = _FakeVector
    kdb.Region = _FakeRegion
    klayout = types.ModuleType("klayout")
    klayout.db = kdb

    np_mod = types.ModuleType("numpy")
    np_mod.int64 = int
    np_mod.asarray = lambda a, dtype=float: _FakeArray([[dtype(v) for v in row] for row in a])
    np_mod.clip = lambda a, lo, hi: _FakeArray([[min(hi, max(lo, v)) for v in row] for row in a.data])
    np_mod.ones = lambda shape, dtype=int: _FakeArray([[dtype(1) for _ in range(shape[1])] for _ in range(shape[0])])
    np_mod.arange = lambda start, stop: list(range(start, stop))

    scipy_mod = types.ModuleType("scipy")
    sparse_mod = types.ModuleType("scipy.sparse")
    sparse_mod.coo_matrix = object
    csgraph_mod = types.ModuleType("scipy.sparse.csgraph")
    csgraph_mod.connected_components = lambda *a, **kw: None
    linalg_mod = types.ModuleType("scipy.sparse.linalg")
    linalg_mod.spsolve = lambda *a, **kw: None

    shapely_mod = types.ModuleType("shapely")
    geom_mod = types.ModuleType("shapely.geometry")
    geom_mod.Polygon = object
    geom_mod.MultiPolygon = object
    geom_mod.box = object
    ops_mod = types.ModuleType("shapely.ops")
    ops_mod.unary_union = object

    return {
        "klayout": klayout,
        "klayout.db": kdb,
        "numpy": np_mod,
        "scipy": scipy_mod,
        "scipy.sparse": sparse_mod,
        "scipy.sparse.csgraph": csgraph_mod,
        "scipy.sparse.linalg": linalg_mod,
        "shapely": shapely_mod,
        "shapely.geometry": geom_mod,
        "shapely.ops": ops_mod,
    }


class _FakeModel:
    def __init__(self, dbu, layer_regions):
        self.dbu = dbu
        self._regions = layer_regions

    def net_region(self, key, layer):
        return self._regions.get(layer, _FakeRegion())


def _load_power_module():
    fakes = _install_fake_deps()
    # Clear cached eda.quality.* modules so they bind cleanly to the stubs if needed.
    with mock.patch.dict(sys.modules, fakes):
        for name in list(sys.modules):
            if name == "eda.quality.power" or name.startswith("eda.quality.geom"):
                sys.modules.pop(name, None)
        return importlib.import_module("eda.quality.power")


class PowerGridQuantizationTests(unittest.TestCase):
    def _assert_far_edge_stripe_aligned(self, origin_dbu, width_dbu, height_dbu, n_layers):
        power = _load_power_module()
        ox, oy = origin_dbu
        # Place a 0.17 um (170 DBU) wide vertical stripe near the far right edge
        # plus anchor metal at the origin so bbox spans exact (width_dbu, height_dbu).
        stripe_x1 = ox + width_dbu - 200
        stripe_x2 = ox + width_dbu - 30
        stripe_y1 = oy + height_dbu - 2000
        stripe_y2 = oy + height_dbu
        anchor = (ox, oy, ox + 500, oy + 500)
        stripe = (stripe_x1, stripe_y1, stripe_x2, stripe_y2)
        layers = ["li1", "met1", "met2", "met3", "met4", "met5"][:n_layers]
        regions = {m: _FakeRegion([anchor, stripe]) for m in layers}
        tm = _FakeModel(0.001, regions)

        grid = power.Grid(tm, "rail")
        pd_int = int(round(grid.pitch / grid.dbu))
        # 1. Stored pitch must be an exact integer multiple of dbu (matching rasterize()).
        self.assertAlmostEqual(grid.pitch, pd_int * grid.dbu, places=12)
        # 2. Rasterized grid must cover the full bounding box without clipping.
        self.assertGreater(ox + grid.nx * pd_int, ox + width_dbu)
        self.assertGreater(oy + grid.ny * pd_int, oy + height_dbu)
        # 3. Querying the center of the far-edge narrow stripe must land directly
        #    on an active rasterized node (zero cumulative drift).
        cx = 0.5 * (stripe_x1 + stripe_x2) * tm.dbu
        cy = 0.5 * (stripe_y1 + stripe_y2) * tm.dbu
        i, j = grid.cell(cx, cy)
        self.assertGreaterEqual(
            grid.index["li1"][i, j], 0,
            f"Far-edge stripe missed rasterized cell at ({i}, {j}) with pitch={grid.pitch}",
        )
        self.assertGreater(grid.cov["li1"][i, j], 0.02)

    def test_far_edge_alignment_when_pitch_rounds_down(self):
        # 100.0 x 98.0 um x 5 layers -> sqrt(49000/1e6) = 0.221359 um -> rounds DOWN to 221 DBU.
        # 105.4 x 92.0 um x 5 layers -> sqrt(48484/1e6) = 0.220191 um -> rounds DOWN to 220 DBU.
        self._assert_far_edge_stripe_aligned((0, 0), 100000, 98000, 5)
        self._assert_far_edge_stripe_aligned((-100, 0), 105400, 92000, 5)

    def test_far_edge_alignment_when_pitch_rounds_up(self):
        # Mimics #35, #36, and #20 dimensions where unrounded pitch rounds UP to integer DBU.
        self._assert_far_edge_stripe_aligned((-100, 0), 101800, 88815, 5)
        self._assert_far_edge_stripe_aligned((400, 200), 127980, 97150, 4)
        self._assert_far_edge_stripe_aligned((-125, -725), 412140, 455425, 5)

    def test_exact_grid_boundary_no_float_jitter(self):
        power = _load_power_module()
        # Small net -> pitch clamped to grid_min_pitch_um = 0.1 um (pd = 100 DBU).
        # In IEEE-754 float, 0.3 / 0.1 == 2.9999999999999996 -> int(...) == 2 (wrong!).
        # Integer DBU indexing must map exact 0.3 um to cell index 3.
        regions = {"li1": _FakeRegion([(0, 0, 1000, 1000)])}
        grid = power.Grid(_FakeModel(0.001, regions), "rail")
        i, j = grid.cell(0.3, 0.3)
        self.assertEqual((i, j), (3, 3))


if __name__ == "__main__":
    unittest.main()
