import logging
import time

import numpy as np
from qtpy import QtCore, QtGui, QtWidgets

integer_types = (int,)


def text_width(widget, text):
    """Width [px] of text in the font of widget (fractional widths rounded up)."""
    metrics = QtGui.QFontMetricsF(widget.font())
    if hasattr(metrics, "horizontalAdvance"):
        width = metrics.horizontalAdvance(text)
    else:  # Qt < 5.11
        width = metrics.width(text)
    return int(np.ceil(width))


def line_edit_padding(line_edit):
    """
    Width [px] of a QLineEdit that its text cannot use: the frame, the text
    margins and the 2 px margin on each side, as QLineEdit.paintEvent computes
    them. QLineEdit.sizeHint is no guide: the Windows style adds 34 px to it.
    """
    width = 100
    try:
        option = QtWidgets.QStyleOptionFrame()
        line_edit.initStyleOption(option)
    except (AttributeError, TypeError):  # bindings without initStyleOption
        # QLineEdit.sizeHint: 17 times the width of 'x' plus the padding
        return max(line_edit.sizeHint().width() - 17 * text_width(line_edit, "x"), 0)
    option.rect = QtCore.QRect(0, 0, width, line_edit.sizeHint().height())
    contents = line_edit.style().subElementRect(
        QtWidgets.QStyle.SE_LineEditContents, option, line_edit
    )
    margins = line_edit.textMargins()
    room = contents.width() - margins.left() - margins.right() - 2 * 2
    return width - room


def line_edit_width(line_edit, text):
    """Width [px] of line_edit in which text fits without scrolling."""
    # QLineEdit scrolls the text when its rounded width + 1 px (the cursor)
    # exceeds the room left by the padding
    return text_width(line_edit, text) + 1 + line_edit_padding(line_edit)


# (name, size in the base unit) for widgets showing values in engineering units
FREQUENCY_UNITS = (("Hz", 1.0), ("kHz", 1e3), ("MHz", 1e6))
TIME_UNITS = (("µs", 1e-6), ("ms", 1e-3), ("s", 1.0))


def best_unit_index(value, units):
    """Index of the largest unit in which abs(value) is at least 1 (else the smallest unit)."""
    index = 0
    for i, (_name, factor) in enumerate(units):
        if abs(value) >= factor * (1 - 1e-9):
            index = i
    return index


def format_with_unit(value, units, digits=4):
    """Formats value in the best-fitting unit, e.g. 7629.4 -> '7.629 kHz'."""
    name, factor = units[best_unit_index(value, units)]
    return f"{value / factor:.{digits}g} {name}"


