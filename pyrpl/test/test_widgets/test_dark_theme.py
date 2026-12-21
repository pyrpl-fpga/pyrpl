"""The dark style is opt-in, scoped and usable with a simulated GUI."""

import re
from pathlib import Path

import pyqtgraph as pg
import pytest
from qtpy import QtCore, QtWidgets

from pyrpl import APP
from pyrpl.widgets import theme
from pyrpl.widgets.attribute_widgets import BoolIgnoreAttributeWidget


@pytest.mark.parametrize("value", [None, "none", "unrecognized"])
def test_native_appearance(monkeypatch, value):
    monkeypatch.delenv("PYRPL_THEME", raising=False)
    if value is not None:
        monkeypatch.setenv("PYRPL_THEME", value)
    window = QtWidgets.QMainWindow()
    window.setStyleSheet("QLabel { color: red; }")
    theme.apply_theme(window)
    assert window.styleSheet() == "QLabel { color: red; }"
    window.deleteLater()


def test_theme_is_local_and_includes_artwork(monkeypatch):
    monkeypatch.setenv("PYRPL_THEME", " DARK ")
    original = (APP.styleSheet(), APP.palette(), pg.getConfigOption("background"))
    window = QtWidgets.QMainWindow()
    theme.apply_theme(window)
    paths = re.findall(r'url\("([^"]+)"\)', window.styleSheet())
    assert paths and all(Path(path).is_file() for path in paths)
    assert (APP.styleSheet(), APP.palette(), pg.getConfigOption("background")) == original
    window.deleteLater()


def test_three_state_control_keeps_native_mapping(monkeypatch):
    class Example:
        enabled = False

    monkeypatch.setenv("PYRPL_THEME", "dark")
    module = Example()
    control = BoolIgnoreAttributeWidget(module, "enabled")
    theme.apply_theme(control)
    control.show()
    APP.processEvents()
    box = control.widget
    assert isinstance(box, QtWidgets.QCheckBox)
    assert box.isTristate()
    for state, expected in (
        (QtCore.Qt.CheckState.PartiallyChecked, "ignore"),
        (QtCore.Qt.CheckState.Checked, True),
        (QtCore.Qt.CheckState.Unchecked, False),
    ):
        box.setCheckState(state)
        assert module.enabled == expected
    assert not control.grab().isNull()
    control.close()
    control.deleteLater()
