"""
Quantitative timing check for the rdl-read-fanin-fast-path acceptance case.

Compares the longest combinational logic level of the 32-register high-fan-in
readback mux in two equivalent models that mirror the generated RTL topology:

* ``mux_flat``  -- the untuned monolithic if-chain mux (legacy
  ``retime_read_fanin=False`` behaviour).
* ``mux_seg``   -- the region-local partitioned mux with one retiming cut,
  exactly the structure emitted by
  ``peakrdl_regblock/readback/templates/readback_segmented.sv`` for the slow
  region (7-bit region address split 4/3 -> 8 bins, low-bit compare per bin).

Yosys synthesizes both and a small netlist graph analysis counts the longest
combinational path between sequential boundaries.  The acceptance requirement
is that the tuned critical depth is at least 25% shorter than the untuned one
(ratio <= 0.75).
"""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import tempfile
from typing import Dict, Optional, Tuple

CAD_ROOT = pathlib.Path(
    os.environ.get("GSB_CAD_ROOT", r"F:\GSB\rt-1212\tools\cad\oss-cad-suite")
)
YOSYS = os.environ.get("YOSYS_BIN") or str(CAD_ROOT / "bin" / "yosys.exe")

FLAT_SV = r"""
module mux_flat (
    input wire clk, input wire rst,
    input wire [8:0] addr,
    input wire we, input wire [4:0] waddr, input wire [31:0] wdata,
    output logic [31:0] data
);
    logic [31:0] regs [32];
    always_ff @(posedge clk) begin
        if (rst) for (int i=0;i<32;i++) regs[i] <= '0;
        else if (we) regs[waddr] <= wdata;
    end
    always_comb begin
        logic [31:0] v;
        v = '0;
        for (int i0=0;i0<32;i0++) begin
            if (addr == 9'h100 + (9)'(i0) * 9'h4)
                v[31:0] = regs[i0];
        end
        data = v;
    end
endmodule
"""

SEG_SV = r"""
module mux_seg (
    input wire clk, input wire rst,
    input wire [8:0] rd_mux_addr,
    input wire we, input wire [4:0] waddr, input wire [31:0] wdata,
    output logic [31:0] slow_data_s
);
    localparam int BINS = 8;
    logic [31:0] regs [32];
    always_ff @(posedge clk) begin
        if (rst) for (int i=0;i<32;i++) regs[i] <= '0;
        else if (we) regs[waddr] <= wdata;
    end

    function automatic [3:0] seg_sl(input [6:0] a);
        seg_sl = a[3:0];
    endfunction
    function automatic [2:0] seg_sh(input [6:0] a);
        seg_sh = a[6:4];
    endfunction

    logic [6:0] seg_slow_addr;
    assign seg_slow_addr = 7'(rd_mux_addr - 9'h100);

    logic [31:0] slow_bin_c [BINS];
    always_comb begin
        automatic logic [31:0] slow_bin_var [BINS];
        for (int i=0;i<BINS;i++) slow_bin_var[i] = '0;
        for (int i0=0;i0<32;i0++) begin
            if (seg_sl(seg_slow_addr) == seg_sl(7'((9'h100 + (9)'(i0)*9'h4) - 256)))
                slow_bin_var[seg_sh(7'((9'h100 + (9)'(i0)*9'h4) - 256))][31:0] = regs[i0];
        end
        slow_bin_c = slow_bin_var;
    end

    logic [31:0] slow_bin_rt [BINS];
    logic [6:0] slow_addr_rt;
    always_ff @(posedge clk) begin
        if (rst) begin
            for (int i=0;i<BINS;i++) slow_bin_rt[i] <= '0;
            slow_addr_rt <= '0;
        end else begin
            slow_bin_rt <= slow_bin_c;
            slow_addr_rt <= seg_slow_addr;
        end
    end

    assign slow_data_s = slow_bin_rt[seg_sh(slow_addr_rt)];
endmodule
"""


