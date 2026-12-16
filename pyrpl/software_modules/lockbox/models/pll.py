"""Phase-locked loops (PLL).

Both lockbox models lock the phase of a signal to the local oscillator (LO) of
IQ modules:

- ``Pll``: the LO has a fixed frequency, the reference. The lockbox output
  tunes the frequency of the oscillator that produces the signal, e.g. the
  current or the piezo of a laser whose beat note with another laser enters
  in1.
- ``VcoPll``: the lockbox output tunes the LO itself, through the VCO of the
  IQ modules (FPGA profiles with the capability ``iq_vco``, e.g. cordic_vco).
  The LO then follows the signal. If the IQ module also drives a resonator
  and demodulates its response (``drive_amplitude`` of the input), the loop
  tracks the resonance: it holds the phase of the response at the setpoint.
  Set ``resonance_halfwidth`` of the lockbox to the half width of the
  resonance: the gains are designed for it.

The variable of both models is the phase of the signal relative to the LO,
in ``setpoint_unit`` (deg, rad or turn). A ``PllInput`` measures it with one
of three detectors of its IQ module (``detector``):

- ``"cordic"``: unwrapped phase, independent of the signal amplitude. Only
  IQ0 and IQ1 of the CORDIC profiles have it. It takes the phase of the
  full-width demodulated quadratures (``quadrature_factor`` does not matter).
  ``cordic_gain`` sets the scale: 0.5 V * cordic_gain per turn, over
  +-2 / cordic_gain turns around the setpoint (the phase register of the IQ
  module brings the setpoint near 0), with a resolution of
  2**-12 / cordic_gain turn. A new phase every 136 ns.
- ``"quadrature"``: the demodulated quadrature,
  amplitude * sin(phase - quadrature_phase). Any IQ module. The amplitude is
  measured by ``calibrate()``, the slope depends on it, and the capture
  range is +-90 deg.
- ``"pfd"``: the legacy phase-frequency detector of the IQ modules without
  CORDIC. It counts the zero crossings of the input against those of the LO:
  1/8192 V per turn over +-8191 turns, so that it also pulls in a frequency
  offset. It counts every zero crossing of the raw input: the noise of an
  analog signal adds counts until the counter saturates. Filter the signal
  first, e.g. with another IQ module set up as a band-pass
  (``output_signal="output_direct"``), selected as ``input_signal``. The PID
  setpoint has a resolution of one count, so the lock points are at whole
  turns: shift the phase of the signal (e.g. with the band-pass) to lock
  elsewhere. With pid.p <= 2048, the unity-gain frequency is at most about
  0.04 Hz per Hz/V of the output's ``dc_gain``.

The phase plant is an integrator: the phase moves by one turn per second for
each Hz of frequency offset. The outputs (``FrequencyOutput``, ``VcoOutput``)
therefore use their own loop model, see ``FrequencyOutput``. With the
lockbox's sign convention, a stage needs a negative ``gain_factor`` when the
outputs' ``dc_gain`` has the right sign (the default stage has -1).

Offload: a fast actuator often has a small range (e.g. the fast piezo of a
laser). Slower actuators with a larger range (a slow piezo, the temperature)
can bring it back to the middle of its range while it keeps the phase
locked. Add, with "+ Add input" and the "+" tab of the outputs (or
``_add_input`` and ``_add_output``):

- an ``OffloadOutput`` for the slow actuator,
- an ``OffloadInput`` that reads the fast output (``input_signal``),

and a stage after the phase lock whose input is the ``OffloadInput``, with
the slow output locked (``lock_on`` True), the fast one left locked
(``lock_on`` "ignore") and ``gain_factor`` -1. The setpoint of this stage is
not used: the slow output brings the fast one to the ``target_voltage`` of
the ``OffloadInput``. A third actuator can offload the second one in the
same way. For example, from a script::

    from pyrpl.software_modules.lockbox.models import OffloadInput, OffloadOutput

    slow = lockbox._add_output(OffloadOutput, name="slow")
    slow.setup(output_channel="pwm0", unit="MHz/V", dc_gain=-50.0,
               desired_unity_gain_frequency=1.0)
    offload = lockbox._add_input(OffloadInput, name="offload")
    offload.input_signal = "lockbox.outputs.frequency"
    lockbox.sequence.append({"input": "offload", "gain_factor": -1.0,
                             "outputs": {"frequency": {"lock_on": "ignore"},
                                         "slow": {"lock_on": True}}})

The unity-gain frequency of an offload must be well below that of the
output it offloads.
"""

