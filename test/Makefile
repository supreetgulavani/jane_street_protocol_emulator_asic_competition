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
                  reflex_mem.sv

ifneq ($(GATES),yes)

# RTL simulation:
SIM_BUILD				= sim_build/rtl
VERILOG_SOURCES += $(addprefix $(SRC_DIR)/,$(PROJECT_SOURCES))

# SRAM=ihp runs the RTL with the real IHP SRAM macro model instead of the
# behavioural memory (needs PDK_ROOT).
ifeq ($(SRAM),ihp)
SIM_BUILD				= sim_build/rtl_sram
PDK ?= ihp-sg13cmos5l
COMPILE_ARGS    += -DREFLEX_USE_IHP_SRAM -DFUNCTIONAL
SRAM_V_DIR ?= $(PDK_ROOT)/$(PDK)/libs.ref/sg13cmos5l_sram/verilog
VERILOG_SOURCES += $(SRAM_V_DIR)/RM_IHPSG13_1P_256x64_c2_bm_bist.v
VERILOG_SOURCES += $(SRAM_V_DIR)/RM_IHPSG13_1P_core_behavioral_bm_bist.v
endif

else

# Gate level simulation:
SIM_BUILD				= sim_build/gl
COMPILE_ARGS    += -DGL_TEST
COMPILE_ARGS    += -DFUNCTIONAL
COMPILE_ARGS    += -DSIM
# Cell models for the PDK in $(PDK) (ihp-sg13cmos5l or ihp-sg13g2), e.g. sg13cmos5l_stdcell.v
PDK ?= ihp-sg13cmos5l
PDK_CELL_PREFIX = $(patsubst ihp-%,%,$(PDK))
PDK_LIBS_REF = $(PDK_ROOT)/$(PDK)/libs.ref
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_io/verilog/$(PDK_CELL_PREFIX)_io.v
# Newer PDK versions ship the UDP (user-defined primitive) models in a separate file
VERILOG_SOURCES += $(wildcard $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_udp.v)
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_stdcell.v
# SRAM macro model
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_sram/verilog/RM_IHPSG13_1P_256x64_c2_bm_bist.v
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_sram/verilog/RM_IHPSG13_1P_core_behavioral_bm_bist.v

# this gets copied in by the GDS action workflow
VERILOG_SOURCES += $(CURDIR)/gate_level_netlist.v

endif

# Allow sharing configuration between design and testbench via `include`:
COMPILE_ARGS 		+= -I$(SRC_DIR)

# Include the testbench sources:
VERILOG_SOURCES += $(CURDIR)/tb.v
TOPLEVEL = tb

# List test modules to run, separated by commas and without the .py suffix.
# Override on the command line to run a subset: make COCOTB_TEST_MODULES=test_uart
COCOTB_TEST_MODULES ?= test_core,test_uart,test_spi,test_i2c,test_onewire,test_pulsewire,test_random

# include cocotb's make rules to take care of the simulator setup
include $(shell cocotb-config --makefiles)/Makefile.sim
