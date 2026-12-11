# Segmented fast/slow read path (`rdl-read-fanin-fast-path`, GSB 76860)

This directory contains the acceptance fixture and checks for the segmented
readback feature added to `peakrdl_regblock`.

## Problem

A block can contain a small group of short-path read-only registers together
with one large address region whose readback fan-in (many registers/fields)
makes the combinational read mux the timing-critical path. The legacy
`retime_read_fanin=True` option inserts one retiming stage for **every** read,
so the small group also pays one extra cycle and the staging bins are sized by
the global address partition.

## New interface

`RegblockExporter().export(..., read_slow_region=(lo, hi))` (or a
`peakrdl_regblock.ReadPathRegion`) designates the inclusive byte-address range
of the high-fan-in "slow" side:

* addresses **outside** the region keep the original zero-latency direct mux
  (the small register group returns one result per accepted cycle);
* addresses **inside** the region use a region-local partitioned read mux with
  a retiming cut, adding one response cycle and substantially shortening the
  critical combinational path;
* a small fixed-depth in-order response merger/tracker serves responses in
  request order and binds each `{data, err}` pair to its own request. Mixed
  adjacent fast/slow accesses, interleaved illegal addresses and pipelined
  bursts cannot swap data/error or pick up a neighbouring register value;
* tracker depth is a small constant (4) and the slow partition depth is derived
  from the region's own span (8 bins for the 32-register fixture), so moving
  the region to a high base or enlarging unused address space does not allocate
  address-sized storage;
* the generated RTL is latch-free (all `always_comb` blocks assign defaults;
  sequential state has synchronous reset).

The legacy configurations are unchanged: `retime_read_fanin=False` is the
all-fast path and `retime_read_fanin=True` is the uniform one-cycle wait.
The CLI exposes the new mode as `--rt-read-slow-region LO:HI`
(e.g. `--rt-read-slow-region 0x100:0x17F`).

## Files

* `regblock.rdl` -- canonical fixture: four read-only fast registers at
  `0x0..0xC` with distinct reset constants and a 32-register RW array at
  `0x100..0x17F`, separated by an unused gap.
* `fast_path_tb.cpp` -- cycle-accurate Verilator trace testbench for the
  flat passthrough CPUIF. Samples at the pre-edge phase so zero-latency reads
  are observed on the request cycle and one-stage reads on request+1.
* `rw_sequence_tb.cpp` -- directed cycle-accurate check of read/write
  interleavings: a slow response followed immediately by a short read, a write
  presented right after a read (stalled exactly one cycle, then accepted), and
  illegal addresses inside/outside the slow region terminating with
  `err=1,data=0` rather than a neighbour's value.
* `apb_tb.cpp` -- APB4-flattened master BFM covering the default-style CPUIF,
  including APB word-address alignment.
* `timing_check.py` -- Yosys synthesis + netlist logic-depth comparison of the
  untuned 32-register mux versus the partitioned/retimed slow mux.
* `acceptance.py` -- end-to-end harness: exports `flat`, `uniform` and
  `segmented` variants, builds/runs the Verilator traces, checks ordering,
  identity, latency and throughput, runs the timing comparison, the resource
  scaling check and the legacy latency table.
* `test_fast_path_acceptance.py` -- pytest entry running the segmented
  passthrough Verilator check (skips if Verilator/g++ are unavailable).
* `test_rw_sequence.py` -- pytest entry for `rw_sequence_tb.cpp`.
* `test_segmented_edge_cases.py` -- exporter-level edge cases: option
  precedence (`read_slow_region` over `retime_read_fanin`), composition with
  `retime_read_response`, empty fast/slow muxes, wide registers, all bundled
  CPU interfaces, region validation errors, and staging-geometry invariance
  under address-space enlargement.

## Running

```powershell
# Full evidence suite (Verilator + Yosys; uses the prepared GSB tool bundle)
.venv\Scripts\python.exe tests\test_read_fast_path\acceptance.py

# Pytest entry (segmented passthrough check only)
.venv\Scripts\python.exe -m pytest tests\test_read_fast_path\test_fast_path_acceptance.py -q
```

Observed results on the reference environment:

* fast burst (16 reads of the 4 small registers): every response on the request
  cycle, consecutive cycles (0 extra latency, full throughput);
* slow burst (32 reads): every response exactly request+1, consecutive cycles;
* 16-item mixed fast/slow/illegal sequence: 16/16 responses match the originating
  address data and error, in order; illegal addresses return `err=1,data=0`;
* APB4-flattened sequence (program 32 regs, read fast/slow/illegal/mixed):
  `APB_PASS`;
* Yosys longest combinational depth of the 32-register mux: 37 levels untuned
  vs 16 levels tuned (56.8% shorter; requirement is >= 25%);
* moving the slow region from `0x100` (9-bit address) to `0x10000` (17-bit)
  leaves the partition bins (8) and tracker depth (4) unchanged;
* legacy `ds.min_read_latency` table is exactly
  `{1: {False:0, True:0}, 32: {False:0, True:1}}`.