"""Tests of the curve viewer software module and of the curve database."""

import gc
import json
import os

import numpy as np
import pytest
from qtpy import QtCore, QtWidgets

from ..curvedb import CurveDB
from ..software_modules import CurveViewer
from ..software_modules.curve_viewer import curve_axes, curve_kind

# passes on the simulated (_FAKE_) Red Pitaya too
pytestmark = pytest.mark.simulation

FREQUENCIES = np.logspace(3, 6, 101)


@pytest.fixture
def curve_dir(tmp_path, monkeypatch):
    """an empty curve directory, instead of the one of the user"""
    monkeypatch.setattr(CurveDB, "_dirname", str(tmp_path))
    return tmp_path


@pytest.fixture
def viewer(hardware_session, curve_dir):
    """the curve viewer, browsing an empty curve directory"""
    pyrpl = hardware_session.pyrpl
    # the configuration of the session may not load a curve viewer
    viewer = getattr(pyrpl, "curveviewer", None)
    if viewer is None:
        viewer = getattr(pyrpl, "_test_curveviewer", None)
    if viewer is None:
        viewer = pyrpl._test_curveviewer = CurveViewer(pyrpl, "curveviewer")
    viewer.refresh_curve_list()  # forget the curves of another directory
    viewer.overlay = []
    viewer.pk = -1
    yield viewer
    viewer.overlay = []
    viewer.pk = -1
    viewer.refresh_curve_list()


def _na_curve(name, **params):
    """a complex curve like those of the network analyzer (a delay: the phase
    turns 3 times)"""
    response = np.exp(-2j * np.pi * FREQUENCIES * 3e-6) / (1 + 1j * FREQUENCIES / 1e5)
    params = (
        dict(start_freq=1e3, stop_freq=1e6, logscale=True, rbw=500, module_class="NetworkAnalyzer")
        | params
    )
    return CurveDB.create(FREQUENCIES, response, name=name, **params)


def _scope_curves(name="scope"):
    """two channels saved like the scope does: ch2 is a child of ch1"""
    t = np.linspace(0, 1e-3, 50)
    ch1 = CurveDB.create(t, np.sin(2e4 * t), name=f"{name} ch1", module_class="Scope")
    ch2 = CurveDB.create(t, np.cos(2e4 * t), name=f"{name} ch2", module_class="Scope")
    ch1.add_child(ch2)
    return ch1, ch2


def _process_events():
    for _ in range(3):
        QtWidgets.QApplication.processEvents()


# --------------------------------------------------------------------------
# curve database
# --------------------------------------------------------------------------
def test_index_lists_names_dates_and_hierarchy(curve_dir):
    ch1, ch2 = _scope_curves()
    na = _na_curve("na", date="2026-12-16T10:00:00")
    index = CurveDB.index()
    assert set(index) == {ch1.pk, ch2.pk, na.pk}
    assert index[ch1.pk]["name"] == "scope ch1"
    assert index[ch1.pk]["childs"] == [ch2.pk]
    assert index[ch2.pk]["parent"] == ch1.pk
    assert index[na.pk]["parent"] is None
    assert index[na.pk]["date"] == "2026-12-16T10:00:00"
    assert index[ch1.pk]["date"]  # from the file time, for curves without date
    cache = json.loads((curve_dir / CurveDB.index_filename).read_text())
    assert set(cache["curves"]) == {str(pk) for pk in index}


def test_index_reads_only_changed_curves(curve_dir, monkeypatch):
    curves = [_na_curve(f"curve {i}") for i in range(3)]
    CurveDB.index()
    loads = []
    load_file = CurveDB._load_file.__func__
    monkeypatch.setattr(
        CurveDB, "_load_file", classmethod(lambda cls, pk: loads.append(pk) or load_file(cls, pk))
    )
    CurveDB.index()
    assert loads == []  # all from the cache
    curves[1].params["name"] = "renamed"
    curves[1].save()
    index = CurveDB.index()
    assert loads == [curves[1].pk]
    assert index[curves[1].pk]["name"] == "renamed"
    curves[2].delete()
    assert curves[2].pk not in CurveDB.index()


