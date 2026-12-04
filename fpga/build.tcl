# Build the REFLEX bitstream for the Nexys A7-100T, Vivado non-project mode:
#     vivado -mode batch -source fpga/build.tcl
# (from the repository root; on Windows, from a copy of the repository on a
# Windows drive, see fpga/README.md). Output in fpga/out/.

set root [file normalize [file join [file dirname [info script]] ..]]
set out  [file join $root fpga out]
file mkdir $out

# The ASIC RTL, unchanged, except src/sram_bb.v (the macro's black box for
# synthesis): the FPGA has its own RM_IHPSG13_1P_256x64_c2_bm_bist.
foreach f [lsort [glob [file join $root src *.sv]]] { read_verilog -sv $f }
read_verilog     [file join $root fpga sram_fpga.v]
read_verilog -sv [file join $root fpga uart_host_bridge.sv]
read_verilog -sv [file join $root fpga nexys_a7_top.sv]
read_xdc         [file join $root fpga nexys_a7.xdc]

synth_design -top nexys_a7_top -part xc7a100tcsg324-1
opt_design
place_design
phys_opt_design
route_design

report_timing_summary -file [file join $out timing.rpt]
report_utilization    -file [file join $out utilization.rpt]
write_bitstream -force [file join $out reflex_nexys_a7.bit]

set wns [get_property SLACK [get_timing_paths -max_paths 1 -nworst 1 -setup]]
puts "REFLEX: worst setup slack $wns ns at 60 MHz; bitstream in $out"
