"""Local, Vitis-free self-check for the ForgeBench verification flow.

For each design config this:
  1. Generates the design with data_type="float", task=["csim"] via the domain's
     existing `gen_configs.run_hls_flow` (run in a subprocess with cwd=<domain> so
     the relative activation template path and DRAM-file moves behave exactly as in
     the normal flow).
  2. Builds the golden reference from the SAME generated input `.txt` files.
  3. Compiles the emitted top.cpp + tb_top.cpp with a stock g++ using the shim
     headers (no Vitis) and runs it.
  4. Cross-checks two ways:
       - Python: golden vs the testbench's `<DRAM>_output.txt` dump (authoritative
         check of the golden + generated C).
       - Parses the testbench's `VERIFICATION:` line if present (confirms the tb
         compare logic once that is wired in).

This validates the golden reference and the generated logic without Vitis. The
real CSIM/CO-SIM run happens on the server via run_all.sh.

CLI:
  python -m verification.gcc_selfcheck gemm                 # all whole-design configs
  python -m verification.gcc_selfcheck gemm mlp mult_op_p1  # specific configs
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys

import numpy as np

from verification.golden_ref import compute_goldens
from verification.io import write_golden

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)
from forgebench import paths  # noqa: E402
SHIM_DIR = os.path.join(REPO_ROOT, "verification", "shim")

RTOL = 1e-3
ATOL = 1e-5
# The absolute tolerance also scales with the output tensor's peak magnitude:
# tol_i = (ATOL + ATOL_SCALE*max|ref|) + RTOL*|ref_i|. A reduction's float32
# reassociation error is set by the magnitude of the terms being summed, not by
# the magnitude of an individual result, so an element that happens to cancel to
# near zero (mha produces a handful per run) would otherwise be held to an
# unreachable absolute tolerance. Must match VERIF_ATOL_SCALE in the generated
# testbench.
ATOL_SCALE = 5e-5

_VERIF_RE = re.compile(r"VERIFICATION:\s*(PASS|FAIL)")

# Base seed for the first input trial; trial k uses BASE_SEED + k so runs are
# reproducible and the k=0 trial matches the historical single-input result.
BASE_SEED = 42


def regenerate_inputs(config, run_dir, seed):
    """Re-fill the DRAM input .txt files in an existing run_dir with a new seed,
    without regenerating the C++ (which does not depend on input values). Uses the
    same generate_dram_txt_files the HLS flow uses, so inputs stay identical in
    form to a fresh run -- only the seed changes."""
    # Import the domain generator lazily; it lives in <domain>/generate_code.py and
    # is import-compatible with the copy the design was generated from.
    import importlib
    gen = importlib.import_module("generate_code")
    low, high = config.get("input_range", [0.0, 1.0])
    cwd = os.getcwd()
    os.chdir(run_dir)  # generate_dram_txt_files writes <NAME>.txt in cwd
    try:
        gen.generate_dram_txt_files(config["drams"], seed=seed, low=low, high=high)
    finally:
        os.chdir(cwd)


def _domain_dir(domain):
    return paths.generator_dir(domain)


def _config_path(domain, name, configs_dir=None):
    if not name.endswith(".json"):
        name += ".json"
    if configs_dir:
        return os.path.join(configs_dir, name)
    return paths.case_config(domain, name[:-5])


def generate_float_design(domain, config_path, out_base):
    """Generate a float/csim design; return (run_dir, modified_config_dict)."""
    with open(config_path) as f:
        config = json.load(f)
    config["data_type"] = "float"
    config["task"] = ["csim"]
    if config.get("tool") == "catapult":
        # A fixed-point accumulator spec cannot be kept in a float Catapult design: ac_fixed has no conversion to or from
        # ac_ieee_float, so the emitted `acc_out = output` does not compile. In a float design the accumulator is the
        # data type, which is what dropping the spec gives. (Vitis keeps it: the shim makes ap_fixed<> float as well.)
        for op in config["ops"].values():
            for k in ("acc_type", "acc_rounding", "acc_overflow"):
                op.pop(k, None)

    stem = os.path.splitext(os.path.basename(config_path))[0]
    run_name = f"_vtmp_{stem}"
    domain_dir = _domain_dir(domain)
    tmp_cfg = os.path.join(domain_dir, f"{run_name}.json")
    with open(tmp_cfg, "w") as f:
        json.dump(config, f)

    try:
        code = (
            "import gen_configs; "
            f"gen_configs.run_hls_flow({os.path.basename(tmp_cfg)!r}, "
            f"base_dir={out_base!r}, task=['csim'])"
        )
        subprocess.run(
            [sys.executable, "-c", code],
            cwd=domain_dir,
            check=True,
            capture_output=True,
            text=True,
        )
    finally:
        if os.path.exists(tmp_cfg):
            os.remove(tmp_cfg)

    return os.path.join(out_base, run_name), config


def ac_include():
    """Catapult's open-source AC datatype / ac_math headers (AC_INCLUDE, $MGC_HOME/shared/include, or next to `catapult`)."""
    cands = [os.environ.get("AC_INCLUDE", "")]
    if os.environ.get("MGC_HOME"):
        cands.append(os.path.join(os.environ["MGC_HOME"], "shared", "include"))
    if shutil.which("catapult"):
        cands.append(os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(shutil.which("catapult")))),
                                  "shared", "include"))
    return next((c for c in cands if c and os.path.isfile(os.path.join(c, "ac_std_float.h"))), None)


