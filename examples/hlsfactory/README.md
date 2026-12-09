# ForgeBench -> HLSFactory example

Passes one generated ForgeBench design to [HLSFactory](https://github.com/sharc-lab/HLSFactory): its OptDSL frontend adds
array-partition, unroll and pipeline directives (32 design points), Vitis HLS synthesizes every point, Vivado implements four
of them, and HLSFactory aggregates the results into one CSV. The two files of the paper's HLSFactory figure are
`overlay/opt_template.tcl` and `overlay/hlsfactory.toml`.

The design is `gpt_transformer_p1`, the GPT transformer block of the LLaMA/GPT case of the modularization suite
(`designs/configs/modular_designs/llm/gpt_transformer_p1.json`), in `ap_fixed<32,10>`, generated with `--loop-labels`.
Apart from the loop labels it is the committed source `designs/hls/modular_designs/llm/gpt_transformer_p1/top.cpp`.

| File | Role |
|---|---|
| `overlay/opt_template.tcl` | OptDSL template: array partitioning of `FF_weights_1` and `BRAM_MLP_1` (factors 1, 2, 4, 8), unroll (none, 2, 4, 8) and pipeline (off, on) of `loop_5` of the first feed-forward matrix product: 4 x 4 x 2 = 32 points |
| `overlay/hlsfactory.toml` | HLSFactory design manifest: names the design and the Tcl scripts of `VitisHLSSynthFlow` and `VitisHLSImplFlow` |
| `overlay/dataset_hls.tcl` | Vitis HLS C synthesis: the generated `run_hls.tcl` settings plus `source opt.tcl` |
| `overlay/dataset_hls_ip_export.tcl` | Vivado implementation of the synthesized design (`export_design -flow impl`) |
| `run_example.py` | generate -> overlay -> OptDSL -> C synthesis -> implementation -> CSV |
| `expected_output/design_points.json` | the 32 design points and their directives (deterministic, no tools needed) |
| `expected_output/summary.csv` | the 32 design points with the csynth estimates and, for the four implemented ones, the post-route data HLSFactory extracted |
| `expected_output/forgebench.csv` | HLSFactory's aggregated CSV of that run (`DataAggregatorXilinx`); its design ids and run times differ on every run |

HLSFactory is pinned to commit `54c47eab1dca67b5e96d1e3383c4e90af3be38fa` (2026-10-21, package version 1.1.0; not on PyPI;
needs Python >= 3.12).

```bash
pip install -e .                                                       # ForgeBench, from the repository root
pip install "hlsfactory @ git+https://github.com/sharc-lab/HLSFactory@54c47eab1dca67b5e96d1e3383c4e90af3be38fa"

# no vendor tools: generate the design and enumerate the design points (seconds)
python examples/hlsfactory/run_example.py --work-dir _hlsfactory_work --stop-after frontend
diff _hlsfactory_work/design_points.json examples/hlsfactory/expected_output/design_points.json

# 32 Vitis HLS C-synthesis runs, about 70 s each (vitis_hls on PATH)
python examples/hlsfactory/run_example.py --work-dir _hlsfactory_work --jobs 4 --stop-after synth

# everything: the 32 C-synthesis runs, then Vivado implementation of 4 points, 67-74 min each (vivado on PATH)
python examples/hlsfactory/run_example.py --work-dir _hlsfactory_work --jobs 4
diff _hlsfactory_work/summary.csv examples/hlsfactory/expected_output/summary.csv
```

The work directory of the full run is about 11 GB.

## Expected output

Run of 2026-12-09: Vitis HLS / Vivado 2024.1.2, `xczu9eg-ffvb1156-2-e`, 10 ns, Python 3.12.9, `--jobs 4`.
All 32 points synthesize; Vitis HLS applies every directive (no HLS 200-1986 warning in any log).

C-synthesis latency in cycles (`summary.csv`; the point without directives is 80,712 cycles, 270,203 LUT, 698 DSP):

| Array partition factor | no unroll | unroll 2 | unroll 4 | unroll 8 |
|---|---|---|---|---|
| 1 (none) | 80,712 | 64,328 | 56,136 | 52,302 |
| 2 | 113,481 | 64,329 | 64,329 | 64,593 |
| 4 | 113,481 | 97,096 | 56,137 | 56,399 |
| 8 | 113,481 | 97,096 | 72,520 | 52,303 |

The 32 points give 16 distinct results: the pipeline directive changes nothing, because Vitis HLS already pipelines this
innermost loop by itself (HLS 214-376). Partitioning the two arrays without unrolling the loop makes the design slower
(113,481 cycles).

`run_example.py` implements `--impl-points` points (default 4): the one without directives and the fastest others by csynth
latency. In this run (all meet timing):

| Design point | csynth latency (cycles) | Total LUTs | FFs | DSP | WNS (ns) | Power (W) |
|---|---|---|---|---|---|---|
| no directives | 80,712 | 212,625 | 165,598 | 706 | 1.310 | 5.296 |
| unroll 8 | 52,302 | 214,477 | 166,107 | 734 | 1.091 | 5.406 |
| unroll 8 + pipeline (same hardware as the row above) | 52,302 | 214,477 | 166,107 | 734 | 1.091 | 5.406 |
| partition 8 + unroll 8 | 52,303 | 219,211 | 168,204 | 734 | 1.139 | 5.472 |

## Notes

- **Loop labels.** OptDSL loop directives address a loop as `function/label`. The generators emit unlabeled loops, and Vitis
  HLS 2024.1.2 does not accept its automatic loop names (`VITIS_LOOP_<line>_<n>`) as a directive target, so the example
  generates the design with `forgebench generate --loop-labels`, which labels every loop `loop_<n>` per function and changes
  nothing else.
- **Upstream bug worked around.** At the pinned commit `VitisHLSImplFlow` and `VitisHLSImplReportFlow` read
  `self.log_execution_time` without setting it and raise `AttributeError` after the tool has finished; `run_example.py` sets
  the attribute on both objects. In the run above this was hit after the four Vivado runs had completed: the report
  extraction, the aggregation and `summary.csv` were then produced from that work directory with the same HLSFactory
  classes, without repeating the synthesis and implementation runs.
- **Scope.** One design; C synthesis of every point and implementation of four. No C simulation or co-simulation of the
  design points: the directives do not change the source, whose C simulation is the Table 10 verification of this program.
- HLSFactory is AGPL-3.0 and is installed as a dependency, not copied here. Its repository also ships a `forgebench`
  dataset of designs from an earlier ForgeBench release; this example does not use it.
