// Reference for the ScaleHLS / HIDA control: PolyBench gemm (samples/polybench/gemm/test_gemm.c, N = 32) with alpha = 1.5,
// beta = 0. minimal_check.py treats C as output-only (it fills it with a sentinel), so beta must be 0; an emitted kernel that
// drops the beta scaling then keeps the sentinel and fails.
#include "top.h"
void top(data_t A[32][32], data_t B[32][32], data_t C[32][32]) {
  for (int i = 0; i < 32; i++)
    for (int j = 0; j < 32; j++) {
      data_t acc = 0;
      for (int k = 0; k < 32; k++) acc += 1.5f * A[i][k] * B[k][j];
      C[i][j] = acc;
    }
}