def is_catapult(run_dir):
    with open(os.path.join(run_dir, "top.cpp")) as f:
        return "#include <ac_fixed.h>" in f.read()


def needs_vitis_ap(config):
    """The lookup-table exp (exp_impl "table") does fixed-point bit arithmetic on ap_ufixed (shifts, to_uint), which the
    float shim cannot provide; such designs compile against the real, header-only Vitis ap_* headers."""
    return any(op.get("exp_impl") == "table" for op in config["ops"].values())


def compile_and_run(run_dir, vitis_ap=False):
    """g++ compile top.cpp+tb_top.cpp with the shim (Vitis designs), the real Vitis ap_* headers (vitis_ap) or the AC headers
    (Catapult designs), run; return (rc, stdout)."""
    sim = os.path.join(run_dir, "sim")
    inc = ac_include() if is_catapult(run_dir) else paths.vitis_hls_include() if vitis_ap else SHIM_DIR
    compile_cmd = [
        "g++", "-std=c++14", "-O1",
        f"-I{inc}", f"-I{run_dir}",
        "-o", sim,
        os.path.join(run_dir, "top.cpp"),
        os.path.join(run_dir, "tb_top.cpp"),
    ]
    cp = subprocess.run(compile_cmd, capture_output=True, text=True)
    if cp.returncode != 0:
        return None, f"COMPILE ERROR:\n{cp.stderr}"
    rp = subprocess.run([sim], cwd=run_dir, capture_output=True, text=True)
    return rp.returncode, rp.stdout + rp.stderr


def write_goldens(config, run_dir, domain):
    """Compute and write <DRAM>.golden.txt for each output. Must run BEFORE the
    sim so the testbench compares against the current inputs (not a stale golden
    from a previous run with different inputs). Returns {name: ndarray}."""
    goldens = compute_goldens(config, run_dir, domain)
    for name, arr in goldens.items():
        write_golden(os.path.join(run_dir, f"{name}.golden.txt"), arr)
    return goldens


def python_compare(goldens, run_dir):
    """Compare precomputed goldens vs the tb's <DRAM>_output.txt dump."""
    stats = {}
    for name, golden in goldens.items():
        out_path = os.path.join(run_dir, f"{name}_output.txt")
        if not os.path.exists(out_path):
            stats[name] = {"error": "no output dump"}
            continue
        got = np.loadtxt(out_path, dtype=np.float32).reshape(-1)
        ref = np.asarray(golden, dtype=np.float32).reshape(-1)
        n = min(got.size, ref.size)
        got, ref = got[:n], ref[:n]
        abs_err = np.abs(got - ref)
        rel_err = abs_err / (np.abs(ref) + 1e-12)
        scale = float(np.abs(ref).max()) if n else 0.0
        tol = (ATOL + ATOL_SCALE * scale) + RTOL * np.abs(ref)
        # Non-finite C output (e.g. overflow to inf/nan) counts as a mismatch;
        # NaN comparisons are False, so count them explicitly.
        nonfinite = ~np.isfinite(got)
        n_mis = int(np.sum((abs_err > tol) | nonfinite))
        stats[name] = {
            "max_abs": float(abs_err.max()) if n else 0.0,
            "max_rel": float(rel_err.max()) if n else 0.0,
            "n_mismatch": n_mis,
            "n_total": int(n),
            "pass": n_mis == 0,
        }
    return stats


def run_one(domain, config_path, out_base):
    stem = os.path.splitext(os.path.basename(config_path))[0]
    run_dir, config = generate_float_design(domain, config_path, out_base)
    if is_catapult(run_dir) and not ac_include():
        print(f"\n=== {domain}/{stem} ===\n  SKIP: Catapult design and no AC headers (set AC_INCLUDE or MGC_HOME)")
        return None
    vitis_ap = needs_vitis_ap(config)
    if vitis_ap and not paths.vitis_hls_include():
        print(f"\n=== {domain}/{stem} ===\n  SKIP: exp_impl \"table\" needs the Vitis ap_* headers (set VITIS_HLS_INCLUDE)")
        return None
    # Write goldens BEFORE running the sim so the testbench's own VERIFICATION
    # verdict reflects the current inputs, not a stale golden from a prior run.
    goldens = write_goldens(config, run_dir, domain)
    rc, out = compile_and_run(run_dir, vitis_ap)
    stats = python_compare(goldens, run_dir)

    tb_verdict = None
    m = _VERIF_RE.search(out or "")
    if m:
        tb_verdict = m.group(1)

    ok = rc == 0 and all(s.get("pass") for s in stats.values())
    print(f"\n=== {domain}/{stem} ===")
    if rc is None:
        print(out)  # compile error
        return False
    for name, s in stats.items():
        if "error" in s:
            print(f"  {name}: {s['error']}")
        else:
            print(
                f"  {name}: max_abs={s['max_abs']:.3e} max_rel={s['max_rel']:.3e} "
                f"mismatch={s['n_mismatch']}/{s['n_total']} "
                f"{'PASS' if s['pass'] else 'FAIL'}"
            )
    print(f"  g++ exit={rc}  tb_verdict={tb_verdict or 'n/a'}  -> {'OK' if ok else 'FAIL'}")
    return ok


