Releases
********

Unreleased
==========

FPGA

- add FPGA profiles: alternative FPGA images selected with
  ``Pyrpl(fpga_profile=...)`` (``default``, ``legacy``, ``no_iir``, ``iir32``,
  ``cordic``, ``cordic_vco``, ``arithmetic``, ``pid_derivative``), each
  described by a manifest of its modules, capabilities, register constants and
  delays; ``reloadfpga="auto"`` also reloads when another profile is loaded
  (see :doc:`user_guide/fpga_profiles`)
- the ``default`` profile meets all timing constraints: 24-bit IIR filter with
  8 biquads, pipelined IQ, PID, IIR and PWM blocks (their extra delays are
  taken into account by the transfer functions), no PID input filters
- PID anti-wind-up: the integrator stays between ``min_voltage`` and
  ``max_voltage`` instead of +-4 V, also when ``ival`` is written or a limit is
  changed. A PID whose output was at a limit reacts as soon as the error signal
  changes sign; before, its integrator first had to come back from up to 4 V.
  Locks whose integrator does not reach a limit behave as before. All profiles
  except ``legacy`` (images with the capability ``pid_anti_windup``)
- the trigger module starts and stops the other modules: it has a channel for
  each PID, IQ and ASG and for the scope (``rp.trig.iq0.source``, ``.mode``,
  ``.active``, ``.arm()``, and ``rp.trig.arm_all()``). A channel follows an
  expansion pin, the threshold of the trigger module, an ASG or the scope, and is
  active while the source is high or low, from an edge on, or between two edges.
  This gives a sample-and-hold of the PIDs, and starts the IQ oscillators of
  several boards on the same edge (see :doc:`user_guide/board_synchronization`).
  The widget of the trigger module has a table of the channels, and those of the
  IQs and PIDs show what they wait for. All profiles except ``legacy`` (images
  with the capability ``trigger_channels``, issue #501)
- the widget of the trigger module shows if the trigger is armed, and arms it
- redraw the schematic of the IQ modules: it is readable with dark themes too, its
  wires do not cross any more, and it shows that ``phase`` shifts the demodulation
  only, and the VCO of the ``cordic_vco`` profile
- the trigger module can output 1 V while its input is above the threshold
  (``rp.trig.output_signal = "level"``, same images)
- the phase of the ASG at the scope trigger (``scopetriggerphase``) is that of the
  trigger that starts the acquisition, not of the triggers after it. The ASGs
  start 16 ns later on ``ext_positive_edge`` and ``ext_negative_edge``: the pin
  goes through the same synchronizer as for the other modules (same images)
- add a CORDIC phase detector, standalone and integrated in IQ0 and IQ1, with
  its widget (``cordic`` and ``cordic_vco`` profiles). The CORDICs of IQ0 and
  IQ1 take the full-width quadratures (before ``quadrature_factor``) and
  compute the phase with a 20-bit angle every 136 ns, from the mean of I and Q
  over that time; ``iq.cordic_gain`` (1 to 64) scales the phase on the DSP
  bus, down to 2**-18 turn per count
- add voltage-controlled oscillators to the IQ modules (``vco_input``,
  ``vco_range``, ``vco_on``, ``cordic_vco`` profile)
- add a two-input arithmetic module: polynomial, product and ratio, with its
  widget (``arithmetic`` profile)
- add a band-limited PID derivative (``pid_derivative`` and ``arithmetic``
  profiles)
- the advanced trigger of each ASG uses its own settings: those of ``asg0`` and
  ``asg1`` were swapped (images with the capability ``asg_advanced_trigger``)
- ASG bursts without delay (``delay_between_bursts = 0``) end: the first burst
  never did. A level trigger (``ext_raw``, ``high``) no longer interrupts the
  waveform for 8 ns at the end of some periods (same images)
- IIR: the products are rounded to the nearest value, as in the ``legacy``
  profile and in ``iir.simulate_filter_int()``. The pipelined block rounded them
  down, which added an offset to the output (-9 mV with a 30 kHz resonance and 24
  bits). With 24 bits, filters with poles at a low frequency can still be a few
  mV off on DC signals; the ``iir32`` profile is more precise
- the high-pass input filters (IQ, PID, IIR and trigger modules) limit their
  output to +-1 V. With an input step above 1 V, it jumped to the opposite sign
- the hysteresis of the scope and of the trigger module also works when
  ``threshold`` +- ``hysteresis`` is beyond +-1 V: it was ignored, and noise gave
  false triggers. The trigger is then armed again when the signal reaches the
  end of its range
- the PIDs of the ``no_iir`` profile have one more cycle of delay (40 ns instead
  of 32 ns), as in ``pid_derivative``: a register in front of their input
  filters, without which the image does not meet its timing constraints. The
  transfer functions take it into account
- the address of the register bus comes straight from a register: the slowest
  paths of the images started there. Reading and writing registers takes as long
  as before
- every build writes its timing margins and the FPGA resources used to
  ``profiles/<profile>/build_report.txt``, and ``publish_fpga_profile.py``
  refuses an image that does not meet its timing constraints

Software

- add a read-only SCPI server for external acquisition programs, and the
  ``SignalPlotter`` software module that records DSP signals over long periods
  through it (see :doc:`user_guide/scpi_server`)
- monitor server: it maps the FPGA registers once at start-up instead of at
  every request, survives partial transfers, and no longer reads past its
  mapping when a read crosses a 128 kB boundary; the protocol is unchanged
- the hard-float monitor server is linked statically, so that a single binary
  runs on every Red Pitaya OS version; PyRPL installs it first, and replaces
  the server of a board whenever it differs from the packaged one, so that
  server updates are deployed automatically; ``make`` (or
  ``make_monitor_server.bat`` on Windows) builds it with Vitis 2024.2
- the client of the monitor server sends each request completely (a write of
  the ASG table, 64 kB, could be cut on some networks) and receives complete
  answers; a connection closed by the server is reported instead of blocking
  (issue #343)
- the first connection to a new board creates the PyRPL directory
  (``/opt/pyrpl``) reliably before installing the FPGA image and the server
- lockbox: the settings are saved per lockbox class and restored when coming
  back to a class; changing the class disconnects the PIDs, IQs and DSP inputs
  of the previous one; an output reserves its PID only when it is first used
  (sweep, lock or offset); changes of the final stage apply while locked; the
  gain optimizer works again; ``FPAnalogPdh`` and ``FPTilt`` report the lock
  state correctly
- lockbox: an output also resets the pause and differential settings of the
  PID it reserves (``paused``, ``pause_gains``, ``differential_mode_enabled``,
  and its trigger); left by a previous user of the PID, they prevented the lock
- lockbox: an output is reported as saturated, and the lockbox as not locked,
  when its integrator and its voltage are at the same limit. This was never
  detected at the default limit of +1 V, nor at limits that the 14-bit registers
  round outwards
- lockbox: ``lock(timeout=...)`` stops the lock sequence and returns False
  when the timeout expires; ``lock(setpoint=..., gain_factor=...)`` and
  ``lock_async(...)`` set these attributes of the final stage (they were
  ignored); the ``FabryPerot`` setpoint unit ``rel_reflection``, which was not
  implemented, is removed
- lockbox: new PLL models, which replace the old ``Pll`` model: ``Pll``
  locks a signal to the fixed-frequency LO of an IQ module by tuning the
  oscillator of the signal (analog or PWM output), ``VcoPll`` by tuning the LO
  through the VCO of the IQ modules (``cordic_vco`` profile). The phase
  detector is the CORDIC (``cordic`` profiles), the demodulated quadrature or
  the phase-frequency detector of the IQ modules; the setpoint is in deg, rad
  or turns; the outputs design the PID gains for a free oscillator or a
  resonator in the loop. Configurations saved with the old ``Pll`` model need
  their inputs and outputs set again
- lockbox ``Pll`` and ``VcoPll``: offload of the output to slower actuators
  with a larger range (e.g. a slow piezo, the temperature of a laser), in
  cascade if needed. Add an ``OffloadOutput`` and an ``OffloadInput`` that
  reads the output to offload (GUI: "+ Add input" and the "+" tab of the
  outputs), and a stage that locks the ``OffloadOutput`` on the
  ``OffloadInput``: it brings the offloaded output to the ``target_voltage``
  of the input
- lockbox ``Pll`` and ``VcoPll``, detector ``cordic``: ``cordic_gain``
  multiplies the phase signal (finer resolution, smaller range); the phase
  register of the IQ module brings the setpoint near 0
- lockbox: the plot of the gain optimizer shows the rms of the error signal
  and the gain factor (applied and center) in two labeled panels; the plots of
  the loops (gain optimizer, software PID) stayed empty because of an error in
  ``PlotWindow.append``. The cycle duration of the gain optimizer is renamed
  ``cycle_duration`` (formerly ``interval``): a configuration saved with
  ``interval`` falls back to the default 1 s
- lockbox: the button ``measure_lock_error`` of the gain optimizer records
  the error signal of the final stage with the scope and plots its amplitude
  spectral density in ``setpoint_unit``/sqrt(Hz); ``lock_error`` shows the
  mean density over [``error_band_start``, ``error_band_stop``] and the rms in
  that band
- GUI: a line break (``"\n"``) in the ``_gui_attributes`` of a module starts
  a new row of its widget (it moved the previous widget to the new row);
  ``ReadOnlyStringProperty`` displays a text set by the module, in a field
  that widens to show the whole text (at least ``min_chars`` characters)
- lockbox models can define the PID setpoint of an input
  (``InputSignal._setpoint_signal``), the loop gain outside the PID
  (``OutputSignal._external_loop_gain``) and the design of the PID gains
  (``OutputSignal._design_gains``); ``InputSignal.is_locked`` takes the
  setpoint to check (default: that of the current stage)
- lockbox: each stage has its own output settings: the stages, and the
  lockboxes created again after a class change, shared the list of outputs,
  which could hold outputs that no longer existed and crash the next class
  change; an input that reads an output added to the lockbox
  (``InputFromOutput``) is restored with the lockbox
- ``ModuleManager.pop(owner, names=[...])`` reserves a module among the given
  ones (e.g. the IQ modules that have a given detector)
- ``iq0.cordic_phase`` and ``iq1.cordic_phase`` read negative phases
  correctly (they read about 2**20 turns)
- ``iq.pfd_integral`` is in volts, from -1 to 1, like the ``pfd`` signal of the
  module (it read up to +-585)
- ``scope.voltage_out1`` and ``scope.voltage_out2`` are removed: they read parts
  of the trigger timestamp. Use ``sampler.out1`` and ``sampler.out2``
- ``asg.enable_advanced_trigger()`` works again (it always raised an error) and
  stops the output after ``duration``; it needs an FPGA image with the
  capability ``asg_advanced_trigger``
- ``asg.bursts`` is the number of bursts (issue #493): there was one more than
  asked for. The minimum is 1, one burst per trigger (formerly 0); scripts that
  compensated for the extra burst must be updated
- lockbox in notebooks: ``lock()``, ``sleep_while_locked()`` and
  ``Stage.execute()`` work (they raised an error); ``sleep_while_locked()``
  also returns False when the lockbox is unlocked or relocked during the
  sleep; add ``sleep_while_locked_async()``
- curve viewer: "save params" saves the edited parameters of the curve
- curve viewer reworked (issues #256 and #262): resizable panes; the list
  shows the id, name and date of the curves as a tree (the curves saved
  together under the first one), updates by itself when a curve is saved or
  deleted (also by another program), and can be filtered by name; ticked
  curves are plotted together with the selected one (``overlay``), with the
  curves listed under it (``show_childs``); the axes are labeled from the
  module that saved the curve, with a log frequency axis for network analyzer
  curves saved in log scale (``log_x``), an option to unwrap the phase, and
  spectra in their display unit; the name and a comment can be edited and
  saved with the parameters; "Export..." writes the curve to a CSV file;
  "Delete" asks for a confirmation
- curves: ``CurveDB.index()`` lists the names, dates and hierarchy of the
  saved curves from a cache file (``index.json`` in the curve directory),
  reading only the curves saved since; ``CurveDB.add_listener()`` calls a
  function when a curve is saved or deleted; deleting a curve whose parent
  or children were already deleted no longer raises
- saved curves record the module that saved them (``module``,
  ``module_class``), the date and the version of PyRPL; the second channel of
  the scope, and the other spectra of the spectrum analyzer in baseband mode,
  are saved as children of the first curve
- multi-line text fields (e.g. the parameters of the curve viewer) show
  their text as plain text, even when it looks like HTML
- GUI: number fields are as wide as their values in the font of the GUI
  (they were measured in a 12 pt font: a third too wide for the 9 pt font of
  Windows, and too narrow for larger fonts, which cut the values), and their
  buttons stay next to them in wider cells; the unit of frequencies and times
  is a narrower button with a menu of the units; read-only result fields
  (e.g. ``lock_error``) are 34 px narrower with the Windows style
- GUI: labels are the attribute names with spaces instead of underscores, or
  a shorter label given to the property (``label=``, e.g. "differential
  mode"); the tooltip starts with the attribute name; method buttons are
  named the same way
- GUI: the mouse wheel no longer changes combo boxes (it scrolls the window);
  a combo box is at most about 16 characters wide (a longer option is
  shortened in the box, the list shows it entirely); filters that the FPGA
  profile does not have (e.g. the PID input filter of the ``default``
  profile) no longer leave an empty label
- GUI: fields stay right under their labels when a column next to them is
  taller (they drifted down, e.g. in the IQ panel), and check boxes are
  centred on the fields next to them; the spectrum analyzer settings are on
  two aligned rows, with ``acbandwidth`` among the iq-mode settings that
  it belongs to
- GUI: text fields widen to show their whole text, up to 200 px (the curve
  name next to the run buttons showed e.g. "trumanalyzer curve")
- lockbox: removing an input, or closing the tab of an output, asks for a
  confirmation
- network analyzer: the example of its documentation works (issue #435)
- IQ modules: ``amplitude`` is rounded to the resolution of the outputs (1 LSB,
  0.12 mV), and reads the amplitude that is really output. The FPGA rounded it
  down, while the network analyzer divided by the requested value: a scan at
  0.01 V was 1.2 % too low
- network analyzer: ``unwrap_phase`` unwraps the plotted and exported phase
  along the sweep, so that it continues beyond +-180 deg instead of jumping
  by 360 deg
- spectrum analyzer: the decimation filter correction can be switched off
  (``correct_decimation``) for broadband noise; the rbw is saved with the
  curves; the ``Vrms/sqrt(Hz)`` unit is fixed
- the spectrum analyzer borrows iq2 from the network analyzer while the latter
  is stopped, instead of sharing it; the network analyzer switches its
  excitation off when paused or stopped
- select properties accept their options given as strings
- the version of older Red Pitaya OS versions is detected (e.g. 0.92, which
  has no ``/root/.version``) instead of logging a warning
- PWM: the outputs are switched off again when PyRPL connects (without
  overwriting their saved settings), so reading ``pwm0.input`` no longer
  connects the PWM to ``in1``; the "no pyrpl instance" warnings are gone, and
  ``p.rp.restart()`` no longer fails with "'Pyrpl' object is not callable"
- ``module.<name>_options`` (e.g. ``pid0.input_options``) lists the current
  options of every multiple-choice and filter setting: it exists from the
  start and follows the changes of the options (e.g. the lockbox signals),
  instead of a copy made at the first access of the setting
- curves: deleting a curve that has a parent works; listing the curve ids no
  longer loads every curve
- notebooks work with ipykernel 7: in a notebook, PyRPL processes the Qt
  events itself instead of enabling ``%gui qt``, which can stop ipykernel 7
  kernels on Windows when cells are run one after the other; ipykernel is no
  longer limited to versions before 6.30
- support Python 3.14 and 3.15; require Python 3.9 or later (3.9 is no
  longer tested by the continuous integration)

Tests

- split the tests into tests without hardware and hardware tests (markers
  ``hardware`` and ``simulation``); continuous integration runs the hardware
  tests on every FPGA profile but ``legacy``
- tests declare the FPGA capabilities they need with
  ``@pytest.mark.requires_fpga``
- each hardware test must leave the analog outputs off
- test the lockbox on a Fabry-Perot cavity simulated with the IQ modules
  (``cordic_vco`` profile)
- test the ``Pll`` and ``VcoPll`` lockboxes on an oscillator emulated by iq0
  with the three phase detectors (``cordic_vco`` profile), and their logic,
  offload included, on every profile and without a board
- test the lockbox on the board in a Jupyter kernel
  (``pyrpl/test_ipython_notebook/test_lockbox.ipynb``, run by the hardware
  job of the ``default`` profile)
- test the client of the monitor server against a fake server that splits
  its answers; run the example of the network analyzer documentation on the
  board
- the lockbox tests (``test_lockbox.py`` and the notebook) write every setting
  of the PID used as the plant, instead of relying on the registers left by
  the previous tests
- ``test_validate_and_normalize.py`` restores the settings of every module
  after scrambling them, and passes when run alone (the IIR gain was outside
  the coefficient range without poles and zeros)
- continuous integration: a new push to a pull request cancels the run of the
  previous commit; the hardware jobs of two runs no longer cancel each other
- the coverage includes the Jupyter kernels of the notebook tests and the
  lockbox notebook; the coverage is uploaded to Codecov even when a test
  fails
- test the OS version detection and the start-up of the PWM outputs without
  a board (``test_redpitaya_startup.py``)
- test the installation logic of the monitor server; add a script that
  compares the speed of two monitor server binaries on a board
  (``pyrpl/monitor_server/benchmark_monitor_server.py``)

Documentation

- the documentation workflow has a job that uploads the HTML documentation to
  Read the Docs (direct upload): ``latest`` from the main branch, ``stable``
  and the version of each published release; it is commented out until Read
  the Docs enables direct upload for the project

Version 0.9.9.2 (November 6, 2026)
==================================

- the GUI shows frequencies and times in engineering units (Hz, kHz, MHz,
  µs, ms, s)
- the network analyzer plots the magnitude in dB or in volts
- the acquisition modules have an "Export..." button that writes the data to
  a CSV file, and show what "Save curve" saved
- enable the high-DPI scaling of Qt 5, so that windows are drawn correctly on
  screens with different scalings
- spectrum analyzer: fix the crash in IQ mode with NumPy 1.24 or later, the
  name of the curves saved in IQ mode, the plot when no curve is selected, and
  the redraw after a change of mode
- fix the computation of the IIR filter coefficients
- the asynchronous acquisitions work with Python 3.14, in scripts, IPython and
  notebooks
- lockbox: the Calibrate button is disabled during a calibration
- fix the name of the FPGA image file on Red Pitaya OS 2.0

Version 0.9.9.1 (August 6, 2026)
=================================

- include dynamically imported lockbox models in PyInstaller executables
- prevent frozen-app import failures from being obscured by an invalid fallback
  import
- make PyQt5 selection deterministic when other Qt bindings are installed in
  the build environment
- smoke-test the Windows executable before publishing a binary release

Version 0.9.9.0 (August 5, 2026)
=================================

- add compatibility with Red Pitaya OS 3, including FPGA overlay loading and
  automatic installation of the compatible hard-float monitor server
- improve Red Pitaya OS-version detection and command-output parsing
- disable Nagle's algorithm for monitor-server requests to avoid delayed small
  register transactions, especially on Windows
- allow lockbox inputs and outputs to be added and removed dynamically and
  persist their selected signal classes
- make lockbox widgets robust to unconfigured inputs and Qt tab initialization,
  and isolate lockbox/PID state between tests
- keep constant scope traces visible when they coincide with a grid line
- modernize imports and formatting and update the test suite for Python 3.13

Version 0.9.8.0
===============

- add compatibility with Red Pitaya Gen 2
- add smarter ``reloadfpga="auto"`` startup behavior, reloading the FPGA image
  only when the PyRPL bitfile is not already loaded
- improve and modernize the documentation
- improve SSH connection handling
- support Python through version 3.13; Python 3.14 is not yet supported because
  of changes to ``asyncio``
- modernize continuous integration and testing; remote hardware tests can
  remain sensitive to network latency between GitHub-hosted runners and the
  Red Pitaya

Version 0.9.5.0
===============

- merges the "0.9.3-develop" branch with accumulated upgrades from over 2 years
- last version to support Python 2.7 (though not running tests anymore)
- tested on Python 3.6 and 3.7
- significant improvements to IIR filter module

Version 0.9.4.0
===============

- smoother transitions of output voltages during lockbox stage transitions
- extend automatic Red Pitaya discovery to multiple network adapters and
  STEMlab OS 0.98
- improve the documentation hosted on `pyrpl.org <https://www.pyrpl.org>`_ and
  provide a `video tutorial <https://www.youtube.com/watch?v=WnFkz1adhgs>`_
- automatically generate Windows, Linux, and macOS binaries for releases and
  publish them on `SourceForge <https://sourceforge.net/projects/pyrpl/files/>`_

Version 0.9.3.x and earlier
===========================

There are no release notes for PyRPL versions prior to version 0.9.4.0.

