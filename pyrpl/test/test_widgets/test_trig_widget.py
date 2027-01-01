"""Table of the triggers in the widget of the trigger module, and line that
shows the trigger in the widgets of the IQs and PIDs (no board needed)."""

import pytest

from pyrpl import APP
from pyrpl.hardware_modules.trig import Trig


@pytest.fixture
def show(start_simulation):
    """Function that shows the widgets of modules of a simulated Red Pitaya."""
    widgets = []

    def show(*names, profile="default", trigger_channels=True):
        rp = start_simulation(profile, trigger_channels=trigger_channels).rp
        widgets.extend(getattr(rp, name)._create_widget() for name in names)
        for widget in widgets:
            widget.show()
        return [rp, *widgets]

    yield show
    for widget in widgets:
        widget.close()
        widget.deleteLater()
    APP.processEvents()


def row(widget, name):
    return next(row for row in widget.rows if row.channel.name == name)


def choose(row, setting, option):
    """Chooses an option as the user does, even the option that is shown."""
    box = row.settings[setting].widget
    index = box.findText(option)
    assert index >= 0
    box.setCurrentIndex(index)
    box.activated.emit(index)


def set_active(monkeypatch, *names):
    monkeypatch.setattr(Trig, "active_channels", names)


def test_the_table_controls_the_channels(show, monkeypatch):
    rp, widget = show("trig")
    set_active(monkeypatch)
    iq0 = row(widget, "iq0")
    assert iq0.state.text() == "always active"
    choose(iq0, "mode", "start_on_rise")
    choose(iq0, "source", "P3")
    assert (rp.trig.iq0.source, rp.trig.iq0.mode) == ("P3", "start_on_rise")
    assert iq0.state.text() == "waiting for P3"
    set_active(monkeypatch, "iq0")
    rp.trig._signal_launcher.update_state.emit()  # every 0.5 s
    assert iq0.state.text() == "active"
    choose(iq0, "source", "off")
    assert iq0.state.text() == "off"


def test_the_table_follows_python(show):
    rp, widget = show("trig")
    rp.trig.pid1.setup(source="N6", mode="flip_on_fall")
    pid1 = row(widget, "pid1")
    assert pid1.settings["source"].widget_value == "N6"
    assert pid1.settings["mode"].widget_value == "flip_on_fall"
    assert pid1.state.text() == "waiting for N6"


@pytest.mark.parametrize("name", ["asg0", "asg1", "scope"])
def test_choosing_the_source_shown_connects_the_module(show, name):
    """The source of a new channel is already "trig": choosing it must work."""
    rp, widget = show("trig")
    module = getattr(rp, name)
    module.trigger_source = "immediately"
    widget.show_state()
    channel_row = row(widget, name)
    assert channel_row.state.text() == "own trigger: immediately"
    assert channel_row.settings["source"].widget_value == "trig"
    choose(channel_row, "source", "trig")
    assert module.trigger_source == "dsp"
    widget.show_state()
    assert channel_row.state.text() == "waiting for trig"


def test_arm_buttons(show):
    rp, widget = show("trig")
    iq0 = row(widget, "iq0")
    assert not iq0.arm.isEnabled()  # always active
    rp.trig.iq0.source = "P0"
    assert not iq0.arm.isEnabled()  # follows the level of P0
    rp.trig.iq0.mode = "start_on_rise"
    assert iq0.arm.isEnabled()
    armed = []
    write = rp.client.writes
    rp.client.writes = lambda address, values: (
        armed.append(int(values[0])) if address == 0x40330170 else write(address, values)
    )
    iq0.arm.click()
    widget.arm_all.click()
    assert armed == [1 << 5, 0x7E7]


def test_the_row_of_a_reserved_module_is_disabled(show):
    rp, widget = show("trig")
    pid0 = row(widget, "pid0")
    rp.trig.pid0.setup(source="P1", mode="start_on_rise")
    rp.pid0.owner = "lockbox"
    assert pid0.name.text() == "pid0 (lockbox)"
    assert pid0.state.text() == "always active"
    assert not any(w.isEnabled() for w in pid0.widgets)
    rp.pid0.owner = None
    assert pid0.name.text() == "pid0"
    assert pid0.state.text() == "waiting for P1"
    assert all(w.isEnabled() for w in pid0.widgets)


def test_armed_box(show, monkeypatch):
    """The box follows the trigger, also after a click, when it has the focus."""
    rp, widget = show("trig")
    box = widget.attribute_widgets["armed"].widget
    rp.trig.armed = False
    assert not box.isChecked()
    box.click()
    assert rp.trig.armed
    monkeypatch.setattr(box, "hasFocus", lambda: True)
    rp.trig._write(0x100, 0)  # the trigger fired
    rp.trig._signal_launcher.update_state.emit()
    assert not box.isChecked()


@pytest.mark.parametrize("name", ["iq1", "pid1"])
def test_line_in_the_widget_of_the_module(show, monkeypatch, name):
    rp, widget = show(name)
    set_active(monkeypatch)
    label = widget.trigger_label
    assert not label.isVisible()  # always runs
    channel = rp.trig.channels[name]
    channel.source = "P2"
    assert label.isVisible()
    assert label.text() == "waiting for P2"
    column = label.parentWidget()
    width = column.sizeHint().width()
    set_active(monkeypatch, name)
    rp.trig._signal_launcher.update_state.emit()
    assert label.text() == "triggered by P2"
    assert column.sizeHint().width() == width  # the other settings do not move
    channel.source = "off"
    assert label.text() == "trigger off"
    getattr(rp, name).owner = "lockbox"
    assert not label.isVisible()


def test_profiles_with_fewer_channels(show):
    _, widget = show("trig", profile="iir32")
    assert "pid2" not in [row.channel.name for row in widget.rows]


def test_an_image_without_channels(show):
    _, widget, iq, pid = show("trig", "iq0", "pid0", trigger_channels=False)
    assert widget.rows == []
    widget.show_state()
    assert not hasattr(iq, "trigger_label")
    assert not hasattr(pid, "trigger_label")
