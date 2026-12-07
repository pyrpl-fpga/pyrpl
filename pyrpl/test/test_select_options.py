"""Select options given as strings, as the GUI combo boxes and text configuration
files provide them."""

import pytest

from pyrpl.attributes import SelectProperty
from pyrpl.memory import MemoryTree
from pyrpl.modules import Module
from pyrpl.redpitaya import RedPitaya


@pytest.fixture
def fake_redpitaya():
    rp = RedPitaya(config=None, hostname="_FAKE_", gui=False)
    yield rp
    rp.end_all()


@pytest.fixture
def fake_arithmetic_redpitaya():
    rp = RedPitaya(config=None, hostname="_FAKE_", fpga_profile="arithmetic", gui=False)
    yield rp
    rp.end_all()


def test_integer_select_option_accepts_its_string(fake_arithmetic_redpitaya):
    arithmetic = fake_arithmetic_redpitaya.arithmetic
    # the options of the exponents are the integers 1 and 2
    arithmetic.exponent_a = "2"
    assert arithmetic.exponent_a == 2
    arithmetic.exponent_a = 1
    assert arithmetic.exponent_a == 1
    with pytest.raises(ValueError):
        arithmetic.exponent_a = "3"


class _Host:
    """minimal parent of a module without Red Pitaya"""

    pyrpl = None
    parent = None

    def __init__(self):
        self.c = MemoryTree()


class OptionsModule(Module):
    choice = SelectProperty(options=lambda module: module.available_choices)

    def __init__(self, parent, name=None):
        self.available_choices = ["a", "b"]
        super().__init__(parent, name=name)


def test_options_follow_the_options_of_the_attribute():
    module = OptionsModule(_Host(), name="options_module")
    # available before any access to the attribute itself
    assert module.choice_options == ["a", "b"]
    module.available_choices = ["a", "b", "c"]
    assert module.choice_options == ["a", "b", "c"]
    with pytest.raises(AttributeError):
        module.choice_options = ["x"]


def test_dsp_options_without_prior_access(fake_redpitaya):
    pid = fake_redpitaya.pid0
    assert pid.input_options == list(type(pid).input.options(pid))
    assert "in1" in pid.input_options
    assert pid.output_direct_options == ["off", "out1", "out2", "both"]
    assert fake_redpitaya.asg0.output_direct_options == ["off", "out1", "out2", "both"]
    # filter attributes list their valid bandwidths the same way
    assert fake_redpitaya.iq0.bandwidth_options == list(
        type(fake_redpitaya.iq0).bandwidth.valid_frequencies(fake_redpitaya.iq0)
    )
