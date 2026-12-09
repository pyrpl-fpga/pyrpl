"""Lockbox tests.

- TestLockbox: generic tests, and an Interferometer lockbox locked to pid1
  used as a linear plant. Runs on every FPGA profile.
- TestFabryPerotLogic (marked simulation): the FabryPerot model and the
  lockbox decision logic, with fake measurements. Also runs without a board.
- TestFabryPerotSimulator: a FabryPerot lockbox that calibrates and locks a
  cavity simulated with the IQ modules (see fabry_perot_simulator.py). Needs
  the iq_vco capability, i.e. the cordic_vco FPGA profile.
- The plain functions test the lineshapes of the models, without a Red Pitaya.
"""

import logging
from collections import OrderedDict

import numpy as np
import pytest

from ..async_utils import ensure_future, sleep, sleep_async
from ..attributes import BaseRegister
from ..hardware_modules.dsp import DSP_INPUTS, all_inputs
from ..pyrpl_utils import time
from ..software_modules.lockbox.gainoptimizer import GainOptimizerLoop
from ..software_modules.lockbox.input import InputSignal
from ..software_modules.lockbox.models.fabryperot import (
    FPAnalogPdh,
    FPReflection,
    Lorentz,
    _power_input,
)
from ..software_modules.loop import Loop
from ..software_modules.module_managers import InsufficientResourceError
from . import fabry_perot_simulator as fps
from .test_base import TestPyrpl

logger = logging.getLogger(name=__name__)

FABRY_PEROT_INPUTS = OrderedDict(
    transmission="FPTransmission", reflection="FPReflection", pdh="FPPdh"
)


def _reset_lockbox(pyrpl):
    """Replace the lockbox by a new one of the base class.

    The classname change stops the lock, disconnects the PIDs and IQ modules
    of the old lockbox from the analog outputs and frees them, with its sweep
    asg."""
    pyrpl.lockbox.auto_lock = False
    pyrpl.lockbox.classname = "Lockbox"


def _wait_for(condition, timeout, interval=0.1):
    """Return True as soon as condition() is True, False after timeout [s]."""
    deadline = time() + timeout
    while time() < deadline:
        if condition():
            return True
        sleep(interval)
    return condition()


# --------------------------------------------------------------------------
# Generic tests, and an Interferometer locked to a PID used as a linear plant
# --------------------------------------------------------------------------
@pytest.fixture(scope="class")
def setup_fake_system_once(hardware_session):
    """
    Setup fake system once for the entire test class: an Interferometer
    lockbox whose piezo drives pid1, used as a linear plant (an integrator).
    The FabryPerot model is tested with a simulated cavity in
    TestFabryPerotSimulator.
    """

    r = hardware_session.rp
    pyrpl = hardware_session.pyrpl

    pid = r.pid1
    pid.free()  # make sure pid is not used by another module
    # The hardware session is shared by the complete pytest run. Preserve the
    # PID state so this class-scoped fixture cannot leave a dynamic lockbox
    # signal in pid1.input after the corresponding lockbox output is deleted.
    original_pid_setup = pid.setup_attributes.copy()
    original_pid_ival = pid.ival

    print("Setting up fake system for TestLockbox...")
    pyrpl.lockbox.classname = "Interferometer"
    lockbox = pyrpl.lockbox
    # A previous hardware test may leave any value in the registers of pid1
    # (test_validate_and_normalize writes 12 V to its voltage limits, for
    # example): write all its settings, so that the lock test does not depend
    # on the order of the tests.
    pid.setup(
        input=lockbox.outputs.piezo,
        output_direct="off",
        setpoint=0,
        p=-1,
        i=-1,
        inputfilter=0,
        max_voltage=1,
        min_voltage=-1,
        pause_gains="off",
        paused=False,
        differential_mode_enabled=False,
    )
    capabilities = r.fpga_profile.capabilities
    if "pid_external_pause" in capabilities:
        pid.pause_source = "off"
    if "pid_derivative" in capabilities:
        pid.d = 0
    # a saturated integrator would give a constant +/-1 calibration trace
    pid.ival = 0
    lockbox.inputs.port1.input_signal = pid
    output = lockbox.outputs.values()[0]
    print(output.name)
    output.sweep_frequency = 50
    output.sweep_amplitude = 0.3
    output.sweep_offset = 0  # used to be 0.1 but if you sweep for too long, ival saturates
    output.sweep_waveform = "sin"

    lockbox.calibrate_all(timeout_min=20)  # extra timeout because of remote connection delays

    lockbox.sequence.append({"gain_factor": 1.0e6})
    lockbox.sequence[-1].input = "port1"
    output.desired_unity_gain_frequency = 1e7
    lockbox.sequence[-1].outputs.piezo.lock_on = True
    lockbox.sequence[-1].outputs.piezo.reset_offset = True
    lockbox.sequence[-1].duration = 1  # It takes 1 s to acquire lock

    yield

    # Cleanup after all tests (if needed)
    print("Tearing down fake system for TestLockbox...")
    # Restore the PID while the dynamic lockbox signals still exist. Clearing
    # the outputs first would leave pid.input temporarily pointing at an
    # invalid SelectAttribute option and pollute both the object and YAML.
    pid.setup_attributes = original_pid_setup
    pid.ival = original_pid_ival
    assert pid.input == original_pid_setup["input"]

    # leave a usable lockbox for the next tests of the session; the classname
    # change disconnects and frees the PIDs and the asg of this one
    _reset_lockbox(pyrpl)


