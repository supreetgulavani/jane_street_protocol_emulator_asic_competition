# Area tracking

Update at every synth and every harden.

## 16 Nov 2026: first RTL, Yosys 0.33 generic gates (`make synth`)

SRAM macro black-boxed, as it will be hardened.

```
module                              cells   flops
reflex_core                            21       0
reflex_data                           756     170
reflex_host                          1110     217
reflex_io                             620      89
reflex_mem                              2       0
reflex_rules                         1241     318
reflex_seq                             82      12
reflex_timer                         1478     338
tt_um_supreetgulavani_reflex            8       0
total (plus one 256x64 SRAM macro)   5318    1144
```

Mapped to `sg13cmos5l_stdcell_typ_1p20V_25C.lib` with ABC (no placement, no
wires, no clock tree, quick mapping script):

| | |
|---|---|
| mapped cells | 8 839 |
| cell area | 121 102 µm² |
| SRAM macro | 93 180 µm² (784.48 × 118.78) |
| total / ~1 000 000 µm² tile area | about 21% |
| longest path, ABC estimate | 6.57 ns (period 20 ns) |

Against the plan's budget (rule cache and matchers 4K, timers 1.5K, data
path 3K, sequencer 1K, host 1K): everything is under, with room to spare.
The spare area is a decision to make after the first harden, not before:
candidates are deeper FIFOs, a third timer, or a second rule memory read
port to shorten the fetch window.

## Hardens

| Date | Utilization | Worst setup slack | Worst hold slack | Max fanout | Precheck |
|---|---|---|---|---|---|
| (none yet) | | | | | |
