# Run by HLSFactory's VitisHLSImplFlow after dataset_hls.tcl: Vivado synthesis, place and route of the synthesized design.
open_project project_1
open_solution "solution1"
export_design -flow impl -format ip_catalog -rtl verilog
exit