class TestLockbox(TestPyrpl):
    # source_config_file = "nosetests_source_lockbox.yml"

    @property
    def lockbox(self):
        return self.pyrpl.lockbox

    def test_create_stage(self):
        old_len = len(self.lockbox.sequence)
        widget = self.lockbox._create_widget()
        self.lockbox.sequence.append({"gain_factor": 2.0})
        assert len(self.lockbox.sequence) == old_len + 1

        # wait for stage creation signal to impact the GUI (async sleep to
        # let the EventLoop handle the notifiction from sequence...)
        sleep(0.1)
        assert len(widget.sequence_widget.stage_widgets) == old_len + 1
        self.lockbox.sequence.append({"gain_factor": 3.0})

        assert self.lockbox.sequence[-1].gain_factor == 3.0
        assert self.lockbox.sequence[-2].name == old_len

        assert self.lockbox.sequence[old_len].gain_factor == 2.0
        self.lockbox.sequence.pop()

        assert len(self.lockbox.sequence) == old_len + 1
        assert self.lockbox.sequence.pop()["gain_factor"] == 2.0

    def test_change_classname(self):
        for classname in ["Linear", "FabryPerot", "Interferometer"]:
            self.pyrpl.lockbox.classname = classname
            assert self.pyrpl.lockbox.classname == classname

    def test_real_lock(self, setup_fake_system_once):
        self.lockbox.calibrate_all(timeout_min=20)
        self.lockbox.lock()
        assert self.lockbox.is_locked()

    def test_calibrate(self, setup_fake_system_once):
        lockbox = self.pyrpl.lockbox
        self.pyrpl.rp.pid1.i = 0
        self.pyrpl.rp.pid1.p = 1
        self.pyrpl.rp.pid1.ival = 0

        output = lockbox.outputs.values()[0]

        output.sweep_offset = 0.1

        lockbox.calibrate_all(timeout_min=20)
        cal = lockbox.inputs.port1.calibration_data
        assert abs(cal.mean - 0.1) < 0.01, cal.mean
        assert abs(cal.max - 0.4) < 0.01, cal.max
        assert abs(cal.min - (-0.2)) < 0.01, cal.min
        assert abs(cal.amplitude - (0.3)) < 0.01, cal.amplitude

        output.sweep_offset = 0

    def test_sleep_while_locked(self, setup_fake_system_once):
        self.lockbox.calibrate_all(timeout_min=20)
        self.lockbox.lock()
        pid = self.pyrpl.rp.pid1

        async def unlock_later(time_s):
            await sleep_async(time_s)
            pid.ival = 1
            pid.p = 0
            pid.i = 0

        res = self.lockbox.sleep_while_locked(1)
        assert res
        ensure_future(unlock_later(0.5))
        res = self.lockbox.sleep_while_locked(10)
        assert not res
        pid.ival = 0
        pid.p = -1
        pid.i = -1

    def test_auto_relock(self, setup_fake_system_once, monkeypatch):
        self.lockbox.auto_lock = True

        # count the executions of the first stage to make sure that the
        # lockbox went through the whole sequence again
        def increment(obj):
            obj.first_stage_counter += 1

        monkeypatch.setattr(type(self.lockbox), "increment", increment, raising=False)
        self.lockbox.first_stage_counter = 0

        self.lockbox.calibrate_all(timeout_min=20)
        self.lockbox.lock_async()
        assert self.lockbox.classname == "Interferometer"

        self.lockbox.sequence[0].function_call = "increment"
        pid = self.pyrpl.rp.pid1

        async def unlock_later(time_s):
            await sleep_async(time_s)
            pid.ival = 1
            pid.p = 0
            pid.i = 0
            await sleep_async(time_s)
            pid.p = -1
            pid.i = -1

        try:
            sleep(0.5)
            assert self.lockbox.is_locked()
            ensure_future(unlock_later(1))
            sleep(10)
            assert self.lockbox.is_locked()
            assert self.lockbox.first_stage_counter == 2
        finally:
            self.lockbox.auto_lock = False
            self.lockbox.sequence[0].function_call = ""


# --------------------------------------------------------------------------
# Lineshapes of the FabryPerot models (no Red Pitaya)
# --------------------------------------------------------------------------
def test_lorentz_lineshapes():
    lorentz = Lorentz()
    x = np.linspace(-5, 5, 20001)
    assert lorentz._lorentz(0.0) == 1.0
    assert lorentz._lorentz(1.0) == 0.5  # x is in half widths (bandwidths)
    # single-pole cavity: the transmitted power is |field|^2 = Re[field]
    np.testing.assert_allclose(np.abs(lorentz._lorentz_complex(x)) ** 2, lorentz._lorentz(x))
    np.testing.assert_allclose(lorentz._lorentz_complex(x).real, lorentz._lorentz(x))
    # the slopes are the derivatives
    np.testing.assert_allclose(
        np.gradient(lorentz._lorentz(x), x), lorentz._lorentz_slope(x), atol=1e-5
    )
    np.testing.assert_allclose(
        np.gradient(lorentz._lorentz_slope(x), x), lorentz._lorentz_slope_slope(x), atol=1e-4
    )
    assert np.max(np.abs(lorentz._lorentz_slope_normalized(x))) == pytest.approx(1.0, abs=1e-6)


@pytest.mark.parametrize("sbfreq", [0.5, 1.2, 16.47])
def test_pdh_model_is_normalized(sbfreq):
    """In every sideband regime, the PDH model is odd, has extrema close to +-1
    (the formulas for unresolved sidebands are approximations), and a
    positive slope on resonance."""
    x = np.linspace(-3, 3, 6001)
    pdh = FPAnalogPdh._pdh_normalized(Lorentz(), x, sbfreq=sbfreq)
    np.testing.assert_allclose(pdh, -pdh[::-1], atol=1e-12)
    assert 0.95 < np.max(np.abs(pdh)) < 1.1
    assert pdh[np.argmin(np.abs(x - 0.1))] > 0


def test_pdh_model_resolved_sidebands():
    """With resolved sidebands, the PDH model peaks at one bandwidth and
    crosses zero again on each sideband, with a slope of opposite sign: a
    lock with the wrong sign lands there."""
    sbfreq = 16.47

    def pdh(x):
        return FPAnalogPdh._pdh_normalized(Lorentz(), x, sbfreq=sbfreq)

    assert pdh(1.0) == pytest.approx(1.0)
    carrier_slope = (pdh(0.01) - pdh(-0.01)) / 0.02
    assert carrier_slope == pytest.approx(2.0, rel=0.01)
    for sideband in (sbfreq, -sbfreq):
        assert abs(pdh(sideband)) < 0.05
        sideband_slope = (pdh(sideband + 0.01) - pdh(sideband - 0.01)) / 0.02
        assert sideband_slope == pytest.approx(-carrier_slope / 2, rel=0.02)


# --------------------------------------------------------------------------
# FabryPerot model and decision logic, with fake measurements
# --------------------------------------------------------------------------
@pytest.fixture(scope="class")
def fabry_perot(hardware_session):
    """A FabryPerot lockbox with its default inputs, for logic tests."""
    pyrpl = hardware_session.pyrpl
    pyrpl.lockbox.classname = "FabryPerot"
    lockbox = pyrpl.lockbox
    lockbox.input_classes = FABRY_PEROT_INPUTS
    lockbox.setpoint_unit = "bandwidth"
    lockbox.is_locked_threshold = 1.0
    lockbox.round_trip_length = 1.0
    lockbox.finesse = 10000.0
    yield pyrpl
    _reset_lockbox(pyrpl)


