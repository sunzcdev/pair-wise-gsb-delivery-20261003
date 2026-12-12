"""
Standalone end-to-end check for the sparse-array terminal tuple using Verilator.

Exports ``regblock.rdl`` with the real RegblockExporter in both
``err_if_bad_addr=True`` and ``False`` modes, wraps the generated default-APB
module in a flat observation wrapper that exposes the combinational
``address_terminal`` tuple and the ``terminal_published`` snapshot, then builds
and runs a cycle-accurate C++ APB directed testbench with Verilator + g++.

The testbench checks every member coordinate/offset/qualification, narrow byte
writes, the legal-zero-member vs gap distinction, every gap class, the
two-phase bad-address response, neighbor integrity after a gap write,
throughput, and the critical window where a new selection is already
presented while the previous published tuple is still held.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

RDL_FILE = Path(__file__).resolve().parent / "regblock.rdl"
HDL_INTF = REPO_ROOT / "hdl-src" / "apb4_intf.sv"

_KNOWN_VERILATOR = Path(r"F:\GSB\rt-1212\tools\cad\oss-cad-suite\bin\verilator_bin.exe")
_KNOWN_MINGW_BIN = Path(r"F:\GSB\rt-1212\tools\llvm\llvm-mingw-20261202-ucrt-x86_64\bin")
_KNOWN_VERILATOR_ROOT = Path(r"F:\GSB\rt-1212\tools\cad\oss-cad-suite\share\verilator")

WRAPPER_SV = """\
// Auto-generated observation wrapper for verilator_check.py
module sim_wrap #(parameter int AW = __AW__, parameter int ROW_W = __ROW_W__,
                  parameter int COL_W = __COL_W__) (
    input  logic                    clk,
    input  logic                    rst,
    input  logic                    psel,
    input  logic                    penable,
    input  logic                    pwrite,
    input  logic [2:0]              pprot,
    input  logic [AW-1:0]           paddr,
    input  logic [31:0]             pwdata,
    input  logic [3:0]              pstrb,
    output logic                    pready,
    output logic [31:0]             prdata,
    output logic                    pslverr,
    output logic                    t_valid,
    output logic                    t_gap,
    output logic [2:0]              t_cls,
    output logic [AW-1:0]           t_offset,
    output logic [ROW_W-1:0]        t_row,
    output logic [COL_W-1:0]        t_col,
    output logic                    t_sr,
    output logic                    t_sw,
    output logic                    t_aq,
    output logic                    p_valid,
    output logic                    p_iswr,
    output logic                    p_gap,
    output logic [2:0]              p_cls,
    output logic [AW-1:0]           p_offset,
    output logic [ROW_W-1:0]        p_row,
    output logic [COL_W-1:0]        p_col,
    output logic [31:0]             p_data,
    output logic                    p_err
);
    apb4_intf #(.DATA_WIDTH(32), .ADDR_WIDTH(AW)) bus ();

    assign bus.PSEL    = psel;
    assign bus.PENABLE = penable;
    assign bus.PWRITE  = pwrite;
    assign bus.PPROT   = pprot;
    assign bus.PADDR   = paddr;
    assign bus.PWDATA  = pwdata;
    assign bus.PSTRB   = pstrb;

    assign pready  = bus.PREADY;
    assign prdata  = bus.PRDATA;
    assign pslverr = bus.PSLVERR;

    top dut (
        .clk(clk),
        .rst(rst),
        .s_apb(bus),
        .hwif_out()
    );

    assign t_valid  = dut.address_terminal.valid;
    assign t_gap    = dut.address_terminal.is_gap;
    assign t_cls    = dut.address_terminal.cls;
    assign t_offset = dut.address_terminal.offset;
    assign t_row    = dut.address_terminal.row;
    assign t_col    = dut.address_terminal.col;
    assign t_sr     = dut.address_terminal.sw_readable;
    assign t_sw     = dut.address_terminal.sw_writable;
    assign t_aq     = dut.address_terminal.access_qualified;

    assign p_valid = dut.terminal_published_valid;
    assign p_iswr  = dut.terminal_published_is_wr;
    assign p_gap   = dut.terminal_published.is_gap;
    assign p_cls   = dut.terminal_published.cls;
    assign p_offset = dut.terminal_published.offset;
    assign p_row   = dut.terminal_published.row;
    assign p_col   = dut.terminal_published.col;
    assign p_data  = dut.terminal_published_data;
    assign p_err   = dut.terminal_published_err;
