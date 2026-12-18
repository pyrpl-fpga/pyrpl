"""
Widget of the curve viewer: the list of the saved curves (left), the plot
(middle), and the name, comment and parameters of the selected curve (right),
in panes that can be resized. See :mod:`pyrpl.software_modules.curve_viewer`.
"""

import os
import re

import pyqtgraph as pg
from qtpy import QtCore, QtWidgets

from ...curvedb import CurveDB
from .base_module_widget import ReducedModuleWidget

_PK_ROLE = QtCore.Qt.UserRole


def axis_title(label, unit):
    """'frequency', 'Hz' -> 'frequency (Hz)'"""
    return f"{label} ({unit})" if unit else label


def _short_date(date):
    """'2026-12-16T14:03:12' -> '2026-12-16 14:03'"""
    return str(date or "").replace("T", " ")[:16]


class CurveViewerWidget(ReducedModuleWidget):
    """
    Curve viewer: the list of the saved curves, the plot of the selected and
    ticked curves, and the name, comment and parameters of the selected
    curve.
    """

    # the list follows the curves saved by other programs (e.g. a notebook)
    POLL_INTERVAL_MS = 2000
    _colors = ["y", "c", "m", "g", "r", (255, 128, 0), "b", "w"]
    _export_dir = ""

    def init_gui(self):
        self._items = {}  # tree items by pk
        self._index = {}  # summaries of the curves, by pk
        self._poll_signature = None
        self.init_main_layout(orientation="vertical")
        self._make_attribute_widgets()
        self.splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        self.splitter.addWidget(self._make_list_pane())
        self.splitter.addWidget(self._make_plot_pane())
        self.splitter.addWidget(self._make_details_pane())
        self.splitter.setStretchFactor(0, 2)
        self.splitter.setStretchFactor(1, 5)
        self.splitter.setStretchFactor(2, 2)
        self.splitter.setSizes([320, 800, 280])
        self.main_layout.addWidget(self.splitter)
        # several changes in a row (e.g. a curve deleted with its childs)
        # refresh the list once
        self._refresh_timer = QtCore.QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(0)
        self._refresh_timer.timeout.connect(self.refresh_list)
        self._poll_timer = QtCore.QTimer(self)
        self._poll_timer.setInterval(self.POLL_INTERVAL_MS)
        self._poll_timer.timeout.connect(self.poll_curves)
        self._poll_timer.start()
        self.refresh_list()
        self.update_plot()

    def _make_attribute_widgets(self):
        for name in self.module._gui_attributes:
            getattr(self.module, name)  # passes the instance to the descriptor
            widget = getattr(type(self.module), name)._create_widget(self.module)
            widget.value_changed.connect(self.attribute_changed)
            self.attribute_widgets[name] = widget

    def _make_list_pane(self):
        pane = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QtWidgets.QHBoxLayout()
        self.filter_edit = QtWidgets.QLineEdit()
        self.filter_edit.setPlaceholderText("filter by name or id")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self.apply_filter)
        row.addWidget(self.filter_edit, 1)
        self.button_refresh = QtWidgets.QPushButton("Refresh")
        self.button_refresh.setToolTip("List the saved curves again")
        self.button_refresh.clicked.connect(self.module.refresh_curve_list)
        row.addWidget(self.button_refresh)
        layout.addLayout(row)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setHeaderLabels(["id", "name", "date"])
        self.tree.setUniformRowHeights(True)
        self.tree.setToolTip(
            "Select a curve to plot it and see its parameters. Tick other curves "
            "to plot them with it."
        )
        self.tree.currentItemChanged.connect(self._item_selected)
        self.tree.itemChanged.connect(self._item_checked)
        layout.addWidget(self.tree)
        return pane

    def _make_plot_pane(self):
        pane = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QtWidgets.QHBoxLayout()
        for name in ["log_x", "unwrap_phase", "show_childs"]:
            widget = self.attribute_widgets[name]
            widget.set_horizontal()
            row.addWidget(widget)
        row.addStretch(1)
        layout.addLayout(row)
        self.plot_widget = pg.GraphicsLayoutWidget()
        self.plot_magnitude = self.plot_widget.addPlot(row=0, col=0)
        self.plot_magnitude.showGrid(x=True, y=True, alpha=0.3)
        self.legend = self.plot_magnitude.addLegend()
        self.plot_phase = self.plot_widget.addPlot(row=1, col=0)
        self.plot_phase.showGrid(x=True, y=True, alpha=0.3)
        self.plot_phase.setXLink(self.plot_magnitude)
        self.plot_phase.setLabel("left", "phase (deg)")
        layout.addWidget(self.plot_widget, 1)
        return pane

    @staticmethod
    def _label_on_top(attribute_widget):
        """puts the label of an attribute widget right above its field, which
        takes the free height"""
        layout = attribute_widget.layout_v
        for i in range(layout.count()):
            layout.setStretch(i, 1 if layout.itemAt(i).widget() is attribute_widget.widget else 0)

    def _make_details_pane(self):
        pane = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 0, 0)
        name = self.attribute_widgets["curve_name"]
        name.widget.setMaximumWidth(16777215)
        comment = self.attribute_widgets["comment"]
        comment.widget.setMaximumHeight(80)
        params = self.attribute_widgets["params"]
        for widget in (name, comment, params):
            self._label_on_top(widget)
        layout.addWidget(name)
        layout.addWidget(comment)
        layout.addWidget(params, 1)
        row = QtWidgets.QHBoxLayout()
        self.button_save = QtWidgets.QPushButton("Save")
        self.button_save.setToolTip("Save the name, comment and parameters with the curve")
        self.button_save.clicked.connect(self.module.save_params)
        self.button_export = QtWidgets.QPushButton("Export...")
        self.button_export.setToolTip("Write the curve to a CSV file")
        self.button_export.clicked.connect(self.export_clicked)
        self.button_delete = QtWidgets.QPushButton("Delete")
        self.button_delete.setToolTip("Delete the curve and the curves listed under it")
        self.button_delete.clicked.connect(self.delete_clicked)
        for button in [self.button_save, self.button_export, self.button_delete]:
            row.addWidget(button)
        layout.addLayout(row)
        return pane

    # slots of the signals of the module
    # ----------------------------------
    def update_attribute_by_name(self, name, new_value_list):
        if name == "pk":
            self._select_item(new_value_list[0])
        elif name == "overlay":
            self._set_checked(new_value_list[0])
        else:
            super().update_attribute_by_name(name, new_value_list)

    def change_options(self, select_attribute_name, new_options):
        pass  # the options of pk are the curves: the list follows curves_changed

    def curves_changed(self):
        """a curve was saved or deleted: refresh the list (once for several
        changes in a row)"""
        self._refresh_timer.start()

    def plot_changed(self):
        self.update_plot()

    # list of curves
    # --------------
    def refresh_list(self):
        """Lists the saved curves, keeping the selection, the ticks and the
        expanded items."""
        self._refresh_timer.stop()
        index = self.module.curve_index()
        self._index = index
        checked = set(self.module.overlay)
        expanded = {pk for pk, item in self._items.items() if item.isExpanded()}
        childs = {}
        for pk, summary in index.items():
            parent = summary.get("parent")
            if parent in index and parent != pk:
                childs.setdefault(parent, []).append(pk)
        roots = [pk for pk, s in index.items() if s.get("parent") not in index]
        self.tree.blockSignals(True)
        try:
            self.tree.clear()
            self._items = {}

            def add(pk, parent_item):
                if pk in self._items:  # a loop in the hierarchy
                    return
                summary = index[pk]
                item = QtWidgets.QTreeWidgetItem(
                    [str(pk), summary.get("name", ""), _short_date(summary.get("date"))]
                )
                item.setData(0, _PK_ROLE, pk)
                item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
                item.setCheckState(0, QtCore.Qt.Checked if pk in checked else QtCore.Qt.Unchecked)
                item.setToolTip(1, summary.get("name", ""))
                if parent_item is None:
                    self.tree.addTopLevelItem(item)
                else:
                    parent_item.addChild(item)
                self._items[pk] = item
                for child in sorted(childs.get(pk, [])):
                    add(child, item)

            for pk in sorted(roots, reverse=True):
                add(pk, None)
            for pk in sorted(set(index) - set(self._items), reverse=True):
                add(pk, None)  # curves of a loop in the hierarchy
            for pk in expanded & set(self._items):
                self._items[pk].setExpanded(True)
            self.tree.resizeColumnToContents(0)
            self.tree.resizeColumnToContents(2)
        finally:
            self.tree.blockSignals(False)
        self._select_item(self.module.pk, list_new_curve=False)
        self.apply_filter()
        self._poll_signature = self.module_curves_signature()
        stale = [pk for pk in self.module.overlay if pk not in index]
        if stale:  # a ticked curve was deleted
            self.module.overlay = [pk for pk in self.module.overlay if pk in index]

    def _select_item(self, pk, list_new_curve=True):
        item = self._items.get(pk)
        self.tree.blockSignals(True)
        try:
            if item is None:
                self.tree.setCurrentItem(None)
                exists = getattr(CurveDB, "exists", lambda pk: False)  # custom databases
                if list_new_curve and pk is not None and pk >= 0 and exists(pk):
                    self.curves_changed()  # saved since the last refresh: list it
                return
            parent = item.parent()
            while parent is not None:
                parent.setExpanded(True)
                parent = parent.parent()
            self.tree.setCurrentItem(item)
            self.tree.scrollToItem(item)
        finally:
            self.tree.blockSignals(False)

    def _set_checked(self, pks):
        pks = set(pks)
        self.tree.blockSignals(True)
        try:
            for pk, item in self._items.items():
                state = QtCore.Qt.Checked if pk in pks else QtCore.Qt.Unchecked
                if item.checkState(0) != state:
                    item.setCheckState(0, state)
        finally:
            self.tree.blockSignals(False)

    def _item_selected(self, current, previous):
        if current is None:
            return
        pk = current.data(0, _PK_ROLE)
        if pk != self.module.pk:
            self.module.pk = pk

    def _item_checked(self, item, column):
        if column != 0:
            return
        checked = {pk for pk, it in self._items.items() if it.checkState(0) == QtCore.Qt.Checked}
        overlay = [pk for pk in self.module.overlay if pk in checked]  # keep the order
        overlay += sorted(checked - set(overlay))
        if overlay != self.module.overlay:
            self.module.overlay = overlay

    def apply_filter(self):
        """Shows only the curves whose name (or id) contains the text of the
        filter field, with the curves they are listed under."""
        text = self.filter_edit.text().strip().lower()
        for i in range(self.tree.topLevelItemCount()):
            self._filter_item(self.tree.topLevelItem(i), text)

    def _filter_item(self, item, text):
        visible_child = False
        for i in range(item.childCount()):
            visible_child = self._filter_item(item.child(i), text) or visible_child
        match = not text or text in item.text(1).lower() or text == item.text(0)
        item.setHidden(not (match or visible_child))
        if text and visible_child:
            item.setExpanded(True)
        return match or visible_child

    def module_curves_signature(self):
        """A value that changes when a curve is added or deleted, also by
        another program: the time of the curve directory and the time and size
        of the newest curve (its file is created empty, then written)."""
        dirname = getattr(CurveDB, "_dirname", None)
        if dirname is None or not hasattr(CurveDB, "_filename"):  # custom database
            return None
        try:
            signature = [os.stat(dirname).st_mtime_ns]
            if self._index:
                newest = os.stat(CurveDB._filename(max(self._index)))
                signature += [newest.st_mtime_ns, newest.st_size]
        except (OSError, AttributeError):
            return None
        return signature

    def poll_curves(self):
        """refreshes the list when another program saved or deleted a curve"""
        if not self.isVisible():
            return
        signature = self.module_curves_signature()
        if signature is not None and signature != self._poll_signature:
            self.module._curve_cache.clear()  # a plotted curve may have changed
            self.refresh_list()

    # plot
    # ----
    def update_plot(self):
        """Plots the selected curve, its children and the ticked curves."""
        traces, axes = self.module.plot_data()
        self.plot_magnitude.clear()
        self.plot_phase.clear()
        log_x = self.module.log_x
        has_phase = any(trace["phase"] is not None for trace in traces)
        for i, trace in enumerate(traces):
            x, magnitude, phase = trace["x"], trace["magnitude"], trace["phase"]
            if log_x:  # no x <= 0 on a log axis
                keep = x > 0
                x, magnitude = x[keep], magnitude[keep]
                phase = None if phase is None else phase[keep]
            pen = pg.mkPen(self._colors[i % len(self._colors)], width=2 if i == 0 else 1)
            self.plot_magnitude.plot(x, magnitude, pen=pen, name=trace["label"])
            if phase is not None:
                self.plot_phase.plot(x, phase, pen=pen)
        for plot in (self.plot_magnitude, self.plot_phase):
            plot.setLogMode(x=log_x, y=False)
            plot.enableAutoRange()
        self.plot_phase.setVisible(has_phase)
        self.plot_magnitude.setLabel("left", axes["y_label"], units=axes["y_unit"])
        # the x axis is labeled under the lowest plot; no SI prefix on a log
        # axis (its ticks are powers of 10 of the unit)
        if log_x:
            x_axis = dict(text=axis_title(axes["x_label"], axes["x_unit"]), units=None)
        else:
            x_axis = dict(text=axes["x_label"], units=axes["x_unit"])
        self.plot_magnitude.setLabel("bottom", **(dict(text="") if has_phase else x_axis))
        self.plot_phase.setLabel("bottom", **x_axis)

    # buttons
    # -------
    def _descendants(self, pk):
        """number of curves listed under curve pk"""
        item = self._items.get(pk)
        if item is None:
            return 0
        count, stack = 0, [item]
        while stack:
            current = stack.pop()
            count += current.childCount()
            stack += [current.child(i) for i in range(current.childCount())]
        return count

    def delete_clicked(self):
        curve = self.module.curve
        if curve is None:
            return
        n = self._descendants(curve.pk)
        text = f"Delete curve {curve.pk} '{curve.params.get('name', '')}'"
        if n:
            text += f" and the {n} curve{'s' if n > 1 else ''} listed under it"
        answer = QtWidgets.QMessageBox.question(
            self,
            "Delete curve",
            text + "?",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No,
        )
        if answer == QtWidgets.QMessageBox.Yes:
            self.module.delete_curve()

    def export_clicked(self):
        curve = self.module.curve
        if curve is None:
            return
        name = re.sub(r"[^\w\-. ]+", "_", str(curve.params.get("name", ""))).strip()
        default = os.path.join(CurveViewerWidget._export_dir, f"{curve.pk} {name}".strip() + ".csv")
        filename, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Export curve", default, "CSV files (*.csv);;All files (*)"
        )
        if not filename:  # cancelled
            return
        CurveViewerWidget._export_dir = os.path.dirname(filename)
        try:
            self.module.export_curve(filename)
        except Exception:
            self._logger.exception("Could not export curve to %s", filename)
