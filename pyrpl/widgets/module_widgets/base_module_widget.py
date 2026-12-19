"""
The basic functionality of all module widgets are inherited from the base
class :class:`.ModuleWidget`.

Open **States** in the module header to load, save, erase or edit states.
Right-clicking the panel opens the same menu. Use the arrow next to the module
name to hide or show its controls. Neither collapsing nor expanding a module
changes its settings.

Inside the module widget, different attribute values can be manipulated using
the shown sub-widgets (e.g. :code:`input`, :code:`setpoint`, :code:`max_voltage`, ...). The
modifications will take effect immediately. Only the module state
:code:`<current state>` is affected by these changes. Saving the state under
a different name only preserves the state at the moment of saving for later
retrieval.

At the next startup with the same config file, the :code:<current state> of
all modules is loaded.

If a module-widget is grayed out completely, it has been reserved by another,
higher-level module whose name appears in parentheses after the name of the
module (e.g. :code:`pid2 (output1)` means that the module :code:`pid2` is
being used by the module :code:`output1`, which is actually a submodule of the
:code:`lockbox` module). You can right-click anywhere on the grayed out
widget and click on "Free" to override that reservation and use the module
for your own purposes.

.. warning:: If you override a module reservation, the module in parenthesis
             might stop to function properly. A better practice is to identify
             the top-level module responsible for the reservation, remove its
             name from the list in your configuration file (located at
             /HOME/pyrpl_user_dir/config/<string_shown_in_top_bar_of_the_gui>.yml)
             and restart PyRPL with that configuration.
"""

import functools
import logging
from collections import OrderedDict

from qtpy import QtCore, QtWidgets

from ..yml_editor import YmlEditor


class ModuleStateMenu(QtWidgets.QMenu):
    """Keep a stable set of submenus and refresh the saved names on each open."""

    def __init__(self, panel):
        super().__init__("States", panel)
        self.panel = panel
        self.module = panel.module
        self.load = self.addMenu("Load")
        self.save = self.addMenu("Save")
        self.erase = self.addMenu("Erase")
        self.edit = self.addMenu("Edit")
        self.aboutToShow.connect(self.repopulate)

    def repopulate(self):
        names = list(self.module.states)
        for menu in (self.load, self.save, self.erase, self.edit):
            menu.clear()
        self.load.setEnabled(bool(names))
        self.erase.setEnabled(bool(names))
        self.save.addAction("New state...").triggered.connect(self.save_new_state)
        self.edit.addAction("Current settings").triggered.connect(self.edit_current)
        if names:
            self.save.addSeparator()
            self.edit.addSeparator()
        for menu, command in (
            (self.load, self.module.load_state),
            (self.save, self.module.save_state),
            (self.erase, self.module.erase_state),
            (self.edit, self.edit_state),
        ):
            for name in names:
                action = menu.addAction(name.replace("&", "&&"))
                action.triggered.connect(functools.partial(self._invoke, command, name))

    @staticmethod
    def _invoke(command, name, checked=False):
        # QAction may supply a checked argument on some bindings.
        command(name)

    def save_new_state(self):
        name, accepted = QtWidgets.QInputDialog.getText(
            self.panel, f"Save {self.module.name} state", "Enter new state name:"
        )
        if not accepted or not name.strip():
            return
        if name in self.module.states:
            QtWidgets.QMessageBox.warning(self.panel, "Save state", "That name already exists.")
            return
        self.module.save_state(name)

    def edit_current(self):
        self.edit_state(None)

    def edit_state(self, name):
        editor = YmlEditor(self.module, name)
        self.panel.yml_editors[f"{self.module.name}__{name}"] = editor
        editor.show()


