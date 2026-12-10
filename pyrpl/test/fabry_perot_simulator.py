"""A Fabry-Perot cavity with a Pound-Drever-Hall readout, simulated with the
IQ modules of an FPGA profile that has the ``iq_vco`` capability (cordic_vco).

The simulator gives the lockbox tests a nonlinear plant whose detuning is
known exactly: the cavity is resonant at a piezo voltage of exactly 0 V, and
1 V on the piezo detunes it by PIEZO_RANGE Hz, so the detuning in cavity
bandwidths is ``piezo_voltage * PIEZO_RANGE / KAPPA``.

Signal chain (everything stays inside the FPGA except the DAC signals out1
and out2, which the IQ modules read back as DSP inputs)::

    laser IQ --out1--> cavity IQ --> laser IQ demodulation = transmission
       ^                  ^                    |           |
       | VCO              | VCO                v           v
      out2 <-- pdh IQ   piezo PID         pdh IQ       reflection PID
               (lockbox FPPdh input)

- laser: an IQ oscillator at CARRIER on out1. Its VCO input is the
  modulation on out2, which phase modulates the laser with depth MOD_DEPTH.
- cavity: an IQ module used as a band-pass filter (gain 1), i.e. a
  single-pole cavity of half linewidth KAPPA. Its VCO input is the
  lockbox's piezo PID, which tunes the resonance by PIEZO_RANGE Hz/V.
- transmission: the laser IQ demodulates the cavity output with its own
  oscillator. For a single-pole cavity Re[H] = |H|^2, so the in-phase
  quadrature is the transmitted power: a Lorentzian of half width KAPPA,
  with sidebands at +-MOD_FREQ.
- pdh: the lockbox's own FPPdh input. Its IQ module drives the modulation
  on out2 and demodulates the transmission at MOD_FREQ. The result matches
  the lockbox's model of a PDH signal with resolved sidebands
  (MOD_FREQ / KAPPA = 16.5).
- reflection: a PID computes REFLECTION_OFFSET - transmission, the
  reflected power of an impedance-matched cavity.

The cavity needs three IQ modules, so the network analyzer's IQ module is
borrowed while the simulator runs. The piezo drives pwm0, so that out1 and
out2 only carry the laser and the modulation.
"""

import logging

import numpy as np

from ..async_utils import sleep
from ..software_modules.module_managers import InsufficientResourceError

logger = logging.getLogger(name=__name__)

REQUIRED_CAPABILITY = "iq_vco"

# cavity and laser
CARRIER = 1e6  # laser frequency [Hz]
KAPPA = 4857.6  # cavity half linewidth [Hz], an exact corner of the IQ filters
PIEZO_RANGE = 120e3  # detuning per volt on the piezo [Hz/V]
LASER_AMPLITUDE = 0.5  # [V] on out1
LASER_QUADRATURE_FACTOR = 3  # gives a transmission peak of about 0.58 V
CAVITY_ACBANDWIDTH = 1214.3  # removes the DC part of out1 [Hz]
LASER_ACBANDWIDTH = 37.9  # [Hz]
REFLECTION_OFFSET = 0.6  # off-resonant reflection [V]

# Pound-Drever-Hall modulation (resolved sidebands)
MOD_FREQ = 80e3  # [Hz]
MOD_AMPLITUDE = 0.5  # [V] on out2
MOD_DEPTH = 0.7  # phase modulation depth [rad]
PDH_BANDWIDTH = [KAPPA, KAPPA]  # [Hz]
PDH_QUADRATURE_FACTOR = 68  # gives a PDH amplitude of about 0.45 V

# lockbox settings
SWEEP_FREQUENCY = 10.0  # [Hz], sweeps +-1 V, i.e. +-24.7 bandwidths
LOCK_INTEGRATOR = 200.0  # unity-gain frequency of the integrator [Hz]
LOCKSTATUS_INTERVAL = 0.1  # [s]
SIDE_OF_FRINGE = -1.0  # setpoint of the first stage [bandwidths]
START_DETUNING = -5.0  # offset of the first stage [bandwidths]

