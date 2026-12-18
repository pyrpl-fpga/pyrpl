"""Sizes, labels and mouse wheel behaviour of the attribute widgets."""

import pytest
from qtpy import QtCore, QtGui, QtWidgets

from pyrpl import APP
from pyrpl.test.test_base import TestPyrpl
from pyrpl.widgets.attribute_widgets import CheckBox, ComboBox, FilterAttributeWidget
from pyrpl.widgets.spinbox import (
    FloatSpinBox,
    FrequencySpinBox,
    IntSpinBox,
    TimeSpinBox,
    UnitButton,
    line_edit_padding,
    text_width,
)


def _text_room(line_edit):
    """Width [px] left to the text in line_edit, as computed by
    QLineEdit.paintEvent: the contents of the frame, minus the text margins
    and QLineEditPrivate::horizontalMargin (2 px) on each side."""
    option = QtWidgets.QStyleOptionFrame()
    line_edit.initStyleOption(option)
    option.rect = QtCore.QRect(0, 0, line_edit.width(), line_edit.sizeHint().height())
    contents = line_edit.style().subElementRect(
        QtWidgets.QStyle.SE_LineEditContents, option, line_edit
    )
    margins = line_edit.textMargins()
    return contents.width() - margins.left() - margins.right() - 2 * 2


def _fonts():
    """The default font, and fonts of fractional character widths (no hinting,
    as on Linux)"""
    fonts = [None]
    for family, size in (("Segoe UI", 9.0), ("DejaVu Sans", 10.5), ("Arial", 13.0)):
        font = QtGui.QFont(family)
        font.setPointSizeF(size)
        font.setHintingPreference(QtGui.QFont.PreferNoHinting)
        fonts.append(font)
    return fonts


def _styles():
    """Styles with different line edit margins (the Windows style adds 34 px to
    QLineEdit.sizeHint, but not to the margins)"""
    available = [name.lower() for name in QtWidgets.QStyleFactory.keys()]  # noqa: SIM118
    return [name for name in ("fusion", "windows", "windowsvista") if name in available]


def _spinboxes():
    return [
        (FloatSpinBox(None, min=-1, max=1), [-1, -1.2207e-4, 0.5]),
        (FloatSpinBox(None, min=0, max=1e3), [999.9, 1.2207e-4]),
        (IntSpinBox(None, min=-(2**13), max=2**13), [-8192, 8192, 0]),
        (IntSpinBox(None, min=0, max=100000), [99999, 1]),
        (FrequencySpinBox(None, min=0, max=125e6), [0.02910383, 0.1164153, 12.5e3, 62.5e6]),
        (TimeSpinBox(None, min=-1, max=10), [-0.999999, 1.074, 2e-6]),
    ]