class ModuleTitleBar(QtWidgets.QWidget):
    """Lay out the name, collapse control and state menu at the current font size."""

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.collapse_button = QtWidgets.QToolButton(self)
        self.collapse_button.setCheckable(True)
        self.collapse_button.setAutoRaise(True)
        self.collapse_button.setArrowType(QtCore.Qt.DownArrow)
        self.collapse_button.setToolTip("Hide module controls")
        self.collapse_button.setAccessibleName("Collapse module")
        self.collapse_button.toggled.connect(self.set_collapsed)
        self.title_label = QtWidgets.QLabel(self)
        self.title_label.setObjectName("module_title")
        self.state_menu = ModuleStateMenu(panel)
        self.states_button = QtWidgets.QToolButton(self)
        self.states_button.setText("States")
        self.states_button.setToolTip("Load, save, erase or edit module settings")
        self.states_button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.states_button.setMenu(self.state_menu)
        self.states_button.setAutoRaise(True)
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(2, 0, 2, 0)
        layout.setSpacing(2)
        layout.addWidget(self.collapse_button)
        layout.addWidget(self.title_label)
        layout.addWidget(self.states_button)
        layout.addStretch(1)

    def set_collapsed(self, collapsed):
        if collapsed:
            self.panel.hide_widget()
            self.collapse_button.setArrowType(QtCore.Qt.RightArrow)
            self.collapse_button.setToolTip("Show module controls")
            self.collapse_button.setAccessibleName("Expand module")
        else:
            self.panel.show_widget()
            self.collapse_button.setArrowType(QtCore.Qt.DownArrow)
            self.collapse_button.setToolTip("Hide module controls")
            self.collapse_button.setAccessibleName("Collapse module")


