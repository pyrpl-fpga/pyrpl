"""
The trigger module detects when a DSP signal crosses a threshold, and starts or
stops the other modules on this event or on others.

Triggering the other modules
----------------------------

Each PID, IQ, ASG and the scope has a channel in the trigger module, named like
the module. The channel follows a source and is either active or not:

- an IQ oscillator runs while its channel is active, and otherwise waits at its
  start phase;
- a PID runs while its channel is active, and otherwise holds its integrator and
  its output;
- an ASG outputs a continuous waveform while its channel is active, then ends
  the period in progress. With a finite number of cycles
  (``asg.cycles_per_burst``), a burst starts each time the channel becomes
  active;
- the scope is triggered each time its channel becomes active.

For example, to start the oscillator of ``iq0`` when the expansion pin P0 goes
high, and to run ``pid0`` only while P1 is high:

.. code:: python

    r.trig.iq0.mode = "start_on_rise"
    r.trig.iq0.source = "P0"
    r.trig.pid0.source = "P1"  # mode "while_high", the default

    r.trig.iq0.active  # False until P0 goes high
    r.trig.iq0.arm()  # stop, and wait for the next rising edge
    r.trig.arm_all()  # the same for all the channels, in the same clock cycle

The sources are:

- ``always`` (the default of the IQs and PIDs) and ``off``, whatever the mode;
- ``P0`` to ``P7`` and ``N0`` to ``N7``: the expansion pins. The pin must be an
  input in the Housekeeping module, its default;
- ``trig``: the event of the trigger module, set up with ``input``,
  ``trigger_source``, ``threshold`` and ``hysteresis`` (the default of the ASGs
  and of the scope);
- ``trig_level``: high while the input of the trigger module is above the
  threshold, whatever its ``trigger_source``;
- ``asg0``, ``asg1``: the trigger that an ASG sends at the start of its waveform;
- ``scope``: the trigger of the scope.

``trig``, ``asg0``, ``asg1`` and ``scope`` are pulses of one clock cycle: use them
with a mode that starts or flips on an edge, except for the bursts of an ASG and
for the scope.

The scope and the ASGs keep their own ``trigger_source``: the channel controls
them if it is ``"dsp"``, which is selected when you choose a source for their
channel.

A module that is reserved, for example by the lockbox or the network analyzer,
always runs. Its channel gets its settings back when the module is freed.
"""

from qtpy import QtCore

from ..attributes import (
    BoolRegister,
    FloatRegister,
    LongRegister,
    PhaseRegister,
    SelectRegister,
)
from ..module_attributes import ModuleProperty
from ..modules import HardwareModule, SignalLauncher
from ..pyrpl_utils import sorted_dict
from ..widgets.module_widgets import TrigWidget
from .dsp import TRIGGER_CHANNELS, trigger_channels
from .filter import FilterModule


