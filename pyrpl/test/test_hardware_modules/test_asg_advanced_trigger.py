"""Advanced trigger and bursts of the ASGs: settings, and FPGA images that
support the advanced trigger.

The FPGA side is tested by fpga/run_asg_trigger_tb.bat."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

CAPABILITY = "asg_advanced_trigger"
PROFILES = Path(__file__).parents[2] / "fpga" / "profiles"


def _set_capability(monkeypatch, rp, available):
    capabilities = rp.fpga_profile.capabilities - {CAPABILITY}
    if available:
        capabilities |= {CAPABILITY}
    monkeypatch.setattr(rp, "fpga_profile", replace(rp.fpga_profile, capabilities=capabilities))


@pytest.fixture(params=["asg0", "asg1"])
def asg(request, hardware_session):
    asg = getattr(hardware_session.rp, request.param)
    settings = asg.setup_attributes
    yield asg
    asg.disable_advanced_trigger()
    asg.setup_attributes = settings


@pytest.mark.simulation
def test_enable_and_disable(asg, monkeypatch):
    _set_capability(monkeypatch, asg._rp, True)
    asg.bursts = 3
    asg.enable_advanced_trigger(
        frequency=1e5, amplitude=0.1, duration=1e-3, autorearm=True, output_direct="off"
    )
    assert asg.trigger_source == "ext_raw"
    assert asg.advanced_trigger_delay == 125000
    assert asg.advanced_trigger_autorearm
    assert not asg.advanced_trigger_invert
    assert not asg.advanced_trigger_reset  # armed
    assert asg.on
    # the output stops at the end of a period, not never
    assert asg.cycles_per_burst == 1
    assert asg.bursts == 1

    asg.disable_advanced_trigger()
    assert asg.advanced_trigger_reset
    assert not asg.on
    assert asg.cycles_per_burst == 0  # continuous waveforms again


@pytest.mark.simulation
def test_images_with_swapped_triggers_are_refused(asg, monkeypatch):
    _set_capability(monkeypatch, asg._rp, False)
    trigger_source = asg.trigger_source
    with pytest.raises(RuntimeError, match=CAPABILITY):
        asg.enable_advanced_trigger(frequency=1e5, amplitude=0.1, duration=1e-3)
    assert asg.trigger_source == trigger_source  # nothing was changed


@pytest.mark.simulation
def test_bursts_register_holds_the_repetitions(asg):
    address = type(asg).bursts.address
    for bursts, repetitions in [(1, 0), (3, 2), (2**16, 2**16 - 1), (0, 0)]:
        asg.bursts = bursts
        assert asg._read(address) == repetitions
        assert asg.bursts == max(bursts, 1)
    asg.bursts = 1


def test_all_profile_templates_declare_the_capability():
    templates = sorted(PROFILES.glob("*/manifest.template.json"))
    assert templates
    for template in templates:
        manifest = json.loads(template.read_text(encoding="utf-8"))
        assert CAPABILITY in manifest["capabilities"], template
