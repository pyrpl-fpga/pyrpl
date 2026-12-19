# timeit.default_timer() is THE precise timer to use (microsecond precise vs
# milliseconds for time.time()). see
# http://stackoverflow.com/questions/85451/python-time-clock-vs-time-time-accuracy
import sys
import timeit

import numpy as np

from ..acquisition_module import AcquisitionModule
from ..async_utils import sleep_async  # PyrplFuture,

# MainThreadTimer,
# CancelledError, sleep
from ..attributes import (
    BoolProperty,
    FilterProperty,
    FloatProperty,
    FrequencyProperty,
    IntProperty,
    SelectProperty,
)
from ..hardware_modules import InputSelectProperty, all_output_directs
from ..hardware_modules.iq import Iq
from ..modules import SignalModule
from ..widgets.module_widgets import NaWidget
from .module_managers import InsufficientResourceError


class NaAcBandwidth(FilterProperty):
    def valid_frequencies(self, obj):
        return [-freq for freq in obj.iq.inputfilter_options if freq <= 0]

    def get_value(self, obj):
        if obj is None:
            return self
        return -obj.iq.inputfilter

    def set_value(self, obj, value):
        if isinstance(value, list):
            value = value[0]
        obj.iq.inputfilter = -value
        return value


class NaAmplitudeProperty(FloatProperty):
    def validate_and_normalize(self, obj, value):
        return obj.iq.__class__.amplitude.validate_and_normalize(obj.iq, abs(value))


class RbwAttribute(FilterProperty):
    """ "
    def get_value(self, instance):
        if instance is None:
            return self
        return instance.iq.bandwidth[0]

    def set_value(self, instance, val):
        try:
            val = list(val)
        except:
            val = [val, val]  # preferentially choose second order filter
        instance.iq.bandwidth = val
        return val
    """

    def valid_frequencies(self, obj):
        return [freq for freq in obj.iq.bandwidths if freq > 0]


class LogScaleProperty(BoolProperty):
    def set_value(self, module, val):
        super().set_value(module, val)
        module._signal_launcher.x_log_toggled.emit()


