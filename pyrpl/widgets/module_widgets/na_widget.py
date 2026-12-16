"""
The network analyzer records the coherent response of the signal at the port
:code:`input` to a sinusoidal excitation of variable frequency sent to the
output selected in :code:`output_direct`.

.. note:: If :code:`output_direct='off'`, another module's input can be set
          to :code:`networkanalyzer` to test its response to a frequency sweep.

* :attr:`~pyrpl.software_modules.network_analyzer.NetworkAnalyzer.amplitude`
  sets the amplitude of the sinusoidal excitation in Volts.
* :attr:`~pyrpl.software_modules.network_analyzer.NetworkAnalyzer.start_freq`
  / :attr:`~pyrpl.software_modules.network_analyzer.NetworkAnalyzer.stop_freq`
  define the frequency range over which a transfer function is recorded.
  Swapping the values of :code:`start_freq` and :code:`stop_freq` reverses the
  direction of the frequency sweep. Setting :code:`stop_freq = start_freq`
  enables the "zero-span" mode, where the coherent response at a constant
  frequency is recorded as a function of time.
* :attr:`~pyrpl.software_modules.network_analyzer.NetworkAnalyzer.points`
  defines the number of frequency points in the recorded transfer function.
  It is limited so that the frequency step stays at least the resolution of
  the frequency register (125 MHz / 2**32, about 0.029 Hz). When this limit
  is below 100 000 points, the label shows it, e.g. "points (max 688)" for a
  20 Hz span.
* :attr:`~pyrpl.software_modules.network_analyzer.NetworkAnalyzer.rbw` is
  the cutoff frequency of the low-pass filter after demodulation. Furthermore,
  the time :math:`\\tau` spent to record each point is
  :math:`\\tau =` (:code:`sleeptimes` + :code:`average_per_point`) / :code:`rbw`.
* :attr:`~pyrpl.software_modules.network_analyzer.NetworkAnalyzer.sleeptimes`
  is the time, in units of 1 / :code:`rbw`, that each point waits for the
  filters to settle before the averaging starts. Each point keeps a fraction
  of its difference with the previous point: about 3.5 % for the default
  0.5, 0.015 % for 1.5. Increase it to measure sharp resonances.
* :attr:`~pyrpl.software_modules.network_analyzer.NetworkAnalyzer.average_per_point`:
  Each point is averaged inside the FPGA before being retrieved by the
  client computer that runs PyRPL. You should increase this parameter or
  decrease :code:`rbw` if the communication time between the Red Pitaya and
  the client computer limits the acquisition speed.
* :attr:`~pyrpl.software_modules.network_analyzer.NetworkAnalyzer.acbandwidth`
  is the cutoff frequency of a high-pass filter applied to the input before
  demodulation. A setting of zero disables the high-pass filter.
* :attr:`~pyrpl.software_modules.network_analyzer.NetworkAnalyzer.logscale`
  enables the use of a logarithmic scale for the frequency axis, resulting in
  a logarithmic distribution of the frequency points as well.
* :attr:`~pyrpl.software_modules.network_analyzer.NetworkAnalyzer.unwrap_phase`
  unwraps the plotted phase along the sweep: it continues beyond +-180 deg
  (e.g. across a resonance or with a delay) instead of jumping by 360 deg.
  Saved curves keep the complex response; the exported phase is unwrapped too.
* :attr:`~pyrpl.software_modules.network_analyzer.NetworkAnalyzer.infer_open_loop_tf`
  applies the transformation :math:`T \\rightarrow \\frac{T}{1+T}` to the displayed
  transfer function to correct for the effect of a closed feedback loop
  (not implemented at the moment).
"""

from time import time

import numpy as np
import pyqtgraph as pg
from qtpy import QtCore, QtWidgets

from ..spinbox import NumberSpinBox
from .acquisition_module_widget import AcquisitionModuleWidget


