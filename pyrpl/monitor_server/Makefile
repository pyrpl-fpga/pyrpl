.PHONY: all clean
SHELL:=/bin/bash
# Script that puts the ARM hard-float cross compiler arm-linux-gnueabihf-gcc on
# the PATH: Vitis 2024.2, the toolchain of make_monitor_server.bat. To use a
# compiler that is already on the PATH: make VIVADO_PATH=/dev/null
VIVADO_PATH ?= /opt/Xilinx/Vitis/2024.2/settings64.sh
SOURCE_FILE=monitor_server.c

all: monitor_server_0.95

# legacy soft-float build for OS 0.92: needs the arm-xilinx-linux-gnueabi
# toolchain of the old Xilinx SDK (not in Vitis 2024.2), so it is not part of all
LEGACY_VIVADO_PATH ?= /opt/Xilinx/Vivado/2015.4/settings64.sh
monitor_server: $(SOURCE_FILE)
	source $(LEGACY_VIVADO_PATH) && arm-xilinx-linux-gnueabi-gcc -o monitor_server $(SOURCE_FILE)

# static hard-float build: runs on every OS version, whatever its glibc
# (on Windows use make_monitor_server.bat)
monitor_server_0.95: $(SOURCE_FILE)
	source $(VIVADO_PATH) && arm-linux-gnueabihf-gcc -std=gnu99 -O2 -Wall -Wextra -static -o monitor_server_0.95 $(SOURCE_FILE)

clean: 
	rm -f monitor_server_*