import inspect
import logging
from collections import OrderedDict

import numpy as np

from ....attributes import (
    FloatProperty,
    FrequencyProperty,
    FrequencyRegister,
    PhaseProperty,
    SelectProperty,
)
from ....module_attributes import ModuleListProperty
from .. import (
    InputFromOutput,
    InputSignal,
    InsufficientResourceError,
    IqFilterProperty,
    IqQuadratureFactorProperty,
    Lockbox,
    LockboxModuleDictProperty,
    OutputSignal,
)
from ..stage import Stage


class PllBandwidthProperty(IqFilterProperty):
    """Low-pass filters of the demodulated quadratures [Hz]. Default: the
    valid value nearest 1 kHz."""

    _DEFAULT = 1000.0

    def get_value(self, instance):
        iq = getattr(instance, "_iq", None)
        if iq is not None:
            return iq.bandwidth
        if not hasattr(instance, "_" + self.name):
            valid = [f for f in self.valid_frequencies(instance) if f > 0]
            default = min(valid, key=lambda f: abs(np.log(f / self._DEFAULT)))
            setattr(instance, "_" + self.name, [default, default])
        return getattr(instance, "_" + self.name)


class PllInput(InputSignal):
    """Phase of the input signal relative to the local oscillator (LO), measured
    by an IQ module at the lockbox frequency (see the module docstring for the
    detectors)."""

    _gui_attributes = [
        "input_signal",
        "detector",
        "cordic_gain",
        "bandwidth",
        "quadrature_factor",
        "quadrature_phase",
        "drive_amplitude",
        "drive_output",
    ]
    _setup_attributes = _gui_attributes

    # DSP signal per turn of phase (cordic: at cordic_gain 1)
    _VOLTS_PER_TURN = {"cordic": 0.5, "pfd": 2.0**-13}
    # lock points are kept this far (turns) from the end of the detector range
    # (cordic: at cordic_gain 1)
    _TURN_LIMIT = {"cordic": 1.75, "pfd": 8000.0}
    # the IQ module shifts the measured phase in steps of 1/8192 turn (its
    # sine table), so that the setpoint of the cordic detector is near 0
    _PHASE_STEPS_PER_TURN = 2**13
    # the sampler reads the DSP signals in units of 1 / (2**13 - 1) V, the PID
    # setpoint register (and the scales above) in units of 1 / 2**13 V
    _SAMPLER_SCALE = (2**13 - 1) / 2**13

    detector = SelectProperty(
        options=lambda inst: inst._detector_options(),
        call_setup=True,
        ignore_errors=True,
        doc="Phase detector: 'cordic' (IQ0/IQ1 of the CORDIC profiles), "
        "'quadrature' (any IQ module) or 'pfd' (IQ modules without CORDIC).",
    )
    cordic_gain = SelectProperty(
        options=[2**shift for shift in range(7)],
        default=1,
        call_setup=True,
        doc="Detector 'cordic': scale of the phase, 0.5 V * cordic_gain per "
        "turn. The detector saturates beyond +-2 / cordic_gain turns from "
        "the setpoint; its resolution is 2**-12 / cordic_gain turn. The PID "
        "gains scale by 1 / cordic_gain.",
    )
    bandwidth = PllBandwidthProperty(call_setup=True)
    quadrature_factor = IqQuadratureFactorProperty(
        default=1.0,
        call_setup=True,
        doc="Gain of the demodulated quadrature of the quadrature detector "
        "(cordic and pfd do not use it): its amplitude is quadrature_factor "
        "* (signal amplitude) / 2, at most 1 V, with a resolution of 0.12 mV.",
    )
    quadrature_phase = PhaseProperty(
        call_setup=True,
        doc="Detector 'quadrature': phase [deg] where the quadrature crosses "
        "zero with a positive slope, i.e. where it is the most sensitive. "
        "Set it to the setpoint.",
    )
    drive_amplitude = FloatProperty(
        min=-1,
        max=1,
        default=0.0,
        call_setup=True,
        doc="Amplitude [V] of the LO sent to drive_output, e.g. to drive a "
        "resonator. 0: the IQ module only demodulates.",
    )
    drive_output = SelectProperty(["out1", "out2"], call_setup=True)

    def __init__(self, parent, name=None):
        # turns added to the setpoint: the lock point is the one nearest the
        # current phase (see _setpoint_signal)
        self._turn_offset = 0
        # cordic: phase [turns] subtracted from the measured phase by the
        # phase register of the IQ module, the setpoint rounded to its steps
        self._center = 0.0
        super().__init__(parent, name=name)

    # IQ modules and detectors
    def _cordic_iq_names(self):
        try:
            return list(self.pyrpl.rp.fpga_profile.hardware.get("iq_cordic_modules", []))
        except AttributeError:
            return []

    def _all_iq_names(self):
        return [module.name for module in self.pyrpl.iqs.all_modules]

    def _detector_options(self):
        cordic = self._cordic_iq_names()
        names = self._all_iq_names()
        options = []
        if any(name in cordic for name in names):
            options.append("cordic")
        options.append("quadrature")
        if any(name not in cordic for name in names):
            options.append("pfd")
        return options

    def _iq_names(self):
        """The IQ modules that have the selected detector."""
        cordic = self._cordic_iq_names()
        names = self._all_iq_names()
        if self.detector == "cordic":
            return [name for name in names if name in cordic]
        if self.detector == "pfd":
            return [name for name in names if name not in cordic]
        return names

    @property
    def iq(self):
        """The IQ module of this input, reserved at the first access (the
        first setup of the input)."""
        if getattr(self, "_iq", None) is None:
            self._iq = self.pyrpl.iqs.pop(self.name, names=self._iq_names())
            # modules that listen to this input resolved it to 'off' until now
            self.lockbox._refresh_references(f"{self.lockbox.name}.inputs.{self.name}")
        return self._iq

    def signal(self):
        """The IQ module of this input, or 'off' before the input is set up.
        Listing the signals (scopes, input selectors) must not reserve IQs."""
        iq = getattr(self, "_iq", None)
        return iq.name if iq is not None else "off"

    def _disconnect(self):
        """Stop the drive and the VCO of the IQ module."""
        iq = getattr(self, "_iq", None)
        if iq is None:
            return
        iq.amplitude = 0
        iq.output_direct = "off"
        if "vco_on" in iq._setup_attributes:
            iq.vco_on = False

    def _release_iq(self):
        iq = getattr(self, "_iq", None)
        if iq is not None:
            self._disconnect()
            self.pyrpl.iqs.free(iq)
            self._iq = None

    def _clear(self):
        self._release_iq()
        super()._clear()

    def _setup(self):
        iq = getattr(self, "_iq", None)
        if iq is not None and iq.name not in self._iq_names():
            self._release_iq()  # the new detector needs another IQ module
        # read the settings before reserving an IQ module: bandwidth and
        # quadrature_factor read the registers of a reserved one
        frequency = self.lockbox.frequency
        settings = dict(
            input=self._input_signal_dsp_module(),
            frequency=frequency,
            amplitude=self.drive_amplitude,
            # the phase register adds to the measured phase: the quadrature
            # is amplitude * cos(phase + register)
            phase=self._iq_phase(),
            bandwidth=self.bandwidth,
            acbandwidth=frequency / 128.0,
            quadrature_factor=self.quadrature_factor,
            gain=0,
            output_signal=self.detector,
            # without a drive, leave the analog outputs to other modules
            output_direct=self.drive_output if self.drive_amplitude != 0 else "off",
            # settings that a previous user of the IQ module may have changed
            modulation_at_2f="off",
            demodulation_at_2f="off",
            trigger_source="immediately",
        )
        try:
            iq = self.iq
        except InsufficientResourceError as error:
            # e.g. the only IQ module with the detector belongs to the network
            # analyzer: loading the lockbox must not fail
            self._logger.error(
                "Input %s cannot reserve an IQ module with the detector %s: %s",
                self.name,
                self.detector,
                error,
            )
            return
        if "vco_on" in iq._setup_attributes:
            settings.update(self.lockbox._vco_settings())
        # setup() also synchronizes the LOs of all IQ modules
        iq.setup(**settings)
        if self.detector == "pfd":
            self._reset_pfd()
        if "cordic_gain" in iq._setup_attributes:
            iq.cordic_gain = self._effective_cordic_gain()  # also restarts the turn count
        self._turn_offset = 0

    def _iq_phase(self):
        """Phase register [deg] of the IQ module for the detector."""
        if self.detector == "quadrature":
            return -90.0 - self.quadrature_phase
        if self.detector == "cordic":
            return -360.0 * self._center
        return 0.0

    def _effective_cordic_gain(self):
        """cordic_gain if the IQ module of the detector has it, else 1."""
        iq = getattr(self, "_iq", None)
        if self.detector == "cordic" and iq is not None and "cordic_gain" in iq._setup_attributes:
            return self.cordic_gain
        return 1

    def _volts_per_turn(self):
        if self.detector == "cordic":
            return self._VOLTS_PER_TURN["cordic"] * self._effective_cordic_gain()
        return self._VOLTS_PER_TURN[self.detector]

    def _turn_limit(self):
        if self.detector == "cordic":
            return self._TURN_LIMIT["cordic"] / self._effective_cordic_gain()
        return self._TURN_LIMIT[self.detector]

    def _center_on(self, target):
        """Shift the measured phase of the cordic detector by the phase step
        nearest target [turns], so that the lock point is near 0."""
        steps = self._PHASE_STEPS_PER_TURN
        center = np.round(target * steps) / steps
        change = abs(center - self._center)
        if change > 0:
            self._center = float(center)
            self.iq.phase = self._iq_phase()
        # Restart the turn count in [-0.5, 0.5) turn: with a gain, the only
        # lock point in range is the central one; at gain 1 after a large
        # shift, which the count could take for a turn.
        if self._effective_cordic_gain() > 1 or change > 0.2:
            self.iq.cordic_gain = self._effective_cordic_gain()

    def _reset_pfd(self):
        self.iq.pfd_on = False
        self.iq.pfd_on = True

    def _read_signal(self, n=5):
        """Mean of n samples of the detector output [V]."""
        sampler = self.pyrpl.rp.sampler
        samples = [getattr(sampler, self.iq.name) for _ in range(n)]
        return float(np.mean(samples)) * self._SAMPLER_SCALE

    def stats(self, t=None):
        """Mean, rms, max and min of the detector output [V], on the scale of
        the PID setpoint: on the sampler scale, a pfd count of 1000 turns
        would read 0.12 turn off its lock point."""
        return tuple(value * self._SAMPLER_SCALE for value in super().stats(t))

    # model
    @property
    def plot_range(self):
        unit = self.lockbox._unit_in_setpoint_unit("turn")
        if self.detector == "cordic":
            # the range of the detector around the setpoint
            half = min(0.5, 2.0 / self._effective_cordic_gain())
            return np.linspace(self._center - half, self._center + half, 201) * unit
        return np.linspace(-0.5 * unit, 0.5 * unit, 201)

    def _turns(self, phase):
        return np.asarray(phase, dtype=float) * self.lockbox._setpoint_unit_in_unit("turn")

    def expected_signal(self, phase):
        turns = self._turns(phase)
        if self.detector == "quadrature":
            amplitude = self.calibration_data.amplitude
            return amplitude * np.sin(2 * np.pi * (turns - self.quadrature_phase / 360.0))
        # cordic: linear, also beyond the range of the detector, where it
        # saturates, so that the slope does not depend on the lock point
        center = self._center if self.detector == "cordic" else 0.0
        return (turns + self._turn_offset - center) * self._volts_per_turn()

    def is_locked(self, loglevel=logging.INFO, setpoint=None):
        if self.detector == "cordic" and abs(self.mean) > 0.999:
            self._logger.log(
                loglevel,
                "Not locked: input %s, the cordic detector saturates (%.4f V).",
                self.name,
                self.mean,
            )
            return False
        return super().is_locked(loglevel=loglevel, setpoint=setpoint)

    def _setpoint_signal(self, setpoint):
        """The cordic and pfd detectors unwrap the phase: the lock point is
        the setpoint plus the number of turns that brings it nearest the
        current phase."""
        if self.detector in self._VOLTS_PER_TURN:
            target = float(self._turns(setpoint))
            if self.detector == "cordic":
                self._center_on(target)
                target -= self._center
            if self.detector == "pfd" and abs(self._read_signal()) > 0.9:
                self._reset_pfd()  # saturated counter
            current = self._read_signal() / self._volts_per_turn()
            if self.detector == "pfd" and abs(target - np.round(target)) > 1e-3:
                self._logger.warning(
                    "Input %s: the pfd detector locks at whole turns only (the "
                    "PID setpoint has a resolution of one count, one turn), so the "
                    "setpoint %g %s is rounded. To lock at another phase, shift the "
                    "phase of the signal, e.g. with the band-pass in front of it.",
                    self.name,
                    setpoint,
                    self.lockbox.setpoint_unit,
                )
            offset = int(np.round(current - target))
            limit = self._turn_limit()
            while target + offset > limit:
                offset -= 1
            while target + offset < -limit:
                offset += 1
            self._turn_offset = offset
        elif self.calibration_data.amplitude == 0:
            self._logger.warning(
                "Input %s has no quadrature amplitude: calibrate it first.", self.name
            )
        return super()._setpoint_signal(setpoint)


