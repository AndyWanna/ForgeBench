"""Sweep-level C++ reference check of the GEMM sweep (all 3,072 configs of forgebench/gemm/auto_generate_json.py).

For every sweep design this:
  1. builds the config with build_config_text (the same text `forgebench sweep-configs gemm` writes), re-typed to float;
  2. emits top.cpp + tb_top.cpp with the GEMM generator (Vitis backend, as in the sweep);
  3. compiles them with g++ and the shim headers twice: plain (-O1) and with -fsanitize=address,undefined
     (-fno-sanitize-recover, so any report aborts the run);
  4. runs both binaries on seeded random inputs in [-1, 1) and compares DRAM_result with an INDEPENDENT NumPy reference,
     x @ A @ B @ y (+ bias), in float64, computed from the sweep parameters and the input files only -- never from the
     generator's op list (an op-list-derived golden is what hid the option_2 x/y swap).

A design passes when both runs agree with the reference within tol = REL_TOL * (|x| @ |A| @ |B| @ |y| + |bias|) (the scale of
the float32 accumulation error, so it holds for any loop order) and the sanitized run is clean.

  python -m verification.gemm_sweep_check                   # all 3,072 -> manifest/verification/gemm_sweep_refcheck.csv
  python -m verification.gemm_sweep_check --jobs 16 --limit 50 --out /tmp/x.csv
  python -m verification.gemm_sweep_check --only gemm_0009 gemm_0393 --keep <dir>
"""
import argparse
import csv
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor

import numpy as np

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)
from forgebench import paths  # noqa: E402

SHIM_DIR = os.path.join(REPO_ROOT, "verification", "shim")
OUT_CSV = os.path.join(REPO_ROOT, "manifest", "verification", "gemm_sweep_refcheck.csv")
ID_MAP = os.path.join(REPO_ROOT, "manifest", "ml_sweep", "id_map.csv")
REL_TOL = 1e-5
SEEDS = (1, 2)
SAN_FLAGS = ["-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-fno-omit-frame-pointer", "-g"]
FIELDS = ["design_id", "comp_order", "gemm_order", "vm_order_1", "vm_order_2", "M", "K", "N", "unroll_M", "unroll_K",
          "unroll_N", "with_bias", "max_abs_err", "tol", "asan_ok", "pass", "error"]


def _load(name):
    # By path under a unique name: every domain's generator is a top-level `auto_generate_json` / `generate_code`, so a
    # plain import returns whichever domain was imported first in this process.
    key = f"_forgebench_gemm_{name}"
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, os.path.join(paths.generator_dir("gemm"), name + ".py"))
        sys.modules[key] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sys.modules[key])
    return sys.modules[key]


def _gen():
    return _load("auto_generate_json"), _load("generate_code")


def design_ids():
    """generator name (config stem) -> design id (the frozen gemm_NNNN ids)."""
    with open(ID_MAP) as f:
        return {r["generator_name"]: r["design_id"] for r in csv.DictReader(f) if r["domain"] == "gemm"}


def emit(p, run_dir):
    """Write the float design for sweep parameters `p` into run_dir; return the config dict."""
    ag, gc = _gen()
    from forgebench import backends
    cfg = json.loads(ag.build_config_text(p))
    backends.set_current("vitis")
    with open(os.path.join(run_dir, "top.cpp"), "w") as f:
        f.write(gc.generate_top_function(cfg["brams"], cfg["drams"], cfg["ops"], "float", cfg["top_func_name"]))
    with open(os.path.join(run_dir, "top.h"), "w") as f:
        f.write(gc.generate_top_h(cfg["drams"], "float", cfg["top_func_name"]))
    with open(os.path.join(run_dir, "tb_top.cpp"), "w") as f:
        f.write(gc.generate_testbench_code(cfg["drams"], cfg["output_dram_names"], "float", cfg["top_func_name"]))
    return cfg


def compile_design(run_dir, exe, sanitize):
    cmd = ["g++", "-std=c++14", "-O1", f"-I{SHIM_DIR}", f"-I{run_dir}", "-o", os.path.join(run_dir, exe),
           os.path.join(run_dir, "top.cpp"), os.path.join(run_dir, "tb_top.cpp")] + (SAN_FLAGS if sanitize else [])
    cp = subprocess.run(cmd, capture_output=True, text=True)
    if cp.returncode:
        raise RuntimeError(f"compile ({'sanitized' if sanitize else 'plain'}) failed: {cp.stderr[-2000:]}")


def write_inputs(p, run_dir, rng=None, values=None):
    """DRAM_<x,A,B,y,bias>.txt for the testbench; random in [-1, 1) or the given arrays. Returns the float32 arrays."""
    shapes = {"x": (p["M"],), "A": (p["M"], p["K"]), "B": (p["K"], p["N"]), "y": (p["N"],), "bias": (1,)}
    arrs = {}
    for name, shape in shapes.items():
        a = np.asarray(values[name], dtype=np.float32) if values else rng.uniform(-1, 1, shape).astype(np.float32)
        arrs[name] = np.broadcast_to(a, shape).astype(np.float32)
        np.savetxt(os.path.join(run_dir, f"DRAM_{name}.txt"), arrs[name].reshape(-1), fmt="%.9g")
    with open(os.path.join(run_dir, "DRAM_result.txt"), "w") as f:
        f.write("0\n")
    return arrs


