# ForgeBench -> HLSFactory example

Passes one generated ForgeBench design to [HLSFactory](https://github.com/sharc-lab/HLSFactory): OptDSL expands it into
6 design points, Vitis HLS synthesizes each, and HLSFactory aggregates the results into one CSV.

| File | Role |
|---|---|
| `overlay/hlsfactory.toml` | HLSFactory design manifest: names the design and the Tcl script of `VitisHLSSynthFlow` |
| `overlay/dataset_hls.tcl` | Vitis HLS entry point: the generated `run_hls.tcl` settings plus `source opt.tcl` |
| `overlay/opt_template.tcl` | OptDSL template: array partitioning of `acc_out` in `gemm_ijk` (2 x 3 = 6 points) |
| `run_example.py` | generate -> overlay -> OptDSL -> Vitis synthesis -> CSV |
| `expected_output/design_points.json` | the 6 design points and their directives (deterministic, no tools needed) |
| `expected_output/summary.csv` | the 6 design points with the csynth estimates HLSFactory extracted (table below) |
| `expected_output/forgebench_example.csv` | HLSFactory's aggregated CSV of that run (`DataAggregatorXilinx`); its design ids and run times differ on every run |

HLSFactory is pinned to commit `54c47eab1dca67b5e96d1e3383c4e90af3be38fa` (2026-10-21, package version 1.1.0;
not on PyPI; needs Python >= 3.12).

```bash
pip install -e .                                                       # ForgeBench, from the repository root
pip install "hlsfactory @ git+https://github.com/sharc-lab/HLSFactory@54c47eab1dca67b5e96d1e3383c4e90af3be38fa"

# no vendor tools: generate the design and enumerate the design points (seconds)
python examples/hlsfactory/run_example.py --config designs/configs/examples/gemm/gemm_96x512x128_vitis.json \
    --work-dir _hlsfactory_work --stop-after frontend
diff _hlsfactory_work/design_points.json examples/hlsfactory/expected_output/design_points.json

# full run: 6 Vitis HLS C-synthesis runs (vitis_hls on PATH)
python examples/hlsfactory/run_example.py --config designs/configs/examples/gemm/gemm_96x512x128_vitis.json \
    --work-dir _hlsfactory_work --jobs 2
diff _hlsfactory_work/summary.csv examples/hlsfactory/expected_output/summary.csv
```

## Expected output

Run of 2026-12-09: Vitis HLS 2024.1.2, `xczu9eg-ffvb1156-2-e`, 10 ns, Python 3.12.9, 6 C-synthesis runs at `--jobs 2`.
All 6 succeed; `summary.csv`:

| `acc_out` partition (cyclic) | Latency (cycles) | LUT | FF | DSP | BRAM_18K |
|---|---|---|---|---|---|
| none (generated design) | 2,072,321 | 36,145 | 20,595 | 384 | 218 |
| dim 2 factor 2 | 3,645,185 | 39,917 | 36,295 | 384 | 214 |
| dim 2 factor 4 | 2,072,321 | 36,145 | 20,595 | 384 | 218 |
| dim 1 factor 6 | 3,645,185 | 40,551 | 34,381 | 384 | 210 |
| dim 1 factor 6, dim 2 factor 2 | 3,645,185 | 40,551 | 34,381 | 384 | 210 |
| dim 1 factor 6, dim 2 factor 4 | 2,072,321 | 37,261 | 18,385 | 384 | 234 |

The 6 points give 4 distinct results. Without a directive Vitis HLS already infers `array_partition type=cyclic factor=4
dim=2` for `acc_out` from the pipeline pragma (message HLS 214-270), so "dim 2 factor 4" is the generated design; with only
"dim 1 factor 6" it adds factor 2 on dimension 2 itself, which is the fifth row. Factor 2 on dimension 2 is too little for
the unroll factor 4 of the innermost loop (II violation, HLS 200-885), hence the longer latency.

## Scope

- One design, C synthesis only (no C simulation, co-simulation or implementation of the design points).
- The template uses array partitioning only. OptDSL loop directives (`loop_opt`: pipeline / unroll) address a loop by its
  label, and the generated code has no loop labels; its loop pragmas come from the JSON config instead.
- HLSFactory is AGPL-3.0 and is installed as a dependency, not copied here. Its repository also ships a `forgebench`
  dataset of designs from an earlier ForgeBench release; this example does not use it.
