"""
The curve viewer browses the curves saved by PyRPL, e.g. with the "Save
curve" button of the scope, network analyzer, spectrum analyzer or signal
plotter, or with ``CurveDB.create()`` in a script.

* The list shows the curves, newest first, with their id, name and date. The
  curves saved together (e.g. the two channels of the scope) are listed under
  the first one. The list updates by itself when a curve is saved or deleted,
  also by another program (e.g. a notebook) after a few seconds. The filter
  field above it keeps the curves whose name (or id) contains its text.
* Selecting a curve plots it, and shows its name, comment and parameters.
  They can be edited, then saved with the curve (``save_params``).
* Ticked curves are plotted together with the selected one, to compare them
  (``overlay``). With ``show_childs``, the curves listed under the selected
  one are plotted with it.
* The axes follow the module that saved the curve: frequency in log scale for
  a network analyzer curve saved in log scale (``log_x``), magnitude in dB and
  phase of complex curves (``unwrap_phase`` unwraps it), spectra in the unit
  they were displayed in.
* "Export..." writes the selected curve to a CSV file, "Delete" deletes it
  with the curves listed under it (after a confirmation).

In a script::

    viewer = p.curveviewer
    viewer.curve = na.save_curve()  # select a curve (or its id)
    viewer.overlay = [12, 15]  # plot curves 12 and 15 with it
    viewer.comment = "after the alignment"
    viewer.save_params()  # saves the name, comment and parameters
"""

import logging
import sys

import numpy as np
from qtpy import QtCore

from ..attributes import (
    BaseProperty,
    BoolProperty,
    CurveSelectProperty,
    StringProperty,
    TextProperty,
)
from ..curvedb import CurveDB
from ..memory import MemoryTree, load
from ..modules import Module, SignalLauncher
from ..widgets.module_widgets.curve_viewer_widget import CurveViewerWidget, axis_title

logger = logging.getLogger(name=__name__)

# parameters shown in their own field (name, comment) or kept for the
# hierarchy of the curves (childs, parent): not in the parameter text
OWN_FIELDS = ("name", "comment")
HIERARCHY = ("childs", "parent")
_CURVE_ERRORS = (OSError, EOFError, ValueError, TypeError, KeyError)


def curve_kind(params):
    """
    Returns the class name of the module that saved a curve with these
    parameters ("NetworkAnalyzer", "SpectrumAnalyzer", "Scope",
    "SignalPlotter", ...), or None if unknown. Curves saved before the
    module was recorded are recognized by their parameters.
    """
    module_class = params.get("module_class")
    if module_class:
        return str(module_class)
    if "curve_unit" in params and "rbw" in params:
        return "SpectrumAnalyzer"
    if "start_freq" in params and "stop_freq" in params:
        return "NetworkAnalyzer"
    if "duration" in params and "trigger_source" in params:
        return "Scope"
    return None


def curve_axes(params):
    """
    Returns dict(x_label, x_unit, y_label, y_unit, log_x): how to plot a
    curve with these parameters. The units (None if there is none) take SI
    prefixes in the plot (e.g. ms); the labels of quantities that must not
    (dB, V^2) include their unit.
    """
    kind = curve_kind(params)
    x_unit = params.get("x_unit") or None
    y_unit = params.get("y_unit") or None
    axes = dict(x_label="x", x_unit=x_unit, y_label="y", y_unit=y_unit, log_x=False)
    if kind == "NetworkAnalyzer":
        if params.get("start_freq") == params.get("stop_freq"):  # zero span
            axes.update(x_label="time", x_unit="s")
        else:
            axes.update(x_label="frequency", x_unit="Hz")
            axes["log_x"] = bool(params.get("logscale", False))
        axes.update(y_label="magnitude (dB)", y_unit=None)
    elif kind == "SpectrumAnalyzer":
        axes.update(x_label="frequency", x_unit="Hz")
        axes.update(y_label=f"spectrum ({_spectrum_unit(params)})", y_unit=None)
    elif kind in ("Scope", "SignalPlotter") or x_unit == "s":
        axes.update(x_label="time", x_unit="s", y_label="voltage", y_unit=y_unit or "V")
    return axes


def _spectrum_unit(params):
    """unit in which a spectrum analyzer curve is plotted: its display_unit,
    unless that needs the rbw, which old curves do not have"""
    unit = params.get("display_unit") or "Vpk^2"
    if "/Hz" in unit and not params.get("rbw"):
        unit = "Vpk^2"
    return unit


class _PlotOption(BoolProperty):
    """A display option of the curve viewer: changing it redraws the curves."""

    def value_updated(self, module, value=None, appendix=None):
        value = super().value_updated(module, value, appendix)
        if not module._setup_ongoing:  # setup() redraws at its end
            module._signal_launcher.plot_changed.emit()
        return value


