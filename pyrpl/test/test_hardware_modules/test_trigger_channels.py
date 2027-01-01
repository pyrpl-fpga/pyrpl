"""Channels of the trigger module, that start and stop the other modules.

The FPGA side is tested by fpga/run_trigger_tb.bat."""

import json
from pathlib import Path

import numpy as np
import pytest

from pyrpl import redpitaya
from pyrpl.async_utils import sleep, wait

CAPABILITY = "trigger_channels"
PROFILES = Path(__file__).parents[2] / "fpga" / "profiles"
SETTINGS = 0x40330180  # address of the settings of channel 0


@pytest.fixture
def start(start_simulation):
    """Starts a simulated Red Pitaya whose image has, or not, the channels."""

    def start(profile="default", available=True):
        return start_simulation(profile, **{CAPABILITY: available})

    return start


@pytest.fixture
def pyrpl(start):
    return start()


@pytest.mark.parametrize(
    "name, number", [("pid0", 0), ("pid2", 2), ("iq0", 5), ("asg1", 9), ("scope", 10)]
)
@pytest.mark.parametrize(
    "source, mode, value",
    [
        ("always", "while_high", 0x001),
        ("trig_level", "while_low", 0x103),
        ("P3", "start_on_rise", 0x213),
        ("N7", "flip_on_fall", 0x51F),
    ],
)
def test_settings_in_the_fpga(pyrpl, name, number, source, mode, value):
    pyrpl.rp.trig.channels[name].setup(source=source, mode=mode)
    assert pyrpl.rp.client.read_fpgamemory(SETTINGS + 4 * number) == value


def test_default_settings_are_those_of_the_fpga(pyrpl, caplog):
    for name, channel in pyrpl.rp.trig.channels.items():
        triggered = name in ("asg0", "asg1", "scope")
        assert channel.source == ("trig" if triggered else "always")
        assert channel.mode == "while_high"
        assert channel.active is not triggered
    assert "does not correspond to selected option" not in caplog.text


def test_choosing_a_source_connects_the_asg_and_the_scope(pyrpl):
    rp = pyrpl.rp
    rp.asg0.trigger_source = "immediately"
    rp.trig.asg0.mode = "start_on_rise"
    assert rp.asg0.trigger_source == "immediately"
    for module in (rp.asg0, rp.asg1, rp.scope):
        module.trigger_channel.source = "P0"
        assert module.trigger_source == "dsp"
    # bits 2 to 0 for asg0, 18 to 16 for asg1
    assert rp.asg0._read(0) & 0x00070007 == 0x00060006


def test_the_trigger_of_a_reserved_asg_is_not_changed(pyrpl, caplog):
    with pyrpl.asgs.pop("lockbox") as asg:
        asg.trigger_source = "immediately"
        asg.trigger_channel.source = "P0"
        assert asg.trigger_source == "immediately"
        assert "is used by lockbox" in caplog.text


def test_restoring_the_settings_does_not_connect_the_asg(start):
    p = start()
    p.rp.trig.asg0.setup(source="P1", mode="flip_on_rise")
    p.rp.trig.iq1.setup(source="N2", mode="start_on_fall")
    p.rp.asg0.trigger_source = "immediately"
    p.c._write_to_file()
    p = start()  # with the same config file
    assert (p.rp.trig.asg0.source, p.rp.trig.asg0.mode) == ("P1", "flip_on_rise")
    assert (p.rp.trig.iq1.source, p.rp.trig.iq1.mode) == ("N2", "start_on_fall")
    assert p.rp.asg0.trigger_source == "immediately"


@pytest.mark.parametrize("manager", ["iqs", "pids"])
def test_a_reserved_module_always_runs(pyrpl, manager):
    trig = pyrpl.rp.trig
    trig.save_state("nothing waits")
    module = getattr(pyrpl, manager).pop("lockbox")
    module.owner = None
    channel = module.trigger_channel
    channel.setup(source="P2", mode="start_on_rise")
    trig.save_state("waits for P2")
    module.owner = "lockbox"
    assert channel.source == "always"
    trig.load_state("waits for P2")  # does not stop the lockbox
    trig.setup_attributes = trig.setup_attributes
    assert channel.source == "always"
    module.owner = None
    assert (channel.source, channel.mode) == ("P2", "start_on_rise")
    trig.load_state("nothing waits")
    assert channel.source == "always"


