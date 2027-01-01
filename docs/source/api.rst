API manual
**************

This manual will guide you step-by-step through the programming interface of each PyRPL modules.

1 First steps
=================

If the installation went well (see :doc:`user_guide/installation/index`), you
should now be able to load the package in python:

.. code:: python

    from pyrpl import Pyrpl

Connecting to the RedPitaya
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

You should have a working SD card with the official RedPitaya OS in your
RedPitaya (follow the quick-start steps of the `RedPitaya documentation
<https://redpitaya.readthedocs.io/>`_). The RedPitaya should be connected via
ethernet to your computer or to your local network. If you type its address in
a browser, for example ``rp-xxxxxx.local`` where ``xxxxxx`` are the last 6
characters of its MAC address, you should be able to start the different apps
from the manufacturer. If this works, we can load the python interface of
pyrpl by specifying the RedPitaya's hostname or ip address (if you leave it
blank, a window lets you choose among the RedPitayas of your local network).

.. code:: python

    HOSTNAME = "rp-xxxxxx.local"

.. code:: python

    from pyrpl import Pyrpl
    p = Pyrpl(config='',  # do not use a config file
              hostname=HOSTNAME)

When it starts, PyRPL connects to your RedPitaya via SSH, loads the FPGA
design, then installs and starts a small server application on the
RedPitaya. Once your python session has connected to that server (log message
'Successfully connected to Redpitaya'), all things are in place to get
started. If something goes wrong, the log messages tell you which step failed.


Basic communication with your RedPitaya
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

.. code:: python

    # Access the RedPitaya object in charge of communicating with the board
    r = p.rp

    #check the value of input1
    print(r.scope.voltage_in1)

With the last command, you have successfully retrieved a value from an
FPGA register. This operation takes a few hundred µs over a local ethernet
connection. So there is enough time to repeat the reading n times.

.. code:: python

    # see how the adc reading fluctuates over time
    import time
    from matplotlib import pyplot as plt
    times, data = [],[]
    t0 = time.time()
    n = 3000
    for i in range(n):
        times.append(time.time()-t0)
        data.append(r.scope.voltage_in1)
    print("Rough time to read one FPGA register: ", (time.time()-t0)/n*1e6, "µs")
    %matplotlib inline
    f, axarr = plt.subplots(1,2, sharey=True)
    axarr[0].plot(times, data, "+")
    axarr[0].set_title("ADC voltage vs time")
    axarr[1].hist(data, bins=10,density=True, orientation="horizontal")
    axarr[1].set_title("ADC voltage histogram")

You see that the input values are not exactly zero. This is normal with
all RedPitayas as some offsets are hard to keep zero when the
environment changes (temperature etc.). So we will have to compensate
for the offsets with our software. Another thing is that you see quite a
bit of scatter between the points - almost as much that you do not see
that the datapoints are quantized. The conclusion here is that the input
noise is typically not totally negligible. Therefore we will need to use
every trick at hand to get optimal noise performance.

After reading from the RedPitaya, let's now try to write to the register
controlling the first 8 yellow LED's on the board. The number written to
the LED register is displayed on the LED array in binary representation.
You should see some fast flashing of the yellow leds for a few seconds
when you execute the next block.

.. code:: python

    #blink some leds for 5 seconds
    from time import sleep
    for i in range(1025):
        r.hk.led=i
        sleep(0.005)

.. code:: python

    # now feel free to play around a little to get familiar with binary representation by looking at the leds.
    from time import sleep
    r.hk.led = 0b00000001
    for i in range(10):
        r.hk.led = ~r.hk.led>>1
        sleep(0.2)

.. code:: python

    import random
    for i in range(100):
        r.hk.led = random.randint(0,255)
        sleep(0.02)

2 RedPitaya (or Hardware) modules
==================================

Let's now look a bit closer at the class RedPitaya. Besides managing the
communication with your board, it contains different modules that
represent the different sections of the FPGA. You already encountered
two of them in the example above: "hk" and "scope". Here is the full
list of modules:

.. code:: python

    r.hk #"housekeeping" = LEDs and digital inputs/outputs
    r.ams #"analog mixed signals" = auxiliary ADCs and DACs.

    r.scope #oscilloscope interface
    r.sampler #reads the instantaneous value of any signal

    r.asg0 #"arbitrary signal generator" channel 0
    r.asg1 #"arbitrary signal generator" channel 1

    r.pid0 #first of three PID modules
    r.pid1
    r.pid2

    r.iq0 #first of three I+Q quadrature demodulation/modulation modules
    r.iq1
    r.iq2

    r.iir #"infinite impulse response" filter module that can realize complex transfer functions

    r.trig #trigger module, to start and stop the other modules, or timestamp events
    r.pwm0 #slow analog outputs (pulse-width modulated) of the extension connector
    r.pwm1