@pytest.mark.simulation
class TestFabryPerotLogic:
    def test_unit_conversions(self, fabry_perot):
        lockbox = fabry_perot.lockbox
        lockbox.round_trip_length = 2.0
        lockbox.finesse = 1000.0
        try:
            bandwidth = 2.998e8 / 2.0 / 1000.0 / 2.0  # FSR / finesse / 2 [Hz]
            assert lockbox._bandwidth_in_Hz == pytest.approx(bandwidth)
            assert lockbox._unit_in_setpoint_unit("Hz") == pytest.approx(1.0 / bandwidth)
            # units with a prefix are converted through the base unit
            assert lockbox._unit_in_setpoint_unit("MHz") == pytest.approx(1e6 / bandwidth)
            assert lockbox._setpoint_unit_in_unit("MHz") == pytest.approx(bandwidth / 1e6)
            assert lockbox._unit_in_setpoint_unit("m") == pytest.approx(
                1.0 / lockbox._bandwidth_in_m
            )
            assert lockbox._unit_in_setpoint_unit("nm") == pytest.approx(
                1e-9 * lockbox._unit_in_setpoint_unit("m")
            )
            lockbox.setpoint_unit = "linewidth"
            assert lockbox._unit_in_setpoint_unit("Hz") == pytest.approx(0.5 / bandwidth)
            with pytest.raises(AttributeError):
                lockbox._unit_in_setpoint_unit("furlong")
        finally:
            lockbox.setpoint_unit = "bandwidth"
            lockbox.round_trip_length = 1.0
            lockbox.finesse = 10000.0

    @pytest.mark.parametrize("error_signal", ["FPPdh", "FPAnalogPdh", "FPTilt"])
    def test_error_signal_is_locked_uses_power_signal(self, fabry_perot, monkeypatch, error_signal):
        """A PDH or tilt signal is close to zero on resonance and far from it:
        is_locked asks the reflection, else the transmission, and only uses the
        error signal itself when the lockbox has neither."""
        lockbox = fabry_perot.lockbox
        calls = []

        def record(signal, loglevel=logging.INFO):
            calls.append(signal.name)
            return True

        # FPTransmission inherits is_locked from FPReflection
        monkeypatch.setattr(FPReflection, "is_locked", record)
        monkeypatch.setattr(InputSignal, "is_locked", record)
        try:
            lockbox.input_classes = {**FABRY_PEROT_INPUTS, "pdh": error_signal}
            assert type(lockbox.inputs.pdh).__name__ == error_signal
            for removed, expected in (
                ((), "reflection"),
                (("reflection",), "transmission"),
                (("reflection", "transmission"), "pdh"),
            ):
                lockbox.input_classes = {name: "off" for name in removed}
                power_input = _power_input(lockbox)
                assert (power_input.name if power_input is not None else "pdh") == expected
                calls.clear()
                assert lockbox.inputs.pdh.is_locked() is True
                assert calls == [expected]
        finally:
            lockbox.input_classes = FABRY_PEROT_INPUTS

    @pytest.mark.parametrize(
        ("signal", "setpoint", "threshold", "detuning", "locked"),
        [
            # side of fringe: the maximum of the window is ignored
            ("transmission", -1.0, 1.0, -1.5, True),
            ("transmission", -1.0, 1.0, 0.0, True),
            ("transmission", -1.0, 1.0, -3.0, False),
            # top of fringe
            ("transmission", 0.0, 1.0, 0.5, True),
            ("transmission", 0.0, 1.0, 1.5, False),
            ("transmission", 0.0, 2.0, 1.5, True),
            # bottom of the reflection dip: the minimum of the window is ignored
            ("reflection", 0.0, 1.0, -0.5, True),
            ("reflection", 0.0, 1.0, 16.5, False),
        ],
    )
    def test_is_locked_window(
        self, fabry_perot, monkeypatch, signal, setpoint, threshold, detuning, locked
    ):
        """is_locked accepts a mean signal between the expected signals at
        setpoint +- is_locked_threshold."""
        lockbox = fabry_perot.lockbox
        lockbox.is_locked_threshold = threshold
        stage = lockbox.sequence[0]
        stage.setpoint = setpoint
        monkeypatch.setattr(type(lockbox), "current_stage", property(lambda self: stage))
        lockbox.inputs.transmission.calibration_data.setup(min=0.0, max=1.0)
        lockbox.inputs.reflection.calibration_data.setup(min=0.1, max=1.0)
        value = lockbox.inputs[signal].expected_signal(detuning)
        monkeypatch.setattr(InputSignal, "stats", lambda self, t=None: (value, 0.0, value, value))
        try:
            assert lockbox.inputs[signal].is_locked() is locked
        finally:
            lockbox.is_locked_threshold = 1.0
            stage.setpoint = 0.0

    def test_exact_model_needs_negative_gain_factor(self, fabry_perot):
        """Pins the sign convention documented in Stage.gain_factor."""
        lockbox = fabry_perot.lockbox
        transmission = lockbox.inputs.transmission
        transmission.calibration_data.setup(min=0.0, max=1.0, _analog_offset=0.0)
        piezo = lockbox.outputs.piezo
        piezo.setup(unit="Hz/V", dc_gain=1e5, assisted_design=False, p=0.1, i=100.0, d=0.0)
        # d(input)/d(output) of a system that the model describes exactly [V/V]
        plant = (
            transmission.expected_slope(-1.0) * piezo.dc_gain * lockbox._unit_in_setpoint_unit("Hz")
        )
        assert plant > 0
        try:
            for gain_factor in (-1.0, 1.0):
                piezo._setup_pid_lock("transmission", setpoint=-1.0, gain_factor=gain_factor)
                pid = piezo.pid
                assert pid.input == transmission.signal()
                assert pid.setpoint == pytest.approx(0.5, abs=1e-3)
                # integral gain normalized by the plant: gain_factor * i
                assert pid.i * plant == pytest.approx(gain_factor * piezo.i, rel=0.02)
                assert pid.p * plant == pytest.approx(gain_factor * piezo.p, rel=0.02)
                # the FPGA PID computes error = input - setpoint: the loop is
                # stable for pid gain * plant < 0, i.e. for gain_factor < 0
        finally:
            piezo.unlock()

    def test_calibration_data_statistics(self, fabry_perot):
        calibration = fabry_perot.lockbox.inputs.transmission.calibration_data
        calibration.get_stats_from_curve(np.array([0.0, 1.0, 2.0, 3.0]))
        assert calibration.min == 0.0
        assert calibration.max == 3.0
        assert calibration.mean == pytest.approx(1.5)
        assert calibration.rms == pytest.approx(np.std([0.0, 1.0, 2.0, 3.0]))
        assert calibration.amplitude == pytest.approx(1.5)
        assert calibration.peak_to_peak == pytest.approx(3.0)
        assert calibration.offset == pytest.approx(1.5)
        # no curve (no scope available): a warning, and the values are kept
        calibration.get_stats_from_curve(None)
        assert calibration.max == 3.0

    def test_calibrate_all_reports_failures(self, fabry_perot, monkeypatch, caplog):
        """A failing input is logged, and the other inputs are still calibrated."""
        calibrated = []

        def calibrate(signal, autosave=False, timeout_min=1):
            if signal.name == "transmission":
                raise RuntimeError("no scope available")
            calibrated.append(signal.name)

        monkeypatch.setattr(InputSignal, "calibrate", calibrate)
        with caplog.at_level(logging.ERROR):
            assert fabry_perot.lockbox.calibrate_all() == []
        assert sorted(calibrated) == ["pdh", "reflection"]
        assert "Calibration of input transmission failed" in caplog.text

    def test_add_and_remove_signals(self, fabry_perot):
        lockbox = fabry_perot.lockbox
        signal = lockbox._add_input()
        try:
            assert signal.name == "input1"
            assert lockbox.input_classes["input1"] == "InputDirect"
            for name in ("input1", "1input", "keys"):  # existing, invalid, reserved
                with pytest.raises(ValueError):
                    lockbox._add_input(name=name)
            with pytest.raises(ValueError):
                lockbox._add_input(input_class=FPAnalogPdh, name="pdh")
        finally:
            lockbox._remove_input(signal)
        assert "input1" not in lockbox.inputs
        assert "input1" not in lockbox.input_classes

        output = lockbox._add_output(name="piezo2")
        try:
            assert lockbox.output_classes["piezo2"] == "OutputSignal"
            assert all("piezo2" in stage.outputs for stage in lockbox.sequence)
        finally:
            lockbox._remove_output(output)
        assert "piezo2" not in lockbox.outputs
        assert all("piezo2" not in stage.outputs for stage in lockbox.sequence)

    def test_input_class_change(self, fabry_perot):
        """Changing the class of an input replaces it, and a new lockbox of the
        same model follows the saved classes (the replaced module used to be
        returned again, and leaked into the next lockbox)."""
        old_pdh = fabry_perot.lockbox.inputs.pdh
        fabry_perot.lockbox.input_classes = {"pdh": "FPTilt"}
        try:
            assert type(fabry_perot.lockbox.inputs.pdh).__name__ == "FPTilt"
            assert fabry_perot.lockbox.inputs.pdh is not old_pdh
        finally:
            fabry_perot.lockbox.input_classes = {"pdh": "FPPdh"}
        assert type(fabry_perot.lockbox.inputs.pdh).__name__ == "FPPdh"
        fabry_perot.lockbox.classname = "Interferometer"
        # what a restart of PyRPL does: the saved FabryPerot classes used to raise
        fabry_perot.lockbox._load_setup_attributes()
        fabry_perot.lockbox.classname = "FabryPerot"
        assert dict(fabry_perot.lockbox.input_classes) == FABRY_PEROT_INPUTS

    def test_class_change_restores_settings(self, fabry_perot):
        """Each lockbox class keeps its own settings: coming back to a class
        restores them, and the other classes do not see them."""
        lockbox = fabry_perot.lockbox
        lockbox.finesse = 1234.0
        lockbox.outputs.piezo.dc_gain = 42.0
        lockbox.sequence = [
            dict(input="transmission", setpoint=-1.0),
            dict(input="pdh", setpoint=0.5),
        ]
        lockbox.input_classes = {"pdh": "FPTilt"}
        try:
            fabry_perot.lockbox.classname = "Interferometer"
            interferometer = fabry_perot.lockbox
            assert "finesse" not in interferometer.c._data
            assert "FabryPerot" in interferometer.c._data[interferometer._SAVED_CLASSES]
            interferometer.wavelength = 1.55e-6
            fabry_perot.lockbox.classname = "FabryPerot"
            restored = fabry_perot.lockbox
            assert restored.finesse == 1234.0
            assert restored.outputs.piezo.dc_gain == 42.0
            assert [stage.setpoint for stage in restored.sequence] == [-1.0, 0.5]
            assert type(restored.inputs.pdh).__name__ == "FPTilt"
            fabry_perot.lockbox.classname = "Interferometer"
            assert fabry_perot.lockbox.wavelength == pytest.approx(1.55e-6)
            fabry_perot.lockbox.wavelength = 1.064e-6
        finally:
            fabry_perot.lockbox.classname = "FabryPerot"
            lockbox = fabry_perot.lockbox
            lockbox.input_classes = FABRY_PEROT_INPUTS
            lockbox.finesse = 10000.0
            lockbox.outputs.piezo.dc_gain = 1.0
            lockbox.sequence = [{}]

    def test_class_change_disconnects_the_hardware(self, fabry_perot):
        """After a change of lockbox class, no PID or IQ module of the former
        lockbox drives an analog output or a PWM, and the modules that listened
        to its signals are switched off (their saved input would be invalid)."""
        rp = fabry_perot.rp
        lockbox = fabry_perot.lockbox
        piezo = lockbox.outputs.piezo
        piezo.output_channel = "pwm0"
        pwm_input = rp.pwm0.input
        pid = piezo.pid  # reserves a PID and connects it to pwm0
        pdh = lockbox.inputs.pdh
        pdh.setup(mod_amp=0.1, mod_output="out2")
        iq = pdh.iq
        listener = next(module for module in fabry_perot.pids.all_modules if module.owner is None)
        listener_input = listener.input
        listener.input = lockbox.inputs.transmission
        assert rp.pwm0.input == pid.name
        assert iq.output_direct == "out2"
        assert listener.input == "lockbox.inputs.transmission"
        try:
            fabry_perot.lockbox.classname = "Interferometer"
            assert rp.pwm0.input == "off"
            assert (pid.owner, pid.output_direct, pid.p, pid.i, pid.ival) == (None, "off", 0, 0, 0)
            # once freed, the IQ module reloads its saved settings, except the output
            assert iq.output_direct == "off"
            assert listener.input == "off"
        finally:
            fabry_perot.lockbox.classname = "FabryPerot"
            fabry_perot.lockbox.inputs.pdh.mod_amp = 0.0
            fabry_perot.lockbox.outputs.piezo.output_channel = "out1"
            listener.input = listener_input
            rp.pwm0.input = pwm_input

    def test_removing_an_output_disconnects_it(self, fabry_perot):
        lockbox = fabry_perot.lockbox
        output = lockbox._add_output(name="piezo2")
        pid = output.pid  # reserves a PID and connects it to out1
        listener = next(module for module in fabry_perot.pids.all_modules if module.owner is None)
        listener_input = listener.input
        listener.input = output
        assert pid.output_direct == "out1"
        assert listener.input == "lockbox.outputs.piezo2"
        try:
            lockbox._remove_output(output)
            assert pid.output_direct == "off"
            assert pid.owner is None
            assert listener.input == "off"
        finally:
            listener.input = listener_input

    def test_input_iq_defines_its_iq_module(self, fabry_perot):
        """An IQ-based input sets every register that a former user of its IQ
        module may have changed, and only drives its output while it modulates."""
        pdh = fabry_perot.lockbox.inputs.pdh
        iq = pdh.iq
        iq.modulation_at_2f = "on"
        iq.demodulation_at_2f = "on"
        iq.trigger_source = "external"
        has_vco = "vco_on" in iq._setup_attributes  # profiles with an IQ VCO
        if has_vco:
            iq.vco_on = True
        try:
            pdh.setup(mod_amp=0.0, mod_output="out2")
            assert iq.modulation_at_2f == "off"
            assert iq.demodulation_at_2f == "off"
            assert iq.trigger_source == "immediately"
            if has_vco:
                assert iq.vco_on is False
            assert iq.output_direct == "off"  # no modulation: out2 is left free
            pdh.mod_amp = 0.1
            assert iq.output_direct == "out2"
        finally:
            pdh.mod_amp = 0.0
        assert iq.output_direct == "off"

    def test_gain_optimizer_minimizes_the_rms(self, fabry_perot, monkeypatch):
        """With an rms minimal at |gain_factor| = 2, the optimizer converges
        there from -1 and keeps the (negative) sign. The lock and the rms are
        simulated, and each cycle lasts one second."""
        lockbox = fabry_perot.lockbox
        stage = lockbox.sequence[-1]
        stage.gain_factor = -1.0
        monkeypatch.setattr(type(lockbox), "is_locked_and_final", lambda self, loglevel=0: True)
        monkeypatch.setattr(
            GainOptimizerLoop,
            "relative_rms",
            lambda loop: 1.0 + np.log(abs(loop.stage.gain_factor) / 2.0) ** 2,
        )
        monkeypatch.setattr(GainOptimizerLoop, "time", property(lambda loop: float(loop.n)))
        optimizer = lockbox.gain_optimizer
        # a long interval: the cycles are run by hand, not by the timer
        optimizer.setup(interval=10.0, amplitude=0.05, unity_gain_frequency=0.05, plot=False)
        try:
            assert optimizer.start()
            loop = optimizer.loop
            for _ in range(40):
                loop.main_loop()
            assert loop.center_gain_factor == pytest.approx(-2.0, rel=0.02)
            assert abs(loop.slope) < 0.05
        finally:
            optimizer.stop()
        assert not optimizer.running
        assert stage.gain_factor == pytest.approx(-2.0, rel=0.02)  # the optimized value stays
        stage.gain_factor = 1.0

    def test_gain_optimizer_needs_a_lock(self, fabry_perot, monkeypatch):
        lockbox = fabry_perot.lockbox
        stage = lockbox.sequence[-1]
        stage.gain_factor = -1.0
        optimizer = lockbox.gain_optimizer
        optimizer.setup(interval=10.0, amplitude=0.1, plot=False)
        lockbox.unlock()
        assert not optimizer.start()
        locked = [True]
        monkeypatch.setattr(
            type(lockbox), "is_locked_and_final", lambda self, loglevel=0: locked[0]
        )
        monkeypatch.setattr(GainOptimizerLoop, "relative_rms", lambda loop: 1.0)
        assert optimizer.start()
        optimizer.loop.main_loop()
        assert stage.gain_factor != -1.0  # modulated
        locked[0] = False
        optimizer.loop.main_loop()  # notices the lost lock
        assert not optimizer.running
        assert stage.gain_factor == pytest.approx(-1.0)  # back to the center value
        stage.gain_factor = 1.0

    def test_unused_output_reserves_no_pid(self, fabry_perot):
        """Listing the signals (as scopes and input selectors do) or unlocking
        reserves no PID: an output reserves one when the lockbox first drives
        it, and the modules that selected the output by name then follow it."""
        lockbox = fabry_perot.lockbox
        output = lockbox._add_output(name="spare")
        listener = fabry_perot.pids.pop("test_listener")
        register = type(listener).input
        try:
            assert output.signal() == "off"
            all_inputs(listener)
            output.unlock()  # never used: nothing to unlock
            assert getattr(output, "_pid", None) is None
            listener.input = output
            assert BaseRegister.get_value(register, listener) == DSP_INPUTS["off"]
            pid = output.pid  # the first use reserves a PID
            assert output.signal() == pid.name
            assert BaseRegister.get_value(register, listener) == DSP_INPUTS[pid.name]
        finally:
            fabry_perot.pids.free(listener)  # also restores its saved input
            lockbox._remove_output(output)

    def test_spectrum_analyzer_borrows_iq2(self, fabry_perot):
        """The IQ mode of the spectrum analyzer needs iq2 (second quadrature
        output, 4th-order filter), which the network analyzer keeps from
        startup: the spectrum analyzer borrows it while the network analyzer
        is stopped and gives it back, and is refused while another module
        uses it. They used to share iq2 without noticing."""
        spectrumanalyzer = getattr(fabry_perot, "spectrumanalyzer", None)
        networkanalyzer = getattr(fabry_perot, "networkanalyzer", None)
        if spectrumanalyzer is None or networkanalyzer is None:
            pytest.skip("needs the spectrum and network analyzers")
        iq2 = fabry_perot.rp.iq2
        owner = iq2.owner
        networkanalyzer.stop()
        spectrumanalyzer._reserve_iq()
        try:
            assert iq2.owner == spectrumanalyzer.name
            if owner == networkanalyzer.name:
                with pytest.raises(InsufficientResourceError):
                    networkanalyzer._start_trace_acquisition()  # iq2 is lent
        finally:
            spectrumanalyzer._release_iq()
        assert iq2.owner == owner
        iq2.owner = "another_module"
        try:
            with pytest.raises(InsufficientResourceError):
                spectrumanalyzer._reserve_iq()
        finally:
            iq2.owner = owner

    def test_classname_change_frees_resources(self, fabry_perot):
        """Must stay the last test of the class: it replaces the lockbox."""
        lockbox = fabry_perot.lockbox
        modules = [lockbox.asg, lockbox.outputs.piezo.pid, lockbox.inputs.pdh.iq]
        owners = [module.owner for module in modules]
        assert None not in owners
        # the new lockbox may reserve the freed modules again, but under other
        # names: the base class has no 'piezo' output, no 'pdh' input and has
        # not swept yet
        fabry_perot.lockbox.classname = "Lockbox"
        try:
            new_lockbox = fabry_perot.lockbox
            for module, owner in zip(modules, owners):
                assert module.owner != owner, (
                    f"{module.name} still belongs to {owner}; new lockbox outputs: "
                    f"{list(new_lockbox.outputs.keys())}, inputs: {list(new_lockbox.inputs.keys())}"
                )
        finally:
            fabry_perot.lockbox.classname = "FabryPerot"