class NumberSpinBox(QtWidgets.QWidget):
    """
    Base class for spinbox with numerical value.

    The button can be either in log_increment mode, or linear increment.
       - In log_increment: the halflife_seconds value determines how long it
         takes when the user keeps clicking on the "*"/"/" buttons to change
         the value by a factor 2. Since the underlying register is assumed to
         be represented by an int, its values are separated by a minimal
         separation, called "increment". The time to wait before refreshing
         the value is adjusted automatically so that the log behavior is still
         correct, even when the value becomes comparable to the increment.
       - In linear increment, the value is immediately incremented by the
        increment, then, nothing happens during a time given by
        timer_initial_latency. Only after that the value is incremented by
        "increment" every timer_min_interval.
    """

    MOUSE_WHEEL_ACTIVATED = False
    value_changed = QtCore.Signal()
    selected = QtCore.Signal(list)
    # timeouts for updating values when mouse button / key is pessed
    change_interval = 0.02
    _change_initial_latency = 0.1  # 100 ms before starting to update continuously.

    @property
    def change_initial_latency(self):
        """latency for continuous update when a button is pressed"""
        # if sigleStep is zero, there is no need to wait for continuous update
        if self.singleStep != 0:
            return self._change_initial_latency
        else:
            return 0

    def forward_to_subspinboxes(func):
        """
        a decorator that forwards function calls to subspinboxes
        """

        # in base class, the trivial forwarder is chosen
        def func_wrapper(self, *args, **kwargs):
            return func(*args, **kwargs)

        return func_wrapper

    def __init__(
        self,
        label="",
        min=-1,
        max=1,
        increment=2.0 ** (-13),
        log_increment=False,
        halflife_seconds=0.5,
        per_second=0.2,
    ):
        """
        :param label: label of the button
        :param min: min value
        :param max: max value
        :param increment: increment of the underlying register
        :param log_increment: boolean: when buttons up/down are pressed,
            should the value change linearly or logarithmically
        :param halflife_seconds: when button is in log, how long to change the value by a factor 2.
        :param per_second: when button is in lin, how long to change the value by 1 unit.
        """
        super().__init__(None)
        self._logger = logging.getLogger(name=__name__)
        self._val = 0  # internal storage for value with best-possible accuracy
        self.labeltext = label
        try:
            self.log_increment = log_increment
        except AttributeError:
            self._log_increment = log_increment  # for ComplexSpinbox
        self.minimum = min  # imitates original QSpinBox API
        self.maximum = max  # imitates original QSpinBox API
        try:
            self.halflife_seconds = halflife_seconds
        except AttributeError:
            self._halflife_seconds = halflife_seconds  # for ComplexSpinbox
        self.per_second = per_second
        self.singleStep = increment
        self.change_timer = QtCore.QTimer()
        self.change_timer.setSingleShot(True)
        self.change_timer.setInterval(int(np.ceil(self.change_interval * 1000)))
        self.change_timer.timeout.connect(self.continue_step)
        self.make_layout()
        # as wide as its contents: in a wider grid cell, the buttons stay next
        # to the field
        self.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Fixed)
        self.update_tooltip()
        self.set_min_size()
        self.val = 0
        self.set_halflife_seconds(self.halflife_seconds)
        self.set_per_second(self.per_second)
        self.setSingleStep(self.singleStep)

    def make_layout(self):
        self.lay = QtWidgets.QHBoxLayout()
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(0)
        self.setLayout(self.lay)
        if self.labeltext is not None:
            self.label = QtWidgets.QLabel(self.labeltext)
            self.lay.addWidget(self.label)
        if self.log_increment:
            self.up = QtWidgets.QPushButton("*")
            self.down = QtWidgets.QPushButton("/")
        else:
            self.up = QtWidgets.QPushButton("+")
            self.down = QtWidgets.QPushButton("-")
        self.line = QtWidgets.QLineEdit()
        self.line.setStyleSheet(
            "QLineEdit { qproperty-cursorPosition: 0; }"
        )  # align text on the left
        # http://stackoverflow.com/questions/18662157/qt-qlineedit-widget-to-get-long-text-left-aligned
        self.lay.addWidget(self.down)
        self.lay.addWidget(self.line)
        self.lay.addWidget(self.up)
        self.up.setMaximumWidth(15)
        self.down.setMaximumWidth(15)
        self.up.pressed.connect(self.first_step)
        self.down.pressed.connect(self.first_step)
        self.up.released.connect(self.finish_step)
        self.down.released.connect(self.finish_step)
        self.line.editingFinished.connect(self.validate)
        # the width of the field follows its font and style
        self.line.installEventFilter(self)
        self._button_up_down = False
        self._button_down_down = False

    def eventFilter(self, obj, event):
        if obj is getattr(self, "line", None) and event.type() in (
            QtCore.QEvent.FontChange,
            QtCore.QEvent.StyleChange,
        ):
            self.set_min_size()
        return super().eventFilter(obj, event)

    # keyboard interface
    def keyPressEvent(self, event):
        if not event.isAutoRepeat():
            if event.key() in [QtCore.Qt.Key_Up, QtCore.Qt.Key_Right]:
                # ordinary value increment
                self._button_up_down = True
                self._button_down_down = False  # avoids going left & right
                self.first_step()
            elif event.key() in [QtCore.Qt.Key_Down, QtCore.Qt.Key_Left]:
                # ordinary value decrement
                self._button_down_down = True
                self._button_up_down = False  # avoids going left & right
                self.first_step()
            elif event.key() in [QtCore.Qt.Key_PageUp, QtCore.Qt.Key_PageDown]:
                # PageUp increases increment by a factor of 10
                if event.key() in [QtCore.Qt.Key_PageUp]:
                    factor = 2
                elif event.key() in [QtCore.Qt.Key_PageDown]:
                    factor = 0.5
                else:
                    raise Exception("Unclear KeyPressEvent")
                if self.log_increment:
                    self.set_halflife_seconds(self.halflife_seconds / factor)
                    self._logger.info(
                        "Spinbox inverse halflife changed to %.2e Hz.",
                        1.0 / self.halflife_seconds,
                    )
                else:
                    self.set_per_second(self.per_second * factor)
                    self._logger.info("Spinbox tuning rate changed to %.2e Hz.", self.per_second)
                self.update_tooltip()
            else:
                return super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if not event.isAutoRepeat():
            if event.key() in [QtCore.Qt.Key_Up, QtCore.Qt.Key_Right]:
                self._button_up_down = False
                self.finish_step()
            elif event.key() in [QtCore.Qt.Key_Down, QtCore.Qt.Key_Left]:
                self._button_down_down = False
                self.finish_step()
            else:
                return super().keyReleaseEvent(event)

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.RightButton:
            pass  # no functionality so far
            # right button opens context menu for setting scanning speed etc.
            # res, okPressed = QtWidgets.QInputDialog.getDouble(
            #     self.widget.parent,
            #     "Pyrpl GUI settings",
            #     "Scanning speed",
            #     5,
            # )
            # if okPressed:
            #    self.module._logger.warning("Number: %d", res)
        # else:
        return super().mousePressEvent(event)

    @property
    def is_increasing(self):
        return self.up.isDown() or self._button_up_down

    @property
    def is_decreasing(self):
        return self.down.isDown() or self._button_down_down

    @property
    def change_sign(self):
        if self.is_increasing:
            return 1.0
        elif self.is_decreasing:
            return -1.0
        else:
            return 0.0

    def wheelEvent(self, event):
        """
        Handle mouse wheel event. No distinction between linear and log.
        :param event:
        :return:
        """
        if self.MOUSE_WHEEL_ACTIVATED:
            nsteps = int(event.delta() / 120)
            func = self.step_up if nsteps > 0 else self.step_down
            for _i in range(abs(nsteps)):
                func(single_increment=True)

    # def sizeHint(self): #doesn t do anything, probably need to change
    #    # sizePolicy
    #    return QtCore.QSize(200, 20)

    def set_min_size(self):
        """
        Sets the width of the field to show its widest value (widest_text)
        entirely, in the font of the field.
        """
        self.line.setFixedWidth(line_edit_width(self.line, self.widest_text))

    @property
    def max_num_letter(self):
        """
        Returns the maximum number of letters
        """
        return 5

    @property
    def widest_text(self):
        """The widest text that the field must show entirely"""
        return "0" * self.max_num_letter

    @property
    def _sign(self):
        """'-' if the value can be negative, else ''"""
        return "-" if self.minimum < 0 else ""

    def set_log_increment(self):
        # self.up.setText("*")
        # self.down.setText("/")
        self.up.setText("\u2191")  # up arrow unicode symbol
        self.down.setText("\u2193")  # down arrow unicode symbol
        # self.up.setStyleSheet("font-weight: italic; font-size: 8pt")
        # self.down.setStyleSheet("font-weight: bold; font-size: 8pt")
        self.log_increment = True

    def update_tooltip(self):
        """
        The tooltip uses the values of min/max/increment...
        """
        string = (
            f"Increment is {self.singleStep:.5e}\n"
            f"min value: {self.minimum:.1e}\n"
            f"max value: {self.maximum:.1e}\n"
        )
        if self.log_increment:
            string += f"Tuning speed (1/halflife): {1.0 / self.halflife_seconds:.1e} Hz.\n"
        else:
            string += f"Tuning speed (linear): {self.per_second:.1e} Hz.\n"
        string += "Press up/down to tune.\nPress Page up/Page down to modify tuning speed."
        self.setToolTip(string)

    def setDecimals(self, val):
        self.decimals = val
        self.set_min_size()

    def validate(self):
        """make sure a new value is inside the allowed bounds after a
        manual change of the value"""
        if self.line.isModified():
            self.setValue(self.saturate(self.val))
            self.value_changed.emit()

    def saturate(self, val):
        if val > self.maximum:
            return self.maximum
        elif val < self.minimum:
            return self.minimum
        else:
            return val

    def setMaximum(self, val):  # imitates original QSpinBox API
        self.maximum = val
        self.update_tooltip()

    def setMinimum(self, val):  # imitates original QSpinBox API
        self.minimum = val
        self.update_tooltip()

    def setSingleStep(self, val):  # imitates original QSpinBox API
        self.singleStep = val

    def set_per_second(self, val):
        self.per_second = val

    def set_halflife_seconds(self, val):
        self.halflife_seconds = val

    def setValue(self, val):  # imitates original QSpinBox API
        """replace this function with something useful in derived classes"""
        self.val = val

    def value(self):  # imitates original QSpinBox API
        """replace this function with something useful in derived classes"""
        return self.val

    # code for managing value change with buttons or keyboard
    def first_step(self):
        """
        Once +/- pressed for timer_initial_latency ms, start to update continuously
        """
        self.start_time = time.time()
        self.start_value = self.value()
        value = self.start_value + self.singleStep * self.change_sign
        if np.sign(value) * np.sign(self.start_value) < 0:
            # zero passage occured, make sure to stop at exactly 0
            value = 0
        self.setValue(self.saturate(value))
        if self.log_increment and self.start_value == 0:
            # avoid zero start_value when in log mode
            self.start_value = self.value()
        self.change_timer.start()

    def continue_step(self):
        dt = time.time() - self.start_time
        if dt > self.change_initial_latency:  # only do if pressed long enough
            if self.log_increment:
                # ensure proper behavior for zero
                if self.start_value == 0:
                    return self.first_step()  # start over when zero is crossed
                sign = self.change_sign * np.sign(self.start_value)
                halflifes = dt / self.halflife_seconds * sign
                value = self.start_value * 2**halflifes
                # change behavior when value is effectively zero
                if abs(value) <= self.singleStep / 2.0 and sign < 0:
                    self.start_value = 0
                    value = 0
                    self.start_time = time.time()  # ensures to stay 0 some time
            else:
                # delta for linear sweep
                value = self.start_value + self.per_second * dt * self.change_sign
                if np.sign(value) * np.sign(self.start_value) < 0:
                    # change of sign occured, make a stop at zero
                    self.start_value = 0
                    value = 0
                    self.start_time = time.time()  # ensures to stay 0 some time

            # don't do anything if the change is smaller than singleStep
            if abs(self.val - value) > self.singleStep:
                self.setValue(self.saturate(value))
        self.change_timer.start()

    def finish_step(self):
        self.change_timer.stop()
        dt = time.time() - self.start_time if hasattr(self, "start_time") else 0
        if dt > self.change_initial_latency:
            self.validate()  # make sure we validate if continue_step was on