class OffloadInput(InputFromOutput):
    """Voltage of a fast output (input_signal), for an offload stage: an
    OffloadOutput locked on this input brings the fast output to
    target_voltage, while the fast output keeps the phase locked. The
    setpoint of the stage is not used.

    The input is locked when the fast output is locked on its own input, at
    the setpoint of its lock.
    """

    _gui_attributes = ["target_voltage"]
    _setup_attributes = _gui_attributes

    target_voltage = FloatProperty(
        default=0.0,
        min=-1.0,
        max=1.0,
        call_setup=True,
        doc="Voltage [V] of the fast output that the offload holds: the middle "
        "of its range (min_voltage, max_voltage), 0 for the full range.",
    )

    def _setup(self):
        # a new target applies to the outputs locked on this input
        if not hasattr(self.lockbox, "_outputs"):
            return
        for output in self.lockbox.outputs:
            if output.current_state == "lock" and self._is_lock_input_of(output):
                output.pid.setpoint = self._setpoint_signal(None)

    def _is_lock_input_of(self, output):
        lock_input = getattr(output, "_lock_input", None)
        return lock_input is self or lock_input == self.name

    def expected_signal(self, setpoint):
        return self.target_voltage + 0.0 * np.asarray(setpoint, dtype=float)

    def _setpoint_signal(self, setpoint):
        return self.target_voltage

    def is_locked(self, loglevel=logging.INFO):
        output = self._selected_output()
        if output is None or output.current_state != "lock":
            self._logger.log(
                loglevel,
                "Not locked: input %s reads an output that is not locked.",
                self.name,
            )
            return False
        lock_input = getattr(output, "_lock_input", None)
        if isinstance(lock_input, str):
            inputs = self.lockbox.inputs  # a ModuleDict: no get()
            lock_input = inputs[lock_input] if lock_input in inputs else None  # noqa: SIM401
        if lock_input is None or lock_input is self:
            self._logger.log(
                loglevel, "Not locked: output %s is not locked on an input.", output.name
            )
            return False
        if "setpoint" in inspect.signature(lock_input.is_locked).parameters:
            return lock_input.is_locked(loglevel=loglevel, setpoint=output._lock_setpoint)
        return lock_input.is_locked(loglevel=loglevel)


