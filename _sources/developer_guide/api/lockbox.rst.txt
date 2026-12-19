Lockbox
*********

The lockbox sweeps, calibrates and locks a system: a Fabry-Perot cavity, an
interferometer, a laser frequency... Its use is described in
:ref:`lockbox-widget-label` and in :doc:`../../api`. This page explains its
structure and how to write the model of a new system.


Structure
=========

A lockbox is an instance of a subclass of ``Lockbox``, the *model* of the
system, selected with ``p.lockbox.classname``. It contains:

* ``inputs``: the signals measured on the system, instances of
  ``InputSignal``. Each input selects a DSP signal (``input_signal``) and gives
  the signal it expects as a function of the variable of the model (e.g. the
  detuning of a cavity) with ``expected_signal(variable)`` and
  ``expected_slope(variable)``. ``calibrate()`` measures the minimum, maximum,
  mean and rms of the signal over a sweep (``calibration_data``), on which
  ``expected_signal`` relies. ``is_locked()`` compares the signal with the
  values expected within ``is_locked_threshold`` of the setpoint.
* ``outputs``: the actuators, instances of ``OutputSignal``. Each output drives
  an analog output or a PWM pin through a PID module. Its ``dc_gain`` (in
  units of the variable per volt) and its transfer function give the PID gains
  that make the requested unity-gain frequency. It also sweeps the system
  (``sweep_amplitude``, ``sweep_frequency``...).
* ``sequence``: the stages of the lock. Each stage selects an input, a
  setpoint in units of the variable and a ``gain_factor``, and for each output
  whether to lock it (``lock_on``) and the offset to apply. ``lock()`` runs the
  stages in order, each for its ``duration``; the last stage stays active.
  Changes of the last stage apply immediately while locked.
* ``gain_optimizer``: while locked, adjusts the ``gain_factor`` of the last
  stage to minimize the rms of its input. Each cycle (``cycle_duration``)
  applies the center gain factor times ``1 ± amplitude`` in turn and measures
  the rms over the last ``measurement_time``; ``unity_gain_frequency`` sets how
  fast the center follows, and ``plot`` shows the rms and the gain factors
  while it runs. ``measure_lock_error()`` acquires the error signal of the
  last stage with a scope and plots its amplitude spectral density in
  ``setpoint_unit``/sqrt(Hz) (the error in V divided by the slope of the
  input at the setpoint); ``lock_error`` shows the mean density over
  [``error_band_start``, ``error_band_stop``] and the rms in that band.

The class of each input and output can be changed at runtime:
``input_classes`` and ``output_classes`` map each signal name to a class
name, or to ``"off"`` to remove the signal. They are saved in the
configuration file.


Hardware resources
==================

* An output reserves its PID module only when it is first used: by a sweep, a
  lock or an offset. Until then its ``signal()`` is ``"off"``, so that
  listing the DSP inputs, loading a configuration or unlocking reserves no
  module.
* An ``InputIq`` (e.g. a PDH error signal) reserves its IQ module the same way.
  Its settings are kept until then, and its setup resets the VCO, 2f and
  trigger registers of the IQ module.
* The modules that select a lockbox signal by name (e.g.
  ``pid1.input = "lockbox.outputs.piezo"``) follow it when its PID or IQ
  module is reserved.
* ``_disconnect()`` stops a signal from driving the analog outputs. It is
  called when the signal is removed and when the model changes, but not when
  PyRPL closes: a running lock survives the end of a session.


Changing the model
==================

Setting ``classname`` replaces the lockbox object by an instance of the new
class. Before, the old lockbox stops its lock, its loops and its gain
optimizer, disconnects its signals and sets to ``"off"`` the DSP inputs that
select them. Its settings are archived in the configuration file, under
``saved_classes``, per class name. The settings archived for the new class,
if any, are restored, so that coming back to a model restores its settings.


Sign convention
===============

The Red Pitaya PID computes ``error = input - setpoint``, which the lockbox
does not compensate, to keep the existing configurations working. If the
``dc_gain`` of the outputs and the input calibration describe the system with
the correct signs, a stage needs a negative ``gain_factor`` to give negative
feedback.


Writing a model
===============

A model derives from ``Lockbox``. It defines its default inputs and outputs,
the name of its variable and its own attributes; each input class defines the
signal it expects. For example:

.. code:: python

    from pyrpl.attributes import FloatProperty
    from pyrpl.software_modules.lockbox import (
        InputSignal, Lockbox, LockboxModuleDictProperty, OutputSignal)

    class QuadraticInput(InputSignal):
        """A signal proportional to the square of the variable."""

        def expected_signal(self, variable):
            return self.calibration_data.min + self.lockbox.coefficient * variable**2

        # optional: otherwise, the slope is computed numerically
        def expected_slope(self, variable):
            return 2.0 * self.lockbox.coefficient * variable

    class QuadraticLockbox(Lockbox):
        inputs = LockboxModuleDictProperty(error=QuadraticInput)
        outputs = LockboxModuleDictProperty(actuator=OutputSignal)
        variable = "displacement"

        coefficient = FloatProperty(default=1.0, min=1e-5, max=1e5)
        _setup_attributes = ["coefficient"]  # saved in the configuration file
        _gui_attributes = ["coefficient"]  # shown in the GUI

At startup, PyRPL imports the Python files of the folder ``lockbox`` of the
user directory (``PYRPL_USER_DIR``), so that their models can be selected by
their class name. The file
``pyrpl/software_modules/lockbox/models/custom_lockbox_example.py`` is a
commented example with custom calibrations, units and loops. The models
shipped with PyRPL (``FabryPerot``, ``HighFinesseFabryPerot``,
``Interferometer``, ``PdhInterferometer``, ``Linear``, ``Pll``, ``VcoPll``)
are in the same folder.

``Pll`` and ``VcoPll`` lock the phase of a signal to the local oscillator of
an IQ module: ``Pll`` tunes the oscillator that produces the signal through
an analog or PWM output, ``VcoPll`` tunes the local oscillator itself through
the VCO of the IQ modules (``cordic_vco`` profile). Their input measures the
phase with the CORDIC phase detector (``cordic`` profiles, whose
``cordic_gain`` trades range for resolution), the demodulated
quadrature, or the phase-frequency detector of the IQ modules (``pfd``),
and their outputs design the PID gains for a free oscillator or for a
resonator of given half-width in the loop. Slower actuators with a larger
range can offload the output: add an ``OffloadOutput``, an ``OffloadInput``
that reads the output to offload, and a stage that locks the first on the
second. The docstring of ``pyrpl/software_modules/lockbox/models/pll.py``
compares the detectors and gives an example of offload.

The lockbox is tested on a Fabry-Perot cavity simulated with the IQ modules of
the ``cordic_vco`` FPGA profile, see :doc:`../unittests`.
