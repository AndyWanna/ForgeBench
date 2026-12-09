# HLSFactory OptDSL (v1) template for the ForgeBench design gemm_96x512x128_vitis.
# The generated gemm_ijk() partitions its arguments with pragmas but leaves its wide accumulator
# acc_out[96][128] unpartitioned; this template explores partitioning it along each dimension.
# Two independent groups -> 2 x 3 = 6 design points (factor 1 = no directive).

array_partition,1,[1 6],[cyclic]
set_directive_array_partition -type [type] -factor [factor] -dim 1 "gemm_ijk" acc_out

array_partition,1,[1 2 4],[cyclic]
set_directive_array_partition -type [type] -factor [factor] -dim 2 "gemm_ijk" acc_out
