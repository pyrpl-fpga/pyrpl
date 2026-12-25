:orphan:

Introduction to pyrpl
=====================

.. note::

   This page is the text of the tutorial notebook, which you can download as
   a :download:`Jupyter notebook <tutorial.ipynb>`. See also
   :doc:`../installation/index`, :doc:`../fpga_profiles`, :doc:`../../gui`
   and :doc:`../../api`.

1) Introduction
---------------

The RedPitaya is an affordable FPGA board with fast analog inputs and
outputs. This makes it interesting also for quantum optics experiments.
The software package PyRPL (Python RedPitaya Lockbox) is an
implementation of many devices that are needed for optics experiments
every day. The user interface and all high-level functionality is
written in python, but an essential part of the software is a custom
FPGA design. This design comes in several *FPGA profiles*, which trade
some modules for others (for example more IIR filter stages, a CORDIC
module or a voltage-controlled oscillator); this tutorial uses the
``default`` profile. While most users probably never want to touch the
FPGA design, the Verilog source code is provided together with this
package and may be modified to customize the software to your needs.

2) Table of contents
--------------------

In this document, you will find the following sections:

1. Introduction
2. ToC
3. Installation
4. First steps
5. RedPitaya Modules
6. The Pyrpl class
7. The Graphical User Interface

If you are using Pyrpl for the first time, you should read sections 1-4.
This will take about 15 minutes and should leave you able to communicate
with your RedPitaya via python.

If you plan to use Pyrpl for a project that is not related to quantum
optics, you probably want to go to section 5 then and omit section 6
altogether. Inversely, if you are only interested in a powerful tool for
quantum optics and don’t care about the details of the implementation,
go to section 6. If you plan to contribute to the repository, you should
definitely read section 5 to get an idea of what this software package
really does, and where help is needed. Finally, Pyrpl also comes with a
Graphical User Interface (GUI) to interactively control the modules
described in section 5. Please, read section 7 for a quick description
of the GUI.

3) Installation
---------------

Option 1 (recommended): install PyRPL with uv
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

`uv <https://docs.astral.sh/uv/>`__ installs Python, creates an isolated
environment and installs PyRPL. PyRPL supports Python 3.9 through 3.15;
Python 3.12 is a conservative choice with broad Qt support:

.. code:: bash

   uv python install 3.12
   uv venv --python 3.12
   uv pip install "pyrpl[qt-pyqt5]"

PyRPL requires one Qt binding: you can replace ``qt-pyqt5`` with
``qt-pyqt6``, ``qt-pyside2``, or ``qt-pyside6``. From a notebook,
install PyRPL in the environment of the kernel with ``%pip``, as in the
next cell.

The `releases page <https://github.com/pyrpl-fpga/pyrpl/releases>`__
also provides a precompiled application for Windows, macOS and Linux,
which does not need a Python installation.

.. code:: ipython3

    #no-test
    %pip install "pyrpl[qt-pyqt5]"

.. code:: ipython3

    import pyrpl
    print("pyrpl version:", pyrpl.__version__)
    print("pyrpl location:", pyrpl.__file__)


If you already had another PyRPL installation, make sure the imported
path points to the environment/repository you intend to use.

Option 2: clone the repository (developers)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Clone the repository with `git <https://git-scm.com/downloads>`__ and
synchronize a development environment from the project root:

.. code:: bash

   git clone https://github.com/pyrpl-fpga/pyrpl.git
   cd pyrpl
   uv sync --extra qt-pyqt5 --extra dev

Run commands in this environment with ``uv run``, for example
``uv run python -m pyrpl your_configuration_name``. Without uv, use
``python -m pip install -e ".[qt-pyqt5,dev]"`` for an editable
installation.

Option 3: existing conda installation (optional)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

If your laboratory already uses conda, let conda manage Python and the
environment, then install PyRPL from PyPI:

.. code:: bash

   conda create -n pyrpl-env python=3.12 pip
   conda activate pyrpl-env
   python -m pip install "pyrpl[qt-pyqt5]"

.. code:: ipython3

    #no-test
    # launch PyRPL once installation is complete
    !python -m pyrpl your_configuration_name


Compiling the server application (optional)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The software comes with precompiled versions of the server application
(written in C) that runs on the RedPitaya. PyRPL uploads and starts it
automatically when it connects. If you changed its source code
(``pyrpl/monitor_server/monitor_server.c``), you can recompile it in the
folder ``pyrpl/monitor_server`` with the ARM cross-compiler of Vitis
2024.2:

``arm-linux-gnueabihf-gcc -std=gnu99 -O2 -static -o monitor_server_0.95 monitor_server.c``

The static link makes the program independent of the version of the
RedPitaya OS. The ``Makefile`` of this folder builds the server
programs. If you do not have a cross-compiler installed on your
computer, you can also compile directly on the RedPitaya: upload the
directory ``pyrpl/monitor_server`` to the RedPitaya, and launch the
compilation there with the command
``gcc -o monitor_server_0.95 monitor_server.c``.

Compiling the FPGA bitfile (optional)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

PyRPL comes with a compiled image of every FPGA profile, in
``pyrpl/fpga/bitstreams``. You only need to compile the FPGA code to
change it. This requires Vivado 2024.2: its free Standard edition
supports the Zynq-7010 of the RedPitaya. In the folder ``pyrpl/fpga``,
build a profile, for example ``cordic``, with

``make_bin.bat cordic``

on Windows (without argument, ``make_bin.bat`` builds the ``default``
profile), or on Linux with

``source /opt/Xilinx/Vivado/2024.2/settings64.sh``

``vivado -nolog -nojournal -mode batch -source red_pitaya_vivado.tcl -tclargs cordic build/cordic``

The compilation takes between 10 and 30 minutes. The results are written
to ``build/<profile>``; a build never overwrites the tested images in
``bitstreams``. Check in the timing report that all timing constraints
are met. To use the new image, stage it with

``python publish_fpga_profile.py cordic``

and load it with ``Pyrpl(fpga_profile='cordic')``. The documentation
page “Building the FPGA firmware” and the file ``pyrpl/fpga/README.md``
give the details.

Unit tests (optional)
~~~~~~~~~~~~~~~~~~~~~