The modules present depend on the FPGA profile loaded (see
:doc:`user_guide/fpga_profiles`): the profiles without IIR have no ``r.iir``,
the ``cordic`` and ``cordic_vco`` profiles add ``r.cordic``, the
``arithmetic`` profile adds ``r.arithmetic``, and the ``iir32`` profile has
only two PIDs. The loaded profile and its capabilities are given by::

    r.fpga_profile.id
    r.fpga_profile.capabilities


ASG and Scope module
~~~~~~~~~~~~~~~~~~~~~~

Arbitrary Signal Generator
~~~~~~~~~~~~~~~~~~~~~~~~~~

.. automodule:: pyrpl.hardware_modules.asg

Oscilloscope
~~~~~~~~~~~~

.. automodule:: pyrpl.hardware_modules.scope

Trigger module
~~~~~~~~~~~~~~

.. automodule:: pyrpl.hardware_modules.trig


PID module
~~~~~~~~~~

.. automodule:: pyrpl.hardware_modules.pid

IQ module
~~~~~~~~~~

.. automodule:: pyrpl.hardware_modules.iq

IIR module
~~~~~~~~~~

.. automodule:: pyrpl.hardware_modules.iir

CORDIC module
~~~~~~~~~~~~~

Available in the ``cordic`` and ``cordic_vco`` profiles, see
:doc:`user_guide/fpga_profiles`.

.. automodule:: pyrpl.hardware_modules.cordic

Arithmetic module
~~~~~~~~~~~~~~~~~

Available in the ``arithmetic`` profile, see :doc:`user_guide/fpga_profiles`.

.. automodule:: pyrpl.hardware_modules.arithmetic


3 Pyrpl (or Software) modules
==================================

Software modules are modules that don't have an FPGA counterpart. They are directly accessible at the root pyrpl object
(no need to go through the redpitaya object), for example the network analyzer:

.. code:: python

     HOSTNAME = "rp-xxxxxx.local"
     from pyrpl import Pyrpl
     p = Pyrpl(hostname=HOSTNAME)

     # hardware modules are members of the redpitaya object
     p.rp.iq0

     # software modules are members of the root pyrpl object
     p.networkanalyzer

Software modules usually perform higher-level tasks than hardware modules. Moreover, accessing a hardware module without
care could be harmful to some acquisition already running on the redpitaya. For this reason, it is advisable to access hardware modules
via module managers only.

Using Module Managers
~~~~~~~~~~~~~~~~~~~~~~~~

.. automodule:: pyrpl.software_modules.module_managers

Spectrum Analyzer
~~~~~~~~~~~~~~~~~~~

.. automodule:: pyrpl.software_modules.spectrum_analyzer

Lockbox
~~~~~~~~~

The lockbox (``p.lockbox``) sweeps, calibrates and locks a system such as a
Fabry-Perot cavity or an interferometer, with a sequence of stages. Its GUI
is described in :ref:`lockbox-widget-label`; the same settings are available
from Python:

.. code:: python

    # model of the system; the settings of each model are kept, and restored
    # when coming back to it
    p.lockbox.classname = "FabryPerot"
    lb = p.lockbox  # changing the model replaces the lockbox object

    # signal class of each input ("off" removes an input)
    lb.input_classes = {"transmission": "FPTransmission",
                        "reflection": "FPReflection"}
    lb.inputs.reflection.input_signal = "in1"
    lb.outputs.piezo.output_channel = "out1"

    lb.sweep()          # sweep the default sweep output
    lb.calibrate_all()  # min, max, mean and rms of every input over a sweep
    lb.lock()           # run the sequence of stages (blocking)
    lb.is_locked()
    lb.unlock()

    # adjust the gain of the last stage to minimize the rms of its error signal
    lb.gain_optimizer.start()

    # noise of the error signal of the last stage in setpoint_unit/sqrt(Hz),
    # averaged over 10 Hz - 1 kHz (wait is in pyrpl.async_utils)
    lb.gain_optimizer.setup(error_band_start=10, error_band_stop=1e3)
    density = wait(lb.gain_optimizer.measure_lock_error())
    frequencies, spectrum = lb.gain_optimizer.lock_error_spectrum

Each output reserves a PID module only when it is first used (sweep, lock or
offset). Changing ``classname`` stops the lock and disconnects the PIDs, IQ
modules and DSP inputs used by the previous lockbox. Custom lockbox models are
described in :doc:`developer_guide/api/lockbox`.

Signal plotter
~~~~~~~~~~~~~~~

The ``SignalPlotter`` (``p.signalplotter``) records DSP signals over long
periods through the read-only SCPI server, see :doc:`user_guide/scpi_server`.
