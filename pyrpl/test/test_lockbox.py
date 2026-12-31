"""Lockbox tests.

- TestLockbox: generic tests, and an Interferometer lockbox locked to pid1
  used as a linear plant. Runs on every FPGA profile.
- TestFabryPerotLogic (marked simulation): the FabryPerot model and the
  lockbox decision logic, with fake measurements. Also runs without a board.
- TestFabryPerotSimulator: a FabryPerot lockbox that calibrates and locks a
  cavity simulated with the IQ modules (see fabry_perot_simulator.py). Needs
  the iq_vco capability, i.e. the cordic_vco FPGA profile.
- TestPllLogic (marked simulation): the Pll and VcoPll models, their units,
  detector scales, loop gains and gain design, and the offload signals,
  without a locked signal. Runs on every FPGA profile and without a board.
- TestPllOscillator: Pll and VcoPll lock an oscillator emulated by iq0 (its
  VCO driven by the lockbox PID), with the cordic, quadrature and pfd
  detectors, and an OffloadOutput brings the VCO of the VcoPll back to the
  LO frequency. Needs the iq_vco capability.
- The plain functions test the lineshapes of the models, without a Red Pitaya.
"""

import logging
from collections import OrderedDict

import numpy as np
import pytest
from qtpy import QtCore, QtGui, QtWidgets

from ..async_utils import ensure_future, sleep, sleep_async, wait
from ..attributes import BaseRegister
from ..hardware_modules.dsp import DSP_INPUTS, all_inputs
from ..hardware_modules.scope import Scope
from ..pyrpl_utils import time
from ..software_modules.lockbox.gainoptimizer import (
    GainOptimizer,
    GainOptimizerLoop,
    _amplitude_spectral_density,
    _band_noise,
    _error_scope_duration,
)
from ..software_modules.lockbox.input import InputSignal
from ..software_modules.lockbox.models.fabryperot import (
    FPAnalogPdh,
    FPReflection,
    Lorentz,
    _power_input,
)
from ..software_modules.lockbox.models.pll import OffloadInput, OffloadOutput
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


