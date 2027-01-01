"""
The first row sets up the threshold trigger. It gives an event, the source
``trig`` of the table below, only while ``armed`` is ticked: the event clears it,
unless ``auto_rearm`` is on.

The table has one row for each module that can be triggered:

* :attr:`source`: what controls the module: ``always`` (it runs all the time),
  ``off``, an expansion pin, the threshold trigger (``trig``), its input above the
  threshold (``trig_level``), an ASG or the scope;
* :attr:`mode`: when the module is active: while the source is high or low, from
  its first edge on, or between two edges;
* ``state``: ``active``, or for example ``waiting for P0``;
* ``Arm``: the module stops and waits for the next edge. ``Arm all`` does it for
  all the modules in the same clock cycle. Neither changes a module that runs
  while its source is high or low.

An IQ or a PID is always controlled by its row. An ASG or the scope is if its
``trigger_source`` is ``dsp``: choosing a source in the table selects it. The row
shows ``own trigger`` otherwise. A row is grayed out while another module, such as
the lockbox, uses its module.

The modes and the sources are described with the trigger module, in
:mod:`pyrpl.hardware_modules.trig`.
"""

from qtpy import QtCore, QtWidgets

from ..spinbox import text_width
from .base_module_widget import ModuleWidget


class TriggerLabel(QtWidgets.QLabel):
    """
    State of the trigger of an IQ or a PID, e.g. "waiting for P0", for the widget
    of this module. It is hidden while the module runs all the time.
    """

    def __init__(self, channel, parent):
        super().__init__(parent)
        self.channel = channel
        self.source = channel.source
        self.setToolTip(f"{channel.name} is controlled by its row in the widget of the triggers")
        channel._signal_launcher.connect_widget(self)
        channel.parent._signal_launcher.update_state.connect(self.update_state)
        self.show_state()

    def update_attribute_by_name(self, name, new_value_list):
        """SLOT: a setting of the channel changed"""
        if name == "source":
            self.source = new_value_list[0]
            self.show_state()

    def update_state(self):
        """SLOT: called periodically"""
        if self.isVisible():
            self.show_state()

    def show_state(self):
        if self.source == "off":
            self.setText("trigger off")
        elif self.source != "always":
            waiting, triggered = f"waiting for {self.source}", f"triggered by {self.source}"
            # the widgets next to it do not move each time the state changes
            self.setMinimumWidth(max(text_width(self, text) for text in (waiting, triggered)))
            self.setText(triggered if self.channel.active else waiting)
        self.setVisible(self.source != "always")


class TriggerRow(QtCore.QObject):
    """Row of the table of triggers: the settings and the state of a channel."""

    changed = QtCore.Signal()

    # the widest states, for the width of the column
    widest_states = ("waiting for trig_level", "own trigger: ext_positive_edge")

    def __init__(self, channel, parent):
        super().__init__(parent)
        self.channel = channel
        self.module = getattr(channel._rp, channel.name)
        self.name = QtWidgets.QLabel()
        self.settings = {
            name: getattr(type(channel), name)._create_widget(channel, widget_name="")
            for name in channel._gui_attributes
        }
        # also when the source shown is chosen again: an ASG or the scope then
        # follows its channel
        self.settings["source"].widget.activated.connect(lambda _index: self.channel.setup())
        self.state = QtWidgets.QLabel()
        self.state.setMinimumWidth(max(text_width(self.state, s) for s in self.widest_states))
        self.arm = QtWidgets.QPushButton("Arm")
        self.arm.setToolTip(f"arm()\n{channel.arm.__doc__}")
        self.arm.clicked.connect(lambda: self.channel.arm())
        self.arm.clicked.connect(self.changed)
        self.widgets = [self.name, *self.settings.values(), self.state, self.arm]
        channel._signal_launcher.connect_widget(self)
        self.module._signal_launcher.change_ownership.connect(self.show_owner)
        self.module._signal_launcher.change_ownership.connect(self.changed)
        self.show_owner()

    def update_attribute_by_name(self, name, new_value_list):
        """SLOT: a setting of the channel changed"""
        self.settings[name].widget_value = new_value_list[0]
        self.changed.emit()

    def show_owner(self):
        """SLOT: the module was reserved or freed"""
        owner = self.module.owner
        self.name.setText(self.channel.name if owner is None else f"{self.channel.name} ({owner})")
        for widget in [self.name, *self.settings.values(), self.state]:
            widget.setEnabled(owner is None)

    def show_state(self, active):
        source = self.settings["source"].widget_value
        mode = self.settings["mode"].widget_value
        own_trigger = getattr(self.module, "trigger_source", "dsp")
        self.arm.setEnabled(  # where it has an effect
            self.module.owner is None
            and own_trigger == "dsp"
            and source not in ("always", "off")
            and mode not in ("while_high", "while_low")
        )
        if own_trigger != "dsp":  # an ASG or the scope
            state = f"own trigger: {own_trigger}"
        elif source == "always":
            state = "always active"
        elif source == "off":
            state = "off"
        else:
            state = "active" if active else f"waiting for {source}"
        self.state.setText(state)


class TrigWidget(ModuleWidget):
    """
    Widget of the trigger module: its settings, and the table of the modules
    that it controls.
    """

    def init_gui(self):
        self.init_main_layout(orientation="vertical")
        self.init_attribute_layout()
        self.rows = [TriggerRow(channel, self) for channel in self.module.channels.values()]
        if self.rows:  # FPGA images with trigger channels
            self.main_layout.addSpacing(8)
            self.main_layout.addLayout(self._make_table())
        for row in self.rows:
            row.changed.connect(self.show_state)
        self.module._signal_launcher.update_state.connect(self.update_state)
        self.show_state()

    def _make_table(self):
        table = QtWidgets.QGridLayout()
        table.setHorizontalSpacing(12)
        table.setVerticalSpacing(1)
        self.arm_all = QtWidgets.QPushButton("Arm all")
        self.arm_all.setToolTip(f"arm_all()\n{self.module.arm_all.__doc__}")
        self.arm_all.clicked.connect(lambda: self.module.arm_all())
        self.arm_all.clicked.connect(self.show_state)
        titles = [QtWidgets.QLabel(title) for title in ("module", "source", "mode", "state")]
        for line, widgets in enumerate([[*titles, self.arm_all], *(r.widgets for r in self.rows)]):
            for column, widget in enumerate(widgets):
                table.addWidget(widget, line, column)
        table.setColumnStretch(table.columnCount(), 1)
        return table

    def update_state(self):
        """SLOT: called periodically"""
        if self.isVisible():
            self.show_state()

    def show_state(self):
        # not with widget_value, which leaves a check box that has the focus as it is
        armed = self.attribute_widgets["armed"].widget
        armed.blockSignals(True)
        armed.setChecked(self.module.armed)
        armed.blockSignals(False)
        active = self.module.active_channels if self.rows else []
        for row in self.rows:
            row.show_state(row.channel.name in active)