class NaWidget(AcquisitionModuleWidget):
    """
    Network Analyzer Tab.
    """

    starting_update_rate = 0.2  # this would be a good idea to change this number dynamically when
    # the curve becomes more and more expensive to display.
    CHUNK_SIZE = 500
    # the label of points shows the maximum number of points (set by the
    # frequency resolution) when it is below this value: larger limits are
    # never reached in practice
    SHOW_POINTS_LIMIT_BELOW = 100_000

    def init_gui(self):
        """
        Sets up the gui
        """
        # self.main_layout = QtWidgets.QVBoxLayout()
        self.init_main_layout(orientation="vertical")
        self.init_attribute_layout()
        self.button_layout = QtWidgets.QHBoxLayout()
        # self.setLayout(self.main_layout)
        self.setWindowTitle("NA")
        self.win = pg.GraphicsLayoutWidget(title="Magnitude")

        self.label_benchmark = pg.LabelItem(justify="right")
        self.win.addItem(self.label_benchmark, row=0, col=0)
        self._last_benchmark_value = np.nan

        self.win_phase = pg.GraphicsLayoutWidget(title="Phase")
        self.plot_item = self.win.addPlot(row=1, col=0, title="Magnitude (dB)")
        self.plot_item_phase = self.win_phase.addPlot(row=1, col=0, title="Phase (deg)")
        self.plot_item_phase.setXLink(self.plot_item)
        self.button_single = QtWidgets.QPushButton("Run single")
        self.button_single.my_label = "Single"
        self.button_continuous = QtWidgets.QPushButton("Run continuous")
        self.button_continuous.my_label = "Continuous"
        self.button_stop = QtWidgets.QPushButton("Stop")

        self.button_save = QtWidgets.QPushButton("Save curve")

        self.chunks = []  # self.plot_item.plot(pen='y')
        self.chunks_phase = []
        self.main_layout.addWidget(self.win)
        self.main_layout.addWidget(self.win_phase)

        aws = self.attribute_widgets
        self.attribute_layout.removeWidget(aws["trace_average"])
        self.attribute_layout.removeWidget(aws["curve_name"])

        ######################
        self.groups = {}
        self.layout_groups = {}
        for label, wids in [
            ("Channels", ["input", "output_direct"]),
            ("Frequency", ["start_freq", "stop_freq", "points", "logscale"]),
            ("Setup", ["amplitude", "acbandwidth", "display_unit", "unwrap_phase"]),
            ("Averaging", ["average_per_point", "rbw", "sleeptimes"]),
            ("Auto-bandwidth", ["auto_bandwidth", "q_factor_min"]),
            (
                "Auto-amplitude",
                ["auto_amplitude", "target_dbv", "auto_amp_min", "auto_amp_max"],
            ),
        ]:
            self.groups[label] = QtWidgets.QGroupBox(label)
            self.layout_groups[label] = QtWidgets.QGridLayout()
            self.groups[label].setLayout(self.layout_groups[label])
            self.attribute_layout.addWidget(self.groups[label])
            for index, wid in enumerate(wids):
                self.attribute_layout.removeWidget(aws[wid])
                self.layout_groups[label].addWidget(
                    aws[wid], int(index % 2 + 1), int(index / 2 + 1)
                )
        #########################

        # self.button_layout.addWidget(aws["trace_average"])
        # self.button_layout.addWidget(aws["curve_name"])

        super().init_gui()
        # self.button_layout.addWidget(self.button_single)
        # self.button_layout.addWidget(self.button_continuous)
        # self.button_layout.addWidget(self.button_stop)
        # self.button_layout.addWidget(self.button_save)
        # self.main_layout.addLayout(self.button_layout)

        # self.button_single.clicked.connect(self.run_single_clicked)
        # self.button_continuous.clicked.connect(self.run_continuous_clicked)
        # self.button_stop.clicked.connect(self.button_stop_clicked)
        # self.button_save.clicked.connect(self.save_clicked)

        self.arrow = pg.ArrowItem()
        self.arrow.setVisible(False)
        self.arrow_phase = pg.ArrowItem()
        self.arrow_phase.setVisible(False)
        # the arrows mark the current point: they must not set the y range
        # (after a change of display_unit, the curve would be squashed)
        self.plot_item.addItem(self.arrow, ignoreBounds=True)
        self.plot_item_phase.addItem(self.arrow_phase, ignoreBounds=True)
        self._arrow_index = 0  # point marked by the arrows
        self.last_updated_point = 0
        self.last_updated_time = 0
        # self.display_state(self.module.running_state)
        self.update_running_buttons()
        self.update_period = self.starting_update_rate  # also modified in clear_curve.
        self.update_magnitude_title()

        # Not sure why the stretch factors in button_layout are not good by
        # default...
        # self.button_layout.setStretchFactor(self.button_single, 1)
        # self.button_layout.setStretchFactor(self.button_continuous, 1)
        # self.button_layout.setStretchFactor(self.button_stop, 1)
        # self.button_layout.setStretchFactor(self.button_save, 1)
        self.x_log_toggled()  # Set the axis in logscale if it has to be
        self.update_points_maximum()

    def update_points_maximum(self):
        """
        Limits the points spinbox to module.max_points, so that the frequency
        step cannot be finer than the resolution of the frequency register,
        and shows the limit next to the label.
        """
        widget = self.attribute_widgets["points"]
        max_points = self.module.max_points
        # NumberSpinBox.setMaximum, because IntSpinBox.setMaximum also resizes
        # the box to the number of digits of the maximum
        NumberSpinBox.setMaximum(widget.widget, max_points)
        if hasattr(widget, "label"):
            show = max_points < self.SHOW_POINTS_LIMIT_BELOW
            widget.label.setText(f"points (max {max_points})" if show else "points")
        tooltip = self.module.__class__.points.__doc__
        if not self.module.is_zero_span():
            tooltip += (
                f"\nWith this span, at most {max_points} points: the frequency "
                f"step must stay above {self.module.frequency_resolution:.4f} Hz."
            )
        widget.setToolTip(tooltip)

    def autoscale(self):
        """
        log_mode = self.module.logscale
        self.plot_item.setLogMode(x=log_mod, y=None) # this seems also needed
        self.plot_item_phase.setLogMode(x=log_mod, y=None)
        """
        xrange = sorted([self.module.start_freq, self.module.stop_freq])
        if self.module.is_zero_span():
            # x is the time since the first point: let it follow the data
            self.plot_item.enableAutoRange(axis="x")
        else:
            if self.module.logscale:  # the view works in log10(x) in log mode
                xrange = list(np.log10(xrange))
            self.plot_item.setXRange(*xrange)  # phase plot is x-linked
        # y may have been fixed by zooming: follow the new data
        self.plot_item.enableAutoRange(axis="y")
        self.plot_item_phase.enableAutoRange(axis="y")

    def clear_curve(self):
        """
        Removes the curve of the previous run, at the start of a new run, and
        rescales the axes to the new frequency span.
        """
        self.update_period = self.starting_update_rate  # let's assume update of curve takes 50 ms
        for chunk in self.chunks:
            self.plot_item.removeItem(chunk)
        for chunk_phase in self.chunks_phase:
            self.plot_item_phase.removeItem(chunk_phase)
        self.chunks = []
        self.chunks_phase = []
        self.last_updated_point = 0
        self.last_updated_time = 0
        self.arrow.setVisible(False)
        self.arrow_phase.setVisible(False)
        self.label_benchmark.setText("")
        self.autoscale()

    def x_log_toggled(self):
        """
        change x_log of axis
        """
        log_mod = self.module.logscale
        self.plot_item.setLogMode(x=log_mod, y=None)  # this seems also needed
        self.plot_item_phase.setLogMode(x=log_mod, y=None)
        for chunk, chunk_phase in zip(self.chunks, self.chunks_phase):
            chunk.setLogMode(log_mod, None)
            chunk_phase.setLogMode(log_mod, None)

    def scan_finished(self):
        """
        if in run continuous, needs to redisplay the number of averages
        """
        self.update_current_average()
        self.update_point(
            self.module.points - 1, force=True
        )  # make sure all points in the scan are updated

    def set_benchmark_text(self, text):
        self.label_benchmark.setText(text)

    def update_point(self, index, force=False):
        """
        To speed things up, the curves are plotted by chunks of
        self.CHUNK_SIZE points. All points between last_updated_point and
        index will be redrawn.
        """
        # APP.processEvents()  # Give hand back to the gui since timer intervals might be very short
        last_chunk_index = self.last_updated_point // self.CHUNK_SIZE
        current_chunk_index = index // self.CHUNK_SIZE

        rate = self.module.measured_time_per_point
        if not np.isnan(rate) and self._last_benchmark_value != rate:
            theory = self.module.time_per_point
            self.set_benchmark_text(f"ms/pt: {rate * 1000:.1f} (theory: {theory * 1000:.1f})")

        if force or (time() - self.last_updated_time > self.update_period):
            # if last update time was a long time ago,
            # update plot, otherwise we would spend more time plotting things
            # than acquiring data...
            stop = min(self.CHUNK_SIZE * (current_chunk_index + 1), self.module.last_valid_point)
            phase = self._phase(stop)  # once for all the chunks
            for chunk_index in range(last_chunk_index, current_chunk_index + 1):
                self.update_chunk(chunk_index, phase)  # eventually several chunks to redraw
            self.last_updated_point = index
            self.last_updated_time = time()

            # draw arrow
            cur = self.module.current_point - 1
            visible = self.module.last_valid_point != cur + 1
            logscale = self.module.logscale
            freq = self.module.data_x[cur]
            xpos = np.log10(freq) if logscale else freq
            if cur > 0:
                self._arrow_index = cur
                self.arrow.setPos(xpos, self._magnitude(self.module.data_avg[cur], cur))
                self.arrow.setVisible(visible)
                self.arrow_phase.setPos(xpos, self._phase(cur + 1)[cur])
                self.arrow_phase.setVisible(visible)

    def _magnitude(self, data, index=slice(None)):
        """magnitude of data_avg[index] in the module's display_unit"""
        return self.module.magnitude_in_display_unit(data, index)

    def update_magnitude_title(self):
        if self.module.display_unit == "Vpk":
            self.plot_item.setTitle("Amplitude (Vpk)")
        else:
            self.plot_item.setTitle("Magnitude (dB)")

    def redraw_chunks(self):
        """redraws the whole curve (magnitude and phase) from the module data"""
        if not self.chunks:
            return
        phase = self._phase(self.module.last_valid_point)
        for chunk_index in range(len(self.chunks)):
            self.update_chunk(chunk_index, phase)

    def display_unit_changed(self):
        """redraws the magnitude, and moves the arrow, in the new unit"""
        self.update_magnitude_title()
        self.redraw_chunks()
        data = getattr(self.module, "data_avg", None)  # None before the first run
        index = self._arrow_index
        if data is not None and index < len(data):
            self.arrow.setPos(self.arrow.pos().x(), self._magnitude(data[index], index))
        self.plot_item.enableAutoRange(axis="y")

    def unwrap_phase_changed(self):
        """redraws the phase, wrapped or unwrapped, and moves its arrow"""
        self.redraw_chunks()
        data = getattr(self.module, "data_avg", None)  # None before the first run
        index = self._arrow_index
        if data is not None and index < len(data):
            self.arrow_phase.setPos(self.arrow_phase.pos().x(), self._phase(index + 1)[index])
        self.plot_item_phase.enableAutoRange(axis="y")

    def _phase(self, stop):
        """
        Phase [deg] of the points data_avg[:stop], as plotted. The unwrapped
        phase of a point depends on all the points before it: it is computed
        from the start of the sweep, so that the chunks of the curve join.
        """
        return self.module.displayed_phase(self.module.data_avg[:stop])

    def update_attribute_by_name(self, name, new_value_list):
        super().update_attribute_by_name(name, new_value_list)
        if name == "_running_state":
            # self.display_state(self.module.running_state)
            self.update_running_buttons()
        if name == "display_unit":
            self.display_unit_changed()
        if name == "unwrap_phase":
            self.unwrap_phase_changed()
        if name in ("start_freq", "stop_freq", "logscale"):
            self.update_points_maximum()

    def update_chunk(self, chunk_index, phase=None):
        """
        updates curve # chunk_index with the data from the module

        phase: the plotted phase of data_avg from the first point (see
        _phase), to compute it only once when several chunks are redrawn.
        """
        while (
            len(self.chunks) <= chunk_index
        ):  # create as many chunks as needed to reach chunk_index (in principle only
            # one curve should be missing at most)
            chunk = self.plot_item.plot(pen="y")
            chunk_phase = self.plot_item_phase.plot(pen=None, symbol="o")
            self.chunks.append(chunk)
            self.chunks_phase.append(chunk_phase)
            log_mod = self.module.logscale
            chunk.setLogMode(log_mod, None)
            chunk_phase.setLogMode(log_mod, None)

        sl = slice(
            max(0, self.CHUNK_SIZE * chunk_index - 1),
            min(self.CHUNK_SIZE * (chunk_index + 1), self.module.last_valid_point),
            1,
        )  # make sure there is an overlap between slices
        data = self.module.data_avg[sl]
        x = np.real(self.module.data_x[sl])
        self.chunks[chunk_index].setData(x, self._magnitude(data, sl))
        if phase is None or len(phase) < sl.stop:  # more points arrived meanwhile
            phase = self._phase(sl.stop)
        self.chunks_phase[chunk_index].setData(x, phase[sl])

    # def run_continuous_clicked(self):
    #    """
    #    launches a continuous run
    #    """
    #    if str(self.button_continuous.text()).startswith("Pause"):
    #        self.module.pause()
    #    else:
    #        self.module.continuous()

    # def run_single_clicked(self):
    #    """
    #    launches a single acquisition
    #    """
    #    if str(self.button_single.text()).startswith("Pause"):
    #        self.module.pause()
    #    else:
    #        self.module.single_async()

    # def save_clicked(self):
    #    """
    #    Save the current curve.
    #    """
    #    self.module.save_curve()

    def display_state(self, running_state):
        """
        Displays one of the possible states
        "running_continuous", "running_single", "paused_continuous", "paused_single", "stopped"
        """
        if running_state not in [
            "running_continuous",
            "running_single",
            "paused",
            "stopped",
        ]:
            raise ValueError(
                "Na running_state should be either "
                "running_continuous, "
                "running_single, "
                "paused or "
                "stopped"
            )
        if running_state == "running_continuous":
            self.button_single.setEnabled(False)
            self.button_single.setText("Run single")
            self.button_continuous.setEnabled(True)
            self.button_continuous.setText("Pause")
            return
        if running_state == "running_single":
            self.button_single.setEnabled(True)
            self.button_single.setText("Pause")
            self.button_continuous.setEnabled(False)
            self.button_continuous.setText("Run continuous")
            return
        if running_state == "paused":
            self.button_continuous.setText("Resume continuous")
            self.button_single.setText("Run single")
            self.button_continuous.setEnabled(True)
            self.button_single.setEnabled(False)
            return
        if running_state == "stopped":
            self.button_continuous.setText("Run continuous")
            self.button_single.setText("Run single")
            self.button_continuous.setEnabled(True)
            self.button_single.setEnabled(True)
            return

    # def button_stop_clicked(self):
    #    """
    #    Going to stop will impose a setup_average before next run.
    #    """
    #    self.module.stop()


