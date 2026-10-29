// Reference for the AutoSA control: autosa_tests/mm/kernel.c with C initialised, C[i][j] = sum_k A[i][k] * B[j][k].
#include "top.h"
void top(data_t A[64][64], data_t B[64][64], data_t C[64][64]) {
  for (int i = 0; i < 64; i++)
    for (int j = 0; j < 64; j++) {
      data_t acc = 0;
      for (int k = 0; k < 64; k++) acc += A[i][k] * B[j][k];
      C[i][j] = acc;
    }
}