In order to make sure that any recent changes do not affect prior
functionality, a large number of automated tests have been implemented,
in the folder ``pyrpl/test``. The continuous integration runs them for
every push to the GitHub repository: the tests that need no RedPitaya on
every supported python version, and the hardware tests on a RedPitaya,
for every FPGA profile. It is also useful to run these tests on your
local machine in case you modified the code. From the root of the
repository, type

``pytest pyrpl/test``

Without a RedPitaya, this runs the tests that need no hardware, and the
hardware tests that also pass on the simulated RedPitaya. To run all the
tests on your RedPitaya, set its hostname first:

``set REDPITAYA_HOSTNAME=rp-xxxxxx.local`` (in windows) or

``export REDPITAYA_HOSTNAME=rp-xxxxxx.local`` (in linux)

``pytest pyrpl/test``

Use ``pytest pyrpl/test -m hardware`` to run only the hardware tests.
The variable ``REDPITAYA_FPGA_PROFILE`` selects the FPGA profile to test
(``default`` when unset).

After you have implemented additional features, you are encouraged to
add unit tests to consolidate the changes. If you immediately validate
your changes with unit tests, this will result in a huge productivity
improvement for you. You can find all test files in the folder
``pyrpl/test``, and the existing examples (notably ``test_example.py``)
should give you a good point to start. As long as you add a function
starting with ‘test\_’ in one of these files, your test should
automatically run along with the others. The documentation page
“Unittests” describes the rules that the hardware tests must follow.

Workflow to submit code changes (for developers)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The ``main`` branch of the `GitHub
repository <https://github.com/pyrpl-fpga/pyrpl>`__ is the stable
version. Changes to the code are submitted as pull requests to this
branch:

1. Fork the repository on GitHub and clone your fork.
2. Create a branch for your change, with a name related to the feature:
   ``git switch -c my-feature``.
3. Commit your changes, together with their tests (see above), and push
   the branch to your fork.
4. Open a pull request against ``main``, with a title and a description
   of the changes. The continuous integration runs the tests on it, and
   the maintainers review it before merging.

If ``main`` changes in the meantime, merge it into your branch
(``git fetch upstream`` then ``git merge upstream/main``) and resolve
the conflicts. Binary files such as the FPGA images cannot be merged: if
you changed the FPGA code, rebuild the images after the merge, so that
they correspond to the merged Verilog files.

4) First steps
--------------

If the installation went well, you should now be able to load the
package in python:

.. code:: ipython3

    from pyrpl import Pyrpl

Connecting to the RedPitaya
~~~~~~~~~~~~~~~~~~~~~~~~~~~

You should have a working SD card with the official RedPitaya OS in your
RedPitaya (follow the quick-start steps of the `RedPitaya
documentation <https://redpitaya.readthedocs.io/>`__). The RedPitaya
should be connected via ethernet to your computer or to your local
network. If you type its address in a browser, for example
``rp-xxxxxx.local`` where ``xxxxxx`` are the last 6 characters of its
MAC address, you should be able to start the different apps from the
manufacturer.

If this works, we can load the python interface of pyrpl by specifying
the RedPitaya’s hostname or ip address. If you leave the HOSTNAME blank,
a popup window will open up to let you choose among the various
RedPitayas connected to your local network.

.. code:: ipython3

    #define hostname
    HOSTNAME = ""

.. code:: ipython3

    from pyrpl import Pyrpl
    p = Pyrpl(config='',  # do not use a config file
              #config='tutorial',  # this would continuously save the current redpitaya state to a file "tutorial.yml"
              #fpga_profile='cordic',  # this would load another FPGA profile than 'default'
              hostname=HOSTNAME)

When it starts, PyRPL connects to your RedPitaya via SSH, loads the FPGA
design, then installs and starts a small server application on the
RedPitaya. Once your python session has connected to that server, all
things are in place to get started. If something goes wrong, the log
messages tell you which step failed.

Basic communication with your RedPitaya
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

.. code:: ipython3

    #check the value of input1
    print(p.rp.scope.voltage_in1)

With the last command, you have successfully retrieved a value from an
FPGA register. This operation takes a few hundred µs over a local
ethernet connection. So there is enough time to repeat the reading n
times.

.. code:: ipython3

    #see how the adc reading fluctuates over time
    import time
    from matplotlib import pyplot as plt
    times, data = [], []
    t0 = time.time()
    n = 3000
    for i in range(n):
        times.append(time.time() - t0)
        data.append(p.rp.scope.voltage_in1)
    print("Rough time to read one FPGA register: ", (time.time()-t0)/n*1e6, "µs")
    %matplotlib inline
    f, axarr = plt.subplots(1, 2, sharey=True)
    axarr[0].plot(times, data, "+");
    axarr[0].set_title("ADC voltage vs time");
    axarr[1].hist(data, bins=10, density=True, orientation="horizontal");
    axarr[1].set_title("ADC voltage histogram");

You see that the input values are not exactly zero. This is normal with
all RedPitayas as some offsets are hard to keep zero when the
environment changes (temperature etc.). So we will have to compensate
for the offsets with our software. Another thing is that you see quite a
bit of scatter between the points - almost as much that you do not see
that the datapoints are quantized. The conclusion here is that the input
noise is typically not totally negligible. Therefore we will need to use
every trick at hand to get optimal noise performance.

After reading from the RedPitaya, let’s now try to write to the register
controlling the first 8 yellow LED’s on the board. The number written to
the LED register is displayed on the LED array in binary representation.
You should see some fast flashing of the yellow leds for a few seconds
when you execute the next block.

.. code:: ipython3

    #blink some leds for 5 seconds
    from time import sleep
    for i in range(1025):
        p.rp.hk.led=i
        sleep(0.005)

.. code:: ipython3

    # now feel free to play around a little to get familiar with binary representation by looking at the leds.
    from time import sleep
    p.rp.hk.led = 0b00000001
    for i in range(10):
        p.rp.hk.led = ~p.rp.hk.led>>1
        sleep(0.2)

.. code:: ipython3

    import random
    for i in range(100):
        p.rp.hk.led = random.randint(0,255)
        sleep(0.02)

5) RedPitaya modules
--------------------

