import contextlib
import copy
import logging
import re
from collections import OrderedDict

from qtpy import QtCore

from ...async_utils import Event, TimeoutError, ensure_future, sleep_async, wait
from ...attributes import BaseProperty, BoolProperty, FloatProperty, SelectProperty
from ...hardware_modules import InputSelectProperty
from ...module_attributes import ModuleListProperty, ModuleProperty
from ...modules import SignalLauncher
from ...pyrpl_utils import all_subclasses, recursive_getattr, time
from ...widgets.module_widgets import LockboxWidget
from ...widgets.module_widgets.lockbox_widget import LockboxSequenceWidget
from . import LockboxModule, LockboxModuleDictProperty
from .gainoptimizer import GainOptimizer
from .input import InputDirect, InputFromOutput, InputSignal
from .output import OutputSignal
from .stage import Stage, StageOutput


def all_classnames():
    return OrderedDict(
        [(subclass.__name__, subclass) for subclass in [Lockbox] + all_subclasses(Lockbox)]
    )


class ClassnameProperty(SelectProperty):
    """
    Lots of lockbox attributes need to be updated when model is changed
    """

    def set_value(self, obj, val):
        super().set_value(obj, val)
        # we must save the attribute immediately here in order to guarantee
        # that make_Lockbox works
        if obj._autosave_active:
            self.save_attribute(obj, val)
        else:
            obj._logger.debug(
                "Autosave of classname attribute of Lockbox is "
                "inactive. This may have severe impact "
                "on proper functionality."
            )
        obj._autosave_active = False
        obj._logger.debug("Lockbox classname changed to %s", val)
        # this call results in replacing the lockbox object by a new one
        obj._classname_changed()
        return val


class StateSelectProperty(SelectProperty):
    def set_value(self, obj, val):
        super().set_value(obj, val)
        # save the last time of change of state
        obj._state_change_time = time()
        if val in ["lock_on"]:
            obj.unlock_event = Event()
        else:
            if obj._monitor_lock_status_task is not None:
                obj._monitor_lock_status_task.cancel()
        if val not in ["lock_on", "sweep", "unlock"]:
            obj._monitor_lock_status_task = ensure_future(obj._monitor_lock_status_async())
        obj._signal_launcher.state_changed.emit([val])


class SignalClassMapProperty(BaseProperty):
    def __init__(self, signal_type, **kwargs):
        super().__init__(default=OrderedDict(), **kwargs)
        self.signal_type = signal_type

    def get_value(self, obj):
        return obj._signal_class_map(self.signal_type)

    def set_value(self, obj, value):
        if value is None:
            value = OrderedDict()
        obj._apply_signal_class_map(self.signal_type, value)
        if self.signal_type == "output":
            obj._refresh_output_options()
        elif self.signal_type == "input":
            obj._refresh_stage_input_options()
        setattr(obj, "_" + self.name, obj._signal_class_map(self.signal_type))


class SignalLauncherLockbox(SignalLauncher):
    """
    A SignalLauncher for the lockbox
    """

    output_created = QtCore.Signal(list)
    output_deleted = QtCore.Signal(list)
    output_renamed = QtCore.Signal()
    stage_created = QtCore.Signal(list)
    stage_deleted = QtCore.Signal(list)
    stage_renamed = QtCore.Signal()
    delete_widget = QtCore.Signal()
    state_changed = QtCore.Signal(list)
    add_input = QtCore.Signal(list)
    input_calibrated = QtCore.Signal(list)
    remove_input = QtCore.Signal(list)
    update_transfer_function = QtCore.Signal(list)
    update_lockstatus = QtCore.Signal(list)
    p_gain_rounded = QtCore.Signal(list)
    p_gain_ok = QtCore.Signal(list)
    i_gain_rounded = QtCore.Signal(list)
    i_gain_ok = QtCore.Signal(list)


