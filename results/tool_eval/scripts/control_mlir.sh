#!/usr/bin/env bash
# Run inside the build image with /work and a fresh writable /control mount.
# Controls only, NOT ForgeBench table inputs. StreamHLS's base pipeline rejects
# PolyBench's scalar alpha/beta arguments, so it uses an array-only smoke test.
set -euo pipefail
tool=${1:?scalehls, hida, or streamhls}
case "$tool" in
  scalehls|hida) frontend=/work/build/scale/bin/cgeist ;;
  streamhls) frontend=/work/build/stream-frontend/bin/cgeist ;;
  *) exit 2 ;;
esac
source=/work/tools/scalehls/samples/polybench/gemm/test_gemm.c
if [[ "$tool" == streamhls ]]; then source=/scripts/control_gemm.c; fi
set -x
"$frontend" "$source" \
  -function=test_gemm -S -memref-fullrank -raise-scf-to-affine -o /control/parsed.mlir
case "$tool" in
  scalehls)
    /work/build/scale/bin/scalehls-opt /control/parsed.mlir \
      '-scalehls-dse-pipeline=top-func=test_gemm target-spec=/work/tools/scalehls/samples/polybench/config.json' \
      -o /control/transformed.mlir
    /work/build/scale/bin/scalehls-translate /control/transformed.mlir \
      -scalehls-emit-hlscpp -o /control/emitted.cpp
    ;;
  hida)
    /work/build/hida/bin/scalehls-opt /control/parsed.mlir \
      '-hida-cpp-pipeline=top-func=test_gemm' -o /control/transformed.mlir
    /work/build/hida/bin/scalehls-translate /control/transformed.mlir \
      -scalehls-emit-hlscpp -emit-vitis-directives -o /control/emitted.cpp
    ;;
  streamhls)
    python3 /scripts/normalize_stream_dlti.py /control/parsed.mlir /control/compatible.mlir
    # The pipeline and options of the ForgeBench runs (run_mlir.py). At the pinned commit the only AMPL/Gurobi calls
    # (lib/Support/DFG.cpp call{Permutation,Parallelization,CombinedOptimization}Solver) are reached only with
    # optimize-schedule, parallelize-nodes or combined-optimization true (all three default to false); the image has
    # neither AMPL nor Gurobi, so all three are false: NodeGraphPipelining writes its model without solving it, then
    # PipelineInnerLoops and ConvertMemRefsToFIFOs run.
    /work/build/streamhls/bin/streamhls-opt /control/compatible.mlir \
      '-streamhls-kernel-pipeline=top-func=test_gemm board-dsps=2520 graph-file=/control/graph report-file=/control/report optimize-schedule=false parallelize-nodes=false combined-optimization=false' \
      -o /control/transformed.mlir
    /work/build/streamhls/bin/streamhls-translate /control/transformed.mlir \
      -emit-vivado-hls -allow-unregistered-dialect -vitis-hls-top-func=test_gemm -o /control/emitted.cpp
    ;;
esac
test -s /control/emitted.cpp
printf 'CODEGEN OK: float GEMM imported, transformed and emitted HLS C++.\n'
