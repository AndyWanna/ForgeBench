// Reference for the StreamHLS control: scripts/control_gemm.c, C = A * B (32 x 32 x 32).
#include "top.h"
void top(data_t A[32][32], data_t B[32][32], data_t C[32][32]) {
  for (int i = 0; i < 32; i++)
    for (int j = 0; j < 32; j++) {
      data_t acc = 0;
      for (int k = 0; k < 32; k++) acc += A[i][k] * B[k][j];
      C[i][j] = acc;
    }
}
