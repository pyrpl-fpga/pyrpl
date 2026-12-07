Unittests
***********************

The tests live in ``pyrpl/test`` and run with pytest. They fall in three
groups:

* **Tests without hardware**, for example the IIR theory, the memory tree or
  the parameter edge cases. They run anywhere.
* **Hardware tests**: every test that uses the ``hardware_session`` fixture,
  directly or through the ``TestPyrpl`` base class, is marked ``hardware``
  automatically. They need a Red Pitaya.
* **Simulation tests**: hardware tests also marked ``simulation``. They pass
  on the simulated Red Pitaya (hostname ``_FAKE_``), so they run without a
  board too.

The board is selected with the environment variable ``REDPITAYA_HOSTNAME``.
When it is not set, or set to ``_FAKE_``, the tests use the simulated Red
Pitaya and skip the hardware tests that are not marked ``simulation``.

Running the tests
=================

Without a board::

    pytest pyrpl/test

With a board (Windows: ``set REDPITAYA_HOSTNAME=rp-xxxxxx.local``)::

    REDPITAYA_HOSTNAME=rp-xxxxxx.local pytest pyrpl/test

Only the hardware tests, or only the tests that do not need a board::

    pytest pyrpl/test -m hardware
    pytest pyrpl/test -m "not hardware or simulation"

The Red Pitaya session is only created when a selected test uses it, so the
tests without hardware never connect to a board. When it is created, the FPGA
is reprogrammed and the communication speed is checked against
``test.max_communication_time`` of the global configuration.

A hardware test that should also run on the simulated Red Pitaya gets the
``simulation`` marker, for a whole file with::

    pytestmark = pytest.mark.simulation

Only add it after checking that the test passes with
``REDPITAYA_HOSTNAME=_FAKE_``: the simulated Red Pitaya only models a part of
the register map.

FPGA profiles
=============

The session loads the FPGA profile named by ``REDPITAYA_FPGA_PROFILE``
(``default`` when unset). A test that needs a feature of some profiles
declares the capabilities it needs, and is skipped on the profiles that lack
them::

    @pytest.mark.requires_fpga("iq_vco")
    class TestFabryPerotSimulator: ...

The capabilities of each profile are listed in its manifest,
``pyrpl/fpga/bitstreams/<profile>/manifest.json``. See
:doc:`../user_guide/fpga_profiles` for running the tests on several profiles.

Rules for hardware tests
========================

The tests share one Red Pitaya session, so a test must not leave the board in
a state that changes the next ones:

* **Switch off the analog outputs.** After each test class, every module
  must have ``output_direct = "off"``; otherwise the test fails, naming the
  modules and their owners, and the outputs are switched off.
* **Give back the modules you reserve** (``owner``), and restore the inputs of
  the modules you reconfigure.
* **Spread the statistical checks.** A tolerance of 1.5 standard deviations
  fails one run in seven. Measure the scatter of a noisy result (see
  ``test_filtered_white_noise_psd_calibration``) and keep a tolerance of
  several standard deviations.

The lockbox is tested on a Fabry-Perot cavity simulated with the IQ modules
(``pyrpl/test/fabry_perot_simulator.py``, ``cordic_vco`` profile): its
transmission, reflection and PDH error signal are computed on the FPGA from
the piezo output, so the sweeps, calibrations and locks run as on a real
cavity.

Frequency responses
-------------------

Some hardware tests save their measured and expected frequency responses (data
and plots) in ``.pyrpl_test_results``, when run with ``--save-plot`` (or
``PYRPL_SAVE_PLOT=1``). The directory is labelled with the FPGA profile, or
with ``PYRPL_BITSTREAM_LABEL``.

Slow connections
----------------

When the session is created, a read and a write that take longer than
``test.max_communication_time`` of the global configuration
(``pyrpl/config/global_config.yml``) stop the tests. Over a remote connection,
use ``remote_global_config.yml``, as the continuous integration does: it
allows 0.5 s, and relaxes the speed expected by the network analyzer
benchmark (``test.reads_per_na_cycle``).

Continuous integration
======================

The ``CI`` workflow (``.github/workflows/ci.yml``) has two test jobs:

* ``unit`` runs the tests without hardware and the simulation tests on
  Python 3.10 to 3.15, on GitHub-hosted runners. Python 3.9 is not tested
  any more: the current Ubuntu runners no longer provide it.
* ``hardware`` runs the hardware tests on a single Python version, on the
  self-hosted runner connected to the Red Pitaya, once per FPGA profile
  (all of them but ``legacy``), one after the other. The ``default`` profile
  runs all the hardware tests; the other profiles only the tests of the
  features they add or change, and the register map. Failed tests are run
  again up to twice. The job is skipped when the board is offline; run the
  workflow manually once it is connected.

Both use ``pytest-timeout``, so that a hanging test fails instead of blocking
the job until its timeout.
