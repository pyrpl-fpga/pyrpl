"""
The :class:`~pyrpl.software_modules.spectrum_analyzer.SpectrumAnalyzer`
allows to measure the spectrum (= the squared modulus of the
Fourier-transformed autocorrelation function) of internal and external
signals in PyRPL.

The SpectrumAnalyzer has 2 different working modes:

* :attr:`~pyrpl.software_modules.spectrum_analyzer.SpectrumAnalyzer.baseband` :code:`= True`
  *(baseband mode)*: The Fourier transform is directly applied on the sampled
  data. The frequency range of spectra always starts at zero by design in
  baseband mode. Two inputs can be used in this mode to compute spectra of
  two different signals. Furthermore, the complex cross-spectrum (containing
  magnitude and phase information) between the two inputs can be computed.
* :attr:`~pyrpl.software_modules.spectrum_analyzer.SpectrumAnalyzer.baseband` :code:`= False`
  (*iq-mode - not available in the current version*):
  The input signals are first frequency-shifted by an
  :mod:`~pyrpl.hardware_modules.iq`-module and only then Fourier-transformed.
  This mode allows to study a narrow frequency span around an arbitrary center
  frequency.

The following attributes can be manipulated by the SpectrumAnalyzer widget:

* :attr:`~pyrpl.software_modules.spectrum_analyzer.SpectrumAnalyzer.span`:
  The span of frequencies over which a spectrum is acquired.
  In baseband mode, the actual span is half of this value
  (because no additional information is given in half-spectrum with negative
  frequencies).
* :attr:`~pyrpl.software_modules.spectrum_analyzer.SpectrumAnalyzer.rbw`:
  Resolution bandwidth of the spectrum to acquire (:code:`span` and
  :code:`bandwidth` are linked and cannot be set independently).
* :attr:`~pyrpl.software_modules.spectrum_analyzer.SpectrumAnalyzer.display_unit`:
  The unit in which the spectrum is plotted on the screen. Internally, e.g.
  in saved measurements, all spectra are represented in units of
  :math:`\\mathrm{V}_\\mathrm{pk}^2`.
* :attr:`~pyrpl.software_modules.spectrum_analyzer.SpectrumAnalyzer.window`:
  The type of window used for the Fourier transform. See
  scipy.signal.get_window for a list of available options.
* :attr:`~pyrpl.software_modules.spectrum_analyzer.SpectrumAnalyzer.correct_decimation`:
  Whether to correct the spectrum for the scope's decimation filter (on by
  default). Switch it off for broadband noise that extends beyond the
  Nyquist frequency: the correction then makes the noise rise towards the
  top of the band.
* :attr:`~pyrpl.software_modules.spectrum_analyzer.SpectrumAnalyzer.acbandwidth`
  *(only available with* :code:`baseband=False` *)*: The cut-off frequency of
  the high-pass filter before frequency-shifting (=demodulation) of the input
  signal.
"""

import logging

import numpy as np
from qtpy import QtWidgets

from .. import theme
from ..attribute_widgets import DataWidget
from .acquisition_module_widget import AcquisitionModuleWidget

logger = logging.getLogger(name=__name__)


