# Makefile
# See https://docs.cocotb.org/en/stable/quickstart.html for more info

# defaults
SIM ?= icarus
# Prefer the system Icarus. OSS CAD Suite's vvp is a wrapper that sets
# PYTHONHOME to the suite's own Python, so cocotb running under any other
# Python fails with "Failed to import encodings module". Override with
# make ICARUS_BIN_DIR=/path/to/bin
ifneq ($(wildcard /usr/bin/vvp),)
ICARUS_BIN_DIR ?= /usr/bin
endif
FST ?= -fst # Use more efficient FST format
TOPLEVEL_LANG ?= verilog
SRC_DIR = $(CURDIR)/../src
PROJECT_SOURCES = tt_um_supreetgulavani_reflex.sv \
                  reflex_core.sv \
                  reflex_host.sv \
                  reflex_seq.sv \
                  reflex_rules.sv \
                  reflex_io.sv \
                  reflex_timer.sv \
                  reflex_data.sv \
                  reflex_mem.sv \
                  reflex_lane.sv \
                  reflex_frame.sv \
                  reflex_art.sv \
                  sram_bb.v

# IHP's behavioural model of the SRAM macro (RTL and gate-level simulation).
# SIM also skips the macro's black-box declaration in src/sram_bb.v.
SRAM_MODEL = $(CURDIR)/sram_model/RM_IHPSG13_1P_256x64_c2_bm_bist.v \
             $(CURDIR)/sram_model/RM_IHPSG13_1P_core_behavioral_bm_bist.v
COMPILE_ARGS += -DSIM -DFUNCTIONAL

ifneq ($(GATES),yes)

# RTL simulation, with the SRAM macro model by default.
# MEM=behav uses the behavioural flop memory in src/reflex_mem.sv instead
# (faster, same read/write behaviour).
VERILOG_SOURCES += $(addprefix $(SRC_DIR)/,$(PROJECT_SOURCES))
ifeq ($(MEM),behav)
SIM_BUILD				= sim_build/rtl_behav
COMPILE_ARGS    += -DREFLEX_BEHAV_MEM
else
SIM_BUILD				= sim_build/rtl
VERILOG_SOURCES += $(SRAM_MODEL)
endif

else

# Gate level simulation:
SIM_BUILD				= sim_build/gl
COMPILE_ARGS    += -DGL_TEST
# Cell models for the PDK in $(PDK) (ihp-sg13cmos5l or ihp-sg13g2), e.g. sg13cmos5l_stdcell.v
PDK ?= ihp-sg13cmos5l
PDK_CELL_PREFIX = $(patsubst ihp-%,%,$(PDK))
PDK_LIBS_REF = $(PDK_ROOT)/$(PDK)/libs.ref
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_io/verilog/$(PDK_CELL_PREFIX)_io.v
# Newer PDK versions ship the UDP (user-defined primitive) models in a separate file
VERILOG_SOURCES += $(wildcard $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_udp.v)
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_stdcell.v
VERILOG_SOURCES += $(SRAM_MODEL)

# this gets copied in by the GDS action workflow
VERILOG_SOURCES += $(CURDIR)/gate_level_netlist.v
# the netlist keeps the chip art's instance; it is an empty module
VERILOG_SOURCES += $(SRC_DIR)/reflex_art.sv

# On the netlist every cell is simulated, so the full list below takes over
# 4 hours. The gate-level run leaves out the slowest protocol programs
# (ir_nec, eth, wiegand, ps2, modbus, lin, midi): they check timing in the
# programs, which the RTL run covers, and every block they use is still
# exercised here. Run them on the netlist with COCOTB_TEST_MODULES=...
COCOTB_TEST_MODULES ?= test_core,test_reconf,test_uart,test_spi,test_stream,test_lane,test_frame,test_link,test_pass,test_jtag,test_swd,test_can,test_usb,test_i2c,test_onewire,test_pulsewire,test_hdlc,test_ws2812,test_dmx512,test_bmc_node,test_random

endif

# Allow sharing configuration between design and testbench via `include`:
COMPILE_ARGS 		+= -I$(SRC_DIR)

# Include the testbench sources:
VERILOG_SOURCES += $(CURDIR)/tb.v
TOPLEVEL = tb

# List test modules to run, separated by commas and without the .py suffix.
# Override on the command line to run a subset: make COCOTB_TEST_MODULES=test_uart
COCOTB_TEST_MODULES ?= test_core,test_reconf,test_uart,test_spi,test_stream,test_lane,test_frame,test_link,test_pass,test_jtag,test_swd,test_ps2,test_can,test_usb,test_eth,test_i2c,test_onewire,test_pulsewire,test_hdlc,test_ws2812,test_dmx512,test_lin,test_ir_nec,test_wiegand,test_modbus,test_midi,test_bmc_node,test_random

# include cocotb's make rules to take care of the simulator setup
include $(shell cocotb-config --makefiles)/Makefile.sim
