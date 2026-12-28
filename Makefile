# REFLEX top-level Makefile
#
#   make lint      Verilator lint of the RTL
#   make sim       full RTL cocotb suite, in lockstep with the reference model
#   make smoke     plain-Verilog smoke test (Icarus only, no Python): host port,
#                  4-edge reaction, UART bytes out; a few seconds
#   make prog      compile every programs/*.rfx into build/
#   make compiler  pytest for the compiler and the reference model
#   make formal    SymbiYosys proofs: core latency, lane, frame buffer (sby + Yices)
#   make mutate    inject known bugs and check the proofs catch them
#                  (ONLY=M core, ONLY=L lane, ONLY=F frame buffer)
#   make sim-mutate  inject bugs into TIMER_SCALE and PIN_INV (outside the
#                  proofs) and check the cocotb tests catch them
#                  (ONLY=S timer scale, ONLY=P pin inversion)
#   make synth     Yosys synthesis check + cell counts
#   make gl        gate-level suite on test/gate_level_netlist.v (checks what it
#                  needs first; about 4 h locally, COCOTB_TEST_MODULES=... for a subset)
#   make coverage  code coverage: the RTL suite under Verilator (about 30 min);
#                  summary of src/, never-run lines in build/cov_annotated,
#                  plus functional coverage (build/fcov.json)
#   make fcov      functional coverage alone, on the Icarus RTL run
#   make sim-assert  the proofs' assertions checked during the RTL suite
#                  (Verilator --assert)
#   make random    constrained-random programs in lockstep with the model
#                  (SEEDS=40 CYCLES=20000 SEED=1000 by default; any can be set)
#   make sigrok    the protocol tests again, with the pins recorded and decoded
#                  by sigrok's own protocol decoders (needs sigrok-cli: apt
#                  install sigrok-cli, or SIGROK_CLI=/path/to/it); about 40 min
#   make verify    everything that checks the design, in order: lint, compiler
#                  and model tests, every program compiles, smoke, the RTL suite,
#                  formal, random; ends with a summary. Alias: make verification
#   make regress   the same as make verify (kept for older notes)
#   make harden    local Tiny Tapeout harden (needs tt-support-tools + Docker)

TOP      := tt_um_supreetgulavani_reflex
SRC      := $(wildcard src/*.sv) src/sram_bb.v
PROGRAMS := $(wildcard programs/*.rfx)
# cocotb and pytest live in the OSS CAD Suite's Python (tabbypy3) when it is on
# PATH; otherwise python3 (CI installs them there).
PY       ?= $(shell command -v tabbypy3 >/dev/null 2>&1 && echo tabbypy3 || echo python3)
SEEDS    ?= 40
CYCLES   ?= 20000
SEED     ?= 1000

.PHONY: lint sim smoke prog compiler formal mutate sim-mutate synth gl coverage fcov sim-assert random sigrok verify verification regress harden clean

lint:
	verilator --lint-only -Wall -Wno-DECLFILENAME --top-module $(TOP) $(SRC)

sim:
	$(MAKE) -C test clean
	$(MAKE) -C test
	cd test && $(PY) -m cocotb_tools.check_results results.xml

prog:
	cd compiler && $(PY) -m reflex_c build $(addprefix ../,$(PROGRAMS)) -o ../build

# Icarus from /usr/bin when present (as test/Makefile), else from PATH
IVERILOG ?= $(if $(wildcard /usr/bin/iverilog),/usr/bin/iverilog,iverilog)
VVP      ?= $(if $(wildcard /usr/bin/vvp),/usr/bin/vvp,vvp)
SMOKE_SRC := test/smoke/tb_smoke.v $(wildcard src/*.sv) src/sram_bb.v \
             test/sram_model/RM_IHPSG13_1P_256x64_c2_bm_bist.v \
             test/sram_model/RM_IHPSG13_1P_core_behavioral_bm_bist.v

smoke:
	@mkdir -p build && rm -f build/smoke.vvp
	@$(IVERILOG) -g2012 -DSIM -DFUNCTIONAL -Isrc -o build/smoke.vvp $(SMOKE_SRC) \
	    > build/smoke_compile.log 2>&1 || { cat build/smoke_compile.log; exit 1; }
	@grep -v "sorry: constant selects" build/smoke_compile.log || true
	$(VVP) -n build/smoke.vvp

compiler:
	cd compiler && $(PY) -m pytest -q test_c

formal:
	-cd formal && sby -f reflex_latency.sby prove reach
	-cd formal && sby -f reflex_lane.sby prove cover
	-cd formal && sby -f reflex_frame.sby prove cover
	cd formal && $(PY) summary.py

mutate:
	cd formal && $(PY) mutate.py $(ONLY)

sim-mutate:
	cd test && $(PY) sim_mutate.py $(ONLY)


synth:
	$(PY) scripts/synth.py

# Local gate-level run (CI runs the same through tt-gds-action/gl_test).
# Checks first what it needs: cocotb (the repo .venv), the netlist, the PDK
# and Icarus 13 or newer. With Icarus 12 the netlist outputs stay X from
# the first cycle, so an older Icarus falls back to OSS CAD Suite's, run
# through scripts/oss_icarus. PDK_ROOT defaults to the ciel install of
# ihp-sg13cmos5l under ~/.ciel when there is exactly one.
GL_PDKS     := $(wildcard $(HOME)/.ciel/ciel/ihp-sg13/versions/*/ihp-sg13cmos5l)
GL_PDK_ROOT := $(or $(PDK_ROOT),$(if $(filter 1,$(words $(GL_PDKS))),$(patsubst %/,%,$(dir $(GL_PDKS)))))
GL_ICARUS   := $(or $(ICARUS_BIN_DIR),$(if $(wildcard /usr/bin/vvp),/usr/bin))
OSS_CAD     ?= $(HOME)/oss-cad-suite