class TriggerChannel(HardwareModule):
    """
    Trigger of one module: it is active or not, depending on its source and its
    mode. Any change of its settings re-arms it.
    """

    # The mode is written first: with the new source and the previous mode, the
    # module could start for a short time.
    _setup_attributes = ["mode", "source"]
    _gui_attributes = ["source", "mode"]

    source = SelectRegister(
        0x0,
        bitmask=0x1F,
        options={
            "always": 1,
            "off": 0,
            **{f"P{pin}": 16 + pin for pin in range(8)},
            **{f"N{pin}": 24 + pin for pin in range(8)},
            "trig": 2,
            "trig_level": 3,
            "asg0": 4,
            "asg1": 5,
            "scope": 6,
        },
        default="always",
        call_setup=True,
        doc="signal that controls the module: always active or off, an expansion pin, the "
        "event of the trigger module (trig), its input above the threshold (trig_level), or "
        "the trigger of an ASG or of the scope",
    )

    mode = SelectRegister(
        0x0,
        bitmask=0x700,
        options={
            "while_high": 0x000,
            "while_low": 0x100,
            "start_on_rise": 0x200,
            "start_on_fall": 0x300,
            "flip_on_rise": 0x400,
            "flip_on_fall": 0x500,
        },
        default="while_high",
        doc="when the channel is active: while the source is high (low), from its first rising "
        "(falling) edge until the channel is armed again, or changing at each rising (falling) "
        "edge, starting with inactive. A source that is already high must first go low, and "
        "conversely.",
    )

    def __init__(self, parent, name=None):
        self._number = TRIGGER_CHANNELS[name]
        self.addr_base = parent._addr_base + 0x180 + 4 * self._number
        if name in ("asg0", "asg1", "scope"):
            self._source_default = "trig"  # as in the FPGA
        super().__init__(parent, name=name)

    @property
    def active(self):
        """True if the module runs or, for a burst and the scope, was started."""
        return self.name in self.parent.active_channels

    def arm(self):
        """Wait for the next edge of the source. No effect in the modes
        ``while_high`` and ``while_low`` nor with the sources ``always`` and ``off``."""
        self.parent._write(0x170, 1 << self._number)

    def _setup(self):
        """
        sets up the trigger of the module (just setting the attributes is OK). An ASG or the
        scope then follows this channel.
        """
        if self.parent._setup_ongoing:
            return  # settings of the config file or of a saved state, not a choice
        module = getattr(self._rp, self.name)
        if "dsp" not in getattr(module, "trigger_source_options", []):
            return  # an IQ or a PID: always follows its channel
        if module.trigger_source == "dsp":
            return
        if module.owner is None:
            module.trigger_source = "dsp"
        else:
            self._logger.warning(
                "%s is used by %s: its channel of the trigger module controls it only if its "
                "trigger_source is 'dsp'.",
                self.name,
                module.owner,
            )


class TriggerChannelProperty(ModuleProperty):
    """A trigger channel, if the FPGA image has it."""

    def get_value(self, obj):
        if self.name not in obj._module_attributes:
            raise AttributeError(
                f"The FPGA profile {obj._rp.fpga_profile.id!r} has no trigger channel {self.name!r}"
            )
        return super().get_value(obj)

    def __set__(self, obj, value):
        """Restores the settings of the channel, unless its module is reserved:
        it gets them when it is freed."""
        if getattr(obj, self.name).owner is None:
            super().__set__(obj, value)


class SignalLauncherTrig(SignalLauncher):
    """class that takes care of emitting signals to update the state of the triggers"""

    update_state = QtCore.Signal()

    def __init__(self, module):
        super().__init__(module)
        self.timer_state = QtCore.QTimer()
        self.timer_state.setInterval(500)  # ms
        self.timer_state.timeout.connect(self.update_state)
        self.timer_state.start()

    def _clear(self):
        self.timer_state.stop()
        super()._clear()