SETTLE_TIME = 0.02  # [s], much longer than every filter of the chain
SAMPLE_TIME = 0.01  # [s], averages the residual modulation
PDH_PROBE = 0.3  # detuning used to measure the PDH slope [bandwidths]

_VCO_ATTRIBUTES = ("vco_on", "vco_input", "vco_range")


def piezo_voltage(detuning):
    """Piezo voltage [V] that detunes the cavity by detuning [bandwidths]."""
    return detuning * KAPPA / PIEZO_RANGE


def lockbox_sequence():
    """Side-of-fringe lock on the transmission, then PDH lock on resonance.

    The gain factors are negative: the model describes the simulator with the
    correct signs, and the Red Pitaya PID computes error = input - setpoint
    (see the sign convention of Stage.gain_factor)."""
    return [
        dict(
            input="transmission",
            setpoint=SIDE_OF_FRINGE,
            gain_factor=-1.0,
            duration=0.2,
            function_call="",
            outputs=dict(
                piezo=dict(lock_on=True, reset_offset=True, offset=piezo_voltage(START_DETUNING))
            ),
        ),
        dict(
            input="pdh",
            setpoint=0.0,
            gain_factor=-1.0,
            duration=0.2,
            function_call="",
            outputs=dict(piezo=dict(lock_on=True, reset_offset=False, offset=0.0)),
        ),
    ]


def _align_phase(measure, sign=1.0):
    """Return (phase, value): the phase in degrees that makes sign * measure(phase)
    maximal, and the measured value at that phase.

    measure(phase) must be a sinusoid of the phase, which holds for any
    demodulated quadrature. Measuring it at 0 and 90 degrees gives its phase,
    whatever the sign convention of the phase register."""
    quadratures = measure(0.0) - 1j * measure(90.0)
    phase = float((-np.degrees(np.angle(sign * quadratures))) % 360.0)
    value = measure(phase)
    if sign * value < 0.9 * abs(quadratures):
        raise RuntimeError(
            f"phase calibration failed: {value:.4f} V at {phase:.1f} deg, expected "
            f"{sign * abs(quadratures):+.4f} V. Is another module writing to out1 or out2?"
        )
    return phase, value


