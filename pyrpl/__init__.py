import contextlib
import os
import sys

from ._version import __version__, __version_info__

sys.path.append(os.path.dirname(os.path.realpath(__file__)))

__author__ = "Leonhard Neuhaus <neuhaus@lkb.upmc.fr>"
__license__ = "MIT License"

# manage warnings of numpy
import warnings

import numpy as np

# pyqtgraph is throwing a warning on ScatterPlotItem
try:
    warnings.simplefilter("ignore", np.exceptions.VisibleDeprecationWarning)
    warnings.simplefilter("error", np.exceptions.ComplexWarning)
except AttributeError:
    warnings.simplefilter("ignore", np.VisibleDeprecationWarning)
    warnings.simplefilter("error", np.ComplexWarning)

# former issue with IIR, now resolved
# from scipy.signal import BadCoefficients
# warnings.simplefilter("error", BadCoefficients)

# set up loggers
import logging

from pyrpl_utils import isnotebook
from qtpy import QtCore, QtWidgets

from .directories import (
    default_config_dir,
    user_config_dir,
    user_curve_dir,
    user_dir,
    user_lockbox_dir,
)
from .memory import MemoryTree
from .pyrpl_utils import setloglevel

logging.basicConfig()
logger = logging.getLogger(name=__name__)
# only show errors or warnings until userdefine log level is set up
logger.setLevel(logging.INFO)


# enable ipython QtGui support if needed
def _ipython_shell_name():
    try:
        from IPython import get_ipython
    except Exception:
        return None
    ip = get_ipython()
    if ip is None:
        return None
    return ip.__class__.__name__


IPYTHON_SHELL = _ipython_shell_name()
INTERACTIVE = IPYTHON_SHELL in ("ZMQInteractiveShell", "TerminalInteractiveShell")
TERMINAL_IPYTHON = IPYTHON_SHELL == "TerminalInteractiveShell"
ZMQ_IPYTHON = IPYTHON_SHELL == "ZMQInteractiveShell"

# Ensure Qt integration is active in IPython. In a notebook, changing the GUI
# integration while the import cell's kernel task is still executing can stall
# that task on Python 3.14, so perform it once at the post-cell boundary.
if INTERACTIVE and os.environ.get("PYRPL_AUTO_GUI_QT", "1") != "0":
    try:
        from IPython import get_ipython

        ip = get_ipython()
        if ip is not None:
            if ZMQ_IPYTHON:

                def _enable_notebook_qt(*args, **kwargs):
                    ip.events.unregister("post_run_cell", _enable_notebook_qt)
                    ip.run_line_magic("gui", "qt")

                ip.events.register("post_run_cell", _enable_notebook_qt)
            else:
                ip.run_line_magic("gui", "qt")
    except Exception:
        # Keep import robust even if GUI magic is unavailable in this session.
        logger.debug("Could not auto-enable %%gui qt in IPython shell.", exc_info=True)

# get QApplication instance

APP = QtWidgets.QApplication.instance()
if APP is None:
    logger.debug('Creating new QApplication instance "pyrpl"')
    # Qt 5 does not scale for high-DPI screens by default. Then, with screens
    # of different scaling (e.g. 150% and 100%), a window moved between them is
    # drawn wrongly (pyqtgraph axes shorter than the plot, mixed font sizes).
    # Enable the scaling as pyqtgraph.mkQApp() does; Qt 6 always scales.
    if QtCore.qVersion().startswith("5."):
        os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
        if hasattr(QtWidgets.QApplication, "setHighDpiScaleFactorRoundingPolicy"):  # Qt >= 5.14
            QtWidgets.QApplication.setHighDpiScaleFactorRoundingPolicy(
                QtCore.Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
            )
    APP = QtWidgets.QApplication(["pyrpl"])

# get user directories

try:  # first try from environment variable
    user_dir = os.environ["PYRPL_USER_DIR"]
except KeyError:  # otherwise, try ~/pyrpl_user_dir (where ~ is the user's home dir)
    user_dir = os.path.join(os.path.expanduser("~"), "pyrpl_user_dir")


# try to set log level (and automatically generate custom global_config file)

global_config = MemoryTree("global_config", source="global_config")
with contextlib.suppress(AttributeError, KeyError, TypeError, ValueError):
    setloglevel(global_config.general.loglevel, loggername=logger.name)