class ReducedModuleWidget(QtWidgets.QGroupBox):
    """
    Base class for a module Widget.

    In general, this is one of the DockWidget of the Pyrpl MainWindow.
    """

    attribute_changed = QtCore.Signal()
    title_pos = (12, 0)

    def __init__(self, name, module, parent=None):
        super().__init__(parent)
        self._logger = logging.getLogger(__name__)
        self.module = module
        self.name = name
        self.attribute_widgets = OrderedDict()
        self.yml_editors = (
            dict()
        )  # optional widgets to edit the yml code of module on a per-state basis
        self.init_gui()  # performs the automatic gui creation based on register_names
        # self.setStyleSheet("ModuleWidget{border:0;color: transparent;}")
        # frames and title hidden for software_modules
        # ModuleManagerWidget sets them visible for the HardwareModuleWidgets...
        self.create_title_bar()
        self.change_ownership()  # also sets the title
        self.module._signal_launcher.connect_widget(self)

    def init_main_layout(self, orientation="horizontal"):
        self.root_layout = QtWidgets.QHBoxLayout()
        self.main_widget = QtWidgets.QWidget()
        self.root_layout.addWidget(self.main_widget)
        if orientation == "vertical":
            self.main_layout = QtWidgets.QVBoxLayout()
        else:
            self.main_layout = QtWidgets.QHBoxLayout()
        self.main_widget.setLayout(self.main_layout)
        self.setLayout(self.root_layout)

    def show_widget(self):
        """shows the widget after it has been hidden"""
        self.main_widget.show()

    def hide_widget(self):
        """shows the widget after it has been hidden"""
        self.main_widget.hide()

    def init_gui(self):
        """
        To be overwritten in derived class
        :return:
        """
        self.init_main_layout()
        self.init_attribute_layout()

    def init_attribute_layout(self):
        """
        Automatically creates the gui properties for the register_widgets in register_names.
        :return:
        """
        if "\n" in self.module._gui_attributes:
            self.attributes_layout = QtWidgets.QVBoxLayout()
            self.main_layout.addLayout(self.attributes_layout)
            self.attribute_layout = QtWidgets.QHBoxLayout()
            self.attributes_layout.addLayout(self.attribute_layout)
        else:
            self.attribute_layout = QtWidgets.QHBoxLayout()
            self.main_layout.addLayout(self.attribute_layout)
        for attr_name in self.module._gui_attributes:
            if attr_name == "\n":
                # next row (left-aligned like the last one)
                self.attribute_layout.addStretch(1)
                self.attribute_layout = QtWidgets.QHBoxLayout()
                self.attributes_layout.addLayout(self.attribute_layout)
                continue
            else:
                getattr(self.module, attr_name)  # needed for
                # passing the instance to the descriptor
                attribute = getattr(self.module.__class__, attr_name)
                if callable(attribute):
                    # assume that attribute is a function
                    widget = QtWidgets.QPushButton(attr_name.replace("_", " "))
                    doc = "\n".join(line.strip() for line in (attribute.__doc__ or "").splitlines())
                    widget.setToolTip(f"{attr_name}()\n{doc.strip()}".strip())
                    widget.clicked.connect(getattr(self.module, attr_name))
                else:
                    # standard case: make attribute widget
                    widget = attribute._create_widget(self.module)
                    if widget is None:
                        continue
                    widget.value_changed.connect(self.attribute_changed)
            self.attribute_widgets[attr_name] = widget
            self.attribute_layout.addWidget(widget)
        self.attribute_layout.addStretch(1)

    def update_attribute_by_name(self, name, new_value_list):
        """
        SLOT: don't change name unless you know what you are doing
        Updates a specific attribute. New value is passed as a 1-element list
        to avoid typing problems in signal-slot.
        """
        if name in self.module._gui_attributes:
            widget = self.attribute_widgets[str(name)]
            try:  # try to propagate the change of attribute to the widget
                widget.update_attribute_by_name(new_value_list)
            except (AttributeError, KeyError, IndexError, RuntimeError, TypeError, ValueError):
                # directly set the widget value otherwise
                self.attribute_widgets[str(name)].widget_value = new_value_list[0]

    def change_options(self, select_attribute_name, new_options):
        """
        SLOT: don't change name unless you know what you are doing
        New options should be displayed for some SelectAttribute.
        """
        if select_attribute_name in self.module._gui_attributes:
            self.attribute_widgets[str(select_attribute_name)].change_options(new_options)

    def refresh_filter_options(self, filter_attribute_name):
        """
        SLOT: don't change name unless you know what you are doing
        New options should be displayed for some FilterProperty.
        """
        if filter_attribute_name in self.module._gui_attributes:
            self.attribute_widgets[str(filter_attribute_name)].refresh_options(self.module)

    def change_ownership(self):
        """
        SLOT: don't change name unless you know what you are doing
        Display the new ownership
        """
        # name = self.module.pyrpl.name + " - " + self.module.name
        name = self.module.name
        if self.module.owner is not None:
            self.setEnabled(False)
            self.set_title(name + " (" + self.module.owner + ")")
        else:
            self.setEnabled(True)
            self.set_title(name)

    def set_title(self, title):
        return self.setTitle(str(title))

    def create_title_bar(self):
        # manage spacings of title bar / box around module
        for v in [self.main_layout]:
            v.setSpacing(0)
            v.setContentsMargins(5, 1, 0, 0)

    def save_curve(self, x_values, y_values, **attributes):
        """
        Saves the curve in some database system.
        To change the database system, overwrite this function
        or patch Module.curvedb if the interface is identical.

        :param  x_values: numpy array with x values
        :param  y_values: numpy array with y values
        :param  attributes: extra curve parameters (such as relevant module settings)
        """
        c = self.curve_class.create(x_values, y_values, **attributes)
        c.name = attributes["curve_name"]
        return c


class ModuleWidget(ReducedModuleWidget):
    """
    Base class for a module Widget. In general, this is one of the DockWidget of the Pyrpl
    MainWindow.
    """

    def set_title(self, title):
        if hasattr(self, "title_label"):  # Manager widgets have no title bar.
            self.title_label.setText(str(title))

    def create_title_bar(self):
        self.title_bar = ModuleTitleBar(self)
        self.title_label = self.title_bar.title_label
        self.layout().setMenuBar(self.title_bar)
        self.layout().setContentsMargins(0, 0, 0, 0)

    def contextMenuEvent(self, event):
        if hasattr(self, "title_bar"):
            self.title_bar.state_menu.exec_(event.globalPos())
        else:
            super().contextMenuEvent(event)