Let’s now look a bit closer at the class RedPitaya. Besides managing the
communication with your board, it contains different modules that
represent the different sections of the FPGA. You already encountered
two of them in the example above: “hk” and “scope”. Here is the list of
modules of the ``default`` FPGA profile:

.. code:: ipython3

    r = p.rp #redpitaya object
    r.hk #"housekeeping" = LEDs and digital inputs/outputs
    r.ams #"analog mixed signals" = auxiliary ADCs and DACs.

    r.scope #oscilloscope interface
    r.sampler #reads the instantaneous value of any signal

    r.asg0 #"arbitrary signal generator" channel 1
    r.asg1 #"arbitrary signal generator" channel 2

    r.pid0 #first of three PID modules
    r.pid1
    r.pid2

    r.iq0 #first of three I+Q quadrature demodulation/modulation modules
    r.iq1
    r.iq2

    r.iir #"infinite impulse response" filter module that can realize complex transfer functions

    r.trig #trigger module, to timestamp events or trigger other modules
    r.pwm0 #slow analog outputs (pulse-width modulated) of the extension connector
    r.pwm1

The other FPGA profiles replace some of these modules: for example, the
``cordic`` profiles replace the IIR module by a CORDIC module
(``r.cordic``, which computes the amplitude and phase of a pair of
signals), the ``arithmetic`` profile by a module that computes
polynomials, products and ratios of two signals (``r.arithmetic``). The
FPGA profile that is loaded, and its features, are given by:

.. code:: ipython3

    print("FPGA profile:", r.fpga_profile.id)
    print("Capabilities:", sorted(r.fpga_profile.capabilities))

ASG and Scope module
~~~~~~~~~~~~~~~~~~~~

Arbitrary Signal Generator
^^^^^^^^^^^^^^^^^^^^^^^^^^

There are two Arbitrary Signal Generator modules: asg0 and asg1. For
these modules, any waveform composed of :math:`2^{14}` programmable
points is sent to the output with arbitrary frequency and start phase
upon a trigger event.

.. code:: ipython3

    asg = r.asg0 # make a shortcut
    print("Trigger sources:", asg.trigger_source_options)
    print("Output options: ", asg.output_direct_options)

Let’s set up the ASG to output a sawtooth signal of amplitude 0.8 V
(peak-to-peak 1.6 V) at 200 kHz on output 2:

.. code:: ipython3

    asg.output_direct = 'out2'
    asg.setup(waveform='halframp', frequency=200e3, amplitude=0.8, offset=0, trigger_source='immediately')

Oscilloscope
^^^^^^^^^^^^

The scope works similar to the ASG but in reverse: Two channels are
available. A table of :math:`2^{14}` datapoints for each channel is
filled with the time series of incoming data. Downloading a full trace
takes about 10 ms over standard ethernet. The rate at which the memory
is filled is the sampling rate (125 MHz) divided by the value of
‘decimation’. The property ‘average’ decides whether each datapoint is a
single sample or the average of all samples over the decimation
interval.

.. code:: ipython3

    s = p.rp.scope # shortcut
    # every multiple-choice setting <name> lists its options in <name>_options
    print("Available decimation factors:", s.decimation_options)
    print("Trigger sources:", s.trigger_source_options)
    print("Available inputs: ", s.input1_options)

Let’s have a look at a signal generated by asg1. Later we will use
convenience functions to reduce the amount of code necessary to set up
the scope:

.. code:: ipython3

    from pyrpl.async_utils import sleep

    #reload everything
    r = p.rp #redpitaya object
    asg = r.asg1
    s = r.scope

    # set the asg to 0 V so the scope has a chance to measure its "off-state" as well
    # (output_direct = "off" only disconnects the analog output: the scope and the pid
    # would still see the signal that the asg was generating before)
    asg.setup(waveform='dc', offset=0, output_direct='off', trigger_source='immediately')

    # setup scope
    s.input1 = 'asg1'

    # pass asg signal through pid0 with a simple integrator - just for fun (detailed explanations for pid will follow)
    r.pid0.input = 'asg1'
    r.pid0.ival = 0 # reset the integrator to zero
    r.pid0.i = 1000 # unity gain frequency of 1000 hz
    r.pid0.p = 1.0 # proportional gain of 1.0

    # show pid output on channel2
    s.input2 = 'pid0'

    # trig at zero volt crossing
    s.threshold = 0

    # positive/negative slope is detected by waiting for input to
    # sweept through hysteresis around the trigger threshold in
    # the right direction
    s.hysteresis = 0.01

    # trigger on the input signal positive slope
    s.trigger_source = 'ch1_positive_edge'

    # take data symetrically around the trigger event
    s.trigger_delay = 0

    # set decimation factor to 64 -> full scope trace is 8ns * 2^14 * decimation = 8.3 ms long
    s.decimation = 64

    # only 1 trace average
    s.trace_average = 1

    # setup the scope for an acquisition
    curve = s.single_async()
    sleep(0.001)
    print("\nBefore turning on asg:")
    print("Curve ready:", s.curve_ready()) # trigger should still be armed

    # turn on asg and leave enough time for the scope to record the data
    asg.setup(frequency=1e3, amplitude=0.3, offset=0, start_phase=90, waveform='halframp', trigger_source='immediately')
    sleep(0.010)

    # check that the trigger has been disarmed
    print("\nAfter turning on asg:")
    print("Curve ready:", s.curve_ready())
    print("Trigger event age [ms]:",8e-9*((s.current_timestamp&0xFFFFFFFFFFFFFFFF) - s.trigger_timestamp)*1000)

    # wait for the end of the acquisition: in a notebook, await the future
    # (in a python script, use pyrpl.async_utils.wait(curve) instead)
    curve = await curve

    # plot the data
    plt.plot(s.times*1e3, curve[0], s.times*1e3, curve[1]);
    plt.xlabel("Time [ms]");
    plt.ylabel("Voltage");

