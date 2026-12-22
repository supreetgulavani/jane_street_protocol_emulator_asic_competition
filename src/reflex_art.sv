/**************************************************************
* Filename: reflex_art.sv
* Description: chip art, the word REFLEX on Metal4. No logic
*              and no ports: in the harden it is a macro
*              (src/art, MACROS in src/config.json); in
*              simulation and on the FPGA an empty module.
*
* Author: Supreet Gulavani
* Revision Date: 12/22/2026
**************************************************************/

`default_nettype none

`ifdef YOSYS
(* blackbox, keep *)
`endif
module reflex_art ();
endmodule

`default_nettype wire