gl:
	@command -v cocotb-config >/dev/null 2>&1 || { echo "make gl: cocotb not found: source .venv/bin/activate"; exit 1; }
	@test -f test/gate_level_netlist.v || { echo "make gl: no test/gate_level_netlist.v. Copy the netlist of a CI harden:"; \
	  echo "  gh run download <gds run id> -n tt_submission -D /tmp/sub"; \
	  echo "  cp /tmp/sub/tt_submission/$(TOP).v test/gate_level_netlist.v"; exit 1; }
	@test -n "$(GL_PDK_ROOT)" -a -d "$(GL_PDK_ROOT)/ihp-sg13cmos5l" || { echo "make gl: set PDK_ROOT to the directory that holds ihp-sg13cmos5l"; exit 1; }
	@d="$(GL_ICARUS)"; v=""; [ -n "$$d" ] && v=$$("$$d"/iverilog -V 2>/dev/null | sed -n '1s/^Icarus Verilog version \([0-9]*\).*/\1/p'); \
	if [ "$${v:-0}" -lt 13 ]; then \
	  if [ -x "$(OSS_CAD)/libexec/vvp" ]; then \
	    echo "make gl: Icarus $${v:-not found} is older than 13 (X on the netlist), using OSS CAD Suite's"; \
	    d="$(CURDIR)/scripts/oss_icarus"; \
	  else echo "make gl: needs Icarus 13 or newer (12 leaves the netlist outputs X); set ICARUS_BIN_DIR"; exit 1; fi; \
	fi; \
	$(MAKE) -C test clean && \
	OSS_CAD_SUITE="$(OSS_CAD)" $(MAKE) -C test GATES=yes PDK_ROOT="$(GL_PDK_ROOT)" ICARUS_BIN_DIR="$$d"
	cd test && $(PY) -m cocotb_tools.check_results results.xml

# Code coverage: the RTL suite under Verilator (5.036 or newer, which cocotb
# needs; OSS CAD Suite's by default) with line, branch, expression and
# toggle coverage. Writes build/coverage.dat, an annotated copy of every
# source in build/cov_annotated (never-run lines marked %000000) and prints
# the src/ summary. The same run collects functional coverage from the
# reference model (test/fcov.py) into build/fcov.json and prints it.
VLT_DIR ?= $(OSS_CAD)/bin
coverage:
	@command -v cocotb-config >/dev/null 2>&1 || { echo "make coverage: cocotb not found: source .venv/bin/activate"; exit 1; }
	@test -x "$(VLT_DIR)/verilator" || { echo "make coverage: no Verilator in $(VLT_DIR); set VLT_DIR (5.036 or newer)"; exit 1; }
	@mkdir -p build && rm -f build/fcov.json
	cd test && COMPILE_ARGS="--coverage --timing -Wno-fatal" REFLEX_FCOV="$(CURDIR)/build/fcov.json" \
	  $(MAKE) SIM=verilator VERILATOR_BIN_DIR="$(VLT_DIR)" SIM_BUILD=sim_build/cov
	cd test && $(PY) -m cocotb_tools.check_results results.xml
	mv test/coverage.dat build/coverage.dat
	"$(VLT_DIR)/verilator_coverage" --annotate build/cov_annotated build/coverage.dat
	$(PY) scripts/coverage_summary.py build/coverage.dat
	$(PY) scripts/fcov_report.py build/fcov.json