def test_index_is_rebuilt_when_damaged(curve_dir):
    curve = _na_curve("na")
    (curve_dir / CurveDB.index_filename).write_text("{not json")
    assert CurveDB.index()[curve.pk]["name"] == "na"


def test_index_marks_a_curve_not_saved_yet(curve_dir, viewer):
    curve = _na_curve("na")
    reserved = CurveDB(name="not saved yet")
    pk = reserved.pk  # creates the empty file that reserves the pk
    assert CurveDB.index()[pk].get("error")
    assert set(viewer.curve_index()) == {curve.pk}


def test_listeners_follow_saves_and_deletes(curve_dir):
    events = []

    class Listener:
        def changed(self, event, pk):
            events.append((event, pk))

    listener = Listener()
    CurveDB.add_listener(listener.changed)
    curve = _na_curve("na")
    curve.delete()
    assert ("save", curve.pk) in events
    assert events[-1] == ("delete", curve.pk)
    # only a weak reference is kept
    del listener
    gc.collect()
    events.clear()
    _na_curve("another")
    assert events == []


@pytest.mark.parametrize("child_first", [True, False])
def test_deleting_linked_curves_in_any_order(curve_dir, child_first):
    """The tests delete the curves they saved in any order: a curve already
    deleted with its parent, or a deleted child, must not raise."""
    ch1, ch2 = _scope_curves()
    for curve in (ch2, ch1) if child_first else (ch1, ch2):
        curve.delete()
    assert CurveDB.all_pks() == []


def test_curve_kind_and_axes_of_older_curves():
    """curves saved before the module was recorded are recognized by their
    parameters"""
    assert curve_kind({"start_freq": 1e3, "stop_freq": 1e6, "rbw": 1e3}) == "NetworkAnalyzer"
    assert curve_kind({"curve_unit": "Vpk^2", "rbw": 10, "span": 1e5}) == "SpectrumAnalyzer"
    assert curve_kind({"duration": 1e-3, "trigger_source": "immediately"}) == "Scope"
    assert curve_kind({"name": "x"}) is None
    axes = curve_axes({"start_freq": 1e3, "stop_freq": 1e6, "logscale": True})
    assert axes["log_x"] and axes["x_label"] == "frequency" and axes["x_unit"] == "Hz"
    assert curve_axes({"start_freq": 1e3, "stop_freq": 1e3})["x_label"] == "time"  # zero span
    sa = curve_axes({"curve_unit": "Vpk^2", "rbw": 10, "display_unit": "dB(Vpk^2)"})
    assert sa["y_label"] == "spectrum (dB(Vpk^2))" and sa["y_unit"] is None
    # no rbw to convert into a density: plotted in Vpk^2
    old_sa = {"curve_unit": "Vpk^2", "rbw": None, "span": 1, "display_unit": "Vrms^2/Hz"}
    assert curve_axes(old_sa)["y_label"] == "spectrum (Vpk^2)"
    assert curve_axes({"x_unit": "s", "y_unit": "V"})["x_unit"] == "s"