class Lockbox(LockboxModule):
    """
    A Module that allows to perform feedback on systems that are well described
    by a physical model.
    """

    _widget_class = LockboxWidget
    _signal_launcher = SignalLauncherLockbox
    _gui_attributes = [
        "classname",
        "default_sweep_output",
        "auto_lock",
        "is_locked_threshold",
        "setpoint_unit",
    ]
    _setup_attributes = _gui_attributes + [  # "auto_lock_interval",
        "lockstatus_interval",
        # outputs first: an input added from the saved classes loads its
        # settings at once, and an InputFromOutput may read an added output
        "output_classes",
        "input_classes",
    ]
    # "_auto_lock_timeout"]

    classname = ClassnameProperty(options=lambda: list(all_classnames().keys()))

    def __init__(self, parent, name=None):
        super().__init__(parent=parent, name=name)
        # set state change time to negative value to indicate startup condition
        self._state_change_time = -1
        self._acquire_lock_task = None
        self._monitor_lock_status_task = None
        self.unlock_event = Event()
        # number of unlocks detected by the lock monitor (for sleep_while_locked)
        self._unlock_count = 0

    ###################
    # unit management #
    ###################
    # setpoint_unit is mandatory to specify in which unit the setpoint is given
    setpoint_unit = SelectProperty(options=["V"], default="V", ignore_errors=True)
    # output gain comes in units of '_output_unit'/V of analog redpitaya output
    _output_units = ["V", "mV"]

    @classmethod
    def _default_signal_map(cls, signal_dict_name):
        """Return signal names/classes declared by the closest matching dict descriptor."""
        for klass in cls.mro():
            descriptor = klass.__dict__.get(signal_dict_name)
            signal_map = getattr(descriptor, "module_classes", None)
            if signal_map is None:
                continue
            return OrderedDict(signal_map)
        return OrderedDict()

    @classmethod
    def _default_signal_classes(cls, signal_dict_name):
        classes = OrderedDict()
        for signal_cls in cls._default_signal_map(signal_dict_name).values():
            classes[signal_cls.__name__] = signal_cls
        return classes

    @classmethod
    def _extra_signal_classes(cls, attribute_name):
        classes = OrderedDict()
        for klass in reversed(cls.mro()):
            classes.update(getattr(klass, attribute_name, OrderedDict()))
        return classes

    @property
    def available_input_classes(self):
        classes = self.__class__._default_signal_classes("inputs")
        classes.update(self.__class__._extra_signal_classes("_available_input_classes"))
        return classes

    @property
    def available_output_classes(self):
        classes = self.__class__._default_signal_classes("outputs")
        classes.update(self.__class__._extra_signal_classes("_available_output_classes"))
        return classes

    def _signal_container(self, signal_type):
        return getattr(self, signal_type + "s")

    def _available_signal_classes(self, signal_type):
        return getattr(self, "available_" + signal_type + "_classes")

    def _signal_class_map(self, signal_type):
        container = self._signal_container(signal_type)
        class_map = OrderedDict()
        for name in self.__class__._default_signal_map(signal_type + "s"):
            if name in container:
                class_map[name] = type(container[name]).__name__
            else:
                class_map[name] = "off"
        # ModuleDict iteration yields module instances (for historical
        # ``for module in container`` usage), not dictionary keys.
        for name in container.keys():  # noqa: SIM118
            if name not in class_map:
                class_map[name] = type(container[name]).__name__
        return class_map

    def _signal_class_from_name(self, signal_type, class_name):
        classes = self._available_signal_classes(signal_type)
        if class_name in classes:
            return classes[class_name]
        raise ValueError(
            f"{signal_type.capitalize()} class '{class_name}' is not available for lockbox class "
            f"'{self.classname}'. Available classes are: {', '.join(classes.keys())}"
        )

    def _apply_signal_class_map(self, signal_type, class_map):
        container = self._signal_container(signal_type)
        add_method = getattr(self, "_add_" + signal_type)
        class_map = OrderedDict(class_map)
        for name, class_name in class_map.items():
            if class_name in [None, False, "off", "Off", "OFF"]:
                if name in container:
                    self._disconnect_references(f"{self.name}.{signal_type}s.{name}")
                    container[name]._disconnect()
                    container.pop(name)
                    if signal_type == "output":
                        self._sync_stage_output_removed(name)
                continue
            signal_class = self._signal_class_from_name(signal_type, class_name)
            if name in container:
                current_signal = container[name]
                # exact type: FPPdh -> FPAnalogPdh must replace the subclass
                if type(current_signal) is signal_class:
                    continue
                # the replacement keeps the name, hence the references to it
                current_signal._disconnect()
                container.pop(name)
            add_method(signal_class, name=name, emit_signal=False)

    # each _output_unit must come with a function that allows conversion from
    # output_unit to setpoint_unit
    def _unit1_in_unit2(self, unit1, unit2, try_prefix=True):
        """helper function to convert unit2 to unit 1"""
        if unit1 == unit2:
            return 1.0
        try:
            return getattr(self, "_" + unit1 + "_in_" + unit2)
        except AttributeError:
            try:
                return 1.0 / getattr(self, "_" + unit2 + "_in_" + unit1)
            except AttributeError:
                if not try_prefix:
                    raise
        # did not find the unit. Try scaling of unit1
        _unit_prefixes = OrderedDict(
            [
                (
                    "",
                    1.0,
                ),
                ("m", 1e-3),
                ("u", 1e-6),
                ("n", 1e-9),
                ("p", 1e-12),
                ("k", 1e3),
                ("M", 1e6),
                ("G", 1e9),
                ("T", 1e12),
            ]
        )
        for prefix2 in _unit_prefixes:
            if unit2.startswith(prefix2) and len(unit2) > len(prefix2):
                for prefix1 in _unit_prefixes:
                    if unit1.startswith(prefix1) and len(unit1) > len(prefix1):
                        try:
                            return (
                                self._unit1_in_unit2(
                                    unit1[len(prefix1) :],
                                    unit2[len(prefix2) :],
                                    try_prefix=False,
                                )
                                * _unit_prefixes[prefix1]
                                / _unit_prefixes[prefix2]
                            )
                        except AttributeError:
                            pass
        raise AttributeError(
            "Could not find attribute %s in Lockbox class. " % (unit1 + "_in_" + unit2)
        )

    def _unit_in_setpoint_unit(self, unit):
        # helper function to convert unit into setpoint_unit
        return self._unit1_in_unit2(unit, self.setpoint_unit)

    def _setpoint_unit_in_unit(self, unit):
        # helper function to convert setpoint_unit into unit
        return self._unit1_in_unit2(self.setpoint_unit, unit)

    # default_sweep_output would throw an error if the saved state corresponds
    # to a nonexisting output
    default_sweep_output = SelectProperty(options=lambda lb: lb.outputs.keys(), ignore_errors=True)

    # consider cavity locked ifin units of setpoint_unit
    is_locked_threshold = FloatProperty(
        default=1.0,
        min=-1e10,
        max=1e10,
        doc="Setpoint interval size to consider system in locked state",
    )

    auto_lock = BoolProperty(default=False, doc="Turns on the autolock of the module.")

    lock_status = BoolProperty(
        default=False,
        doc="Is the current stage properly locked ?based on the last call of is_locked",
    )

    lockstatus_interval = FloatProperty(default=1.0, min=1e-3, max=1e10)

    # logical inputs and outputs of the lockbox are accessible as
    # lockbox.outputs.output1
    inputs = LockboxModuleDictProperty(input1=InputDirect, input_from_output=InputFromOutput)
    outputs = LockboxModuleDictProperty(output1=OutputSignal)
    input_classes = SignalClassMapProperty("input")
    output_classes = SignalClassMapProperty("output")
    _available_input_classes = OrderedDict(
        [
            ("InputDirect", InputDirect),
            ("InputFromOutput", InputFromOutput),
        ]
    )
    _available_output_classes = OrderedDict([("OutputSignal", OutputSignal)])

    # Sequence is a list of stage modules. By default the first stage is created
    sequence = ModuleListProperty(Stage, default=[{}])
    sequence._widget_class = LockboxSequenceWidget

    # adjusts the gain factor of the final stage while locked
    gain_optimizer = ModuleProperty(GainOptimizer)

    # config key, in the branch of the lockbox, of the settings of the other
    # lockbox classes: they are restored when a class is selected again
    _SAVED_CLASSES = "saved_classes"

    # current state of the lockbox
    current_state = StateSelectProperty(
        options=(lambda inst: ["unlock", "sweep", "lock_on"] + list(range(len(inst.sequence)))),
        default="unlock",
    )

    def _current_stage(self, state=None):
        if state is None:
            state = self.current_state
        if self.current_state == "lock_on":
            state = self.sequence[-1]
        if isinstance(state, int):
            return self.sequence[self.current_state]
        else:
            return state

    @property
    def current_stage(self):
        return self._current_stage()

    @property
    def signals(self):
        """a dict of all logical signals of the lockbox"""
        # only return those signals that are already initialized to avoid
        # recursive loops at startup
        signallist = []
        if hasattr(self, "_inputs"):
            signallist += self.inputs.items()
        if hasattr(self, "_outputs"):
            signallist += self.outputs.items()
        return OrderedDict(signallist)
        # return OrderedDict(self.inputs.items()+self.outputs.items())

    @property
    def asg(self):
        """the asg being used for sweeps"""
        if not hasattr(self, "_asg") or self._asg is None:
            self._asg = self.pyrpl.asgs.pop(self.name)
        return self._asg

    def calibrate_all(self, autosave=False, timeout_min=1):
        """
        Calibrates successively all inputs
        """
        curves = []
        for input in self.inputs:
            # one failing input must not prevent the calibration of the others
            try:
                c = input.calibrate(autosave=autosave, timeout_min=timeout_min)
                if c is not None:
                    curves.append(c)
            except Exception:
                self._logger.exception("Calibration of input %s failed.", input.name)
        return curves

    def get_analog_offsets(self, duration=1.0):
        """
        Measures and saves the analog offset for all inputs.

        This function is designed to measure the analog offsets of the redpitaya
        inputs and possibly the sensors connected to these inputs. Only call this
        function if you are sure about what you are doing and if all signal sources
        (lasers etc.) are turned off.

        The parameter duration specifies the time during which to average the
        input offsets.
        """
        for input in self.inputs:
            input.get_analog_offset(duration=duration)

    def unlock(self, reset_offset=True):
        """
        Unlocks all outputs.
        """
        if self._acquire_lock_task is not None:  # stop locking sequence
            # print("cancel acquire")
            self._acquire_lock_task.cancel()
        for output in self.outputs:
            output.unlock(reset_offset=reset_offset)
        self.current_state = "unlock"

    def _sweep(self):
        """
        Performs a sweep of one of the output. No output default kwds to avoid
        problems when use as a slot.
        """
        self.unlock()
        self.outputs[self.default_sweep_output].sweep()
        self.current_state = "sweep"

    def sweep(self):
        """
        Performs a sweep of one of the output. No output default kwds to avoid
        problems when use as a slot.
        """
        return self._sweep()

    async def _monitor_lock_status_async(self):
        while self.current_state not in ["unlock", "sweep"]:
            new_status = self.is_locked()
            if self.current_state == "lock_on" and not new_status:  # elf.lock_status:
                self._unlock_count += 1
                if not self.unlock_event.is_set():
                    self.unlock_event.set()
                    self.unlock_event = Event()
                if self.auto_lock:
                    self.lock_async()
            self.lock_status = new_status
            self._signal_launcher.update_lockstatus.emit([new_status])
            # optionally, call logging functionality implemented derived classes here...
            with contextlib.suppress(AttributeError):
                self.log_lockstatus()
            await sleep_async(self.lockstatus_interval)

    async def _lock_async(self, retry_times=1):
        """
        Launches the full lock sequence, stage by stage until the end.
        retry_times is used to specify the number of tries. 1 means,
        only one try is allowed, 0 means infinite retries.
        """
        current_try = 0
        while retry_times == 0 or current_try < retry_times:
            for stage in self.sequence:
                await stage._execute_async()
            if self.is_locked():
                return True
            current_try += 1
        return False

    def _set_final_stage(self, kwds):
        """Sets the attributes kwds (e.g. setpoint=0.5) of the final stage of
        the sequence, for lock() and lock_async()."""
        if not kwds:
            return
        if len(self.sequence) == 0:
            raise ValueError("The lock sequence has no stage to modify.")
        final_stage = self.sequence[-1]
        invalid = sorted(set(kwds) - set(final_stage._setup_attributes))
        if invalid:
            raise TypeError(
                f"Unexpected keyword arguments {invalid}: the valid ones are "
                f"the stage attributes {final_stage._setup_attributes}."
            )
        final_stage.setup(**kwds)

    def lock_async(self, retry_times=1, **kwds):
        """
        Launches the full lock sequence, stage by stage until the end.
        Returns a future whose result is True if the lockbox is locked at the
        end of the sequence, False otherwise.

        retry_times is the number of tries: 1 means only one try, 0 means
        infinite retries.
        kwds are attributes of the final stage of the sequence, set before the
        sequence starts and kept in the sequence, e.g.
        lock_async(setpoint=0.5, gain_factor=2.0).
        """
        self._set_final_stage(kwds)
        self._acquire_lock_task = ensure_future(self._lock_async(retry_times=retry_times))
        return self._acquire_lock_task

    def lock(self, timeout=None, retry_times=1, **kwds):
        """
        Same as lock_async, but waits for the end of the lock sequence and
        returns True if the lockbox is locked, False otherwise.

        timeout is the maximum duration of the lock acquisition in seconds.
        When it expires, the lock sequence is stopped and lock() returns
        False; the outputs stay as the sequence left them (unlock() releases
        them). With timeout=None (default), lock() waits for the end of the
        sequence (with retry_times=0, until the lockbox is locked).
        """
        self._set_final_stage(kwds)
        # In a notebook, force_background runs the sequence in PyRPL's
        # background loop, so that the cell can wait for it (as for single()).
        self._acquire_lock_task = ensure_future(
            self._lock_async(retry_times=retry_times), force_background=True
        )
        try:
            return wait(self._acquire_lock_task, timeout=timeout)
        except TimeoutError:
            self._logger.warning(
                "The lock was not acquired within %s s: the lock sequence was stopped.",
                timeout,
            )
            return False

    # interval at which sleep_while_locked checks for an unlock (s)
    _SLEEP_WHILE_LOCKED_INTERVAL = 0.02

    async def _sleep_while_locked_async(self, time_to_sleep):
        if not (self.current_state == "lock_on" and self.is_locked()):
            self._logger.error("Error during measurement - cavity unlocked. Aborting sleep...")
            return False
        # The lock monitor counts the unlocks it detects (every
        # lockstatus_interval). A change of state (unlock(), sweep(), a new
        # lock sequence) also ends the sleep.
        unlock_count = self._unlock_count
        end = time() + time_to_sleep
        while self.current_state == "lock_on" and self._unlock_count == unlock_count:
            remaining = end - time()
            if remaining <= 0:
                return True
            await sleep_async(min(remaining, self._SLEEP_WHILE_LOCKED_INTERVAL))
        return False

    def sleep_while_locked_async(self, time_to_sleep):
        """
        Same as sleep_while_locked, but returns immediately a future whose
        result is the result of sleep_while_locked.
        """
        return ensure_future(self._sleep_while_locked_async(time_to_sleep))

    def sleep_while_locked(self, time_to_sleep):
        """
        Waits for time_to_sleep (s) and returns True if the lockbox stayed
        locked. Returns False as soon as the lock monitor detects an unlock
        (it checks the lock every lockstatus_interval) or the lockbox leaves
        the lock, and immediately if the lockbox is not locked.
        """
        # In a notebook, force_background runs the sleep in PyRPL's background
        # loop, so that the cell can wait for it (as for lock()).
        return wait(
            ensure_future(self._sleep_while_locked_async(time_to_sleep), force_background=True)
        )

    def is_locked(self, input=None, loglevel=logging.INFO):
        """returns True if locked, else False. Also updates an internal
        dict that contains information about the current error signals. The
        state of lock is logged at loglevel"""
        if self.current_stage not in self.sequence:
            # not locked to any defined sequence state
            self._logger.log(
                loglevel,
                "Not locked: lockbox state '%s' does not correspond to a lock stage.",
                self.current_state,
            )
            return False
        # test for output saturation
        for o in self.outputs:
            if o.is_saturated:
                self._logger.log(loglevel, "Not locked: output %s is saturated.", o.name)
                return False
        # input locked to
        if input is None:
            if (
                hasattr(self, "_default_is_locked_input")
                and self._default_is_locked_input is not None
                and self._default_is_locked_input in self.inputs
            ):
                input = self._default_is_locked_input
            else:
                input = self.current_stage.input
        if not isinstance(input, InputSignal):
            input = self.inputs[input]
        # call is_locked of the input
        try:
            return input.is_locked(loglevel=loglevel)
        except TypeError:  # occurs if is_locked takes no argument loglevel
            return input.is_locked()

    def is_locked_and_final(self, loglevel=logging.INFO):
        """returns True if the final stage of the sequence is active and locked"""
        return self.current_stage is self.sequence[-1] and self.is_locked(loglevel=loglevel)

    @classmethod
    def _make_Lockbox(cls, parent, name):
        """returns a new Lockbox object of the type defined by the classname
        variable in the config file"""
        # identify class name
        try:
            classname = parent.c[name]["classname"]
        except KeyError:
            classname = cls.__name__
            parent.logger.debug(
                "No config file entry for classname found. Using class '%s'.", classname
            )
        parent.logger.debug("Making new Lockbox with class %s. ", classname)
        # return instance of the class
        return all_classnames()[classname](parent, name)

    def _classname_changed(self):
        # check whether a new object must be instantiated and return if not
        if self.classname == type(self).__name__:
            self._logger.debug(
                "Lockbox classname not changed: - formerly: %s, now: %s.",
                type(self).__name__,
                self.classname,
            )
            self._autosave_active = True
            return
        self._logger.debug(
            "Lockbox classname changed - formerly: %s, now: %s.",
            type(self).__name__,
            self.classname,
        )
        # save names such that lockbox object can be deleted
        pyrpl, name = self.pyrpl, self.name
        new_class = self.classname
        # launch signal for widget deletion
        self._signal_launcher.delete_widget.emit()
        # leave the hardware as if this lockbox had never existed
        self._disconnect()
        # keep the settings of this class for a later return to it, and
        # replace them by the settings saved for the new class
        self._swap_class_settings(type(self).__name__, new_class)
        # delete former lockbox (free its resources)
        self._clear()
        # Make sure that the former lockbox won't mess up with pyrpl
        # (in case the user has kept a reference to it)
        self.parent = None
        # make a new object
        new_lockbox = Lockbox._make_Lockbox(pyrpl, name)
        new_lockbox._classname = new_class
        # update references
        setattr(pyrpl, name, new_lockbox)  # pyrpl.lockbox = new_lockbox
        pyrpl.software_modules.append(new_lockbox)
        # apply the restored settings, as at the start of PyRPL
        new_lockbox._load_setup_attributes()
        # the saved signal classes must be those of the new class: the next
        # start of PyRPL could not load the classes of another one
        new_lockbox._save_signal_class_map("input")
        new_lockbox._save_signal_class_map("output")
        # create new dock widget
        for w in pyrpl.widgets:
            w.reload_dock_widget(name)

    def _stop_tasks(self):
        """Stop the lock sequence and the monitoring of the lock status."""
        if self._acquire_lock_task is not None:
            self._acquire_lock_task.cancel()
        if self._monitor_lock_status_task is not None:
            self._monitor_lock_status_task.cancel()

    def _disconnect(self):
        """Leave the hardware as if this lockbox had never existed.

        Stops the lock, resets the PIDs and IQ modules of the signals and
        disconnects them from the analog outputs, and switches off the inputs
        of the other modules that listen to a signal of this lockbox (such an
        input could not be loaded any more once the signal is gone). Used when
        the lockbox class changes, not when PyRPL closes: a running lock must
        survive the end of a session."""
        self._stop_tasks()
        self.gain_optimizer.stop()
        self._disconnect_references(self.name)
        for signal in list(self.inputs) + list(self.outputs):
            signal._disconnect()

    def _references(self, path):
        """Yield (module, attribute, signal name) for the inputs of the other
        modules that select the lockbox signal at path (e.g.
        'lockbox.inputs.port1'), or any signal below path (e.g. 'lockbox')."""
        for module in self.pyrpl.modules:
            if module is self:
                continue
            for attribute in module._setup_attributes:
                if not isinstance(getattr(type(module), attribute, None), InputSelectProperty):
                    continue
                # the selected signal name, read without validating it
                value = getattr(module, "_" + attribute, None)
                if isinstance(value, str) and (value == path or value.startswith(path + ".")):
                    yield module, attribute, value

    def _disconnect_references(self, path):
        """Switch off the inputs of the other modules that listen to the
        lockbox signal at path, or to any signal below path."""
        for module, attribute, value in list(self._references(path)):
            self._logger.info(
                "%s.%s listened to %s, which is removed: switching it off.",
                module.name,
                attribute,
                value,
            )
            setattr(module, attribute, "off")

    def _refresh_references(self, path):
        """Select again the lockbox signal at path in the modules that listen
        to it, so that they follow the DSP signal it now resolves to (e.g. the
        PID that an output reserved at its first use)."""
        for module, attribute, value in list(self._references(path)):
            setattr(module, attribute, value)

    def _swap_class_settings(self, old_class, new_class):
        """In the config, archive the settings of old_class and replace them by
        the archived settings of new_class, if any."""
        branch = self.c
        archive = branch._get_or_create(self._SAVED_CLASSES)
        kept = ("classname", self._SAVED_CLASSES)
        settings = {
            key: copy.deepcopy(value) for key, value in branch._data.items() if key not in kept
        }
        if settings:
            archive[old_class] = settings
        for key in [key for key in branch._keys() if key not in kept]:
            branch._pop(key)
        if new_class in archive:
            restored = copy.deepcopy(archive._data[new_class])
            archive._pop(new_class)
            for key, value in restored.items():
                branch[key] = value

    def _clear(self):
        """returns a new Lockbox object of the type defined by the classname
        variable in the config file"""
        pyrpl, name = self.pyrpl, self.name
        self._stop_tasks()
        # the sweep asg is not a submodule: free it explicitly, otherwise
        # every classname change after a sweep keeps one more asg reserved
        if getattr(self, "_asg", None) is not None:
            self.pyrpl.asgs.free(self._asg)
            self._asg = None

        # Detach from pyrpl before clearing the submodules. Freeing their
        # hardware modules reloads saved settings, whose validation lists the
        # signals of all software modules: a listed output of this lockbox
        # that was already cleared would reserve a new PID that nothing frees.
        setattr(pyrpl, name, None)  # pyrpl.lockbox = None
        try:
            self.parent.software_modules.remove(self)
        except ValueError:
            self._logger.warning(
                "Could not find old Lockbox %s in the list of "
                "software modules. Duplicate lockbox objects "
                "may coexist. It is recommended to restart "
                "PyRPL. Existing software modules: \n%s",
                self.name,
                str(self.parent.software_modules),
            )
        super()._clear()

        # redirect all attributes of the old lockbox to the new/future lockbox
        # object
        def getattribute_forwarder(obj, attribute):
            lockbox = getattr(pyrpl, name)
            return getattr(lockbox, attribute)

        self.__getattribute__ = getattribute_forwarder

        def setattribute_forwarder(obj, attribute, value):
            lockbox = getattr(pyrpl, name)
            return setattr(lockbox, attribute, value)

        self.__setattr__ = setattribute_forwarder

    @property
    def _time(self):
        """retrieves 'local' time of the lockbox"""
        return time()

    @property
    def params(self):
        """
        returns a convenient dict with parameters that describe if and with
        which settings the lockbox was properly.

        params from different Pyrpl lockboxes can be merged together without
        problems if the names of the config files differ
        """
        d = dict(config=self.c._root._filename)
        for var in [
            "is_locked",
            "is_locked_and_final",
            "current_state",
            "_state_change_time",
            "_time",
            "setpoint_unit",
        ]:
            val = recursive_getattr(self, var)
            if callable(val):
                val = val()
            d[var] = val
        for o in self.inputs:
            o.stats(t=1.0)
            d[o.name + "_mean"] = o.mean
            d[o.name + "_rms"] = o.rms
            d[o.name + "_calibration_data_min"] = o.calibration_data.min
            d[o.name + "_calibration_data_max"] = o.calibration_data.max
            if hasattr(o, "quadrature_factor"):
                d[o.name + "_quadrature_factor"] = o.quadrature_factor
        for o in self.outputs:
            d[o.name + "_mean"] = o.mean
            d[o.name + "_rms"] = o.rms
            pid = getattr(o, "_pid", None)  # None if the output was never used
            for attribute in ("setpoint", "p", "i", "ival", "input"):
                d[o.name + "_pid_" + attribute] = (
                    getattr(pid, attribute) if pid is not None else None
                )
        dd = dict()
        for k in d:
            dd[self.pyrpl.name + "_" + k] = d[k]
        return dd

    def _validate_signal_name(self, name, existing_names, signal_type):
        name = str(name).strip()
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name):
            raise ValueError(
                f"{signal_type} name must be a valid identifier: letters, numbers, "
                "and underscores only, and not starting with a number."
            )
        if name in existing_names:
            raise ValueError(f"{signal_type} '{name}' already exists.")
        if hasattr(type(getattr(self, signal_type + "s")), name):
            raise ValueError(f"{signal_type} '{name}' conflicts with an existing attribute.")
        return name

    def _next_signal_name(self, prefix, existing_names):
        i = 1
        while f"{prefix}{i}" in existing_names:
            i += 1
        return f"{prefix}{i}"

    def _save_signal_class_map(self, signal_type):
        if self._autosave_active:
            getattr(type(self), signal_type + "_classes").save_attribute(
                self, self._signal_class_map(signal_type)
            )
            self.c._root._save(deadtime=0)

    def _sync_stage_output_added(self, name):
        if not hasattr(self, "_sequence"):
            return
        for stage in self.sequence:
            if name not in stage.outputs:
                stage.outputs[name] = StageOutput

    def _sync_stage_output_removed(self, name):
        if not hasattr(self, "_sequence"):
            return
        for stage in self.sequence:
            if name in stage.outputs:
                stage.outputs.pop(name)

    def _refresh_output_options(self):
        output_names = list(self.outputs.keys())
        if len(output_names) > 0:
            try:
                current_output = self.default_sweep_output
            except (IndexError, ValueError):
                current_output = None
            if current_output not in output_names:
                self.default_sweep_output = output_names[0]
        self._signal_launcher.change_options.emit("default_sweep_output", output_names)

    def _refresh_stage_input_options(self):
        input_names = list(self.inputs.keys())
        if not hasattr(self, "_sequence"):
            return
        for stage in self.sequence:
            if len(input_names) > 0:
                try:
                    current_input = stage.input
                except (IndexError, ValueError):
                    current_input = None
                if current_input not in input_names:
                    stage.input = input_names[0]
            stage._signal_launcher.change_options.emit("input", input_names)

    def _add_output(self, output_class=None, name=None, emit_signal=True):
        """Add a new output to the lockbox."""
        if output_class is None:
            output_class = OutputSignal
        existing = list(self.outputs.keys())
        if name is None:
            name = self._next_signal_name("output", existing)
        name = self._validate_signal_name(name, existing, "output")
        self.outputs[name] = output_class
        self._sync_stage_output_added(name)
        self._save_signal_class_map("output")
        self._refresh_output_options()
        if emit_signal:
            self._signal_launcher.output_created.emit([self.outputs[name]])
        return self.outputs[name]

    def _remove_output(self, output):
        """Remove an output from the lockbox."""
        name = output.name
        self._signal_launcher.output_deleted.emit([output])
        self._disconnect_references(f"{self.name}.outputs.{name}")
        output._disconnect()
        self._sync_stage_output_removed(name)
        self.outputs.pop(name)
        self._save_signal_class_map("output")
        self._refresh_output_options()

    def _add_input(self, input_class=None, name=None, emit_signal=True):
        """Add a new input to the lockbox."""
        if input_class is None:
            input_class = InputDirect
        existing = list(self.inputs.keys())
        if name is None:
            name = self._next_signal_name("input", existing)
        name = self._validate_signal_name(name, existing, "input")
        self.inputs[name] = input_class
        self._save_signal_class_map("input")
        self._refresh_stage_input_options()
        if emit_signal:
            self._signal_launcher.add_input.emit([self.inputs[name]])
        return self.inputs[name]

    def _remove_input(self, input):
        """Remove an input from the lockbox."""
        name = input.name
        self._signal_launcher.remove_input.emit([input])
        self._disconnect_references(f"{self.name}.inputs.{name}")
        input._disconnect()
        self.inputs.pop(name)
        self._save_signal_class_map("input")
        self._refresh_stage_input_options()
