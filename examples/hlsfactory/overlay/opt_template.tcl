# HLSFactory OptDSL to insert directives in the ForgeBench design gpt_transformer_p1 (generated with --loop-labels).
# loop_5 of matmul_8_32_128 is the innermost loop of the first feed-forward matrix product (FF_weights_1 -> BRAM_MLP_1).
# 4 array-partition settings x 4 unroll settings x 2 pipeline settings = 32 design points.

# --- array_partition ---
array_partition,2,[1 2 4 8],[cyclic]
set_directive_array_partition -type [type] -factor [factor] -dim 2 "top" FF_weights_1
set_directive_array_partition -type [type] -factor [factor] -dim 2 "top" BRAM_MLP_1

# --- unroll ---
loop_opt,1,1
0,loop_5,,unroll,[2 4 8]
set_directive_unroll -factor [factor] "matmul_8_32_128_ap_fixed_32_10_AP_TRN_AP_WRAP_/loop_5"

# --- pipeline ---
loop_opt,1,1
0,loop_5,pipeline,,[1]
set_directive_pipeline "matmul_8_32_128_ap_fixed_32_10_AP_TRN_AP_WRAP_/loop_5"
