"""
ModuleManagerWidgets are just a frame containing several identical module widgets such as iqs, pids
or asgs
"""

from qtpy import QtCore, QtGui, QtWidgets

from .base_module_widget import ModuleWidget
from .schematics import IqSchematic


class ModuleManagerWidget(ModuleWidget):
    add_stretch = True

    def create_title_bar(self):
        """
        ModuleManagerWidgets don't have a title bar
        """
        self.setStyleSheet(
            "ModuleManagerWidget{border:0;color:transparent;}"
        )  # frames and title hidden for software_modules

    def init_gui(self):
        self.main_layout = QtWidgets.QVBoxLayout()
        self.module_widgets = []

        for _index, mod in enumerate(self.module.all_modules):
            module_widget = mod._create_widget()
            # frames and titles visible only for sub-modules of Managers
            # module_widget.setStyleSheet("ModuleWidget{border: 1px dashed gray;color: black;}")
            self.module_widgets.append(module_widget)
            self.main_layout.addWidget(module_widget)
        if self.add_stretch:
            self.main_layout.addStretch(5)  # streth space between Managers preferentially.
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self.setLayout(self.main_layout)

    def contextMenuEvent(self, event):
        for widget in self.module_widgets:
            if widget.geometry().contains(event.pos()) and widget.module.owner is not None:
                act = QtWidgets.QAction(f"Free {widget.module.name}", self)
                act.triggered.connect(widget.module.free)
                menu = QtWidgets.QMenu()
                menu.addAction(act)
                menu.exec_(event.globalPos())


class PidManagerWidget(ModuleManagerWidget):
    pass


class AsgManagerWidget(ModuleManagerWidget):
    pass


class ArithmeticManagerWidget(ModuleManagerWidget):
    pass


class CordicManagerWidget(ModuleManagerWidget):
    pass


class ScopeManagerWidget(ModuleManagerWidget):
    add_stretch = False  # Scope should expand maximally


class IirManagerWidget(ModuleManagerWidget):
    pass


class PwmManagerWidget(ModuleManagerWidget):
    pass


class IqManagerWidget(ModuleManagerWidget):
    def init_gui(self):
        """
        In addition to the normal ModuleManagerWidget stacking of module attributes, the
        IqManagerWidget displays a schematic of the iq  module internal logic.
        """
        super().init_gui()
        self.schematic = IqSchematic(self.module_widgets[0].attribute_widgets, parent=self)
        self.button_schematic = QtWidgets.QToolButton()
        self.button_schematic.setText("Schematic")
        self.button_schematic.setToolTip("Show or hide the signal path of the IQ modules")
        self.button_schematic.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.button_schematic.setAutoRaise(True)
        self.button_schematic.clicked.connect(
            lambda: self.show_schematic(self.schematic.isHidden())
        )
        # above the stretch
        position = len(self.module_widgets)
        self.main_layout.insertWidget(position, self.schematic)
        self.main_layout.insertWidget(
            position + 1, self.button_schematic, alignment=QtCore.Qt.AlignHCenter
        )
        self.show_schematic(False)

    def show_schematic(self, visible):
        self.schematic.setVisible(visible)
        self.button_schematic.setArrowType(QtCore.Qt.UpArrow if visible else QtCore.Qt.DownArrow)
        self.update()

    def paintEvent(self, event):
        """Shades the columns of the schematic, up to the settings above it."""
        if not self.schematic.isHidden():
            painter = QtGui.QPainter(self)
            painter.translate(self.schematic.x(), 0)
            self.schematic.paint_columns(painter, self.schematic.geometry().bottom() + 1)
            painter.end()
        super().paintEvent(event)
