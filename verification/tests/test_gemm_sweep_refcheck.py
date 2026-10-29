"""The two reviewer repros of the R2 GEMM option_2 defect, and the generator-time shape assertion that would have caught it."""
import shutil

import numpy as np
import pytest

from verification import gemm_sweep_check as rc

needs_gxx = pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")


def _params(design_id):
    (p,) = rc.sweep_params(only={design_id})
    return p


@needs_gxx
def test_gemm_0009_identity():
    """M=K=N=64, no bias, unit unroll; A=B=I, x=1, y=2 -> x A B y = 128 (R2 returned x . x(AB) = 64)."""
    p = _params("gemm_0009")
    assert (p["M"], p["K"], p["N"], p["comp_order"], p["with_bias"]) == (64, 64, 64, "option_2", False)
    eye = np.eye(64, dtype=np.float32)
    row, det = rc.check(p, values={"x": 1.0, "A": eye, "B": eye, "y": 2.0, "bias": 0.0})
    assert det["ref"] == [128.0]
    assert det["got"] == [128.0, 128.0], det
    assert row["pass"] and row["asan_ok"]


@needs_gxx
def test_gemm_0393_no_sanitizer_report():
    """M=64, K=64, N=128: R2 read BRAM_x[64] at indices 64..127 (ASan global-buffer-overflow)."""
    p = _params("gemm_0393")
    assert (p["M"], p["K"], p["N"], p["comp_order"]) == (64, 64, 128, "option_2")
    row, det = rc.check(p)
    assert row["asan_ok"], det["san_log"]
    assert row["pass"], row


def test_shape_check_is_symbolic():
    """BRAM_x (M) as the N-length operand of the final dot is rejected even when M == N numerically."""
    ag, _ = rc._gen()
    D = {"M": 64, "K": 64, "N": 64, "1": 1}
    syms = {"BRAM_x": ("M",), "BRAM_vmm": ("N",), "BRAM_y": ("N",), "BRAM_bias": ("1",), "BRAM_result": ("1",)}
    bad = [("dot_1", {"func_name": "dot_product", "dims": [64], "_syms": ("N",),
                      "args": ["BRAM_x", "BRAM_vmm", "BRAM_bias", "BRAM_result"]})]
    with pytest.raises(AssertionError, match="BRAM_x"):
        ag._check_shapes(bad, syms, D)
    bad[0][1]["args"][0] = "BRAM_y"
    ag._check_shapes(bad, syms, D)


def test_every_sweep_config_passes_shape_check():
    """build_config_text asserts operand shapes; generating all 3,072 configs must not raise."""
    ag, _ = rc._gen()
    assert sum(1 for p in ag.iter_params() if ag.build_config_text(p)) == 3072