class FabryPerotSimulator:
    """Reserves the modules of the simulated cavity and configures a lockbox
    that models it.

    Usage::

        simulator = FabryPerotSimulator(pyrpl)
        try:
            simulator.start()  # also calibrates the demodulation phases
            pyrpl.lockbox.calibrate_all()
            pyrpl.lockbox.lock()
        finally:
            pyrpl.lockbox.classname = "Lockbox"  # frees the pdh IQ and the piezo PID
            simulator.release()
    """

    def __init__(self, pyrpl):
        self.pyrpl = pyrpl
        self.rp = pyrpl.rp
        self.laser = None
        self.cavity = None
        self.reflection = None
        self.laser_phase = 0.0
        self.pdh_phase = 0.0
        self.peak_transmission = None
        self._borrowed_iq = None
        self._borrowed_iq_owner = None
        self._borrowed_iq_state = None
        self._vco_state = {}
        self._pwm_input = None

    @property
    def lockbox(self):
        # the lockbox object is replaced at each classname change
        return self.pyrpl.lockbox

    @property
    def piezo(self):
        return self.lockbox.outputs.piezo

    # ---------------------------------------------------------------- setup
    def start(self, classname="FabryPerot"):
        """Reserve the modules, start the simulation and configure the lockbox."""
        self._vco_state = {
            iq.name: {name: getattr(iq, name) for name in _VCO_ATTRIBUTES}
            for iq in self.pyrpl.iqs.all_modules
        }
        self._pwm_input = self.rp.pwm0.input
        self._borrow_network_analyzer_iq()
        if self.pyrpl.iqs.n_available() < 3:
            owners = {iq.name: iq.owner for iq in self.pyrpl.iqs.all_modules}
            raise InsufficientResourceError(
                f"The cavity simulator needs 3 free IQ modules, their owners are {owners}."
            )
        self.laser = self.pyrpl.iqs.pop("fpsim_laser")
        self.cavity = self.pyrpl.iqs.pop("fpsim_cavity")
        self.reflection = self.pyrpl.pids.pop("fpsim_reflection")
        self._setup_simulation()
        self.configure_lockbox(classname)
        self.calibrate_phases()

    def _borrow_network_analyzer_iq(self):
        networkanalyzer = getattr(self.pyrpl, "networkanalyzer", None)
        iq = getattr(networkanalyzer, "_iq", None)
        if iq is None or iq.owner is None:
            return
        self._borrowed_iq = iq
        self._borrowed_iq_owner = iq.owner
        self._borrowed_iq_state = iq.setup_attributes
        self.pyrpl.iqs.free(iq)

    def _setup_simulation(self):
        for iq in (self.laser, self.cavity):
            iq.trigger_source = "immediately"
            iq.modulation_at_2f = "off"
            iq.demodulation_at_2f = "off"
        self.cavity.setup(
            frequency=CARRIER,
            bandwidth=[KAPPA, 0],
            gain=1.0,
            amplitude=0.0,
            phase=0.0,
            input="out1",
            output_direct="off",
            output_signal="output_direct",
            acbandwidth=CAVITY_ACBANDWIDTH,
            quadrature_factor=0.0,
        )
        self.cavity.vco_range = PIEZO_RANGE
        self.cavity.vco_on = True  # vco_input: the piezo PID, see configure_lockbox
        self.laser.setup(
            frequency=CARRIER,
            amplitude=LASER_AMPLITUDE,
            phase=self.laser_phase,
            input=self.cavity.name,
            output_direct="out1",
            output_signal="quadrature",
            bandwidth=[KAPPA, 0],
            acbandwidth=LASER_ACBANDWIDTH,
            quadrature_factor=LASER_QUADRATURE_FACTOR,
            gain=0.0,
        )
        # phase modulation: frequency deviation MOD_DEPTH * MOD_FREQ at the peak of out2
        self.laser.vco_input = "out2"
        self.laser.vco_range = MOD_DEPTH * MOD_FREQ / MOD_AMPLITUDE
        self.laser.vco_on = True
        self.reflection.setup(
            input=self.laser.name,
            output_direct="off",
            setpoint=REFLECTION_OFFSET,
            p=-1.0,  # the PID output is p * (input - setpoint)
            i=0.0,
            max_voltage=1.0,
            min_voltage=-1.0,
            paused=False,
            differential_mode_enabled=False,
        )
        self.reflection.ival = 0.0

    def configure_lockbox(self, classname="FabryPerot"):
        """Make the lockbox a model of the simulated cavity, with its default inputs
        (transmission, reflection, pdh) and outputs (piezo)."""
        if self.lockbox.classname != classname:
            self.lockbox.classname = classname
        lockbox = self.lockbox
        lockbox.auto_lock = False
        lockbox.unlock()
        default_map = type(lockbox)._default_signal_map
        lockbox.input_classes = {n: c.__name__ for n, c in default_map("inputs").items()}
        lockbox.output_classes = {n: c.__name__ for n, c in default_map("outputs").items()}
        lockbox.setpoint_unit = "bandwidth"
        lockbox.is_locked_threshold = 1.0
        lockbox.lockstatus_interval = LOCKSTATUS_INTERVAL
        lockbox.round_trip_length = 1.0
        lockbox.finesse = lockbox.free_spectral_range / (2.0 * KAPPA)
        lockbox.eta = 1.0
        lockbox.default_sweep_output = "piezo"

        piezo = lockbox.outputs.piezo
        piezo.setup(
            output_channel="pwm0",
            unit="Hz/V",
            dc_gain=PIEZO_RANGE,
            assisted_design=False,
            p=0.0,
            i=LOCK_INTEGRATOR,
            d=0.0,
            sweep_amplitude=1.0,
            sweep_offset=0.0,
            sweep_frequency=SWEEP_FREQUENCY,
            sweep_waveform="ramp",
            max_voltage=1.0,
            min_voltage=-1.0,
            extra_module="None",
            tf_type="flat",
        )
        piezo.pid.paused = False
        piezo.pid.differential_mode_enabled = False
        self.cavity.vco_input = piezo.pid.name

        lockbox.inputs.transmission.input_signal = self.laser.name
        lockbox.inputs.reflection.input_signal = self.reflection.name
        pdh = lockbox.inputs.pdh
        pdh.setup(
            input_signal=self.laser.name,
            mod_freq=MOD_FREQ,
            mod_amp=MOD_AMPLITUDE,
            mod_phase=self.pdh_phase,
            mod_output="out2",
            bandwidth=PDH_BANDWIDTH,
            quadrature_factor=PDH_QUADRATURE_FACTOR,
        )
        for signal in lockbox.inputs:
            signal.calibration_data._analog_offset = 0.0
        lockbox.sequence = lockbox_sequence()

    # ---------------------------------------------------------- measurement
    def mean(self, signal, t=SAMPLE_TIME):
        """Mean of a DSP signal [V]."""
        return self.rp.sampler.stats(signal, t=t)[0]

    def hold_at(self, detuning):
        """Unlock the lockbox and park the piezo at detuning [bandwidths]."""
        self.lockbox.unlock()
        self.piezo.pid.ival = piezo_voltage(detuning)
        sleep(SETTLE_TIME)

    def detuning(self, reads=5):
        """Detuning of the cavity [bandwidths], from the piezo PID integrator.

        With p = 0 the PID output equals its integrator. The sign is that of
        the lockbox model, whose dc_gain is +PIEZO_RANGE."""
        pid = self.piezo.pid
        return float(np.mean([pid.ival for _ in range(reads)])) * PIEZO_RANGE / KAPPA

    def calibrate_phases(self):
        """Set the two demodulation phases from static measurements.

        - laser: the in-phase quadrature of the homodyne detection is maximal
          and positive on resonance (piezo at 0 V).
        - pdh: the slope at resonance is maximal, with the sign of the
          lockbox's PDH model (so that dc_gain = +PIEZO_RANGE is correct).
        """

        def transmission(phase):
            self.laser.phase = phase
            sleep(SETTLE_TIME)
            return self.mean(self.laser.name)

        self.hold_at(0.0)
        self.laser_phase, self.peak_transmission = _align_phase(transmission)

        pdh = self.lockbox.inputs.pdh

        def slope(phase):
            pdh.mod_phase = phase
            values = []
            for detuning in (PDH_PROBE, -PDH_PROBE):
                self.hold_at(detuning)
                values.append(self.mean(pdh.signal()))
            return (values[0] - values[1]) / 2.0

        sbfreq = MOD_FREQ / KAPPA
        model = pdh._pdh_normalized(PDH_PROBE, sbfreq=sbfreq) - pdh._pdh_normalized(
            -PDH_PROBE, sbfreq=sbfreq
        )
        self.pdh_phase, _ = _align_phase(slope, sign=np.sign(model))
        self.hold_at(0.0)
        logger.info(
            "Cavity simulator: laser phase %.2f deg, pdh phase %.2f deg, transmission peak %.3f V",
            self.laser_phase,
            self.pdh_phase,
            self.peak_transmission,
        )

    # -------------------------------------------------------------- release
    def release(self):
        """Stop the simulation and give back the modules.

        Reset the lockbox first (e.g. a classname change): it owns the pdh IQ
        module, which may be the one borrowed from the network analyzer."""
        for module in (self.laser, self.cavity):
            if module is not None:
                module.amplitude = 0.0
                self.pyrpl.iqs.free(module)  # reloads its saved settings
        if self.reflection is not None:
            self.reflection.ival = 0.0
            self.pyrpl.pids.free(self.reflection)
        # the VCO registers are not saved settings: restore them explicitly
        for iq in self.pyrpl.iqs.all_modules:
            for name, value in self._vco_state.get(iq.name, {}).items():
                setattr(iq, name, value)
        if self._pwm_input is not None:
            self.rp.pwm0.input = self._pwm_input
        iq = self._borrowed_iq
        if iq is not None:
            if iq.owner is None:
                iq.owner = self._borrowed_iq_owner
                iq.setup_attributes = self._borrowed_iq_state
            else:
                logger.warning(
                    "Could not give %s back to the network analyzer: it belongs to %s.",
                    iq.name,
                    iq.owner,
                )
        self.laser = self.cavity = self.reflection = self._borrowed_iq = None
