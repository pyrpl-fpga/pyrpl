"""
Settling of the network analyzer. The FPGA averages each point in a window
that starts when the frequency is written, after a wait of sleeptimes / rbw.
The first point of a sweep, and the first one after a pause, must not be
measured while the filters still rise from zero after the excitation is
switched on.
"""

import timeit

import numpy as np
import pytest

from ..async_utils import sleep, wait
from ..hardware_modules.iq import Iq
from .test_base import TestPyrpl

# passes on the simulated (_FAKE_) Red Pitaya too
pytestmark = pytest.mark.simulation

FREQUENCY = Iq.frequency.address  # a write starts the averaging of a point
AMPLITUDE = Iq.amplitude.address


class RecordedWrites:
    """Records the register writes of a module, with their time."""

    def __init__(self, module):
        self.module = module
        self.writes = []  # (time, address, first value written)

    def __enter__(self):
        original = self.module._writes

        def recording_writes(addr, values):
            self.writes.append((timeit.default_timer(), addr, int(values[0])))
            return original(addr, values)

        object.__setattr__(self.module, "_writes", recording_writes)
        return self

    def __exit__(self, *exc_info):
        del self.module.__dict__["_writes"]

    def of(self, address):
        """(time, value) of the writes to address."""
        return [(t, value) for t, addr, value in self.writes if addr == address]


def excitation_on_times(rec):
    """Times at which the amplitude goes from zero to non-zero."""
    times, previous = [], 0
    for t, value in rec.of(AMPLITUDE):
        if value != 0 and previous == 0:
            times.append(t)
        previous = value
    return times


def first_point_after(rec, t_on):
    """(time, value) of the first point's frequency write after t_on."""
    return next((t, value) for t, value in rec.of(FREQUENCY) if t > t_on)


class TestNaSettling(TestPyrpl):
    @pytest.fixture
    def na(self):
        if self.pyrpl is None:
            pytest.skip("needs the Pyrpl application, not only a RedPitaya")
        na = self.pyrpl.networkanalyzer
        na.stop()
        old, old_trace_average = na.setup_attributes, na.trace_average
        yield na
        na.stop()
        na.setup_attributes = old
        na.trace_average = old_trace_average

    def setup_slow_scan(self, na, points=2, sleeptimes=0.5):
        """
        A scan with points long enough to measure delays: about 80 ms with a
        Red Pitaya, 1.3 s on the simulated one, whose smallest rbw is 1.2 Hz.
        """
        na.setup(
            start_freq=1e5,
            stop_freq=2e5,
            points=points,
            logscale=False,
            rbw=20,
            average_per_point=1,
            sleeptimes=sleeptimes,
            amplitude=0.01,
            input="out1",
            output_direct="off",
            auto_bandwidth=False,
            auto_amplitude=False,
            trace_average=1,
        )

    def test_sleeptimes_is_a_saved_setup_attribute(self, na):
        assert "sleeptimes" in na._setup_attributes
        assert "sleeptimes" in na._gui_attributes
        na.sleeptimes = 1.5
        assert na.sleeptimes == 1.5
        assert na.setup_attributes["sleeptimes"] == 1.5
        assert na.c["sleeptimes"] == 1.5  # saved in the config file

    @pytest.mark.parametrize("sleeptimes", [0.5, 1.5])
    def test_sleeptimes_sets_the_wait_of_the_fpga(self, na, sleeptimes):
        self.setup_slow_scan(na, sleeptimes=sleeptimes)
        with RecordedWrites(na.iq) as rec:
            na.single_async()
            sleep(0.1)  # the start of the scan writes the settings
            na.stop()
        rbw = na._current_bandwidth
        sleepcycles = rec.of(Iq._na_sleepcycles.address)[-1][1]
        averages = rec.of(Iq._na_averages.address)[-1][1]
        assert sleepcycles == int(np.round(125e6 / rbw * sleeptimes))
        assert averages == int(np.round(125e6 / rbw))
        assert na.time_per_point == pytest.approx(
            (sleeptimes + 1) / rbw / na.iq._frequency_correction, rel=1e-6
        )

    def test_first_point_waits_for_the_filters(self, na):
        self.setup_slow_scan(na)
        with RecordedWrites(na.iq) as rec:
            na.single()
        (t_on,) = excitation_on_times(rec)
        t_first, frequency_first = first_point_after(rec, t_on)
        # the excitation was switched on at the frequency of the first point
        last_frequency_before = [v for t, v in rec.of(FREQUENCY) if t < t_on][-1]
        assert last_frequency_before == frequency_first
        # after a wait of one point, the first point is off by less than 1e-5
        assert t_first - t_on > na.time_per_point
        # one frequency write per point after the excitation is on
        assert len([t for t, _ in rec.of(FREQUENCY) if t > t_on]) == na.points

    def test_point_after_a_pause_waits_for_the_filters(self, na):
        self.setup_slow_scan(na, points=3)
        time_per_point = (na.sleeptimes + na.average_per_point) / na.rbw
        with RecordedWrites(na.iq) as rec:
            result = na.single_async()
            # pause during the second point, after the settling and the first
            sleep((na.SETTLING_POINTS + 1.5) * time_per_point)
            na.pause()
            # the scan checks for a pause between points: pause longer than
            # the end of the current point
            sleep(time_per_point + 0.2)
            na.resume()
            wait(result, 30)
        _, t_resume = excitation_on_times(rec)
        t_next, _ = first_point_after(rec, t_resume)
        assert t_next - t_resume > na.time_per_point

    def test_widget_shows_sleeptimes(self, na, make_widget):
        widget = make_widget(na)
        sleeptimes_widget = widget.attribute_widgets["sleeptimes"]
        assert sleeptimes_widget.parent() is widget.groups["Averaging"]
        na.sleeptimes = 1.5
        assert sleeptimes_widget.widget.value() == pytest.approx(1.5)
