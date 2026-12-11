"""Edge-case and robustness tests for the segmented fast/slow read path.

Covers exporter-level validation, option interactions and Verilator lint of
the generated SystemVerilog for configurations that the cycle-accurate
acceptance harness does not exercise.

Run with:
    .venv\\Scripts\\python.exe -m pytest tests\\test_read_fast_path\\test_segmented_edge_cases.py -q
"""
import pathlib
import re
import shutil
import subprocess
import sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from systemrdl import RDLCompiler  # noqa: E402
from systemrdl.messages import RDLCompileError  # noqa: E402

from peakrdl_regblock import RegblockExporter, ReadPathRegion  # noqa: E402
from peakrdl_regblock.udps import ALL_UDPS  # noqa: E402

CAD_ROOT = pathlib.Path(r"F:\GSB\rt-1212\tools\cad\oss-cad-suite")
VERILATOR_BIN = CAD_ROOT / "bin" / "verilator_bin.exe"

MIXED_RDL = """
addrmap top {
    reg {
        regwidth = 32;
        field { sw = r; hw = na; } value[31:0] = 0xC0FFEE01;
    } fast_ro @ 0x00;
    reg {
        regwidth = 32;
        field { sw = rw; hw = na; } value[31:0] = 0;
    } fast_rw[2] @ 0x10;
    reg {
        regwidth = 32;
        field { sw = rw; hw = na; } value[31:0] = 0;
    } slow_data[16] @ 0x100;
};
"""

WIDE_BUFFERED_RDL = """
addrmap top {
    reg {
        regwidth = 64;
        accesswidth = 32;
        field { sw = r; hw = na; } value[63:0] = 0x123456789ABCDEF0;
    } wide_slow[8] @ 0x100;
    reg {
        regwidth = 32;
        field { sw = rw; hw = na; } value[31:0] = 0;
    } fast_reg @ 0x0;
};
"""


def compile_rdl(text, tmp_path):
    tmp_path = pathlib.Path(tmp_path)
    tmp_path.mkdir(parents=True, exist_ok=True)
    rdl = tmp_path / "design.rdl"
    rdl.write_text(text, encoding="utf-8")
    compiler = RDLCompiler()
    for udp in ALL_UDPS:
        compiler.register_udp(udp)
    compiler.compile_file(str(rdl))
    return compiler.elaborate()


def do_export(tmp_path, rdl_text=MIXED_RDL, **kwargs):
    from peakrdl_regblock.cpuif.apb4 import APB4_Cpuif_flattened
    top = compile_rdl(rdl_text, tmp_path)
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    exporter = RegblockExporter()
    kwargs.setdefault("module_name", "regblock")
    kwargs.setdefault("package_name", "regblock_pkg")
    kwargs.setdefault("cpuif_cls", APB4_Cpuif_flattened)
    exporter.export(top, str(out), **kwargs)
    return exporter, out


def lint(out):
    if not VERILATOR_BIN.exists():
        pytest.skip("Verilator not available")
    import os
    env = dict(os.environ)
    env["VERILATOR_ROOT"] = str(CAD_ROOT / "share" / "verilator")
    proc = subprocess.run(
        [str(VERILATOR_BIN), "--lint-only", "-sv", "-Wno-fatal",
         "--top-module", "regblock",
         str(out / "regblock_pkg.sv"), str(out / "regblock.sv")],
        capture_output=True, text=True, timeout=240, env=env)
    assert proc.returncode == 0, proc.stdout[-2000:] + proc.stderr[-2000:]


def test_region_precedence_over_uniform_retiming(tmp_path):
    """read_slow_region wins over retime_read_fanin and disables it."""
    exporter, out = do_export(
        tmp_path,
        retime_read_fanin=True,
        read_slow_region=(0x100, 0x13F),
    )
    assert exporter.ds.read_path_active
    assert exporter.ds.retime_read_fanin is False
    # Segmented structures present, legacy two-stage structures absent
    text = (out / "regblock.sv").read_text(encoding="utf-8")
    assert "slow_bin_rt" in text
    assert "readback_data_rt" not in text
    lint(out)


def test_region_with_response_retiming(tmp_path):
    """Segmented path composes with the optional output retiming stage."""
    exporter, out = do_export(
        tmp_path,
        retime_read_response=True,
        read_slow_region=(0x100, 0x13F),
    )
    assert exporter.ds.read_response_latency == 2
    assert exporter.ds.min_read_latency == 1
    lint(out)


def test_region_covering_all_registers(tmp_path):
    """Fast mux may be empty: every register is inside the slow region."""
    exporter, out = do_export(tmp_path, read_slow_region=(0x0, 0x1FF))
    assert exporter.ds.read_path_active
    lint(out)


def test_region_covering_no_registers(tmp_path):
    """Slow mux may be empty: region only spans unused address space."""
    exporter, out = do_export(tmp_path, read_slow_region=(0x180, 0x1BF))
    assert exporter.ds.read_path_active
    lint(out)