class TestSpinBoxes:
    def test_fields_fit_their_values(self):
        """A number field shows its widest values entirely, whatever the font
        and the style, and is not much wider (it used to be measured in a 12 pt
        font and was a third too wide for the 9 pt font of Windows)."""
        styles = {name: QtWidgets.QStyleFactory.create(name) for name in _styles()}
        for spinbox, values in _spinboxes():
            line = spinbox.line
            for style_name, style in styles.items():
                line.setStyle(style)  # the field resizes on the StyleChange event
                for font in _fonts():
                    if font is not None:
                        line.setFont(font)  # ... and on the FontChange event
                    line.resize(line.minimumWidth(), line.height())
                    room = _text_room(line)
                    case = (type(spinbox).__name__, style_name, line.font().family())
                    for value in values:
                        spinbox.val = value
                        # QLineEdit scrolls when the rounded text width + 1 px
                        # (cursor) exceeds the room
                        assert text_width(line, line.text()) + 1 <= room, (case, line.text())
                    assert room <= text_width(line, spinbox.widest_text) + 2, case
            spinbox.deleteLater()

    def test_float_field_is_narrower_than_before(self):
        """The field of a float is about as wide as '-1.2207e-04', no longer as
        wide as eleven '0' in a 12 pt font."""
        spinbox = FloatSpinBox(None, min=-1, max=1)
        font = QtGui.QFont("Segoe UI")
        font.setPointSizeF(9.0)
        spinbox.line.setFont(font)
        old = QtGui.QFontMetrics(QtGui.QFont("", 0)).horizontalAdvance("0" * 11)
        assert spinbox.line.width() < old
        spinbox.deleteLater()

    def test_buttons_stay_next_to_the_field(self):
        """In a wider cell, the spinbox keeps its width (its buttons used to
        drift away from the field)."""
        container = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(container)
        spinbox = FloatSpinBox(None)
        layout.addWidget(spinbox)
        layout.setGeometry(QtCore.QRect(0, 0, 600, 60))
        assert spinbox.width() == spinbox.sizeHint().width()
        spinbox.lay.setGeometry(spinbox.rect())  # (done when shown)
        assert spinbox.up.geometry().left() == spinbox.line.geometry().right() + 1
        container.deleteLater()

    def test_unit_button(self):
        """The unit is a narrow button with a menu of the units: choosing a unit
        rescales the text, not the value, and its width does not depend on the
        unit shown."""
        spinbox = FrequencySpinBox(None, min=0, max=125e6)
        unit = spinbox.unit
        # (47 px instead of 65 px for a QComboBox with the Windows style; not
        # compared here: without fonts, the offscreen platform of the tests
        # measures text with placeholder glyphs)
        assert isinstance(unit, UnitButton)
        spinbox.val = 12.5e3
        assert unit.currentText() == "kHz"
        assert spinbox.line.text() == "12.5"
        width = unit.width()
        changes = []
        unit.currentIndexChanged.connect(changes.append)
        unit.menu().actions()[0].trigger()  # Hz
        assert changes == [0]
        assert unit.currentText() == "Hz"
        assert spinbox.line.text() == "12500"
        assert spinbox.val == 12.5e3
        assert unit.width() == width
        spinbox.val = 2e6  # the chosen unit stays
        assert spinbox.line.text() == "2000000"
        spinbox.deleteLater()


def _wheel_event(widget):
    position = QtCore.QPointF(widget.rect().center())
    return QtGui.QWheelEvent(
        position,
        QtCore.QPointF(widget.mapToGlobal(position.toPoint())),
        QtCore.QPoint(0, 0),
        QtCore.QPoint(0, -120),
        QtCore.Qt.NoButton,
        QtCore.Qt.NoModifier,
        QtCore.Qt.NoScrollPhase,
        False,
    )


class TestComboBox:
    def test_wheel_does_not_change_the_value(self):
        """Turning the mouse wheel over a combo box scrolls the window instead
        of changing the setting."""
        combo = ComboBox()
        combo.addItems(["off", "in1", "in2"])
        event = _wheel_event(combo)
        QtWidgets.QApplication.sendEvent(combo, event)
        assert combo.currentIndex() == 0
        assert not event.isAccepted()  # left to the parents
        assert combo.focusPolicy() == QtCore.Qt.StrongFocus  # no focus by wheel
        combo.deleteLater()

    def test_width_limit(self):
        """A long option no longer makes the box wide: it is shortened in the
        box, and shown entirely in the list."""
        items = ["in1", "out1", "lockbox.outputs.output1"]
        plain = QtWidgets.QComboBox()
        plain.addItems(items)
        combo = ComboBox(max_chars=16)
        combo.addItems(items)
        assert combo.sizeHint().width() < plain.sizeHint().width()
        assert combo.minimumSizeHint().width() <= combo.sizeHint().width()
        short = ComboBox(max_chars=16)
        short.addItems(["in1", "out1"])
        plain_short = QtWidgets.QComboBox()
        plain_short.addItems(["in1", "out1"])
        assert short.sizeHint() == plain_short.sizeHint()
        combo.setCurrentIndex(2)
        combo.resize(combo.sizeHint())
        assert not combo.grab().isNull()  # paints the shortened text
        combo.showPopup()
        assert combo.view().minimumWidth() >= combo.view().sizeHintForColumn(0)
        combo.hidePopup()
        for widget in (plain, combo, short, plain_short):
            widget.deleteLater()


class TestCheckBox:
    def test_as_tall_as_a_field(self):
        """The check box is as tall as a one-line field, in every font, so its
        box is centred on the fields next to it."""
        checkbox = CheckBox()
        line = QtWidgets.QLineEdit()
        for font in _fonts()[1:]:
            checkbox.setFont(font)
            line.setFont(font)
            assert checkbox.sizeHint().height() == line.sizeHint().height()
            assert checkbox.minimumSizeHint().height() == line.sizeHint().height()
        for widget in (checkbox, line):
            widget.deleteLater()


