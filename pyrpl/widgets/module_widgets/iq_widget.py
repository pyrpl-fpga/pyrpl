"""
The :mod:`~pyrpl.hardware_modules.iq`-module implements a variety of Digital
Signal Processing (DSP) taks that require an internal reference signal
(a so-called *local oscillator*) of arbitrary frequency. The task to perform
is selected by the values of different internal registers. The various
use-cases and necessary configuration is explained in the following sections.


Pound Drever Hall signal generation
---------------------------------------

The PDH locking technique is widely used to lock a laser beam to a
high-finesse optical cavity. The principle is to generate a strong
phase modulation of the laser beam (for instance, with an electro-optic modulator)
at a frequency exceeding the cavity bandwidth and to detect the amplitude
modulation in the beam reflected by the cavity. The amplitude
modulation is caused by the abrupt phase response of the cavity affecting
independently the sidebands from the carrier, and its sign with respect
to the imposed modulation depends on cavity detuning. The
high-speed digital signal processing of the redpitaya allows us to
perform all the modulation/demodulation steps inside the FPGA,
with modulations frequencies up to Nyquist frequecies (62.5 MHz). The
correct IQ-module settings for PDH generation are (refer to the IQ
signal schematic for explanations)::

  gain=0. # no link from demodulation to modulation stage
  amplitude=1. # amplitude of the modulation
  frequency=50e6 # Modulation frequency
  phase=0 # adjust to compensate for cable length delays
  output_direct='out1' # output to optical phase modulator
  output_signal='quadrature'
  input='in1' # input from photodiode
  bandwidth=1e5 # trade-off between noise and error-signal bandwidth
  quadrature_factor=256 # adjust for saturation level
  acbandwidth=1e4 # to prevent internal saturation problems


Network analyzer
------------------

The network analyzer uses an IQ internally to accumulate the
demodulated signal. The Network analyzer module automatically sets the
following settings for the IQ module registers::

  gain=0
  quadrature_factor=0
  output_direct=output_direct  # use output_signal to excite an internal signal
  frequency=frequency # is value is scanned over time
  bandwidth=rbw # bandwidth of the frequency analysis
  input=input
  acbandwidth=acbandwidth


Phase-frequency detector
-----------------------------
The IQ-module can be used to perform phase/frequency comparison between
the internal frequency reference and an input signal. This is done by
connecting the output multiplexer to a frequency comparator (not
represented in the schematic)::

  output_signal='pfd'

In the ``cordic`` and ``cordic_vco`` FPGA profiles, IQ0 and IQ1 have a CORDIC
phase detector instead: it outputs the phase ``atan2(Q, I)`` of the
demodulated quadratures, in turns, which is also read with ``cordic_phase``::

  output_signal='cordic'
  cordic_gain=1  # 0.5 V per turn over +-2 turns; 64: 32 V per turn

The CORDIC takes the full-width quadratures, before ``quadrature_factor``, so
its resolution does not depend on that setting. ``cordic_gain`` multiplies
the phase on the DSP bus (up to 64, 2**-18 turn per count): the signal
saturates beyond +-2 / cordic_gain turns, so shift the measured phase with
``phase`` to bring the lock point near 0. The CORDIC computes a new phase
every 17 cycles (136 ns) from the mean of I and Q over these cycles.


Voltage-controlled oscillator
-----------------------------

In the ``cordic_vco`` FPGA profile, any DSP signal can tune the frequency of
the local oscillator, e.g. to build a phase-locked loop with the CORDIC phase
detector::

  vco_input='cordic'  # DSP signal tuning the frequency
  vco_range=2e6  # frequency deviation in Hz for +1 V at vco_input
  vco_on=True


External trigger
----------------

The local oscillator can wait for a rising edge on an expansion pin before
starting, so that the oscillators of several boards start together::

  trigger_source='external'
  trigger_pin='P0'


Tuneable bandpass filter
---------------------------

It is possible to realize very narrow bandpass filters by combining a
demodulation and a remodulation stage. The correct settings are::

  gain=1. # demod-> modulation gain
  amplitude=0. # no internal excitation
  frequency=1e6 # filter center frequency
  bandwidth=100 # filter bandwidth (use a tuple for high-order filters)
  quadrature_factor=0
  output_signal='ouptut_direct' # if the signal needs to be used internally
  phase=30 # eventually include some dephasing to the filter
"""

from qtpy import QtWidgets

from .base_module_widget import ModuleWidget


class IqWidget(ModuleWidget):
    """
    Widget for the IQ module
    """

    def init_gui(self):
        super().init_gui()
        # Then remove properties from normal property layout
        # We will make one where buttons are stack on top of each
        # others by functional column blocks
        for _key, widget in self.attribute_widgets.items():
            self.attribute_layout.removeWidget(widget)
        self.attribute_widgets["bandwidth"].widget.set_max_cols(2)
        self.attribute_layout.addWidget(self.attribute_widgets["input"])
        self.attribute_layout.addWidget(self.attribute_widgets["acbandwidth"])
        self.button_synchronize_iqs = QtWidgets.QPushButton("Synchronize IQs")
        self.attribute_widgets["acbandwidth"].layout_v.insertWidget(3, self.button_synchronize_iqs)
        self.button_synchronize_iqs.clicked.connect(lambda: self.module.synchronize_iqs())

        self.attribute_layout.addWidget(self.attribute_widgets["frequency"])
        self.attribute_widgets["frequency"].layout_v.insertWidget(
            3, self.attribute_widgets["phase"]
        )
        if "vco_input" in self.attribute_widgets:
            self.attribute_layout.addWidget(self.attribute_widgets["vco_input"])
            self.attribute_widgets["vco_input"].layout_v.insertWidget(
                3, self.attribute_widgets["vco_on"]
            )
            self.attribute_widgets["vco_input"].layout_v.insertWidget(
                4, self.attribute_widgets["vco_range"]
            )
        self.attribute_layout.addWidget(self.attribute_widgets["trigger_source"])
        self.attribute_widgets["trigger_source"].layout_v.insertWidget(
            3, self.attribute_widgets["trigger_pin"]
        )
        self.button_arm_trigger = QtWidgets.QPushButton("Arm external trigger")
        self.attribute_widgets["trigger_source"].layout_v.insertWidget(4, self.button_arm_trigger)
        self.button_arm_trigger.clicked.connect(self.module.arm_trigger)
        self.attribute_layout.addWidget(self.attribute_widgets["bandwidth"])
        self.attribute_widgets["bandwidth"].layout_v.insertWidget(
            3, self.attribute_widgets["demodulation_at_2f"]
        )
        self.attribute_layout.addWidget(self.attribute_widgets["quadrature_factor"])

        # since the singleStep is 1., the default value would be too small
        self.attribute_widgets["quadrature_factor"].widget.per_second = 10
        self.attribute_layout.addWidget(self.attribute_widgets["gain"])
        self.attribute_layout.addWidget(self.attribute_widgets["amplitude"])
        self.attribute_widgets["amplitude"].layout_v.insertWidget(
            3, self.attribute_widgets["modulation_at_2f"]
        )
        self.attribute_layout.addWidget(self.attribute_widgets["output_signal"])
        self.attribute_widgets["output_signal"].layout_v.insertWidget(
            3, self.attribute_widgets["output_direct"]
        )
        if "cordic_gain" in self.attribute_widgets:  # IQ0/IQ1 of the CORDIC profiles
            self.attribute_widgets["output_signal"].layout_v.insertWidget(
                4, self.attribute_widgets["cordic_gain"]
            )
        self.attribute_layout.setStretch(0, 0)
        self.attribute_layout.addStretch(1)
