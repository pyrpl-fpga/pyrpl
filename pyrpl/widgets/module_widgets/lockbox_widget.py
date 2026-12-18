"""
The Lockbox widget is used to produce a control signal to make a system's
output follow a specified setpoint. The system has to behave linearly around
the setpoint, which is the case for many systems. The key parts of the widget are:

*	General controls: "classname" selects a particular Lockbox class from the
        ones defined in lockbox/models folder, and will determine the overall
        behaviour of the lockbox. "Calibrate all inputs" performs a sweep and uses
        acquired data to calibrate parameters relevant for the selected Lockbox
        class. Before attempting to lock, it's recommendable, and sometimes even
        mandatory, to press this button.

        Each class keeps its own settings (inputs, outputs, stages, model
        parameters and calibrations): selecting another class stores the
        settings of the current one in the config file, and selecting it again
        restores them. When the class changes, the lock stops, the PIDs and
        IQ modules of the former class are disconnected from the analog
        outputs, and the inputs of other modules that listened to its signals
        are switched off.

*	Stages: In many situations, it might be desirable to start locking the
        system with a certain set of locking parameters, and once this has been
        achieved, switch to a different set with possibly a different signal.
        For example, when locking a Fabry–Pérot interferometer, the first
        stage might be locking on the side of a transmission fringe, and later
        transferring to locking on-resonance with Pound-Drever-Hall input
        signal. It is possible to have as many stages as necessary, and they
        will be executed sequentially.

*	Stage settings: each stage has its own
        setpoint (whose units can be chosen in the general setting setpoint_unit)
        and a gain factor (a premultiplier to account for desired gain differences
        among different stages). In addition, based on the state of the "lock on"
        tri-state checkbox, a stage can enable (checkbox checked), disable
        (checkbox disabled) or leave unaffected  (checkbox greyed out) the
        locking state when the stage is activated. The checkbox and field "reset
        offset" determine whether the lockbox should reset its output to a certain
        level when this stage is reached. While the lockbox is locked, changes
        to the last stage (e.g. its gain factor) apply immediately, without
        restarting the sequence.

        Sign of the gain factor: the Red Pitaya PID computes
        error = input - setpoint, and the lockbox does not compensate this
        sign (the convention is kept so that existing configurations keep
        working). If the output's dc_gain and the input calibration describe
        the system with the correct signs, a stage locks with a negative gain
        factor. A positive gain factor then gives positive feedback: the
        output runs to its limit, or the lock lands on a mirror point (the
        other side of a fringe, or a sideband zero crossing of a PDH signal).

*	Inputs and outputs: the PI parameters, together with limits, unit
        conversions and so on, are set in these tabs. An output reserves a
        PID, and connects it to its output channel, only when the lockbox
        first sweeps, locks or sets its offset: a lockbox that is never used
        drives nothing, and its PIDs remain available to other modules.

*	Gain optimizer: while the lockbox is locked, "start" alternately raises
        and lowers the gain factor of the last stage by "amplitude", measures
        the rms of its error signal, and moves the gain factor towards the
        minimum of the rms ("unity_gain_frequency" sets the speed). "stop"
        keeps the optimized gain factor; a lost lock also stops it.
        "measure_lock_error" records the error signal of the last stage with
        the scope and plots its noise density in setpoint_unit/sqrt(Hz);
        "lock_error" shows its mean over the band [error_band_start,
        error_band_stop] and the rms in that band.

The lockbox module is completely customizable and allows to implement complex
locking logic by inheriting the "Lockbox" class and adding the new class into
lockbox/models. For example, below is an end-to-end locking scenario for a
Fabry–Pérot interferometer that uses the included "FabryPerot" class:

You should start the lockbox module and first select the model class to
FabryPerot. Then continue to configure first the outputs and inputs, filling
in the information as good as possible. Critical fields are:

*	Wavelength (in SI units)
*	Outputs: configure the piezo output in the folding menu of inputs/outputs:

        * Select which output (out1 or out2) is the piezo connected to.
        * If it is the default_sweep_output, set the sweep parameters
        * Fill in the cutoff frequency if there is an analog low-pass filter behind
          the redpitaya, and start with a unity-gain frequency of 10 Hz.
        * Give an estimate on the displacement in meters per Volt or Hz per Volt
          (the latter being the obtained resonance frequency shift per volt at the Red
          Pitaya output), you ensure that the specified unit-gain is the one that
          Red Pitaya is able to set.


* 	Inputs:

        * Set transmission input to "in1" for example.
        * If PDH is used, set PDH input parameters to the same parameters as you
          have in the IQ configuration. Lockbox takes care of the setting, and is
          able to compute gains and slopes automatically

* 	Make sure to click "Sweep" and test whether a proper sweep is performed,
        and "Calibrate" to get the right numbers on the y-axis for the plotted
        input error signals

*	At last, configure the locking sequence:

        * Each stage sleeps for "duration" in seconds after setting the desired gains.
        * The first stage should be used to reset all offsets to either +1 or -1
          Volts, and wait for 10 ms or so (depending on analog lowpass filters)
        * Next stage is usually a "drift" stage, where you lock at a detuning of
          +/- 1 or +/- 2 bandwidths, possibly with a gain_factor below 1. make sure
          you enable the checkbox "lock enabled" for the piezo output here **by
          clicking twice on it** (it is actually a 3-state checkbox, see the
          information on the 1-click state when hovering over it). When you enable
          the locking sequence by clicking on lock, monitor the output voltage with a
          running scope, and make sure that this drift state actually makes the output voltage
          swing upwards. Otherwise, swap the sign of the setpoint / or the initial
          offset of the piezo output. Leave enough time for this stage to catch on to
          the side of a resonance.
        * Next stages can be adapted to switch to other error signals, modify
          setpoints and gains and so on.



"""

import asyncio

import numpy as np
import pyqtgraph as pg
from qtpy import QtCore, QtWidgets

from ... import APP
from ...async_utils import ensure_future
from ...pyrpl_utils import get_base_module_class
from ..attribute_widgets import ComboBox
from .base_module_widget import ModuleWidget, ReducedModuleWidget


def confirm_removal(parent, signal_type, name, details, on_yes):
    """
    Asks whether to remove the input or output name from the lockbox, and
    calls on_yes() if the user answers Yes (No is the default answer). The
    question does not block, like AddSignalDialog; returns the message box.
    """
    box = QtWidgets.QMessageBox(
        QtWidgets.QMessageBox.Question,
        f"Remove {signal_type}",
        f"Remove the {signal_type} {name} from the lockbox?",
        QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
        parent,
    )
    box.setInformativeText(details)
    box.setDefaultButton(QtWidgets.QMessageBox.No)

    def finished(_result):
        if box.clickedButton() is box.button(QtWidgets.QMessageBox.Yes):
            on_yes()

    box.finished.connect(finished)
    box.open()
    return box