# passes on the simulated (_FAKE_) Red Pitaya too
@pytest.mark.simulation
class TestModuleWidgetLabels(TestPyrpl):
    def test_labels_and_tooltips(self):
        """Labels are the attribute names with spaces, or a label of the
        attribute; the tooltip then starts with the attribute name."""
        pid = self.pyrpl.rp.pid0
        widget = pid._create_widget()
        try:
            widgets = widget.attribute_widgets
            assert widgets["max_voltage"].label.text() == "max voltage"
            assert widgets["max_voltage"].toolTip().startswith("max_voltage\n")
            assert widgets["setpoint"].label.text() == "setpoint"
            assert not widgets["setpoint"].toolTip().startswith("setpoint\n")
            assert widgets["differential_mode_enabled"].label.text() == "differential mode"
            assert (
                widgets["differential_mode_enabled"]
                .toolTip()
                .startswith("differential_mode_enabled\n")
            )
            # no empty label for a filter that the FPGA profile does not have
            for aw in widgets.values():
                if isinstance(aw, FilterAttributeWidget):
                    assert aw.isHidden() == (aw.number == 0)
        finally:
            widget.deleteLater()
            APP.processEvents()

    def test_method_buttons(self):
        """A method in _gui_attributes is a button named after it, with spaces."""
        iir = self.pyrpl.rp.iir
        widget = iir._create_widget()
        try:
            button = widget.attribute_widgets["measure_transfer_function"]
            assert button.text() == "measure transfer function"
            assert button.toolTip().startswith("measure_transfer_function()")
        finally:
            widget.deleteLater()
            APP.processEvents()

    def test_fields_stay_under_their_labels(self):
        """A field stays right under its label when a column next to it is
        taller (iq: phase under frequency), and the spectrum analyzer settings
        sit on two rows whose labels line up."""
        specan = self.pyrpl.spectrumanalyzer
        for module in (self.pyrpl.rp.iq0, specan):
            widget = module._create_widget()
            try:
                widget.show()
                APP.processEvents()
                for name, aw in widget.attribute_widgets.items():
                    if not hasattr(aw, "label") or aw.layout is not aw.layout_v:
                        continue  # no label, or the label is left of the field
                    label_bottom = aw.label.mapTo(widget, QtCore.QPoint(0, aw.label.height()))
                    field_top = aw.widget.mapTo(widget, QtCore.QPoint(0, 0))
                    gap = field_top.y() - label_bottom.y()
                    assert gap <= aw.layout_v.spacing() + 1, (module.name, name, gap)
                if module is specan:
                    grid = widget.settings_grid
                    for row in range(2):
                        label_tops = {
                            item.widget().label.mapTo(widget, QtCore.QPoint(0, 0)).y()
                            for item in (
                                grid.itemAtPosition(row, column)
                                for column in range(grid.columnCount())
                            )
                            if item is not None
                        }
                        assert len(label_tops) == 1, (row, label_tops)
            finally:
                widget.close()
                widget.deleteLater()
                APP.processEvents()

    def test_text_fields_fit_their_text(self):
        """The curve name is shown entirely next to the run buttons (it was cut
        to 'trumanalyzer curve'), and a field widens while typing, up to 200 px."""
        for module in (self.pyrpl.rp.scope, self.pyrpl.spectrumanalyzer):
            curve_name = module.curve_name
            widget = module._create_widget()
            try:
                widget.show()
                APP.processEvents()
                line = widget.attribute_widgets["curve_name"].widget
                assert line.text() == module.curve_name
                needed = text_width(line, line.text()) + 1
                if needed + line_edit_padding(line) <= 200:
                    assert _text_room(line) >= needed, module.name
                else:  # the placeholder font of Qt without fonts is much wider
                    assert line.width() == 200, module.name
                line.setText("ab")  # as typing does
                narrow = line.minimumWidth()  # min_chars wide
                line.setText("x" * 11)
                assert line.minimumWidth() > narrow
                line.setText("x" * 100)
                assert line.minimumWidth() == line.maximumWidth() == 200
            finally:
                module.curve_name = curve_name  # the typed text was written to it
                widget.close()
                widget.deleteLater()
                APP.processEvents()