# --------------------------------------------------------------------------
# curve viewer module
# --------------------------------------------------------------------------
def test_save_params(viewer):
    """The name, comment and parameters edited in the curve viewer are saved
    with the curve, which keeps its hierarchy."""
    ch1, ch2 = _scope_curves()
    curve = CurveDB.create([0.0, 1.0], [2.0, 3.0], name="test_curve_viewer", a=1)
    viewer.pk = curve.pk
    assert viewer.curve is not None and viewer.curve.pk == curve.pk
    assert viewer.curve_name == "test_curve_viewer"
    assert "name" not in viewer.params and "childs" not in viewer.params
    viewer.params = viewer.params.replace("a: 1", "a: 2")
    viewer.save_params()
    params = CurveDB.get(curve.pk).params
    assert params["a"] == 2
    assert params["name"] == "test_curve_viewer"
    # rename, comment, and the hierarchy is kept
    viewer.curve = ch2
    viewer.curve_name = "renamed"
    viewer.comment = "line 1\nline 2"
    viewer.save_params()
    params = CurveDB.get(ch2.pk).params
    assert params["name"] == "renamed"
    assert params["comment"] == "line 1\nline 2"
    assert params["parent"] == ch1.pk
    viewer.pk = ch1.pk
    viewer.pk = ch2.pk
    assert viewer.comment == "line 1\nline 2"
    # not a mapping: nothing saved
    viewer.params = "- a list"
    viewer.save_params()
    assert CurveDB.get(ch2.pk).params["name"] == "renamed"


def test_plot_data(viewer):
    na = _na_curve("na")
    ch1, ch2 = _scope_curves()
    viewer.pk = na.pk
    assert viewer.log_x  # saved with logscale
    traces, axes = viewer.plot_data()
    assert [trace["pk"] for trace in traces] == [na.pk]
    assert axes["y_label"] == "magnitude (dB)"
    (trace,) = traces
    assert trace["magnitude"][0] == pytest.approx(0.0, abs=1e-3)
    assert np.all(np.abs(trace["phase"]) <= 180.0)
    viewer.unwrap_phase = True
    try:
        phase = viewer.plot_data()[0][0]["phase"]
        assert phase[-1] < -3 * 360.0  # the delay turns the phase 3 times
    finally:
        viewer.unwrap_phase = False
    # the scope: its second channel is plotted with it, the ticked curves too
    viewer.pk = ch1.pk
    assert not viewer.log_x
    traces, axes = viewer.plot_data()
    assert [trace["pk"] for trace in traces] == [ch1.pk, ch2.pk]
    assert (axes["x_label"], axes["x_unit"], axes["y_unit"]) == ("time", "s", "V")
    assert all(trace["phase"] is None for trace in traces)
    viewer.overlay = [na.pk]
    assert viewer.plotted_pks() == [ch1.pk, ch2.pk, na.pk]
    viewer.show_childs = False
    try:
        assert viewer.plotted_pks() == [ch1.pk, na.pk]
    finally:
        viewer.show_childs = True


def test_spectrum_analyzer_curves_in_their_display_unit(viewer):
    power = np.array([2.0, 8.0])  # Vpk^2
    params = dict(curve_unit="Vpk^2", rbw=4.0, module_class="SpectrumAnalyzer")
    curve = CurveDB.create([1e3, 2e3], power, name="sa", display_unit="Vrms^2/Hz", **params)
    viewer.pk = curve.pk
    (trace,), axes = viewer.plot_data()
    assert trace["magnitude"] == pytest.approx(power / 2 / 4.0)
    assert axes["y_label"] == "spectrum (Vrms^2/Hz)"
    cross = CurveDB.create([1e3, 2e3], [1j, -2.0], name="cross", display_unit="Vpk^2", **params)
    viewer.pk = cross.pk
    (trace,), _ = viewer.plot_data()
    assert trace["magnitude"] == pytest.approx([1.0, 2.0])
    assert trace["phase"] == pytest.approx([90.0, 180.0])


def test_delete_curve_selects_the_next_one(viewer):
    older = _na_curve("older")
    ch1, ch2 = _scope_curves()
    newer = _na_curve("newer")
    viewer.overlay = [ch2.pk, newer.pk]
    viewer.pk = ch1.pk
    viewer.delete_curve()  # with its child
    assert not CurveDB.exists(ch1.pk) and not CurveDB.exists(ch2.pk)
    assert viewer.pk == older.pk  # the next one in the list (newest first)
    assert viewer.overlay == [newer.pk]
    viewer.delete_curve()
    viewer.delete_curve()
    assert viewer.pk == -1 and viewer.curve is None
    viewer.delete_curve()  # nothing selected: nothing happens