def test_arm(pyrpl):
    rp = pyrpl.rp
    armed = []
    rp.client.writes = lambda address, values: (
        armed.append(int(values[0])) if address == 0x40330170 else None
    )
    rp.trig.iq1.arm()
    rp.trig.arm_all()
    assert armed == [1 << 6, 0x7E7]
    # an IQ or an ASG that is set up waits for the next trigger, not the others
    del armed[:]
    rp.iq0.setup(frequency=1e6)
    rp.asg1.setup(frequency=1e6)
    assert armed == [1 << 5, 1 << 9]


def test_an_image_without_channels(start):
    rp = start(available=False).rp
    assert rp.trig.channels == {}
    with pytest.raises(AttributeError, match="'default' has no trigger channel 'iq0'"):
        rp.trig.iq0  # noqa: B018
    for module in (rp.iq0, rp.pid0, rp.asg0, rp.scope):
        assert module.trigger_channel is None
    assert "dsp" not in rp.asg0.trigger_source_options
    assert "dsp" in rp.scope.trigger_source_options  # event of the trigger module
    assert "level" not in rp.trig.output_signal_options
    rp.iq0.setup(frequency=1e6)
    rp.trig.setup(threshold=0.1)


def test_iir32_has_no_channel_for_pid2(start):
    trig = start("iir32").rp.trig
    assert "pid2" not in trig.channels
    assert trig._read(0x170) == 0x7E3


def test_an_image_with_other_channels_is_refused(start, monkeypatch):
    monkeypatch.setattr(redpitaya.redpitaya_client, "trigger_channels", lambda profile: {})
    with pytest.raises(RuntimeError, match="trigger_channels: expected 2023, read 0"):
        start()


def test_all_profile_templates_declare_the_capability():
    templates = sorted(PROFILES.glob("*/manifest.template.json"))
    assert templates
    for template in templates:
        manifest = json.loads(template.read_text(encoding="utf-8"))
        assert CAPABILITY in manifest["capabilities"], template


@pytest.mark.requires_fpga(CAPABILITY)
def test_modules_start_on_the_same_edge(hardware_session):
    """An IQ, an ASG and the scope wait for P0, then start together."""
    rp = hardware_session.rp
    trig, scope, hk = rp.trig, rp.scope, rp.hk
    pin_direction = hk.expansion_P0_output
    pin_output = bool(hk._read(0x18) & 1)
    channels = [trig.iq0, trig.asg0, trig.scope]
    try:
        # the level driven on P0 is read back by its input
        hk.expansion_P0_output = True
        hk.expansion_P0 = False
        rp.iq0.setup(
            input="off",
            frequency=1e6,
            bandwidth=0,
            gain=0,
            amplitude=0.5,
            phase=0,
            output_direct="off",
            output_signal="output_direct",
        )
        rp.asg0.setup(waveform="sin", frequency=1e6, amplitude=0.5, offset=0, output_direct="off")
        scope.setup(
            input1="iq0",
            input2="asg0",
            duration=scope.data_length / 125e6,
            trigger_delay=0,
            trace_average=1,
            ch1_active=True,
            ch2_active=True,
            rolling_mode=False,
        )
        for channel in channels:
            channel.setup(source="P0", mode="start_on_rise")
        for _ in range(2):  # the second time, after arm_all()
            acquisition = scope.single_async()
            scope.wait_for_pretrigger()
            assert not any(channel.active for channel in channels)
            hk.expansion_P0 = True
            traces = wait(acquisition, timeout=5)
            assert all(channel.active for channel in channels)
            times = scope.times
            # the scope overwrites the first points of the trace with the last ones
            valid = times > times[0] + 1e-6
            before = valid & (times < -1e-6)
            for trace in traces:
                # a stopped ASG ends its period and keeps its last value: up to
                # one phase step after zero, 0.5 V * sin(360 deg * 1 MHz / 125 MHz)
                assert np.max(np.abs(trace[before])) < 0.03
                start = times[np.flatnonzero(valid & (np.abs(trace) > 0.05))[0]]
                assert abs(start) < 0.5e-6
            hk.expansion_P0 = False
            sleep(0.001)
            assert all(channel.active for channel in channels)
            trig.arm_all()
            assert not any(channel.active for channel in channels)
    finally:
        scope.stop()
        for channel in channels:
            channel.setup(source="always" if channel is trig.iq0 else "trig", mode="while_high")
        scope.trigger_source = "immediately"
        rp.iq0.amplitude = 0
        rp.asg0.trigger_source = "off"
        hk.expansion_P0 = pin_output
        hk.expansion_P0_output = pin_direction