def _line_edit_text_room(line_edit, width):
    """Width [px] left to the text in a QLineEdit of this width, as computed
    by QLineEdit.paintEvent: the contents of the frame, minus the text margins
    and QLineEditPrivate::horizontalMargin (2 px) on each side."""
    option = QtWidgets.QStyleOptionFrame()
    line_edit.initStyleOption(option)
    option.rect = QtCore.QRect(0, 0, width, line_edit.sizeHint().height())
    contents = line_edit.style().subElementRect(
        QtWidgets.QStyle.SE_LineEditContents, option, line_edit
    )
    margins = line_edit.textMargins()
    return contents.width() - margins.left() - margins.right() - 2 * 2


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
    if "trigger_channels" in capabilities:
        pid.trigger_channel.source = "always"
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

        lockbox.sequence.append({})
        output = lockbox._add_output(name="piezo2")
        try:
            assert lockbox.output_classes["piezo2"] == "OutputSignal"
            # each stage has one setting per output: the settings of the
            # stages, or of the lockboxes of other classes, used to be shared
            for stage in lockbox.sequence:
                assert list(stage.outputs.keys()) == list(lockbox.outputs.keys())
        finally:
            lockbox._remove_output(output)
            lockbox.sequence.pop()
        assert "piezo2" not in lockbox.outputs
        for stage in lockbox.sequence:
            assert list(stage.outputs.keys()) == list(lockbox.outputs.keys())

    def test_remove_buttons_ask_for_confirmation(self, fabry_perot, monkeypatch):
        """The remove button of an input and the close button of an output tab
        ask first: No keeps the signal, Yes removes it."""
        # showing a QMessageBox crashes the offscreen platform of Qt 5 on
        # Windows; its buttons work without it
        monkeypatch.setattr(QtWidgets.QMessageBox, "open", lambda box: None)
        lockbox = fabry_perot.lockbox
        signal = lockbox._add_input()
        lockbox._add_output(name="piezo2")
        widget = lockbox._create_widget()
        tabs = widget.all_sig_widget
        answers = ((QtWidgets.QMessageBox.No, True), (QtWidgets.QMessageBox.Yes, False))
        try:
            for answer, kept in answers:
                tabs.inputs_widget.remove_clicked(signal)
                box = tabs.inputs_widget._confirm_box
                assert "input input1" in box.text()
                assert box.defaultButton() is box.button(QtWidgets.QMessageBox.No)
                box.button(answer).click()
                assert ("input1" in lockbox.inputs) is kept
            assert "input1" not in tabs.inputs_widget.input_widgets
            for answer, kept in answers:
                texts = [tabs.tabText(index) for index in range(tabs.count())]
                tabs.tabCloseRequested.emit(texts.index("piezo2"))
                box = tabs._confirm_box
                assert "output piezo2" in box.text()
                box.button(answer).click()
                assert ("piezo2" in lockbox.outputs) is kept
            assert "piezo2" not in [tabs.tabText(index) for index in range(tabs.count())]
        finally:
            if "input1" in lockbox.inputs:
                lockbox._remove_input(lockbox.inputs.input1)
            if "piezo2" in lockbox.outputs:
                lockbox._remove_output(lockbox.outputs.piezo2)
            widget.close()
            widget.deleteLater()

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
        has_vco = "vco_on" in iq._setup_attributes  # profiles with an IQ VCO
        if has_vco:
            iq.vco_on = True
        try:
            pdh.setup(mod_amp=0.0, mod_output="out2")
            assert iq.modulation_at_2f == "off"
            assert iq.demodulation_at_2f == "off"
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
        # long cycles: the cycles are run by hand, not by the timer
        optimizer.setup(cycle_duration=10.0, amplitude=0.05, unity_gain_frequency=0.05, plot=False)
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

    def test_gain_optimizer_plots(self, fabry_perot, monkeypatch):
        """Each cycle appends a point to the rms, applied and center curves of
        the plot window (PlotWindow.append used to fail, and the error was
        only logged: the plot stayed empty)."""
        lockbox = fabry_perot.lockbox
        stage = lockbox.sequence[-1]
        stage.gain_factor = -1.0
        monkeypatch.setattr(type(lockbox), "is_locked_and_final", lambda self, loglevel=0: True)
        monkeypatch.setattr(GainOptimizerLoop, "relative_rms", lambda loop: 1.0)
        optimizer = lockbox.gain_optimizer
        optimizer.setup(cycle_duration=10.0, amplitude=0.05, plot=True)
        try:
            assert optimizer.start()
            loop = optimizer.loop

            def points():
                curves = loop.plot.curves
                return {name: len(curve.getData()[1]) for name, curve in curves.items()}

            loop.main_loop()  # the timer may already have run a cycle
            before = points()
            assert set(before) == {"rms", "applied", "center"}
            for _ in range(3):
                loop.main_loop()
            assert points() == {name: n + 3 for name, n in before.items()}
        finally:
            optimizer.stop()
            optimizer.plot = False
        stage.gain_factor = 1.0

    def test_measure_lock_error(self, fabry_perot, monkeypatch):
        """The button measure_lock_error converts the noise density of the
        error signal to setpoint_unit/sqrt(Hz) with the slope of the input at
        the setpoint, shows its mean and rms in the band, and plots the
        spectrum. The scope trace is simulated (white noise)."""
        lockbox = fabry_perot.lockbox
        optimizer = lockbox.gain_optimizer
        signal = lockbox.inputs[lockbox.sequence[-1].input]
        monkeypatch.setattr(type(lockbox), "is_locked_and_final", lambda self, loglevel=0: True)
        monkeypatch.setattr(type(signal), "expected_slope", lambda self, variable: -0.5)
        sigma, sampling_time = 1e-3, 1e-4
        rng = np.random.default_rng(0)

        async def white_noise(self, input_signal, f_start, f_stop):
            assert input_signal is signal
            return rng.normal(0.3, sigma, 2**14), sampling_time

        monkeypatch.setattr(GainOptimizer, "_acquire_error_trace_async", white_noise)
        optimizer.setup(error_band_start=10.0, error_band_stop=1000.0)
        try:
            density = wait(optimizer.measure_lock_error())
            # white noise sigma: sigma * sqrt(2 * sampling_time) V/sqrt(Hz)
            expected = sigma * np.sqrt(2.0 * sampling_time) / 0.5
            assert density == pytest.approx(expected, rel=0.1)
            assert optimizer.lock_error_density == density
            assert optimizer.lock_error_rms == pytest.approx(expected * np.sqrt(990.0), rel=0.1)
            assert optimizer.lock_error.startswith(f"{density:.3g} bandwidth/sqrt(Hz), ")
            frequencies, _ = optimizer.lock_error_spectrum
            assert _wait_for(lambda: optimizer._lock_error_plot.win is not None, timeout=2.0)
            x, _ = optimizer._lock_error_plot.curve.getData()
            assert len(x) == len(frequencies)
            # without slope at the setpoint, nothing is measured
            monkeypatch.setattr(type(signal), "expected_slope", lambda self, variable: 0.0)
            assert wait(optimizer.measure_lock_error_async(plot=False)) is None
            assert optimizer.lock_error_density == density
        finally:
            optimizer._lock_error_plot.close()
            optimizer.lock_error = ""

    def test_gain_optimizer_widget_rows(self, fabry_perot):
        """The lock error has its own row in the panel of the gain optimizer,
        and its result cannot be edited."""
        optimizer = fabry_perot.lockbox.gain_optimizer
        widget = optimizer._create_widget()
        try:
            assert "\n" not in widget.attribute_widgets
            rows = []
            for i in range(widget.attributes_layout.count()):
                layout = widget.attributes_layout.itemAt(i).layout()
                items = [layout.itemAt(j).widget() for j in range(layout.count())]
                rows.append([name for name, w in widget.attribute_widgets.items() if w in items])
            assert len(rows) == 2
            assert rows[0][-2:] == ["start", "stop"]
            assert rows[1] == [
                "error_band_start",
                "error_band_stop",
                "measure_lock_error",
                "lock_error",
            ]
            result = widget.attribute_widgets["lock_error"].widget
            assert result.isReadOnly()
            optimizer.lock_error = "1 V/sqrt(Hz)"
            assert result.text() == "1 V/sqrt(Hz)"
            text = (
                "2.84e-05 bandwidth/sqrt(Hz), 0.000891 bandwidth rms "
                "(1000 to 100000 Hz), and some more text"
            )
            # also with fonts of fractional character widths (no hinting, as
            # on Linux), where 17 * width("x") != width("x" * 17)
            fonts = [None] + [
                (family, size)
                for family in ("Segoe UI", "DejaVu Sans")
                for size in (9.0, 9.5, 10.0, 10.5, 11.3, 13.0)
            ]
            for font_spec in fonts:
                if font_spec is not None:
                    font = QtGui.QFont(font_spec[0])
                    font.setPointSizeF(font_spec[1])
                    font.setHintingPreference(QtGui.QFont.PreferNoHinting)
                    result.setFont(font)
                optimizer.lock_error = ""
                metrics = QtGui.QFontMetricsF(result.font())
                # room for a typical result before the first measurement
                room = _line_edit_text_room(result, result.minimumWidth())
                assert room >= metrics.horizontalAdvance("x" * 55), font_spec
                assert result.sizeHint().width() < result.minimumWidth(), font_spec
                # a longer result widens the field so that it is shown whole
                optimizer.lock_error = text
                room = _line_edit_text_room(result, result.minimumWidth())
                assert room >= metrics.horizontalAdvance(text), font_spec
            metrics = result.fontMetrics()
            widget.show()
            assert _wait_for(lambda: result.width() > metrics.horizontalAdvance(text), timeout=2.0)
        finally:
            optimizer.lock_error = ""
            widget.close()

    def test_gain_optimizer_needs_a_lock(self, fabry_perot, monkeypatch):
        lockbox = fabry_perot.lockbox
        stage = lockbox.sequence[-1]
        stage.gain_factor = -1.0
        optimizer = lockbox.gain_optimizer
        optimizer.setup(cycle_duration=10.0, amplitude=0.1, plot=False)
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