What do we see? The blue trace for channel 1 shows just the output
signal of the asg. The time=0 corresponds to the trigger event. One can
see that the trigger was not activated by the constant signal of 0 at
the beginning, since it did not cross the hysteresis interval. One can
also see a ‘bug’: After setting up the asg, it outputs the first value
of its data table until its waveform output is triggered. For the
halframp signal, as it is implemented in pyrpl, this is the maximally
negative value. However, we passed the argument start_phase=90 to the
asg.setup function, which shifts the first point by a quarter period.
Can you guess what happens when we set start_phase=180? You should try
it out!

In green, we see the same signal, filtered through the pid module. The
nonzero proportional gain leads to instant jumps along with the asg
signal. The integrator is responsible for the constant decrease rate at
the beginning, and the low-pass that smoothens the asg waveform a
little. One can also foresee that, if we are not paying attention, too
large an integrator gain will quickly saturate the outputs.

.. code:: ipython3

    # useful functions for scope diagnostics
    print("Curve ready:", s.curve_ready())
    print("Trigger source:",s.trigger_source)
    print("Trigger threshold [V]:",s.threshold)
    print("Averaging:",s.average)
    print("Trigger delay [s]:",s.trigger_delay)
    print("Trace duration [s]: ",s.duration)
    print("Trigger hysteresis [V]", s.hysteresis)
    print("Current scope time [cycles]:",hex(s.current_timestamp))
    print("Trigger time [cycles]:",hex(s.trigger_timestamp))
    print("Current voltage on channel 1 [V]:", r.scope.voltage_in1)
    print("First point in data buffer 1 [V]:", s.ch1_firstpoint)

PID module
~~~~~~~~~~

We have already seen some use of the pid module above. There are three
PID modules available in the ``default`` profile: pid0 to pid2 (the
``iir32`` profile has two).

.. code:: ipython3

    r.pid0.setup?

Proportional and integral gain
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

.. code:: ipython3

    #make shortcut
    pid = r.pid0

    #turn off by setting gains to zero
    pid.p,pid.i = 0,0
    print("P/I gain when turned off:", pid.i,pid.p)

.. code:: ipython3

    # small nonzero numbers set gain to minimum value - avoids rounding off to zero gain
    pid.p = 1e-100
    pid.i = 1e-100
    print("Minimum proportional gain: ", pid.p)
    print("Minimum integral unity-gain frequency [Hz]: ", pid.i)

.. code:: ipython3

    # saturation at maximum values
    pid.p = 1e100
    pid.i = 1e100
    print("Maximum proportional gain: ", pid.p)
    print("Maximum integral unity-gain frequency [Hz]: ", pid.i)

Control with the integral value register
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

.. code:: ipython3

    import numpy as np
    #make shortcut
    pid = r.pid0

    # set input to asg1
    pid.input = "asg1"

    # set asg to constant 0.1 Volts
    r.asg1.setup(waveform="dc", offset=0.1)

    # set scope ch1 to pid0
    r.scope.input1 = 'pid0'

    #turn off the gains for now
    pid.p, pid.i = 0, 0

    #set integral value to zero
    pid.ival = 0

    #prepare data recording
    from time import time
    times, ivals, outputs = [], [], []

    # turn on integrator to whatever negative gain
    pid.i = -10

    # set integral value above the maximum positive voltage
    pid.ival = 1.5

    #take 1000 points - jitter of the ethernet delay will add a noise here but we dont care
    for n in range(1000):
        times.append(time())
        ivals.append(pid.ival)
        outputs.append(r.scope.voltage_in1)

    #plot
    import matplotlib.pyplot as plt
    times = np.array(times)-min(times)
    plt.plot(times,ivals,times,outputs);
    plt.xlabel("Time [s]");
    plt.ylabel("Voltage");

Again, what do we see? We set up the pid module with a constant
(positive) input from the ASG. We then turned on the integrator (with
negative gain), which will inevitably lead to a slow drift of the output
towards negative voltages (blue trace). We had set the integral value
above the positive saturation voltage, such that it takes longer until
it reaches the negative saturation voltage. The output of the pid module
is bound to saturate at +- 1 Volts, which is clearly visible in the
green trace. The value of the integral is internally represented by a 32
bit number, so it can practically take arbitrarily large values compared
to the 14 bit output. You can set it within the range from +4 to -4V,
for example if you want to exloit the delay, or even if you want to
compensate it with proportional gain.

Input filters
^^^^^^^^^^^^^

In the ``legacy``, ``no_iir`` and ``pid_derivative`` FPGA profiles, the
pid module has one more feature: A bank of 4 input filters in series.
These filters can be either off (bandwidth=0), lowpass (bandwidth
positive) or highpass (bandwidth negative). The way these filters were
implemented demands that the filter bandwidths can only take values that
scale as the powers of 2. The other profiles have no input filters, to
make room for other modules: there, ``inputfilter`` stays an empty list,
whatever value you set. In ``no_iir`` and ``pid_derivative``, the filters add
8 ns to the delay of the pid, even when they are off.

.. code:: ipython3

    # off by default
    r.pid0.inputfilter

.. code:: ipython3

    # minimum cutoff frequency is 2 Hz, maximum 77 kHz (for now)
    r.pid0.inputfilter = [1, 1e10, -1, -1e10]
    print(r.pid0.inputfilter)

.. code:: ipython3

    # not setting a coefficient turns that filter off
    r.pid0.inputfilter = [0, 4, 8]
    print(r.pid0.inputfilter)

.. code:: ipython3

    # setting without list also works
    r.pid0.inputfilter = -2000
    print(r.pid0.inputfilter)

.. code:: ipython3

    # turn off again
    r.pid0.inputfilter = []
    print(r.pid0.inputfilter)

You should now go back to the Scope and ASG example above and play
around with the setting of these filters to convince yourself that they
do what they are supposed to.

Derivative gain and external sample-and-hold
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

In the ``pid_derivative`` and ``arithmetic`` FPGA profiles, the pid
module also has a derivative gain ``d``. ``d`` is the unity-gain
frequency of the derivative, in Hz. The derivative is band-limited by a
low-pass filter, whose cutoff frequency is ``derivative_filter_ratio``
times ``d``.

An input of the extension connector can freeze a pid module: with
``r.trig.pid0.source = 'P0'``, ``pid0`` runs while P0 is high, and holds its
state and output while it is low (``P0`` to ``P7`` and ``N0`` to ``N7`` can be
used, in every profile except ``legacy``). This makes a sample-and-hold, for
example to keep a lock while a laser is pulsed.

