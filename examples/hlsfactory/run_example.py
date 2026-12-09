"""ForgeBench -> HLSFactory example: generate one design, expand it with OptDSL, synthesize, aggregate.

    python run_example.py --work-dir WORK                    # all steps (needs vitis_hls on PATH)
    python run_example.py --work-dir WORK --stop-after frontend   # no vendor tools needed

Steps: (1) `forgebench generate` the committed GEMM example config; (2) add the three files in overlay/
(hlsfactory.toml, dataset_hls.tcl, opt_template.tcl) to make it an HLSFactory design; (3) OptDSLFrontend
writes one copy per design point with its opt.tcl; (4) VitisHLSSynthFlow runs C synthesis on each;
(5) DataAggregatorXilinx writes WORK/forgebench_example.csv, and WORK/summary.csv lists the design points with their estimates.
"""
import argparse
import csv
import json
import shutil
import subprocess
import sys
from pathlib import Path

from hlsfactory.framework import DesignDataset
from hlsfactory.opt_dsl_frontend import OptDSLFrontend

HERE = Path(__file__).resolve().parent
DATASET = "forgebench_example"


SUMMARY_COLS = ["latency_worst_cycles", "clock_period", "resources_lut_used", "resources_ff_used", "resources_dsp_used",
                "resources_bram_used"]


def write_summary(work):
    """WORK/summary.csv: one row per design point (its directives and the csynth estimates HLSFactory extracted), sorted by
    name. Unlike the aggregated CSV (random design ids, run times) it is the same on every run with the same Vitis HLS."""
    rows = []
    for d in sorted((work / f"{DATASET}__opt").iterdir()):
        hls = json.loads((d / "data_hls.json").read_text())
        directives = [ln.strip() for ln in (d / "opt.tcl").read_text().splitlines() if ln.strip()]
        rows.append([d.name, " ; ".join(directives)] + [hls[c] for c in SUMMARY_COLS])
    with open(work / "summary.csv", "w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["design_point", "directives"] + SUMMARY_COLS)
        w.writerows(rows)
    print(f"[5] wrote {work / 'summary.csv'} ({len(rows)} rows)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, required=True, help="ForgeBench JSON config")
    ap.add_argument("--work-dir", type=Path, required=True)
    ap.add_argument("--stop-after", choices=["frontend", "synth"], default="synth")
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--timeout-min", type=float, default=30.0)
    args = ap.parse_args()

    work = args.work_dir.resolve()
    if work.exists():
        shutil.rmtree(work)
    base_dir = work / "base" / DATASET
    base_dir.mkdir(parents=True)

    # 1. ForgeBench: JSON config -> top.cpp / top.h / tb_top.cpp / run_hls.tcl
    subprocess.run([sys.executable, "-m", "forgebench.cli", "generate", str(args.config.resolve()), "-o", str(base_dir)],
                   check=True, cwd=work)
    design_dir = base_dir / args.config.stem

    # 2. HLSFactory design = generated sources + manifest + Tcl entry point + OptDSL template
    for f in sorted((HERE / "overlay").iterdir()):
        shutil.copy(f, design_dir / f.name)
    base = DesignDataset.from_dir(DATASET, base_dir)
    print(f"[1-2] base dataset: {[d.name for d in base.designs]}")

    # 3. OptDSL design-space expansion (full enumeration; the variants move to WORK/<DATASET>__opt/)
    frontend = OptDSLFrontend(work)
    expanded = frontend.execute_multiple_design_datasets_fine_grained_parallel(
        {DATASET: base}, True, lambda name: f"{name}__opt", n_jobs=1)[f"{DATASET}__opt"]
    designs = sorted(expanded.designs, key=lambda d: d.name)
    print(f"[3] OptDSL design points: {len(designs)}")
    listing = []
    for d in designs:
        directives = [ln for ln in (d.dir / "opt.tcl").read_text().splitlines() if ln.strip()]
        listing.append({"design": d.name, "directives": directives})
        print(f"    {d.name}: {len(directives)} directive(s)")
        for ln in directives:
            print(f"        {ln}")
    (work / "design_points.json").write_text(json.dumps(listing, indent=2) + "\n")
    if args.stop_after == "frontend":
        return

    # 4. Vitis HLS C synthesis, one run per design point
    from hlsfactory.flow_vitis import VitisHLSSynthFlow
    synth = VitisHLSSynthFlow()            # finds vitis_hls on PATH
    designs = synth.execute_multiple_designs(designs, n_jobs=args.jobs, timeout=args.timeout_min * 60)

    # 5. Aggregate data_design.json / data_hls.json / execution data of every design point
    from hlsfactory.data_packaging import DataAggregatorXilinx
    agg = DataAggregatorXilinx()
    data = agg.gather_multiple_designs(sorted(designs, key=lambda d: d.name))
    agg.aggregated_data_to_csv_file(data, work / f"{DATASET}.csv")
    print(f"[5] wrote {work / (DATASET + '.csv')} ({len(data)} rows)")
    write_summary(work)


if __name__ == "__main__":
    main()