def _longest_combo_depth(netlist_json: pathlib.Path, top: str) -> Tuple[int, int]:
    mod = json.loads(netlist_json.read_text(encoding="utf-8"))["modules"][top]
    roots = {b for pi in mod.get("ports", {}).values()
             if pi.get("direction") == "input" for b in pi.get("bits", [])}
    rev: Dict[int, list] = {}
    for cell in mod["cells"].values():
        ct, conn = cell["type"], cell["connections"]
        if ct.startswith("$_DFF") or ct.startswith("$dff") or ct.startswith("$adff"):
            for port in ("Q", "QN"):
                for b in conn.get(port, []):
                    roots.add(b)
            continue
        outs = [b for port in ("Y", "Q") if port in conn for b in conn[port]]
        if not outs:
            continue
        ins = [b for port, bits in conn.items() if port not in ("Y", "Q")
               for b in bits]
        for o in outs:
            for i in ins:
                rev.setdefault(o, []).append((i, 1))

    memo: Dict[int, int] = {}

    def depth(n: int, stack: frozenset) -> int:
        if n in memo:
            return memo[n]
        if n in stack:
            return -10 ** 9
        best = 0 if n in roots else -10 ** 9
        for src, w in rev.get(n, []):
            d = depth(src, stack | {n})
            if d >= 0:
                best = max(best, w + d)
        memo[n] = best
        return best

    all_nodes = list(rev) + list(roots)
    return max([depth(n, frozenset()) for n in all_nodes] + [0]), len(mod["cells"])


def _synth_depth(work: pathlib.Path, sv_name: str, top: str, sv_text: str,
                yosys: str) -> Dict[str, int]:
    d = work / top
    d.mkdir(parents=True, exist_ok=True)
    (d / sv_name).write_text(sv_text, encoding="utf-8")
    net = d / "netlist.json"
    script = d / "run.ys"
    script.write_text(
        f"read_verilog -sv {sv_name}\n"
        f"hierarchy -top {top}\nproc\nopt\nmemory\nopt\n"
        f"synth -top {top} -flatten\nwrite_json netlist.json\n",
        encoding="ascii")
    env = dict(os.environ)
    cad_bin = str(CAD_ROOT / "bin")
    env["PATH"] = cad_bin + os.pathsep + env.get("PATH", "")
    proc = subprocess.run([yosys, "-q", "-s", str(script)], cwd=d, env=env,
                          capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        raise RuntimeError(f"yosys failed for {top}:\n{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}")
    depth, n_cells = _longest_combo_depth(net, top)
    return {"critical_depth": depth, "cells": n_cells}


def run_timing_check(yosys: Optional[str] = None,
                     workdir: Optional[pathlib.Path] = None) -> Dict[str, object]:
    yosys = yosys or YOSYS
    if not pathlib.Path(yosys).exists() and shutil.which(yosys) is None:
        raise FileNotFoundError(f"yosys not found at {yosys}")
    own_work = workdir is None
    work = pathlib.Path(workdir) if workdir else pathlib.Path(
        tempfile.mkdtemp(prefix="rdl_fast_path_timing_"))
    try:
        flat = _synth_depth(work, "mux_flat.sv", "mux_flat", FLAT_SV, yosys)
        seg = _synth_depth(work, "mux_seg.sv", "mux_seg", SEG_SV, yosys)
    finally:
        if own_work:
            shutil.rmtree(work, ignore_errors=True)
    flat_depth = int(flat["critical_depth"])
    seg_depth = int(seg["critical_depth"])
    ratio = seg_depth / flat_depth if flat_depth else 1.0
    return {
        "flat_critical_depth": flat_depth,
        "segmented_critical_depth": seg_depth,
        "ratio": round(ratio, 4),
        "reduction_fraction": round(1.0 - ratio, 4),
        "meets_25pct_reduction": ratio <= 0.75,
        "flat_cells": flat["cells"],
        "segmented_cells": seg["cells"],
    }


if __name__ == "__main__":
    print(json.dumps(run_timing_check(), indent=2))