class MyGraphicsWindow(pg.GraphicsLayoutWidget):
    def __init__(self, title, parent_widget):
        super().__init__(title=title)
        self.parent_widget = parent_widget
        self.setToolTip(
            "IIR transfer function: \n"
            "----------------------\n"
            "CTRL + Left click: add one more pole. \n"
            "SHIFT + Left click: add one more zero\n"
            "Left Click: select pole"
            "(other possibility: click on the '+j' labels below the graph)\n"
            "Left/Right arrows: change imaginary part (frequency) of the current pole or zero\n"
            "Up/Down arrows; change the real part (width) of the current pole or zero. \n"
            "Poles are represented by 'X', zeros by 'O'"
        )

    def mousePressEvent(self, *args, **kwds):
        event = args[0]
        try:
            modifier = int(event.modifiers())
            it = self.getItem(0, 0)
            pos = it.mapToScene(event.pos())  #  + it.vb.pos()
            point = it.vb.mapSceneToView(pos)
            x, _y = point.x(), point.y()
            x = 10**x
            new_z = -100 - 1.0j * x
            if modifier == QtCore.Qt.CTRL:
                self.parent_widget.module.poles += [new_z]
                self.parent_widget.attribute_widgets["poles"].set_selected(-1)
            if modifier == QtCore.Qt.SHIFT:
                self.parent_widget.module.zeros += [new_z]
                self.parent_widget.attribute_widgets["zeros"].set_selected(-1)
        except Exception as e:
            self.parent_widget.module._logger.error(e)
        return super(pg.GraphicsLayoutWidget, self).mousePressEvent(*args, **kwds)
