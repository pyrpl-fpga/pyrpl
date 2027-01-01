GUI instruments manual
*************************

In this section, we show how to control the main modules of Pyrpl with the Graphical User Interface (GUI).


Video tutorial
================

Get started by watching the video tutorial below on locking a Michelson
interferometer with PyRPL. The video covers:

- how to set up the hardware for a typical Red Pitaya use case (interferometer locking)
- how to get started by :ref:`start_gui-label`
- how to use the :ref:`scope-widget-label` and Arbitrary Signal Generator GUI
- how to set up and configure the :ref:`lockbox-widget-label`
- how to measure a transfer function with the :ref:`na-widget-label`

`Watch the video tutorial on YouTube <https://www.youtube.com/watch?v=WnFkz1adhgs>`_.


.. _start_gui-label:

Starting the GUI
================

If you use the `Windows or Linux binaries <https://github.com/pyrpl-fpga/pyrpl/releases/latest>`_,
just launch the executable and the GUI should start. Passing the command-line
argument :code:`--help` to the executable shows a list of optional
command-line arguments.

If instead you have :ref:`a source code installation <installation_from_source>`,
then you can either launch PyRPL from a terminal with

.. code-block:: bash

    python -m pyrpl example_filename


or execute the following code block in Python:

.. code-block:: python

    # import pyrpl library
    import pyrpl

    # create a Pyrpl object and store the configuration in a file 'example_filename.yml'
    # by default, the parameter 'gui' is set to True
    p = pyrpl.Pyrpl(config='example_filename')


If you are using the file 'example_filename.yml' for the first time, a screen will pop-up
asking you to choose among the different RedPitayas connected to your local network. After that, 
the main Pyrpl widget should appear:

.. image:: pyrpl_widget.jpg
   :width: 60 %
   :alt: The main pyrpl widget
   :align: center

The main pyrpl widget is initially empty, however, you can use the "modules" menu to populate it 
with module widgets. The module widgets can be closed or reopened at any time, docked/undocked 
from the main module window by drag-and-drop on their sidebar, and their position on screen will be
saved in the config file for the next startup.

We explain the operation of the most useful module widgets in the following sections.


.. _typical-widget-label:

A typical module widget: PID module
====================================

The image below shows a typical module widget, here for the PID modules.

.. image:: pid_widget.jpg
   :width: 100 %
   :alt: A typical module widget
   :align: center

.. automodule:: pyrpl.widgets.module_widgets.base_module_widget


.. _acquisition-widget-label:

Acquisition Module Widgets
=============================

.. automodule:: pyrpl.widgets.module_widgets.acquisition_module_widget


.. _scope-widget-label:

Scope Widget
---------------

The scope widget is represented in the image below.

.. image:: scope_widget.jpg
   :width: 100 %
   :alt: scope module widget
   :align: center

.. automodule:: pyrpl.widgets.module_widgets.scope_widget


.. _na-widget-label:

Network Analyzer Widget
--------------------------

The network analyzer widget is represented in the image below.

.. image:: network_analyzer_widget.jpg
   :width: 100 %
   :alt: scope module widget
   :align: center

.. automodule:: pyrpl.widgets.module_widgets.na_widget


.. _specan-widget-label:

Spectrum Analyzer Widget
---------------------------

The spectrum analyzer widget is represented in the image below.

.. image:: spectrum_analyzer_widget.jpg
   :width: 100 %
   :alt: scope module widget
   :align: center

.. automodule:: pyrpl.widgets.module_widgets.spec_an_widget

.. warning:: Because the spectrum analyzer uses the data sampled by the scope to perform measurements,
             it is not possible to use both instruments simultaneously. When the spectrum-analyzer is running,
             the scope-widget appears greyed-out to show that it is not available.



.. _iq-widget-label:

Iq Widget
===================

The iq widget is represented in the image below. The "Schematic" button shows or hides the signal path of the
IQ modules: each block is in the column of the settings that it depends on.

.. image:: iq_widget.png
   :width: 100%
   :alt: iq module widget with its schematic
   :align: center

.. automodule:: pyrpl.widgets.module_widgets.iq_widget


.. _trig-widget-label:

Trigger Widget
===================

The trigger widget sets up the threshold trigger and starts and stops the PIDs,
the IQs, the ASGs and the scope, on this trigger or on others such as an expansion
pin.

.. image:: trigger_widget.png
   :width: 100 %
   :alt: trigger module widget
   :align: center

.. automodule:: pyrpl.widgets.module_widgets.trig_widget

The widgets of the IQs and PIDs show the state of their trigger, for example
``waiting for P0``, unless they run all the time.


.. _lockbox-widget-label:

Lockbox Widget
===================

The lockbox widget is represented in the image below.

.. image:: lockbox_widget.jpg
   :width: 100 %
   :alt: lockbox module widget
   :align: center

.. automodule:: pyrpl.widgets.module_widgets.lockbox_widget


.. _signal-plotter-widget-label:

Signal Plotter Widget
=====================

The signal plotter records DSP signals over long periods, from 100 µs to
hours per point, through the read-only SCPI server. Its settings are at the
top of the widget, the list of signals to plot on the left and the plot of
the selected signals over time on the right. It is described in
:doc:`user_guide/scpi_server`.


.. _curve-viewer-widget-label:

Curve Viewer Widget
===================

The curve viewer shows the list of the saved curves on the left, the plot of
the selected curve (and of the ticked ones) in the middle, and the name,
comment and parameters of the selected curve on the right. The panes can be
resized by dragging their borders.

.. automodule:: pyrpl.software_modules.curve_viewer


.. _profile-widgets-label:

Widgets of the FPGA profiles
============================

Some FPGA profiles add modules, whose widgets appear in the "modules" menu
when the profile is loaded (see :doc:`user_guide/fpga_profiles`):

* **CORDIC** (``cordic`` and ``cordic_vco`` profiles): ``input_pair`` selects
  either two independent DSP signals, ``input`` (I) and ``input_q`` (Q), or the
  filtered quadratures of an IQ module. The output is the phase
  ``atan2(Q, I)`` in turns, and can be routed to an analog output with
  ``output_direct``.
* **Arithmetic** (``arithmetic`` profile): ``operation`` selects the
  polynomial ``a*input^p + b*input_b^q``, the product ``a*input*input_b`` or
  the ratio ``a*input/input_b`` of its two inputs. ``input_delay_a`` and
  ``input_delay_b`` delay the inputs by up to 7 cycles, ``denominator_min``
  is the smallest denominator accepted by the ratio.

The other widgets follow the profile too: the IQ widget shows the VCO
settings in the ``cordic_vco`` profile, and the PID widget the derivative
settings (``d``, ``derivative_filter_ratio``) in the ``pid_derivative`` and
``arithmetic`` profiles.
