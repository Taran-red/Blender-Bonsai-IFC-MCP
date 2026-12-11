"""Placement maths shared by the Blender worker (blender/common.py imports numpy only inside functions)."""
import sys

import numpy as np
import pytest

from blender_mcp.state import ROOT

sys.path.insert(0, str(ROOT / "blender"))
from common import Resolver, matrix_mm, placement, rotation  # noqa: E402


def test_number_rotates_about_z():
    assert np.allclose(rotation(90) @ [1, 0, 0], [0, 1, 0])
    assert np.array_equal(rotation(90), rotation([0, 0, 90]))


def test_xyz_order_is_x_then_y_then_z():
    # About Y by -90 sends +Z to -X (a flange's axis turned to face back along a +X nozzle).
    assert np.allclose(rotation([0, -90, 0]) @ [0, 0, 1], [-1, 0, 0])
    # X then Z: +Y -> +Z (about X 90) -> +Z (about Z leaves it).
    assert np.allclose(rotation([90, 0, 90]) @ [0, 1, 0], [0, 0, 1])
    # Fixed-axis order matters: about X 90 then Z 90 sends +X to +Y; the reverse order would give +Z.
    assert np.allclose(rotation([90, 0, 90]) @ [1, 0, 0], [0, 1, 0])


def test_right_angles_are_exact():
    r = rotation([0, -90, 0])
    assert set(np.unique(r)) <= {-1.0, 0.0, 1.0}


def test_matrix_is_si_metres():
    m = matrix_mm([1500, -40, 2000], [0, 0, 90])
    assert np.allclose(m[:3, 3], [1.5, -0.04, 2.0])


def test_placement_resolves_params_and_sums():
    res = Resolver(None, {"x": 7000, "rot": -90}, {})
    m = placement(res, {"location_mm": [{"sum": [{"param": "x"}, 1100]}, 2450, 835], "rotation_deg": [0, {"param": "rot"}, 0]})
    assert np.allclose(m[:3, 3], [8.1, 2.45, 0.835])
    assert np.allclose(m[:3, :3] @ [0, 0, 1], [-1, 0, 0])
    legacy = placement(res, {"location_mm": [0, 0, 0], "rotation_z_deg": 90})
    assert np.allclose(legacy[:3, :3], rotation(90))


def test_neg_and_sum():
    res = Resolver(None, {"w": 6000, "t": 250}, {})
    assert res.value({"sum": [{"param": "w"}, {"neg": {"param": "t"}}]}) == 5750