def test_export_curve(viewer, tmp_path):
    curve = _na_curve("na")
    viewer.pk = curve.pk
    filename = viewer.export_curve(str(tmp_path / "na.csv"))
    data = np.loadtxt(filename, delimiter=",")
    assert data.shape == (len(FREQUENCIES), 5)
    np.testing.assert_allclose(data[:, 0], FREQUENCIES)
    np.testing.assert_allclose(data[:, 1] + 1j * data[:, 2], curve.data[1], rtol=1e-9)
    with open(filename) as f:
        header = f.read().splitlines()
    assert header[0] == f"# pyrpl curve {curve.pk} export"
    assert header[-1 - len(FREQUENCIES)].startswith("# frequency (Hz),real,imag")


def test_saved_curves_record_their_module_and_date(viewer, hardware_session):
    na = hardware_session.pyrpl.networkanalyzer
    curve = na._save_curve(FREQUENCIES, np.ones(len(FREQUENCIES)), name="na")
    params = curve.params
    assert params["module"] == na.name
    assert params["module_class"] == "NetworkAnalyzer"
    assert params["date"][:4].isdigit() and "T" in params["date"]
    assert params["pyrpl_version"]
    # given values are kept
    curve = na._save_curve([0.0], [0.0], name="x", date="2020-01-01T00:00:00")
    assert curve.params["date"] == "2020-01-01T00:00:00"


def test_scope_saves_ch2_as_child_of_ch1(viewer, hardware_session):
    scope = hardware_session.pyrpl.rp.scope
    old = dict(ch1_active=scope.ch1_active, ch2_active=scope.ch2_active)
    try:
        scope.ch1_active, scope.ch2_active = True, True
        scope.data_x = np.linspace(0, 1e-3, 10)
        scope.data_avg = np.ones((2, 10))
        scope.attributes_last_run = dict(scope.setup_attributes)
        ch1, ch2 = scope.save_curve()
        assert ch1.params["childs"] == [ch2.pk]
        assert CurveDB.get(ch2.pk).params["parent"] == ch1.pk
        assert viewer.curve_index()[ch2.pk]["parent"] == ch1.pk
        scope.ch2_active = False
        ch1, ch2 = scope.save_curve()
        assert ch2 is None and not ch1.params["childs"]
    finally:
        scope.ch1_active, scope.ch2_active = old["ch1_active"], old["ch2_active"]


# --------------------------------------------------------------------------
# widget
# --------------------------------------------------------------------------
def _tree_items(widget):
    """{pk: item} of the list"""
    return dict(widget._items)


def test_widget_lists_curves_as_a_tree(viewer, make_widget):
    older = _na_curve("older")
    ch1, ch2 = _scope_curves()
    widget = make_widget(viewer)
    items = _tree_items(widget)
    tree = widget.tree
    # newest first, ch2 under ch1
    assert [tree.topLevelItem(i).data(0, QtCore.Qt.UserRole) for i in range(2)] == [
        ch1.pk,
        older.pk,
    ]
    assert items[ch2.pk].parent() is items[ch1.pk]
    assert items[ch1.pk].text(1) == "scope ch1"
    # selection in both directions
    tree.setCurrentItem(items[older.pk])
    assert viewer.pk == older.pk
    viewer.pk = ch2.pk
    assert tree.currentItem() is items[ch2.pk]
    # ticks in both directions
    items[older.pk].setCheckState(0, QtCore.Qt.Checked)
    assert viewer.overlay == [older.pk]
    viewer.overlay = [ch1.pk]
    assert items[ch1.pk].checkState(0) == QtCore.Qt.Checked
    assert items[older.pk].checkState(0) == QtCore.Qt.Unchecked
    # filter: the parent of a matching curve stays visible
    widget.filter_edit.setText("CH2")
    assert not items[ch2.pk].isHidden() and not items[ch1.pk].isHidden()
    assert items[older.pk].isHidden()
    widget.filter_edit.setText("")
    assert not items[older.pk].isHidden()
    # a new curve is listed, the selection and the ticks are kept
    newer = _na_curve("newer")
    _process_events()
    items = _tree_items(widget)
    assert newer.pk in items
    assert tree.currentItem() is items[ch2.pk]
    assert items[ch1.pk].checkState(0) == QtCore.Qt.Checked
    # a deleted curve leaves the list
    newer.delete()
    _process_events()
    assert newer.pk not in _tree_items(widget)