def test_lock_error_scope_duration():
    """The scope trace lasts 8 periods of the start of the band, and samples
    its end 8 times per period, when the scope allows it."""
    points = Scope.data_length

    def duration(f_start, f_stop):
        return _error_scope_duration(Scope.durations, f_start, f_stop, points)

    d = duration(10.0, 1000.0)
    assert d >= 8 / 10.0 and points / d >= 8 * 1000.0
    assert d == min(t for t in Scope.durations if t >= 0.8)
    assert duration(0.01, 10.0) == max(Scope.durations)  # as long as possible
    assert duration(10.0, 1e9) == min(Scope.durations)  # as fast as possible


def test_lock_error_spectrum():
    """The spectral density of white noise, and the rms of a sine."""
    rng = np.random.default_rng(1)
    sigma, sampling_time = 1e-3, 1e-4
    trace = rng.normal(0.3, sigma, 2**14)  # (the mean is removed)
    frequencies, density = _amplitude_spectral_density(trace, sampling_time, 10.0)
    resolution = frequencies[0]
    assert resolution <= 5.0
    assert frequencies[-1] == pytest.approx(0.5 / sampling_time)
    band_density, band_rms = _band_noise(frequencies, density, 10.0, 1000.0)
    assert band_density == pytest.approx(sigma * np.sqrt(2.0 * sampling_time), rel=0.05)
    assert band_rms == pytest.approx(band_density * np.sqrt(990.0), rel=0.05)
    assert np.sqrt(np.sum(density**2) * resolution) == pytest.approx(sigma, rel=0.02)
    times = np.arange(2**14) * sampling_time
    sine = 0.01 * np.sin(2 * np.pi * 100.3 * times)
    frequencies, density = _amplitude_spectral_density(sine, sampling_time, 10.0)
    sine_rms = np.sqrt(np.sum(density**2) * frequencies[0])
    assert sine_rms == pytest.approx(0.01 / np.sqrt(2), rel=0.01)
    assert np.isnan(_band_noise(frequencies, density, 1e5, 2e5)[0])  # no bin in the band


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
        pyrpl.lockbox.calibrate_all(timeout_min=20)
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
        curves = lockbox.calibrate_all(autosave=True, timeout_min=20)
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
            cycle_duration=0.1,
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

    def test_measure_lock_error(self, lockbox, cavity):
        """The noise of the locked PDH error signal in the band, in
        bandwidths/sqrt(Hz), measured with the scope."""
        optimizer = lockbox.gain_optimizer
        optimizer.setup(error_band_start=100.0, error_band_stop=10e3)
        assert lockbox.lock()
        try:
            density = wait(optimizer.measure_lock_error())
            assert density is not None and np.isfinite(density) and density > 0
            assert optimizer.lock_error_rms < lockbox.is_locked_threshold
            frequencies, _ = optimizer.lock_error_spectrum
            assert frequencies[0] <= 50.0 and frequencies[-1] >= 4 * 10e3
            assert lockbox.is_locked()
        finally:
            optimizer._lock_error_plot.close()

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
            high_finesse.calibrate_all(timeout_min=20)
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
            cavity.lockbox.calibrate_all(timeout_min=20)


# --------------------------------------------------------------------------
# PLL models: Pll (fixed-frequency LO) and VcoPll (the LO is the actuator)
# --------------------------------------------------------------------------
PFD_VOLTS_PER_TURN = 2.0**-13


@pytest.fixture(scope="class")
def pll(hardware_session):
    """A Pll lockbox whose output drives pwm1, for logic tests. The network
    analyzer lends its IQ module: on the CORDIC profiles, it is the only one
    with the pfd detector."""
    pyrpl = hardware_session.pyrpl
    lent = [module for module in pyrpl.iqs.all_modules if module.owner == "networkanalyzer"]
    for module in lent:
        module.owner = None
    pyrpl.lockbox.classname = "Pll"
    pyrpl.lockbox.outputs.frequency.output_channel = "pwm1"
    yield pyrpl
    _reset_lockbox(pyrpl)
    for module in lent:
        module.owner = "networkanalyzer"


@pytest.fixture
def offload(pll, monkeypatch):
    """The Pll lockbox with the signals of an offload cascade, added as the
    GUI does: slow offloads frequency (through offload_fast), temperature
    offloads slow (through offload_slow). The phase input is a PFD that reads
    a fixed count, and its is_locked records the setpoints it is asked for."""
    lockbox = pll.lockbox
    phase = lockbox.inputs.phase
    phase.detector = "pfd"
    monkeypatch.setattr(type(phase), "_read_signal", lambda self, n=5: 3.3 * PFD_VOLTS_PER_TURN)
    checked = []

    def is_locked(self, loglevel=logging.INFO, setpoint=None):
        checked.append(setpoint)
        return True

    monkeypatch.setattr(type(phase), "is_locked", is_locked)
    lockbox.outputs.frequency.setup(unit="MHz/V", dc_gain=1.0, desired_unity_gain_frequency=1.0)
    slow = lockbox._add_output(OffloadOutput, name="slow")
    slow.setup(
        unit="MHz/V",
        dc_gain=-50.0,
        output_channel="pwm0",
        desired_unity_gain_frequency=50.0,
        analog_filter_cutoff=0.0,
    )
    temperature = lockbox._add_output(OffloadOutput, name="temperature")
    temperature.setup(
        unit="MHz/V",
        dc_gain=500.0,
        output_channel="out2",
        desired_unity_gain_frequency=5.0,
        analog_filter_cutoff=2.0,
    )
    lockbox._add_input(OffloadInput, name="offload_fast").input_signal = "lockbox.outputs.frequency"
    lockbox._add_input(OffloadInput, name="offload_slow").input_signal = "lockbox.outputs.slow"
    try:
        yield lockbox, checked
    finally:
        lockbox = pll.lockbox  # a test may change the class
        lockbox.unlock()
        for name in ("offload_fast", "offload_slow"):
            if name in lockbox.inputs:
                lockbox._remove_input(lockbox.inputs[name])
        for name in ("slow", "temperature"):
            if name in lockbox.outputs:
                lockbox._remove_output(lockbox.outputs[name])
        lockbox.outputs.frequency.setup(
            unit="Hz/V", dc_gain=1.0, desired_unity_gain_frequency=100.0
        )
        lockbox.inputs.phase.detector = lockbox.inputs.phase.detector_options[0]


