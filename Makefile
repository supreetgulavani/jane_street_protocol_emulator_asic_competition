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
#   make gl        gate-level suite (needs test/gate_level_netlist.v and PDK_ROOT)
#   make random    constrained-random programs in lockstep with the model
#                  (SEEDS=40 CYCLES=20000 SEED=1000 by default; any can be set)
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

.PHONY: lint sim smoke prog compiler formal mutate sim-mutate synth gl random verify verification regress harden clean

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

gl:
	$(MAKE) -C test clean
	$(MAKE) -C test GATES=yes
	cd test && $(PY) -m cocotb_tools.check_results results.xml

random:
	rm -f test/results.xml test/random_summary.txt
	$(MAKE) -C test COCOTB_TEST_MODULES=test_random REFLEX_SEEDS=$(SEEDS) \
	        REFLEX_RANDOM_CYCLES=$(CYCLES) REFLEX_SEED_BASE=$(SEED)
	cd test && $(PY) -m cocotb_tools.check_results results.xml
	@cat test/random_summary.txt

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
