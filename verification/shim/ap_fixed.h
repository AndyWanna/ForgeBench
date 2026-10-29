// Local shim so ForgeBench float designs compile with a stock g++ (no Vitis).
// In float verification mode data_type is "float", so data_t never instantiates ap_fixed<>. A design with an explicit
// accumulator spec (acc_type, e.g. ap_fixed<32, 10, AP_RND, AP_WRAP> acc_out[...]) still names the type; it is float
// here too, like everything else in a float design, so the quantization / overflow arguments are accepted and ignored.
#ifndef FORGEBENCH_SHIM_AP_FIXED_H
#define FORGEBENCH_SHIM_AP_FIXED_H

enum ap_q_mode { AP_RND, AP_RND_ZERO, AP_RND_MIN_INF, AP_RND_INF, AP_RND_CONV, AP_TRN, AP_TRN_ZERO };
enum ap_o_mode { AP_SAT, AP_SAT_ZERO, AP_SAT_SYM, AP_WRAP, AP_WRAP_SM };

template <int W = 32, int I = 16, int Q = AP_TRN, int O = AP_WRAP, int N = 0> using ap_fixed = float;
template <int W = 32, int I = 16, int Q = AP_TRN, int O = AP_WRAP, int N = 0> using ap_ufixed = float;
template <int W = 32> using ap_int = int;
template <int W = 32> using ap_uint = unsigned int;

#endif  // FORGEBENCH_SHIM_AP_FIXED_H
