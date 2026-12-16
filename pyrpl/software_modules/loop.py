"""
Defines a number of Loop modules to be used to perform periodically a task
"""

import contextlib

import numpy as np
import pyqtgraph as pg
from qtpy import QtCore

from ..modules import Module
from ..pyrpl_utils import time


class Loop(Module):
    def __init__(
        self,
        parent,
        name="loop",
        interval=1.0,
        autostart=True,
        loop_function=None,
        setup_function=None,
        teardown_function=None,
        **kwargs,
    ):
        # parent is parent pyrpl module
        # name is important for the right config file section name
        # optionally, init_function, loop_function, and clear_function can be passed
        # as arguments
        super().__init__(parent, name=name)
        self.kwargs = kwargs  # allows using kwargs in setup_loop
        if setup_function is not None:
            self.setup_loop = setup_function
        if loop_function is not None:
            self.loop = loop_function
        if teardown_function is not None:
            self.teardown_loop = teardown_function
        self._ended = False  # becomes True when loop is ended
        # One timer per loop (it used to be a class attribute shared by all
        # loops, which then ran at the pace of the last one and could not be
        # stopped independently). main_loop starts it again after each cycle.
        self.timer = QtCore.QTimer()
        self.timer.setSingleShot(True)
        # interval in seconds
        self.interval = interval

        self.timer.timeout.connect(self.main_loop)
        self.n = 0  # counter for the number of loops
        _ = self.time  # initialize start time in internal time format
        # call custom initialization (excluded above)
        try:
            self.setup_loop()
        except TypeError:
            # allows to pass instance functions of the parent module as arguments as well
            self.setup_loop(self.parent, self)
        if autostart:
            self.main_loop()

    @property
    def time(self):
        """time since start of the loop"""
        try:
            return time() - self.loop_start_time
        except AttributeError:
            self.loop_start_time = time()
            return 0

    @property
    def interval(self):
        return float(self.timer.interval()) / 1000.0

    @interval.setter
    def interval(self, val):
        self.timer.setInterval(int(val * 1000))

    def _clear(self):
        self._ended = True
        self.timer.stop()
        with contextlib.suppress(TypeError, RuntimeError):  # not connected
            self.timer.timeout.disconnect(self.main_loop)
        try:
            self.teardown_loop()
        except TypeError:
            # allows to pass instance functions of the parent module as arguments as well
            self.teardown_loop(self.parent, self)
        super()._clear()

    def main_loop(self):
        try:
            try:
                self.loop()
            except TypeError:
                # allows to pass instance functions of the parent module as arguments as well
                try:
                    self.loop(self.parent, self)
                except TypeError:
                    self.loop(self.parent)
        except Exception as e:
            # we do not want the loop to stop launching the next cycle (code
            # below this) if there is an exception raised by the loop function)
            self._logger.error("Error in main_loop of %s: %s", self.name, e)
        # increment counter
        self.n += 1
        if not self._ended:
            self.timer.start()

    def setup_loop(self):
        """put your initialization routine here"""
        pass

    def pause_loop(self):
        self._ended = True

    def start_loop(self):
        self._ended = False
        self.main_loop()

    def loop(self):
        # insert your loop function here
        pass

    def teardown_loop(self):
        """put your destruction routine here"""
        pass

    # useful helpers for precise timing, e.g. of the trigger module
    @property
    def fpga_time(self):
        """current FPGA time in s since startup"""
        return (
            8e-9 * self.pyrpl.rp.trig.current_timestamp / self.pyrpl.rp.frequency_correction
            - self.loop_start_time
        )

    @property
    def trigger_time(self):
        """FPGA time in s when trigger even occured (same frame of reference
        as self.time())"""
        return (
            8e-9 * self.pyrpl.rp.trig.trigger_timestamp / self.pyrpl.rp.frequency_correction
            - self.loop_start_time
        )


