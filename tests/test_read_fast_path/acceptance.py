"""
End-to-end acceptance harness for case ``rdl-read-fanin-fast-path`` (GSB 76860).

It exercises the segmented fast/slow read path implemented in
``peakrdl_regblock``:

1. Exports the canonical fixture (four small read-only fast registers at
   0x0..0xC and a 32-register high-fan-in array at 0x100..0x17F with an unused
   gap) in three configurations:
     - ``flat``      : legacy all-fast direct mux (retime_read_fanin=False)
     - ``uniform``   : legacy uniform one-cycle fanin retiming (True)
     - ``segmented`` : new read_slow_region mode (fast 0-cycle / slow +1)
2. Builds a cycle-accurate Verilator simulation with ``fast_path_tb.cpp`` and
   checks, from the trace:
     - the small fast group keeps zero-latency, one-result-per-cycle reads;
     - the slow region runs at +1 cycle with full throughput;
     - mixed adjacent fast/slow/illegal sequences return data and error bound
       to the exact request and in request order;
     - illegal addresses return error=1 and data=0, never a neighbour's value.
3. Runs the Yosys logic-depth comparison in ``timing_check`` (>=25% shorter).
4. Checks that enlarging the unused address span does not grow the region
   partition/tracker storage, and that the legacy latency table is unchanged.

Run directly with the workspace interpreter:

    .venv\\Scripts\\python.exe tests\\test_read_fast_path\\acceptance.py
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Dict, List, Optional, Tuple

HERE = pathlib.Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from timing_check import run_timing_check  # noqa: E402

RDL_FILE = HERE / "regblock.rdl"
TB_CPP = HERE / "fast_path_tb.cpp"
APB_TB_CPP = HERE / "apb_tb.cpp"

CAD_ROOT = pathlib.Path(os.environ.get(
    "GSB_CAD_ROOT", r"F:\GSB\rt-1212\tools\cad\oss-cad-suite"))
VERILATOR_BIN = os.environ.get("VERILATOR_BIN") or str(CAD_ROOT / "bin" / "verilator_bin.exe")
VERILATOR_ROOT = pathlib.Path(os.environ.get(
    "VERILATOR_ROOT_DIR", str(CAD_ROOT / "share" / "verilator")))
MINGW_BIN = pathlib.Path(
    r"F:\GSB\rt-1212\tools\llvm\llvm-mingw-20261202-ucrt-x86_64\bin")

FAST_REGS: Dict[int, int] = {
    0x00: 0xF0000001,
    0x04: 0xF0000002,
    0x08: 0xF0000004,
    0x0C: 0xF0000008,
}
SLOW_BASE = 0x100
N_SLOW = 32
SLOW_REG_ADDRS = {SLOW_BASE + 4 * i: i for i in range(N_SLOW)}
SLOW_REGION = (0x100, 0x17F)

REQ_RE = re.compile(r"^REQ (\d+) (\d+) (\d+) ([0-9a-fA-F]+)\s*$")
T_RE = re.compile(r"^T (\d+) (\d+) (\d+) ([0-9a-fA-F]+) (\d+) (\d+) (\d+)\s*$")
PHASE_RE = re.compile(r"^PHASE (\w+) cyc=(\d+)\s*$")


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

def export_variant(outdir: pathlib.Path, mode: str,
                   slow_base: int = SLOW_BASE, cpuif_cls=None) -> object:
    from systemrdl import RDLCompiler
    from peakrdl_regblock import RegblockExporter, ReadPathRegion
    from peakrdl_regblock.udps import ALL_UDPS
    from peakrdl_regblock.cpuif.passthrough import PassthroughCpuif

    outdir.mkdir(parents=True, exist_ok=True)
    compiler = RDLCompiler()
    for udp in ALL_UDPS:
        compiler.register_udp(udp)
    compiler.compile_file(str(RDL_FILE))
    top = compiler.elaborate(parameters={"N_SLOW": N_SLOW, "SLOW_BASE": slow_base})

    kwargs = dict(
        module_name="regblock",
        package_name="regblock_pkg",
        cpuif_cls=cpuif_cls or PassthroughCpuif,
        err_if_bad_addr=True,
    )
    if mode == "flat":
        pass
    elif mode == "uniform":
        kwargs["retime_read_fanin"] = True
    elif mode == "segmented":
        hi = slow_base + 4 * (N_SLOW - 1) + 3
        kwargs["read_slow_region"] = ReadPathRegion(slow_base, hi)
    elif mode == "segmented_far":
        hi = slow_base + 4 * (N_SLOW - 1) + 3
        kwargs["read_slow_region"] = ReadPathRegion(slow_base, hi)
    else:
        raise ValueError(mode)

    exporter = RegblockExporter()
    exporter.export(top, str(outdir), **kwargs)
    return exporter


# ---------------------------------------------------------------------------
# Verilator build + run
# ---------------------------------------------------------------------------

def _tool_env() -> Dict[str, str]:
    env = dict(os.environ)
    paths = [str(MINGW_BIN), str(CAD_ROOT / "bin")]
    env["PATH"] = os.pathsep.join(paths) + os.pathsep + env.get("PATH", "")
    env["VERILATOR_ROOT"] = str(VERILATOR_ROOT)
    return env


def _run(cmd: List[str], cwd: pathlib.Path, env: Dict[str, str],
         timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True,
                          text=True, timeout=timeout)


def build_trace_sim(sv_dir: pathlib.Path, build_root: pathlib.Path,
                    tag: str, tb_cpp: Optional[pathlib.Path] = None) -> pathlib.Path:
    tb_cpp = tb_cpp or TB_CPP
    bd = build_root / f"vobj_{tag}"
    bd.mkdir(parents=True, exist_ok=True)
    env = _tool_env()

    gen = _run([
        VERILATOR_BIN, "--cc", "--exe", "--sv", "-Wno-fatal",
        "--top-module", "regblock", "--Mdir", str(bd),
        str(tb_cpp), str(sv_dir / "regblock_pkg.sv"),
        str(sv_dir / "regblock.sv"),
    ], cwd=bd, env=env, timeout=300)
    if gen.returncode != 0:
        raise RuntimeError(f"verilator generation failed ({tag}):\n"
                           f"{gen.stdout[-2000:]}\n{gen.stderr[-2000:]}")

    includer = VERILATOR_ROOT / "bin" / "verilator_includer"
    cpp_parts = [
        "Vregblock.cpp",
        "Vregblock___024root__0.cpp",
        "Vregblock___024root__Slow.cpp",
        "Vregblock___024root__0__Slow.cpp",
        "Vregblock__Syms__Slow.cpp",
    ]
    cpp_parts = [p for p in cpp_parts if (bd / p).exists()]
    all_cpp = bd / "Vregblock__ALL.cpp"
    with all_cpp.open("w", encoding="utf-8") as fh:
        inc = subprocess.run([sys.executable, str(includer),
                              "-DVL_INCLUDE_OPT=include", *cpp_parts],
                             cwd=str(bd), env=env, stdout=fh,
                             stderr=subprocess.PIPE, text=True, timeout=120)
    if inc.returncode != 0:
        raise RuntimeError(f"verilator_includer failed: {inc.stderr[-1500:]}")

    inc_include = str(VERILATOR_ROOT / "include")
    vltstd = str(VERILATOR_ROOT / "include" / "vltstd")
    common_flags = ["-Os", "-std=c++17", "-I.", f"-I{inc_include}",
                    f"-I{vltstd}", "-DVERILATOR=1",
                    '-DVM_PREFIX_INCLUDE="<Vregblock.h>"', "-DVM_PREFIX=Vregblock"]
    gxx = "g++"

    def compile_obj(src: pathlib.Path, obj: pathlib.Path,
                    extra: Optional[List[str]] = None) -> None:
        cmd = [gxx, *common_flags, *(extra or []), "-c", "-o", str(obj), str(src)]
        proc = _run(cmd, cwd=bd, env=env, timeout=300)
        if proc.returncode != 0:
            raise RuntimeError(f"g++ compile failed {src.name}:\n"
                               f"{proc.stdout[-1500:]}\n{proc.stderr[-2500:]}")

    compile_obj(VERILATOR_ROOT / "include" / "verilated.cpp", bd / "verilated.o")
    compile_obj(VERILATOR_ROOT / "include" / "verilated_threads.cpp",
                bd / "verilated_threads.o")
    compile_obj(all_cpp, bd / "Vregblock__ALL.o")
    compile_obj(tb_cpp, bd / "tb_trace.o", extra=[f"-I{bd}"])

    exe = build_root / f"trace_{tag}.exe"
    link = _run([gxx, "-Os", "-o", str(exe),
                str(bd / "tb_trace.o"), str(bd / "Vregblock__ALL.o"),
                str(bd / "verilated.o"), str(bd / "verilated_threads.o")],
               cwd=bd, env=env, timeout=300)
    if link.returncode != 0:
        raise RuntimeError(f"link failed ({tag}):\n{link.stdout[-1500:]}\n{link.stderr[-2500:]}")
    return exe


def run_sim(exe: pathlib.Path, timeout: int = 120) -> str:
    proc = subprocess.run([str(exe)], capture_output=True, text=True, timeout=timeout)
    out = proc.stdout + "\n" + proc.stderr
    if proc.returncode != 0 and "TRACE_DONE" not in proc.stdout:
        raise RuntimeError(f"simulation exited {proc.returncode}:\n{out[-3000:]}")
    return proc.stdout


def lint_generated(sv_dir: pathlib.Path) -> None:
    env = _tool_env()
    proc = _run([VERILATOR_BIN, "--lint-only", "-sv", "-Wno-fatal",
                 "--top-module", "regblock",
                 str(sv_dir / "regblock_pkg.sv"), str(sv_dir / "regblock.sv")],
                cwd=sv_dir, env=env, timeout=240)
    if proc.returncode != 0:
        raise RuntimeError(f"Verilator lint failed:\n{proc.stdout[-2000:]}\n{proc.stderr[-2000:]}")


def run_apb_check(root: pathlib.Path) -> Dict[str, object]:
    """End-to-end check through the default-style APB4 flattened CPUIF."""
    from peakrdl_regblock.cpuif.apb4 import APB4_Cpuif_flattened

    apb_dir = root / "apb_seg"
    export_variant(apb_dir, "segmented", cpuif_cls=APB4_Cpuif_flattened)
    exe = build_trace_sim(apb_dir, root, "apb", tb_cpp=APB_TB_CPP)
    proc = subprocess.run([str(exe)], capture_output=True, text=True, timeout=240)
    out = proc.stdout
    bad = [ln for ln in out.splitlines()
           if "MISMATCH" in ln or "APB_CHECK_FAIL" in ln or "APB_FAIL" in ln]
    ok = proc.returncode == 0 and "APB_PASS" in out and not bad
    tail = "\n".join(out.splitlines()[-6:])
    return {"ok": ok, "returncode": proc.returncode, "failures": bad, "tail": tail}


# ---------------------------------------------------------------------------
# Trace parsing / golden model
# ---------------------------------------------------------------------------

def expected_read(addr: int) -> Tuple[int, int]:
    if addr in FAST_REGS:
        return FAST_REGS[addr], 0
    if addr in SLOW_REG_ADDRS:
        # The trace TB programs slow reg i with 0x5A000000 + i.
        return 0x5A000000 + SLOW_REG_ADDRS[addr], 0
    # Anything else is an unmapped/illegal address -> error, data zero.
    return 0, 1


def parse_trace(text: str):
    phases: List[Tuple[str, int]] = []
    reqs: List[Tuple[int, int, int, int]] = []
    t_records: List[Tuple[int, int, int, int, int, int, int]] = []
    trace_done = None
    for line in text.splitlines():
        m = PHASE_RE.match(line)
        if m:
            phases.append((m.group(1), int(m.group(2))))
            continue
        m = REQ_RE.match(line)
        if m:
            reqs.append((int(m.group(1)), int(m.group(2)),
                         int(m.group(3)), int(m.group(4), 16)))
            continue
        m = T_RE.match(line)
        if m:
            t_records.append(tuple(int(x) if i != 3 else int(x, 16)
                                   for i, x in enumerate(m.groups())))  # type: ignore
            continue
        if line.startswith("TRACE_DONE cycles="):
            trace_done = int(line.rsplit("=", 1)[1])
    return phases, reqs, t_records, trace_done


def _phase_intervals(phases, trace_done: Optional[int]):
    intervals = {}
    for i, (name, start) in enumerate(phases):
        if i + 1 < len(phases):
            end = phases[i + 1][1]
        else:
            end = trace_done if trace_done is not None else start + 100000
        intervals[name] = (start, end)
    return intervals


def analyze_trace(mode: str, stdout: str) -> Dict[str, object]:
    phases, reqs, t_records, trace_done = parse_trace(stdout)
    intervals = _phase_intervals(phases, trace_done)
    errors: List[str] = []
    phase_stats: Dict[str, object] = {}

    for phase_name in ("fast_burst", "slow_burst", "mixed"):
        if phase_name not in intervals:
            errors.append(f"{mode}: missing phase {phase_name}")
            continue
        lo, hi = intervals[phase_name]
        phase_reqs = [r for r in reqs if lo <= r[1] < hi and r[2] == 0]
        rsps = [(c, e, d) for (c, ack, e, d, _w, _sr, _sw) in t_records
                if lo <= c < hi and ack == 1]

        if len(rsps) != len(phase_reqs):
            errors.append(
                f"{mode}/{phase_name}: {len(phase_reqs)} requests but "
                f"{len(rsps)} responses; req_cycles="
                f"{[r[1] for r in phase_reqs]} rsp_cycles={[r[0] for r in rsps]}")

        deltas: List[int] = []
        for k, req in enumerate(phase_reqs):
            _id, rc, _wr, addr = req
            if k >= len(rsps):
                break
            sc, rerr, rdata = rsps[k]
            exp_data, exp_err = expected_read(addr)
            deltas.append(sc - rc)
            if rerr != exp_err or rdata != exp_data:
                errors.append(
                    f"{mode}/{phase_name}#{k} addr=0x{addr:03x} req_cyc={rc}: "
                    f"got data=0x{rdata:08x} err={rerr}, expected "
                    f"data=0x{exp_data:08x} err={exp_err}")

        req_cycles = [r[1] for r in phase_reqs]
        rsp_cycles = [r[0] for r in rsps]
        consecutive_req = req_cycles == list(range(req_cycles[0], req_cycles[-1] + 1)) \
            if req_cycles else True
        consecutive_rsp = rsp_cycles == list(range(rsp_cycles[0], rsp_cycles[-1] + 1)) \
            if rsp_cycles else True

        stats = {
            "n_requests": len(phase_reqs),
            "n_responses": len(rsps),
            "deltas": deltas,
            "req_cycles": req_cycles,
            "rsp_cycles": rsp_cycles,
            "consecutive_requests": consecutive_req,
            "consecutive_responses": consecutive_rsp,
        }

        # Latency / throughput contract per mode and phase.
        if mode == "flat":
            if phase_name in ("fast_burst", "slow_burst") and deltas and \
                    any(d != 0 for d in deltas):
                errors.append(f"{mode}/{phase_name}: expected zero latency, "
                              f"got deltas={deltas}")
        elif mode == "uniform":
            if phase_name in ("fast_burst", "slow_burst") and deltas and \
                    any(d != 1 for d in deltas):
                errors.append(f"{mode}/{phase_name}: expected uniform +1, "
                              f"got deltas={deltas}")
        elif mode == "segmented":
            if phase_name == "fast_burst" and deltas and any(d != 0 for d in deltas):
                errors.append(f"segmented/fast_burst: small group must stay "
                             f"zero-latency, got deltas={deltas}")
            if phase_name == "slow_burst" and deltas and any(d != 1 for d in deltas):
                errors.append(f"segmented/slow_burst: slow region must be +1, "
                               f"got deltas={deltas}")
        if phase_name in ("fast_burst", "slow_burst") and not consecutive_rsp:
            errors.append(f"{mode}/{phase_name}: responses not one-per-cycle "
                          f"(gaps in {rsp_cycles})")

        phase_stats[phase_name] = stats

    return {"ok": not errors, "errors": errors, "phases": phase_stats}


# ---------------------------------------------------------------------------
# Resource scaling + legacy compatibility
# ---------------------------------------------------------------------------

def check_resource_scaling(root: pathlib.Path) -> Dict[str, object]:
    seg_dir = root / "seg"
    far_dir = root / "far"
    export_variant(far_dir, "segmented_far", slow_base=0x10000)

    def read_array_depths(sv_path: pathlib.Path):
        text = sv_path.read_text(encoding="utf-8")
        bins_c = re.search(r"logic \[31:0\] slow_bin_c \[(\d+)\]", text)
        bins_rt = re.search(r"logic \[31:0\] slow_bin_rt \[(\d+)\]", text)
        track = re.search(r"localparam int SEG_TRACK_DEPTH = (\d+);", text)
        aw = re.search(r"localparam logic \[(\d+)-1:0\] SEG_SLOW_LO", text)
        slow_lo = re.search(r"SEG_SLOW_LO = (\d+)'h([0-9a-fA-F]+)", text)
        addr_width = re.search(r"module regblock[\s\S]*?input wire \[(\d+):0\] s_cpuif_addr",
                               text)
        return {
            "bin_c_depth": int(bins_c.group(1)) if bins_c else None,
            "bin_rt_depth": int(bins_rt.group(1)) if bins_rt else None,
            "track_depth": int(track.group(1)) if track else None,
            "seg_slow_lo_literal": slow_lo.group(2) if slow_lo else None,
            "addr_width_bits": int(addr_width.group(1)) + 1 if addr_width else None,
        }

    near = read_array_depths(seg_dir / "regblock.sv")
    far = read_array_depths(far_dir / "regblock.sv")
    errors = []
    for key in ("bin_c_depth", "bin_rt_depth", "track_depth"):
        if near[key] != far[key]:
            errors.append(f"staging {key} grew with unused address span: "
                          f"near={near[key]} far={far[key]}")
    if near["bin_c_depth"] != 8 or near["track_depth"] != 4:
        errors.append(f"unexpected staging geometry near={near}")
    if far["addr_width_bits"] != 17 or far["seg_slow_lo_literal"] != "10000":
        errors.append(f"far layout not what expected: {far}")
    return {"ok": not errors, "errors": errors, "near": near, "far": far}


def check_external_composition(root: pathlib.Path) -> Dict[str, object]:
    """
    Segmented mode must also render/lint when the design contains external
    regs/blocks/mems (their separate comb mux and ack path stay independent
    of the internal tracker).  Uses the repository's rich external fixture and
    places the slow region around the internal register inside the nested
    addrmap at 0x2000.
    """
    rdl = REPO_ROOT / "tests" / "test_external" / "regblock.rdl"
    out = root / "seg_external"
    try:
        from systemrdl import RDLCompiler
        from peakrdl_regblock import RegblockExporter, ReadPathRegion
        from peakrdl_regblock.udps import ALL_UDPS
        from peakrdl_regblock.cpuif.passthrough import PassthroughCpuif

        out.mkdir(parents=True, exist_ok=True)
        compiler = RDLCompiler()
        for udp in ALL_UDPS:
            compiler.register_udp(udp)
        compiler.compile_file(str(rdl))
        top = compiler.elaborate()
        exporter = RegblockExporter()
        exporter.export(
            top, str(out), module_name="regblock", package_name="regblock_pkg",
            cpuif_cls=PassthroughCpuif, err_if_bad_addr=True,
            read_slow_region=ReadPathRegion(0x2000, 0x201F))
        lint_generated(out)
        return {"ok": True}
    except Exception as error:  # noqa: BLE001 - reported as a check failure
        return {"ok": False, "error": f"{type(error).__name__}: {error}"}


def check_legacy_latency_table() -> Dict[str, object]:
    import contextlib
    import io
    from systemrdl import RDLCompiler
    from peakrdl_regblock import RegblockExporter
    from peakrdl_regblock.udps import ALL_UDPS

    design = ("addrmap top { reg {field {sw=rw; hw=r;} field_value[31:0];} "
              "data_reg[%d] @ 0x0; };")
    groups: Dict[str, Dict[str, int]] = {}
    with tempfile.TemporaryDirectory(prefix="rdl_legacy_") as td:
        for count in (1, 32):
            groups[str(count)] = {}
            for retimed in (False, True):
                src = pathlib.Path(td) / f"d_{count}_{retimed}.rdl"
                src.write_text(design % count, encoding="utf-8")
                compiler = RDLCompiler()
                for udp in ALL_UDPS:
                    compiler.register_udp(udp)
                compiler.compile_file(str(src))
                top = compiler.elaborate()
                exporter = RegblockExporter()
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    exporter.export(top, td, retime_read_fanin=retimed)
                groups[str(count)][str(retimed)] = exporter.ds.min_read_latency
    expected = {"1": {"False": 0, "True": 0},
                "32": {"False": 0, "True": 1}}
    ok = groups == expected
    return {"ok": ok, "observed": groups, "expected": expected}


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def run_quick(keep_dir: Optional[pathlib.Path] = None) -> Dict[str, object]:
    root = keep_dir or pathlib.Path(tempfile.mkdtemp(prefix="rdl_fast_path_quick_"))
    root.mkdir(parents=True, exist_ok=True)
    summary: Dict[str, object] = {"ok": False, "root": str(root), "checks": {}}
    seg_dir = root / "seg"
    export_variant(seg_dir, "segmented")
    lint_generated(seg_dir)
    exe = build_trace_sim(seg_dir, root, "seg")
    stdout = run_sim(exe)
    analysis = analyze_trace("segmented", stdout)
    summary["checks"]["segmented_trace"] = analysis
    summary["ok"] = bool(analysis["ok"])
    return summary


def run_all(keep: bool = False) -> Dict[str, object]:
    root = pathlib.Path(tempfile.mkdtemp(prefix="rdl_fast_path_all_"))
    summary: Dict[str, object] = {"ok": False, "root": str(root), "checks": {}}
    try:
        seg_dir = root / "seg"
        export_variant(seg_dir, "segmented")
        lint_generated(seg_dir)
        exe = build_trace_sim(seg_dir, root, "seg")
        summary["checks"]["segmented_trace"] = analyze_trace("segmented", run_sim(exe))
        summary["checks"]["apb4_segmented"] = run_apb_check(root)

        for mode in ("flat", "uniform"):
            d = root / mode
            export_variant(d, mode)
            exe = build_trace_sim(d, root, mode)
            summary["checks"][f"{mode}_trace"] = analyze_trace(mode, run_sim(exe))

        summary["checks"]["timing"] = run_timing_check(workdir=root / "timing")
        summary["checks"]["resource_scaling"] = check_resource_scaling(root)
        summary["checks"]["external_composition"] = check_external_composition(root)
        summary["checks"]["legacy_latency_table"] = check_legacy_latency_table()

        ok = True
        for name, result in summary["checks"].items():
            if isinstance(result, dict) and result.get("ok") is False:
                ok = False
        timing = summary["checks"]["timing"]
        if isinstance(timing, dict) and not timing.get("meets_25pct_reduction"):
            ok = False
        summary["ok"] = ok
        return summary
    finally:
        if not keep and summary.get("ok"):
            shutil.rmtree(root, ignore_errors=True)


def main() -> int:
    quick = "--quick" in sys.argv
    keep = "--keep" in sys.argv
    result = run_quick() if quick else run_all(keep=keep)
    print(json.dumps(result, indent=2, default=str))
    if not result.get("ok"):
        print("ACCEPTANCE_FAILED", file=sys.stderr)
        return 1
    print("ACCEPTANCE_PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

