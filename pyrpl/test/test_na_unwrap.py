"""
The network analyzer can unwrap the plotted phase along the sweep
(unwrap_phase): a phase that turns several times is then shown continuous
instead of jumping by 360 deg.
"""

import numpy as np
import pytest

from .test_base import TestPyrpl

# passes on the simulated (_FAKE_) Red Pitaya too
pytestmark = pytest.mark.simulation

# a delay: the phase turns 3 times over the sweep
TURNS = 3


class TestNaUnwrap(TestPyrpl):
    @pytest.fixture
    def na(self):
        if self.pyrpl is None:
            pytest.skip("needs the Pyrpl application, not only a RedPitaya")
        na = self.pyrpl.networkanalyzer
        names = ("start_freq", "stop_freq", "points", "logscale", "unwrap_phase")
        old = {name: getattr(na, name) for name in names}
        na.setup(start_freq=1e3, stop_freq=1e6, points=1201, logscale=False, unwrap_phase=False)
        yield na
        na.current_point = 0
        na.setup(**old)

    @staticmethod
    def fake_sweep(na):
        """Fills the module with a sweep whose phase turns TURNS times."""
        phase = -np.linspace(0.0, TURNS * 360.0, na.points)
        na.data_x = na.frequencies
        na.data_avg = np.exp(1j * np.deg2rad(phase))
        na._n_valid_points = na.points
        return phase

    @staticmethod
    def plotted_phase(widget):
        """phase of the plot, from its chunks (successive chunks share a point)"""
        chunks = [chunk.getData()[1] for chunk in widget.chunks_phase]
        return np.concatenate([chunks[0]] + [chunk[1:] for chunk in chunks[1:]])

    def test_displayed_phase(self, na):
        phase = self.fake_sweep(na)
        wrapped = na.displayed_phase(na.data_avg)
        assert np.all(np.abs(wrapped) <= 180.0)
        assert wrapped == pytest.approx((phase + 180.0) % 360.0 - 180.0, abs=1e-9)
        na.unwrap_phase = True
        assert na.displayed_phase(na.data_avg) == pytest.approx(phase, abs=1e-9)
        # the export holds the phase as plotted
        names, columns = na._export_columns()
        assert names[-1] == "phase (deg)"
        assert columns[-1] == pytest.approx(phase, abs=1e-9)

    def test_widget_unwraps_the_whole_curve(self, na, make_widget):
        widget = make_widget(na)
        assert widget.attribute_widgets["unwrap_phase"].parent() is widget.groups["Setup"]
        phase = self.fake_sweep(na)
        na.current_point = 1000  # the arrows mark this point
        widget.update_point(na.points - 1, force=True)
        assert len(widget.chunks_phase) == 3  # chunks of 500 points
        assert np.all(np.abs(self.plotted_phase(widget)) <= 180.0)

        # the chunks are unwrapped together: they join without a jump of 360 deg
        na.unwrap_phase = True
        assert self.plotted_phase(widget) == pytest.approx(phase, abs=1e-9)
        assert widget.arrow_phase.pos().y() == pytest.approx(phase[999], abs=1e-9)

        # new points of a running sweep are unwrapped from the first point
        widget.update_point(na.points - 1, force=True)
        assert self.plotted_phase(widget) == pytest.approx(phase, abs=1e-9)

        na.unwrap_phase = False
        assert np.all(np.abs(self.plotted_phase(widget)) <= 180.0)
        assert abs(widget.arrow_phase.pos().y()) <= 180.0
