"""Tests of the FPGA profiles: build report, publishing step and PID delay."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from pyrpl.fpga import publish_fpga_profile

FPGA_ROOT = Path(publish_fpga_profile.__file__).parent
MET = "All user specified timing constraints are met."
NOT_MET = "Timing constraints are not met."

# The parts of the Vivado reports that build_report.tcl reads.
TIMING = """\
| Tool Version : Vivado v.2024.2 (win64) Build 5239630 Fri Nov 08 22:35:27 MST 2024
| Date         : Wed Dec 23 19:06:24 2026

| Design Timing Summary
| ---------------------

    WNS(ns)      TNS(ns)  TNS Failing Endpoints  TNS Total Endpoints
    -------      -------  ---------------------  -------------------
     -0.221       -1.105  7  35027  0.013  0.000  0  35027  1.000  0.000  0  13149


{verdict}

| Clock Summary
| -------------

Clock             Waveform(ns)         Period(ns)      Frequency(MHz)
-----             ------------         ----------      --------------
adc_clk           {{0.000 4.000}}        8.000           125.000
  pll_adc_clk     {{0.000 4.000}}        8.000           125.000
  pll_pwm_clk     {{0.000 2.000}}        4.000           250.000


| Intra Clock Table
| -----------------

Clock                 WNS(ns)      TNS(ns)  TNS Failing Endpoints
-----                 -------      -------  ---------------------
adc_clk                                                             2.000  0.000  0  1
  pll_adc_clk          -0.221       -1.105  7  34574  0.013  0.000  0  34574  3.500  0.000  0  14144
  pll_pwm_clk           0.128        0.000  0    448  0.169  0.000  0    448  1.500  0.000  0    224


| Inter Clock Table
| -----------------

From Clock      To Clock            WNS(ns)      TNS(ns)
----------      --------            -------      -------
pll_adc_clk     pll_pwm_clk           0.526        0.000  0  94  0.133  0.000  0  94


Slack (MET) :             0.128ns  (required time - arrival time)
  Source:                 pwm_rstn_reg/C
  Destination:            pwm/pwm_o_reg/R
Slack (VIOLATED) :        -0.221ns  (required time - arrival time)
  Source:                 iq/start_reg/C
  Destination:            iq/end_reg/D
Slack (MET) :             0.013ns  (arrival time - required time)
  Source:                 scope/start_reg/C
  Destination:            scope/end_reg/D
