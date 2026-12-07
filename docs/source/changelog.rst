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
- add an external sample-and-hold of the PIDs, driven by an expansion pin
  (``pause_source``, ``pause_pin``, ``default`` profile)
- add an external trigger of the IQ oscillators, to start the oscillators of
  several boards on the same edge (``trigger_source``, ``trigger_pin``)
- add a CORDIC phase detector, standalone and integrated in IQ0 and IQ1, with
  its widget (``cordic`` and ``cordic_vco`` profiles)
- add voltage-controlled oscillators to the IQ modules (``vco_input``,
  ``vco_range``, ``vco_on``, ``cordic_vco`` profile)
- add a two-input arithmetic module: polynomial, product and ratio, with its
  widget (``arithmetic`` profile)
- add a band-limited PID derivative (``pid_derivative`` and ``arithmetic``
  profiles)

Software

- add a read-only SCPI server for external acquisition programs, and the
  ``SignalPlotter`` software module that records DSP signals over long periods
  through it (see :doc:`user_guide/scpi_server`)
- lockbox: the settings are saved per lockbox class and restored when coming
  back to a class; changing the class disconnects the PIDs, IQs and DSP inputs
  of the previous one; an output reserves its PID only when it is first used
  (sweep, lock or offset); changes of the final stage apply while locked; the
  gain optimizer works again; ``FPAnalogPdh`` and ``FPTilt`` report the lock
  state correctly
- spectrum analyzer: the decimation filter correction can be switched off
  (``correct_decimation``) for broadband noise; the rbw is saved with the
  curves; the ``Vrms/sqrt(Hz)`` unit is fixed
- the spectrum analyzer borrows iq2 from the network analyzer while the latter
  is stopped, instead of sharing it; the network analyzer switches its
  excitation off when paused or stopped
- select properties accept their options given as strings
- ``module.<name>_options`` (e.g. ``pid0.input_options``) lists the current
  options of every multiple-choice and filter setting: it exists from the
  start and follows the changes of the options (e.g. the lockbox signals),
  instead of a copy made at the first access of the setting
- curves: deleting a curve that has a parent works; listing the curve ids no
  longer loads every curve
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