# main imports
from .attributes import (
    AttributeList,
    BaseAttribute,
    BaseProperty,
    BasePropertyListProperty,
    BasePropertyListPropertyWidget,
    BaseRegister,
    BoolAttributeWidget,
    BoolIgnoreAttributeWidget,
    BoolIgnoreProperty,
    BoolProperty,
    BoolRegister,
    ComplexAttributeListProperty,
    ComplexAttributeWidget,
    ComplexProperty,
    ConstantIntRegister,
    CurveAttributeWidget,
    CurveProperty,
    CurveSelectAttributeWidget,
    CurveSelectListProperty,
    CurveSelectProperty,
    DataAttributeWidget,
    DataProperty,
    FilterAttributeWidget,
    FilterProperty,
    FilterRegister,
    FloatAttributeListProperty,
    FloatAttributeWidget,
    FloatProperty,
    FloatRegister,
    FrequencyProperty,
    FrequencyRegister,
    GainRegister,
    IntAttributeWidget,
    IntProperty,
    IntRegister,
    IORegister,
    LedAttributeWidget,
    LedProperty,
    LongRegister,
    ModuleAttribute,
    NumberProperty,
    PhaseProperty,
    PhaseRegister,
    PlotAttributeWidget,
    Plotter,
    ProxyProperty,
    PWMRegister,
    SelectAttributeWidget,
    SelectProperty,
    SelectRegister,
    StringAttributeWidget,
    StringProperty,
    TextAttributeWidget,
    TextProperty,
    epsilon,
    recursive_getattr,
    recursive_setattr,
)
from .curvedb import CurveDB, XYSeries
from .fpga_profiles import FpgaProfile, available_fpga_profiles, get_fpga_profile
from .hardware_modules import (
    AMS,
    DSP_INPUTS,
    HK,
    IIR,
    Asg0,
    Asg1,
    DspModule,
    FilterModule,
    InputSelectProperty,
    InputSelectRegister,
    Iq,
    Pid,
    Pwm,
    Sampler,
    Scope,
    Trig,
    all_inputs,
    all_output_directs,
    dsp_addr_base,
)
from .modules import (
    DoSetup,
    DuplicateFilter,
    ExpectedPyrplError,
    HardwareModule,
    Module,
    ModuleMetaClass,
    ModuleWidget,
    SignalLauncher,
    SignalModule,
    unique_list,
)
from .pyrpl import Pyrpl, default_pyrpl_config, get_module, help_message
from .redpitaya import RedPitaya

__all__ = [
    "__version_info__",
    "__version__",
    "__author__",
    "__license__",
    "INTERACTIVE",
    "APP",
    "global_config",
    "MemoryTree",
    "RedPitaya",
    "FpgaProfile",
    "available_fpga_profiles",
    "get_fpga_profile",
    "setloglevel",
    "user_dir",
    "user_config_dir",
    "user_curve_dir",
    "user_lockbox_dir",
    "default_config_dir",
    "Pyrpl",
    "default_pyrpl_config",
    "get_module",
    "help_message",
    "AMS",
    "Asg0",
    "Asg1",
    "DSP_INPUTS",
    "DspModule",
    "FilterModule",
    "HK",
    "IIR",
    "InputSelectProperty",
    "InputSelectRegister",
    "Iq",
    "Pid",
    "Pwm",
    "Sampler",
    "Scope",
    "Trig",
    "all_inputs",
    "all_output_directs",
    "dsp_addr_base",
    "AttributeList",
    "BaseAttribute",
    "BaseProperty",
    "BasePropertyListProperty",
    "BasePropertyListPropertyWidget",
    "BaseRegister",
    "BoolAttributeWidget",
    "BoolIgnoreAttributeWidget",
    "BoolIgnoreProperty",
    "BoolProperty",
    "BoolRegister",
    "ComplexAttributeListProperty",
    "ComplexAttributeWidget",
    "ComplexProperty",
    "ConstantIntRegister",
    "CurveAttributeWidget",
    "CurveProperty",
    "CurveSelectAttributeWidget",
    "CurveSelectListProperty",
    "CurveSelectProperty",
    "DataAttributeWidget",
    "DataProperty",
    "FilterAttributeWidget",
    "FilterProperty",
    "FilterRegister",
    "FloatAttributeListProperty",
    "FloatAttributeWidget",
    "FloatProperty",
    "FloatRegister",
    "FrequencyProperty",
    "FrequencyRegister",
    "GainRegister",
    "IORegister",
    "IntAttributeWidget",
    "IntProperty",
    "IntRegister",
    "LedAttributeWidget",
    "LedProperty",
    "LongRegister",
    "ModuleAttribute",
    "NumberProperty",
    "PWMRegister",
    "PhaseProperty",
    "PhaseRegister",
    "PlotAttributeWidget",
    "Plotter",
    "ProxyProperty",
    "SelectAttributeWidget",
    "SelectProperty",
    "SelectRegister",
    "StringAttributeWidget",
    "StringProperty",
    "TextAttributeWidget",
    "TextProperty",
    "epsilon",
    "recursive_getattr",
    "recursive_setattr",
    "DoSetup",
    "DuplicateFilter",
    "ExpectedPyrplError",
    "HardwareModule",
    "Module",
    "ModuleMetaClass",
    "ModuleWidget",
    "SignalLauncher",
    "SignalModule",
    "unique_list",
    "CurveDB",
    "XYSeries",
]
