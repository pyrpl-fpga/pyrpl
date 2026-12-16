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

measure_lock_error (a button) acquires the error signal of the final stage
with a scope and plots its amplitude spectral density in
setpoint_unit/sqrt(Hz): the error in V divided by the slope of the expected
signal of the input at the setpoint. lock_error shows the noise density
averaged over the band [error_band_start, error_band_stop] (the rms in the
band divided by the square root of its width) and the rms in the band.
"""

import asyncio
import logging

import numpy as np
import pyqtgraph as pg
from qtpy import QtCore

from ...async_utils import ensure_future, sleep_async
from ...attributes import BoolProperty, FloatProperty, FrequencyProperty, ReadOnlyStringProperty
from ...pyrpl_utils import time
from ...software_modules.lockbox import LockboxModule, LockboxPlotLoop
from ...software_modules.module_managers import InsufficientResourceError

# the averaging of the scope over each sampling time is flat within 0.3 dB up
# to 1/8 of the sampling rate
_SAMPLES_PER_PERIOD = 8
# the band starts after this number of frequency bins of the spectrum
_BINS_BELOW_BAND = 2


def _error_scope_duration(durations, f_start, f_stop, points):
    """The scope duration [s] for a spectrum from f_start to f_stop [Hz], with
    points samples per trace: the shortest that lasts 8 periods of f_start,
    among those that sample f_stop 8 times per period; the longest of these if
    none lasts long enough, and the shortest of all if f_stop is too high."""
    durations = sorted(durations)
    fast = [d for d in durations if points / d >= _SAMPLES_PER_PERIOD * f_stop]
    if not fast:
        return durations[0]
    long_enough = [d for d in fast if d * f_start >= _SAMPLES_PER_PERIOD]
    return long_enough[0] if long_enough else fast[-1]


def _amplitude_spectral_density(trace, sampling_time, f_start):
    """Frequencies [Hz] (without 0) and one-sided amplitude spectral density
    [unit of trace / sqrt(Hz)] of trace: mean of the periodograms of segments
    with a Hann window, overlapping by half, and a resolution of f_start / 2
    or finer."""
    trace = np.asarray(trace, dtype=float)
    trace = trace[np.isfinite(trace)]
    sampling_rate = 1.0 / sampling_time
    length = 2 ** int(np.ceil(np.log2(_BINS_BELOW_BAND * sampling_rate / f_start)))
    length = int(min(max(length, 256), len(trace)))
    window = 0.5 - 0.5 * np.cos(2.0 * np.pi * np.arange(length) / length)
    starts = range(0, len(trace) - length + 1, length // 2)
    psd = np.zeros(length // 2 + 1)
    for start in starts:
        segment = trace[start : start + length]
        psd += np.abs(np.fft.rfft((segment - segment.mean()) * window)) ** 2
    psd /= len(starts) * sampling_rate * np.sum(window**2)
    psd[1:] *= 2.0  # one-sided
    if length % 2 == 0:
        psd[-1] /= 2.0  # the Nyquist frequency has no negative counterpart
    frequencies = np.fft.rfftfreq(length, d=sampling_time)
    return frequencies[1:], np.sqrt(psd[1:])


def _band_noise(frequencies, density, f_start, f_stop):
    """Mean noise density over the band [f_start, f_stop] (the rms in the band
    divided by the square root of its width), and the rms in the band (nan if
    no frequency of the spectrum is in the band)."""
    band = (frequencies >= f_start) & (frequencies <= f_stop)
    if not np.any(band):
        return np.nan, np.nan
    psd = density[band] ** 2
    resolution = frequencies[1] - frequencies[0]
    return float(np.sqrt(np.mean(psd))), float(np.sqrt(np.sum(psd) * resolution))


class _LockErrorPlot(QtCore.QObject):
    """Window with the spectrum of the last measure_lock_error. The
    measurement may run in another thread: new_spectrum brings its result to
    the gui thread."""

    new_spectrum = QtCore.Signal(object)

    def __init__(self):
        super().__init__()
        self.win = None
        self.new_spectrum.connect(self.show)

    def show(self, spectrum):
        """Plot spectrum = (title, unit, frequencies, density, f_start, f_stop,
        mean density in the band)."""
        title, unit, frequencies, density, f_start, f_stop, band_density = spectrum
        if self.win is None:
            self.win = pg.GraphicsLayoutWidget()
            self.plot = self.win.addPlot()
            self.plot.setLogMode(x=True, y=True)
            self.plot.showGrid(x=True, y=True, alpha=0.3)
            self.plot.setLabel("bottom", "frequency [Hz]")
            self.plot.addLegend()
            self.band = pg.LinearRegionItem(movable=False, brush=(255, 0, 0, 30))
            self.plot.addItem(self.band)
            self.curve = self.plot.plot(pen="y", name="error signal")
            self.band_curve = self.plot.plot(pen=pg.mkPen("r", width=2), name="mean in the band")
        self.win.setWindowTitle(title)
        self.plot.setTitle(title)
        self.plot.setLabel("left", f"lock error [{unit}/sqrt(Hz)]")
        positive = density > 0  # (log scale)
        self.curve.setData(frequencies[positive], density[positive])
        if np.isfinite(band_density) and band_density > 0:
            self.band_curve.setData([f_start, f_stop], [band_density, band_density])
        else:
            self.band_curve.setData([], [])
        # in log mode, the coordinates of the region are log10(frequency)
        self.band.setRegion((np.log10(f_start), np.log10(f_stop)))
        self.win.show()
        self.win.raise_()

    def close(self):
        if self.win is not None:
            self.win.close()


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
        "error_band_start",
        "error_band_stop",
    ]
    _gui_attributes = [
        "cycle_duration",
        "amplitude",
        "unity_gain_frequency",
        "measurement_time",
        "plot",
        "start",
        "stop",
        "\n",  # second row: lock error
        "error_band_start",
        "error_band_stop",
        "measure_lock_error",
        "lock_error",
    ]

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
    error_band_start = FrequencyProperty(
        default=10.0,
        min=1e-3,
        max=1e7,
        log_increment=True,
        doc="Lower edge [Hz] of the band in which measure_lock_error averages "
        "the noise density of the error signal. The scope trace lasts 8 "
        "periods of it if possible (at most 8.6 s).",
    )
    error_band_stop = FrequencyProperty(
        default=1e3,
        min=1e-3,
        max=1e7,
        log_increment=True,
        doc="Upper edge [Hz] of the band in which measure_lock_error averages "
        "the noise density of the error signal. The scope samples at 8 times "
        "this frequency at least.",
    )
    lock_error = ReadOnlyStringProperty(
        min_chars=55,  # room for a typical result: no jump at the first measurement
        doc="Result of measure_lock_error: mean noise density "
        "[setpoint_unit/sqrt(Hz)] of the error signal of the final stage over "
        "the band [error_band_start, error_band_stop] (the rms in the band "
        "divided by the square root of its width), and the rms in the band.",
    )

    _loop = None
    _lock_error_task = None
    # results of the last measure_lock_error (setpoint_unit)
    lock_error_density = None  # mean density in the band [/sqrt(Hz)]
    lock_error_rms = None  # rms in the band
    lock_error_spectrum = None  # (frequencies [Hz], density [/sqrt(Hz)])

    def __init__(self, parent, name=None):
        super().__init__(parent, name=name)
        # created here, in the gui thread
        self._lock_error_plot = _LockErrorPlot()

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

    def measure_lock_error(self):
        """Measure the noise of the error signal of the final stage (see
        measure_lock_error_async) in the background: returns a future whose
        result is the mean density in the band, e.g.
        wait(lockbox.gain_optimizer.measure_lock_error())."""
        if self._lock_error_task is not None and not self._lock_error_task.done():
            self._logger.warning("A lock error measurement is already running.")
            return self._lock_error_task
        self._lock_error_task = ensure_future(
            self.measure_lock_error_async(), force_background=True
        )
        self._lock_error_task.add_done_callback(self._log_lock_error_failure)
        return self._lock_error_task

    def _log_lock_error_failure(self, future):
        """Log an error of a measurement started by the button (nobody waits
        for its future)."""
        if future.cancelled() or future.exception() is None:
            return
        error = future.exception()
        self._logger.error(
            "The lock error measurement failed: %s",
            error,
            exc_info=(type(error), error, error.__traceback__),
        )

    async def measure_lock_error_async(self, plot=True):
        """Acquire the error signal of the final stage with a scope, and
        compute its amplitude spectral density in setpoint_unit/sqrt(Hz): the
        error in V divided by the slope of the expected signal of the input at
        the setpoint of the stage. Sets lock_error, lock_error_density,
        lock_error_rms and lock_error_spectrum, plots the spectrum (if plot)
        and returns the mean density over the band [error_band_start,
        error_band_stop] (None if it cannot be measured)."""
        lockbox = self.lockbox
        if not lockbox.sequence:
            self._logger.error("The lockbox has no stage: no lock error to measure.")
            return None
        stage = lockbox.sequence[-1]
        signal = lockbox.inputs[stage.input]
        unit = lockbox.setpoint_unit
        f_start, f_stop = self.error_band_start, self.error_band_stop
        if f_stop <= f_start:
            self._logger.error("error_band_stop must be above error_band_start.")
            return None
        slope = signal.expected_slope(stage.setpoint)  # V / setpoint_unit
        if not np.isfinite(slope) or slope == 0:
            self._logger.error(
                "The expected signal of input %s has no slope at the setpoint %g %s: "
                "its noise cannot be converted to %s.",
                signal.name,
                stage.setpoint,
                unit,
                unit,
            )
            return None
        if not lockbox.is_locked_and_final(loglevel=logging.DEBUG):
            self._logger.warning(
                "The lockbox is not locked in its final stage: the noise of input %s "
                "is not a lock error.",
                signal.name,
            )
        trace, sampling_time = await self._acquire_error_trace_async(signal, f_start, f_stop)
        if trace is None:
            return None
        frequencies, density = _amplitude_spectral_density(trace, sampling_time, f_start)
        density = density / abs(slope)
        if f_start < _BINS_BELOW_BAND * frequencies[0]:
            self._logger.warning(
                "error_band_start (%g Hz) is below the resolution of the spectrum "
                "(%.3g Hz): reduce the width of the band.",
                f_start,
                frequencies[0],
            )
        band_density, band_rms = _band_noise(frequencies, density, f_start, f_stop)
        self.lock_error_spectrum = (frequencies, density)
        self.lock_error_density, self.lock_error_rms = band_density, band_rms
        self.lock_error = (
            f"{band_density:.3g} {unit}/sqrt(Hz), {band_rms:.3g} {unit} rms "
            f"({f_start:g} to {f_stop:g} Hz)"
        )
        self._logger.info("Lock error of input %s: %s.", signal.name, self.lock_error)
        if plot:
            title = f"Lock error of {lockbox.name}, input {signal.name}"
            self._lock_error_plot.new_spectrum.emit(
                (title, unit, frequencies, density, f_start, f_stop, band_density)
            )
        return band_density

    async def _acquire_error_trace_async(self, signal, f_start, f_stop):
        """A scope trace [V] of the input signal for a spectrum from f_start to
        f_stop, and its sampling time [s] ((None, None) if no scope is free)."""
        try:
            with self.pyrpl.scopes.pop(self.name) as scope:
                duration = _error_scope_duration(
                    scope.durations, f_start, f_stop, scope.data_length
                )
                scope.setup(
                    input1=signal.signal(),
                    trigger_source="immediately",
                    duration=duration,
                    ch1_active=True,
                    ch2_active=False,
                    average=True,
                    trace_average=1,
                    run_continuous=False,
                    rolling_mode=False,
                )
                sampling_time = scope.sampling_time
                trace, _ = await asyncio.wait_for(
                    asyncio.shield(scope.single_async()), timeout=duration + 10.0
                )
                return trace, sampling_time
        except InsufficientResourceError:
            self._logger.warning("No free scope to measure the lock error.")
            return None, None

    def _clear(self):
        self.stop()
        self._lock_error_plot.close()
        super()._clear()