IQ module
~~~~~~~~~

Demodulation of a signal means convolving it with a sine and cosine at
the ‘carrier frequency’. The two resulting signals are usually low-pass
filtered and called ‘quadrature I’ and and ‘quadrature Q’. Based on this
simple idea, the IQ module of pyrpl can implement several
functionalities, depending on the particular setting of the various
registers. In most cases, the configuration can be completely carried
out through the setup function of the module.

.. figure:: IQmodule.png
   :alt: IQ module

   IQ module

Lock-in detection / PDH / synchronous detection

.. code:: ipython3

    #reload to make sure settings are default ones
    #from pyrpl import Pyrpl
    #r = Pyrpl(hostname=HOSTNAME, config='tutorial').rp

    #shortcut
    iq = r.iq0

    # modulation/demodulation frequency 25 MHz
    # two lowpass filters with 10 and 20 kHz bandwidth
    # input signal is analog input 1
    # input AC-coupled with cutoff frequency near 50 kHz
    # modulation amplitude 0.1 V
    # modulation goes to out1
    # output_signal is the demodulated quadrature 1
    # quadrature_1 is amplified by 10
    iq.setup(frequency=25e6, bandwidth=[10e3,20e3], gain=0.0,
             phase=0, acbandwidth=50000, amplitude=0.5,
             input='in1', output_direct='out1',
             output_signal='quadrature', quadrature_factor=10)

After this setup, the demodulated quadrature is available as the
output_signal of iq0, and can serve for example as the input of a PID
module to stabilize the frequency of a laser to a reference cavity. The
module was tested and is in daily use in our lab. Frequencies as low as
20 Hz and as high as 50 MHz have been used for this technique. The
``cordic_vco`` FPGA profile adds a voltage-controlled oscillator to the
IQ modules (``vco_input``, ``vco_range``, ``vco_on``): PyRPL uses it to
simulate a Fabry-Perot cavity on the FPGA, which tests the PDH lock of
the lockbox without optics.

Network analyzer
^^^^^^^^^^^^^^^^

When implementing complex functionality in the RedPitaya, the network
analyzer module is by far the most useful tool for diagnostics. The
network analyzer is able to probe the transfer function of any other
module or external device by exciting the device with a sine of variable
frequency and analyzing the resulting output from that device. This is
done by demodulating the device output (=network analyzer input) with
the same sine that was used for the excitation and a corresponding
cosine, lowpass-filtering, and averaging the two quadratures for a
well-defined number of cycles. From the two quadratures, one can extract
the magnitude and phase shift of the device’s transfer function at the
probed frequencies. The network analyzer uses the module iq2 for this,
so iq2 is not available for other tasks while it runs.

Let’s illustrate the behaviour. For this example, you should connect
output 1 to input 1 of your RedPitaya, such that we can compare the
analog transfer function to a reference. Make sure you put a 50 Ohm
terminator in parallel with input 1.

.. code:: ipython3

    # shortcut for na
    na = p.networkanalyzer

    #take transfer functions. first: internal loop (the na measures its own excitation 'networkanalyzer'), second: na -> out1 -> (your cable) -> in1 -> na
    na.setup(start_freq=1e3, stop_freq=62.5e6, points=1001, rbw=1000, amplitude=0.2, input='networkanalyzer', output_direct='off', acbandwidth=0, trace_average=1)
    internal = na.single()
    na.setup(start_freq=1e3, stop_freq=62.5e6, points=1001, rbw=1000, amplitude=0.2, input='in1', output_direct='out1', acbandwidth=0, trace_average=1)
    adc1 = na.single()
    f = na.data_x
    #plot
    from pyrpl.hardware_modules.iir.iir_theory import bodeplot
    bodeplot([(f, internal, "na -> na"), (f, adc1, "na -> out1 -> in1 -> na")], xlog=True)

If your cable is properly connected, you will see that both magnitudes
are near 0 dB over most of the frequency range. Near the Nyquist
frequency (62.5 MHz), one can see that the internal signal remains flat
while the analog signal is strongly attenuated, as it should be to avoid
aliasing. One can also see that the delay (phase lag) of the internal
signal is much less than the one through the analog signal path.

If you have executed the last example (PDH detection) in this python
session, iq0 should still send a modulation to out1, which is added to
the signal of the network analyzer, and sampled by input1. In this case,
you should see a little peak near the PDH modulation frequency, which
was 25 MHz in the example above.

Lorentzian bandpass filter
^^^^^^^^^^^^^^^^^^^^^^^^^^

The iq module can also be used as a bandpass filter with continuously
tunable phase. Let’s measure the transfer function of such a bandpass
with the network analyzer:

.. code:: ipython3

    # shortcut for na and bpf (bandpass filter)
    na = p.networkanalyzer
    bpf = r.iq1

    # setup bandpass
    bpf.setup(frequency = 2.5e6, # center frequency
              bandwidth = 125e3, # half width of the filter: quality factor 2.5e6 / (2 * 125e3) = 10
              acbandwidth = 10e5, # ac filter to remove pot. input offsets
              phase=0, # nominal phase at center frequency (propagation phase lags not accounted for)
              gain=2.0, # peak gain = +6 dB
              output_direct='off',
              output_signal='output_direct',
              input='networkanalyzer') # the filter input is the na excitation

    # take transfer function
    na.setup(start_freq=1e5, stop_freq=4e6, points=201, rbw=100,
             amplitude=0.2, input='iq1', output_direct='off', trace_average=1)
    tf1 = na.single()

    # add a phase advance of 82.3 degrees and measure transfer function
    bpf.phase = 82.3
    tf2 = na.single()
    f = na.data_x

    #plot
    from pyrpl.hardware_modules.iir.iir_theory import bodeplot
    bodeplot([(f, tf1, "phase = 0.0"), (f, tf2, "phase = %.1f"%bpf.phase)])

Frequency comparator module
^^^^^^^^^^^^^^^^^^^^^^^^^^^

