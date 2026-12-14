"""Start-up of the RedPitaya: OS version detection and PWM outputs (no board needed)."""

import logging

import pytest

from .. import Pyrpl
from ..redpitaya import RedPitaya


class FakeShell:
    """Answers like the interactive shell of a board: echo, output, prompt."""

    def __init__(self, files, prompt="root@rp:~# "):
        self.files = files
        self.prompt = prompt
        self.questions = []

    def ask(self, question=""):
        self.questions.append(question)
        if not question:
            return ""
        path = question.removeprefix("cat ")
        if path in self.files:
            output = self.files[path]
        else:
            output = f"cat: can't open '{path}': No such file or directory"
        return f"{question}\r\n{output}\r\n{self.prompt}"


def detect_os_version(files, **kwargs):
    rp = RedPitaya.__new__(RedPitaya)
    rp.logger = logging.getLogger(__name__)
    rp.ssh = FakeShell(files, **kwargs)
    rp.get_os_version()
    return rp


@pytest.mark.parametrize(
    "files, version",
    [
        ({"/root/.version": "3.00"}, "3.00"),
        ({"/root/.version": "2.07-48"}, "2.07"),
        # OS 3 also has this file, but /root/.version comes first
        (
            {
                "/root/.version": "3.00",
                "/opt/redpitaya/version.txt": "# Version: 9.99-e00665135",
            },
            "3.00",
        ),
        ({"/opt/redpitaya/version.txt": "# Version: 1.04-28"}, "1.04"),
    ],
)
def test_os_version(files, version):
    assert detect_os_version(files).os_version == version


def test_os_version_0_92(caplog):
    # OS 0.92 (Buildroot, BusyBox shell): no /root/.version and no
    # /opt/redpitaya; the version is in the ecosystem banner on the SD card
    files = {"/opt/version.txt": "\r\nRed Pitaya GNU/Linux/Ecosystem version 0.92-378\r\n"}
    with caplog.at_level(logging.WARNING):
        rp = detect_os_version(files, prompt="redpitaya> ")
    assert rp.os_version == "0.92"
    assert not caplog.records
    # an OS older than 2.0: the FPGA is loaded through /dev/xdevcfg
    assert not rp.os_version.startswith(("2.", "3."))


def test_os_version_unknown(caplog):
    with caplog.at_level(logging.WARNING):
        rp = detect_os_version({})
    assert rp.os_version == "unknown"
    assert "Could not find the Red Pitaya OS version" in caplog.text


def test_pwm_outputs_are_off_without_pyrpl(caplog):
    with caplog.at_level(logging.WARNING):
        rp = RedPitaya(hostname="_FAKE_")
    assert rp.pwm0.input == "off"
    assert rp.pwm1.input == "off"
    assert "no pyrpl instance" not in caplog.text
    # restart() creates the modules again
    rp.makemodules()
    assert rp.pwm0.input == "off"


def test_pwm_settings_are_kept(tmp_path, caplog):
    config = tmp_path / "pwm_settings.yml"
    config.write_text("pwm0:\n  input: pid1\n", encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        p = Pyrpl(config=str(config), hostname="_FAKE_", gui=False)
    try:
        # switching the PWM off at start-up does not overwrite the saved setting
        assert p.rp.pwm0.input == "pid1"
        assert p.c.pwm0.input == "pid1"
        assert p.rp.pwm1.input == "off"
        assert "no pyrpl instance" not in caplog.text
        # with a Pyrpl instance, creating the modules again (restart()) works
        p.rp.makemodules()
        assert p.rp.pwm0.input == "off"
        assert p.c.pwm0.input == "pid1"
    finally:
        p._clear()
