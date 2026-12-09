# Vitis HLS entry point run by HLSFactory's VitisHLSSynthFlow (cwd = the design directory).
# Same project settings as the run_hls.tcl that `forgebench generate` writes, plus `source opt.tcl`:
# opt.tcl is the directive file HLSFactory's OptDSL frontend writes for each design point.
open_project -reset project_1
set_top top
add_files top.cpp
open_solution "solution1"
set_part xczu9eg-ffvb1156-2-e
create_clock -period 10 -name default
source opt.tcl
csynth_design
exit