class NetworkAnalyzer(AcquisitionModule, SignalModule):
    """
    Using an IQ module, the network analyzer can measure the complex coherent
    response between an output and any signal in the redpitaya.

    Example: the response of a device connected between out1 and in1, where
    ``p`` is a :class:`~pyrpl.Pyrpl` object (this example is run by
    ``pyrpl/test/test_na.py``)::

        import numpy as np

        na = p.networkanalyzer
        na.setup(
            output_direct="out1",  # output that drives the device
            input="in1",  # measured signal: an input or any DSP signal
            start_freq=1e3,  # Hz
            stop_freq=1e6,  # Hz
            points=101,
            logscale=True,
            rbw=1000,  # resolution bandwidth (Hz)
            average_per_point=1,
            sleeptimes=0.5,  # settling time before each point, in 1/rbw
            amplitude=0.1,  # V
            acbandwidth=50,  # high-pass filter before the demodulation (Hz)
            auto_bandwidth=False,
            auto_amplitude=False,
            trace_average=1,  # number of sweeps averaged by single()
        )
        response = na.single()  # complex response at each frequency
        frequencies = na.frequencies  # Hz
        magnitude_db = 20 * np.log10(np.abs(response))
        phase_deg = np.angle(response, deg=True)

    - ``single_async()`` returns a future of the response instead.
      ``continuous()`` sweeps until ``stop()``. At the end of ``single()``,
      and on ``stop()``, the output is switched off.
    - ``sleeptimes`` is the time each point waits, in units of 1/rbw, for
      the rbw filters to settle at the new frequency before averaging starts.
      Increase it for sharp resonances: with the default 0.5, each point keeps
      3.5 % of its difference with the previous point.
    - With ``auto_bandwidth=True``, the rbw is lowered at low frequency, so
      that it stays below frequency / ``q_factor_min``.
    - With ``auto_amplitude=True``, the amplitude is adjusted at each point,
      between ``auto_amp_min`` and ``auto_amp_max``, to keep the measured
      signal near ``target_dbv``.
    - ``display_unit`` selects the unit of the magnitude in the GUI: dB, or
      the peak amplitude (Vpk) of the measured signal.
    - With ``unwrap_phase=True``, the plotted (and exported) phase is
      unwrapped along the sweep: it is continuous instead of jumping by 360
      deg, e.g. across a resonance or a delay. ``displayed_phase(response)``
      returns it.
    """

    AUTO_AMP_AVG = 20
    _widget_class = NaWidget
    _gui_attributes = [
        "input",
        "output_direct",
        "acbandwidth",
        "start_freq",
        "stop_freq",
        "rbw",
        "average_per_point",
        "sleeptimes",
        "points",
        "amplitude",
        "logscale",
        "auto_bandwidth",
        "q_factor_min",
        "auto_amplitude",
        "target_dbv",
        "auto_amp_min",
        "auto_amp_max",
        "display_unit",
        "unwrap_phase",
    ]
    _setup_attributes = _gui_attributes
    trace_average = IntProperty(
        doc="number of curves to average in single mode. In "
        "continuous mode, a decaying average with a "
        "characteristic memory of 'trace_average' "
        "curves is performed.",
        default=10,
        min=1,
    )
    input = InputSelectProperty(default="networkanalyzer", call_setup=True, ignore_errors=True)
    auto_bandwidth = BoolProperty(
        default=False,
        call_setup=True,
        doc="Dynamically change the bandwidth at low frequencybased on q_factor_min",
    )
    q_factor_min = FloatProperty(
        default=10,
        label="Q factor min",
        call_setup=True,
        doc="When auto_bandwidth is on, the bandwidth is updated"
        "at low frequency to make sure it is never larger"
        "than frequency/q_factor_min",
    )
    auto_amplitude = BoolProperty(default=False, call_setup=True)
    auto_amp_min = FloatProperty(default=0.0001, call_setup=True)
    auto_amp_max = FloatProperty(default=1.0, call_setup=True)
    target_dbv = FloatProperty(default=-80, call_setup=True, label="target dBV")

    # input = ProxyProperty('iq.input')
    output_direct = SelectProperty(options=all_output_directs, default="off", call_setup=True)
    start_freq = FrequencyProperty(default=1e3, call_setup=True, min=Iq.frequency.increment)
    stop_freq = FrequencyProperty(default=1e6, call_setup=True, min=Iq.frequency.increment)
    rbw = RbwAttribute(default=500.0, call_setup=True)
    average_per_point = IntProperty(min=1, default=1, call_setup=True)
    sleeptimes = FloatProperty(
        default=0.5,
        min=0,
        max=100,
        increment=0.1,
        call_setup=True,
        doc="time waited at each point, in units of 1/rbw, between the change "
        "of frequency and the start of the averaging, while the two rbw "
        "filters settle. Each point keeps a fraction of its difference with "
        "the previous point: about 3.5 % for 0.5, 0.25 % for 1 and 0.015 % "
        "for 1.5 (with average_per_point = 1). This smears sharp resonances "
        "in the direction of the sweep; a resonance of quality factor Q, "
        "which needs a time Q / (pi f) to settle, adds to it. Each point "
        "takes (sleeptimes + average_per_point) / rbw.",
    )
    amplitude = NaAmplitudeProperty(default=0.1, min=0, max=1, call_setup=True)
    points = IntProperty(
        min=1,
        max=1e8,
        default=1001,
        call_setup=True,
        doc="number of points of the sweep. It is limited to max_points, so "
        "that successive frequencies differ by at least the resolution of "
        "the frequency register (frequency_resolution, about 0.029 Hz).",
    )
    logscale = LogScaleProperty(default=True, call_setup=True)
    acbandwidth = NaAcBandwidth(
        default=50.0,
        label="ac bandwidth",
        doc="Bandwidth of the input high-pass filter of the na.",
        call_setup=True,
    )
    display_unit = SelectProperty(
        options=["dB", "Vpk"],
        default="dB",
        doc="Unit of the plotted magnitude: 'dB' is 20*log10 of the "
        "response relative to the output amplitude, 'Vpk' the peak "
        "amplitude of the response at the input in volts.",
    )
    unwrap_phase = BoolProperty(
        default=False,
        doc="Unwraps the plotted phase along the sweep: a jump of more than "
        "180 deg between successive points is taken as a phase that keeps "
        "turning, so the curve continues beyond +-180 deg instead of jumping "
        "by 360 deg. The phase of the first point stays in [-180, 180] deg. "
        "Only the plot and the exported phase change, not data_avg.",
    )

    def __init__(self, parent, name=None):
        self._time_last_point = None
        self._current_bandwidth = -1
        self.measured_time_per_point = np.nan
        self.amplitude_list = None
        self._n_valid_points = 0  # see last_valid_point
        # self._data_x = None
        super().__init__(parent, name=name)

    def _load_setup_attributes(self):
        super()._load_setup_attributes()
        if self.running_state in ["running_continuous", "running_single"]:
            self._logger.warning(
                "Network analyzer is currently in the "
                "'running' state, i.e. it is performing a "
                "measurement. If this is not desired, "
                "please call network_analyzer.stop() or "
                "click the corresponding GUI button!"
            )

    @property
    def iq(self):
        """
        underlying iq module.
        """
        if not hasattr(self, "_iq"):
            self._iq = self.pyrpl.iqs.pop(owner=self.name)
            # initialize iq options
            self.iq.bandwidth = [self.__class__.rbw.default, self.__class__.rbw.default]
            self.iq.inputfilter = -self.__class__.acbandwidth.default
        return self._iq

    @property
    def output_directs(self):
        return self.iq.output_directs

    @property
    def inputs(self):
        return self.iq.inputs

    def _time_per_point(self):
        return float(self.iq._na_sleepcycles + self.iq._na_averages) / (
            125e6 * self.iq._frequency_correction
        )

    def signal(self):
        return self.iq.signal()

    @property
    def current_freq(self):
        """
        current frequency during the scan
        """
        return self.iq.frequency

    # delay observed with measurements of the na transfer function
    # expected is something between 3 and 4, so it is okay
    _delay = 3.0

    def transfer_function(self, frequencies, extradelay=0):
        """
        Returns a complex np.array containing the transfer function of the
        current IQ module setting for the given frequency array. The given
        transfer function is only relevant if the module is used as a
        bandpass filter, i.e. with the setting (gain != 0). If extradelay = 0,
        only the default delay is taken into account, i.e. the propagation
        delay from input to output_signal.

        Parameters
        ----------
        frequencies: np.array or float
            Frequencies to compute the transfer function for
        extradelay: float
            External delay to add to the transfer function (in s). If zero,
            only the delay for internal propagation from input to
            output_signal is used. If the module is fed to analog inputs and
            outputs, an extra delay of the order of 200 ns must be passed as
            an argument for the correct delay modelisation.

        Returns
        -------
        tf: np.array(..., dtype=complex)
            The complex open loop transfer function of the module.
        """
        module_delay = self._delay
        frequencies = np.array(np.array(frequencies, dtype=float), dtype=complex)
        tf = np.array(frequencies * 0, dtype=complex) + 1.0
        # input filter modelisation
        f = self.iq.inputfilter  # no for loop here because only one filter
        # stage
        if f > 0:  # lowpass
            tf /= 1.0 + 1j * frequencies / f
            module_delay += 2  # two cycles extra delay per lowpass
        elif f < 0:  # highpass
            tf /= 1.0 + 1j * f / frequencies
            module_delay += 1  # one cycle extra delay per highpass
        # add delay
        delay = module_delay * 8e-9 / self.iq._frequency_correction + extradelay
        tf *= np.exp(-1j * delay * frequencies * 2 * np.pi)
        # add delay from phase (incorrect formula or missing effect...)
        return tf

    def threshold_hook(self, current_val):  # goes in the module...
        """
        A convenience function to stop the run upon some condition
        (such as reaching of a threshold. current_val is the complex amplitude
        of the last data point).

        To be overwritten in derived class...
        Parameters
        ----------
        current_val

        Returns
        -------

        """
        pass

    # Concrete implementation of AcquisitionModule methods and attributes:
    # --------------------------------------------------------------------
    MIN_DELAY_SINGLE_MS = 0
    MIN_DELAY_CONTINUOUS_MS = 0
    # na should be as fast as possible

    def is_zero_span(self):
        """
        Returns true if start_freq is the same as stop_freq.
        """
        return self.start_freq == self.stop_freq

    @property
    def frequency_resolution(self):
        """
        Smallest frequency step of the excitation (Hz): 125 MHz / 2**32,
        about 0.029 Hz, times the clock frequency_correction.
        """
        return Iq.frequency.increment * self.iq._frequency_correction

    @property
    def max_points(self):
        """
        Largest number of points for which successive frequencies differ by
        at least frequency_resolution. With more points, some frequencies
        round to the same register value and are measured several times.
        There is no limit in zero span, where the points are times.
        """
        max_allowed = int(self.__class__.points.max)
        if self.is_zero_span():
            return max_allowed
        low, high = sorted([self.start_freq, self.stop_freq])
        resolution = self.frequency_resolution
        if self.logscale:
            # the first step, low * (ratio - 1), is the smallest one
            steps = np.log(high / low) / np.log1p(resolution / low)
        else:
            steps = (high - low) / resolution
        # the tolerance absorbs rounding errors when steps is an integer
        return min(int(np.floor(steps * (1 + 1e-9))) + 1, max_allowed)

    async def _ramp_iq_amp_async(self, new_val):
        amp_start = self.iq.amplitude
        for amp in np.linspace(amp_start, new_val, 30):
            self.iq.amplitude = amp
            await sleep_async(0.01)

    async def _start_point_acquisition(self, index):
        # in zero span, data_x are time, not frequency
        frequency = self.start_freq if self.is_zero_span() else self.frequencies[index]
        if self.auto_bandwidth and (
            self.auto_rbw_value(frequency) > self._current_bandwidth + 0.001
        ):  # RBW should be updated if needed
            # avoid rounding problems
            self._current_bandwidth *= 2
            self.iq.bandwidth = [self._current_bandwidth, self._current_bandwidth]

            new_sleep_cycles = int(np.round(125e6 / self._current_bandwidth * self.sleeptimes))
            self.iq._na_sleepcycles = new_sleep_cycles
            new_na_averages = int(
                np.round(125e6 / self._current_bandwidth * self.average_per_point)
            )
            self.iq._na_averages = new_na_averages
            self._cached_na_averages = new_na_averages

            self.time_per_point = float(new_sleep_cycles + new_na_averages) / (
                125e6 * self.iq._frequency_correction
            )
        if self.auto_amplitude:
            if self.current_avg == 0:  # need to determine next amp
                if index <= self.AUTO_AMP_AVG:  # use user-defined amplitude
                    self.iq.amplitude = self.amplitude
                    self.amplitude_list[index] = self.iq.amplitude
                else:
                    last_ratio = np.abs(np.mean(self.data_avg[index - self.AUTO_AMP_AVG : index]))
                    target_v = 10 ** (self.target_dbv / 20)
                    next_amp = target_v / last_ratio
                    last_amp = self.amplitude_list[index - 1]
                    if next_amp / last_amp > 2:
                        if last_amp * 2 <= self.auto_amp_max:
                            await self._ramp_iq_amp_async(self.iq.amplitude * 2)
                            self.amplitude_list[index] = self.iq.amplitude
                        else:
                            self.amplitude_list[index] = last_amp
                    elif next_amp / last_amp < 0.5:
                        if last_amp / 2 >= self.auto_amp_min:
                            await self._ramp_iq_amp_async(self.iq.amplitude / 2)
                            self.amplitude_list[index] = self.iq.amplitude
                        else:
                            self.amplitude_list[index] = last_amp
                    else:
                        self.amplitude_list[index] = last_amp  # keep the same amplitude
            else:
                last_index = -1 if index == 0 else index - 1
                if abs(self.amplitude_list[last_index] - self.amplitude_list[index]) > 1e-6:
                    await self._ramp_iq_amp_async(self.amplitude_list[index])

        # last point to determine amplitude
        #    self.amplitude_list[inde]

        self.iq.frequency = frequency
        self._time_last_point = timeit.default_timer()
        # regular print output for travis workaround
        # self._logger.debug("Acquiring first NA point at frequency %.1f Hz..", frequency)
        # replaced above command by the following two due to suppression of multiple logger warnings
        if self._logger.getEffectiveLevel() <= 10:
            try:
                delay = self._time_last_point - self._lastprinttime
                self._lastpointnumber += 1
            except (AttributeError, TypeError):
                delay = 999.0
                self._lastpointnumber = 0
            if self._lastpointnumber < 100 or delay >= 10.0:
                # if True:  # above if-statement does not work correctly on travis,
                # e.g. stops printing after laspointnumber 66
                print(
                    f"Acquiring new NA point #{self._lastpointnumber:d} "
                    f"at frequency {frequency:.1f} Hz after delay of {delay:f}"
                )
                self._lastprinttime = self._time_last_point

    def _get_point(self, index):
        # get the actual point's (discretized)
        # frequency
        # only one read operation per point
        y = self.iq._nadata_total / self._cached_na_averages

        tf = self._tf_values[index]

        amp = self.iq.amplitude  # get amplitude for normalization
        if amp == 0:  # normalize immediately
            y *= self._rescale  # avoid division by zero
        else:
            y *= self._rescale / amp
        # correct for network analyzer transfer function (AC-filter and
        # delay)
        y /= tf
        return y, amp

    def take_ringdown(self, frequency, rbw=1000, points=1000, trace_average=1):
        self.start_freq = frequency
        self.stop_freq = frequency
        self.rbw = rbw
        self.points = points
        self.trace_average = trace_average
        curve = self.single_async()
        sleep_async(0.1)
        self.iq.output_direct = "off"
        self._time_first_point = timeit.default_timer()
        res = curve.await_result()
        x = self._run_future.data_x - self._time_first_point
        return [x, res]

    def auto_rbw_value(self, freq):
        """
        if freq/q is smaller than rbw, use it instead.
        Also, round to the smallest non-zero rbw
        """
        desired_val = min(max(freq / self.q_factor_min, 1.186), self.rbw)
        valid_bws = self.iq.bandwidth_options
        return valid_bws[np.argmin(np.abs(np.array(valid_bws) - desired_val))]

    def _start_trace_acquisition(self):
        """
        For the NA, resuming (from pause to start for instance... should
        not setup the instrument again, otherwise, this would restart at
        the beginning of the curve)
        Moreover, iq is disabled even when na is just paused.
        :return:
        """
        # super(NAAcquisitionManager, self)._start_acquisition()
        #        x = self._data_x if not self.is_zero_span() else  \
        #                                        self.start_freq*np.ones(self.points)

        # the spectrum analyzer may have borrowed the IQ module (see
        # SpectrumAnalyzer._reserve_iq)
        if self.iq.owner not in (None, self.name):
            raise InsufficientResourceError(
                f"The network analyzer cannot start: {self.iq.name} is used by {self.iq.owner}."
            )
        self.iq.amplitude = 0  # Set the amplitude at 0 before anything else to avoid glitch
        if self.auto_bandwidth:
            self._current_bandwidth = self.auto_rbw_value(
                self.frequencies[0]
            )  # smallest non-zero bandwidth
        else:
            self._current_bandwidth = self.rbw

        self.iq.setup(
            frequency=self.frequencies[0],
            trigger_source="immediately",
            bandwidth=[self._current_bandwidth, self._current_bandwidth],
            gain=0,
            phase=0,
            acbandwidth=self.acbandwidth,
            input=self.input,
            output_direct=self.output_direct,
            output_signal="output_direct",
        )
        self._current_bandwidth = self.iq.bandwidth[0]

        # setup averaging
        self.iq._na_averages = int(
            np.round(125e6 / self._current_bandwidth * self.average_per_point)
        )
        self._cached_na_averages = self.iq._na_averages
        self.iq._na_sleepcycles = int(np.round(125e6 / self._current_bandwidth * self.sleeptimes))
        # time_per_point is calculated at setup for speed reasons
        self.time_per_point = self._time_per_point()
        self._time_first_point = None  # for 0-span mode, we need to record
        # times
        # compute rescaling factor of raw data
        # 4 is artefact of fpga code
        self._rescale = 2.0 ** (-self.iq._LPFBITS) * 4.0
        # to avoid reading it at every single point
        self.iq.frequency = self.frequencies[0]  # this triggers the NA acquisition
        self.iq.amplitude = (
            self.amplitude
        )  # Set the amplitude to non-zero at the last moment to avoid glitch
        if self.auto_amplitude:
            self.amplitude_list = np.zeros(self.points)
        else:
            self.amplitude_list = self.iq.amplitude
        self._time_last_point = timeit.default_timer()
        # pre-calculate transfer_function values for speed
        self._tf_values = self.transfer_function(self.frequencies)
        self.iq.on = True
        # Warn the user if time_per_point is too small:
        # < 1 ms measurement time will make acquisition inefficient.
        if self.time_per_point < 0.001:
            self._logger.info(
                "Time between successive points is %.1f ms."
                " You should increase 'average_per_point' to "
                "at least %i for efficient acquisition.",
                self.time_per_point * 1000,
                self.average_per_point * 0.001 / self.time_per_point,
            )

    def _stop_acquisition(self):
        """
        Stop the iq, and disconnect it from the analog outputs: a stopped or
        paused network analyzer must not hold out1/out2.
        """
        self.iq.amplitude = 0
        self.iq.output_direct = "off"

    def _resume_excitation(self):
        """Reconnect and restart the excitation after a pause."""
        self.iq.output_direct = self.output_direct
        self.iq.amplitude = self.amplitude

    def _data_ready(self):
        return self._remaining_time() <= 0

    # time waited by _settle_async, in units of time_per_point
    SETTLING_POINTS = 2

    async def _settle_async(self):
        """
        Waits, with the excitation on, for the rbw filters and the device
        under test to settle, before the first point of a sweep or the first
        point after a pause.

        The FPGA averages each point in a window that starts when the
        frequency is written, and the filters then still hold a fraction of
        their previous state (see sleeptimes). When the excitation is
        switched on, this state is zero: without this wait, the first point
        would be too low by this fraction, 3.5 % with sleeptimes = 0.5. The
        measurement of the point writes the frequency again, which restarts
        the averaging from a settled state. After a pause, the filters settle
        at the frequency of the last measured point, so that the next point
        is measured as in an uninterrupted sweep.
        """
        await sleep_async(self.SETTLING_POINTS * self.time_per_point)

    async def _point_async(self, index, min_delay_ms):
        if self.running_state == "paused":
            await self._resume_event.wait()
        await self._start_point_acquisition(index)
        await self._data_ready_async(min_delay_ms)
        return self._get_point(index)

    async def _trace_async(self, min_delay_ms):
        if self.current_point == 0:
            self._start_trace_acquisition()
        else:
            self._resume_excitation()  # go from pause to resume
        await self._settle_async()
        while self.current_point < self.points:
            if self._last_time_benchmark is not None:
                new_time = timeit.default_timer()
                self.measured_time_per_point = new_time - self._last_time_benchmark
            self._last_time_benchmark = timeit.default_timer()
            if self.running_state in ["paused_continuous", "paused_single"]:
                await self._resume_event.wait()
                self._resume_excitation()
                await self._settle_async()
            y, amp = await self._point_async(self.current_point, min_delay_ms)
            if self.is_zero_span():
                now = timeit.default_timer()
                if self._time_first_point is None:
                    self._time_first_point = now
                self.data_x[self.current_point] = now - self._time_first_point

            self.data_avg[self.current_point] = (
                self.data_avg[self.current_point] * (self.current_avg) + y
            ) / (self.current_avg + 1)
            self.current_point += 1
            self._n_valid_points = max(self._n_valid_points, self.current_point)
            # emitted once the point is stored, so that the widget can draw it
            self._emit_signal_by_name("update_point", self.current_point - 1)
        self.current_avg = min(self.current_avg + 1, self.trace_average)
        self._emit_signal_by_name("scan_finished")
        self.current_point = 0
        return self.data_avg

    async def _single_async(self):
        self._prepare_averaging()
        return await self._do_average_single_async()

    async def _do_average_single_async(self):
        self._running_state = "running_single"
        # self.iq.amplitude = self.amplitude
        # Amplitude is already set in self._trace_async (avoid glitch)
        while self.current_avg < self.trace_average:
            await self._trace_async(0)
        self._free_up_resources()
        self._running_state = "stopped"
        return self.data_avg

    async def _do_average_continuous_async(self):
        self._running_state = "running_continuous"
        # self.iq.amplitude = self.amplitude
        # Amplitude is already set in self._trace_async (avoid glitch)
        while self.running_state != "stopped":
            await self._trace_async(0)

    async def _continuous_async(self):
        self._prepare_averaging()
        await self._do_average_continuous_async()

    @property
    def frequencies(self):
        """
        Since calculating frequency (normalized to fit in the hardware) might
        be long, we cash the result.
        """
        if self._frequencies is None:
            self._frequencies = self._get_frequencies()
        return self._frequencies

    def _get_frequencies(self):
        if self.is_zero_span():
            return self.iq.__class__.frequency.validate_and_normalize(
                self, self.start_freq
            ) * np.ones(self.points)

        if self.logscale:
            raw_values = np.logspace(
                np.log10(self.start_freq),
                np.log10(self.stop_freq),
                self.points,
                endpoint=True,
            )
        else:
            raw_values = np.linspace(self.start_freq, self.stop_freq, self.points, endpoint=True)
        values = np.zeros(len(raw_values))
        for index, val in enumerate(raw_values):
            values[index] = self.iq.__class__.frequency.validate_and_normalize(
                self, val
            )  # retrieve the real freqs...
        return values

    def _remaining_time(self):
        """Remaining time in seconds until current point is ready"""
        # the first point needs no extra time: _settle_async waits before it
        return self.time_per_point - (timeit.default_timer() - self._time_last_point)

    def _prepare_averaging(self):
        super()._prepare_averaging()
        self._last_time_benchmark = None
        self.current_point = 0
        self.data_x = (
            self.frequencies if not self.is_zero_span() else np.nan * np.ones(self.points)
        )  # Will be filled during acquisition
        self.data_avg = np.zeros(
            self.points,  # np.empty can create nan
            dtype=complex,
        )  # and nan*current_avg = nan
        # even if current_avg = 0
        self._n_valid_points = 0
        self._emit_signal_by_name("clear_curve")  # remove the previous run's curve

    def _setup(self):
        # Limit points here rather than when points is set: setup(**kwds)
        # sets points before logscale, and the limit depends on the final
        # start_freq, stop_freq and logscale. _setup_ongoing is True here, so
        # changing points does not call setup() again.
        max_points = self.max_points
        if self.points > max_points:
            self._logger.warning(
                "Number of points reduced from %d to %d: with more points, the "
                "frequency step would be finer than %.4f Hz, the resolution of "
                "the frequency register, and some frequencies would be measured "
                "several times.",
                self.points,
                max_points,
                self.frequency_resolution,
            )
            self.points = max_points
        # self._update_data_x()  # precalculate frequency values
        self._frequencies = None  # forget precalculated frequencies
        super()._setup()

    # overwrite default behavior to return only valid points

    def _free_up_resources(self):
        self.iq.amplitude = 0
        self.iq.output_direct = "off"

    def _export_columns(self):
        """Exports the complex response and its magnitude and phase as plotted."""
        data = self.data_avg
        return (
            ["frequency (Hz)", "real", "imag", "magnitude (dB)", "phase (deg)"],
            [
                self.data_x,
                data.real,
                data.imag,
                20.0 * np.log10(np.abs(data) + sys.float_info.epsilon),
                self.displayed_phase(data),
            ],
        )

    def displayed_phase(self, data):
        """
        Returns the phase in degrees of data, the points of a sweep from its
        first point on: unwrapped along the sweep if unwrap_phase is True,
        else in [-180, 180] deg.

        The unwrapped phase of a point depends on all the points before it.
        """
        phase = np.angle(data)
        if self.unwrap_phase:
            phase = np.unwrap(phase)
        return np.rad2deg(phase)

    def magnitude_in_display_unit(self, data, index=slice(None)):
        """
        Returns the magnitude of data, the points data_avg[index], in
        display_unit: for 'dB', 20*log10(abs(data)); for 'Vpk', abs(data)
        times the output amplitude used for these points.
        """
        if self.display_unit == "Vpk":
            amplitudes = self.amplitude_list
            if amplitudes is None:  # no acquisition yet
                amplitudes = self.amplitude
            elif np.iterable(amplitudes):  # auto_amplitude: one per point
                amplitudes = np.asarray(amplitudes)[index]
            return np.abs(data) * amplitudes
        return 20.0 * np.log10(np.abs(data) + sys.float_info.epsilon)

    @property
    def last_valid_point(self):
        """
        Number of points of data_avg that hold data of the current run.

        It is a counter, not a function of current_point: in a notebook, the
        acquisition runs in a background thread and the widget handles its
        signals later, when current_point may already be reset to 0 at the end
        of the scan.
        """
        return self._n_valid_points