class IntSpinBox(NumberSpinBox):
    """
    Number spin box for integer values
    """

    def __init__(self, label, min=-(2**13), max=2**13, increment=1, per_second=10, **kwargs):
        super().__init__(
            label=label,
            min=min,
            max=max,
            increment=increment,
            per_second=per_second,
            **kwargs,
        )

    @property
    def val(self):
        return int(str(self.line.text()))

    @val.setter
    def val(self, new_val):
        self.line.setText(f"{int(round(new_val)):d}")
        self.value_changed.emit()
        return new_val

    @property
    def max_num_letter(self):
        """
        Maximum number of digits in line (5 for a missing bound)
        """
        unbounded = super().max_num_letter
        return max(
            unbounded if np.isinf(bound) else len(str(int(abs(bound))))
            for bound in (self.minimum, self.maximum)
        )

    @property
    def widest_text(self):
        return self._sign + "8" * self.max_num_letter

    def setMaximum(self, val):  # imitates original QSpinBox API
        super().setMaximum(val)
        self.set_min_size()  # changes with maximum

    def setMinimum(self, val):  # imitates original QSpinBox API
        super().setMinimum(val)
        self.set_min_size()  # changes with minimum (sign and digits)


class FloatSpinBox(NumberSpinBox):
    """
    Number spin box for float values
    """

    def __init__(self, label, decimals=4, min=-1, max=1, increment=2.0 ** (-13), **kwargs):
        self.decimals = decimals
        super().__init__(label=label, min=min, max=max, increment=increment, **kwargs)

    @property
    def val(self):
        if str(self.line.text()) != ("%." + str(self.decimals) + "e") % self._val:
            return float(str(self.line.text()))
        return self._val  # the value needs to be known to a precision better
        # than the display to avoid deadlocks in increments

    @val.setter
    def val(self, new_val):
        # We have a cached value _val that gives finer control over the
        # value than what is displayed. In this way, clicking up/down can
        # change the value without apparent changes of the display.
        self._val = self.saturate(new_val)

        # block signal otherwise validate will be called there, however,
        # we want to use the cached value rather than the corase grained
        # value read-out from the lineedit.
        self.line.blockSignals(True)
        self.line.setText(("{:." + str(self.decimals) + "e}").format(float(new_val)))
        self.line.blockSignals(False)

        # This will cause a write of the value to the redpitaya, and in turns
        # another read from the fpga (this function will be called a second
        # time here)
        self.value_changed.emit()
        return new_val

    @property
    def widest_text(self):
        # e.g. -8.8888e+88 (all digits have the same width in common fonts)
        return self._sign + "8." + "8" * self.decimals + "e+88"

    def setMinimum(self, val):  # imitates original QSpinBox API
        super().setMinimum(val)
        self.set_min_size()  # the sign takes room only if the value can be negative