def test_region_with_bad_rw_errors(tmp_path):
    exporter, out = do_export(
        tmp_path,
        err_if_bad_addr=True,
        err_if_bad_rw=True,
        read_slow_region=(0x100, 0x13F),
    )
    assert exporter.ds.read_path_active
    lint(out)


def test_region_with_wide_registers(tmp_path):
    """Wide (sub-word accessed) registers inside the slow region."""
    exporter, out = do_export(
        tmp_path, rdl_text=WIDE_BUFFERED_RDL,
        read_slow_region=(0x100, 0x13F),
    )
    assert exporter.ds.read_path_active
    lint(out)


def test_region_partial_register_overlap_rejected(tmp_path):
    """A region that cuts through a register/array is a fatal error."""
    top = compile_rdl(MIXED_RDL, tmp_path)
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    with pytest.raises(RDLCompileError):
        RegblockExporter().export(
            top, str(out), module_name="regblock", package_name="regblock_pkg",
            read_slow_region=(0x104, 0x13F),
        )


def test_region_beyond_address_width_rejected(tmp_path):
    top = compile_rdl(MIXED_RDL, tmp_path)
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    with pytest.raises(RDLCompileError):
        RegblockExporter().export(
            top, str(out), module_name="regblock", package_name="regblock_pkg",
            read_slow_region=(0x100, 0x1FFFF),
        )


def test_invalid_region_spec_rejected(tmp_path):
    with pytest.raises(ValueError):
        ReadPathRegion(0x200, 0x100)
    with pytest.raises(ValueError):
        ReadPathRegion(-4, 0x100)
    with pytest.raises(ValueError):
        ReadPathRegion(0x100, 0x200, latency=2)
    with pytest.raises(TypeError):
        ReadPathRegion("0x100", "0x200")


def test_single_register_design(tmp_path):
    """Tiny maps still work when a slow region is designated."""
    rdl = ("addrmap top { reg { field {sw=rw; hw=r;} f[31:0]; } "
           "only_reg @ 0x0; };")
    exporter, out = do_export(tmp_path, rdl_text=rdl, read_slow_region=(0x0, 0x3))
    assert exporter.ds.read_path_active
    lint(out)


@pytest.mark.parametrize("cpuif_name", [
    "apb3", "apb4", "avalon", "axi4lite", "obi", "wishbone", "passthrough",
])
def test_all_cpuifs_render_and_lint(tmp_path, cpuif_name):
    """The segmented read path composes with every bundled CPU interface."""
    from peakrdl_regblock.cpuif.apb3 import APB3_Cpuif_flattened
    from peakrdl_regblock.cpuif.apb4 import APB4_Cpuif_flattened
    from peakrdl_regblock.cpuif.avalon import Avalon_Cpuif_flattened
    from peakrdl_regblock.cpuif.axi4lite import AXI4Lite_Cpuif_flattened
    from peakrdl_regblock.cpuif.obi import OBI_Cpuif_flattened
    from peakrdl_regblock.cpuif.passthrough import PassthroughCpuif
    from peakrdl_regblock.cpuif.wishbone import Wishbone_Cpuif_flattened
    cpuif_cls = {
        "apb3": APB3_Cpuif_flattened,
        "apb4": APB4_Cpuif_flattened,
        "avalon": Avalon_Cpuif_flattened,
        "axi4lite": AXI4Lite_Cpuif_flattened,
        "obi": OBI_Cpuif_flattened,
        "wishbone": Wishbone_Cpuif_flattened,
        "passthrough": PassthroughCpuif,
    }[cpuif_name]
    exporter, out = do_export(
        tmp_path,
        cpuif_cls=cpuif_cls,
        err_if_bad_addr=True,
        read_slow_region=(0x100, 0x13F),
    )
    assert exporter.ds.read_path_active
    lint(out)


def test_no_latches_and_staging_bounded(tmp_path):
    """Structural properties: no latches, staging sized by region not span."""
    _, near = do_export(tmp_path / "near", read_slow_region=(0x100, 0x13F))
    near_text = (near / "regblock.sv").read_text(encoding="utf-8")
    # No latch inference constructs: every always_comb in the readback block
    # assigns defaults before conditionals (checked by lint already); also
    # ensure no 'always_latch' snuck in.
    assert "always_latch" not in near_text

    # Enlarging the address space around the same region must not grow the
    # slow partition or tracker storage.
    _, far = do_export(
        tmp_path / "far",
        address_width=20,
        read_slow_region=(0x100, 0x13F),
    )
    far_text = (far / "regblock.sv").read_text(encoding="utf-8")

    def depths(text):
        bins = re.search(r"slow_bin_c \[(\d+)\]", text)
        track = re.search(r"SEG_TRACK_DEPTH = (\d+)", text)
        return bins.group(1), track.group(1)

    assert depths(near_text) == depths(far_text)
