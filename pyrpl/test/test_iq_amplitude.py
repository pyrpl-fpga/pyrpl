"""
Amplitude of the IQ modules. Its register has 18 bits, but the FPGA only uses
the 14 upper ones, the resolution of the outputs: the value read back must be the
amplitude of the output, since the network analyzer divides by it.
"""

import pytest

from ..hardware_modules.iq import Iq
from .test_base import TestPyrpl

# passes on the simulated (_FAKE_) Red Pitaya too
pytestmark = pytest.mark.simulation


def fpga_amplitude(iq):
    """Amplitude used by the FPGA [LSBs]: the 14 upper bits, signed."""
    register = iq._read(Iq.amplitude.address)
    return ((register ^ 2**17) - 2**17) >> 4


class TestIqAmplitude(TestPyrpl):
    @pytest.mark.parametrize(
        "value, lsbs",
        [
            (0, 0),
            (0.0035, 29),
            (0.01, 82),
            (-0.01, -82),
            (0.1, 819),
            (0.5, 4096),
            # the ends of the range, and values below 1 LSB, which are not
            # rounded to zero
            (1, 8191),
            (-1, -8192),
            (1e-5, 1),
            (-1e-5, -1),
        ],
    )
    def test_amplitude_is_the_one_of_the_output(self, value, lsbs):
        iq = self.r.iq0
        original = iq.amplitude
        try:
            iq.amplitude = value
            assert fpga_amplitude(iq) == lsbs
            assert iq.amplitude == lsbs / 8192
        finally:
            iq.amplitude = original

    def test_network_analyzer_uses_this_amplitude(self):
        if self.pyrpl is None:
            pytest.skip("needs the Pyrpl application, not only a RedPitaya")
        na = self.pyrpl.networkanalyzer
        original = na.amplitude
        try:
            na.amplitude = 0.01
            assert na.amplitude == 82 / 8192
        finally:
            na.amplitude = original