class UnitButton(QtWidgets.QToolButton):
    """
    Unit selector of a UnitSpinBox: shows the unit and lists the others in a
    menu. Narrower than a QComboBox, and the mouse wheel does not change it.
    Imitates the QComboBox API used by UnitSpinBox.
    """

    currentIndexChanged = QtCore.Signal(int)

    def __init__(self, names):
        super().__init__()
        self._names = list(names)
        self._index = 0
        menu = QtWidgets.QMenu(self)
        for index, name in enumerate(self._names):
            action = menu.addAction(name)
            action.triggered.connect(lambda _checked=False, i=index: self.setCurrentIndex(i))
        self.setMenu(menu)
        self.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.setFocusPolicy(QtCore.Qt.ClickFocus)
        self.setToolTip("unit")
        self.setText(self._names[0])
        self._fit_width()

    def _fit_width(self):
        """As wide as the widest unit: the field does not move when the unit changes."""
        widths = []
        for name in self._names:
            self.setText(name)
            widths.append(self.sizeHint().width())
        self.setText(self.currentText())
        self.setFixedWidth(max(widths))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QtCore.QEvent.FontChange, QtCore.QEvent.StyleChange):
            self._fit_width()

    def count(self):
        return len(self._names)

    def itemText(self, index):
        return self._names[index]

    def currentIndex(self):
        return self._index

    def currentText(self):
        return self._names[self._index]

    def setCurrentIndex(self, index):
        changed = index != self._index
        self._index = index
        self.setText(self._names[index])
        if changed:
            self.currentIndexChanged.emit(index)