class _FrequencyActuator(OutputSignal):
    """Output that tunes the frequency of the signal relative to the LO."""

    _UNIT_IN_HZ = {"Hz": 1.0, "kHz": 1e3, "MHz": 1e6}

    unit = SelectProperty(
        default="Hz/V",
        options=[unit + "/V" for unit in _UNIT_IN_HZ],
        call_setup=True,
        ignore_errors=True,  # the saved unit may belong to another output class
    )
    dc_gain = FloatProperty(
        default=1.0,
        min=-1e10,
        max=1e10,
        call_setup=True,
        doc="Change of the signal frequency for 1 V on the output [unit]. With "
        "the right sign, stages need a negative gain_factor.",
    )

    def _frequency_gain(self):
        """Change of the signal frequency relative to the LO [Hz] for 1 V."""
        return self.dc_gain * self._UNIT_IN_HZ[self.unit.split("/")[0]]

    _lock_refused = False

    def _lock_error(self, input):
        """Why this output cannot lock on input (its loop model does not
        apply), or None."""
        return None

    def lock(self, input=None, setpoint=None, offset=None, gain_factor=None):
        super().lock(input=input, setpoint=setpoint, offset=offset, gain_factor=gain_factor)
        if self._lock_refused:
            self.unlock()  # not "lock", which would retry at each setting change

    def _setup_pid_lock(self, input, setpoint, offset=None, gain_factor=1.0):
        if isinstance(input, str):
            input = self.lockbox.inputs[input]
        error = self._lock_error(input)
        self._lock_refused = error is not None
        if error is not None:
            # formatted here: the DuplicateFilter of the module loggers drops a
            # message whose format string is that of the previous one
            self._logger.error(f"Output {self.name} does not lock on input {input.name}: {error}.")
            return
        super()._setup_pid_lock(input, setpoint, offset=offset, gain_factor=gain_factor)


