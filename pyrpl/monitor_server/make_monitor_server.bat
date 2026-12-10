@echo off
setlocal

REM Builds monitor_server_0.95 for the Red Pitaya (ARM, hard float).
REM The binary is linked statically so it does not depend on the glibc of the
REM Red Pitaya OS version. The legacy soft-float monitor_server (OS 0.92) is
REM not rebuilt: it needs the old arm-xilinx-linux-gnueabi toolchain.

set "VITIS_VER=2024.2"
set "CC=c:\Xilinx\Vitis\%VITIS_VER%\gnu\aarch32\nt\gcc-arm-linux-gnueabi\bin\arm-linux-gnueabihf-gcc.exe"
set "SRC_DIR=%~dp0"

if not exist "%CC%" (
    echo ARM cross compiler not found at %CC%
    exit /b 1
)

"%CC%" -std=gnu99 -O2 -Wall -Wextra -static -o "%SRC_DIR%monitor_server_0.95" "%SRC_DIR%monitor_server.c"
if errorlevel 1 (
    echo Compilation of monitor_server failed.
    exit /b 1
)
echo Compilation finished: %SRC_DIR%monitor_server_0.95
endlocal