@pytest.mark.simulation
class TestPllLogic:
    def test_default_configuration(self, pll):
        lockbox = pll.lockbox
        assert list(lockbox.inputs.keys()) == ["phase"]
        assert type(lockbox.outputs.frequency).__name__ == "FrequencyOutput"
        assert lockbox.setpoint_unit == "deg"
        stage = lockbox.sequence[0]
        assert stage.input == "phase"
        assert stage.gain_factor == -1.0  # the lockbox sign convention
        assert stage.outputs["frequency"].lock_on is True
        options = lockbox.inputs.phase.detector_options
        cordic = pll.rp.fpga_profile.hardware.get("iq_cordic_modules", [])
        assert ("cordic" in options) == bool(cordic)
        assert "quadrature" in options
        # the default detector: the CORDIC where the profile has one
        assert lockbox.inputs.phase.detector == options[0]

    def test_unit_conversions(self, pll):
        lockbox = pll.lockbox
        try:
            for unit, turn in (("deg", 360.0), ("rad", 2 * np.pi), ("turn", 1.0)):
                lockbox.setpoint_unit = unit
                assert lockbox._unit_in_setpoint_unit("turn") == pytest.approx(turn)
                assert lockbox._setpoint_unit_in_unit("turn") == pytest.approx(1 / turn)
        finally:
            lockbox.setpoint_unit = "deg"

    def test_detector_scales(self, pll):
        phase = pll.lockbox.inputs.phase
        try:
            phase.detector = "pfd"
            assert phase.iq.output_signal == "pfd"
            assert phase.expected_signal(360.0) - phase.expected_signal(0.0) == pytest.approx(
                PFD_VOLTS_PER_TURN
            )
            phase.detector = "quadrature"
            phase.calibration_data.min = -0.2
            phase.calibration_data.max = 0.2
            phase.quadrature_phase = 30.0
            # the IQ phase register adds to the measured phase: -90 - 30 deg
            assert phase.iq.phase == pytest.approx(240.0, abs=1e-3)
            assert phase.expected_signal(30.0) == pytest.approx(0.0, abs=1e-12)
            assert phase.expected_signal(120.0) == pytest.approx(0.2)
            assert phase.expected_slope(30.0) == pytest.approx(0.2 * np.pi / 180, rel=1e-4)
            if "cordic" in phase.detector_options:
                phase.detector = "cordic"
                assert phase.iq.name in pll.rp.fpga_profile.hardware["iq_cordic_modules"]
                assert phase.expected_signal(360.0) - phase.expected_signal(0.0) == pytest.approx(
                    0.5
                )
            if "iq_cordic_gain" in pll.rp.fpga_profile.capabilities:
                phase.cordic_gain = 16
                assert phase.iq.cordic_gain == 16
                assert phase.expected_slope(0.0) == pytest.approx(8.0 / 360.0)
                # the phase register of the IQ module brings the setpoint to 0,
                # in steps of 1/8192 turn: the detector range is +-45 deg
                assert phase._setpoint_signal(-90.0) == pytest.approx(0.0, abs=1e-9)
                assert phase.iq.phase == pytest.approx(90.0, abs=1e-3)
                assert phase.expected_signal(-90.0) == pytest.approx(0.0, abs=1e-9)
                assert phase.expected_signal(-80.0) == pytest.approx(80.0 / 360.0)
                assert phase._setpoint_signal(10.0) == pytest.approx(
                    8.0 * (10.0 / 360.0 - np.round(10.0 / 360.0 * 2**13) / 2**13), abs=1e-9
                )
                assert phase.iq.phase == pytest.approx(360.0 - 360.0 * 228 / 2**13, abs=1e-3)
                assert phase.plot_range[[0, -1]] == pytest.approx(
                    360.0 * 228 / 2**13 + np.array([-45.0, 45.0])
                )
        finally:
            phase.cordic_gain = 1
            phase.detector = phase.detector_options[0]

    def test_frequency_output_design(self, pll):
        lockbox = pll.lockbox
        output = lockbox.outputs.frequency
        try:
            output.setup(desired_unity_gain_frequency=5.0, assisted_design=True)
            # a resonance wider than a quarter of the unity-gain frequency:
            # the PI corner cancels it, the loop is a single integrator. The
            # outputs follow the lockbox's resonance_halfwidth.
            lockbox.resonance_halfwidth = 2.0
            assert output.i / output.p == pytest.approx(2.0)
            freqs = np.array([0.5, 5.0, 50.0])
            assert abs(output.transfer_function(freqs)) == pytest.approx(5.0 / freqs, rel=1e-3)
            # a free-running oscillator: the corner is a quarter of the
            # unity-gain frequency (76 deg of phase margin)
            lockbox.resonance_halfwidth = 0.0
            output.desired_unity_gain_frequency = 100.0
            assert output.i / output.p == pytest.approx(25.0)
            loop = output.transfer_function(np.array([100.0]))[0]
            assert abs(loop) == pytest.approx(1.0, rel=1e-3)
            assert 180 + np.angle(loop, deg=True) == pytest.approx(76.0, abs=1.0)
            # manual gains: the unity-gain frequency follows
            output.assisted_design = False
            output.setup(p=40.0, i=400.0)
            unity = output.desired_unity_gain_frequency
            assert abs(output.transfer_function(np.array([unity]))[0]) == pytest.approx(
                1.0, rel=1e-3
            )
        finally:
            lockbox.resonance_halfwidth = 0.0
            output.setup(assisted_design=True, desired_unity_gain_frequency=100.0)

    def test_external_loop_gain_signs(self, pll):
        lockbox = pll.lockbox
        phase = lockbox.inputs.phase
        output = lockbox.outputs.frequency
        try:
            phase.detector = "pfd"
            output.setup(dc_gain=100.0, unit="Hz/V")
            f_k = 100.0 * PFD_VOLTS_PER_TURN / (2 * np.pi)
            assert output._external_loop_gain(phase, 0.0) == pytest.approx(f_k)
            output.unit = "kHz/V"
            assert output._external_loop_gain(phase, 0.0) == pytest.approx(1e3 * f_k)
            lockbox.setpoint_unit = "rad"  # f_K does not depend on the unit
            assert output._external_loop_gain(phase, 0.0) == pytest.approx(1e3 * f_k)
        finally:
            lockbox.setpoint_unit = "deg"
            output.setup(dc_gain=1.0, unit="Hz/V")
            phase.detector = phase.detector_options[0]

    def test_pfd_lock_point_and_gains(self, pll, monkeypatch, caplog):
        """The lock point is the setpoint plus the whole turns that bring it
        nearest the current phase, and the PID gains are the full-loop gains
        divided by f_K."""
        lockbox = pll.lockbox
        phase = lockbox.inputs.phase
        output = lockbox.outputs.frequency
        try:
            phase.detector = "pfd"
            lockbox.resonance_halfwidth = 0.0
            output.setup(dc_gain=100.0, desired_unity_gain_frequency=1.0)
            monkeypatch.setattr(
                type(phase), "_read_signal", lambda self, n=5: 3.3 * PFD_VOLTS_PER_TURN
            )
            output.lock(input="phase", setpoint=360.0, gain_factor=-1.0)
            assert phase._turn_offset == 2
            assert output.pid.setpoint == pytest.approx(3 * PFD_VOLTS_PER_TURN)
            f_k = 100.0 * PFD_VOLTS_PER_TURN / (2 * np.pi)
            assert output.pid.p == pytest.approx(-output.p / f_k, rel=1e-3)
            assert output.pid.i == pytest.approx(-output.i / f_k, rel=1e-2)
            # a fraction of a turn cannot be a PFD setpoint
            with caplog.at_level(logging.WARNING):
                output.lock(input="phase", setpoint=90.0, gain_factor=-1.0)
            assert "whole turns only" in caplog.text
        finally:
            lockbox.unlock()
            output.setup(dc_gain=1.0, desired_unity_gain_frequency=100.0)
            phase.detector = phase.detector_options[0]

    def test_no_free_iq_does_not_raise(self, pll, caplog):
        """Loading a lockbox whose detector needs a busy IQ module must not fail."""
        lockbox = pll.lockbox
        phase = lockbox.inputs.phase
        phase._release_iq()
        pfd_iqs = [
            module
            for module in pll.iqs.all_modules
            if module.name not in pll.rp.fpga_profile.hardware.get("iq_cordic_modules", [])
        ]
        owners = {module.name: module.owner for module in pfd_iqs}
        try:
            for module in pfd_iqs:
                module.owner = module.owner or "test"
            with caplog.at_level(logging.ERROR):
                phase.detector = "pfd"
            assert "cannot reserve an IQ module" in caplog.text
            assert phase.signal() == "off"
            with pytest.raises(InsufficientResourceError):
                pll.iqs.pop("test", names=[module.name for module in pfd_iqs])
        finally:
            for module in pfd_iqs:
                module.owner = owners[module.name]
            phase.detector = phase.detector_options[0]

    def test_vco_output_needs_the_vco(self, pll, caplog):
        if "iq_vco" in pll.rp.fpga_profile.capabilities:
            pytest.skip("the FPGA profile has the IQ VCO")
        lockbox = pll.lockbox
        try:
            lockbox.classname = "VcoPll"
            output = pll.lockbox.outputs.vco
            assert type(output).__name__ == "VcoOutput"
            with caplog.at_level(logging.ERROR):
                pll.lockbox.sweep()
            assert "needs an FPGA profile with an IQ VCO" in caplog.text
            assert output.pid.output_direct == "off"
        finally:
            pll.lockbox.unlock()
            pll.lockbox.classname = "Pll"

    # offload: slow actuators that bring the fast output back to a target
    def test_offload_signals_are_optional(self, pll):
        """The offload signals are offered, not created, and the generic
        signals, whose model does not apply, are not offered."""
        lockbox = pll.lockbox
        assert list(lockbox.outputs.keys()) == ["frequency"]
        assert "OffloadInput" in lockbox.available_input_classes
        assert "OffloadOutput" in lockbox.available_output_classes
        assert "InputFromOutput" not in lockbox.available_input_classes
        assert "OutputSignal" not in lockbox.available_output_classes

    def test_offload_loop_gains(self, offload):
        """Within the bandwidth of the fast loop, the fast output compensates
        the frequency change of the slow one: the loop gain is
        -K_slow / K_fast [V/V], 50 for slow (-50 MHz/V offloading 1 MHz/V)
        and 10 for temperature (500 MHz/V offloading slow). The gains are
        designed as for an OutputSignal."""
        lockbox, _ = offload
        fast, slow, temperature = lockbox.outputs  # ModuleDict iteration: the modules
        assert (slow.p, slow.i) == pytest.approx((0.0, 50.0))
        assert (temperature.p, temperature.i) == pytest.approx((2.5, 5.0))
        fast.lock(input="phase", setpoint=360.0, gain_factor=-1.0)
        assert slow._external_loop_gain(lockbox.inputs.offload_fast, 0.0) == pytest.approx(50.0)
        slow.lock(input="offload_fast", setpoint=0.0, gain_factor=-1.0)
        assert slow.current_state == "lock"
        assert slow.pid.input == fast.pid.name
        assert slow.pid.p == pytest.approx(0.0, abs=1e-6)
        assert slow.pid.i == pytest.approx(-50.0 / 50.0, rel=1e-2)
        assert temperature._external_loop_gain(lockbox.inputs.offload_slow, 0.0) == pytest.approx(
            10.0
        )
        temperature.lock(input="offload_slow", setpoint=0.0, gain_factor=-1.0)
        assert temperature.pid.input == slow.pid.name
        assert temperature.pid.p == pytest.approx(-2.5 / 10.0, rel=1e-2)
        assert temperature.pid.i == pytest.approx(-5.0 / 10.0, rel=1e-2)

    def test_offload_target_and_is_locked(self, offload):
        """The PID setpoint is the target voltage of the fast output, not the
        stage setpoint, and follows its changes. An offload input is locked
        when the input of the fast output is locked at its setpoint."""
        lockbox, checked = offload
        fast, slow = lockbox.outputs.frequency, lockbox.outputs.slow
        offload_fast = lockbox.inputs.offload_fast
        offload_fast.target_voltage = 0.1
        fast.lock(input="phase", setpoint=360.0, gain_factor=-1.0)
        slow.lock(input="offload_fast", setpoint=12.0, gain_factor=-1.0)
        assert slow.pid.setpoint == pytest.approx(0.1, abs=1e-3)
        offload_fast.target_voltage = -0.2
        assert slow.pid.setpoint == pytest.approx(-0.2, abs=1e-3)
        assert offload_fast.is_locked()
        assert checked == [360.0]
        # through two offloads
        assert lockbox.inputs.offload_slow.is_locked()
        assert checked == [360.0, 360.0]
        fast.unlock()
        assert not offload_fast.is_locked()
        assert not lockbox.inputs.offload_slow.is_locked()

    def test_offload_stage(self, offload):
        """The offload is a stage after the phase lock: the fast output keeps
        its lock (lock_on 'ignore') while the slow one locks."""
        lockbox, checked = offload
        fast, slow, temperature = lockbox.outputs  # ModuleDict iteration: the modules
        saved_sequence = lockbox.sequence.setup_attributes
        lockbox.sequence = [
            {
                "input": "phase",
                "setpoint": 360.0,
                "gain_factor": -1.0,
                "outputs": {"frequency": {"lock_on": True}, "slow": {"lock_on": False}},
            },
            {
                "input": "offload_fast",
                "gain_factor": -1.0,
                "outputs": {"frequency": {"lock_on": "ignore"}, "slow": {"lock_on": True}},
            },
        ]
        try:
            assert lockbox.lock() in (True, False)  # the outputs of the fake board saturate
            assert lockbox.current_stage is lockbox.sequence[-1]
            assert (fast.current_state, slow.current_state) == ("lock", "lock")
            assert temperature.current_state == "unlock"
            assert getattr(temperature, "_pid", None) is None  # never used
            assert slow.pid.input == fast.pid.name
            assert lockbox.inputs.offload_fast.is_locked()
            assert checked[-1] == 360.0
        finally:
            lockbox.unlock()
            lockbox.sequence = saved_sequence

    def test_offload_refusals(self, offload, caplog):
        """An output whose loop model does not apply to the input logs why,
        and stays unlocked."""
        lockbox, _ = offload
        fast, slow, temperature = lockbox.outputs  # ModuleDict iteration: the modules

        def refused(output, input, reason):
            caplog.clear()
            with caplog.at_level(logging.ERROR):
                output.lock(input=input, setpoint=0.0, gain_factor=-1.0)
            assert f"does not lock on input {input}" in caplog.text
            assert reason in caplog.text
            return output.current_state == "unlock"

        assert refused(temperature, "offload_slow", "output slow is not in use")
        assert getattr(temperature, "_pid", None) is None
        fast.lock(input="phase", setpoint=360.0, gain_factor=-1.0)
        assert refused(slow, "phase", "locks on an OffloadInput")
        assert getattr(slow, "_pid", None) is None
        assert refused(slow, "offload_slow", "cannot offload itself")
        assert refused(fast, "offload_fast", "not a FrequencyOutput")
        assert fast.pid.p == 0 and fast.pid.i == 0
        fast.dc_gain = 0.0
        assert refused(slow, "offload_fast", "has no frequency gain")

    def test_offload_signals_survive_a_class_change(self, pll, offload):
        lockbox, _ = offload
        lockbox.inputs.offload_fast.target_voltage = 0.3
        inputs, outputs = list(lockbox.inputs.keys()), list(lockbox.outputs.keys())
        pll.lockbox.classname = "Lockbox"
        pll.lockbox.classname = "Pll"
        lockbox = pll.lockbox
        assert list(lockbox.inputs.keys()) == inputs
        assert list(lockbox.outputs.keys()) == outputs
        assert type(lockbox.outputs.slow) is OffloadOutput
        assert type(lockbox.inputs.offload_slow) is OffloadInput
        # restored after the output it reads
        assert lockbox.inputs.offload_slow.input_signal == "lockbox.outputs.slow"
        assert lockbox.inputs.offload_fast.target_voltage == pytest.approx(0.3)
        for stage in lockbox.sequence:
            assert list(stage.outputs.keys()) == outputs

    def test_offload_widget(self, offload):
        """The widget shows the added signals (it did not build for the Pll)."""
        lockbox, _ = offload
        widget = lockbox._create_widget()
        sleep(0.1)
        tabs = widget.all_sig_widget
        assert [tabs.tabText(index) for index in range(tabs.count())] == [
            "inputs",
            "frequency",
            "slow",
            "temperature",
            "+",
        ]
        assert list(tabs.inputs_widget.input_widgets) == ["phase", "offload_fast", "offload_slow"]

    def test_offload_of_the_vco(self, pll):
        """The LO follows the signal: an output that raises the frequency of
        the signal by 50 MHz/V raises the output of a 100 Hz/V VCO by
        5e5 V/V."""
        pll.lockbox.classname = "VcoPll"
        try:
            lockbox = pll.lockbox
            vco = lockbox.outputs.vco
            vco.setup(dc_gain=100.0, unit="Hz/V")
            slow = lockbox._add_output(OffloadOutput, name="slow")
            slow.setup(unit="MHz/V", dc_gain=50.0)
            offload_vco = lockbox._add_input(OffloadInput, name="offload_vco")
            offload_vco.input_signal = "lockbox.outputs.vco"
            assert vco.pid is not None  # reserved, as by the phase lock
            assert slow._external_loop_gain(offload_vco, 0.0) == pytest.approx(5e5)
        finally:
            lockbox = pll.lockbox
            if "offload_vco" in lockbox.inputs:
                lockbox._remove_input(lockbox.inputs.offload_vco)
            if "slow" in lockbox.outputs:
                lockbox._remove_output(lockbox.outputs.slow)
            pll.lockbox.classname = "Pll"