class PlotWindow:
    """A plot window whose x axis is the time since its creation [s].

    Without curves, append(red=0.5, green=0.1) appends a point to the curve of
    each color: the first letter of a keyword is the color (r, g, b, c, m, y,
    w, k). append(0.5, 0.1) uses the colors in turn (former usage).

    curves maps the name of each curve to (color, panel): append then takes
    the names of the curves, e.g. append(**{"rms": 0.1}). Each panel is a row
    of the window, with its title as the label of its y axis, and the names of
    its curves in a legend.

    close() closes the window.
    """

    _defaultcolors = ["g", "r", "b", "y", "c", "m", "w", "k"]

    def __init__(self, title="plotwindow", curves=None):
        self.win = pg.GraphicsLayoutWidget(title=title)
        self.win.setWindowTitle(title)
        self.curves = {}
        self._curve_specs = dict(curves or {})
        self._panels = {}
        if self._curve_specs:
            for _color, panel in self._curve_specs.values():
                if panel not in self._panels:
                    if self._panels:
                        self.win.nextRow()
                    plot = self.win.addPlot()
                    plot.setLabel("left", panel)
                    plot.setLabel("bottom", "time [s]")
                    plot.addLegend()
                    plot.showGrid(x=True, y=True, alpha=0.3)
                    self._panels[panel] = plot
            panels = list(self._panels.values())
            for plot in panels[1:]:
                plot.setXLink(panels[0])
            self.pw = panels[0]
        else:
            self.pw = self.win.addPlot()
        self.win.show()
        self.plot_start_time = time()

    def _curve(self, key):
        """The curve of a key of append (created at its first point)."""
        if key not in self.curves:
            if key in self._curve_specs:
                color, panel = self._curve_specs[key]
                self.curves[key] = self._panels[panel].plot(pen=color, name=key)
            else:
                self.curves[key] = self.pw.plot(pen=key)
        return self.curves[key]

    def append(self, *args, **kwargs):
        """Append a point at the current time to each curve given (None:
        no point)."""
        if self._curve_specs:
            points = dict(kwargs)
        else:
            # the first letter of a keyword is the color
            points = {key[0]: value for key, value in kwargs.items()}
            colors = (color for color in self._defaultcolors if color not in points)
            for value in args:
                points[next(colors)] = value
        t = time() - self.plot_start_time
        for key, value in points.items():
            if value is None:
                continue
            curve = self._curve(key)
            x, y = curve.getData()
            if x is None or y is None:
                x, y = np.array([t]), np.array([float(value)])
            else:
                x, y = np.append(x, t), np.append(y, float(value))
            curve.setData(x, y)

    def close(self):
        self.win.close()


class PlotLoop(Loop):
    """A Loop that plots in a PlotWindow (plot=True, the default), or through
    the attribute plotter of its parent. Subclasses may name the window and
    its curves with _plot_title and _plot_curves (see PlotWindow)."""

    _plot_title = None
    _plot_curves = None

    def __init__(self, *args, **kwargs):
        try:
            self.plot = kwargs.pop("plot")
        except KeyError:
            self.plot = True
        try:
            self.plotter = kwargs.pop("plotter")
        except KeyError:
            self.plotter = None
        if self.plot and self.plotter is None:
            title = self._plot_title or kwargs.get("name", "plot")
            self.plot = PlotWindow(title=title, curves=self._plot_curves)
        super().__init__(*args, **kwargs)

    def plotappend(self, *args, **kwargs):
        if self.plot:
            if self.plotter is not None:
                setattr(self.parent, self.plotter, (args, kwargs))
            else:
                try:
                    self.plot.append(*args, **kwargs)
                except Exception as e:
                    self._logger.error("Error occured during plotting in Loop %s: %s", self.name, e)

    def _clear(self):
        super()._clear()
        if hasattr(self, "plot") and hasattr(self.plot, "close"):
            self.plot.close()