@pytest.mark.simulation
class TestLockArguments:
    """Arguments of lock() and lock_async(). The stages of the test sequence
    lock no output."""

    def test_lock_sets_the_final_stage(self, fabry_perot):
        lockbox = fabry_perot.lockbox
        saved_sequence = lockbox.sequence.setup_attributes
        lockbox.sequence = [{"setpoint": 0.0, "gain_factor": 1.0} for _ in range(2)]
        try:
            assert lockbox.lock(setpoint=0.3, gain_factor=-2.0) in (True, False)
            assert lockbox.sequence[-1].setpoint == pytest.approx(0.3)
            assert lockbox.sequence[-1].gain_factor == pytest.approx(-2.0)
            assert lockbox.sequence[0].setpoint == 0.0  # only the final stage
            with pytest.raises(TypeError):
                lockbox.lock(gain=2.0)  # not a stage attribute
            with pytest.raises(TypeError):
                lockbox.lock_async(gain=2.0)
        finally:
            lockbox.unlock()
            lockbox.sequence = saved_sequence

    def test_lock_timeout(self, fabry_perot):
        lockbox = fabry_perot.lockbox
        saved_sequence = lockbox.sequence.setup_attributes
        lockbox.sequence = [{"duration": 20.0}]
        try:
            start = time()
            assert lockbox.lock(timeout=0.5) is False
            assert time() - start < 5.0
            # the lock sequence is stopped
            assert _wait_for(lambda: lockbox._acquire_lock_task.done(), timeout=2.0)
            assert lockbox._acquire_lock_task.cancelled()
        finally:
            lockbox.unlock()
            lockbox.sequence = saved_sequence