class SpecAnWidget(AcquisitionModuleWidget):
    _display_max_frequency = 25  # max 25 Hz framerate
    # The settings are laid out on a grid of two rows, one list of attribute
    # names per column, so that the labels and fields of all columns line up.
    _general_columns = [
        ["baseband", "correct_decimation"],
        ["span", "window"],
        ["rbw", "display_unit"],
    ]
    # used only in iq mode (baseband off)
    _iq_mode_columns = [["center", "input"], ["acbandwidth"]]
    # used only in baseband mode
    _baseband_columns = [
        ["display_input1_baseband", "display_input2_baseband"],
        ["input1_baseband", "input2_baseband"],
        ["display_cross_amplitude"],  # , "display_cross_phase"]
    ]

    def init_settings_grid(self):
        """Moves the settings from the attribute row to a grid of two rows."""
        self.settings_grid = QtWidgets.QGridLayout()
        columns = self._general_columns + self._iq_mode_columns + self._baseband_columns
        for column, names in enumerate(columns):
            for row, name in enumerate(names):
                widget = self.attribute_widgets[name]
                self.attribute_layout.removeWidget(widget)
                self.settings_grid.addWidget(widget, row, column)
        # Extra height goes below the rows: a field of a column with a single
        # setting stays next to its label.
        self.settings_grid.setRowStretch(2, 1)
        self.attribute_layout.addLayout(self.settings_grid)

    def init_gui(self):
        """
        Sets up the gui.
        """
        self.ch_col = (
            (theme.DARK_MAGENTA, theme.DARK_BLUE, theme.DARK_GREEN)
            if theme.dark_theme_enabled()
            else ("magenta", "blue", "green")
        )
        self.last_data = None
        self.init_main_layout(orientation="vertical")
        # self.main_layout = QtWidgets.QVBoxLayout()
        self.module.__dict__["curve_name"] = "pyrpl spectrum"
        self.init_attribute_layout()
        self.init_settings_grid()

        self.button_layout = QtWidgets.QHBoxLayout()
        # self.setLayout(self.main_layout)
        # self.setWindowTitle("Spec. An.")
        # self.win = pg.GraphicsLayoutWidget(title="PSD")
        # self.main_layout.addWidget(self.win)

        self.win2 = DataWidget(title="Spectrum")
        if theme.dark_theme_enabled():
            self.win2._defaultcolors = [*self.ch_col, *self.win2._defaultcolors[3:]]
        self.main_layout.addWidget(self.win2)

        # self.plot_item = self.win.addPlot(title="PSD")
        # self.curve = self.plot_item.plot(pen=self.ch_col[0][0])

        # self.curve2 = self.plot_item.plot(pen=self.ch_col[1][0]) # input2
        # spectrum in
        # baseband
        # self.curve_cross = self.plot_item.plot(pen=self.ch_col[2][0]) #
        # curve for

        super().init_gui()

        aws = self.attribute_widgets

        aws["display_input1_baseband"].setStyleSheet(f"color: {self.ch_col[0]}")
        aws["display_input2_baseband"].setStyleSheet(f"color: {self.ch_col[1]}")
        aws["display_cross_amplitude"].setStyleSheet(f"color: {self.ch_col[2]}")
        # Not sure why the stretch factors in button_layout are not good by
        # default...

        self.attribute_layout.addStretch(1)
        self.update_baseband_visibility()

    def update_attribute_by_name(self, name, new_value_list):
        super().update_attribute_by_name(name, new_value_list)
        if name in ["_running_state"]:
            self.update_running_buttons()
        if name in ["baseband"]:
            self.update_baseband_visibility()

    def update_baseband_visibility(self):
        """Greys out the settings of the mode that is not in use."""
        baseband = self.module.baseband
        for columns, enabled in [
            (self._baseband_columns, baseband),
            (self._iq_mode_columns, not baseband),
        ]:
            for names in columns:
                for name in names:
                    self.attribute_widgets[name].setEnabled(enabled)

    #### def update_rbw_visibility(self):
    ####     self.attribute_widgets["rbw"].widget.setEnabled(not
    #### self.module.rbw_auto)

    def autoscale_x(self):
        """Autoscale pyqtgraph"""
        mini = self.module.frequencies[0]
        maxi = self.module.frequencies[-1]
        self.win2.setRange(xRange=[mini, maxi])
        # self.plot_item.autoRange()

    def unit_changed(self):
        self.display_curve(self.last_data)
        self.win2.autoRange()

    # def run_continuous_clicked(self):
    #     """
    #     Toggles the button run_continuous to stop or vice versa and starts the acquisition timer
    #     """
    #
    #     if str(self.button_continuous.text()).startswith("Run continuous"):
    #         self.module.continuous()
    #     else:
    #         self.module.pause()

    # def run_single_clicked(self):
    #     if str(self.button_single.text()).startswith('Stop'):
    #         self.module.stop()
    #     else:
    #         self.module.single_async()

    def display_curve(self, datas):
        if datas is None:
            return
        self.last_data = datas
        freqs = datas[0]

        def to_units(x):
            return self.module.data_to_display_unit(x, self.module.attributes_last_run["rbw"])

        # use the mode of the data, not the current one: after switching
        # between iq and baseband mode, unit_changed() redraws older data
        if np.ndim(datas[1]) == 1:  # iq mode, only 1 curve to display
            self.win2._set_widget_value((freqs, datas[1]), transform_magnitude=to_units)
        else:  # baseband mode: data is (spec1, spec2, real(cross), imag(cross))
            spec1, spec2, cross_r, cross_i = datas[1]
            data = []
            if self.module.display_input1_baseband:
                data.append(spec1)  # np.array([np.nan]*len(x))
            if self.module.display_input2_baseband:
                data.append(spec2)  # = np.zeros(len(x))# np.array([np.nan]*len(x))
            if self.module.display_cross_amplitude:
                data.append(
                    cross_r + 1j * cross_i
                )  # = np.zeros(len(x)) # np.array([np.nan]*len(x))
            self.win2._set_widget_value((freqs, data), transform_magnitude=to_units)
        self.update_current_average()

    def display_curve_old(self, datas):
        """
        Displays all active channels on the graph.
        """
        self.last_data = datas
        freqs = datas[0]

        def to_units(x):
            return self.module.data_to_display_unit(x, self.module.attributes_last_run["rbw"])

        if not self.module.baseband:  # baseband mode, only 1 curve to display
            self.curve.setData(freqs, to_units(datas[1]))
            self.curve.setVisible(True)
            self.curve2.setVisible(False)
            self.curve_cross.setVisible(False)
        else:  # baseband mode: data is (spec1, spec2, real(cross), imag(cross))
            spec1, spec2, cross_r, cross_i = datas[1]
            self.curve.setData(freqs, to_units(spec1))
            self.curve.setVisible(self.module.display_input1_baseband)

            self.curve2.setData(freqs, to_units(spec2))
            self.curve2.setVisible(self.module.display_input2_baseband)

            cross = cross_r + 1j * cross_i
            cross_mod = abs(cross)
            self.curve_cross.setData(freqs, to_units(cross_mod))
            self.curve_cross.setVisible(self.module.display_cross_amplitude)

            # phase still needs to be implemented
        self.update_running_buttons()