To lock the frequency of a VCO (Voltage controlled oscillator) to a
frequency reference defined by the RedPitaya, the IQ module contains the
frequency comparator block. This is how you set it up. You have to feed
the output of this module through a PID block to send it to the analog
output. As you will see, if your feedback is not already enabled when
you turn on the module, its integrator will rapidly saturate (-1 is
the maximum value here, while a value of the order of 1e-3 indicates a
reasonable frequency lock).

.. code:: ipython3

    iq = r.iq0

    # turn off pfd module for settings
    iq.pfd_on = False

    # local oscillator frequency
    iq.frequency = 33.7e6

    # local oscillator phase
    iq.phase = 0
    iq.input = 'in1'
    iq.output_direct = 'off'
    iq.output_signal = 'pfd'

    print("Before turning on:")
    print("Frequency difference error integral", iq.pfd_integral)

    print("After turning on:")
    iq.pfd_on = True
    for i in range(10):
        print("Frequency difference error integral", iq.pfd_integral)

IIR module
~~~~~~~~~~

Sometimes it is interesting to realize even more complicated filters.
This is the case, for example, when a piezo resonance limits the maximum
gain of a feedback loop. For these situations, the IIR module can
implement filters with ‘Infinite Impulse Response’
(https://en.wikipedia.org/wiki/Infinite_impulse_response). It is the
your task to choose the filter to be implemented by specifying the
complex values of the poles and zeros of the filter. The IIR module is
available in the ``default`` FPGA profile (8 biquads with 24 bit
coefficients) and in the ``iir32`` and ``legacy`` profiles (14 biquads
with 32 bit coefficients). In the current version of pyrpl, the IIR
module can implement IIR filters with the following properties: -
strictly proper transfer function (number of poles > number of zeros) -
poles (zeros) either real or complex-conjugate pairs - no three or more
identical real poles (zeros) - no two or more identical pairs of complex
conjugate poles (zeros) - pole and zero frequencies should be larger
than :math:`\frac{f_{\mathrm{nyquist}}}{1000}` (but you can optimize the
nyquist frequency of your filter by tuning the ‘loops’ parameter) - the
DC-gain of the filter must be 1.0. Despite the FPGA implemention being
more flexible, we found this constraint rather practical. If you need
different behavior, pass the IIR signal through a PID module and use its
proportional gain. If you still need different behaviour, the file
iir.py is a good starting point. - total filter order <= 16 in the
``default`` profile (realizable with 8 parallel biquads), <= 28 in the
``iir32`` and ``legacy`` profiles (14 biquads) - a remaining bug limits
the dynamic range to about 30 dB before internal saturation interferes
with filter performance

Filters whose poles have a positive real part are unstable by design.
Zeros with positive real part lead to non-minimum phase lag.
Nevertheless, the IIR module will let you implement these filters.

In general the IIR module is still fragile in the sense that you should
verify the correct implementation of each filter you design. Usually you
can trust the simulated transfer function. It is nevertheless a good
idea to use the internal network analyzer module to actually measure the
IIR transfer function with an amplitude comparable to the signal you
expect to go through the filter, as to verify that no saturation of
internal filter signals limits its performance.

.. code:: ipython3

    #shortcut
    iir = r.iir

    #print docstring of the setup function
    print(iir.setup.__doc__)

.. code:: ipython3

    #prepare plot parameters
    import matplotlib
    matplotlib.rcParams['figure.figsize'] = (10, 6)

    #setup a complicated transfer function
    #each complex value stands for a pair of complex-conjugate zeros or poles
    zeros = [4e4j-300, 2e5j-1000, 2e6j-3000] # 6 zeros
    poles = [-1e6, 5e4j-300, 1e5j-3000, 1e6j-30000] # 7 poles
    iir.setup(zeros=zeros, poles=poles, loops=None)
    print("Filter sampling frequency: ", 125./iir.loops,"MHz")

If you try changing a few coefficients, you will see that your design
filter is not always properly realized. The bottleneck here is the
conversion from the analytical expression (poles and zeros) to the
filter coefficients, not the FPGA performance. This conversion is (among
other things) limited by floating point precision. We hope to provide a
more robust algorithm in future versions. If you can obtain filter
coefficients by another, preferrably analytical method, this might lead
to better results than our generic algorithm.

Let’s check if the filter is really working as it is supposed:

.. code:: ipython3

    # first thing to check if the filter is not ok
    print("IIR overflows before:", iir.overflow)

    # measure tf of iir filter
    p.rp.iir.input = 'networkanalyzer'
    p.networkanalyzer.setup(start_freq=1e4, stop_freq=3e6, points=301, rbw=100, trace_average=1,
                            amplitude=0.1, input='iir', output_direct='off', logscale=True)
    tf = p.networkanalyzer.single()
    f = p.networkanalyzer.data_x

    # first thing to check if the filter is not ok
    print("IIR overflows after:", iir.overflow)

    #plot with design data
    import matplotlib
    matplotlib.rcParams['figure.figsize'] = (10, 6)
    from pyrpl.hardware_modules.iir.iir_theory import bodeplot
    bodeplot([(f, iir.transfer_function(f), "designed system")] + [(f, tf, "measured system")], xlog=True)

Compare the measured transfer function with the designed one. With the
current standard design software, it takes some ‘practice’ to design
transfer functions which are properly implemented by the code: the
filter may have trouble to realize large dynamic ranges, and some poles
may suffer from internal saturation. The overflow register printed above
the plot tells you whether the network analyzer scan caused an internal
overflow in the filter. These are signs that different parameters should
be tried. The coefficients themselves must fit the fixed-point format of
the FPGA: ``iir.setup`` raises an error for a design whose coefficients
are out of range, for example a transfer function that is not strictly
proper.

A straightforward way to improve filter performance is to adjust the
DC-gain and compensate it later with the gain of a subsequent PID
module. See for yourself what the parameter gain=0.1 (instead of the
default value gain=1.0) does here:

.. code:: ipython3

    # rescale the filter by 10fold reduction of DC gain
    iir.setup(zeros=zeros, poles=poles, gain=0.1, loops=None)

    # first thing to check if the filter is not ok
    print("IIR overflows before:", iir.overflow)

    # measure tf of iir filter
    p.rp.iir.input = 'networkanalyzer'
    p.networkanalyzer.setup(start_freq=1e4, stop_freq=3e6, points=301, rbw=100, trace_average=1,
                            amplitude=0.1, input='iir', output_direct='off', logscale=True)
    tf = p.networkanalyzer.single()
    f = p.networkanalyzer.data_x
    # first thing to check if the filter is not ok
    print("IIR overflows after:", iir.overflow)

    #plot with design data
    plt.rcParams['figure.figsize'] = (10, 6)
    from pyrpl.hardware_modules.iir.iir_theory import bodeplot
    bodeplot([(f, p.rp.iir.transfer_function(f), "design")] + [(f, tf, "measured system")], xlog=True)

A lower gain avoids internal overflows, at the cost of increased noise
in other regions. Of course this noise can be reduced by increasing the
NA averaging time. But maybe it will be detrimental to your application?
After all, IIR filter design is far from trivial, but this tutorial
should have given you enough information to get started and maybe to
improve the way we have implemented the filter in pyrpl (e.g. by
implementing automated filter coefficient scaling).

If you plan to play more with the filter, these are the remaining
internal iir registers:

.. code:: ipython3

    iir = p.rp.iir

    # useful diagnostic functions
    print("IIR on:", iir.on)
    #print("IIR bypassed:", iir.shortcut)
    #print("IIR copydata:", iir.copydata)
    print("IIR loops:", iir.loops)
    print("IIR overflows:", iir.overflow)
    print("\nCoefficients (6 per biquad):")
    print(iir.coefficients)

    # set the unity transfer function to the filter
    iir._setup_unity()

6) The Pyrpl class
------------------