class Trig(FilterModule):
    """
    The trigger module implements a full-rate trigger on a DSP signal.

    The trigger can be used to assert whether its input signal remains
    within pre-specified bounds or to record the phase of asg0 at the
    moment when the trigger was triggered. This makes it comparable in
    performance to an IQ module.

    Its channels (``iq0`` to ``scope``, see :class:`TriggerChannel`) start and
    stop the other modules, on this trigger or on other sources.
    """

    _widget_class = TrigWidget
    _signal_launcher = SignalLauncherTrig
    _setup_attributes = [
        "input",
        "output_direct",
        "output_signal",
        "trigger_source",
        "threshold",
        "hysteresis",
        "phase_offset",
        "auto_rearm",
        "phase_abs",
    ]  # ,
    # "trigger_armed"]
    _gui_attributes = [
        "input",
        "output_direct",
        "output_signal",
        "trigger_source",
        "armed",
        "auto_rearm",
        "threshold",
        "hysteresis",
        "phase_offset",
        "phase_abs",
    ]

    iq0 = TriggerChannelProperty(TriggerChannel, doc="trigger of iq0")
    iq1 = TriggerChannelProperty(TriggerChannel, doc="trigger of iq1")
    iq2 = TriggerChannelProperty(TriggerChannel, doc="trigger of iq2")
    pid0 = TriggerChannelProperty(TriggerChannel, doc="trigger of pid0")
    pid1 = TriggerChannelProperty(TriggerChannel, doc="trigger of pid1")
    pid2 = TriggerChannelProperty(TriggerChannel, doc="trigger of pid2")
    asg0 = TriggerChannelProperty(TriggerChannel, doc="trigger of asg0")
    asg1 = TriggerChannelProperty(TriggerChannel, doc="trigger of asg1")
    scope = TriggerChannelProperty(TriggerChannel, doc="trigger of the scope")

    armed = BoolRegister(0x100, 0, doc="Set to True to arm trigger")

    auto_rearm = BoolRegister(0x104, 0, doc="Automatically re-arm trigger?")

    phase_abs = BoolRegister(0x104, 1, doc="Output the absolute value of the phase")

    _trigger_sources = {"off": 0, "pos_edge": 1, "neg_edge": 2, "both_edge": 3}
    trigger_sources = sorted(_trigger_sources.keys())  # help for the user
    trigger_source = SelectRegister(
        0x108, doc="Trigger source", options=_trigger_sources, default="off"
    )

    _output_signals = sorted_dict(TTL=0, asg0_phase=1)
    output_signals = _output_signals.keys()
    output_signal = SelectRegister(
        0x10C,
        options=_output_signals,
        doc="Signal to use as module output: a pulse at each trigger (TTL), the phase of asg0 "
        "at the last trigger (asg0_phase), or 1 V while the input is above the threshold "
        "and 0 V otherwise (level)",
    )
    phase_offset = PhaseRegister(
        0x110,
        bits=14,
        doc="offset to add to the output phase (before taking absolute value)",
    )

    threshold = FloatRegister(0x118, bits=14, norm=2**13, doc="trigger threshold [volts]")

    hysteresis = FloatRegister(0x11C, bits=14, norm=2**13, doc="hysteresis for ch1 trigger [volts]")

    current_timestamp = LongRegister(
        0x15C, bits=64, doc="An absolute counter " + "for the time [cycles]"
    )

    trigger_timestamp = LongRegister(
        0x164, bits=64, doc="An absolute counter " + "for the trigger time [cycles]"
    )

    def __init__(self, rp, name):
        # only the channels of the FPGA image
        available = trigger_channels(rp.fpga_profile)
        self._module_attributes = [n for n in self._module_attributes if n in available]
        self._setup_attributes = [
            n for n in self._setup_attributes if n not in TRIGGER_CHANNELS or n in available
        ]
        super().__init__(rp, name)
        signals = {**self._output_signals, **({"level": 2} if available else {})}
        type(self).output_signal.change_options(self, signals)

    @property
    def channels(self):
        """The trigger channels of the FPGA image, by name of module."""
        return self._modules

    @property
    def active_channels(self):
        """Names of the trigger channels that are active now."""
        active = self._read(0x174)
        return [name for name, channel in self.channels.items() if active >> channel._number & 1]

    def arm_all(self):
        """Arms all the channels in the same clock cycle: each one then waits
        for the next edge of its source."""
        self._write(0x170, sum(1 << channel._number for channel in self.channels.values()))

    def _setup(self):
        """sets up the module (just setting the attributes is OK)."""
        self.armed = True

    def output_signal_to_phase(self, v):
        """
        Converts the output signal value from volts to degrees.

        This is useful when :py:attr:`Trig.output_signal` is set to
        a phase and the phase is to be retrieved from a sampled
        output value.

        The conversion is based on the following correspondence:
        :math:`0\\,\\mathrm{V} = 0\\deg,\\, -1\\,\\mathrm{V} = 180\\deg,\\,`
        :math:`1\\,\\mathrm{V} = 180\\deg - \\epsilon\\,.`

        Args:
            v (float): The output signal value in Volts.

        Returns:
            float: The phase in degrees corresponding to the argument value.
        """
        return (v * 180.0) % 360.0
