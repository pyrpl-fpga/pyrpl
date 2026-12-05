.. _building_fpga:

Building the FPGA firmware
****************************

PyRPL comes with a compiled image of every FPGA profile, in
``pyrpl/fpga/bitstreams``. You only need to compile the FPGA code to change
it. The profiles are described in :doc:`../user_guide/fpga_profiles`, the
details of the build in ``pyrpl/fpga/README.md``.


Compiling the FPGA code
=========================

- Install Vivado 2024.2 from the `AMD website
  <https://www.xilinx.com/support/download/index.html/content/xilinx/en/downloadNav/vivado-design-tools/archive.html>`_.
  The free Standard edition supports the Zynq-7010 of the Red Pitaya
  (``xc7z010clg400-1``) without a license.
- Navigate into :code:`your_pyrpl_root_directory/pyrpl/fpga` and build a
  profile. On Windows::

      make_bin.bat cordic

  Without an argument, ``make_bin.bat`` builds the ``default`` profile. On
  Linux, run Vivado with the profile name and the output directory::

      vivado -nolog -nojournal -mode batch -source red_pitaya_vivado.tcl -tclargs cordic build/cordic

- The compilation takes between 10 and 30 minutes, depending on your
  computer. The results are written to ``build/<profile>``; a build never
  overwrites the tested images in ``bitstreams``. Check the timing report:
  all timing constraints must be met.


Using the new image
===================

Stage the new image, so that PyRPL can load it with
``Pyrpl(fpga_profile=...)``::

    python publish_fpga_profile.py cordic

This copies the image and its device-tree overlay to
``bitstreams/<profile>``, with their checksums and the profile manifest. Use
``--force`` only to replace an image already staged on purpose. Run the
hardware tests on the new image (see :doc:`unittests`) before committing it.
