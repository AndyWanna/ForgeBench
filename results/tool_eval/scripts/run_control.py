#!/usr/bin/env python3
"""Positive controls: each tool on an upstream example, through the same functional check as the ForgeBench designs.

A control passes only when the tool emits code AND that code passes minimal_check.py against a reference of the example
(controls/<example>/reference/, the example's own computation written as a ForgeBench-style top()): five seeded input sets,
max |ref - out| / max(1, |ref|) < 1e-4. AutoSA's example also has its own host testbench, which is run as documented in
autosa_tests/mm/README.md (Vitis HLS csim_design of the copied hls_script.tcl) and recorded as `builtin_check`.

  python run_control.py autosa --variant upstream --vitis-include $VITIS_HLS_INCLUDE --out ../tool_run_log/logs/autosa_control_mm/autosa
  python run_control.py autosa --variant cinit    --vitis-include $VITIS_HLS_INCLUDE --out ../tool_run_log/logs/autosa_control_mm_cinit/autosa
  python run_control.py hida --work "$tool_eval_work" --vitis-include $VITIS_HLS_INCLUDE --out ../tool_run_log/logs/hida_control_gemm/hida
  python run_control.py table        # ../table/controls.csv from every tool_run_log/logs/*_control_*/*/result.json
"""
import argparse
import csv
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from common import AUTOSA_IMAGE, EVAL, sanitize, sha256, stop_container, write_json, write_text
import minimal_check

BUILD_IMAGE = "forgebench-tool-eval-build:20261016"
CONTROLS = Path(__file__).resolve().parent / "controls"
LOGS = EVAL / "tool_run_log/logs"
TABLE = EVAL / "table/controls.csv"
FIELDS = ["tool", "version", "example", "input_edits", "pipeline", "stage", "builtin_check", "functional_pass",
          "max_error", "log"]
VERSIONS = json.loads((EVAL / "versions.json").read_text())
SPECS = {
    # tool: (example, reference dir, candidate function, minimal_check call expression, pipeline)
    "autosa": ("autosa_tests/mm (64x64x64, documented --sa-sizes, --simd-info, --host-serialize, --hls)",
               "autosa_mm", "autosa_mm", None, "autosa --target=autosa_hls_c --hls --host-serialize"),
    "scalehls": ("samples/polybench/gemm/test_gemm.c (N=32), alpha=1.5, beta=0", "gemm_polybench", "test_gemm",
                 "{fn}(1.5f, 0.0f, {C}, {A}, {B})", "-scalehls-dse-pipeline (polybench config.json)"),
    "hida": ("samples/polybench/gemm/test_gemm.c (N=32), alpha=1.5, beta=0", "gemm_polybench", "test_gemm",
             "{fn}(1.5f, 0.0f, {C}, {A}, {B})", "-hida-cpp-pipeline"),
    "streamhls": ("scripts/control_gemm.c (array-only 32x32x32 GEMM)", "gemm_array", "test_gemm",
                  "{fn}({A}, {B}, {C})", "-streamhls-kernel-pipeline board-dsps=2520 optimize-schedule=false "
                                         "parallelize-nodes=false combined-optimization=false (no AMPL/Gurobi)"),
}


def version(tool):
    commit = VERSIONS["source_commits"][tool]
    return f"{commit[:12]}" + (f" ({AUTOSA_IMAGE.split('@')[1][:19]}...)" if tool == "autosa" else "")


def docker(command, container, timeout):
    try:
        run = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
                             timeout=timeout)
        return run.returncode, run.stdout
    except subprocess.TimeoutExpired as exc:
        stop_container(container)
        out = exc.stdout or b""
        return 124, out.decode(errors="replace") if isinstance(out, bytes) else out


def run_tool(tool, variant, work, scratch, timeout):
    container = "forgebench-control-" + uuid.uuid4().hex[:12]
    mounts = ["--mount", f"type=bind,src={scratch},dst=/control",
              "--mount", f"type=bind,src={Path(__file__).resolve().parent},dst=/scripts,readonly",
              "--mount", f"type=bind,src={CONTROLS},dst=/controls,readonly"]
    if tool == "autosa":
        image, script, args = AUTOSA_IMAGE, "control_autosa.sh", [variant]
    else:
        image, script, args = BUILD_IMAGE, "control_mlir.sh", [tool]
        mounts += ["--mount", f"type=bind,src={work},dst=/work,readonly"]
    command = ["docker", "run", "--rm", "--name", container, "--network", "none",
               "--user", f"{os.getuid()}:{os.getgid()}", "--ulimit", "core=0", *mounts,
               "--workdir", "/control", "--entrypoint", "bash", image, "/scripts/" + script, *args]
    code, output = docker(command, container, timeout)
    return command, code, output


def autosa_builtin_csim(scratch, timeout):
    """autosa_tests/mm/README.md: copy hls_script.tcl next to src/ and run it (csim_design only)."""
    try:
        run = subprocess.run(["vitis_hls", "-f", "hls_script.tcl"], cwd=scratch, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, errors="replace", timeout=timeout)
        output = run.stdout
    except subprocess.TimeoutExpired:
        return "TIMEOUT", ""
    if "Passed!" in output:
        return "PASS", output
    match = re.search(r"Failed with \d+ errors!", output)
    return ("FAIL: " + match.group()) if match else "ERROR", output