class FrequencyOutput(_FrequencyActuator):
    """Output that tunes a frequency: that of the oscillator producing the
    signal, through out1, out2 or a PWM output.

    The phase of the signal is the integral of its frequency, so the loop
    outside the PID is f_K / (hw + j f), where hw is the resonance_halfwidth
    of the lockbox and f_K = dc_gain * (input slope in V per turn) / (2 pi).
    The full-loop gains are p = pid.p * f_K [Hz], the unity-gain frequency of
    a proportional loop, and i = pid.i * f_K [Hz^2].

    Assisted design: the loop gain is 1 at desired_unity_gain_frequency, and
    the PI corner (i / p) is hw, which cancels the resonance and leaves a
    single integrator, but at least desired_unity_gain_frequency / 4, so that
    a frequency offset leaves no phase error when hw is small (a free
    oscillator: 76 deg of phase margin). Without assisted design, set p and
    i, e.g. i = 0 for a proportional loop.
    """

    def _lock_error(self, input):
        if isinstance(input, OffloadInput):
            return "an OffloadOutput, not a FrequencyOutput, offloads another output"
        return None

    def _external_loop_gain(self, input, setpoint):
        """f_K [Hz]: the loop outside the PID is f_K / (hw + j f)."""
        volts_per_turn = input.expected_slope(setpoint) * self.lockbox._unit_in_setpoint_unit(
            "turn"
        )
        return self._frequency_gain() * volts_per_turn / (2 * np.pi)

    @staticmethod
    def _unity_gain_frequency(p, i, halfwidth):
        """Frequency where |(p + i / (j f)) / (halfwidth + j f)| = 1."""
        b = p**2 - halfwidth**2
        return float(np.sqrt(0.5 * (b + np.sqrt(b**2 + 4 * i**2))))

    def _design_gains(self):
        halfwidth = self.lockbox.resonance_halfwidth
        if self.assisted_design:
            unity = self.desired_unity_gain_frequency
            if unity <= 0:
                self.p, self.i = 0.0, 0.0
                return
            corner = max(halfwidth, unity / 4.0)
            p = np.sqrt(unity**2 + halfwidth**2) / np.sqrt(1.0 + (corner / unity) ** 2)
            self.p, self.i = float(p), float(p * corner)
        else:
            self.desired_unity_gain_frequency = self._unity_gain_frequency(
                self.p, self.i, halfwidth
            )

    def transfer_function(self, freqs):
        """Design open-loop transfer function, including the phase plant."""
        freqs = np.asarray(freqs, dtype=float)
        return super().transfer_function(freqs) / (self.lockbox.resonance_halfwidth + 1j * freqs)


