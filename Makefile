# REFLEX top-level Makefile
#
#   make lint      Verilator lint of the RTL
#   make sim       full RTL cocotb suite, in lockstep with the reference model
#   make prog      compile every programs/*.rfx into build/
#   make compiler  pytest for the compiler and the reference model
#   make formal    SymbiYosys proofs (needs sby + Yices)
#   make mutate    inject known bugs and check the proofs catch them
#   make synth     Yosys synthesis check + cell counts
#   make gl        gate-level suite (needs test/gate_level_netlist.v and PDK_ROOT)
#   make regress   lint + compiler + sim + formal + long random regression
#   make harden    local Tiny Tapeout harden (needs tt-support-tools + Docker)

TOP      := tt_um_supreetgulavani_reflex
SRC      := $(wildcard src/*.sv) src/sram_bb.v
PROGRAMS := $(wildcard programs/*.rfx)
PY       ?= python3

.PHONY: lint sim prog compiler formal mutate synth gl regress harden clean

lint:
	verilator --lint-only -Wall -Wno-DECLFILENAME --top-module $(TOP) $(SRC)

sim:
	$(MAKE) -C test clean
	$(MAKE) -C test
	cd test && $(PY) -m cocotb_tools.check_results results.xml

prog:
	cd compiler && $(PY) -m reflex_c build $(addprefix ../,$(PROGRAMS)) -o ../build

compiler:
	cd compiler && $(PY) -m pytest -q test_c

formal:
	-cd formal && sby -f reflex_latency.sby prove reach
	cd formal && $(PY) summary.py

mutate:
	cd formal && $(PY) mutate.py


synth:
	$(PY) scripts/synth.py

gl:
	$(MAKE) -C test clean
	$(MAKE) -C test GATES=yes
	cd test && $(PY) -m cocotb_tools.check_results results.xml

regress: lint compiler sim formal
	$(MAKE) -C test COCOTB_TEST_MODULES=test_random REFLEX_SEEDS=40 REFLEX_RANDOM_CYCLES=20000
	cd test && $(PY) -m cocotb_tools.check_results results.xml

# Local harden, for when GitHub Actions is too slow. See docs/hardening.md.
harden:
	./tt/tt_tool.py --create-user-config --pdk ihp-sg13cmos5l
	./tt/tt_tool.py --harden --pdk ihp-sg13cmos5l

clean:
	$(MAKE) -C test clean
	rm -rf build formal/reflex_*/ test/__pycache__ test/results.xml