The RedPitayas in our lab are mostly used to stabilize one item or
another in quantum optics experiments. To do so, the experimenter
usually does not want to bother with the detailed implementation on the
RedPitaya while trying to understand the physics going on in her/his
experiment. For this situation, we have developed the Pyrpl class, which
adds high-level software modules to the hardware modules of the
RedPitaya: the network analyzer used above, a spectrum analyzer, and the
lockbox, which sweeps, calibrates and locks a system such as a cavity or
an interferometer.

To see what the lockbox does for you, let’s first lock a system by hand
with a PID module.

First attempts at locking
~~~~~~~~~~~~~~~~~~~~~~~~~

Say you connect the error signal (transmission or reflection) of your
setup to input 1. Make sure that the peak-to-peak of the error signal
coincides with the maximum voltages the RedPitaya can handle (-1 to +1 V
if the jumpers are set to LV). This is important for getting optimal
noise performance. If your signal is too low, amplify it. If it is too
high, you should build a voltage divider with 2 resistors of the order
of a few kOhm (that way, the input impedance of the RedPitaya of 1 MOhm
does not interfere).

Next, connect output 1 to the standard actuator at your hand, e.g. a
piezo. Again, you should try to exploit the full -1 to +1 V output
range. If the voltage at the actuator must be kept below 0.5V for
example, you should make another voltage divider for this. Make sure
that you take the input impedance of your actuator into consideration
here. If you output needs to be amplified, it is best practice to put
the voltage divider after the amplifier as to also attenuate the noise
added by the amplifier. Hovever, when this poses a problem (limited
bandwidth because of capacity of the actuator), you have to put the
voltage divider before the amplifier. Also, this is the moment when you
should think about low-pass filtering the actuator voltage. Because of
DAC noise, analog low-pass filters are usually more effective than
digital ones. A 3dB bandwidth of the order of 100 Hz is a good starting
point for most piezos.

You often need two actuators to control your cavity. This is because the
output resolution of 14 bits can only realize 16384 different values.
This would mean that with a finesse of 15000, you would only be able to
set it to resonance or a linewidth away from it, but nothing in between.
To solve this, use a coarse actuator to cover at least one free spectral
range which brings you near the resonance, and a fine one whose range is
1000 or 10000 times smaller and who gives you lots of graduation around
the resonance. The coarse actuator should be strongly low-pass filtered
(typical bandwidth of 1Hz or even less), the fine actuator can have 100
Hz or even higher bandwidth. Do not get confused here: the unity-gain
frequency of your final lock can be 10- or even 100-fold above the 3dB
bandwidth of the analog filter at the output - it suffices to increase
the proportional gain of the RedPitaya Lockbox.

Once everything is connected, let’s grab a PID module, make a shortcut
to it and print the docstring of its setup function, which lists all its
settings:

.. code:: ipython3

    pid = p.rp.pid0
    print(pid.setup.__doc__)
    pid.ival # current integrator value [volts]

We need to inform our RedPitaya about which connections we want to make.
The cabling discussed above translates into:

.. code:: ipython3

    pid.input = 'in1'
    pid.output_direct = 'out1'

    #see other available options just for curiosity:
    print(pid.input_options)
    print(pid.output_direct_options)

Finally, we need to define a setpoint. Lets first measure the offset
when the laser is away from the resonance, and then measure or estimate
how much light gets through on resonance.

.. code:: ipython3

    # turn on the laser
    offresonant = p.rp.scope.voltage_in1 #volts at analog input 1 with the unlocked cavity

.. code:: ipython3

    # make a guess of what voltage you will measure at an optical resonance
    resonant = 0.5 #Volts at analog input 1

.. code:: ipython3

    # set the setpoint at relative reflection of 0.75 / rel. transmission of 0.25
    pid.setpoint = 0.75*offresonant + 0.25*resonant

Now lets start to approach the resonance. We need to figure out from
which side we are coming. The choice is made such that a simple
integrator will naturally drift into the resonance and stay there:

.. code:: ipython3

    pid.i = 0 # make sure gain is off
    pid.p = 0
    # errorsignal = adc1 - setpoint
    if resonant > offresonant: # when we are away from resonance, error is negative.
        slopesign = 1.0 # therefore, near resonance, the slope is positive as the error crosses zero.
    else:
        slopesign = -1.0
    gainsign = -slopesign # the gain must be the opposite to stabilize
    # the effectove gain will in any case slopesign*gainsign = -1.

    # Therefore we must start at the maximum positive voltage, so the negative effective gain leads to a decreasing output
    pid.ival = 1.0 # sets the integrator value = output voltage to maximum

    from pyrpl.async_utils import sleep
    sleep(1.0) # wait for the voltage to stabilize (adjust for a few times the lowpass filter bandwidth)

    # finally, turn on the integrator
    pid.i = gainsign * 0.1