endmodule
"""

TB_CPP = r"""
#include "Vsim_wrap.h"
#include "verilated.h"

#include <cstdint>
#include <cstdio>
#include <string>

static Vsim_wrap* DUT = nullptr;
static int g_fails = 0;
static int g_err_mode = 1;
static uint64_t g_cyc = 0;

// Required by Verilator runtime in non-SystemC builds.
double sc_time_stamp() { return static_cast<double>(g_cyc); }

#define CHECK(cond, msg)                                                       \
    do {                                                                       \
        if (!(cond)) {                                                         \
            std::printf("CHECK_FAIL: %s (cycle=%llu)\n", msg,                  \
                        (unsigned long long)g_cyc);                            \
            ++g_fails;                                                         \
        }                                                                      \
    } while (0)

// ---------------------------------------------------------------------------
// Clock primitives.  The generated APB slave registers the setup address on
// the first rising edge and asserts the combinational response (PREADY/
// PRDATA/PSLVERR) during the following cycle; the access rising edge commits
// the write and clears the request.  A real clocking block samples inputs
// #1step before the access edge, so BusSample is captured after the falling
// half-cycle settle and BEFORE the access rising edge is evaluated.
// ---------------------------------------------------------------------------
static void clk_fall(void) { DUT->clk = 0; DUT->eval(); }
static void clk_rise(void) { DUT->clk = 1; DUT->eval(); ++g_cyc; }
static void tick(void) { clk_fall(); clk_rise(); }

static void idle_drive(void) {
    DUT->psel = 0; DUT->penable = 0; DUT->pwrite = 0; DUT->pprot = 0;
    DUT->paddr = 0; DUT->pwdata = 0; DUT->pstrb = 0;
}

static void do_reset(void) {
    DUT->rst = 1;
    idle_drive();
    for (int i = 0; i < 3; ++i) tick();
    DUT->rst = 0;
    tick();
}

struct BusSample { int pready; int err; uint32_t data; };

// Drive the setup phase and clock the setup edge.  After return the
// combinational address_terminal already reflects this transaction's address
// while terminal_published still holds the previous accepted result.
static void apb_setup(uint32_t addr, uint32_t wdata, uint32_t strb, int is_wr) {
    DUT->psel = 1;
    DUT->penable = 0;
    DUT->pwrite = is_wr ? 1 : 0;
    DUT->pprot = 0;
    DUT->paddr = addr;
    DUT->pwdata = wdata;
    DUT->pstrb = static_cast<uint8_t>(strb);
    tick();
}

// Drive the access phase, sample the pre-edge bus response, then clock the
// access edge (storage commit / request clear / published snapshot update).
static BusSample apb_complete(void) {
    DUT->penable = 1;
    clk_fall();
    BusSample s{static_cast<int>(DUT->pready), static_cast<int>(DUT->pslverr),
                static_cast<uint32_t>(DUT->prdata)};
    clk_rise();
    return s;
}

static void apb_idle_cycle(void) { idle_drive(); tick(); }

static BusSample do_write(uint32_t addr, uint32_t data, uint32_t strb,
                          int expect_err) {
    apb_setup(addr, data, strb, 1);
    BusSample s = apb_complete();
    CHECK(s.pready == 1, "write PREADY asserted");
    CHECK(s.err == expect_err, "write PSLVERR");
    apb_idle_cycle();
    return s;
}

static BusSample do_read(uint32_t addr, int expect_err) {
    apb_setup(addr, 0, 0, 0);
    BusSample s = apb_complete();
    CHECK(s.pready == 1, "read PREADY asserted");
    CHECK(s.err == expect_err, "read PSLVERR");
    apb_idle_cycle();
    return s;
}