class UnitSpinBox(FloatSpinBox):
    """
    Float spin box with a separate box to select the unit (e.g. Hz, kHz, MHz)
    in which the value is displayed and entered. The value itself is always
    in the base unit (the unit with size 1). Changing the unit only rescales
    the display; the value does not change. Until the user picks a unit, the
    unit follows the value (e.g. kHz for 12.5e3).
    """

    units = ()  # sequence of (name, size in the base unit), set in subclasses
    digits = 7  # significant digits shown

    def __init__(self, label, **kwargs):
        # needed before super().__init__(), which already displays a value
        self.factor = 1.0
        self._unit_chosen = False
        super().__init__(label, **kwargs)

    def make_layout(self):
        super().make_layout()
        self.unit = UnitButton([name for name, _factor in self.units])
        self.unit.currentIndexChanged.connect(self.unit_changed)
        self.lay.addWidget(self.unit)

    def _text(self, value):
        return f"{value / self.factor:.{self.digits}g}"

    def _select_unit(self, index):
        self.unit.blockSignals(True)
        self.unit.setCurrentIndex(index)
        self.unit.blockSignals(False)
        self.factor = self.units[index][1]

    def unit_changed(self, index):
        """The user picked a unit: rescale the display, keep the value."""
        self._unit_chosen = True
        self.factor = self.units[index][1]
        self.line.blockSignals(True)
        self.line.setText(self._text(self._val))
        self.line.blockSignals(False)

    @property
    def val(self):
        text = str(self.line.text())
        if text != self._text(self._val):
            return float(text) * self.factor
        return self._val  # keeps the precision beyond the displayed digits

    @val.setter
    def val(self, new_val):
        self._val = self.saturate(new_val)
        if not self._unit_chosen:
            self._select_unit(best_unit_index(self._val, self.units))
        self.line.blockSignals(True)
        self.line.setText(self._text(self._val))
        self.line.blockSignals(False)
        self.value_changed.emit()
        return new_val

    @property
    def widest_text(self):
        # the unit follows the value, so the value shown is mostly >= 1; the
        # widest common text is a value below 0.1 in the smallest unit, e.g.
        # 0.02910383 Hz (all digits have the same width in common fonts)
        return self._sign + "0." + "8" * (self.digits + 1)


class FrequencySpinBox(UnitSpinBox):
    units = FREQUENCY_UNITS


class TimeSpinBox(UnitSpinBox):
    units = TIME_UNITS


