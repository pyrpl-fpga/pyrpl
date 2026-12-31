"""Python side of the PID anti-wind-up (no board).

The FPGA side is tested by fpga/run_pid_tb.bat, and on a board by
test_pid_na_iq.py::test_pid_anti_windup."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from pyrpl.software_modules.lockbox.output import OutputSignal

CAPABILITY = "pid_anti_windup"
PROFILES = Path(__file__).parents[2] / "fpga" / "profiles"


@pytest.mark.parametrize("available, limit", [(True, 1.0), (False, 4.0)])
def test_range_of_ival(start_simulation, available, limit):
    """ival is limited like the integrator of the loaded image, so that the
    widget shows the value that the FPGA uses."""
    pid = start_simulation(**{CAPABILITY: available}).rp.pid0
    pid.ival = 0.5
    assert pid.ival == 0.5
    pid.ival = 1.5
    assert pid.ival == min(1.5, limit)
    pid.ival = 10
    assert pid.ival == pytest.approx(limit, abs=2e-4)
    pid.ival = -10
    assert pid.ival == -limit


def test_profiles_with_anti_windup():
    """All the images built from the current PID, i.e. all but the legacy one."""
    for template in PROFILES.glob("*/manifest.template.json"):
        manifest = json.loads(template.read_text(encoding="utf-8"))
        assert (CAPABILITY in manifest["capabilities"]) == (manifest["id"] != "legacy")


@pytest.mark.parametrize(
    "ival, sample, i, limits, saturated",
    [
        # integrator stopped at the limit by the FPGA: 1 V reads 8191 / 8192
        (8191 / 8192, 8191 / 8192, 1, (-1, 1), True),
        (-1.0, -1.0, 1, (-1, 1), True),
        (0.1, 0.1, 1, (-0.1, 0.1), True),  # rounded to 0.0999 V by the register
        (819 / 8192, 819 / 8192, 1, (-0.1, 0.1), True),
        # integrator beyond the limit, without anti-wind-up
        (3.2, 8191 / 8192, 1, (-1, 1), True),
        (-4.0, -0.5, 1, (-0.5, 1), True),
        # normal operation, also with noise that brings the output to the limit
        (0.6, 0.6, 1, (-1, 1), False),
        (0.6, 8191 / 8192, 1, (-1, 1), False),
        (0.99, 0.99, 1, (-1, 1), False),
        # integrator at the limit, output brought back by the proportional gain
        (8191 / 8192, 0.2, 1, (-1, 1), False),
        # output at rest at the end of its range
        (0.0, 0.0, 0, (0, 1), False),
    ],
)
def test_is_saturated(ival, sample, i, limits, saturated):
    output = SimpleNamespace(
        _pid=SimpleNamespace(name="pid0", ival=ival, i=i),
        min_voltage=limits[0],
        max_voltage=limits[1],
        pyrpl=SimpleNamespace(rp=SimpleNamespace(sampler=SimpleNamespace(pid0=sample))),
    )
    assert OutputSignal.is_saturated.fget(output) is saturated


def test_unused_output_is_not_saturated():
    assert OutputSignal.is_saturated.fget(SimpleNamespace(_pid=None)) is False
