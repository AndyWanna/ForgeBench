// Drives AutoSA's kernel0 the way its generated kernel_host.cpp does (host serialization, one 512-bit buffer per array),
// so minimal_check.py can call it as candidate(A, B, C). Sizes are those of the --sa-sizes in control_autosa.sh.
#include <cstdlib>
#include <cstring>
#include "kernel_kernel.h"

void autosa_mm(float A[64][64], float B[64][64], float C[64][64]) {
  static float dev_A[16384], dev_B[16384], dev_C[4096];
  A_t16 *buf_A = (A_t16 *)malloc(16384 * sizeof(float));
  B_t16 *buf_B = (B_t16 *)malloc(16384 * sizeof(float));
  C_t16 *buf_C = (C_t16 *)malloc(4096 * sizeof(float));
  host_serialize_A(dev_A, &A[0][0]);
  host_serialize_B(dev_B, &B[0][0]);
  memcpy(buf_A, dev_A, sizeof(dev_A));
  memcpy(buf_B, dev_B, sizeof(dev_B));
  memset(buf_C, 0, 4096 * sizeof(float));
  kernel0(buf_A, buf_B, buf_C);
  memcpy(dev_C, buf_C, sizeof(dev_C));
  host_deserialize_C(&C[0][0], dev_C);
  free(buf_A);
  free(buf_B);
  free(buf_C);
}