# --------------------------------------------------------------------------
# PLL models locking an oscillator emulated by iq0 (profiles with the IQ VCO)
# --------------------------------------------------------------------------
OSC_FREQUENCY = 100e3  # LO frequency of the lockbox
OSC_VCO_RANGE = 100.0  # Hz/V


@pytest.fixture
def oscillator(hardware_session):
    """iq0 plays an external oscillator: a 0.5 V sine on its DSP output, at
    OSC_FREQUENCY + offset, tuned by its VCO when vco_input is set. iq2, held
    by the network analyzer, is lent to the PFD detector."""
    profile = hardware_session.rp.fpga_profile
    if "iq_vco" not in profile.capabilities:
        pytest.skip(f"FPGA profile {profile.id!r} lacks capability iq_vco")
    pyrpl = hardware_session.pyrpl
    rp = pyrpl.rp
    osc, iq2 = rp.iq0, rp.iq2
    iq2_owner = iq2.owner
    _reset_lockbox(pyrpl)
    osc.owner = "oscillator"
    iq2.owner = None

    def start(offset, vco_input="off"):
        osc.setup(
            frequency=OSC_FREQUENCY + offset,
            amplitude=0.5,
            output_direct="off",
            input="off",
            output_signal="output_direct",
            gain=0,
            phase=0,
            acbandwidth=0,
            vco_input=vco_input,
            vco_range=OSC_VCO_RANGE,
            vco_on=vco_input != "off",
        )

    osc.start = start
    try:
        yield osc
    finally:
        _reset_lockbox(pyrpl)
        osc.vco_on = False
        osc.amplitude = 0
        osc.owner = None
        iq2.owner = iq2_owner


