@echo off
setlocal

set "VIVADO_VER=2024.2"
set "FPGA_DIR=%~dp0"
set "VIVADO_BIN=C:\Xilinx\Vivado\%VIVADO_VER%\bin"
set "SIM_DIR=%FPGA_DIR%build\pid_sim"
set "TCL_BATCH=%FPGA_DIR:\=/%sim/run_all.tcl"

if not exist "%VIVADO_BIN%\xvlog.bat" (
    echo Vivado %VIVADO_VER% was not found under C:\Xilinx\Vivado.
    exit /b 2
)

if not exist "%SIM_DIR%" mkdir "%SIM_DIR%"
pushd "%SIM_DIR%"

REM The PID of the no_iir profile is a separate file: both have the same tests.
for %%P in (rtl rtl_profiles\no_iir) do (
    call :run "%FPGA_DIR%%%P\red_pitaya_pid_block.v"
    if errorlevel 1 goto :failed
)

popd
echo PID RTL simulation passed.
exit /b 0

:failed
set "SIM_EXIT=%ERRORLEVEL%"
popd
echo PID RTL simulation failed with exit code %SIM_EXIT%.
exit /b %SIM_EXIT%

:run
echo Testing %~1
call "%VIVADO_BIN%\xvlog.bat" "%~1" "%FPGA_DIR%rtl\red_pitaya_filter_block.v" "%FPGA_DIR%rtl\red_pitaya_lpf_block.v"
if errorlevel 1 exit /b 1
call "%VIVADO_BIN%\xvlog.bat" --sv "%FPGA_DIR%sim\red_pitaya_pid_tb.sv"
if errorlevel 1 exit /b 1
call "%VIVADO_BIN%\xelab.bat" red_pitaya_pid_tb -s pid_tb --timescale 1ns/1ps
if errorlevel 1 exit /b 1
call "%VIVADO_BIN%\xsim.bat" pid_tb -tclbatch "%TCL_BATCH%"
if errorlevel 1 exit /b 1
findstr /C:"PID_TEST_PASS" xsim.log >nul
if errorlevel 1 (
    echo XSim did not report PID_TEST_PASS. See %SIM_DIR%\xsim.log
    exit /b 1
)
exit /b 0