class VcoOutput(FrequencyOutput):
    """The PID tunes the LO of the IQ modules of the lockbox inputs (their
    VCO, FPGA profiles with the capability iq_vco). The LO frequency is the
    lockbox frequency + dc_gain * PID output: max_voltage and min_voltage
    limit the tuning range, and the frequency resolution is dc_gain / 8192.
    """

    # no analog output: the output widget hides these settings
    _hidden_gui_attributes = ("output_channel", "analog_filter_cutoff")

    dc_gain = FloatProperty(
        default=100.0,
        min=-1e10,
        max=1e10,
        call_setup=True,
        doc="VCO range: change of the LO frequency for 1 V of the PID [unit]. "
        "Stages need a negative gain_factor when it is positive.",
    )

    def _frequency_gain(self):
        # the phase of the signal relative to the LO decreases when the LO
        # frequency increases
        return -super()._frequency_gain()

    def _vco_range(self):
        """LO frequency change for 1 V [Hz]."""
        return -self._frequency_gain()

    def _setup_pid_output(self):
        pid = self.pid
        pid.max_voltage = self.max_voltage
        pid.min_voltage = self.min_voltage
        pid.output_direct = "off"
        for pwm in (self.pyrpl.rp.pwm0, self.pyrpl.rp.pwm1):
            if pwm.input == pid.name:
                pwm.input = "off"
        if "iq_vco" not in self.pyrpl.rp.fpga_profile.capabilities:
            self._logger.error(
                "Output %s needs an FPGA profile with an IQ VCO (e.g. cordic_vco), not %s.",
                self.name,
                self.pyrpl.rp.fpga_profile.id,
            )
            return
        self.lockbox._connect_vco()

    def _disconnect(self):
        super()._disconnect()
        self.lockbox._connect_vco(exclude=self)

    def _clear(self):
        if getattr(self, "_pid", None) is not None:
            self.lockbox._connect_vco(exclude=self)
        super()._clear()


