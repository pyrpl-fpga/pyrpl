@echo off
setlocal

set "VIVADO_VER=2024.2"
set "FPGA_DIR=%~dp0"
set "VIVADO_BIN=C:\Xilinx\Vivado\%VIVADO_VER%\bin"
set "SIM_DIR=%FPGA_DIR%build\cordic_sim"
set "TCL_BATCH=%FPGA_DIR:\=/%sim/run_all.tcl"

if not exist "%VIVADO_BIN%\xvlog.bat" (
    echo Vivado %VIVADO_VER% was not found under C:\Xilinx\Vivado.
    exit /b 2
)

if not exist "%SIM_DIR%" mkdir "%SIM_DIR%"
pushd "%SIM_DIR%"

call "%VIVADO_BIN%\xvlog.bat" --sv "%FPGA_DIR%rtl\red_pitaya_cordic_block.v" "%FPGA_DIR%sim\red_pitaya_cordic_block_tb.sv" "%FPGA_DIR%rtl\red_pitaya_iq_cordic_block.v" "%FPGA_DIR%sim\red_pitaya_iq_cordic_block_tb.sv"
if errorlevel 1 goto :failed

rem standalone CORDIC
call "%VIVADO_BIN%\xelab.bat" red_pitaya_cordic_block_tb -s cordic_block_tb
if errorlevel 1 goto :failed

call "%VIVADO_BIN%\xsim.bat" cordic_block_tb -tclbatch "%TCL_BATCH%" -log cordic_block_tb.log
if errorlevel 1 goto :failed
findstr /C:"CORDIC_TEST_PASS" cordic_block_tb.log >nul
if errorlevel 1 (
    echo XSim did not report CORDIC_TEST_PASS. See %SIM_DIR%\cordic_block_tb.log
    goto :failed
)

rem CORDIC of IQ0 and IQ1
call "%VIVADO_BIN%\xelab.bat" red_pitaya_iq_cordic_block_tb -s iq_cordic_block_tb
if errorlevel 1 goto :failed

call "%VIVADO_BIN%\xsim.bat" iq_cordic_block_tb -tclbatch "%TCL_BATCH%" -log iq_cordic_block_tb.log
if errorlevel 1 goto :failed
findstr /C:"IQ_CORDIC_TEST_PASS" iq_cordic_block_tb.log >nul
if errorlevel 1 (
    echo XSim did not report IQ_CORDIC_TEST_PASS. See %SIM_DIR%\iq_cordic_block_tb.log
    goto :failed
)

popd
echo CORDIC RTL simulations passed.
exit /b 0

:failed
set "SIM_EXIT=%ERRORLEVEL%"
popd
echo CORDIC RTL simulation failed with exit code %SIM_EXIT%.
exit /b %SIM_EXIT%