@pytest.mark.simulation
def test_loops_have_their_own_timer(hardware_session):
    """Each loop (e.g. the gain optimizer) runs at its own interval and stops
    alone (the loops used to share one timer)."""
    counts = {"fast": 0, "slow": 0}

    def counter(name):
        def count():
            counts[name] += 1

        return count

    parent = hardware_session.pyrpl.lockbox
    fast = Loop(parent, name="fast_loop", interval=0.02, loop_function=counter("fast"))
    slow = Loop(parent, name="slow_loop", interval=0.2, loop_function=counter("slow"))
    try:
        sleep(0.5)
        assert counts["fast"] > 3 * counts["slow"] > 0, counts
        fast._clear()
        stopped, slow_before = counts["fast"], counts["slow"]
        sleep(0.5)
        assert counts["fast"] == stopped
        assert counts["slow"] >= slow_before + 2, counts
    finally:
        for loop in (fast, slow):
            if not loop._ended:
                loop._clear()


# --------------------------------------------------------------------------
# FabryPerot lockbox locking a simulated cavity (cordic_vco profile)
# --------------------------------------------------------------------------
@pytest.fixture(scope="class")
def cavity(hardware_session):
    """The simulated cavity, and a calibrated FabryPerot lockbox that models it."""
    profile = hardware_session.rp.fpga_profile
    if fps.REQUIRED_CAPABILITY not in profile.capabilities:
        # a class fixture runs before the require_fpga_capabilities skip
        pytest.skip(f"FPGA profile {profile.id!r} lacks capability {fps.REQUIRED_CAPABILITY}")
    pyrpl = hardware_session.pyrpl
    simulator = fps.FabryPerotSimulator(pyrpl)
    try:
        simulator.start()
        pyrpl.lockbox.calibrate_all(timeout_min=5)
        yield simulator
    finally:
        _reset_lockbox(pyrpl)  # frees the pdh IQ and the piezo PID
        simulator.release()