def run_one_multi(domain, config_path, out_base, n_inputs=1):
    """Verify one operator across ``n_inputs`` randomized input trials.

    The float design is generated and compiled ONCE. For each trial k we refill
    the DRAM inputs with seed BASE_SEED+k, recompute the numpy golden for those
    inputs, re-run the compiled binary, and compare. A trial passes only if every
    output DRAM matches within tolerance; the operator passes only if ALL trials
    pass. Returns a result dict suitable for the paper table:

        {op, domain, n_inputs, elements, max_rel_err, passed}

    ``elements`` is the per-trial output element count (constant across trials);
    ``max_rel_err`` is the worst case over all trials. With n_inputs=1 and
    seed=BASE_SEED this reproduces the historical single-input result exactly.
    """
    stem = os.path.splitext(os.path.basename(config_path))[0]
    # Generate + compile the design once (k=0 inputs written here with seed=42).
    run_dir, config = generate_float_design(domain, config_path, out_base)
    domain_dir = _domain_dir(domain)

    worst_rel = 0.0
    elements = 0
    all_pass = True
    added_path = False
    if domain_dir not in sys.path:
        sys.path.insert(0, domain_dir); added_path = True
    try:
        for k in range(n_inputs):
            if k > 0:
                # k=0 already has seed-42 inputs from generate_float_design.
                regenerate_inputs(config, run_dir, seed=BASE_SEED + k)
            goldens = write_goldens(config, run_dir, domain)
            rc, out = compile_and_run(run_dir, needs_vitis_ap(config))
            stats = python_compare(goldens, run_dir)
            trial_ok = rc == 0 and all(s.get("pass") for s in stats.values())
            all_pass = all_pass and trial_ok
            for s in stats.values():
                if "max_rel" in s:
                    worst_rel = max(worst_rel, s["max_rel"])
                    elements = max(elements, s["n_total"])
    finally:
        if added_path and domain_dir in sys.path:
            sys.path.remove(domain_dir)

    print(f"  {domain}/{stem}: n_inputs={n_inputs} elements={elements} "
          f"max_rel={worst_rel:.3e} -> {'PASS' if all_pass else 'FAIL'}")
    return {
        "op": stem,
        "domain": domain,
        "n_inputs": n_inputs,
        "elements": elements,
        "max_rel_err": worst_rel,
        "passed": all_pass,
    }


def main():
    ap = argparse.ArgumentParser(description="Vitis-free golden self-check")
    ap.add_argument("domain", choices=["gemm", "dnn", "llm"])
    ap.add_argument("configs", nargs="*", help="config names (default: all configs in --configs-dir)")
    ap.add_argument("--configs-dir", default=None,
                    help="directory of config JSONs (default: designs/configs/{modular_designs,examples}/<gen>)")
    ap.add_argument("--out", default=None, help="output base dir (default: verification/_selfcheck/<domain>)")
    args = ap.parse_args()

    cfg_dir = args.configs_dir
    out_base = args.out or os.path.join(REPO_ROOT, "verification", "_selfcheck", args.domain)
    os.makedirs(out_base, exist_ok=True)

    if args.configs:
        cfg_paths = [_config_path(args.domain, c, cfg_dir) for c in args.configs]
    else:
        cfg_paths = paths.case_configs(args.domain, [cfg_dir] if cfg_dir else None)

    results = {}
    for cfg in cfg_paths:
        stem = os.path.splitext(os.path.basename(cfg))[0]
        try:
            results[stem] = run_one(args.domain, cfg, out_base)
        except Exception as e:  # noqa: BLE001 - surface per-config failures, keep going
            print(f"\n=== {args.domain}/{stem} ===\n  EXCEPTION: {e}")
            results[stem] = False

    n_ok = sum(1 for v in results.values() if v)
    skipped = [k for k, v in results.items() if v is None]
    print(f"\n==== {args.domain}: {n_ok}/{len(results)} configs OK"
          + (f", {len(skipped)} skipped ({', '.join(skipped)})" if skipped else "") + " ====")
    failed = [k for k, v in results.items() if v is False]
    if failed:
        print("FAILED:", ", ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
