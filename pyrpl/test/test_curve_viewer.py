"""Tests of the curve viewer software module."""

import pytest

from ..curvedb import CurveDB
from ..software_modules import CurveViewer

# passes on the simulated (_FAKE_) Red Pitaya too
pytestmark = pytest.mark.simulation


def test_save_params(hardware_session):
    """The parameters edited in the curve viewer are saved with the curve."""
    pyrpl = hardware_session.pyrpl
    # the configuration of the session may not load a curve viewer
    viewer = getattr(pyrpl, "curveviewer", None) or CurveViewer(pyrpl, "curveviewer")
    curve = CurveDB.create([0.0, 1.0], [2.0, 3.0], name="test_curve_viewer", a=1)
    try:
        viewer.pk = curve.pk
        assert viewer.curve_name == "test_curve_viewer"
        viewer.params = viewer.params.replace("a: 1", "a: 2")
        viewer.save_params()
        params = CurveDB.get(curve.pk).params
        assert params["a"] == 2
        assert params["name"] == "test_curve_viewer"
    finally:
        curve.delete()
