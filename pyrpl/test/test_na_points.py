"""
The number of points of the network analyzer is limited so that successive
frequencies differ by at least the resolution of the frequency register:
finer steps would only repeat frequencies.
"""

import numpy as np
import pytest

from .test_base import TestPyrpl

# passes on the simulated (_FAKE_) Red Pitaya too
pytestmark = pytest.mark.simulation


class TestNaPoints(TestPyrpl):
    @pytest.fixture
    def na(self):
        if self.pyrpl is None:
            pytest.skip("needs the Pyrpl application, not only a RedPitaya")
        na = self.pyrpl.networkanalyzer
        names = ("start_freq", "stop_freq", "points", "logscale")
        old = {name: getattr(na, name) for name in names}
        yield na
        na.setup(**old)

    def test_resolution_is_the_frequency_register_step(self, na):
        assert na.frequency_resolution == pytest.approx(125e6 / 2**32 * na.iq._frequency_correction)

    def test_narrow_linear_span_limits_points(self, na):
        na.setup(start_freq=37990, stop_freq=38010, points=1001, logscale=False)
        expected = int(20 / na.frequency_resolution) + 1  # 688
        assert na.max_points == expected
        assert na.points == expected
        assert len(np.unique(na.frequencies)) == na.points

    def test_reversed_span_gives_the_same_limit(self, na):
        na.setup(start_freq=38010, stop_freq=37990, points=1001, logscale=False)
        assert na.points == int(20 / na.frequency_resolution) + 1

    def test_narrow_log_span_limits_points(self, na):
        na.setup(start_freq=38000, stop_freq=38020, points=1001, logscale=True)
        assert na.points == na.max_points < 1001
        assert len(np.unique(na.frequencies)) == na.points

    def test_points_within_the_limit_are_kept(self, na):
        na.setup(start_freq=1e3, stop_freq=1e6, points=1001, logscale=True)
        assert na.points == 1001
        na.setup(start_freq=37990, stop_freq=38010, points=201, logscale=False)
        assert na.points == 201

    def test_zero_span_has_no_limit(self, na):
        na.setup(start_freq=38000, stop_freq=38000, points=5000)
        assert na.points == 5000

    def test_setting_points_alone_is_limited(self, na):
        na.setup(start_freq=37990, stop_freq=38010, points=101, logscale=False)
        na.points = 5000
        assert na.points == na.max_points

    def test_limit_uses_the_new_span_whatever_the_order(self, na):
        # setup() sets points before logscale: the limit must not use the old
        # (narrow, logarithmic) span
        na.setup(start_freq=38000, stop_freq=38020, points=10, logscale=True)
        na.setup(logscale=False, points=5001, start_freq=1e3, stop_freq=1e6)
        assert na.points == 5001

    def test_widget_shows_and_enforces_the_limit(self, na, make_widget):
        na.setup(start_freq=1e3, stop_freq=1e6, points=1001, logscale=False)
        widget = make_widget(na)
        points_widget = widget.attribute_widgets["points"]
        assert points_widget.label.text() == "points"

        na.setup(start_freq=37990, stop_freq=38010, logscale=False)
        max_points = na.max_points
        assert points_widget.widget.maximum == max_points
        assert points_widget.label.text() == f"points (max {max_points})"
        assert points_widget.widget.value() == max_points  # was reduced from 1001

        # typing a larger number: the spinbox saturates it at the limit
        spinbox = points_widget.widget
        spinbox.line.setText(str(max_points + 1000))
        spinbox.line.setModified(True)
        spinbox.line.editingFinished.emit()
        assert spinbox.value() == max_points
        assert na.points == max_points

        na.setup(start_freq=1e3, stop_freq=1e6)  # wide span: limit far away
        assert points_widget.label.text() == "points"
