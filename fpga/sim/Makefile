# Simulate the Nexys A7 top level (fpga/nexys_a7_top.sv) with the UART host
# bridge and the FPGA SRAM, under Icarus: make -C fpga/sim
# SIM skips the MMCM (the testbench clocks the design at 60 MHz directly).

SIM ?= icarus
TOPLEVEL_LANG ?= verilog
ROOT := $(abspath $(CURDIR)/../..)

VERILOG_SOURCES  = $(sort $(wildcard $(ROOT)/src/*.sv))
VERILOG_SOURCES += $(ROOT)/fpga/sram_fpga.v $(ROOT)/fpga/uart_host_bridge.sv $(ROOT)/fpga/nexys_a7_top.sv
COMPILE_ARGS    += -DSIM -g2012
TOPLEVEL         = nexys_a7_top
COCOTB_TEST_MODULES ?= test_fpga

include $(shell cocotb-config --makefiles)/Makefile.sim