class AddSignalDialog(QtWidgets.QDialog):
    """Dialog to choose the name and type of input or output to add."""

    def __init__(self, parent, signal_type, options, suggested_name, existing_names, callback):
        """
        callback: called with (name, selected class) when the user clicks Ok,
                  or with (None, None) if cancelled.
        """
        super().__init__(parent)
        self.setWindowTitle(f"Add {signal_type}")
        self.signal_type = signal_type
        self.existing_names = set(existing_names)
        self.callback = callback

        layout = QtWidgets.QVBoxLayout(self)

        layout.addWidget(QtWidgets.QLabel(f"{signal_type.capitalize()} name:"))
        self.name_edit = QtWidgets.QLineEdit(suggested_name)
        self.name_edit.selectAll()
        layout.addWidget(self.name_edit)

        layout.addWidget(QtWidgets.QLabel(f"Choose {signal_type} type:"))

        self.combo = ComboBox()
        for name, cls in options.items():
            self.combo.addItem(name, cls)
        layout.addWidget(self.combo)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self._on_reject)
        layout.addWidget(buttons)

    def _on_accept(self):
        name = str(self.name_edit.text()).strip()
        if not name:
            QtWidgets.QMessageBox.warning(
                self, "Invalid name", f"Please enter a {self.signal_type} name."
            )
            return
        if name in self.existing_names:
            QtWidgets.QMessageBox.warning(
                self,
                "Name already exists",
                f"A {self.signal_type} named '{name}' already exists.",
            )
            return
        self.callback(name, self.combo.currentData())
        self.accept()

    def _on_reject(self):
        self.callback(None, None)
        self.reject()