def reference(p, a):
    """x @ A @ B @ y (+ bias) in float64, plus the error scale |x| @ |A| @ |B| @ |y| (+ |bias|)."""
    d = {k: v.astype(np.float64) for k, v in a.items()}
    bias = d["bias"][0] if p["with_bias"] else 0.0
    ref = d["x"] @ d["A"] @ d["B"] @ d["y"] + bias
    scale = np.abs(d["x"]) @ np.abs(d["A"]) @ np.abs(d["B"]) @ np.abs(d["y"]) + abs(bias)
    return float(ref), float(scale)


def run_binary(run_dir, exe):
    env = dict(os.environ, ASAN_OPTIONS="detect_leaks=0:abort_on_error=0", UBSAN_OPTIONS="print_stacktrace=1")
    rp = subprocess.run([os.path.join(run_dir, exe)], cwd=run_dir, capture_output=True, text=True, env=env, timeout=600)
    out_path = os.path.join(run_dir, "DRAM_result_output.txt")
    got = float(np.loadtxt(out_path).reshape(-1)[0]) if os.path.exists(out_path) else float("nan")
    if os.path.exists(out_path):
        os.remove(out_path)
    sanitizer = ("AddressSanitizer" in rp.stderr) or ("runtime error" in rp.stderr)
    return rp.returncode, got, sanitizer, rp.stderr


def check(p, keep=None, values=None):
    """Check one design. Returns (row, details). `values` (dict x/A/B/y/bias) replaces the random inputs (one trial)."""
    row = {k: p[k] for k in ("comp_order", "gemm_order", "vm_order_1", "vm_order_2", "M", "K", "N", "unroll_M",
                             "unroll_K", "unroll_N", "with_bias")}
    run_dir = keep or tempfile.mkdtemp(prefix="gemm_refcheck_")
    os.makedirs(run_dir, exist_ok=True)
    detail = {"run_dir": run_dir, "got": [], "ref": [], "san_log": ""}
    try:
        emit(p, run_dir)
        compile_design(run_dir, "sim", sanitize=False)
        compile_design(run_dir, "sim_san", sanitize=True)
        max_err, worst_tol, ok, asan_ok = 0.0, 0.0, True, True
        trials = [values] if values else [np.random.default_rng(s) for s in SEEDS]
        for t in trials:
            arrs = write_inputs(p, run_dir, values=t) if values else write_inputs(p, run_dir, rng=t)
            ref, scale = reference(p, arrs)
            tol = REL_TOL * scale
            worst_tol = max(worst_tol, tol)
            detail["ref"].append(ref)
            for exe in ("sim", "sim_san"):
                rc, got, san, err = run_binary(run_dir, exe)
                detail["got"].append(got)
                if exe == "sim_san" and (san or rc):
                    asan_ok = False
                    detail["san_log"] = detail["san_log"] or err[-4000:]
                e = abs(got - ref)
                max_err = max(max_err, e) if np.isfinite(e) else float("inf")
                ok = ok and rc == 0 and np.isfinite(got) and e <= tol
        row.update(max_abs_err=f"{max_err:.3e}", tol=f"{worst_tol:.3e}", asan_ok=asan_ok, error="")
        row["pass"] = bool(ok and asan_ok)
    except Exception as e:  # noqa: BLE001 - a per-design failure is a result, not a crash
        row.update(max_abs_err="", tol="", asan_ok=False, error=str(e).replace("\n", " ")[:300])
        row["pass"] = False
    finally:
        if not keep:
            shutil.rmtree(run_dir, ignore_errors=True)
    return row, detail


def _worker(p):
    return check(p)[0]


def sweep_params(only=None, limit=None):
    ag, _ = _gen()
    ids = design_ids()
    out = []
    for p in ag.iter_params():
        p = dict(p, design_id=ids[ag.config_stem(p)])
        if only and p["design_id"] not in only:
            continue
        out.append(p)
    return out[:limit] if limit else out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--jobs", type=int, default=16)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--only", nargs="*", help="design ids")
    ap.add_argument("--keep", help="keep the build of a single --only design in this directory")
    ap.add_argument("--out", default=OUT_CSV)
    args = ap.parse_args()
    if shutil.which("g++") is None:
        sys.exit("g++ not on PATH")

    params = sweep_params(set(args.only) if args.only else None, args.limit)
    if args.keep:
        assert len(params) == 1, "--keep needs exactly one --only design"
        row, det = check(params[0], keep=args.keep)
        print(row, det["got"], det["ref"], det["san_log"][:2000], sep="\n")
        return
    rows = []
    with ProcessPoolExecutor(args.jobs) as ex:
        for i, row in enumerate(ex.map(_worker, params, chunksize=4), 1):
            rows.append(row)
            if i % 200 == 0 or i == len(params):
                print(f"{i}/{len(params)}  failing so far: {sum(not r['pass'] for r in rows)}", flush=True)
    for p, r in zip(params, rows):
        r["design_id"] = p["design_id"]
    rows.sort(key=lambda r: r["design_id"])
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", newline="") as f:
        w = csv.DictWriter(f, FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)

    by = {}
    for r in rows:
        t = by.setdefault(r["comp_order"], [0, 0, 0])
        t[0] += 1
        t[1] += r["pass"]
        t[2] += not r["asan_ok"]
    print(f"\n{'comp_order':<10} {'pass':>11} {'sanitizer fail':>15}")
    for k in sorted(by):
        print(f"{k:<10} {by[k][1]:>5}/{by[k][0]:<5} {by[k][2]:>15}")
    n_ok = sum(r["pass"] for r in rows)
    print(f"TOTAL {n_ok}/{len(rows)} pass -> {args.out}")
    sys.exit(0 if n_ok == len(rows) else 1)


if __name__ == "__main__":
    main()