def _setup_pll(pyrpl, classname, detector=None, unity=100.0):
    """Lockbox classname locking the oscillator; detector None picks the
    first (best) detector of the FPGA profile."""
    pyrpl.lockbox.classname = classname
    lockbox = pyrpl.lockbox
    if detector is None:
        detector = lockbox.inputs.phase.detector_options[0]
    lockbox.setup(frequency=OSC_FREQUENCY, resonance_halfwidth=0.0)
    output = list(lockbox.outputs)[0]
    if classname == "Pll":
        output.setup(output_channel="pwm1", dc_gain=OSC_VCO_RANGE)
    else:
        output.dc_gain = OSC_VCO_RANGE
    output.setup(
        desired_unity_gain_frequency=unity,  # PI corner unity / 4
        sweep_amplitude=0.1,
        sweep_frequency=1.0,
        sweep_offset=0.0,
    )
    lockbox.default_sweep_output = output.name
    lockbox.inputs.phase.setup(
        input_signal="iq0", detector=detector, bandwidth=[1000, 1000], drive_amplitude=0
    )
    return lockbox, output


def _locked_phase(lockbox, setpoint, t=0.2):
    """Phase error [deg] of the locked input, averaged over t [s] of fresh
    samples (phase.mean may be the cached value read by is_locked)."""
    phase = lockbox.inputs.phase
    error = phase.stats(t=t)[0] - phase.expected_signal(setpoint)
    return error / phase.expected_slope(setpoint)


