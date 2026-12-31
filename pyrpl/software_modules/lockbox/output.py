import numpy as np

from ...attributes import (
    BoolProperty,
    FilterProperty,
    FloatProperty,
    FrequencyProperty,
    IntProperty,
    SelectProperty,
)
from ...curvedb import CurveDB
from ...hardware_modules.asg import Asg1
from ...hardware_modules.pid import Pid
from ...software_modules.lockbox.input import Signal
from ...widgets.module_widgets import OutputSignalWidget


class AdditionalFilterAttribute(FilterProperty):
    """Proxy to the inputfilter of the output's PID, which emits a signal when
    changed. While the output has no PID reserved, the value is kept here and
    applied when the PID is reserved."""

    def valid_frequencies(self, obj):
        pid = obj._pid_model
        return pid.__class__.inputfilter.valid_frequencies(pid)

    def get_value(self, obj):
        pid = getattr(obj, "_pid", None)
        if pid is not None:
            return pid.inputfilter
        if not hasattr(obj, "_additional_filter"):
            # no filter, in each filter stage of the PIDs of this FPGA profile
            obj._additional_filter = [0] * len(obj._pid_model.inputfilter)
        return obj._additional_filter

    def set_value(self, obj, value):
        obj._additional_filter = value
        pid = getattr(obj, "_pid", None)
        if pid is not None:
            pid.inputfilter = value
        obj.lockbox._signal_launcher.update_transfer_function.emit([obj])


