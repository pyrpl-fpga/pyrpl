"""Tests of the monitor_server installation logic, with a fake ssh shell."""

import hashlib
import logging
from pathlib import Path

import pytest

from ..redpitaya import RedPitaya, defaultparameters

SERVER_DIR = Path(__file__).parents[1] / "monitor_server"


def md5(name):
    return hashlib.md5((SERVER_DIR / name).read_bytes()).hexdigest()


class FakeSsh:
    def __init__(self, remote_md5):
        self.remote_md5 = remote_md5

    def ask(self, question=""):
        if question.startswith("md5sum"):
            return f"{question}\r\n{self.remote_md5}  //opt//pyrpl//monitor_server\r\nroot@rp:~# "
        return ""


def make_redpitaya(os_version, remote_md5, **parameters):
    rp = RedPitaya.__new__(RedPitaya)
    rp.parameters = dict(defaultparameters, delay=0, **parameters)
    rp.os_version = os_version
    rp.logger = logging.getLogger(__name__)
    rp.ssh = FakeSsh(remote_md5)
    return rp


def test_hard_float_binary_is_static():
    header = (SERVER_DIR / "monitor_server_0.95").read_bytes()
    assert header[:6] == b"\x7fELF\x01\x01"  # 32 bit little endian
    assert header[18] == 0x28  # ARM
    assert int.from_bytes(header[36:40], "little") & 0x400  # hard-float ABI
    assert b"/lib/ld-linux" not in header  # no dynamic loader


@pytest.mark.parametrize("os_version", ["1.04", "2.00", "3.00"])
def test_packaged_server_is_kept(os_version):
    rp = make_redpitaya(os_version, md5("monitor_server_0.95"))
    assert not rp._should_reload_server()


@pytest.mark.parametrize("os_version", ["1.04", "2.00", "3.00"])
def test_other_server_is_replaced(os_version):
    rp = make_redpitaya(os_version, "0" * 32)
    assert rp._should_reload_server()


def test_missing_server_is_installed():
    rp = make_redpitaya("2.00", "md5sum: //opt//pyrpl//monitor_server: No such file")
    assert rp._should_reload_server()


def test_legacy_server_only_accepted_before_os_3():
    assert not make_redpitaya("1.04", md5("monitor_server"))._should_reload_server()
    assert make_redpitaya("3.00", md5("monitor_server"))._should_reload_server()


def test_reloadserver_forces_installation():
    rp = make_redpitaya("3.00", md5("monitor_server_0.95"), reloadserver=True)
    assert rp._should_reload_server()


def test_install_order():
    assert make_redpitaya("3.00", "")._server_files() == ["monitor_server_0.95"]
    assert make_redpitaya("2.00", "")._server_files() == [
        "monitor_server_0.95",
        "monitor_server",
    ]
