"""Gain optimizer of the lockbox (``lockbox.gain_optimizer``).

While the lockbox is locked in the final stage of its sequence, the optimizer
alternately multiplies the gain factor of that stage by 1 + amplitude and
1 - amplitude, one value per cycle of cycle_duration, and measures the rms of
the error signal (the input of the final stage) produced by each value, over
the last measurement_time of the cycle. The rms difference
between consecutive cycles, divided by the difference of the logarithms of
the gain factors applied, is the slope of the rms with respect to log|gain|.
An integrator moves the gain factor against this slope, towards the minimum
of the rms.

The update is multiplicative, so that the sign of the gain factor is kept
(stages often have negative gain factors, see Stage.gain_factor). Each step is
limited to half the modulation amplitude, so that the two gains of a slope
measurement always differ, and a single noisy measurement cannot move the gain
far.
"""

import logging

import numpy as np

from ...async_utils import ensure_future, sleep_async
from ...attributes import BoolProperty, FloatProperty
from ...pyrpl_utils import time
from ...software_modules.lockbox import LockboxModule, LockboxPlotLoop


class GainOptimizerLoop(LockboxPlotLoop):
    """One cycle per cycle_duration: cycle n applies the gain factor
    center * (1 + amplitude * (-1)**n) and measures the rms produced by the
    gain factor of cycle n - 1."""

    _plot_title = "Gain optimizer"
    _RMS_PANEL = "rms of the error signal (relative)"
    _GAIN_PANEL = "gain factor of the final stage"
    _plot_curves = {
        "rms": ("c", _RMS_PANEL),
        "applied": ("y", _GAIN_PANEL),
        "center": ("r", _GAIN_PANEL),
    }

    @property
    def optimizer(self):
        return self.parent

    @property
    def stage(self):
        return self.lockbox.sequence[-1]

    def relative_rms(self):
        """rms of the error signal of the final stage, relative to its calibration."""
        signal = self.lockbox.inputs[self.stage.input]
        signal.stats(t=self.optimizer.measurement_time)
        return signal.relative_rms

    def setup_loop(self):
        self.center_gain_factor = self.stage.gain_factor
        self.slope = None
        self._last_rms = None
        self._last_time = self.time
        # log|gain factor| applied in the last two cycles (oldest first)
        self._applied = [np.log(abs(self.center_gain_factor))]

    def loop(self):
        if not self.lockbox.is_locked_and_final(loglevel=logging.DEBUG):
            self.optimizer._logger.warning("Lock lost: the gain optimization is stopped.")
            self.optimizer.stop()
            return
        amplitude = self.optimizer.amplitude
        # rms produced by the gain factor applied in the previous cycle
        rms, now = self.relative_rms(), self.time
        if self._last_rms is not None and len(self._applied) == 2:
            self.slope = (rms - self._last_rms) / (self._applied[1] - self._applied[0])
            step = (
                -2.0
                * np.pi
                * self.optimizer.unity_gain_frequency
                * (now - self._last_time)
                * self.slope
            )
            self.center_gain_factor *= np.exp(np.clip(step, -amplitude / 2, amplitude / 2))
        self._last_rms, self._last_time = rms, now
        sign = 1.0 if self.n % 2 == 0 else -1.0
        self.stage.gain_factor = self.center_gain_factor * (1.0 + amplitude * sign)
        self._applied = [self._applied[-1], np.log(abs(self.stage.gain_factor))]
        self.plotappend(
            **{"rms": rms, "applied": self.stage.gain_factor, "center": self.center_gain_factor}
        )

    def teardown_loop(self):
        """Leave the final stage at the optimized gain factor."""
        if self.lockbox.sequence:
            self.stage.gain_factor = self.center_gain_factor


class GainOptimizer(LockboxModule):
    """Optimizes the gain factor of the final stage of the lockbox while it is
    locked, by minimizing the rms of the error signal (see the module
    docstring)."""

    _setup_attributes = [
        "cycle_duration",
        "amplitude",
        "unity_gain_frequency",
        "measurement_time",
        "plot",
    ]
    _gui_attributes = _setup_attributes + ["start", "stop"]

    cycle_duration = FloatProperty(
        default=1.0,
        min=0.01,
        doc="Duration [s] of one cycle, during which one modulated gain factor "
        "is applied; the rms it produces is measured at the end of the cycle. "
        "Longer than the settling time of the lock plus measurement_time.",
    )
    amplitude = FloatProperty(
        default=0.05,
        min=0.001,
        max=0.5,
        doc="Relative modulation of the gain factor: the cycles alternate "
        "between center * (1 + amplitude) and center * (1 - amplitude).",
    )
    unity_gain_frequency = FloatProperty(
        default=0.1,
        min=0,
        doc="Unity-gain frequency [Hz] of the integrator that moves the center "
        "gain factor towards the minimum of the rms; well below "
        "1 / cycle_duration.",
    )
    measurement_time = FloatProperty(
        default=0.05,
        min=0.001,
        doc="Averaging time [s] of the rms, at the end of each cycle.",
    )
    plot = BoolProperty(
        default=False,
        doc="Plot the rms of the error signal and the gain factor (applied and "
        "center) in a window while the optimizer runs.",
    )

    _loop = None

    @property
    def running(self):
        return self._loop is not None

    @property
    def loop(self):
        """The running GainOptimizerLoop, or None."""
        return self._loop

    def start(self):
        """Start the optimization. Returns False if the lockbox is not locked in
        the final stage of its sequence."""
        self.stop()
        if not self.lockbox.is_locked_and_final(loglevel=logging.DEBUG):
            self._logger.error("The lockbox must be locked to start the gain optimization.")
            return False
        self._loop = GainOptimizerLoop(
            parent=self,
            name="gainoptimizerloop",
            interval=self.cycle_duration,
            plot=self.plot,
        )
        return True

    def stop(self):
        """Stop the optimization, leaving the optimized gain factor."""
        loop, self._loop = self._loop, None
        if loop is not None:
            loop._clear()

    async def _start_when_locked_async(self, timeout):
        deadline = time() + timeout
        while time() < deadline:
            if self.lockbox.is_locked_and_final(loglevel=logging.DEBUG):
                return self.start()
            await sleep_async(1.0)
        self._logger.warning(
            "The lockbox did not lock within %.0f s: no gain optimization.", timeout
        )
        return False

    def start_when_locked(self, timeout=100.0):
        """Start the optimization as soon as the lockbox is locked (returns a future)."""
        return ensure_future(self._start_when_locked_async(timeout))

    start_delayed = start_when_locked  # former name

    def _clear(self):
        self.stop()
        super()._clear()