# The proofs' assertions checked in simulation: the RTL suite under
# Verilator with --assert and REFLEX_SVA, which turns on the property blocks
# of reflex_core, _data, _io, _rules and _seq (the lane and frame-buffer
# proofs are single-module harnesses and stay proof-only). A failed
# assertion stops the simulation with its file and line. USEBEFOREDECL:
# two proof signals are used above their declaration, which Yosys accepts.
sim-assert:
	@command -v cocotb-config >/dev/null 2>&1 || { echo "make sim-assert: cocotb not found: source .venv/bin/activate"; exit 1; }
	@test -x "$(VLT_DIR)/verilator" || { echo "make sim-assert: no Verilator in $(VLT_DIR); set VLT_DIR (5.036 or newer)"; exit 1; }
	cd test && COMPILE_ARGS="--assert --timing -Wno-fatal -Wno-USEBEFOREDECL -DREFLEX_SVA" \
	  $(MAKE) SIM=verilator VERILATOR_BIN_DIR="$(VLT_DIR)" SIM_BUILD=sim_build/sva
	cd test && $(PY) -m cocotb_tools.check_results results.xml

# Functional coverage alone, on the usual RTL run (Icarus).
fcov:
	@mkdir -p build && rm -f build/fcov.json
	$(MAKE) -C test clean
	REFLEX_FCOV="$(CURDIR)/build/fcov.json" $(MAKE) -C test
	cd test && $(PY) -m cocotb_tools.check_results results.xml
	$(PY) scripts/fcov_report.py build/fcov.json

random:
	rm -f test/results.xml test/random_summary.txt test/random_summary_structured.txt
	$(MAKE) -C test COCOTB_TEST_MODULES=test_random REFLEX_SEEDS=$(SEEDS) \
	        REFLEX_SSEEDS=$(SEEDS) REFLEX_RANDOM_CYCLES=$(CYCLES) REFLEX_SEED_BASE=$(SEED)
	cd test && $(PY) -m cocotb_tools.check_results results.xml
	@cat test/random_summary.txt test/random_summary_structured.txt

# The modules whose tests call b.sigrok(); see test/sigrok.py
SIGROK_MODULES = test_uart,test_i2c,test_spi,test_can,test_onewire,test_ir_nec,test_lin,\
	test_midi,test_jtag,test_swd,test_ps2,test_usb,test_wiegand,test_dmx512,test_modbus,test_ws2812

sigrok:
	rm -f test/results.xml test/sigrok_out/*.bin
	$(MAKE) -C test COCOTB_TEST_MODULES=$(SIGROK_MODULES) REFLEX_SIGROK=1
	cd test && $(PY) -m cocotb_tools.check_results results.xml

# Each step stops the run if it fails, so reaching the end means all passed.
verify: lint compiler prog smoke sim formal random
	@echo "========================================================================"
	@echo "verify: ALL GOOD"
	@echo "  lint       Verilator -Wall clean"
	@echo "  compiler   compiler and reference-model tests pass (bad programs refused)"
	@echo "  prog       every program in programs/ compiles"
	@echo "  smoke      plain-Verilog smoke test passes (no Python)"
	@echo "  sim        RTL suite passes, lockstep with the reference model"
	@echo "  formal     latency, lane and frame buffer proofs pass; non-vacuity confirmed"
	@echo "  random     $(SEEDS) random programs x $(CYCLES) cycles, no mismatch"
	@echo "  not run here: make mutate (about 30 min), make sim-mutate, make gl (needs a netlist), make synth"
	@echo "========================================================================"

verification: verify

regress: verify

# Local harden, for when GitHub Actions is too slow. See docs/hardening.md.
harden:
	./tt/tt_tool.py --create-user-config --pdk ihp-sg13cmos5l
	./tt/tt_tool.py --harden --pdk ihp-sg13cmos5l

clean:
	$(MAKE) -C test clean
	rm -rf build formal/reflex_*/ test/__pycache__ test/results.xml test/random_summary.txt
