#!/usr/bin/env bash
# Inside the pinned AutoSA image. /control is a fresh writable bind mount, /controls the read-only scripts/controls.
# The documented invocation of autosa_tests/mm (its README, "To run the HLS flow for C/RTL simulation").
#   control_autosa.sh             upstream kernel.c as shipped
#   control_autosa.sh cinit       with controls/autosa_mm/kernel_cinit.patch (restores the commented-out C[i][j] = 0)
set -euo pipefail
variant=${1:-upstream}
cd /usr/src/docker_autosa
printf 'autosa_commit: %s\n' "$(git rev-parse HEAD 2>/dev/null || echo unknown)"
mkdir -p /control/input /control/src /control/latency_est /control/resource_est /control/tuning
cp autosa_tests/mm/kernel.c autosa_tests/mm/kernel.h /control/input/
if [[ "$variant" == cinit ]]; then
  (cd /control/input && sed 's#autosa_tests/mm/##' /controls/autosa_mm/kernel_cinit.patch | patch -p1 --no-backup-if-mismatch)
fi
cp autosa_tests/mm/hls_script.tcl /control/
set -x
./autosa /control/input/kernel.c \
  --config=./autosa_config/autosa_config.json \
  --target=autosa_hls_c --output-dir=/control \
  '--sa-sizes={kernel[]->space_time[3];kernel[]->array_part[16,16,16];kernel[]->latency[8,8];kernel[]->simd[2]}' \
  --simd-info=./autosa_tests/mm/simd_info.json --host-serialize --hls
test -s /control/src/kernel_kernel.cpp
printf 'CODEGEN OK: upstream matrix multiplication emitted HLS C++.\n'