class _CurveListProperty(BaseProperty):
    """A list of curve ids (or curves): changing it redraws the curves."""

    default = ()

    def validate_and_normalize(self, obj, value):
        pks = []
        for curve in value or []:
            pk = int(curve.pk if hasattr(curve, "pk") else curve)
            if pk not in pks:
                pks.append(pk)
        return pks

    def get_value(self, obj):
        return list(super().get_value(obj))

    def value_updated(self, module, value=None, appendix=None):
        value = super().value_updated(module, value, appendix)
        if not module._setup_ongoing:
            module._signal_launcher.plot_changed.emit()
        return value


class CurveViewerSignalLauncher(SignalLauncher):
    # the list of curves changed: a curve was saved or deleted
    curves_changed = QtCore.Signal()
    # the plotted curves or the display options changed
    plot_changed = QtCore.Signal()


class CurveViewer(Module):
    """
    This Module allows to browse through curves that were taken with pyrpl
    """

    _widget_class = CurveViewerWidget
    _signal_launcher = CurveViewerSignalLauncher
    # widgets created by CurveViewerWidget (it lays them out itself)
    _gui_attributes = [
        "curve_name",
        "comment",
        "params",
        "log_x",
        "unwrap_phase",
        "show_childs",
    ]
    _setup_attributes = ["unwrap_phase", "show_childs"]
    pk = CurveSelectProperty(doc="id (pk) of the selected curve, -1 for none", call_setup=True)
    curve_name = StringProperty(doc="name of the selected curve (saved by save_params)")
    comment = TextProperty(doc="comment of the selected curve (saved by save_params)")
    params = TextProperty(
        doc="parameters of the selected curve in YAML, except its name, comment and "
        "hierarchy (saved by save_params)"
    )
    log_x = _PlotOption(
        doc="logarithmic frequency axis. Set from the curve when one is selected: "
        "a network analyzer curve saved with logscale is plotted in log scale."
    )
    unwrap_phase = _PlotOption(
        doc="unwraps the phase of complex curves: it continues beyond +-180 deg "
        "instead of jumping by 360 deg"
    )
    show_childs = _PlotOption(
        default=True,
        doc="plots the curves listed under the selected curve with it (e.g. the "
        "second channel of the scope)",
    )
    overlay = _CurveListProperty(
        doc="ids of the curves plotted with the selected curve (ticked in the list)"
    )

    def __init__(self, parent, name=None):
        self._curve_cache = {}  # curves loaded to plot them, by pk
        self._curve_object = None
        super().__init__(parent, name=name)
        if hasattr(CurveDB, "add_listener"):
            CurveDB.add_listener(self._curves_changed)

    @property
    def curve(self):
        """the selected curve (CurveDB object, None if none). Set a curve or its
        id to select it."""
        return self._curve_object

    @curve.setter
    def curve(self, value):
        self.pk = value

    def _setup(self):
        curve = getattr(self, "_pk_object", None)  # loaded by the pk property
        self._curve_object = curve
        if curve is None:
            self.curve_name = ""
            self.comment = ""
            self.params = ""
        else:
            params = dict(curve.params)
            self.curve_name = str(params.get("name", ""))
            self.comment = str(params.get("comment") or "")
            shown = {k: v for k, v in params.items() if k not in OWN_FIELDS + HIERARCHY}
            self.params = MemoryTree()._get_yml(shown) if shown else ""
            self.log_x = curve_axes(params)["log_x"]
        self._signal_launcher.plot_changed.emit()

    def _curves_changed(self, event, pk):
        """called by CurveDB when a curve is saved or deleted (maybe from
        another thread)"""
        self._curve_cache.pop(pk, None)
        self._signal_launcher.curves_changed.emit()

    def _clear(self):
        if hasattr(CurveDB, "remove_listener"):
            CurveDB.remove_listener(self._curves_changed)
        super()._clear()

    @staticmethod
    def curve_index():
        """
        Returns {pk: summary} for all saved curves, where summary is a dict
        with the keys name, date, module, parent and childs (see
        CurveDB.index()).
        """
        if hasattr(CurveDB, "index"):
            return {pk: s for pk, s in CurveDB.index().items() if not s.get("error")}
        index = {}  # custom curve databases (global_config.general.curvedb)
        for curve in CurveDB.all():
            params = curve.params
            index[curve.pk] = dict(
                name=str(params.get("name", "")),
                date=str(params.get("date", "")),
                module=params.get("module"),
                parent=params.get("parent"),
                childs=list(params.get("childs") or []),
            )
        return index

    def refresh_curve_list(self):
        """Lists the saved curves again (e.g. after a change by another
        program)."""
        self._curve_cache.clear()
        self._signal_launcher.curves_changed.emit()

    def save_params(self):
        """Saves the name, comment and parameters shown with the selected
        curve."""
        curve = self._curve_object
        if curve is None:
            return
        params = load(self.params) if self.params.strip() else {}
        if not isinstance(params, dict):
            self._logger.error("The curve parameters must be a YAML mapping: they were not saved.")
            return
        new_params = {"name": self.curve_name}
        new_params.update({k: v for k, v in params.items() if k not in OWN_FIELDS + HIERARCHY})
        if self.comment.strip():
            new_params["comment"] = self.comment
        for key in HIERARCHY:  # not editable here
            if key in curve.params:
                new_params[key] = curve.params[key]
        curve.params = new_params
        curve.save()

    def delete_curve(self):
        """Deletes the selected curve and the curves listed under it, then
        selects the next curve of the list."""
        curve = self._curve_object
        if curve is None:
            return
        pk = curve.pk
        self._logger.info("Curve with id %s will be deleted!", pk)
        curve.delete()
        remaining = sorted(self.curve_index(), reverse=True)
        self.overlay = [p for p in self.overlay if p in remaining]
        older = [p for p in remaining if p < pk]
        self.pk = older[0] if older else (remaining[0] if remaining else -1)

    def export_curve(self, filename):
        """
        Writes the selected curve to the comma-separated text file filename:
        header lines starting with '#' (the parameters of the curve, then the
        column names), then x and y. A complex curve has the columns real,
        imag, magnitude (dB) and phase (deg). Read it back e.g. with
        numpy.loadtxt(filename, delimiter=",").
        """
        curve = self._curve_object
        if curve is None:
            self._logger.error("No curve selected: nothing to export.")
            return None
        x, y = (np.asarray(a) for a in curve.data)
        axes = curve_axes(curve.params)
        x_label = axis_title(axes["x_label"], axes["x_unit"])
        if np.iscomplexobj(y):
            names = [x_label, "real", "imag", "magnitude (dB)", "phase (deg)"]
            columns = [
                np.real(x),
                y.real,
                y.imag,
                20.0 * np.log10(np.abs(y) + sys.float_info.epsilon),
                np.angle(y, deg=True),
            ]
        else:
            names, columns = [x_label, "y"], [np.real(x), y]
        lines = [f"pyrpl curve {curve.pk} export"]
        lines += [f"{key}: {value}" for key, value in curve.params.items()]
        lines.append(",".join(names))
        np.savetxt(
            filename,
            np.column_stack(columns),
            fmt="%.12g",
            delimiter=",",
            header="\n".join(lines),
        )
        return filename

    def _get_curve(self, pk):
        """the curve pk (the selected one, or loaded once), None if it does not
        exist"""
        if self._curve_object is not None and self._curve_object.pk == pk:
            return self._curve_object
        if pk not in self._curve_cache:
            try:
                self._curve_cache[pk] = CurveDB.get(pk)
            except _CURVE_ERRORS:
                return None
        return self._curve_cache[pk]

    def plotted_pks(self):
        """ids of the plotted curves: the selected curve, its children if
        show_childs, and the curves of overlay"""
        pks = []
        curve = self._curve_object
        if curve is not None:
            pks.append(curve.pk)
            if self.show_childs:
                childs = curve.params.get("childs") or []
                pks += [int(pk) for pk in childs if int(pk) not in pks]
        pks += [pk for pk in self.overlay if pk not in pks]
        return pks

    def plot_data(self):
        """
        Returns (traces, axes): the curves to plot (see plotted_pks), as dicts
        with the keys pk, label, x, magnitude and phase (None for real data),
        and the axes of the first one (see curve_axes).

        The magnitude of complex data is in dB, the phase in deg (unwrapped if
        unwrap_phase); spectrum analyzer curves are in their display unit.
        """
        traces = []
        axes = curve_axes({})
        for pk in self.plotted_pks():
            curve = self._get_curve(pk)
            if curve is None:
                continue
            if not traces:
                axes = curve_axes(curve.params)
            traces.append(self._trace(curve))
        return traces, axes

    def _trace(self, curve):
        params = curve.params
        x, y = (np.asarray(a) for a in curve.data)
        is_complex = np.iscomplexobj(y) and not np.isreal(y).all()
        if curve_kind(params) == "SpectrumAnalyzer":
            from .spectrum_analyzer import SpectrumAnalyzer

            rbw = params.get("rbw") or 1.0
            magnitude = SpectrumAnalyzer.data_to_unit(y, _spectrum_unit(params), rbw)
        elif is_complex:
            magnitude = 20.0 * np.log10(np.abs(y) + sys.float_info.epsilon)
        else:
            magnitude = np.real(y)
        phase = None
        if is_complex:
            phase = np.angle(y)
            if self.unwrap_phase:
                phase = np.unwrap(phase)
            phase = np.rad2deg(phase)
        return dict(
            pk=curve.pk,
            label=f"{curve.pk} {params.get('name', '')}",
            x=np.real(x).astype(float),
            magnitude=np.asarray(magnitude, dtype=float),
            phase=phase,
        )
