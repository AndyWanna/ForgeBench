"""ForgeBench -> HLSFactory example: generate one design, expand it with OptDSL, synthesize, implement, aggregate.

    python run_example.py --work-dir WORK                        # all steps (needs vitis_hls and vivado on PATH)
    python run_example.py --work-dir WORK --stop-after synth     # no Vivado implementation
    python run_example.py --work-dir WORK --stop-after frontend  # no vendor tools needed

Steps: (1) `forgebench generate` the GPT transformer block of the modularization suite (Table 10, program
gpt_transformer_p1) in ap_fixed<32,10>, with loop labels (--loop-labels); (2) add the four files in overlay/ (hlsfactory.toml, dataset_hls.tcl,
dataset_hls_ip_export.tcl, opt_template.tcl) to make it an HLSFactory design; (3) OptDSLFrontend writes one copy per
design point with its opt.tcl; (4) VitisHLSSynthFlow runs C synthesis on each; (5) VitisHLSImplFlow and
VitisHLSImplReportFlow run Vivado place and route on --impl-points of them (the point without directives and the
fastest others by csynth latency) and extract their reports; (6) DataAggregatorXilinx writes
WORK/forgebench.csv, and WORK/summary.csv lists the design points with their results.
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
REPO = HERE.parent.parent
CONFIG = REPO / "designs" / "configs" / "modular_designs" / "llm" / "gpt_transformer_p1.json"
DATA_TYPE = "fixed<32,10>"
DATASET = "forgebench"
SYNTH_COLS = ["latency_worst_cycles", "resources_lut_used", "resources_ff_used", "resources_dsp_used", "resources_bram_used"]


def write_summary(work):
    """WORK/summary.csv: one row per design point (its directives, the csynth estimates and, if implemented, the
    post-route data HLSFactory extracted), sorted by name. Unlike the aggregated CSV it has no design ids or run times."""
    points = sorted(p for p in (work / f"{DATASET}__opt").iterdir() if p.is_dir())
    impl, impl_cols = {}, []
    for d in points:
        fp = d / "data_implementation.json"
        if fp.is_file():
            impl[d.name] = {k: v for k, v in json.loads(fp.read_text()).items() if isinstance(v, (int, float, str))}
            impl_cols = sorted(set(impl_cols) | set(impl[d.name]))
    rows = []
    for d in points:
        fp = d / "data_hls.json"
        hls = json.loads(fp.read_text()) if fp.is_file() else {}
        directives = [ln.strip() for ln in (d / "opt.tcl").read_text().splitlines() if ln.strip()]
        rows.append([d.name, " ; ".join(directives)] + [hls.get(c, "") for c in SYNTH_COLS]
                    + [impl.get(d.name, {}).get(c, "") for c in impl_cols])
    with open(work / "summary.csv", "w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["design_point", "directives"] + ["synthesis__" + c for c in SYNTH_COLS]
                   + ["implementation__" + c for c in impl_cols])
        w.writerows(rows)
    print(f"wrote {work / 'summary.csv'} ({len(rows)} rows, {len(impl)} implemented)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work-dir", type=Path, required=True)
    ap.add_argument("--config", type=Path, default=CONFIG, help="ForgeBench JSON config (default: gpt_transformer_p1)")
    ap.add_argument("--stop-after", choices=["frontend", "synth", "impl"], default="impl")
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--impl-points", type=int, default=4,
                    help="design points to implement: the one without directives and the fastest others by csynth latency")
    ap.add_argument("--synth-timeout-min", type=float, default=60.0)
    ap.add_argument("--impl-timeout-min", type=float, default=480.0)
    args = ap.parse_args()

    work = args.work_dir.resolve()
    if work.exists():
        shutil.rmtree(work)
    base_dir = work / "base" / DATASET
    base_dir.mkdir(parents=True)

    # 1. ForgeBench: JSON config -> top.cpp / top.h / tb_top.cpp / run_hls.tcl
    config = args.config.resolve()
    subprocess.run([sys.executable, "-m", "forgebench.cli", "generate", str(config), "-o", str(base_dir),
                    "--data-type", DATA_TYPE, "--loop-labels"], check=True, cwd=work)
    design_dir = base_dir / config.stem

    # 2. HLSFactory design = generated sources + manifest + Tcl entry points + OptDSL template
    for f in sorted((HERE / "overlay").iterdir()):
        shutil.copy(f, design_dir / f.name)
    base = DesignDataset.from_dir(DATASET, base_dir)
    print(f"[1-2] base dataset: {[d.name for d in base.designs]}")

    # 3. OptDSL design-space expansion (full enumeration; the variants go to WORK/<DATASET>__opt/)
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
    from hlsfactory.flow_vitis import VitisHLSImplFlow, VitisHLSImplReportFlow, VitisHLSSynthFlow
    designs = VitisHLSSynthFlow().execute_multiple_designs(designs, n_jobs=args.jobs, timeout=args.synth_timeout_min * 60)
    print(f"[4] synthesized: {len(designs)}")

    # 5. Vivado implementation of each synthesized design point, then report extraction
    if args.stop_after == "impl":
        def latency(d):
            return json.loads((d.dir / "data_hls.json").read_text())["latency_worst_cycles"]
        ranked = sorted(designs, key=lambda d: (bool((d.dir / "opt.tcl").read_text().strip()), latency(d), d.name))
        chosen = ranked[:args.impl_points]
        print(f"[5] implementing {len(chosen)} of {len(designs)}: {[d.name for d in chosen]}")
        impl_flow, report_flow = VitisHLSImplFlow(), VitisHLSImplReportFlow()
        # At the pinned HLSFactory commit these two classes read self.log_execution_time but never set it
        # (AttributeError after the tool has finished); the other flows default it to True.
        impl_flow.log_execution_time = report_flow.log_execution_time = True
        implemented = impl_flow.execute_multiple_designs(chosen, n_jobs=args.jobs, timeout=args.impl_timeout_min * 60)
        reported = report_flow.execute_multiple_designs(implemented, n_jobs=args.jobs)
        print(f"[5] implemented: {len(implemented)}, reports extracted: {len(reported)}")

    # 6. Aggregate data_design.json / data_hls.json / data_implementation.json / execution data of every design point
    from hlsfactory.data_packaging import DataAggregatorXilinx
    agg = DataAggregatorXilinx()
    data = agg.gather_multiple_designs(sorted(designs, key=lambda d: d.name))
    agg.aggregated_data_to_csv_file(data, work / f"{DATASET}.csv")
    print(f"[6] wrote {work / (DATASET + '.csv')} ({len(data)} rows)")
    write_summary(work)


if __name__ == "__main__":
    main()