def control(args):
    tool, out = args.tool, args.out.resolve()
    example, ref_dir, function, call, pipeline = SPECS[tool]
    out.mkdir(parents=True, exist_ok=False)
    scratch = Path(tempfile.mkdtemp(prefix=f"control-{tool}-", dir=args.scratch))
    work = args.work.resolve() if args.work else None
    try:
        command, code, output = run_tool(tool, args.variant, work, scratch, args.timeout)
        emitted = scratch / ("src/kernel_kernel.cpp" if tool == "autosa" else "emitted.cpp")
        produced = {"parse": scratch / "parsed.mlir", "transform": scratch / "transformed.mlir", "codegen": emitted}
        if tool == "autosa":
            produced = {"codegen": emitted}
        ok = code == 0 and emitted.is_file()
        # The last stage whose output exists; codegen only counts when the tool also exited cleanly.
        stage = next((s for s, p in reversed(produced.items()) if p.is_file() and (s != "codegen" or ok)), "none")
        builtin, csim_log = "n/a", ""
        check = {"verdict": "NOT_RUN", "max_error": "", "detail": "no emitted code"}
        if ok:
            if tool == "autosa":
                builtin, csim_log = autosa_builtin_csim(scratch, args.timeout)
                shutil.copy(CONTROLS / "autosa_mm/wrapper.cpp", scratch / "src/wrapper.cpp")
                candidate, extras = scratch / "src/wrapper.cpp", [emitted]
            else:
                candidate, extras = emitted, []
            ref = CONTROLS / ref_dir / "reference"
            check = minimal_check.compile_and_run(ref / "top.cpp", candidate, function, extras, call,
                                                  ref / "config.json", {}, args.vitis_include.resolve())
            stage = "functional_check"
        replacements = [(scratch, "<CONTROL>"), (CONTROLS, "<CONTROLS>"), (EVAL, "<EVAL>"),
                        ("/control", "<CONTROL>"), ("/controls", "<CONTROLS>"), ("/usr/src/docker_autosa", "<TOOL_ROOT>")]
        if work:
            replacements += [(work, "<WORK>"), ("/work", "<WORK>")]
        edits = "none"
        if tool == "autosa" and args.variant == "cinit":
            edits = f"controls/autosa_mm/kernel_cinit.patch; sha256={sha256(CONTROLS / 'autosa_mm/kernel_cinit.patch')}"
        header = (f"tool: {tool}\nversion: {version(tool)}\nexample: {example}\ninput_edits: {edits}\n"
                  f"command: {sanitize(shlex.join(command), replacements)}\nexit_code: {code}\n")
        write_text(out / "run.log", sanitize(header + output, replacements))
        if csim_log:
            lines = sanitize(csim_log, replacements).splitlines()
            write_text(out / "csim.log", "command: vitis_hls -f hls_script.tcl (autosa_tests/mm/hls_script.tcl)\n"
                       + "\n".join(lines[-40:]) + "\n")
        write_json(out / "check.json", {**check, "detail": sanitize(check.get("detail", ""), replacements)})
        result = {"tool": tool, "version": version(tool), "example": example, "input_edits": edits, "pipeline": pipeline,
                  "exit_code": code, "stage": stage, "builtin_check": builtin, "functional_pass": check["verdict"],
                  "max_error": check.get("max_error", ""),
                  "emitted_sha256": sha256(emitted) if emitted.is_file() else "",
                  "scope": "Upstream control, not a ForgeBench evaluation input"}
        write_json(out / "result.json", result)
        print(json.dumps(result, indent=2))
        return result["functional_pass"] == "PASS"
    finally:
        if not args.keep:
            shutil.rmtree(scratch, ignore_errors=True)


def table():
    rows = []
    for result in sorted(LOGS.glob("*_control_*/*/result.json")):
        r = json.loads(result.read_text())
        rows.append({**{k: r[k] for k in FIELDS if k in r}, "log": str(result.parent.relative_to(EVAL)) + "/run.log"})
    with TABLE.open("w", newline="") as f:
        w = csv.DictWriter(f, FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} controls -> {TABLE.relative_to(EVAL)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("tool", choices=[*SPECS, "table"])
    parser.add_argument("--variant", choices=["upstream", "cinit"], default="upstream", help="AutoSA only")
    parser.add_argument("--work", type=Path, help="tool build tree (ScaleHLS/HIDA/StreamHLS)")
    parser.add_argument("--vitis-include", type=Path)
    parser.add_argument("--out", type=Path, help="new log directory, e.g. ../tool_run_log/logs/<tool>_control_<example>/<tool>")
    parser.add_argument("--scratch", type=Path, help="parent of the temporary build directory")
    parser.add_argument("--keep", action="store_true", help="keep the temporary build directory")
    parser.add_argument("--timeout", type=int, default=900)
    args = parser.parse_args()
    if args.tool == "table":
        return table()
    if not args.out or not args.vitis_include:
        parser.error("--out and --vitis-include are required")
    if args.tool != "autosa" and not args.work:
        parser.error("--work (the tool build tree) is required for ScaleHLS/HIDA/StreamHLS")
    raise SystemExit(0 if control(args) else 1)


if __name__ == "__main__":
    main()