@pytest.fixture
def lockbox(cavity):
    """The lockbox of the simulated cavity, unlocked again after each test."""
    yield cavity.lockbox
    lockbox = cavity.lockbox
    lockbox.gain_optimizer.stop()
    lockbox.auto_lock = False
    lockbox.unlock()
    lockbox.sequence = fps.lockbox_sequence()


@pytest.mark.requires_fpga(fps.REQUIRED_CAPABILITY)
class TestFabryPerotSimulator:
    def _signal(self, cavity, name, detuning):
        """Mean of a lockbox input with the piezo parked at detuning."""
        cavity.hold_at(detuning)
        return cavity.mean(cavity.lockbox.inputs[name].signal())

    def test_simulated_lineshapes(self, cavity):
        """Checks the simulator itself, so that a broken simulation is not
        reported as a lockbox failure."""
        peak = cavity.peak_transmission
        sideband = fps.MOD_FREQ / fps.KAPPA

        def transmission(x):
            return self._signal(cavity, "transmission", x)

        assert 0.4 < peak < 0.8
        for x in (-1.0, 1.0):  # Lorentzian of half width KAPPA
            assert transmission(x) == pytest.approx(peak / 2, rel=0.05)
        for x in (-3.0, 3.0):
            assert transmission(x) == pytest.approx(peak / 10, abs=0.02 * peak)
        assert abs(transmission(-8.0)) < 0.03 * peak
        for x in (sideband, -sideband):  # J1^2 / J0^2 = 0.14 for a depth of 0.7
            assert 0.1 * peak < transmission(x) < 0.2 * peak
            assert transmission(x) > transmission(x + 1.0)
            assert transmission(x) > transmission(x - 1.0)

        assert self._signal(cavity, "reflection", 8.0) == pytest.approx(
            fps.REFLECTION_OFFSET, abs=0.03 * peak
        )
        assert self._signal(cavity, "reflection", 0.0) == pytest.approx(
            fps.REFLECTION_OFFSET - peak, abs=0.02 * peak
        )

        def pdh(x):
            return self._signal(cavity, "pdh", x)

        amplitude = pdh(1.0)
        assert amplitude > 0.2  # positive slope on resonance, as in the model
        assert pdh(-1.0) == pytest.approx(-amplitude, rel=0.05)
        assert abs(pdh(0.0)) < 0.05 * amplitude
        # each sideband: a zero crossing with the opposite slope (the stable point
        # of a lock with the wrong sign), within half a bandwidth
        for x in (sideband, -sideband):
            assert pdh(x - 0.5) > 0 > pdh(x + 0.5)

    def test_calibrate_all(self, lockbox, cavity):
        curves = lockbox.calibrate_all(autosave=True, timeout_min=5)
        try:
            peak = cavity.peak_transmission
            transmission = lockbox.inputs.transmission.calibration_data
            assert transmission.max == pytest.approx(peak, rel=0.05)
            assert abs(transmission.min) < 0.02 * peak
            reflection = lockbox.inputs.reflection.calibration_data
            assert reflection.max == pytest.approx(fps.REFLECTION_OFFSET, abs=0.03 * peak)
            assert reflection.min == pytest.approx(fps.REFLECTION_OFFSET - peak, abs=0.03 * peak)
            pdh = lockbox.inputs.pdh.calibration_data
            assert pdh.amplitude == pytest.approx(self._signal(cavity, "pdh", 1.0), rel=0.1)
            assert abs(pdh.offset) < 0.1 * pdh.amplitude
            # autosave stores the calibration sweeps
            assert len(curves) == len(lockbox.inputs.keys())
            for curve, signal in zip(curves, lockbox.inputs):
                assert curve.params["name"] == signal.name + "_calibration"
                assert curve.params["max"] == pytest.approx(signal.calibration_data.max)
                assert len(curve.data[0]) > 1000
        finally:
            for curve in curves:
                curve.delete()

    def test_analog_offsets(self, lockbox, cavity):
        """With the laser off, the dark signals become the analog offsets, which
        are then subtracted from the measured signals."""
        cavity.laser.amplitude = 0.0
        try:
            sleep(fps.SETTLE_TIME)
            lockbox.get_analog_offsets(duration=0.05)
            transmission = lockbox.inputs.transmission
            reflection = lockbox.inputs.reflection
            assert abs(transmission.calibration_data._analog_offset) < 0.005
            assert reflection.calibration_data._analog_offset == pytest.approx(
                fps.REFLECTION_OFFSET, abs=0.005
            )
            assert abs(reflection.stats(t=fps.SAMPLE_TIME)[0]) < 0.005
        finally:
            for signal in lockbox.inputs:
                signal.calibration_data._analog_offset = 0.0
            cavity.laser.amplitude = fps.LASER_AMPLITUDE
            sleep(fps.SETTLE_TIME)

    def test_expected_signals_match_sweep(self, lockbox, cavity):
        """The calibrated models of the three inputs match a sweep of the cavity."""
        pid = cavity.piezo.pid
        grid = np.linspace(-3, 3, 601)
        lockbox.sweep()
        sleep(0.1)
        try:
            with cavity.pyrpl.scopes.pop("test_lockbox") as scope:
                for signal in lockbox.inputs:
                    scope.setup(
                        input1=signal.signal(),
                        input2=pid.name,
                        trigger_source=lockbox.asg.name,
                        trigger_delay=0,
                        duration=2.0 / fps.SWEEP_FREQUENCY,
                        ch1_active=True,
                        ch2_active=True,
                        average=True,
                        trace_average=1,
                        run_continuous=False,
                        rolling_mode=False,
                    )
                    measured, piezo = (np.asarray(curve) for curve in scope.single())
                    x = piezo * fps.PIEZO_RANGE / fps.KAPPA
                    # average both sweep directions: the delay of the filters
                    # shifts them in opposite directions
                    branches = []
                    for rising in (np.gradient(piezo) > 0, np.gradient(piezo) < 0):
                        order = np.argsort(x[rising])
                        branches.append(np.interp(grid, x[rising][order], measured[rising][order]))
                    error = np.mean(branches, axis=0) - signal.expected_signal(grid)
                    rms = np.sqrt(np.mean(error**2))
                    peak_to_peak = signal.calibration_data.peak_to_peak
                    assert rms < 0.03 * peak_to_peak, (signal.name, rms, peak_to_peak)
        finally:
            lockbox.unlock()

    def test_lock_sequence(self, lockbox, cavity):
        peak = cavity.peak_transmission
        first, last = lockbox.sequence
        first.execute()
        assert lockbox.current_state == 0
        assert cavity.detuning() == pytest.approx(fps.SIDE_OF_FRINGE, abs=0.1)
        assert lockbox.inputs.transmission.mean == pytest.approx(peak / 2, rel=0.1)
        assert lockbox.is_locked()
        assert not lockbox.is_locked_and_final()
        last.execute()
        assert lockbox.current_state == "lock_on"
        assert cavity.detuning() == pytest.approx(0.0, abs=0.1)
        assert lockbox.is_locked()
        assert lockbox.is_locked_and_final()
        assert lockbox.inputs.transmission.relative_mean == pytest.approx(1.0, abs=0.05)
        assert lockbox.inputs.transmission.diagnostics(duration=0.05) < 0.05

        lockbox.unlock()
        assert not lockbox.is_locked()  # no stage is active
        assert lockbox.lock() is True
        assert cavity.detuning() == pytest.approx(0.0, abs=0.1)

    def test_is_locked_rejects_sideband(self, lockbox, cavity):
        """On a sideband the PDH signal crosses zero, but the reflection shows that
        the carrier is not resonant."""
        cavity.hold_at(fps.MOD_FREQ / fps.KAPPA)
        lockbox.current_state = "lock_on"  # pretend to be locked on the final stage
        pdh = lockbox.inputs.pdh
        assert InputSignal.is_locked(pdh)  # the error signal alone accepts it
        assert not pdh.is_locked()
        assert not lockbox.is_locked()

    def test_disturbance_recovery(self, lockbox, cavity):
        assert lockbox.lock()
        pid = cavity.piezo.pid
        for kick in (5.0, -5.0):
            pid.ival = pid.ival + fps.piezo_voltage(kick)
            assert _wait_for(lambda: abs(cavity.detuning()) < 0.1, timeout=2.0)
            assert lockbox.is_locked()

    def _break_lock(self, cavity):
        """Open the loop and move the cavity far from resonance."""
        pid = cavity.piezo.pid
        pid.p = 0
        pid.i = 0
        pid.ival = fps.piezo_voltage(10.0)

    def test_sleep_while_locked(self, lockbox, cavity):
        assert lockbox.lock()
        assert lockbox.sleep_while_locked(0.5)

        async def unlock_later():
            await sleep_async(0.3)
            self._break_lock(cavity)

        ensure_future(unlock_later())
        start = time()
        assert not lockbox.sleep_while_locked(5.0)
        assert time() - start < 3.0  # the lock monitor reported the unlock
        lockbox.unlock()
        assert not lockbox.sleep_while_locked(0.1)  # not locked at all

    def test_auto_relock(self, lockbox, cavity, monkeypatch):
        first_stage_calls = []
        monkeypatch.setattr(
            lockbox, "count_first_stage", lambda: first_stage_calls.append(1), raising=False
        )
        lockbox.sequence[0].function_call = "count_first_stage"
        lockbox.auto_lock = True
        assert lockbox.lock()
        assert first_stage_calls == [1]
        self._break_lock(cavity)
        assert _wait_for(lambda: len(first_stage_calls) == 2, timeout=5.0)
        assert _wait_for(
            lambda: lockbox.current_state == "lock_on" and abs(cavity.detuning()) < 0.1,
            timeout=5.0,
        )
        assert lockbox.is_locked()

    def test_final_stage_changes_apply_while_locked(self, lockbox, cavity):
        """Changing the final stage while locked updates the lock in place."""
        assert lockbox.lock()
        pid = cavity.piezo.pid
        integral_gain = pid.i
        final_stage = lockbox.sequence[-1]
        final_stage.gain_factor = 2 * final_stage.gain_factor
        assert lockbox.current_state == "lock_on"
        assert pid.i == pytest.approx(2 * integral_gain, rel=0.02)
        assert lockbox.is_locked()
        assert abs(cavity.detuning()) < 0.1

    def test_gain_optimizer(self, lockbox, cavity):
        """The optimizer modulates the gain factor of the final stage around its
        center without losing the lock, leaves the center value when stopped,
        and stops by itself when the lock is lost."""
        optimizer = lockbox.gain_optimizer
        optimizer.setup(
            interval=0.1,
            amplitude=0.1,
            unity_gain_frequency=0.1,
            measurement_time=0.01,
            plot=False,
        )
        assert not optimizer.start()  # not locked
        assert lockbox.lock()
        final_stage = lockbox.sequence[-1]
        assert optimizer.start()
        try:
            ratios = set()
            deadline = time() + 1.5
            while time() < deadline:
                ratios.add(round(final_stage.gain_factor / optimizer.loop.center_gain_factor, 3))
                sleep(0.03)
            assert {0.9, 1.1} <= ratios
            assert lockbox.is_locked()
            assert abs(cavity.detuning()) < 0.1
            center = optimizer.loop.center_gain_factor
        finally:
            optimizer.stop()
        assert center < 0  # the sign of the gain factor is kept
        assert final_stage.gain_factor == pytest.approx(center, rel=0.02)
        assert optimizer.start()
        self._break_lock(cavity)
        assert _wait_for(lambda: not optimizer.running, timeout=3.0)

    def test_positive_gain_factor_does_not_lock(self, lockbox, cavity):
        """Pins the sign convention of Stage.gain_factor: with an exact model,
        positive gain factors give positive feedback."""
        for stage in lockbox.sequence:
            stage.gain_factor = 1.0
        assert not lockbox.lock()
        assert abs(cavity.detuning()) > 2.0

    def test_high_finesse_calibration(self, lockbox, cavity):
        """The high-finesse inputs zoom on the resonance in a second sweep."""
        reference = {
            signal.name: signal.calibration_data.setup_attributes for signal in lockbox.inputs
        }
        cavity.configure_lockbox("HighFinesseFabryPerot")
        try:
            high_finesse = cavity.lockbox
            # The zoom spans the sweep divided by finesse / 20, a sweep being
            # assumed to cover a free spectral range. Here a sweep covers 50
            # bandwidths: a finesse of 40 keeps half of it.
            high_finesse.finesse = 40.0
            high_finesse.round_trip_length = 2.998e8 / (2 * 40.0 * fps.KAPPA)
            assert high_finesse._bandwidth_in_Hz == pytest.approx(fps.KAPPA)
            high_finesse.calibrate_all(timeout_min=5)
            peak = cavity.peak_transmission
            for name in ("transmission", "reflection"):
                calibration = high_finesse.inputs[name].calibration_data
                assert calibration.max == pytest.approx(reference[name]["max"], abs=0.03 * peak)
                assert calibration.min == pytest.approx(reference[name]["min"], abs=0.03 * peak)
            pdh = high_finesse.inputs.pdh.calibration_data
            reference_amplitude = (reference["pdh"]["max"] - reference["pdh"]["min"]) / 2
            assert pdh.amplitude == pytest.approx(reference_amplitude, rel=0.1)
        finally:
            cavity.configure_lockbox("FabryPerot")
            cavity.lockbox.calibrate_all(timeout_min=5)