class ComplexSpinBox(FloatSpinBox):
    """
    Two spinboxes representing a complex number, with the right keyboard
    shortcuts (up down for imag, left/right for real).
    """

    def forward_to_subspinboxes(func):
        """
        a decorator that forwards function calls to subspinboxes
        """

        # in base class, the trivial forwarder is chosen
        def func_wrapper(self, *args, **kwargs):
            return func(*args, **kwargs)

        return func_wrapper

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    def make_layout(self):
        self.lay = QtWidgets.QHBoxLayout()
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.real = FloatSpinBox(
            label=self.labeltext,
            min=self.minimum,
            max=self.maximum,
            increment=self.singleStep,
            log_increment=self._log_increment,
            halflife_seconds=self._halflife_seconds,
            decimals=self.decimals,
        )
        self.imag = FloatSpinBox(
            label=self.labeltext,
            min=self.minimum,
            max=self.maximum,
            increment=self.singleStep,
            log_increment=self._log_increment,
            halflife_seconds=self._halflife_seconds,
            decimals=self.decimals,
        )
        self.real.value_changed.connect(self.value_changed)
        self.lay.addWidget(self.real)
        self.label = QtWidgets.QLabel("+j")
        self.lay.addWidget(self.label)
        self.imag.value_changed.connect(self.value_changed)
        self.lay.addWidget(self.imag)
        self.setLayout(self.lay)
        self.setFocusPolicy(QtCore.Qt.ClickFocus)

    @property
    def val(self):
        return complex(self.real.val, self.imag.val)

    @val.setter
    def val(self, new_val):
        self.real.val = np.real(new_val)
        self.imag.val = np.imag(new_val)
        return new_val

    def keyPressEvent(self, event):
        if event.key() in [QtCore.Qt.Key_Right, QtCore.Qt.Key_Left]:
            return self.imag.keyPressEvent(event)
        elif event.key() in [QtCore.Qt.Key_Up, QtCore.Qt.Key_Down]:
            return self.real.keyPressEvent(event)
        else:
            return super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() in [QtCore.Qt.Key_Right, QtCore.Qt.Key_Left]:
            return self.imag.keyReleaseEvent(event)
        elif event.key() in [QtCore.Qt.Key_Up, QtCore.Qt.Key_Down]:
            return self.real.keyReleaseEvent(event)
        else:
            return super().keyReleaseEvent(event)

    def wheelEvent(self, event):
        return self.imag.wheelEvent(event)

    # forward calls to real and imaginary part
    # for function in ['set_min_size', 'update_tooltip', 'setDecimals',
    #                  'set_per_second', 'setMaximum', 'setMinimum',
    #                  'setSingleStep', 'set_log_increment']:
    def setFixedWidth(self, *args, **kwargs):
        self.real.setFixedWidth(*args, **kwargs)
        return self.imag.setFixedWidth(*args, **kwargs)

    def set_min_size(self, *args, **kwargs):
        self.real.set_min_size(*args, **kwargs)
        return self.imag.set_min_size(*args, **kwargs)

    def update_tooltip(self, *args, **kwargs):
        self.real.update_tooltip(*args, **kwargs)
        return self.imag.update_tooltip(*args, **kwargs)

    def setDecimals(self, *args, **kwargs):
        self.real.setDecimals(*args, **kwargs)
        return self.imag.setDecimals(*args, **kwargs)

    def set_per_second(self, *args, **kwargs):
        self.real.set_per_second(*args, **kwargs)
        return self.imag.set_per_second(*args, **kwargs)

    def set_halflife_seconds(self, *args, **kwargs):
        self.real.set_halflife_seconds(*args, **kwargs)
        return self.imag.set_halflife_seconds(*args, **kwargs)

    @property
    def halflife_seconds(self):
        return self.imag.halflife_seconds

    def setMaximum(self, *args, **kwargs):
        self.real.setMaximum(*args, **kwargs)
        return self.imag.setMaximum(*args, **kwargs)

    def setMinimum(self, *args, **kwargs):
        self.real.setMinimum(*args, **kwargs)
        return self.imag.setMinimum(*args, **kwargs)

    def setSingleStep(self, *args, **kwargs):
        self.real.setSingleStep(*args, **kwargs)
        return self.imag.setSingleStep(*args, **kwargs)

    def set_log_increment(self, *args, **kwargs):
        self.real.set_log_increment(*args, **kwargs)
        self.imag.set_log_increment(*args, **kwargs)
        self.imag.up.setText("\u2192")  # right arrow unicode symbol
        self.imag.down.setText("\u2190")  # left arrow unicode symbol

    @property
    def log_increment(self):
        return self.imag.log_increment
