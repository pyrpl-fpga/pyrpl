import contextlib
import logging
from copy import deepcopy

from pyrpl import APP
from pyrpl.hardware_modules.iir import IIR
from pyrpl.software_modules import Lockbox
from pyrpl.software_modules.module_managers import ModuleManager
from pyrpl.test.test_attribute import DummyModule
from pyrpl.test.test_base import TestPyrpl
from pyrpl.test.test_load_save import scramble_values

logger = logging.getLogger(name=__name__)


class TestValidateAndNormalize(TestPyrpl):
    """
    ensures that the result of validate_and_normalize corresponds
    to the value the register actually contains for a number of random
    changes to all registers
    """

    # def test_validate_and_normalize(self):
    #     for mod in self.pyrpl.modules:
    #         for exclude in [Lockbox]:  # lockbox is too complicated here
    #             if isinstance(mod, exclude):
    #                 break
    #         else:
    #             yield self.assert_validate_and_normalize, mod
    #             # make sure all modules are stopped at the end of this test
    #             try:
    #                 mod.stop()
    #             except:
    #                 pass

    def test_validate_and_normalize_pytest(self, subtests):
        # same test as above but without the yield not supported by pytest,
        # I don't think it changes anything here keeping both for nosetests
        for mod in self.pyrpl.modules:
            for exclude in [Lockbox, DummyModule]:  # lockbox is too complicated here
                if isinstance(mod, exclude):
                    break
            else:
                with subtests.test(mod=mod):
                    self.assert_validate_and_normalize(mod)
                # make sure all modules are stopped at the end of this test
                with contextlib.suppress(AttributeError, RuntimeError, OSError):
                    mod.stop()

    def assert_validate_and_normalize(self, mod):
        if isinstance(mod, ModuleManager):
            self.check_validate_and_normalize(mod)
            return
        # The Pyrpl hardware session is shared by all test modules: the
        # scrambled values would stay on the FPGA for the next tests (e.g.
        # both voltage limits of every PID at 1 V).
        original_setup = deepcopy(mod.setup_attributes)
        try:
            num_val = 12.0
            if isinstance(mod, IIR):
                # as in test_load_save: start from a representable filter, and
                # change the gain a little. Without poles and zeros, the gain
                # is a coefficient of the filter: 1 + 12 is outside the range
                # of the FPGA (+-4 for the 24-bit IIR).
                mod.setup(zeros=[], poles=[], gain=1.0)
                num_val = 0.1
            self.check_validate_and_normalize(mod, num_val)
        finally:
            mod.setup_attributes = original_setup

    def check_validate_and_normalize(self, mod, num_val=12.0):
        self.results = []

        def check_fpga_value_equals_signal_value(attr_name, list_value):
            print(
                "check_fpga_value_equals_signal_value("
                f"{mod.name}.{attr_name}, {list_value}) was called!"
            )
            # add an entry to results
            self.results.append(
                (
                    f"{mod.name}.{attr_name}",
                    list_value[0],
                    getattr(mod, attr_name),
                )
            )

        mod._signal_launcher.update_attribute_by_name.connect(check_fpga_value_equals_signal_value)
        try:
            attr_names, attr_vals = scramble_values(mod, num_val=num_val)
            APP.processEvents()
        finally:
            mod._signal_launcher.update_attribute_by_name.disconnect(
                check_fpga_value_equals_signal_value
            )
        # a submodule (e.g. a channel of the trigger module) sends the signals
        # of its own attributes: its parent sends none for it
        attr_names = [name for name in attr_names if name not in mod._module_attributes]
        # check that enough results have been received
        assert len(attr_names) <= len(self.results), (
            f"{len(attr_names):d} attr_names > {len(self.results):d} results"
        )
        # check that all values that were modified have returned at least one result
        resultnames = [name for (name, _, __) in self.results]
        for attr_name in attr_names:
            fullname = f"{mod.name}.{attr_name}"
            assert fullname in resultnames, f"{fullname} not in resultnames"
        # check that the returned values are in agreement with our expectation
        exceptions = [
            "scope._reset_writestate_machine",  # always False
            "asg0._offset_masked",  # TODO: migrate bit mask from #317
            "asg1._offset_masked",  # set_value to validate_and_normalize #317
            "asg0.offset",  # TODO: fix offset as named in issue #317
            "asg1.offset",  # TODO: fix offset as named in issue #317
        ]
        for name, list_value, attr_value in self.results:
            if name not in exceptions:
                assert list_value == attr_value, (name, list_value, attr_value)