@pytest.mark.requires_fpga("iq_vco")
class TestPllOscillator:
    def test_pll_pulls_in_and_locks(self, hardware_session, oscillator):
        """The fixed-frequency PLL tunes the oscillator from 30 Hz away."""
        pyrpl = hardware_session.pyrpl
        lockbox, output = _setup_pll(pyrpl, "Pll")
        oscillator.start(30.0, vco_input=output.pid.name)
        lockbox.lock(setpoint=45.0)  # checks the lock before the pull-in
        assert _wait_for(lockbox.is_locked, timeout=5.0)
        assert _locked_phase(lockbox, 45.0) == pytest.approx(0.0, abs=2.0)
        # the PID compensates the offset of the oscillator
        offset = OSC_VCO_RANGE * pyrpl.rp.sampler.stats(output.pid.name, t=0.2)[0]
        assert offset == pytest.approx(-30.0, abs=0.1)

    def test_vco_pll_follows_a_signal(self, hardware_session, oscillator):
        """The VCO of the LO follows a signal 20 Hz above it."""
        pyrpl = hardware_session.pyrpl
        lockbox, output = _setup_pll(pyrpl, "VcoPll")
        oscillator.start(20.0)
        lockbox.lock(setpoint=-30.0)
        assert _wait_for(lockbox.is_locked, timeout=5.0)
        assert lockbox.inputs.phase.iq.vco_on
        assert _locked_phase(lockbox, -30.0) == pytest.approx(0.0, abs=2.0)
        offset = OSC_VCO_RANGE * pyrpl.rp.sampler.stats(output.pid.name, t=0.2)[0]
        assert offset == pytest.approx(20.0, abs=0.1)
        lockbox.unlock()
        assert lockbox.inputs.phase.iq.vco_on  # until the output is disconnected
        pyrpl.lockbox.classname = "Pll"
        assert not pyrpl.rp.iq1.vco_on and not pyrpl.rp.iq2.vco_on

    def test_cordic_gain_locks_far_from_zero(self, hardware_session, oscillator):
        """With cordic_gain 16, the detector covers +-45 deg around the
        setpoint: the phase register of the IQ module centers it on -100 deg
        (test_iq_cordic_gain_and_phase_register checks the sign of that
        register). The lock point is the same as with gain 1."""
        pyrpl = hardware_session.pyrpl
        if "iq_cordic_gain" not in pyrpl.rp.fpga_profile.capabilities:
            pytest.skip("FPGA profile lacks capability iq_cordic_gain")
        lockbox, output = _setup_pll(pyrpl, "VcoPll")
        phase = lockbox.inputs.phase
        oscillator.start(20.0)
        try:
            lockbox.lock(setpoint=-100.0)
            assert _wait_for(lockbox.is_locked, timeout=5.0)
            assert _locked_phase(lockbox, -100.0) == pytest.approx(0.0, abs=2.0)
            reference = phase.iq.cordic_phase + phase._center  # turns, gain 1
            phase.cordic_gain = 16
            lockbox.lock(setpoint=-100.0)
            assert _wait_for(lockbox.is_locked, timeout=5.0)
            assert phase.iq.cordic_gain == 16
            assert phase.iq.phase == pytest.approx(100.0, abs=0.1)
            assert _locked_phase(lockbox, -100.0) == pytest.approx(0.0, abs=0.2)
            # same phase between the oscillator and the LO as at gain 1, whatever
            # the number of turns counted before each lock
            locked = phase.iq.cordic_phase + phase._center
            difference = (locked - reference + 0.5) % 1.0 - 0.5
            assert 360.0 * difference == pytest.approx(0.0, abs=2.0)
            offset = OSC_VCO_RANGE * pyrpl.rp.sampler.stats(output.pid.name, t=0.2)[0]
            assert offset == pytest.approx(20.0, abs=0.1)
        finally:
            phase.cordic_gain = 1

    def test_quadrature_calibration_and_lock(self, hardware_session, oscillator):
        pyrpl = hardware_session.pyrpl
        lockbox, output = _setup_pll(pyrpl, "Pll", "quadrature")
        lockbox.inputs.phase.quadrature_phase = 0.0
        oscillator.start(3.0, vco_input=output.pid.name)
        lockbox.inputs.phase.calibrate(timeout_min=20)
        # the demodulated amplitude of the 0.5 V sine
        assert lockbox.inputs.phase.calibration_data.amplitude == pytest.approx(0.25, rel=0.1)
        lockbox.lock(setpoint=0.0)
        assert _wait_for(lockbox.is_locked, timeout=5.0)
        assert _locked_phase(lockbox, 0.0) == pytest.approx(0.0, abs=2.0)

    def test_pfd_pulls_in_a_frequency_offset(self, hardware_session, oscillator):
        """The PFD counts the turns: it pulls in an offset of many loop
        bandwidths (the PID gain limits the bandwidth to a few Hz here)."""
        pyrpl = hardware_session.pyrpl
        lockbox, output = _setup_pll(pyrpl, "Pll", "pfd", unity=2.0)
        oscillator.start(30.0, vco_input=output.pid.name)
        lockbox.lock(setpoint=0.0)
        # is_locked as soon as the count reaches the lock point: the PID
        # integrator, the frequency correction, settles in a few seconds
        assert _wait_for(lockbox.is_locked, timeout=15.0)
        pid = output.pid
        assert _wait_for(lambda: abs(OSC_VCO_RANGE * pid.ival + 30.0) < 0.1, timeout=10.0)
        # locked in phase: the count stays within a count of the lock point
        phase = lockbox.inputs.phase
        for _ in range(5):
            sleep(0.2)
            assert abs(phase._read_signal() - pid.setpoint) <= 1.5 * PFD_VOLTS_PER_TURN
        offset = OSC_VCO_RANGE * pyrpl.rp.sampler.stats(pid.name, t=0.5)[0]
        assert offset == pytest.approx(-30.0, abs=0.1)

    def test_offload_of_the_vco(self, hardware_session, oscillator):
        """The VCO of the LO follows a signal 20 Hz above it, and an
        OffloadOutput, which tunes the oscillator, brings the VCO back to the
        LO frequency (its target, 0 V) while the phase stays locked."""
        pyrpl = hardware_session.pyrpl
        lockbox, vco = _setup_pll(pyrpl, "VcoPll")
        saved_sequence = lockbox.sequence.setup_attributes
        slow = lockbox._add_output(OffloadOutput, name="slow")
        offload = lockbox._add_input(OffloadInput, name="offload")
        try:
            slow.setup(
                output_channel="pwm1",
                unit="Hz/V",
                dc_gain=OSC_VCO_RANGE,
                desired_unity_gain_frequency=2.0,
                analog_filter_cutoff=0.0,
            )
            offload.setup(input_signal="lockbox.outputs.vco", target_voltage=0.0)
            lockbox.sequence = [
                {
                    "input": "phase",
                    "setpoint": -30.0,
                    "gain_factor": -1.0,
                    "duration": 0.5,
                    "outputs": {"vco": {"lock_on": True}, "slow": {"lock_on": False}},
                },
                {
                    "input": "offload",
                    "gain_factor": -1.0,
                    "outputs": {"vco": {"lock_on": "ignore"}, "slow": {"lock_on": True}},
                },
            ]
            oscillator.start(20.0, vco_input=slow.pid.name)
            lockbox.lock()
            # is_locked of the offload input: the phase, at the setpoint of its lock
            assert _wait_for(lockbox.is_locked, timeout=5.0)
            sampler = pyrpl.rp.sampler
            assert _wait_for(
                lambda: abs(OSC_VCO_RANGE * sampler.stats(vco.pid.name, t=0.1)[0]) < 0.2,
                timeout=5.0,
            )
            assert OSC_VCO_RANGE * sampler.stats(slow.pid.name, t=0.2)[0] == pytest.approx(
                -20.0, abs=0.2
            )
            assert lockbox.is_locked()
            assert _locked_phase(lockbox, -30.0) == pytest.approx(0.0, abs=2.0)
        finally:
            # the VcoPll keeps its settings for the next tests
            lockbox = pyrpl.lockbox
            lockbox.unlock()
            lockbox.sequence = saved_sequence
            lockbox._remove_input(lockbox.inputs.offload)
            lockbox._remove_output(lockbox.outputs.slow)