class OutputSignal(Signal):
    """
    As many output signals as desired can be added to the lockbox. Each
    output defines:
      - name: the name of the output.
      - dc_gain: how much the model's variable is expected to change for 1 V
        on the output (in *unit*). With the correct sign, stages need a
        negative gain_factor (see the sign convention of Stage.gain_factor).
      - unit: see above, should be one of the units available in the model.
      - sweep_amplitude/offset/frequency/waveform: what properties to use when
        sweeping the output
      - output_channel: what physical output is used.
      - p/i/d: the gains to use in a loop: those values are to be understood as
        full loop gains (p in [1], i and d in [Hz]). ``d`` is the derivative
        unity-gain frequency, so smaller nonzero magnitudes mean more
        derivative gain.
      - derivative_filter_ratio: derivative roll-off frequency divided by
        the derivative unity-gain frequency.
      - additional_filter: a filter (4 cut-off frequencies) to add to the loop
        (in sweep and lock mode)
      - extra_module: extra module to add just before the output (usually iir).
      - extra_module_state: name of the state to use for the extra_module.
      - tf_curve: the index of the curve describing the analog transfer
        function behind the output.
      - tf_filter: alternatively, the analog transfer function can be specified
        by a filter (4 cut-off frequencies).
      - desired_unity_gain_frequency: desired value for unity gain frequency.
      - tf_type: ["flat", "curve", "filter"], how is the analog transfer
        function specified.
    """

    _widget_class = OutputSignalWidget
    _gui_attributes = [
        "unit",
        "sweep_amplitude",
        "sweep_offset",
        "sweep_frequency",
        "sweep_waveform",
        "dc_gain",
        "output_channel",
        "p",
        "i",
        "d",
        "derivative_filter_ratio",
        "additional_filter",
        "analog_filter_cutoff",
        "extra_module",
        "extra_module_state",
        "desired_unity_gain_frequency",
        "max_voltage",
        "min_voltage",
    ]
    _setup_attributes = _gui_attributes + ["assisted_design", "tf_curve", "tf_type"]
    # main attributes
    dc_gain = FloatProperty(default=1.0, min=-1e10, max=1e10, call_setup=True)
    output_channel = SelectProperty(options=["out1", "out2", "pwm0", "pwm1"])
    unit = SelectProperty(
        default="V/V",
        options=lambda inst: [u + "/V" for u in inst.lockbox._output_units],
        call_setup=True,
        ignore_errors=True,
    )
    tf_type = SelectProperty(["flat", "filter", "curve"], default="filter", call_setup=True)
    tf_curve = IntProperty(call_setup=True)
    # sweep properties
    sweep_amplitude = FloatProperty(default=1.0, min=-1, max=1, call_setup=True)
    sweep_offset = FloatProperty(default=0.0, min=-1, max=1, call_setup=True)
    sweep_frequency = FrequencyProperty(default=50.0, call_setup=True)
    sweep_waveform = SelectProperty(options=Asg1.waveforms, default="ramp", call_setup=True)
    # gain properties
    assisted_design = BoolProperty(default=True, call_setup=True)
    desired_unity_gain_frequency = FrequencyProperty(
        default=100.0, min=0, max=1e10, call_setup=True
    )
    analog_filter_cutoff = FrequencyProperty(
        default=0, min=0, max=1e10, increment=0.1, call_setup=True
    )
    p = FloatProperty(min=-1e10, max=1e10, call_setup=True)
    i = FloatProperty(min=-1e10, max=1e10, call_setup=True)
    d = FloatProperty(
        default=0.0,
        min=-Pid._DERIVATIVE_NORM,
        max=Pid._DERIVATIVE_NORM,
        increment=Pid.d.increment,
        call_setup=True,
        doc="Full-loop derivative unity-gain frequency [Hz]. Zero disables it.",
    )
    derivative_filter_ratio = FloatProperty(
        default=5.0,
        min=3.0,
        max=10.0,
        increment=0.1,
        call_setup=True,
        doc="Derivative roll-off divided by derivative unity-gain frequency.",
    )
    # additional filter properties
    additional_filter = AdditionalFilterAttribute()  # call_setup=True)
    extra_module = SelectProperty(["None", "iir", "pid", "iq"], call_setup=True)
    extra_module_state = SelectProperty(options=["None"], call_setup=True)
    # internal state of the output
    current_state = SelectProperty(options=["lock", "unlock", "sweep"], default="unlock")
    max_voltage = FloatProperty(
        default=1.0,
        min=-1.0,
        max=1.0,
        call_setup=True,
        doc="positive saturation voltage",
    )
    min_voltage = FloatProperty(
        default=-1.0,
        min=-1.0,
        max=1.0,
        call_setup=True,
        doc="negative saturation voltage",
    )

    def signal(self):
        """The PID of this output, or 'off' if the output was never used.
        Listing the signals (scopes, input selectors) must not reserve PIDs."""
        pid = getattr(self, "_pid", None)
        return pid.name if pid is not None else "off"

    @property
    def derivative_available(self):
        """Whether the selected FPGA profile implements the PID derivative."""
        return "pid_derivative" in self.pyrpl.rp.fpga_profile.capabilities

    @staticmethod
    def _scaled_pid_gains(p, i, d, external_loop_gain, gain_factor):
        """Convert full-loop P/I/D settings into hardware PID settings.

        P and I are ordinary gains and therefore scale with the requested
        stage gain.  The hardware's D setting is an inverse gain (a unity-gain
        frequency), so it scales by the reciprocal factor.
        """
        gain_scale = gain_factor / external_loop_gain
        p_pid = p * gain_scale
        i_pid = i * gain_scale
        d_pid = 0.0 if d == 0 or gain_scale == 0 else d / gain_scale
        return p_pid, i_pid, d_pid

    @staticmethod
    def _design_pid_response(
        frequencies,
        p,
        i,
        d,
        derivative_filter_ratio,
        analog_filter_cutoff,
        frequency_correction=1.0,
    ):
        """Return the PID and single-pole actuator response used for design."""
        derivative_filter_shift = 4
        if d != 0:
            derivative_filter_shift = Pid._select_derivative_filter_shift(
                abs(d) * derivative_filter_ratio,
                frequency_correction,
            )
        controller = Pid._pid_transfer_function(
            frequencies,
            p=p,
            i=i,
            d=d,
            derivative_filter_shift=derivative_filter_shift,
            frequency_correction=frequency_correction,
        )
        actuator = Pid._filter_transfer_function(
            frequencies,
            analog_filter_cutoff,
            frequency_correction=frequency_correction,
        )
        return controller * actuator

    @classmethod
    def _assisted_pi_gains(
        cls,
        unity_frequency,
        analog_filter_cutoff,
        d=0,
        derivative_filter_ratio=5.0,
        frequency_correction=1.0,
    ):
        """Choose P and I while accounting for a configured derivative term.

        The PI zero remains at the actuator pole.  Its common amplitude is
        then chosen so that the complete PID/actuator model has unit magnitude
        at ``unity_frequency``.
        """
        if unity_frequency <= 0:
            return 0.0, 0.0
        if d == 0:
            i = unity_frequency
            return (0.0 if analog_filter_cutoff == 0 else i / analog_filter_cutoff), i

        frequency = np.asarray([unity_frequency], dtype=float)
        p_per_i = 0.0 if analog_filter_cutoff == 0 else 1.0 / analog_filter_cutoff
        pi_basis = cls._design_pid_response(
            frequency,
            p=p_per_i,
            i=1.0,
            d=0,
            derivative_filter_ratio=derivative_filter_ratio,
            analog_filter_cutoff=analog_filter_cutoff,
            frequency_correction=frequency_correction,
        )[0]
        derivative = cls._design_pid_response(
            frequency,
            p=0,
            i=0,
            d=d,
            derivative_filter_ratio=derivative_filter_ratio,
            analog_filter_cutoff=analog_filter_cutoff,
            frequency_correction=frequency_correction,
        )[0]

        # |i * PI_basis + derivative| == 1 is a quadratic in the real
        # integral setting i.  Prefer the non-negative solution nearest the
        # legacy PI-only value (the requested crossover frequency).
        a = abs(pi_basis) ** 2
        b = 2.0 * np.real(pi_basis * np.conj(derivative))
        c = abs(derivative) ** 2 - 1.0
        discriminant = b * b - 4.0 * a * c
        if a == 0 or discriminant < 0:
            i = max(0.0, -b / (2.0 * a)) if a != 0 else 0.0
        else:
            root = np.sqrt(discriminant)
            roots = ((-b + root) / (2.0 * a), (-b - root) / (2.0 * a))
            candidates = [value for value in roots if value >= 0]
            i = (
                min(candidates, key=lambda value: abs(value - unity_frequency))
                if candidates
                else 0.0
            )
        p = 0.0 if analog_filter_cutoff == 0 else i / analog_filter_cutoff
        return p, i

    @classmethod
    def _pid_unity_frequency(
        cls,
        p,
        i,
        d,
        derivative_filter_ratio,
        analog_filter_cutoff,
        frequency_correction=1.0,
    ):
        """Estimate the crossover nearest the PI-only crossover."""
        if d == 0:
            return abs(i)
        sample_rate = 125e6 * frequency_correction
        frequencies = np.logspace(-3, np.log10(0.495 * sample_rate), 4096)
        magnitude = np.abs(
            cls._design_pid_response(
                frequencies,
                p=p,
                i=i,
                d=d,
                derivative_filter_ratio=derivative_filter_ratio,
                analog_filter_cutoff=analog_filter_cutoff,
                frequency_correction=frequency_correction,
            )
        )
        error = np.log(np.maximum(magnitude, np.finfo(float).tiny))
        crossings = np.flatnonzero(error[:-1] * error[1:] <= 0)
        if len(crossings) == 0:
            return float(frequencies[np.argmin(abs(error))])
        estimates = []
        log_frequencies = np.log(frequencies)
        for index in crossings:
            fraction = -error[index] / (error[index + 1] - error[index])
            estimates.append(
                np.exp(
                    log_frequencies[index]
                    + fraction * (log_frequencies[index + 1] - log_frequencies[index])
                )
            )
        reference = max(abs(i), frequencies[0])
        return float(min(estimates, key=lambda value: abs(np.log(value / reference))))

    @property
    def pid(self):
        """The PID of this output. The first access reserves it (see
        _reserve_pid): code that only needs what all PIDs share (register
        scaling, delay, clock correction) uses _pid_model instead."""
        if getattr(self, "_pid", None) is None:
            self._reserve_pid()
        return self._pid

    @property
    def _pid_model(self):
        """The PID of this output if it has one, otherwise any PID, which is
        read but neither reserved nor modified."""
        pid = getattr(self, "_pid", None)
        return pid if pid is not None else self.pyrpl.rp.pid0

    def _reserve_pid(self):
        """Reserve a PID when the lockbox first drives this output (sweep, lock
        or offset): reset it, connect it to output_channel, and update the
        modules that listen to this output by name, which resolved it to 'off'
        while it had no PID."""
        additional_filter = self.additional_filter  # no filter, unless set
        pid = self.pyrpl.pids.pop(self.name)
        self._pid = pid
        pid.p = 0
        pid.i = 0
        pid.d = 0
        pid.ival = 0
        pid.inputfilter = additional_filter
        # the PID keeps what its previous user wrote: a paused or differential
        # PID would not lock
        pid.paused = False
        pid.pause_gains = "off"
        pid.differential_mode_enabled = False
        self._setup_pid_output()
        self.lockbox._refresh_references(f"{self.lockbox.name}.outputs.{self.name}")

    @property
    def is_saturated(self):
        """
        Returns
        -------
        True: if the output has saturated
        False: otherwise
        """
        pid = getattr(self, "_pid", None)
        if pid is None:
            return False  # an output that was never used drives nothing
        # criterion for saturation: the integrator is at a limit (or beyond
        # it, with an FPGA image without anti-wind-up), and the output too.
        # The tolerance covers the resolution (a limit of 1 V reads 0.9999 V)
        # and the noise, which moves the integrator slightly off its limit.
        tolerance = 1e-3
        high = self.max_voltage - tolerance
        low = self.min_voltage + tolerance
        ival = pid.ival
        if low < ival < high:
            return False
        sample = getattr(self.pyrpl.rp.sampler, pid.name)
        at_limit = (ival >= high and sample >= high) or (ival <= low and sample <= low)
        # an output at rest may well be at a limit, e.g. at 0 V with a range
        # from 0 to 1 V: only an integrator that is switched on can saturate
        return bool(at_limit and pid.i != 0)

    def _setup_pid_output(self):
        self.pid.max_voltage = self.max_voltage
        self.pid.min_voltage = self.min_voltage
        if self.output_channel.startswith("out"):
            self.pid.output_direct = self.output_channel
            for pwm in [self.pyrpl.rp.pwm0, self.pyrpl.rp.pwm1]:
                if pwm.input == self.pid.name:
                    pwm.input = "off"
        elif self.output_channel.startswith("pwm"):
            self.pid.output_direct = "off"
            pwm = getattr(self.pyrpl.rp, self.output_channel)
            pwm.input = self.pid
        else:
            raise NotImplementedError(
                f"Selected output_channel '{self.output_channel}' is not implemented"
            )

    def _clear(self):
        """
        Free up resources associated with the output
        """

        if hasattr(self, "_pid") and self._pid is not None:
            self.pyrpl.pids.free(self._pid)
            self._pid = None
        super()._clear()

    def _disconnect(self):
        """Reset the PID of this output and disconnect it from out1, out2 and the PWMs."""
        pid = getattr(self, "_pid", None)
        if pid is None:
            return
        pid.p = 0
        pid.i = 0
        pid.d = 0
        pid.ival = 0
        pid.input = "off"
        pid.output_direct = "off"
        for pwm_name in ("pwm0", "pwm1"):
            pwm = getattr(self.pyrpl.rp, pwm_name, None)
            if pwm is not None and pwm.input == pid.name:
                pwm.input = "off"
        self.current_state = "unlock"

    def unlock(self, reset_offset=False):
        self.current_state = "unlock"
        pid = getattr(self, "_pid", None)
        if pid is None:
            return  # never used: nothing to unlock, and no PID to reserve
        pid.p = 0
        pid.i = 0
        pid.d = 0
        if reset_offset:
            pid.ival = 0
        # benefit from the occasion and do proper initialization
        self._setup_pid_output()

    def sweep(self):
        self.unlock(reset_offset=True)
        self.pid.input = self.lockbox.asg
        self.lockbox.asg.setup(
            amplitude=self.sweep_amplitude,
            offset=self.sweep_offset,
            frequency=self.sweep_frequency,
            waveform=self.sweep_waveform,
            trigger_source="immediately",
            cycles_per_burst=0,
        )
        self.pid.setpoint = 0.0
        self.pid.p = 1.0
        self.current_state = "sweep"

    def lock(self, input=None, setpoint=None, offset=None, gain_factor=None):
        """
        Closes the lock loop, using the required p and i parameters.
        """
        # store lock parameters in case an update is requested
        self._lock_input = self._lock_input if input is None else input
        self._lock_setpoint = self._lock_setpoint if setpoint is None else setpoint
        self._lock_gain_factor = self._lock_gain_factor if gain_factor is None else gain_factor
        # Parameter 'offset' is not internally stored because another call to 'lock()'
        # shouldnt reset the offset by default as this would un-lock an existing lock
        # self._setup_pid_output()  # optional to ensure that pid output is properly set
        self._setup_pid_lock(
            input=self._lock_input,
            setpoint=self._lock_setpoint,
            offset=offset,
            gain_factor=self._lock_gain_factor,
        )
        self.current_state = "lock"

    def _setup_pid_lock(self, input, setpoint, offset=None, gain_factor=1.0):
        """
        If current mode is "lock", updates the gains of the underlying pid module such that:
            - input.gain * pid.p * output.dc_gain = output.p
            - input.gain * pid.i * output.dc_gain = output.i
        """
        if isinstance(input, str):  # used to be basestring
            input = self.lockbox.inputs[input]

        external_loop_gain = self._external_loop_gain(input, setpoint)

        # we should avoid setting gains to infinity
        if external_loop_gain == 0:
            self._logger.warning(
                "External loop gain for output %s is zero. Skipping pid lock for this step. ",
                self.name,
            )
            if offset is not None:
                self.pid.ival = offset
        else:  # write values to pid module
            # set gains to zero before switching setpoint and input,
            # to avoid huge gains while transiting
            self.pid.p = 0
            self.pid.i = 0
            self.pid.d = 0
            self.pid.setpoint = input._setpoint_signal(setpoint)
            if self.extra_module != "None":
                module = getattr(self.pyrpl.rp, self.extra_module)
                module.input = input.signal()
                self.pid.input = module
                if self.extra_module == "iir":
                    external_loop_gain *= module.gain
                module.output_direct = "off"
            else:
                self.pid.input = input.signal()
            # set offset if applicable
            if offset is not None:
                self.pid.ival = offset
            # set gains
            # Sign convention, kept for compatibility with existing
            # configurations: the FPGA PID computes error = input - setpoint,
            # so the loop is stable when pid gain * d(input)/d(output) < 0.
            # The gains below have the sign of gain_factor / external_loop_gain.
            # When dc_gain and the input model describe the system exactly,
            # a positive gain_factor therefore gives positive feedback: such
            # stages need gain_factor < 0 (see Stage.gain_factor).
            p_pid, i_pid, d_pid = self._scaled_pid_gains(
                self.p,
                self.i,
                self.d,
                external_loop_gain,
                gain_factor,
            )
            self.pid.p = p_pid
            self.pid.i = i_pid
            if self.derivative_available:
                self.pid.derivative_filter_ratio = self.derivative_filter_ratio
                self.pid.d = d_pid
            if (
                np.abs(p_pid) < self.pid.__class__.p.increment
                or p_pid > self.pid.__class__.p.max
                or p_pid < self.pid.__class__.p.min
            ):
                self.lockbox._signal_launcher.p_gain_rounded.emit([self])
            else:
                self.lockbox._signal_launcher.p_gain_ok.emit([self])
            if (
                np.abs(i_pid) < self.pid.__class__.i.increment
                or i_pid > self.pid.__class__.i.max
                or i_pid < self.pid.__class__.i.min
            ):
                self.lockbox._signal_launcher.i_gain_rounded.emit([self])
            else:
                self.lockbox._signal_launcher.i_gain_ok.emit([self])

    def _external_loop_gain(self, input, setpoint):
        """Gain of the loop outside the PID, by which the full-loop gains p, i
        and d are divided to give the PID gains (see _scaled_pid_gains).

        The total loop is composed of the pid and external components. The
        external parts are 1) the output with the predefined gain and 2) the
        input (error signal) with a setpoint-dependent slope.
        """
        # 1) model the output: dc_gain converted into units of setpoint_unit_per_V
        output_unit = self.unit.split("/")[0]
        external_loop_gain = self.dc_gain * self.lockbox._unit_in_setpoint_unit(output_unit)
        # 2) model the input: slope comes in units of V_per_setpoint_unit,
        # which cancels previous unit and we end up with a dimensionless ext. gain.
        return external_loop_gain * input.expected_slope(setpoint)

    def _setup_offset(self, offset):
        self.pid.ival = offset

    def _setup(self):
        # synchronize assisted_design parameters with p/i setting
        self._setup_ongoing = True
        self._design_gains()
        self._setup_ongoing = False
        # re-enable lock/sweep/unlock with new parameters
        if self.current_state == "sweep":
            self.sweep()
        elif self.current_state == "unlock":
            self.unlock()
        elif self.current_state == "lock":
            self.lock()
        # plot current transfer function
        self.lockbox._signal_launcher.update_transfer_function.emit([self])

    def _design_gains(self):
        """With assisted_design, compute p and i from the desired unity-gain
        frequency and the analog filter cutoff. Otherwise, compute these two
        from p and i."""
        design_d = self.d if self.derivative_available else 0
        if self.assisted_design:
            self.p, self.i = self._assisted_pi_gains(
                self.desired_unity_gain_frequency,
                self.analog_filter_cutoff,
                d=design_d,
                derivative_filter_ratio=self.derivative_filter_ratio,
                frequency_correction=self._pid_model._frequency_correction,
            )
        else:
            if self.p == 0:
                self.analog_filter_cutoff = 0
            else:
                self.analog_filter_cutoff = self.i / self.p
            self.desired_unity_gain_frequency = self._pid_unity_frequency(
                self.p,
                self.i,
                design_d,
                self.derivative_filter_ratio,
                self.analog_filter_cutoff,
                frequency_correction=self._pid_model._frequency_correction,
            )

    ##############################
    # transfer function plotting #
    ##############################
    def tf_freqs(self):
        """
        Frequency values to plot the transfer function. Frequency (abcissa) of
        the tf_curve if tf_type=="curve", else: logspace(0, 6, 20000)
        """
        if self.tf_type == "curve":  # req axis should be that of the curve
            try:
                c = CurveDB.get(self.tf_curve)
            except (OSError, TypeError, ValueError, EOFError):
                self._logger.warning("Cannot load specified transfer function %s", self.tf_curve)
            else:
                return c.data.index
        # by default
        return np.logspace(0, 6, 2000)

    def transfer_function_controller(self, freqs, stage):
        """
        Returns the design transfer function between input and output,
        at the specified stage.
        """
        input = self.lockbox.inputs[stage.input]
        external_loop_gain = self._external_loop_gain(input, stage.setpoint)
        p, i, d = self._scaled_pid_gains(
            self.p,
            self.i,
            self.d,
            external_loop_gain,
            stage.gain_factor,
        )

        p = Pid.p.validate_and_normalize(self._pid_model, p)
        i = Pid.i.validate_and_normalize(self._pid_model, i)
        derivative_filter_shift = 4
        if self.derivative_available:
            d = Pid.d.validate_and_normalize(self._pid_model, d)
            if d != 0:
                derivative_filter_shift = Pid._select_derivative_filter_shift(
                    abs(d) * self.derivative_filter_ratio,
                    self._pid_model._frequency_correction,
                )
        else:
            d = 0

        result = Pid._transfer_function(
            freqs,
            p=p,
            i=i,
            d=d,
            derivative_filter_shift=derivative_filter_shift,
            frequency_correction=self._pid_model._frequency_correction,
            filter_values=self.additional_filter,
            module_delay_cycle=self._pid_model._delay,
        )
        if self.extra_module == "iir":
            result *= self.pyrpl.rp.iir.transfer_function(freqs)
        return result

    def transfer_function(self, freqs):
        """
        Returns the design open-loop transfer function for the output (including analog plant)
        """
        analog_tf = np.ones(len(freqs), dtype=complex)
        if self.tf_type == "filter":
            # use logic implemented in PID to simulate analog filters
            analog_tf = Pid._filter_transfer_function(freqs, self.analog_filter_cutoff)
        if self.tf_type == "curve":
            curve = CurveDB.get(self.tf_curve)
            x = curve.data.index
            y = curve.data.values
            # sample the curve transfer function at the requested frequencies
            ampl = np.interp(freqs, x, np.abs(y))
            phase = np.interp(freqs, x, np.unwrap(np.angle(y)))
            analog_tf = ampl * np.exp(1j * phase)
        # multiply by PID transfer function to get the loop transfer function
        # same as Pid.transfer_function(freqs) but avoids reading registers form FPGA
        d = self.d if self.derivative_available else 0
        derivative_filter_shift = 4
        if d != 0:
            derivative_filter_shift = Pid._select_derivative_filter_shift(
                abs(d) * self.derivative_filter_ratio,
                self._pid_model._frequency_correction,
            )
        result = analog_tf * Pid._transfer_function(
            freqs,
            p=self.p,
            i=self.i,
            d=d,
            derivative_filter_shift=derivative_filter_shift,
            frequency_correction=self._pid_model._frequency_correction,
            filter_values=self.additional_filter,
            module_delay_cycle=self._pid_model._delay,
        )
        if self.extra_module == "iir":
            result *= self.pyrpl.rp.iir.transfer_function(freqs) / self.pyrpl.rp.iir.gain
        return result

    # TODO: re-implement this function for if an iir filter is set
    # def setup_iir(self, **kwargs):
    #     """
    #     Inserts an iir filter before the output pid. For correct routing,
    #     the pid input must be set correctly, as the iir filter will reuse
    #     the pid input setting as its own input and send its output through
    #     the pid.
    #
    #     Parameters
    #     ----------
    #     kwargs: dict
    #         Any kwargs that are accepted by IIR.setup(). By default,
    #         the output's iir section in the config file is used for these
    #         parameters.
    #
    #     Returns
    #     -------
    #     None
    #     """
    #     # load data from config file
    #     try:
    #         iirconfig = self._config.iir._dict
    #     except KeyError:
    #         logger.debug("No iir filter was defined for output %s. ",
    #                      self._name)
    #         return
    #     else:
    #         logger.debug("Setting up IIR filter for output %s. ", self._name)
    #     # overwrite defaults with kwargs
    #     iirconfig.update(kwargs)
    #     if 'curve' in iirconfig:
    #         iirconfig.update(bodefit.iirparams_from_curve(
    #             id=iirconfig.pop('curve')))
    #     else:
    #         # workaround for complex numbers from yaml
    #         iirconfig["zeros"] = [complex(n) for n in iirconfig.pop("zeros")]
    #         iirconfig["poles"] = [complex(n) for n in iirconfig.pop("poles")]
    #     # get module
    #     if not hasattr(self, "iir"):
    #         self.iir = self._rp.iirs.pop()
    #         logger.debug("IIR filter retrieved for output %s. ", self._name)
    #     # output_direct off, since iir goes through pid
    #     iirconfig["output_direct"] = "off"
    #     # input setting -> copy the pid input if it is not erroneously on iir
    #     pidinput = self.pid.input
    #     if pidinput != 'iir':
    #         iirconfig["input"] = pidinput
    #     # setup
    #     self.iir.setup(**iirconfig)
    #     # route iir output through pid
    #     self.pid.input = self.iir.name


class PiezoOutput(OutputSignal):
    unit = SelectProperty(
        default="m/V",
        options=lambda inst: [u + "/V" for u in inst.lockbox._output_units],
        call_setup=True,
        ignore_errors=True,  # the saved unit may belong to another lockbox class
    )