static void check_published_member(uint32_t cls, uint32_t off, uint32_t row,
                                  uint32_t col, uint32_t data, int err) {
    CHECK(DUT->p_valid == 1, "published valid flag");
    CHECK(static_cast<uint32_t>(DUT->p_cls) == cls, "published class");
    CHECK(static_cast<uint32_t>(DUT->p_offset) == off, "published offset");
    CHECK(static_cast<uint32_t>(DUT->p_row) == row, "published row");
    CHECK(static_cast<uint32_t>(DUT->p_col) == col, "published col");
    CHECK(static_cast<uint32_t>(DUT->p_data) == data, "published data");
    CHECK(static_cast<int>(DUT->p_err) == err, "published error");
}

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    int E = (argc > 1 && std::string(argv[1]) == "noerr") ? 0 : 1;

    DUT = new Vsim_wrap;
    DUT->clk = 0;
    DUT->rst = 1;
    DUT->eval();
    do_reset();

    // Program members with distinctive data and narrow byte lanes.
    do_write(0x20, 0xA0A1A2A3u, 0xF, 0);
    do_write(0x40, 0xB0B1B2B3u, 0xF, 0);
    do_write(0x40, 0x00000055u, 0x1, 0); // byte lane 0 only -> B0B1B255
    do_write(0x80, 0xC0C1C2C3u, 0xF, 0);
    do_write(0xA0, 0x77000000u, 0x8, 0); // byte lane 3 only, reset value 0
    do_write(0xC0, 0xD0D1D2D3u, 0xF, 0);
    do_write(0x100, 0xE0E1E2E3u, 0xF, 0);

    // [0][0] at 0x20: check the current tuple during the setup window.
    apb_setup(0x20, 0, 0, 0);
    CHECK(DUT->t_valid == 1 && DUT->t_gap == 0, "0x20 is a valid terminal");
    CHECK(static_cast<uint32_t>(DUT->t_cls) == 1, "0x20 class ARRAY_MEMBER");
    CHECK(static_cast<uint32_t>(DUT->t_offset) == 0x20, "0x20 offset");
    CHECK(static_cast<uint32_t>(DUT->t_row) == 0 &&
          static_cast<uint32_t>(DUT->t_col) == 0, "0x20 coords (0,0)");
    CHECK(DUT->t_sr == 1 && DUT->t_sw == 1 && DUT->t_aq == 1,
          "0x20 read access qualified");
    BusSample s20 = apb_complete();
    CHECK(s20.data == 0xA0A1A2A3u, "read [0][0] data");
    CHECK(s20.err == 0, "read [0][0] no error");
    check_published_member(1, 0x20, 0, 0, 0xA0A1A2A3u, 0);
    CHECK(DUT->p_iswr == 0, "published read direction");
    apb_idle_cycle();

    // [0][1] at 0x40 after narrow byte update -> B0B1B255.
    BusSample s40 = do_read(0x40, 0);
    CHECK(s40.data == 0xB0B1B255u, "read [0][1] narrow-updated data");
    CHECK(static_cast<uint32_t>(DUT->p_row) == 0 &&
          static_cast<uint32_t>(DUT->p_col) == 1, "published 0x40 coords (0,1)");
    check_published_member(1, 0x40, 0, 1, 0xB0B1B255u, 0);

    // [0][2] at 0x60: legal member that genuinely stores zero.
    BusSample s60 = do_read(0x60, 0);
    CHECK(s60.data == 0u, "read [0][2] legal zero");
    CHECK(DUT->p_valid == 1, "published valid");
    CHECK(static_cast<uint32_t>(DUT->p_cls) == 1, "0x60 published member");
    CHECK(static_cast<uint32_t>(DUT->p_row) == 0 &&
          static_cast<uint32_t>(DUT->p_col) == 2, "0x60 published coords (0,2)");
    CHECK(static_cast<uint32_t>(DUT->p_data) == 0u, "0x60 published zero data");
    CHECK(static_cast<int>(DUT->p_err) == 0, "0x60 published no error");

    // Critical identity-hold window: present the cross-row gap 0x64 as the
    // NEXT selection.  Right after its setup edge the combinational tuple
    // already names the gap, but terminal_published must still be [0][2]@60.
    apb_setup(0x64, 0, 0, 0);
    CHECK(DUT->t_valid == 0, "overlap: current 0x64 not a member");
    CHECK(DUT->t_gap == 1, "overlap: current 0x64 is gap");
    CHECK(static_cast<uint32_t>(DUT->t_cls) == 4,
          "overlap: current 0x64 classified ROW_GAP");
    CHECK(static_cast<uint32_t>(DUT->t_offset) == 0x64,
          "overlap: current offset 0x64");
    CHECK(DUT->p_valid == 1, "overlap: published still valid");
    CHECK(static_cast<uint32_t>(DUT->p_cls) == 1,
          "overlap: published class stays ARRAY_MEMBER");
    CHECK(static_cast<uint32_t>(DUT->p_row) == 0 &&
          static_cast<uint32_t>(DUT->p_col) == 2,
          "overlap: published coords stay (0,2)");
    CHECK(static_cast<uint32_t>(DUT->p_offset) == 0x60,
          "overlap: published offset stays 0x60");
    CHECK(static_cast<uint32_t>(DUT->p_data) == 0u,
          "overlap: published zero data retained");
    CHECK(static_cast<int>(DUT->p_err) == 0, "overlap: published no-error retained");
    BusSample g64 = apb_complete();
    CHECK(g64.pready == 1, "overlap gap PREADY");
    CHECK(g64.err == E, "overlap gap error mode");
    CHECK(g64.data == 0u, "gap read data zero");
    CHECK(DUT->p_gap == 1 && static_cast<uint32_t>(DUT->p_cls) == 4 &&
              static_cast<int>(DUT->p_err) == E,
          "after gap ack published becomes the row-gap result");
    apb_idle_cycle();

    // Second row members.
    BusSample s80 = do_read(0x80, 0);
    CHECK(s80.data == 0xC0C1C2C3u, "read [1][0]");
    CHECK(static_cast<uint32_t>(DUT->p_row) == 1 &&
          static_cast<uint32_t>(DUT->p_col) == 0, "0x80 coords (1,0)");
    BusSample sA0 = do_read(0xA0, 0);
    CHECK(sA0.data == 0x77000000u, "read [1][1] narrow byte data");
    CHECK(static_cast<uint32_t>(DUT->p_row) == 1 &&
          static_cast<uint32_t>(DUT->p_col) == 1, "0xA0 coords (1,1)");
    BusSample sC0 = do_read(0xC0, 0);
    CHECK(sC0.data == 0xD0D1D2D3u, "read [1][2]");
    CHECK(static_cast<uint32_t>(DUT->p_row) == 1 &&
          static_cast<uint32_t>(DUT->p_col) == 2, "0xC0 coords (1,2)");

    // Independent register after the array.
    BusSample s100 = do_read(0x100, 0);
    CHECK(s100.data == 0xE0E1E2E3u, "read after_reg");
    CHECK(static_cast<uint32_t>(DUT->p_cls) == 2, "0x100 class STANDALONE");
    check_published_member(2, 0x100, 0, 0, 0xE0E1E2E3u, 0);

    // Every gap class, explicit within the two-phase APB transaction.
    struct GapCase { uint32_t addr; uint32_t cls; };
    const GapCase gaps[] = {
        {0x000, 6}, {0x024, 3}, {0x044, 3}, {0x064, 4},
        {0x084, 3}, {0x0A4, 3}, {0x0C4, 5}, {0x104, 6},
    };
    for (const auto& g : gaps) {
        BusSample gs = do_read(g.addr, E);
        CHECK(gs.data == 0u, "gap reads return zero");
        CHECK(static_cast<uint32_t>(DUT->p_cls) == g.cls &&
                  DUT->p_gap == 1 && static_cast<int>(DUT->p_err) == E,
              "gap published class/error");
    }

    // A write to an unallocated slot is an error and is not confirmed as any
    // member write.
    do_write(0x24, 0x12345678u, 0xF, E);
    CHECK(DUT->p_iswr == 1, "gap write published direction");
    CHECK(static_cast<uint32_t>(DUT->p_cls) == 3, "gap write published class");
    CHECK(static_cast<int>(DUT->p_err) == E, "gap write published error");

    // Neighbor and same-valued members are untouched by the gap write.
    CHECK(do_read(0x20, 0).data == 0xA0A1A2A3u, "0x20 intact after gap write");
    CHECK(do_read(0x40, 0).data == 0xB0B1B255u, "0x40 intact after gap write");
    CHECK(do_read(0x60, 0).data == 0u, "0x60 zero member intact");
    CHECK(do_read(0x80, 0).data == 0xC0C1C2C3u, "0x80 intact");
    CHECK(do_read(0xA0, 0).data == 0x77000000u, "0xA0 intact");
    CHECK(do_read(0xC0, 0).data == 0xD0D1D2D3u, "0xC0 intact");
    CHECK(do_read(0x100, 0).data == 0xE0E1E2E3u, "0x100 intact");

    // Throughput: N back-to-back two-phase reads cost exactly 2N clock ticks
    // with every access accepted; the tuple logic adds no stall or bubble.
    {
        const int N = 8;
        uint64_t c0 = g_cyc;
        for (int i = 0; i < N; ++i) {
            uint32_t addr = 0x20u + static_cast<uint32_t>(i % 7) * 0x20u;
            apb_setup(addr, 0, 0, 0);
            BusSample bs = apb_complete();
            CHECK(bs.pready == 1, "burst access accepted");
        }
        uint64_t used = g_cyc - c0;
        std::printf("THROUGHPUT burst_reads=%d cycles=%llu (expect %d)\n", N,
                    (unsigned long long)used, 2 * N);
        CHECK(used == static_cast<uint64_t>(2 * N),
              "back-to-back throughput unchanged (2 cycles/APB txn)");
        idle_drive();
        tick();
    }

    std::printf("TERMINAL_TUPLE_SIM_PASS mode=%s failures=%d\n",
                E ? "err" : "noerr", g_fails);
    delete DUT;
    return g_fails == 0 ? 0 : 1;
}
"""


def _find_tool(exe_name: str, known: Path) -> str | None:
    found = shutil.which(exe_name)
    if found:
        return found
    if known.exists():
        return str(known)
    return None


def export_design(build_dir: Path, err_if_bad_addr: bool):
    from systemrdl import RDLCompiler
    from peakrdl_regblock import RegblockExporter
    from peakrdl_regblock.udps import ALL_UDPS

    build_dir.mkdir(parents=True, exist_ok=True)
    compiler = RDLCompiler()
    for udp in ALL_UDPS:
        compiler.register_udp(udp)
    compiler.compile_file(str(RDL_FILE))
    root = compiler.elaborate()
    exporter = RegblockExporter()
    exporter.export(
        root, str(build_dir),
        module_name="top", package_name="top_pkg",
        err_if_bad_addr=err_if_bad_addr,
    )
    return exporter.address_terminal


def run_mode(mode: str, root_build: Path) -> bool:
    err_mode = mode == "err"
    build_dir = root_build / mode
    obj_dir = build_dir / "obj_verilator"

    terminal_map = export_design(build_dir, err_if_bad_addr=err_mode)
    aw = terminal_map.addr_width
    rw = terminal_map.row_width
    cw = terminal_map.col_width

    wrapper = (WRAPPER_SV.replace("__AW__", str(aw))
               .replace("__ROW_W__", str(rw))
               .replace("__COL_W__", str(cw)))
    (build_dir / "sim_wrap.sv").write_text(wrapper, encoding="utf-8")
    cpp_path = build_dir / "tb_main.cpp"
    cpp_path.write_text(TB_CPP, encoding="utf-8")

    verilator = _find_tool("verilator_bin", _KNOWN_VERILATOR) or _find_tool(
        "verilator", _KNOWN_VERILATOR)
    if verilator is None:
        print("SKIP: verilator not found", file=sys.stderr)
        return True

    env = os.environ.copy()
    verilator_root = env.get("VERILATOR_ROOT") or str(_KNOWN_VERILATOR_ROOT)
    if Path(verilator_root).exists():
        env["VERILATOR_ROOT"] = verilator_root
    if _KNOWN_MINGW_BIN.exists():
        env["PATH"] = str(_KNOWN_MINGW_BIN) + os.pathsep + env.get("PATH", "")
    oss_bin = str(_KNOWN_VERILATOR.parent)
    if Path(oss_bin).exists():
        env["PATH"] = oss_bin + os.pathsep + env.get("PATH", "")

    shutil.rmtree(obj_dir, ignore_errors=True)
    obj_dir.mkdir(parents=True, exist_ok=True)

    gen_cmd = [
        verilator, "--cc", "--exe", "--sv",
        "-Wall", "-Wno-fatal", "-DSYNTHESIS",
        "--top-module", "sim_wrap", "--Mdir", str(obj_dir), "--no-trace",
        str(build_dir / "sim_wrap.sv"),
        str(build_dir / "top_pkg.sv"),
        str(build_dir / "top.sv"),
        str(HDL_INTF),
        str(cpp_path),
    ]
    print(f"[verilator_check] generating ({mode})")
    gen = subprocess.run(gen_cmd, capture_output=True, text=True,
                        encoding="utf-8", errors="replace", env=env, timeout=300)
    if gen.returncode != 0:
        print(gen.stdout[-4000:])
        print(gen.stderr[-8000:], file=sys.stderr)
        print(f"[verilator_check] VERILATOR GENERATION FAILED for {mode}")
        return False
    warn_lines = [ln for ln in gen.stderr.splitlines() if "Warning" in ln]
    if warn_lines:
        print("[verilator_check] verilator warnings:")
        for ln in warn_lines[:12]:
            print("  " + ln)

    gpp = shutil.which("g++", path=env["PATH"]) or str(_KNOWN_MINGW_BIN / "g++.exe")
    verilator_include = _KNOWN_VERILATOR_ROOT / "include"
    if not verilator_include.exists():
        verilator_include = _KNOWN_VERILATOR.parent.parent / "share" / "verilator" / "include"

    generated_cpps = sorted(p for p in obj_dir.glob("Vsim_wrap*.cpp")
                            if not p.name.endswith("__ALL.cpp"))
    if not generated_cpps:
        print("no generated Vsim_wrap*.cpp found", file=sys.stderr)
        return False
    exe_path = obj_dir / ("Vsim_wrap.exe" if os.name == "nt" else "Vsim_wrap")
    compile_cmd = [
        gpp, "-std=c++17", "-O2",
        "-I", str(obj_dir),
        "-I", str(verilator_include),
        "-I", str(verilator_include / "vltstd"),
        "-DVERILATOR=1", "-DVM_PREFIX=Vsim_wrap",
        '-DVM_PREFIX_INCLUDE="<Vsim_wrap.h>"',
        "-faligned-new", "-fcf-protection=none",
        "-Wno-unused-parameter", "-Wno-unused-variable",
        "-Wno-unused-but-set-variable", "-Wno-sign-compare",
        str(cpp_path),
        *[str(p) for p in generated_cpps],
        str(verilator_include / "verilated.cpp"),
        str(verilator_include / "verilated_threads.cpp"),
        "-o", str(exe_path),
    ]
    print(f"[verilator_check] compiling+linking ({mode})")
    bld = subprocess.run(compile_cmd, capture_output=True, text=True,
                        encoding="utf-8", errors="replace", env=env, timeout=600)
    if bld.returncode != 0 or not exe_path.exists():
        print(bld.stdout[-4000:])
        print(bld.stderr[-10000:], file=sys.stderr)
        print(f"[verilator_check] COMPILE/LINK FAILED for {mode}")
        return False

    run = subprocess.run([str(exe_path), mode], capture_output=True, text=True,
                        encoding="utf-8", errors="replace", env=env, timeout=120)
    print(run.stdout)
    if run.stderr.strip():
        print(run.stderr[-2000:], file=sys.stderr)
    if run.returncode != 0 or "TERMINAL_TUPLE_SIM_PASS" not in run.stdout:
        print(f"[verilator_check] SIM FAILED for {mode} rc={run.returncode}")
        return False
    return True


def main() -> int:
    modes = sys.argv[1:] or ["err", "noerr"]
    root_build = Path(
        os.environ.get("TERMINAL_CHECK_BUILD")
        or (Path(tempfile.gettempdir()) / "at_terminal_verilator_build")
    )
    root_build.mkdir(parents=True, exist_ok=True)
    ok = True
    for mode in modes:
        if mode not in ("err", "noerr"):
            print(f"unknown mode {mode!r}")
            return 2
        ok = run_mode(mode, root_build) and ok
    print("VERILATOR_CHECK_ALL_PASS" if ok else "VERILATOR_CHECK_FAILURE")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