class OffloadOutput(_FrequencyActuator):
    """Slow frequency actuator with a large range (e.g. a piezo behind a
    high-voltage amplifier, or the temperature of a laser) that offloads a
    faster output: locked on an OffloadInput that reads the fast output, it
    brings the fast output to the input's target_voltage, while the fast
    output keeps the phase locked. It can also offload another
    OffloadOutput.

    Within the bandwidth of the fast loop, the fast output compensates the
    frequency changes of this one, so the loop outside the PID is flat:
    -dc_gain / (dc_gain of the fast output), with the signs of their effect
    on the frequency of the signal relative to the LO (a VcoOutput has the
    opposite sign). The gains are designed as for a plain OutputSignal: an
    integrator with its unity gain at desired_unity_gain_frequency, which
    must be well below the bandwidth of the fast loop, and a proportional
    part that compensates the low-pass of the actuator if
    analog_filter_cutoff > 0. Stages need a negative gain_factor.
    """

    def _lock_error(self, input):
        if not isinstance(input, OffloadInput):
            return (
                "an OffloadOutput locks on an OffloadInput that reads the output "
                "it offloads (a FrequencyOutput locks the phase)"
            )
        fast = input._selected_output()
        if fast is None:
            return f"input {input.name} reads no output"
        if fast is self:
            return "it cannot offload itself"
        if not isinstance(fast, _FrequencyActuator) or fast._frequency_gain() == 0:
            return f"output {fast.name} has no frequency gain (dc_gain)"
        if getattr(fast, "_pid", None) is None:
            return f"output {fast.name} is not in use: lock it first"
        return None

    def _external_loop_gain(self, input, setpoint):
        """Change of the fast output for 1 V on this one [V/V]."""
        if self._lock_error(input) is not None:
            return 0.0
        return -self._frequency_gain() / input._selected_output()._frequency_gain()


def _sequence_property(output_name):
    """Sequence whose default is one stage that locks the phase input at 0
    with output_name, shown by the widget of the Lockbox sequence."""
    sequence = ModuleListProperty(
        Stage,
        default=[
            {
                "input": "phase",
                "setpoint": 0.0,
                "gain_factor": -1.0,
                "outputs": {output_name: {"lock_on": True}},
            }
        ],
    )
    sequence._widget_class = Lockbox.__dict__["sequence"]._widget_class
    return sequence


class ResonanceHalfwidthProperty(FrequencyProperty):
    """A property of the lockbox that the outputs locking the phase design
    their gains for: a change sets them up again (not the inputs, which a
    setup of the lockbox would set up again)."""

    def value_updated(self, module, value=None, appendix=None):
        super().value_updated(module, value=value, appendix=appendix)
        if hasattr(module, "_outputs"):
            for output in module.outputs:
                if isinstance(output, FrequencyOutput):
                    output._setup()


