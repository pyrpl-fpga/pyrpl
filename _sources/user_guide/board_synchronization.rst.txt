Synchronizing several Red Pitaya boards
***************************************

When one board does not have enough inputs, outputs or IQ modules, several
boards can work as one instrument. Two things are needed:

* the boards run on the same clock, so that their oscillators keep exactly the
  same frequency;
* their IQ oscillators start on the same trigger edge, so that the phase
  relation between the boards is fixed.

This was developed and tested with two boards; nothing limits it to two, as
long as the clock and the trigger reach every board. The original description
and the questions of users are in the GitHub discussion
`#519 <https://github.com/pyrpl-fpga/pyrpl/discussions/519>`_. The external IQ
trigger described there is now part of every FPGA profile except ``legacy``: the
``modif_fpga_pfd`` branch is no longer needed.

Sharing the clock
=================

Every board must run on the same 125 MHz clock instead of its own oscillator.

* A STEMlab 125-14 accepts an external clock on pins 23 and 24 (Ext. ADC
  Clk±) of its extension connector E2, as a differential LVDS signal, once
  the resistors R25 and R26 are moved to the positions R23 and R24. Red Pitaya
  also sells an "External clock" version of the board, modified at the
  factory. See the Red Pitaya documentation of the
  `STEMlab 125-14 External clock
  <https://redpitaya.readthedocs.io/en/latest/developerGuide/hardware/ORIG_GEN/125-14_EXT/top.html>`_,
  and their `FAQ
  <https://redpitaya.readthedocs.io/en/latest/quickStart/troubleshooting/FAQ.html#how-to-connect-the-external-clock-to-red-pitaya>`_
  for the other board models.

  .. warning::

     A modified board does not use its own oscillator anymore: without the
     external clock, its FPGA does not work, and PyRPL cannot use it.

* The clock source needs one 125 MHz LVDS output per board. We use a
  VersaClock 6E programmable clock generator (5P49V60) on a SparkFun board,
  programmed over I2C by an Arduino with
  `this library <https://github.com/michaelcroquette/SparkFun_Clock_5P49V60_Arduino_Library>`_.
  It has four outputs, hence it can drive up to four boards. A diagram of the
  connections is in the discussion #519.

* Red Pitaya's `Click Shields
  <https://redpitaya.readthedocs.io/en/latest/appsFeatures/examples/multiboard_sync/mutliboard-3-click_shield_acq.html>`_
  distribute a clock and a trigger line between boards; they have not been
  tested with PyRPL by its developers.

Starting the IQ oscillators together
====================================

Even with a shared clock, the phase between the IQ modules of two boards
depends on when each of them was started. To start them on the same clock
cycle, an IQ module can wait for a rising edge on an expansion pin. This is
set in its channel of the trigger module, ``rp.trig.iq0`` for ``rp.iq0``:

* with ``rp.trig.iq0.mode = "start_on_rise"`` and ``rp.trig.iq0.source = "P0"``
  (``"P0"`` to ``"P7"`` or ``"N0"`` to ``"N7"``), the oscillator is stopped (the IQ
  module outputs nothing, and its demodulated signals are zero) until the pin
  goes from low to high. It then starts at the phase ``iq.phase`` and runs
  continuously.
* with ``rp.trig.iq0.source = "always"`` (default), the oscillator runs at once.

These settings are also in the table of the trigger widget.

Wiring
------

Connect the pin DIO0_P (``P0`` in PyRPL, the external trigger input of the
Red Pitaya, on the extension connector E1) of all the boards together, and
connect their grounds. The pins use 3.3 V logic. Exactly one source must drive
the line:

* either one of the boards, which uses P0 as an output; it starts its own IQ
  modules too, since a pin used as an output still reads the level it drives;
* or an external 3.3 V logic signal, and all the boards use P0 as an input.

Python
------

On every board (``rp = p.rp``, where ``p`` is the ``Pyrpl`` object of the
board), set up the IQ modules to synchronize with the external trigger, here
``iq0``::

    rp.iq0.setup(
        frequency=1e6,
        amplitude=0.5,
        phase=0,
        output_direct="out1",
    )
    rp.trig.iq0.setup(source="P0", mode="start_on_rise")

P0 must be an input on every board except the one that drives the line (an
input is the default)::

    rp.hk.expansion_P0_output = False

On the board that drives the line, set P0 as an output and keep it low until
every IQ module is armed::

    rp.hk.expansion_P0_output = True
    rp.hk.expansion_P0 = False

Then start all the IQ modules, on all the boards, with a rising edge::

    rp.hk.expansion_P0 = True

To start them again, for example after a change of frequency, bring the line
low, arm every IQ module again, and make a new rising edge::

    rp.hk.expansion_P0 = False   # board that drives the line
    rp.trig.arm_all()            # every board
    rp.hk.expansion_P0 = True    # board that drives the line

The scope and the ASGs of each board can start on the same edge, to record or
generate signals from the start of the IQ modules: they have the channels
``rp.trig.scope``, ``rp.trig.asg0`` and ``rp.trig.asg1``, with the same settings.

Things to know
--------------

* **Arm while the line is low.** An IQ module that is armed while its trigger
  pin is high waits until the pin goes low, then high again.
* **Setting up an IQ module or an ASG arms it again.** After ``setup()``, a module
  that was started by a trigger stops and waits for the next edge: configure
  everything first, then start the modules. The other IQ modules of the board
  keep running, also when the network analyzer, the spectrum analyzer or the
  lockbox sets up its own IQ module.
* **The "Synchronize IQs" button** (``iq.synchronize_iqs()``) only acts on the IQ
  modules of one board whose source is ``"always"``.
* **Change the frequencies of all the boards, then start again.** A change
  of frequency on one board changes the phase relation with the other boards
  from that moment on.
* **Delays.** Each board captures the edge after two clock cycles, to avoid
  metastability. If the edge reaches the boards at different times (cables
  of different lengths, about 5 ns per meter), or close to a clock edge, two
  boards can start one clock cycle (8 ns) apart. This shifts their phases by
  360° × f × 8 ns, i.e. 2.9° at 1 MHz. A constant shift can be compensated with
  ``iq.phase``; to avoid it, use cables of the same length for the trigger
  line.