def test_widget_follows_curves_saved_by_another_program(viewer, make_widget, curve_dir):
    curve = _na_curve("na")
    widget = make_widget(viewer)
    widget.show()
    # a file written by another process: no notification, only the poll sees it
    other = CurveDB.create([0.0, 1.0], [0.0, 1.0], name="other", autosave=False)
    CurveDB._listeners, listeners = [], CurveDB._listeners
    try:
        other.save()
    finally:
        CurveDB._listeners = listeners
    _process_events()
    assert other.pk not in _tree_items(widget)
    widget.poll_curves()
    assert set(_tree_items(widget)) == {curve.pk, other.pk}


def test_widget_plot(viewer, make_widget):
    na = _na_curve("na")
    ch1, ch2 = _scope_curves()
    widget = make_widget(viewer)
    viewer.pk = na.pk
    assert len(widget.plot_magnitude.listDataItems()) == 1
    assert widget.plot_phase.isVisible()
    assert widget.plot_magnitude.getAxis("bottom").logMode
    # no SI prefix on a log axis
    assert widget.plot_phase.getAxis("bottom").labelText == "frequency (Hz)"
    viewer.pk = ch1.pk
    viewer.overlay = [na.pk]
    assert len(widget.plot_magnitude.listDataItems()) == 3
    assert len(widget.plot_phase.listDataItems()) == 1  # only na is complex
    assert widget.plot_phase.isVisible()
    assert not widget.plot_magnitude.getAxis("bottom").logMode
    assert widget.plot_magnitude.getAxis("left").labelUnits == "V"
    viewer.overlay = []
    assert len(widget.plot_magnitude.listDataItems()) == 2
    assert not widget.plot_phase.isVisible()
    assert widget.plot_magnitude.getAxis("bottom").labelUnits == "s"


@pytest.mark.parametrize("answer", ["No", "Yes"])
def test_widget_asks_before_deleting(viewer, make_widget, monkeypatch, answer):
    ch1, ch2 = _scope_curves()
    widget = make_widget(viewer)
    viewer.pk = ch1.pk
    questions = []

    def question(parent, title, text, *args):
        questions.append(text)
        return getattr(QtWidgets.QMessageBox, answer)

    monkeypatch.setattr(QtWidgets.QMessageBox, "question", staticmethod(question))
    widget.delete_clicked()
    assert "and the 1 curve listed under it" in questions[0]
    assert CurveDB.exists(ch1.pk) == (answer == "No")
    assert CurveDB.exists(ch2.pk) == (answer == "No")


def test_widget_text_fields_are_plain_text(viewer, make_widget):
    curve = _na_curve("na", comment="<b>not bold</b>")
    widget = make_widget(viewer)
    viewer.pk = curve.pk
    assert widget.attribute_widgets["comment"].widget.toPlainText() == "<b>not bold</b>"


def test_curve_files_are_not_listed_twice(curve_dir):
    """the index and its temporary file are not taken for curves"""
    _na_curve("na")
    CurveDB.index()
    assert os.listdir(curve_dir).count(CurveDB.index_filename) == 1
    assert len(CurveDB.all_pks()) == 1