"""

UTILIZATION = """\
|          Site Type         |  Used | Fixed | Prohibited | Available | Util% |
| Slice LUTs                 | 14086 |     0 |          0 |     17600 | 80.03 |
| Slice Registers            | 12939 |     0 |          0 |     35200 | 36.76 |
| Slice                      |  4339 |     0 |          0 |      4400 | 98.61 |
| Block RAM Tile             |    34 |     0 |          0 |        60 | 56.67 |
| DSPs                       |    44 |     0 |          0 |        80 | 55.00 |
"""

# Runs build_report.tcl with the Tcl interpreter of tkinter. It needs a process
# of its own: next to Qt and the threads of the other tests, Tcl fails at random.
RUN_TCL = """
import sys, tkinter
tcl = tkinter.Tcl()
# Vivado provides the SHA-256 package.
tcl.eval("package provide sha256 1.0")
tcl.eval("namespace eval ::sha2 { proc sha256 {args} { return 6105d6cc } }")
tcl.call("source", sys.argv[1])
tcl.call("build_report::write", *sys.argv[2:])
"""


PROFILES = sorted(path.parent.name for path in FPGA_ROOT.glob("profiles/*/manifest.template.json"))


def make_build(folder, verdict):
    folder.mkdir(parents=True)
    (folder / "red_pitaya.bin").write_bytes(b"image")
    (folder / "post_route_timing_summary.rpt").write_text(TIMING.format(verdict=verdict))
    (folder / "post_route_util.rpt").write_text(UTILIZATION)


def report_words(tmp_path, verdict):
    """Report written by build_report.tcl, as the list of the words of each line."""
    pytest.importorskip("tkinter")
    make_build(tmp_path / "build", verdict)
    report = tmp_path / "build_report.txt"
    paths = [path.as_posix() for path in (tmp_path / "build", report)]
    script = (FPGA_ROOT / "build_report.tcl").as_posix()
    subprocess.run([sys.executable, "-c", RUN_TCL, script, "iir32", *paths], check=True)
    return [line.split() for line in report.read_text().splitlines()]


def test_build_report_gives_the_margins_and_the_resources(tmp_path):
    lines = report_words(tmp_path, NOT_MET)
    assert ["Date", "2026-12-23", "19:06,", "Vivado", "2024.2"] in lines
    assert ["SHA-256", "6105d6cc"] in lines
    assert ["Timing", "CONSTRAINTS", "ARE", "NOT", "MET"] in lines
    assert ["Setup", "-0.221", "-1.105", "7", "/", "35027"] in lines
    assert ["Hold", "0.013", "0.000", "0", "/", "35027"] in lines
    assert ["Pulse", "width", "1.000", "0.000", "0", "/", "13149"] in lines
    assert ["pll_pwm_clk", "250", "0.128", "0.169"] in lines
    assert ["pll_adc_clk", ">", "pll_pwm_clk", "0.526", "0.133"] in lines
    assert ["Setup", "from", "iq/start_reg/C"] in lines
    assert ["to", "iq/end_reg/D"] in lines
    assert ["Hold", "from", "scope/start_reg/C"] in lines
    assert ["Slices", "4339", "4400", "98.6"] in lines
    assert ["Block", "RAMs", "34", "60", "56.7"] in lines


def test_build_report_of_a_build_that_meets_timing(tmp_path):
    assert ["Timing", "all", "constraints", "are", "met"] in report_words(tmp_path, MET)


@pytest.fixture
def fpga_root(tmp_path, monkeypatch):
    """An FPGA folder with the profile "test" and the published default profile."""
    monkeypatch.setattr(publish_fpga_profile, "FPGA_ROOT", tmp_path)
    (tmp_path / "profiles" / "test").mkdir(parents=True)
    manifest = {
        "id": "test",
        "bitstream": {"filename": "red_pitaya.bin"},
        "dtbo": {"filename": "red_pitaya.dtbo"},
    }
    (tmp_path / "profiles" / "test" / "manifest.template.json").write_text(json.dumps(manifest))
    (tmp_path / "bitstreams" / "default").mkdir(parents=True)
    (tmp_path / "bitstreams" / "default" / "red_pitaya.dtbo").write_bytes(b"dtbo")
    return tmp_path


def test_publish_a_build_that_meets_timing(fpga_root):
    make_build(fpga_root / "build" / "test", MET)
    destination = publish_fpga_profile.publish("test")
    assert (destination / "red_pitaya.bin").read_bytes() == b"image"
    assert (destination / "manifest.json").is_file()


def test_publish_refuses_a_build_that_misses_timing(fpga_root):
    make_build(fpga_root / "build" / "test", NOT_MET)
    with pytest.raises(ValueError, match="does not meet its timing constraints"):
        publish_fpga_profile.publish("test", force=True)
    assert not (fpga_root / "bitstreams" / "test").exists()


def test_publish_refuses_a_build_without_timing_summary(fpga_root):
    make_build(fpga_root / "build" / "test", MET)
    (fpga_root / "build" / "test" / "post_route_timing_summary.rpt").unlink()
    with pytest.raises(FileNotFoundError):
        publish_fpga_profile.publish("test")


@pytest.mark.parametrize("profile", PROFILES)
def test_pid_delay_includes_the_register_of_the_input_filters(profile):
    folder = FPGA_ROOT / "profiles" / profile
    stages = int(re.search(r"PID_FILTERSTAGES=(\d+)", (folder / "profile.tcl").read_text())[1])
    manifest = json.loads((folder / "manifest.template.json").read_text())
    assert manifest["hardware"]["pid_input_filter_stages"] == stages
    assert manifest["timing"]["pid"]["_delay"] == (5 if stages else 4)
