"""Exercise the module header with an in-memory module and real Qt widgets."""

from unittest.mock import Mock

import pytest
from qtpy import QtWidgets

from pyrpl import APP
from pyrpl.widgets.module_widgets import base_module_widget as widgets


@pytest.fixture
def panel():
    module = Mock(owner=None, states=[], _gui_attributes=[])
    module.name = "example"
    panel = widgets.ModuleWidget(module.name, module)
    panel.show()
    APP.processEvents()
    yield panel
    panel.close()
    panel.deleteLater()


def test_collapse_preserves_header_and_ownership(panel):
    header = panel.title_bar
    header.collapse_button.click()
    assert panel.main_widget.isHidden()
    assert header.states_button.isVisible()
    header.collapse_button.click()
    assert panel.main_widget.isVisible()
    panel.module.owner = "test"
    panel.change_ownership()
    assert "test" in panel.title_label.text()
    assert not header.states_button.isEnabled()


def test_state_menu_refreshes_and_dispatches(panel, monkeypatch):
    menu = panel.title_bar.state_menu
    menu.aboutToShow.emit()
    assert not menu.load.isEnabled() and not menu.erase.isEnabled()
    panel.module.states = ["A&B", "second"]
    menu.aboutToShow.emit()
    assert menu.load.isEnabled() and menu.erase.isEnabled()
    menu.load.actions()[0].trigger()
    panel.module.load_state.assert_called_once_with("A&B")
    menu.save.actions()[-1].trigger()
    panel.module.save_state.assert_called_once_with("second")
    menu.erase.actions()[-1].trigger()
    panel.module.erase_state.assert_called_once_with("second")
    editor = Mock()
    monkeypatch.setattr(widgets, "YmlEditor", editor)
    menu.edit.actions()[0].trigger()
    editor.assert_called_once_with(panel.module, None)
    menu.edit.actions()[-1].trigger()
    editor.assert_called_with(panel.module, "second")
    panel.module.states = ["new"]
    menu.aboutToShow.emit()
    assert [a.text() for a in menu.load.actions()] == ["new"]


def test_create_state_respects_cancel_blank_and_duplicate(panel, monkeypatch):
    menu = panel.title_bar.state_menu
    panel.module.states = ["saved"]
    warn = Mock()
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", warn)
    prompt = Mock(side_effect=[("cancel", False), (" ", True), ("saved", True), ("new", True)])
    monkeypatch.setattr(QtWidgets.QInputDialog, "getText", prompt)
    menu.aboutToShow.emit()
    for _ in range(4):
        menu.save.actions()[0].trigger()
    warn.assert_called_once()
    panel.module.save_state.assert_called_once_with("new")