class AnalogTfDialog(QtWidgets.QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.parent = parent
        self.module = self.parent.module
        self.setWindowTitle(f"Analog transfer function for output {self.module.name}")
        self.lay_v = QtWidgets.QVBoxLayout(self)
        self.lay_h = QtWidgets.QHBoxLayout()
        self.ok = QtWidgets.QPushButton("Ok")
        self.lay_h.addWidget(self.ok)
        self.ok.clicked.connect(self.validate)
        self.cancel = QtWidgets.QPushButton("Cancel")
        self.lay_h.addWidget(self.cancel)
        self.group = QtWidgets.QButtonGroup()
        self.flat = QtWidgets.QRadioButton("Flat response")
        self.filter = QtWidgets.QRadioButton(
            'Analog low-pass filter (as in "Pid control/assisted design/actuator cut-off")'
        )
        self.curve = QtWidgets.QRadioButton("User-defined curve")
        self.group.addButton(self.flat)
        self.group.addButton(self.filter)
        self.group.addButton(self.curve)

        self.lay_v.addWidget(self.flat)
        self.lay_v.addWidget(self.filter)
        self.lay_v.addWidget(self.curve)
        self.label = QtWidgets.QLabel("Curve #")
        self.line = QtWidgets.QLineEdit("coucou")

        self.lay_line = QtWidgets.QHBoxLayout()
        self.lay_v.addLayout(self.lay_line)
        self.lay_v.addWidget(self.line)
        self.lay_line.addStretch(1)
        self.lay_line.addWidget(self.label)
        self.lay_line.addWidget(self.line, stretch=10)
        self.lay_v.addSpacing(20)
        self.lay_v.addLayout(self.lay_h)
        self.curve.toggled.connect(self.change_visibility)
        {"flat": self.flat, "filter": self.filter, "curve": self.curve}[
            self.module.tf_type
        ].setChecked(True)

        self.line.setText(str(self.module.tf_curve))
        self.line.textEdited.connect(lambda: self.line.setStyleSheet(""))
        self.cancel.clicked.connect(self.reject)
        self.curve_id = None
        self.res = None

    def change_visibility(self, checked):
        for widget in self.label, self.line:
            widget.setEnabled(checked)

    def validate(self):
        self.line.setStyleSheet("")
        if self.flat.isChecked():
            self.res = "flat"
            self.accept()
        if self.filter.isChecked():
            self.res = "filter"
            self.accept()
        if self.curve.isChecked():
            try:
                curve_id = int(str(self.line.text()))
            except (TypeError, ValueError):
                self.line.setStyleSheet("background-color:red;")
            else:
                self.res = "curve"
                self.curve_id = curve_id
                self.accept()

    def get_type_number(self):
        accept = self.exec_()
        return accept, self.res, self.curve_id


class AnalogTfSpec(QtWidgets.QWidget):
    """
    A button + label that allows to display and change the transfer function specification
    """

    def __init__(self, parent):
        super().__init__(parent)
        self.parent = parent
        self.module = self.parent.module
        self.layout = QtWidgets.QVBoxLayout(self)
        self.label = QtWidgets.QLabel("Analog transfer function")
        self.layout.addWidget(self.label)
        self.button = QtWidgets.QPushButton("Change...")
        self.layout.addWidget(self.button)
        self.button.clicked.connect(self.change)
        self.dialog = AnalogTfDialog(self)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.change_analog_tf()

    def change(self, ev):
        accept, typ, number = self.dialog.get_type_number()
        if accept:
            if typ == "curve":
                self.module.tf_curve = number
            self.module.tf_type = typ
            self.change_analog_tf()

    def change_analog_tf(self):
        typ = self.module.tf_type
        try:
            txt = {"flat": "flat", "filter": "low-pass", "curve": "user curve"}[typ]
        except KeyError:
            txt = typ
        if typ == "curve":
            txt += " #" + str(self.module.tf_curve)
        self.button.setText(txt)


class MainOutputProperties(QtWidgets.QGroupBox):
    def __init__(self, parent):
        super().__init__(parent)
        self.parent = parent
        self.module = self.parent.module
        aws = self.parent.attribute_widgets
        self.layout = QtWidgets.QHBoxLayout(self)
        self.leftlayout = QtWidgets.QVBoxLayout()
        self.rightlayout = QtWidgets.QVBoxLayout()
        self.layout.addLayout(self.leftlayout)
        self.layout.addLayout(self.rightlayout)
        self.v1 = QtWidgets.QHBoxLayout()
        self.v2 = QtWidgets.QHBoxLayout()
        self.leftlayout.addLayout(self.v2)
        self.leftlayout.addLayout(self.v1)
        self.dcgain = aws["dc_gain"]
        self.v1.addWidget(self.dcgain)
        self.dcgain.label.setText("analog DC-gain")
        self.v1.addWidget(aws["unit"])
        aws["dc_gain"].set_log_increment()
        self.v2.addWidget(aws["output_channel"])
        # self.v2.addWidget(aws["tf_type"])
        self.button_tf = AnalogTfSpec(self)
        self.v2.addWidget(self.button_tf)
        # aws['tf_curve'].hide()
        self.setTitle("Main settings")
        for v in self.v1, self.v2:
            v.setSpacing(9)
        self.rightlayout.addWidget(aws["max_voltage"])
        self.rightlayout.addWidget(aws["min_voltage"])

    def change_analog_tf(self):
        self.button_tf.change_analog_tf()


class SweepOutputProperties(QtWidgets.QGroupBox):
    def __init__(self, parent):
        super().__init__(parent)
        self.parent = parent
        aws = self.parent.attribute_widgets
        self.layout = QtWidgets.QHBoxLayout(self)
        self.v1 = QtWidgets.QVBoxLayout()
        self.layout.addLayout(self.v1)
        self.v2 = QtWidgets.QVBoxLayout()
        self.layout.addLayout(self.v2)
        self.v1.addWidget(aws["sweep_frequency"])
        self.v1.addWidget(aws["sweep_amplitude"])
        self.v2.addWidget(aws["sweep_offset"])
        self.v2.addWidget(aws["sweep_waveform"])
        self.setTitle("Sweep parameters")


class WidgetManual(QtWidgets.QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.parent = parent
        self.layout = QtWidgets.QVBoxLayout(self)
        self.pv1 = QtWidgets.QVBoxLayout()
        self.pv2 = QtWidgets.QVBoxLayout()
        self.layout.addLayout(self.pv1)
        self.layout.addLayout(self.pv2)
        self.p = parent.parent.attribute_widgets["p"]
        self.i = parent.parent.attribute_widgets["i"]

        self.p.label.setText("proportional gain (1)")
        self.i.label.setText("integral unity-gain (Hz)")
        # self.p.label.setFixedWidth(24)
        # self.i.label.setFixedWidth(24)
        # self.p.adjustSize()
        # self.i.adjustSize()
        for prop in self.p, self.i:
            prop.widget.set_log_increment()
        self.pv1.addWidget(self.p)
        self.pv2.addWidget(self.i)
        # self.i.label.setMinimumWidth(6)


class WidgetAssisted(QtWidgets.QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.parent = parent
        self.layout = QtWidgets.QVBoxLayout(self)
        self.v1 = QtWidgets.QVBoxLayout()
        self.v2 = QtWidgets.QVBoxLayout()
        self.layout.addLayout(self.v1)
        self.layout.addLayout(self.v2)
        self.desired = parent.parent.attribute_widgets["desired_unity_gain_frequency"]
        self.desired.label.setText("unity-gain-frequency (Hz) ")
        self.desired.set_log_increment()
        self.analog_filter = parent.parent.attribute_widgets["analog_filter_cutoff"]
        self.analog_filter.label.setText("actuator cut-off frequency (Hz)")
        # self.analog_filter.set_horizontal()
        # self.analog_filter.layout_v.setSpacing(0)
        # self.analog_filter.layout_v.setContentsMargins(0, 0, 0, 0)
        # self.analog_filter.set_max_cols(2)
        self.v1.addWidget(self.desired)
        self.v2.addWidget(self.analog_filter)


class WidgetDerivative(QtWidgets.QWidget):
    """Derivative settings shared by manual and assisted PID design."""

    def __init__(self, parent):
        super().__init__(parent)
        self.layout = QtWidgets.QVBoxLayout(self)
        attributes = parent.parent.attribute_widgets
        self.d = attributes["d"]
        self.ratio = attributes["derivative_filter_ratio"]
        self.d.label.setText("derivative unity-gain (Hz)")
        self.ratio.label.setText("derivative roll-off ratio")
        self.d.widget.set_log_increment()
        self.layout.addWidget(self.d)
        self.layout.addWidget(self.ratio)
        self.layout.setSpacing(0)
        self.layout.setContentsMargins(0, 0, 0, 0)


class PidProperties(QtWidgets.QGroupBox):
    def __init__(self, parent):
        super().__init__(parent)
        self.parent = parent
        self.module = self.parent.module
        self.layout = QtWidgets.QHBoxLayout(self)
        self.v2 = QtWidgets.QVBoxLayout()
        self.layout.addLayout(self.v2)
        self.v1 = QtWidgets.QVBoxLayout()
        self.layout.addLayout(self.v1)
        self.v3 = QtWidgets.QVBoxLayout()
        self.layout.addLayout(self.v3)

        self.radio_group = QtWidgets.QButtonGroup()
        self.manual = QtWidgets.QRadioButton("manual design")
        self.assisted = QtWidgets.QRadioButton("assisted design")
        self.radio_group.addButton(self.manual)
        self.radio_group.addButton(self.assisted)
        self.assisted.toggled.connect(self.toggle_mode)
        # only one button of the group must be connected
        # self.manual.toggled.connect(self.toggle_mode)

        self.manual_widget = WidgetManual(self)
        self.v1.addWidget(self.manual)
        self.v1.addWidget(self.manual_widget)
        # self.col3.addWidget(aws["tf_filter"])

        self.assisted_widget = WidgetAssisted(self)
        self.v2.insertWidget(0, self.assisted)
        self.v2.addWidget(self.assisted_widget)
        self.v2.addStretch(5)

        self.derivative_widget = WidgetDerivative(self)
        self.v3.addWidget(self.derivative_widget)
        self.v3.addStretch(5)
        self.derivative_widget.setVisible(self.module.derivative_available)

        self.setTitle("Pid control")

        for v in (self.v1, self.v2, self.v3, self.layout):
            v.setSpacing(0)
            v.setContentsMargins(5, 1, 0, 0)

    def toggle_mode(self):  # manual vs assisted design button clicked
        if self.manual.isChecked():
            self.module.assisted_design = False
        else:
            self.module.assisted_design = True
        self.update_assisted_design()

    def update_assisted_design(self):
        """
        Does what must be done when manual/assisted design radio button was clicked
        """
        assisted_on = self.module.assisted_design
        self.blockSignals(True)
        try:
            self.manual.setChecked(not assisted_on)
            self.assisted.setChecked(assisted_on)
            self.manual_widget.setEnabled(not assisted_on)
            self.assisted_widget.setEnabled(assisted_on)
        finally:
            self.blockSignals(False)


class PostFiltering(QtWidgets.QGroupBox):
    def __init__(self, parent):
        super().__init__(parent)
        self.parent = parent
        aws = self.parent.attribute_widgets
        self.layout = QtWidgets.QVBoxLayout(self)

        aws = self.parent.attribute_widgets
        self.layout.addWidget(aws["additional_filter"])

        self.mod_layout = QtWidgets.QHBoxLayout()
        self.mod_layout.addWidget(aws["extra_module"])
        self.mod_layout.addWidget(aws["extra_module_state"])
        self.layout.addLayout(self.mod_layout)
        self.layout.setSpacing(12)

        self.setTitle("Pre-filtering before PID")


class OutputSignalWidget(ModuleWidget):
    @property
    def name(self):
        return self.module.name

    @name.setter
    def name(self, value):
        # name is read-only
        pass

    def change_analog_tf(self):
        self.main_props.change_analog_tf()

    def init_gui(self):
        # self.main_layout = QtWidgets.QVBoxLayout()
        # self.setLayout(self.main_layout)
        self.init_main_layout(orientation="vertical")
        self.init_attribute_layout()
        for widget in self.attribute_widgets.values():
            self.main_layout.removeWidget(widget)
        self.upper_layout = QtWidgets.QHBoxLayout()
        self.main_layout.addLayout(self.upper_layout)
        self.col1 = QtWidgets.QVBoxLayout()
        self.col2 = QtWidgets.QVBoxLayout()
        self.col3 = QtWidgets.QVBoxLayout()
        self.col4 = QtWidgets.QVBoxLayout()
        self.upper_layout.addStretch(1)
        self.upper_layout.addLayout(self.col1)
        self.upper_layout.addStretch(1)
        self.upper_layout.addLayout(self.col2)
        self.upper_layout.addStretch(1)
        self.upper_layout.addLayout(self.col3)
        self.upper_layout.addStretch(1)
        self.upper_layout.addLayout(self.col4)
        self.upper_layout.addStretch(1)

        self.main_props = MainOutputProperties(self)
        self.col1.addWidget(self.main_props)
        self.col1.addStretch(5)

        self.sweep_props = SweepOutputProperties(self)
        self.col2.addWidget(self.sweep_props)
        self.col2.addStretch(5)

        self.pid_props = PidProperties(self)
        self.pid_props.update_assisted_design()
        self.col3.addWidget(self.pid_props)

        self.col3.addStretch(5)

        self.post_props = PostFiltering(self)
        self.col4.addWidget(self.post_props)

        self.col4.addStretch(5)

        self.win = pg.GraphicsLayoutWidget(title="Amplitude")
        self.win_phase = pg.GraphicsLayoutWidget(title="Phase")
        self.plot_item = self.win.addPlot(title="Magnitude (dB)")
        self.plot_item_phase = self.win_phase.addPlot(title="Phase (deg)")
        self.plot_item.showGrid(y=True, x=True, alpha=1.0)
        self.plot_item_phase.showGrid(y=True, x=True, alpha=1.0)

        self.plot_item_phase.setXLink(self.plot_item)

        self.curve = self.plot_item.plot(pen="y")
        self.curve_phase = self.plot_item_phase.plot(pen=None, symbol="o", symbolSize=1)

        self.plot_item.setLogMode(x=True, y=True)
        self.plot_item_phase.setLogMode(x=True, y=None)
        self.curve.setLogMode(True, True)
        self.curve_phase.setLogMode(True, None)

        self.plotbox = QtWidgets.QGroupBox(self)
        self.plotbox.layout = QtWidgets.QVBoxLayout(self.plotbox)
        self.plotbox.setTitle("Complete open-loop transfer function (V/V)")
        self.plotbox.layout.addWidget(self.win)
        self.plotbox.layout.addWidget(self.win_phase)
        self.main_layout.addWidget(self.plotbox)
        # settings that an output class inherits but does not use
        for name in getattr(self.module, "_hidden_gui_attributes", ()):
            if name in self.attribute_widgets:
                self.attribute_widgets[name].hide()
        self.update_transfer_function()

    def update_transfer_function(self):
        """
        Updates the transfer function curve of the output.
        """
        freqs = self.module.tf_freqs()
        curve = self.module.transfer_function(freqs)
        abs_curve = abs(curve)
        if max(abs_curve) > 0:  # python 2 crashes when plotting zeros in log_mode
            self.curve.setData(freqs, abs_curve)
            self.curve_phase.setData(freqs, 180.0 / np.pi * np.angle(curve))


class LockboxInputWidget(ModuleWidget):
    """
    A widget to represent a single lockbox input
    """

    calibration_finished = QtCore.Signal(object)

    def init_gui(self):
        # self.main_layout = QtWidgets.QVBoxLayout(self)
        self.init_main_layout(orientation="vertical")
        self.init_attribute_layout()

        self.win = pg.GraphicsLayoutWidget(title="Expected signal")
        self.plot_item = self.win.addPlot(title="Expected " + self.module.name)
        self.plot_item.showGrid(y=True, x=True, alpha=1.0)
        self.curve = self.plot_item.plot(pen="y")
        self.curve_slope = self.plot_item.plot(pen=pg.mkPen("b", width=5))
        self.symbol = self.plot_item.plot(pen="b", symbol="o")
        self.main_layout.addWidget(self.win)
        self.button_calibrate = QtWidgets.QPushButton("Calibrate")
        self.main_layout.addWidget(self.button_calibrate)
        self.button_calibrate.clicked.connect(self._run_calibrate)
        self.calibration_finished.connect(self._finish_calibration)
        self._calibrate_future = None
        self.input_calibrated()

    def _run_calibrate(self):
        """
        Run calibration from a Qt slot as an async task to avoid blocking
        nested event loops in click callbacks.
        """
        if self._calibrate_future is not None and not self._calibrate_future.done():
            self.module._logger.warning(
                "Calibration already running for lockbox input '%s'. Ignoring click.",
                self.module.name,
            )
            return
        self.button_calibrate.setEnabled(False)
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            try:
                self.module.calibrate()
            except Exception as exc:
                self.module._logger.error(
                    "Calibration failed for lockbox input '%s'.",
                    self.module.name,
                    exc_info=(type(exc), exc, exc.__traceback__),
                )
            finally:
                self.button_calibrate.setEnabled(True)
            return
        self._calibrate_future = ensure_future(self.module.calibrate_async(), force_background=True)
        self._calibrate_future.add_done_callback(self._calibrate_done)

    def _calibrate_done(self, future):
        # concurrent.futures callbacks run in the notebook worker. A Qt signal
        # safely queues the UI update onto the widget's owning thread.
        self.calibration_finished.emit(future)

    def _finish_calibration(self, future):
        self.button_calibrate.setEnabled(True)
        if future.cancelled():
            return
        exc = future.exception()
        if exc is not None:
            self.module._logger.error(
                "Calibration failed for lockbox input '%s'.",
                self.module.name,
                exc_info=(type(exc), exc, exc.__traceback__),
            )

    def hide_lock(self):
        self.curve_slope.setData([], [])
        self.symbol.setData([], [])
        self.plot_item.enableAutoRange(enable=True)

    def show_lock(self, stage):
        setpoint = stage.setpoint
        signal = self.module.expected_signal(setpoint)
        slope = self.module.expected_slope(setpoint)
        dx = self.module.lockbox.is_locked_threshold
        self.plot_item.enableAutoRange(enable=False)
        self.curve_slope.setData(
            [setpoint - dx, setpoint + dx], [signal - slope * dx, signal + slope * dx]
        )
        self.symbol.setData([setpoint], [signal])
        self.module._logger.debug("show_lock with sp %f, signal %f", setpoint, signal)

    def input_calibrated(self, input=None):
        # if input is None, input associated with this widget is used
        if input is None:
            input = self.module
        y = input.expected_signal(input.plot_range)
        self.curve.setData(input.plot_range, y)
        input._logger.debug(
            "Updated widget for input %s to show GUI display of expected signal (min at %f)!",
            input.name,
            input.expected_signal(0),
        )


class InputsWidget(QtWidgets.QWidget):
    """
    A widget to represent all input signals on the same tab
    """

    name = "inputs"

    def __init__(self, all_sig_widget):
        self.all_sig_widget = all_sig_widget
        self.lb_widget = self.all_sig_widget.lb_widget
        super().__init__(all_sig_widget)
        self.layout = QtWidgets.QHBoxLayout(self)
        self.input_widgets = dict()
        self.input_containers = dict()
        # self.layout.addStretch(1)
        for signal in self.lb_widget.module.inputs:
            self.add_input(signal)
        # self.layout.addStretch(1)

    def remove_clicked(self, input):
        """Removes the input after the user confirms."""
        self._confirm_box = confirm_removal(
            self,
            "input",
            input.name,
            "Its settings and calibration are deleted from the configuration file.",
            lambda: self.lb_widget.module._remove_input(input),
        )

    def remove_input(self, input):
        container = self.input_containers.pop(input.name, None)
        self.input_widgets.pop(input.name, None)
        if container:
            container.hide()
            container.deleteLater()

    def add_input(self, input):
        widget = input._create_widget()
        self.input_widgets[input.name] = widget
        # wrap in a container with a remove button at the top
        container = QtWidgets.QWidget()
        vlay = QtWidgets.QVBoxLayout(container)
        vlay.setContentsMargins(0, 0, 0, 0)

        btn_remove = QtWidgets.QPushButton(f"x Remove {input.name}")
        btn_remove.setMaximumHeight(20)
        # capture input by default arg to avoid closure issues
        btn_remove.clicked.connect(lambda checked, inp=input: self.remove_clicked(inp))

        vlay.addWidget(btn_remove)
        vlay.addWidget(widget)
        self.input_containers[input.name] = container
        self.layout.addWidget(container, stretch=3)

    def input_calibrated(self, inputs):
        for input in inputs:
            if input.name in self.input_widgets:
                self.input_widgets[input.name].input_calibrated()


class PlusTab(QtWidgets.QWidget):
    name = "+"


class MyTabBar(QtWidgets.QTabBar):
    def tabSizeHint(self, index):
        """
        Tab '+' and 'inputs' are smaller since they don't have a close button
        """
        size = super().tabSizeHint(index)
        # if index==0 or index==self.parent().count() - 1:
        #    return QtCore.QSize(size.width() - 15, size.height())
        # else:
        return size


class AllSignalsWidget(QtWidgets.QTabWidget):
    """
    A tab widget combining all inputs and outputs of the lockbox
    """

    def __init__(self, lockbox_widget):
        super().__init__()
        self.tab_bar = MyTabBar()
        self.setTabBar(self.tab_bar)
        self.setTabsClosable(True)
        self.tabBar().setSelectionBehaviorOnRemove(
            QtWidgets.QTabBar.SelectLeftTab
        )  # otherwise + tab could be selected by
        # removing previous tab
        self.output_widgets = []
        self.lb_widget = lockbox_widget
        # QTabWidget can deliver currentChanged asynchronously while the
        # initial tabs are being populated.  Keep the guard available from
        # the very beginning of construction.
        self._tab_changing = False

        # --- Inputs tab with its own add/remove buttons ---
        self.inputs_widget = InputsWidget(self)
        self.inputs_tab_container = QtWidgets.QWidget()
        inputs_layout = QtWidgets.QVBoxLayout(self.inputs_tab_container)

        self.button_add_input = QtWidgets.QPushButton("+ Add input")
        self.button_add_input.clicked.connect(self._add_input_clicked)
        inputs_layout.addWidget(self.button_add_input)
        inputs_layout.addWidget(self.inputs_widget)

        self.addTab(self.inputs_tab_container, "inputs")
        # Hide the close button on the inputs tab
        tab_button = self.tabBar().tabButton(0, QtWidgets.QTabBar.RightSide)
        if tab_button is not None:
            tab_button.resize(0, 0)

        # --- "+" tab to add outputs ---
        self.tab_plus = PlusTab()
        self.addTab(self.tab_plus, "+")
        button = self.tabBar().tabButton(self.count() - 1, QtWidgets.QTabBar.RightSide)
        if button is not None:
            button.resize(0, 0)

        for signal in self.lb_widget.module.outputs:
            self.add_output(signal)

        self.currentChanged.connect(self.tab_changed)
        self.tabCloseRequested.connect(self.close_tab)
        self.update_output_names()

    def _add_input_clicked(self):
        options = self._get_input_types()
        existing = list(self.lb_widget.module.inputs.keys())
        suggested = self.lb_widget.module._next_signal_name("input", existing)

        def on_done(name, cls):
            if cls is not None:
                try:
                    self.lb_widget.module._add_input(cls, name=name)
                except ValueError as e:
                    QtWidgets.QMessageBox.warning(self, "Cannot add input", str(e))

        dialog = AddSignalDialog(self, "input", options, suggested, existing, callback=on_done)
        self._add_signal_dialog = dialog
        dialog.open()  # non-blocking

    def update_gain_color(self, output, p_or_i, color):
        output_widget = self.get_output_widget_by_name(output.name)
        button = getattr(output_widget.pid_props.manual_widget, p_or_i)
        button.widget.setStyleSheet(f"background-color:{color}")

    def tab_changed(self, index):
        if self._tab_changing:
            return
        if index == self.count() - 1:  # "+" tab clicked
            self._tab_changing = True
            self.setCurrentIndex(max(0, self.count() - 2))  # leave "+" immediately
            self._tab_changing = False
            self._add_output_clicked()  # open dialog after tab is already switched

    def close_tab(self, index):
        """Removes the output of this tab after the user confirms."""
        lockbox = self.lb_widget.module
        output_index = index - 1
        output_keys = list(lockbox.outputs.keys())
        if 0 <= output_index < len(output_keys):
            output = getattr(lockbox.outputs, output_keys[output_index])
            self._confirm_box = confirm_removal(
                self,
                "output",
                output.name,
                "Its settings are deleted from the configuration file.",
                lambda: lockbox._remove_output(output),
            )

    ## Output Management
    def add_output(self, signal):
        """
        signal is an instance of OutputSignal
        """
        widget = signal._create_widget()
        self.output_widgets.append(widget)
        self.insertTab(self.count() - 1, widget, widget.name)

    def _add_output_clicked(self):
        options = self._get_output_types()
        existing = list(self.lb_widget.module.outputs.keys())
        suggested = self.lb_widget.module._next_signal_name("output", existing)

        def on_done(name, cls):
            if cls is not None:
                try:
                    self.lb_widget.module._add_output(cls, name=name)
                except ValueError as e:
                    QtWidgets.QMessageBox.warning(self, "Cannot add output", str(e))

        dialog = AddSignalDialog(self, "output", options, suggested, existing, callback=on_done)
        self._add_signal_dialog = dialog
        dialog.open()  # non-blocking

    def output_widget_names(self):
        return [widget.name for widget in self.output_widgets]

    def remove_output(self, output):
        for widget in self.output_widgets:
            if widget.module == output:
                self.output_widgets.remove(widget)
                index = self.indexOf(widget)
                if index >= 0:
                    self.removeTab(index)
                widget.deleteLater()
                break

    def update_output_names(self):
        for index in range(self.count()):
            widget = self.widget(index)
            if hasattr(widget, "module"):
                self.setTabText(index, widget.module.name)
            # if widge
            # if len(self.lb_widget.module.output_names)>=index:
            #    self.setTabText(index, self.lb_widget.module.output_names[
            #        index-1])

    def show_lock(self, stage):
        self.inputs_widget.show_lock(stage)

    ## Input Management
    def add_input(self, input):
        self.inputs_widget.add_input(input)

    def remove_input(self, input):
        self.inputs_widget.remove_input(input)

    def update_transfer_function(self, output):
        if output.name in self.output_widget_names():
            self.get_output_widget_by_name(output.name).update_transfer_function()

    def input_calibrated(self, inputs):
        self.inputs_widget.input_calibrated(inputs)

    def get_output_widget_by_name(self, name):
        for widget in self.output_widgets:
            if widget.module.name == name:
                return widget

    def _get_input_types(self):
        """Build options dict from the input classes supported by this lockbox."""
        return self.lb_widget.module.available_input_classes

    def _get_output_types(self):
        """Build options dict from the output classes supported by this lockbox."""
        return self.lb_widget.module.available_output_classes


class MyCloseButton(QtWidgets.QPushButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        style = APP.style()
        close_icon = style.standardIcon(QtWidgets.QStyle.SP_TitleBarCloseButton)
        self.setIcon(close_icon)
        self.setFixedHeight(16)
        self.setFixedWidth(16)
        self.setToolTip("Delete this stage...")


class MyAddButton(QtWidgets.QPushButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        style = APP.style()
        close_icon = style.standardIcon(QtWidgets.QStyle.SP_TitleBarNormalButton)
        self.setIcon(close_icon)
        self.setFixedHeight(16)
        self.setFixedWidth(16)
        self.setToolTip("Add a new stage before this one...")


class StageOutputWidget(ReducedModuleWidget):
    def init_attribute_layout(self):
        super().init_attribute_layout()
        # self.offset_widget = QtWidgets.QGroupBox()
        # self.main_layout.addWidget(self.offset_widget)
        # self.offset_layout = QtWidgets.QHBoxLayout()
        # self.offset_widget.setLayout(self.offset_layout)
        # self.offset_widget.setTitle("offset")
        self.offset_layout = self.main_layout
        lo = self.attribute_widgets["lock_on"]
        ro = self.attribute_widgets["reset_offset"]
        o = self.attribute_widgets["offset"]
        self.main_layout.removeWidget(lo)
        self.main_layout.removeWidget(ro)
        self.main_layout.removeWidget(o)
        self.offset_layout.addWidget(lo)
        lo.label.setText("lock on")
        self.offset_layout.addStretch(1)
        self.offset_layout.addWidget(ro)
        self.offset_layout.addWidget(o)
        ro.setToolTip("Reset output offset value at the beginning of this stage?")
        o.resize(1, self.attribute_widgets["offset"].height())
        o.setFixedWidth(110)
        ro.label.setText("reset")
        o.label.setText(" offset")
        self.setFixedHeight(75)

    def update_offset_visibility(self):
        self.attribute_widgets["offset"].widget.setEnabled(self.module.reset_offset)

    def update_attribute_by_name(self, name, new_value_list):
        super().update_attribute_by_name(name, new_value_list)
        if name == "reset_offset":
            self.update_offset_visibility()


class LockboxStageWidget(ReducedModuleWidget):
    """
    A widget representing a single lockbox stage
    """

    @property
    def name(self):
        return "    stage " + str(self.module.name)

    @name.setter
    def name(self, value):
        pass

    def init_gui(self):
        # self.main_layout = QtWidgets.QVBoxLayout(self)
        self.init_main_layout(orientation="vertical")
        self.init_attribute_layout()
        for _name, attr in self.attribute_widgets.items():
            self.attribute_layout.removeWidget(attr)
        self.lay_h1 = QtWidgets.QHBoxLayout()
        self.main_layout.addLayout(self.lay_h1)
        self.lay_v1 = QtWidgets.QVBoxLayout()
        self.lay_h1.addLayout(self.lay_v1)
        self.lay_v2 = QtWidgets.QVBoxLayout()
        self.lay_h1.addLayout(self.lay_v2)
        aws = self.attribute_widgets
        # self.lay_v1.addWidget(aws['name'])
        self.lay_v1.addWidget(aws["input"])
        self.lay_v2.addWidget(aws["setpoint"])
        self.lay_v1.addWidget(aws["duration"])
        self.lay_v2.addWidget(aws["gain_factor"])
        self.lay_h2 = QtWidgets.QVBoxLayout()
        self.main_layout.addLayout(self.lay_h2)
        self.output_widgets = []
        for output in self.module.lockbox.outputs:
            self.output_widgets.append(self.module.outputs[output.name]._create_widget())
            self.lay_h2.addWidget(self.output_widgets[-1])
        # self.lay_h3 = QtWidgets.QHBoxLayout()
        # self.main_layout.addLayout(self.lay_h3)
        aws["function_call"].set_horizontal()
        # self.lay_h3.addWidget(aws['function_call'])
        self.main_layout.addWidget(aws["function_call"])
        self.button_goto = QtWidgets.QPushButton("Go to this stage")
        self.button_goto.clicked.connect(self.module.execute_async)
        self.main_layout.addWidget(self.button_goto)

    def output_created(self, outputs):
        output = outputs[0]
        if output.name not in self.module.outputs:
            return
        widget = self.module.outputs[output.name]._create_widget()
        self.output_widgets.append(widget)
        self.lay_h2.addWidget(widget)

    def output_deleted(self, outputs):
        output = outputs[0]
        for widget in self.output_widgets:
            if widget.module.name == output.name:
                self.output_widgets.remove(widget)
                self.lay_h2.removeWidget(widget)
                widget.hide()
                widget.deleteLater()
                break

    def create_title_bar(self):
        super().create_title_bar()
        self.close_button = MyCloseButton(self)
        self.close_button.clicked.connect(self.close)
        self.close_button.move(self.width() - self.close_button.width(), self.title_pos[1] + 8)
        self.add_button = MyAddButton(self)
        self.add_button.clicked.connect(
            lambda: self.module.parent.insert(self.module.name, self.module.setup_attributes)
        )
        self.add_button.move(0, self.title_pos[1] + 8)

    def resizeEvent(self, evt):
        super().resizeEvent(evt)
        self.close_button.move(evt.size().width() - self.close_button.width(), self.title_pos[1])
        self.add_button.move(0, self.title_pos[1])

    def close(self):
        self.module._logger.debug("Closing stage %s", self.module.name)
        if len(self.module.parent) == 1:
            self.module._logger.warning("You are not allowed to delete the last stage!")
        else:
            self.module.parent.remove(self.module)

    def show_lock(self):
        self.parent().parent()._set_button_green(self.button_goto)


class LockboxSequenceWidget(ModuleWidget):
    """
    A widget to represent all lockbox stages
    """

    def init_gui(self):
        self.init_main_layout(orientation="horizontal")
        self.init_attribute_layout()
        self.stage_widgets = []
        self.button_add = QtWidgets.QPushButton("+")
        self.button_add.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Expanding)
        # self.button_add.setMinimumHeight(60)
        self.button_add.clicked.connect(
            lambda: self.module.append(self.module[-1].setup_attributes)
        )
        self.main_layout.addWidget(self.button_add)
        for stage in self.module:
            self.stage_created([stage])
        self.main_layout.addStretch(2)

    def stage_created(self, stage):
        stage = stage[0]  # values are passed as list of length 1
        widget = stage._create_widget()
        stage._widget = widget  # replaced by _module_widget, TODO: refactor
        self.stage_widgets.insert(stage.name, widget)
        if stage.name >= len(self.stage_widgets) - 1:
            # stage must be inserted at the end
            insert_before = self.button_add
        else:
            # stage was inserted before another one
            insert_before = self.stage_widgets[self.stage_widgets.index(widget) + 1]
        self.main_layout.insertWidget(self.main_layout.indexOf(insert_before), widget)
        self.update_stage_names()

    def stage_deleted(self, stage):
        """removes the widget corresponding to stage"""
        stage = stage[0]  # values are passes as list of length 1
        widget = stage._widget
        self.stage_widgets.remove(widget)
        if self.parent().parent().parent().parent().button_green == widget.button_goto:
            self.parent().parent().parent().parent().button_green = None
        widget.hide()
        self.main_layout.removeWidget(widget)
        widget.deleteLater()
        self.update_stage_names()

    def update_stage_names(self):
        for widget in self.stage_widgets:
            widget.set_title(widget.name)

    def output_created(self, outputs):
        for widget in self.stage_widgets:
            widget.output_created(outputs)

    def output_deleted(self, outputs):
        for widget in self.stage_widgets:
            widget.output_deleted(outputs)

    def show_widget(self):
        super().show_widget()
        minimumsizehint = (
            self.minimumSizeHint().height() + self.scrollarea.horizontalScrollBar().height()
        )
        self.scrollarea.setMinimumHeight(minimumsizehint)

    def hide_widget(self):
        super().hide_widget()
        minimumsizehint = (
            self.minimumSizeHint().height() + self.scrollarea.horizontalScrollBar().height()
        )
        self.scrollarea.setMinimumHeight(minimumsizehint)


class LockboxWidget(ModuleWidget):
    """
    The LockboxWidget combines the lockbox submodules widget: model, inputs, outputs,
    lockbox_control
    """

    def init_gui(self):
        # make standard layout
        self.init_main_layout("vertical")
        self.init_attribute_layout()
        # move all custom attributes to the second GUI line (spares place)
        self.custom_attribute_widget = QtWidgets.QWidget()
        self.custom_attribute_layout = QtWidgets.QHBoxLayout()
        self.custom_attribute_layout.setContentsMargins(0, 0, 0, 0)
        self.custom_attribute_widget.setLayout(self.custom_attribute_layout)
        self.custom_attribute_widget.setMaximumWidth(520)
        self.custom_attribute_widget.setSizePolicy(
            QtWidgets.QSizePolicy.Maximum, QtWidgets.QSizePolicy.Preferred
        )
        self.custom_attribute_row = QtWidgets.QHBoxLayout()
        self.main_layout.addLayout(self.custom_attribute_row)
        self.custom_attribute_row.addWidget(self.custom_attribute_widget)
        self.custom_attribute_row.addStretch(1)
        lockbox_base_class = get_base_module_class(self.module)
        for attr_name in self.module._gui_attributes:
            if attr_name not in lockbox_base_class._gui_attributes:
                widget = self.attribute_widgets[attr_name]
                self.attribute_layout.removeWidget(widget)
                self.custom_attribute_layout.addWidget(widget)
        # add buttons to standard attribute layout
        self.button_is_locked = QtWidgets.QPushButton("is locked?")
        self.button_lock = QtWidgets.QPushButton("Lock")
        self.button_unlock = QtWidgets.QPushButton("Unlock")
        self.button_sweep = QtWidgets.QPushButton("Sweep")
        self.button_calibrate_all = QtWidgets.QPushButton("Calibrate all inputs")
        self.button_green = self.button_unlock
        self._set_button_green(self.button_green)
        self.attribute_layout.addWidget(self.button_is_locked)
        self.attribute_layout.addWidget(self.button_lock)
        self.attribute_layout.addWidget(self.button_unlock)
        self.attribute_layout.addWidget(self.button_sweep)
        self.attribute_layout.addWidget(self.button_calibrate_all)
        self.button_is_locked.clicked.connect(
            lambda: self.module.is_locked(loglevel=self.module._logger.getEffectiveLevel())
        )
        self.button_lock.clicked.connect(lambda: self.module.lock_async())
        self.button_unlock.clicked.connect(lambda: self.module.unlock())
        self.button_sweep.clicked.connect(lambda: self.module.sweep())
        self.button_calibrate_all.clicked.connect(lambda: self.module.calibrate_all())

        # Locking sequence widget + hide button
        self.sequence_widget = self.module.sequence._create_widget()
        self.scrollarea = QtWidgets.QScrollArea()
        self.sequence_widget.scrollarea = self.scrollarea
        self.scrollarea.setWidget(self.sequence_widget)
        minimumsizehint = (
            self.sequence_widget.minimumSizeHint().height()
            + self.scrollarea.horizontalScrollBar().height()
        )
        self.scrollarea.setMinimumHeight(minimumsizehint)
        # self.scrollarea.setVerticalScrollBarPolicy(
        #    QtCore.Qt.ScrollBarAlwaysOff)
        # self.sequence_widget.setSizePolicy(QtWidgets.QSizePolicy.Preferred,
        #                                   QtWidgets.QSizePolicy.Preferred)
        self.scrollarea.setWidgetResizable(True)
        self.main_layout.addWidget(self.scrollarea)
        # hide button for sequence
        # self.button_hide1 = QtWidgets.QPushButton("^ Lock sequence ^")
        # self.button_hide1.setMaximumHeight(15)
        # self.button_hide1.clicked.connect(self.button_hide1_clicked)
        # self.main_layout.addWidget(self.button_hide1)

        # inputs/ outputs widget
        self.all_sig_widget = AllSignalsWidget(self)
        self.button_hide2 = QtWidgets.QPushButton("hide inputs / outputs")
        # self.button_hide_clicked() # open by default
        self.button_hide2.setMaximumHeight(15)
        # self.button_hide2.setMaximumWidth(150)
        self.button_hide2.clicked.connect(self.button_hide2_clicked)
        self.main_layout.addWidget(self.button_hide2)
        self.main_layout.addWidget(self.all_sig_widget)

        # optional
        for name in self.module._module_attributes:
            module = getattr(self.module, name)
            if len(module._gui_attributes) > 0:
                try:
                    widget = module._create_widget()
                    self.main_layout.addWidget(widget)
                except Exception:
                    self.module._logger.warning(
                        "Problem while creating lockbox submodule widget for %s.", name
                    )

        self.main_layout.addStretch(5)
        # self.setLayout(self.main_layout)

    def delete_widget(self):
        self.module = None  # allow module to be deleted
        self.deleteLater()

    def button_hide1_clicked(self):
        """
        Hide/show the signal part of the widget
        :return:
        """
        current = str(self.button_hide1.text())
        if current.endswith("v"):
            self.button_hide1.setText("^" + current[1:-1] + "^")
            self.sequence_widget.show()
        else:
            self.button_hide1.setText("v" + current[1:-1] + "v")
            self.sequence_widget.hide()

    def button_hide2_clicked(self):
        """
        Hide/show the signal part of the widget
        :return:
        """
        # current = str(self.button_hide2.text())
        # if current.endswith('v'):
        #     self.button_hide2.setText('^' + current[1:-1] + '^')
        #     self.all_sig_widget.show()
        # else:
        #     self.button_hide2.setText('v' + current[1:-1] + 'v')
        #     self.all_sig_widget.hide()
        current = str(self.button_hide2.text())
        if current.startswith("show"):
            self.button_hide2.setText("hide" + current[4:])
            self.all_sig_widget.show()
        else:
            self.button_hide2.setText("show" + current[4:])
            self.all_sig_widget.hide()

    ## Input Management
    def add_input(self, inputs):
        """
        SLOT: don't change name unless you know what you are doing
        Adds an input to the widget
        """
        self.all_sig_widget.add_input(inputs[0])

    def remove_input(self, inputs):
        """
        SLOT: don't change name unless you know what you are doing
        Remove an input to the widget
        """
        self.all_sig_widget.remove_input(inputs[0])

    ## Output Management
    def output_renamed(self):
        """
        SLOT: don't change name unless you know what you are doing
        Refresh all output name tabs in the widget
        """
        self.all_sig_widget.update_output_names()

    def output_created(self, outputs):
        """
        SLOT: don't change name unless you know what you are doing
        Adds an output to the widget,  outputs is a singleton [outpout]
        """
        self.all_sig_widget.add_output(outputs[0])
        self.sequence_widget.output_created(outputs)

    def output_deleted(self, outputs):
        """
        SLOT: don't change name unless you know what you are doing
        Removes an output to the widget, outputs is a singleton [outpout]
        """
        self.sequence_widget.output_deleted(outputs)
        self.all_sig_widget.remove_output(outputs[0])

    def input_calibrated(self, inputs):
        """
        SLOT: don't change name unless you know what you are doing
        updates the plot of the input expected signal for input inputs[0]
        """
        self.all_sig_widget.inputs_widget.input_calibrated(inputs)

    def update_transfer_function(self, outputs):
        """
        SLOT: don't change name unless you know what you are doing
        updates the plot of the transfer function for output outputs[0]
        """
        self.all_sig_widget.update_transfer_function(outputs[0])

    def p_gain_rounded(self, outputs):
        """
        SLOT: don't change name unless you know what you are doing
        updates the color of the gain coefficients
        """
        self.all_sig_widget.update_gain_color(outputs[0], "p", "Salmon")

    def i_gain_rounded(self, outputs):
        """
        SLOT: don't change name unless you know what you are doing
        updates the color of the gain coefficients
        """
        self.all_sig_widget.update_gain_color(outputs[0], "i", "Salmon")

    def p_gain_ok(self, outputs):
        """
        SLOT: don't change name unless you know what you are doing
        updates the color of the gain coefficients
        """
        self.all_sig_widget.update_gain_color(outputs[0], "p", "lightgreen")

    def i_gain_ok(self, outputs):
        """
        SLOT: don't change name unless you know what you are doing
        updates the color of the gain coefficients
        """
        self.all_sig_widget.update_gain_color(outputs[0], "i", "lightgreen")

    def state_changed(self, statelist):
        """
        SLOT: don't change name unless you know what you are doing
        Basically painting some button in green is required
        """
        stage = self.module._current_stage(state=statelist[0])
        if stage == "unlock":
            self._set_button_green(self.button_unlock)
            self.hide_lock()
        elif stage == "sweep":
            self.hide_lock()
            self._set_button_green(self.button_sweep)
        else:
            if stage != self.module.sequence[-1]:
                self._set_button_green(stage._widget.button_goto)
            else:
                self._set_button_green(
                    self.module.sequence[-1]._widget.button_goto, color="darkGreen"
                )
            for (
                input,
                widget,
            ) in self.all_sig_widget.inputs_widget.input_widgets.items():
                if input == stage.input:
                    widget.show_lock(stage)
                else:
                    widget.hide_lock()
        self.update_lockstatus()

    def hide_lock(self):
        for _input, widget in self.all_sig_widget.inputs_widget.input_widgets.items():
            widget.hide_lock()

    def _set_button_green(self, button, color="green"):
        """
        Only one colored button can exist at a time
        """
        if self.button_green is not None:
            self.button_green.setStyleSheet("")
        if button is not None:
            button.setStyleSheet(f"background-color:{color}")
        self.button_green = button

    def update_lockstatus(self, islockedlist=None):
        if islockedlist is None:
            islockedlist = [None]
        islocked = islockedlist[0]
        # color = self.module._is_locked_display_color
        color = self._is_locked_display_color(islocked=islocked)
        self.button_is_locked.setStyleSheet(f"background-color: {color}; color:white")

    def _is_locked_display_color(self, islocked=None):
        """function that returns the color of the LED indicating
        lockstatus. If is_locked is called in update_lockstatus above,
        it should not be called a second time here
        """
        module = self.module
        if module.current_state == "sweep":
            return "blue"
        elif module.current_state == "unlock":
            return "darkRed"
        else:
            if islocked:
                if module.current_stage == module.sequence[-1]:
                    # locked and in last stage
                    return "green"
                else:
                    # locked but acquiring
                    return "yellow"
            else:
                # unlocked but not supposed to
                return "red"