.. code:: ipython3

    #no-test
    #with a bit of luck, this should work
    from time import time
    t0 = time()
    while True:
        relative_error = abs((p.rp.scope.voltage_in1-pid.setpoint)/(offresonant-resonant))
        if time()-t0 > 2: #diagnostics every 2 seconds
            print("relative error:",relative_error)
            t0 = time()
        if relative_error < 0.1:
            break
        sleep(0.01)
        if pid.ival <= -1:
            print("Resonance missed. Trying again slower..")
            pid.ival = 1.2 #overshoot a little
            pid.i /= 2
    print("Resonance approch successful")

Transfer function of a PID module
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Before closing the loop, it is good practice to check the transfer
function of the controller. The network analyzer can measure it directly
on the FPGA, by sending its excitation to the input of the PID module.
Let’s compare the measurement with the transfer function that PyRPL
expects.

The integrator also integrates a tiny DC offset of the excitation (about
60 µV), so it drifts during the measurement, all the more as the
integral gain is high and the measurement is long (for example through a
slow network connection). We therefore choose a moderate integral gain,
reset the integrator just before the measurement, and check afterwards
that it has not saturated:

.. code:: ipython3

    # pid0 will be our device under test: its input is the na excitation
    pid = p.rp.pid0
    pid.output_direct = 'off'
    pid.input = 'networkanalyzer'
    pid.setpoint = 0
    pid.p = 1.0
    pid.i = 100 # unity-gain frequency of the integrator [Hz]

    na = p.networkanalyzer
    na.setup(start_freq=200, stop_freq=1e6, points=101, rbw=100, amplitude=0.1, input='pid0',
             output_direct='off', acbandwidth=0, logscale=True, trace_average=1)

    # take the transfer function through pid0, this will take a few seconds...
    pid.ival = 0 # reset the integrator just before the measurement
    y = na.single()
    x = na.data_x

    # the measurement is valid only if the integrator has not saturated (the output is limited to +-1 V)
    print("Integrator value after the measurement [V]:", pid.ival)

    #plot
    from pyrpl.hardware_modules.iir.iir_theory import bodeplot
    bodeplot([(x, pid.transfer_function(x), "expected"), (x, y, "measured")], xlog=True)

The lockbox
~~~~~~~~~~~

The lockbox (``p.lockbox``) automates the steps above: it sweeps the
actuator, calibrates the error signals, then locks the system with a
sequence of stages, each with its own input, setpoint and gain. It
computes the PID gains from a model of the system, selected with
``classname``: for example ``FabryPerot``, ``HighFinesseFabryPerot``,
``Interferometer``, ``PdhInterferometer``, ``Linear``, ``Pll`` or ``VcoPll``.
Selecting a model replaces the lockbox object, so get it again from
``p.lockbox`` afterwards. Let’s set it up for a Fabry-Perot cavity whose
reflection is measured on input 1 and whose piezo is driven by output 1:

.. code:: ipython3

    p.lockbox.classname = "FabryPerot"  # model of the system
    lb = p.lockbox  # the new lockbox object

    lb.inputs.reflection.input_signal = "in1"
    lb.outputs.piezo.output_channel = "out1"
    print("Inputs:", lb.input_classes)
    print("Stages:", [(stage.input, stage.setpoint) for stage in lb.sequence])

The model has the default inputs ``transmission``, ``reflection`` and
``pdh``, and the output ``piezo``; each output takes a PID module only
when it is first used. With your cavity connected, sweep it, calibrate
the inputs and lock:

.. code:: ipython3

    #no-test
    lb.sweep()  # sweep the piezo, to look at the resonances with the scope
    lb.calibrate_all()  # measure the min, max, mean and rms of every input over a sweep
    lb.lock()  # run the sequence of stages (blocking)
    print("Locked:", lb.is_locked())
    lb.unlock()

The lockbox has a graphical interface, described in the GUI manual,
which is the most convenient way to set up the model, the sequence of
stages and the gains. Its settings are saved in the configuration file.

7) The Graphical User Interface
-------------------------------

Most of the modules described in section 5 can be controlled via a
graphical user interface. The graphical window can be displayed with the
following:

In a Jupyter notebook, PyRPL keeps its windows responsive by itself:
importing PyRPL starts the processing of the Qt events in the kernel (in
IPython in a terminal, it enables ``%gui qt``). Do not execute
``%gui qt`` in a notebook: with ipykernel 7 on Windows, the kernel can
then stop answering, for example when the cells are run one after the
other.

.. code:: ipython3

    #no-test
    from pyrpl import Pyrpl
    p = Pyrpl(hostname=HOSTNAME, config='tutorial')

The following window should open itself. Feel free to play with the
button and tabs to start and stop the scope acquisition…

.. figure:: gui.bmp
   :alt: PyRPL GUI

   PyRPL GUI

The window is composed of several tabs, each corresponding to a
particular module. Since they generate a graphical output, the scope,
network analyzer, and spectrum analyzer modules are very pleasant to use
in GUI mode. For instance, the scope tab can be used to display in
real-time the waveforms acquired by the redpitaya scope. Since the
refresh rate is quite good, the scope tab can be used to perform optical
alignements or to monitor transient signals as one would do it with a
standalone scope.

Asynchronous acquisitions
~~~~~~~~~~~~~~~~~~~~~~~~~

PyRPL runs its acquisitions in the background with the Qt event loop,
which is also the loop of the standard python module
```asyncio`` <https://docs.python.org/3/library/asyncio.html>`__. The
acquisition modules (scope, network analyzer, spectrum analyzer) have a
method ``single_async()`` that immediately returns a future, as in the
scope example above; in a coroutine, ``await`` it to get the result.
This way, several tasks can run in parallel, for example a slow software
feedback loop and a series of spectrum measurements. The notebook
`async_acquisition.ipynb <https://github.com/pyrpl-fpga/pyrpl/blob/main/docs/example-notebooks/async_acquisition.ipynb>`__
of the folder ``docs/example-notebooks`` shows such an example.