class Pll(Lockbox):
    """Locks the phase of a signal to an IQ module's local oscillator (LO) at
    a fixed frequency, by tuning the frequency of the signal's oscillator
    (FrequencyOutput). See the module docstring of
    pyrpl.software_modules.lockbox.models.pll."""

    _gui_attributes = Lockbox._gui_attributes + ["frequency", "resonance_halfwidth"]
    _setup_attributes = Lockbox._setup_attributes + ["frequency", "resonance_halfwidth"]

    frequency = FrequencyProperty(
        min=0.0,
        max=FrequencyRegister.CLOCK_FREQUENCY / 2.0,
        default=1e6,
        call_setup=True,
        doc="Frequency of the local oscillator [Hz] (VcoPll: with 0 V on the VCO).",
    )
    resonance_halfwidth = ResonanceHalfwidthProperty(
        default=0.0,
        max=1e10,
        doc="Half width at half maximum [Hz] of the resonance whose phase is "
        "locked (e.g. a resonator driven by the LO, see drive_amplitude): the "
        "phase follows a change of frequency with this low-pass. 0: the phase "
        "integrates the frequency at all frequencies (free-running "
        "oscillator, beat note). The outputs design their gains for it.",
    )
    # ignore_errors: the saved value may belong to another lockbox class
    setpoint_unit = SelectProperty(
        options=["deg", "rad", "turn"], default="deg", ignore_errors=True
    )
    is_locked_threshold = FloatProperty(
        default=10.0,
        min=-1e10,
        max=1e10,
        doc="Phase error [setpoint_unit] below which the lock is considered on",
    )
    _output_units = list(_FrequencyActuator._UNIT_IN_HZ)
    _turn_in_deg = 360.0
    _turn_in_rad = 2 * np.pi
    _rad_in_deg = 180.0 / np.pi

    inputs = LockboxModuleDictProperty(phase=PllInput)
    outputs = LockboxModuleDictProperty(frequency=FrequencyOutput)
    # classes offered by "+ Add input" and the "+" tab of the outputs
    _available_input_classes = OrderedDict([("PllInput", PllInput), ("OffloadInput", OffloadInput)])
    _available_output_classes = OrderedDict(
        [("FrequencyOutput", FrequencyOutput), ("OffloadOutput", OffloadOutput)]
    )
    # the generic classes of Lockbox convert the setpoint (a phase) into the
    # output unit (a frequency): OffloadInput and the outputs above replace them
    _unavailable_signal_classes = ("InputFromOutput", "OutputSignal")
    sequence = _sequence_property("frequency")

    @property
    def available_input_classes(self):
        classes = super().available_input_classes
        for name in self._unavailable_signal_classes:
            classes.pop(name, None)
        return classes

    @property
    def available_output_classes(self):
        classes = super().available_output_classes
        for name in self._unavailable_signal_classes:
            classes.pop(name, None)
        return classes

    def _setup(self):
        # new frequency: set up the inputs that have an IQ module
        if not hasattr(self, "_inputs"):
            return
        for input in self.inputs:
            if getattr(input, "_iq", None) is not None:
                input._setup()

    def _vco_settings(self, exclude=None):
        """VCO settings of the inputs' IQ modules, without the output exclude."""
        return {"vco_on": False}

    def _connect_vco(self, exclude=None):
        """Applies _vco_settings to the IQ modules of the inputs, and
        synchronizes the LOs if the VCO was switched on or off."""
        if not hasattr(self, "_inputs"):
            return
        settings = self._vco_settings(exclude=exclude)
        changed = False
        iqs = []
        for input in self.inputs:
            iq = getattr(input, "_iq", None)
            if iq is None or "vco_on" not in iq._setup_attributes:
                continue
            iqs.append(iq)
            changed = changed or iq.vco_on != settings["vco_on"]
            if settings["vco_on"]:
                changed = changed or iq.vco_input != settings["vco_input"]
                iq.vco_input = settings["vco_input"]
                iq.vco_range = settings["vco_range"]
            iq.vco_on = settings["vco_on"]
        if changed and iqs:
            # the IQ modules were retuned one after the other
            iqs[0].synchronize_iqs()


class VcoPll(Pll):
    """Locks the phase of a signal to the local oscillator (LO) of IQ modules
    by tuning the LO (VcoOutput). Needs an FPGA profile with an IQ VCO
    (e.g. cordic_vco). With a drive (PllInput.drive_amplitude), tracks the
    phase of the response of a resonator. See the module docstring of
    pyrpl.software_modules.lockbox.models.pll."""

    outputs = LockboxModuleDictProperty(vco=VcoOutput)
    _available_output_classes = OrderedDict([("VcoOutput", VcoOutput)])
    sequence = _sequence_property("vco")

    def _vco_settings(self, exclude=None):
        if hasattr(self, "_outputs"):
            for output in self.outputs:
                pid = getattr(output, "_pid", None)
                if isinstance(output, VcoOutput) and output is not exclude and pid is not None:
                    return {
                        "vco_input": pid.name,
                        "vco_range": output._vco_range(),
                        "vco_on": True,
                    }
        return {"vco_on": False}
