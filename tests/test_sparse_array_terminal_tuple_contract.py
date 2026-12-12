"""
Generator-level contract for the sparse 2-D array terminal tuple (question
``rdl-array-terminal-tuple`` / UID 76900).

The canonical design places six members of ``sparse_reg[2][3]`` at byte
offsets 32/64/96/128/160/192 with a 32-byte stride and an independent
``after_reg`` at 256.  The tests pin down:

* the two real array indices, the actual relative offset and the SW access
  qualification of every terminal, independently queryable through
  ``exporter.address_terminal``;
* the meaning of the first/last valid members, the inter-column slots, the
  cross-row unallocated slot, the array-to-object gap and the later
  independent register;
* comparator-only generated RTL whose size follows the member count and does
  not grow with a 16x enlarged logical address space;
* correct full index width for dense one-dimensional arrays;
* the opt-out switch and unchanged bad-address response path;
* an end-to-end Verilator simulation (when the toolchain is present) that
  checks narrow writes, zero-vs-gap distinction, the published-snapshot hold
  across a later same-low-address selection and unchanged throughput.

This module only depends on the Python generator for the fast checks, so it
runs in the lightweight verification environment without a simulator.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from systemrdl import RDLCompiler

from peakrdl_regblock import RegblockExporter
from peakrdl_regblock.udps import ALL_UDPS


TEST_DIR = Path(__file__).parent / "test_sparse_array_terminal_tuple"
RDL_PATH = TEST_DIR / "regblock.rdl"
VERILATOR_RUNNER = TEST_DIR / "verilator_check.py"

# Exact design used by the batch's initial structural probe for UID 76900.
PROBE_RDL = """
addrmap top { reg {regwidth=32; field {sw=rw; hw=r;} payload[31:0];}
    sparse_reg[2][3] @ 32 += 32;
    reg {regwidth=32; field {sw=rw; hw=r;} flag[31:0];} after_reg @ 256; };
"""

EXPECTED_ENTRIES = [
    ("top.sparse_reg[0][0]", 0x20, (0, 0)),
    ("top.sparse_reg[0][1]", 0x40, (0, 1)),
    ("top.sparse_reg[0][2]", 0x60, (0, 2)),
    ("top.sparse_reg[1][0]", 0x80, (1, 0)),
    ("top.sparse_reg[1][1]", 0xA0, (1, 1)),
    ("top.sparse_reg[1][2]", 0xC0, (1, 2)),
    ("top.after_reg", 0x100, ()),
]

EXPECTED_GAPS = [
    (0x00, 0x1F, "AT_CLASS_OUTSIDE"),
    (0x24, 0x3F, "AT_CLASS_ARRAY_GAP"),
    (0x44, 0x5F, "AT_CLASS_ARRAY_GAP"),
    (0x64, 0x7F, "AT_CLASS_ROW_GAP"),
    (0x84, 0x9F, "AT_CLASS_ARRAY_GAP"),
    (0xA4, 0xBF, "AT_CLASS_ARRAY_GAP"),
    (0xC4, 0xFF, "AT_CLASS_OBJECT_GAP"),
    (0x104, 0x1FF, "AT_CLASS_OUTSIDE"),
]


def export_rdl(rdl_text_or_path, output_dir: Path, **kwargs):
    output_dir.mkdir(parents=True, exist_ok=True)
    compiler = RDLCompiler()
    for udp in ALL_UDPS:
        compiler.register_udp(udp)
    if isinstance(rdl_text_or_path, Path):
        compiler.compile_file(str(rdl_text_or_path))
    else:
        rdl_file = output_dir / "design.rdl"
        rdl_file.write_text(rdl_text_or_path, encoding="ascii")
        compiler.compile_file(str(rdl_file))
    root = compiler.elaborate()
    exporter = RegblockExporter()
    exporter.export(
        root, str(output_dir),
        module_name="terminal_dut", package_name="terminal_pkg",
        **kwargs,
    )
    return exporter, output_dir / "terminal_dut.sv"


def export_fixture(tmp_path: Path, **kwargs):
    return export_rdl(RDL_PATH, tmp_path / "generated", **kwargs)


# ---------------------------------------------------------------------------
# Python map contract
# ---------------------------------------------------------------------------

def test_concrete_two_dimensional_terminals_and_gap_classes(tmp_path: Path) -> None:
    exporter, sv_path = export_fixture(tmp_path, err_if_bad_addr=True)
    terminal_map = exporter.address_terminal

    assert terminal_map.addr_width == 9
    assert terminal_map.row_width == 1
    assert terminal_map.col_width == 2
    assert terminal_map.has_array is True
    assert terminal_map.has_two_dimensional_array is True

    actual_entries = [
        (entry["path"], entry["address"], entry["indices"])
        for entry in terminal_map.entries
    ]
    assert actual_entries == EXPECTED_ENTRIES

    gaps = [
        (gap["low"], gap["high"], gap["class"])
        for gap in terminal_map.gap_segments
    ]
    assert gaps == EXPECTED_GAPS

    # Every member is independently qualified for both SW read and write in
    # this fixture (the RDL sets default sw=rw).
    for entry in terminal_map.entries:
        assert entry["readable"] is True
        assert entry["writable"] is True
        assert entry["size_bytes"] == 4

    # The summary is JSON-serializable tooling evidence.
    summary = terminal_map.summary()
    encoded = json.dumps(summary)
    assert "AT_CLASS_ROW_GAP" in encoded
    assert "top.sparse_reg[1][2]" in encoded


def test_exact_batch_probe_design_default_export(tmp_path: Path) -> None:
    # The structural probe used by the task's initial verification exports with
    # default options (no err_if_bad_addr, tuple feature enabled).
    exporter, sv_path = export_rdl(PROBE_RDL, tmp_path / "probe")
    registers = [
        (node.get_path(), node.absolute_address, node.get_property("regwidth"))
        for node in exporter.ds.top_node.registers(unroll=True)
    ]
    assert registers == [
        ("top.sparse_reg[0][0]", 32, 32),
        ("top.sparse_reg[0][1]", 64, 32),
        ("top.sparse_reg[0][2]", 96, 32),
        ("top.sparse_reg[1][0]", 128, 32),
        ("top.sparse_reg[1][1]", 160, 32),
        ("top.sparse_reg[1][2]", 192, 32),
        ("top.after_reg", 256, 32),
    ]
    assert [(e["path"], e["address"]) for e in exporter.address_terminal.entries] == [
        (p, addr) for p, addr, _ in EXPECTED_ENTRIES
    ]
    sv = sv_path.read_text(encoding="utf-8")
    assert "at_terminal_tuple_t" in sv
    assert "address_terminal" in sv
    assert "terminal_published" in sv
    # Default export keeps the existing "no bad address error" rule.
    assert "decoded_err = '0;" in sv


def test_generated_rtl_pins_coordinates_offsets_classes_and_snapshot(
    tmp_path: Path,
) -> None:
    _, sv_path = export_fixture(tmp_path, err_if_bad_addr=True)
    sv = sv_path.read_text(encoding="utf-8")
    for expected in (
        "localparam [2:0] AT_CLASS_ARRAY_MEMBER = 3'd1;",
        "localparam [2:0] AT_CLASS_STANDALONE = 3'd2;",
        "localparam [2:0] AT_CLASS_ARRAY_GAP = 3'd3;",
        "localparam [2:0] AT_CLASS_ROW_GAP = 3'd4;",
        "localparam [2:0] AT_CLASS_OBJECT_GAP = 3'd5;",
        "localparam [2:0] AT_CLASS_OUTSIDE = 3'd6;",
        "typedef struct packed {",
        "} at_terminal_tuple_t;",
        "at_terminal_tuple_t address_terminal;",
        "at_terminal_tuple_t terminal_published;",
        "logic terminal_published_valid;",
        "logic [31:0] terminal_published_data;",
        "logic terminal_published_err;",
        "logic [8:0] offset;",
        "logic [0:0] row;",
        "logic [1:0] col;",
        "address_terminal.offset = cpuif_addr;",
        "cpuif_addr == 9'h20",
        "cpuif_addr == 9'h60",
        "cpuif_addr == 9'hc0",
        "cpuif_addr == 9'h100",
        "address_terminal.row = 1'h1;",
        "address_terminal.col = 2'h2;",
        "address_terminal.cls = AT_CLASS_ROW_GAP;",
        "(cpuif_addr >= 9'h64) && (cpuif_addr <= 9'h7f)",
        "(cpuif_addr >= 9'hc4) && (cpuif_addr <= 9'hff)",
        "address_terminal.access_qualified =",
        "end else if (cpuif_rd_ack || cpuif_wr_ack) begin",
        "terminal_published <= address_terminal;",
        "terminal_published_data <= cpuif_rd_data;",
    ):
        assert expected in sv, f"missing generated snippet: {expected!r}"

    # Seven concrete terminals -> seven explicit comparator branches.  No
    # address-indexed memory or whole-map table is emitted.
    assert sv.count("if (cpuif_addr == ") == 7
    assert "readback_data_rt_c[" not in sv
    assert "for(int i=0; i<" not in sv.split("address_terminal")[-1].split("endmodule")[0]


def test_strict_bad_address_response_path_is_unchanged(tmp_path: Path) -> None:
    _, sv_path = export_fixture(tmp_path / "strict", err_if_bad_addr=True)
    sv = sv_path.read_text(encoding="utf-8")
    assert "is_valid_addr = '0;" in sv
    assert "decoded_err = ~is_valid_addr & decoded_req;" in sv
    assert "readback_err = decoded_err;" in sv
    assert "assign cpuif_wr_err = decoded_err;" in sv
    # The gap classification coexists with the existing error mechanism.
    assert "AT_CLASS_ROW_GAP = 3'd4" in sv


def test_terminal_tuple_can_be_disabled(tmp_path: Path) -> None:
    _, sv_path = export_fixture(
        tmp_path / "disabled",
        address_terminal_tuple=False,
        err_if_bad_addr=True,
    )
    sv = sv_path.read_text(encoding="utf-8")
    assert "at_terminal_tuple_t" not in sv
    assert "address_terminal" not in sv
    assert "terminal_published" not in sv
    # Existing decode and response rules remain byte-for-byte on the core path.
    assert "decoded_reg_strb.sparse_reg" in sv
    assert "decoded_err = ~is_valid_addr & decoded_req;" in sv
    assert "assign cpuif_wr_ack = decoded_req & decoded_req_is_wr;" in sv


def test_expanding_logical_address_space_keeps_member_scaled_logic(
    tmp_path: Path,
) -> None:
    exporter, sv_path = export_fixture(
        tmp_path / "wide-address", address_width=13  # 8 KiB, 16x the 512 B map
    )
    assert exporter.ds.addr_width == 13
    assert [e["address"] for e in exporter.address_terminal.entries] == [
        0x20, 0x40, 0x60, 0x80, 0xA0, 0xC0, 0x100,
    ]
    sv = sv_path.read_text(encoding="utf-8")
    assert "logic [12:0] offset;" in sv
    assert "cpuif_addr == 13'h20" in sv
    assert "cpuif_addr == 13'h100" in sv
    # The final outside segment reaches the top of the 13-bit space; the
    # renderer drops the redundant upper-bound comparison.
    assert "cpuif_addr >= 13'h104" in sv
    assert "cpuif_addr <= 13'h1fff" not in sv
    # Snapshot storage tracks the data bus, not the address capacity.
    assert "logic [31:0] terminal_published_data;" in sv
    assert "2 ** 13" not in sv
    assert sv.count("if (cpuif_addr == ") == 7


def test_one_dimensional_dense_array_uses_full_index_width(tmp_path: Path) -> None:
    rdl_path = tmp_path / "one_dimensional.rdl"
    rdl_path.write_text(
        """
addrmap top {
    reg {
        regwidth = 32;
        field { sw = rw; hw = r; } value[31:0] = 0;
    } x[64] @ 0x0 += 4;
};
""",
        encoding="ascii",
    )
    exporter, sv_path = export_rdl(rdl_path, tmp_path / "one_out")
    assert exporter.address_terminal.has_array is True
    assert exporter.address_terminal.has_two_dimensional_array is False
    assert exporter.address_terminal.row_width == 6
    assert exporter.address_terminal.col_width == 1
    sv = sv_path.read_text(encoding="utf-8")
    assert "logic [5:0] row;" in sv
    assert "address_terminal.row = 6'h3f;" in sv
    assert sv.count("if (cpuif_addr == ") == 64


def test_plain_single_register_design_remains_supported(tmp_path: Path) -> None:
    rdl = (
        "addrmap probe { reg { field { sw = rw; hw = r; } "
        "value[15:0]; } config_reg @ 0x0; };"
    )
    exporter, sv_path = export_rdl(rdl, tmp_path / "probe")
    assert len(exporter.address_terminal.groups) == 1
    entry = exporter.address_terminal.entries[0]
    assert entry["path"] == "probe.config_reg"
    assert entry["address"] == 0
    assert entry["is_array_member"] is False
    sv = sv_path.read_text(encoding="utf-8")
    assert "at_terminal_tuple_t" in sv
    assert "address_terminal.cls = AT_CLASS_STANDALONE;" in sv


def test_wide_fixed_port_register_terminal_smoke(tmp_path: Path) -> None:
    # Neighbor question 76864 shape: a 64-bit wide register with 16-bit
    # accesswidth (read-only field spanning subwords, which the validator
    # permits) followed by an independent register at byte offset 8.
    rdl = """
addrmap top {
    reg { regwidth=64; accesswidth=16;
        field {sw=r; hw=r;} payload[63:0]; } wide_reg @ 0;
    reg {regwidth=16; field {sw=rw; hw=r;} flag[15:0];} after_reg @ 8;
};
"""
    exporter, sv_path = export_rdl(rdl, tmp_path / "wide")
    paths = [e["path"] for e in exporter.address_terminal.entries]
    assert sum(p.startswith("top.wide_reg") for p in paths) == 4
    assert "top.after_reg" in paths
    sv = sv_path.read_text(encoding="utf-8")
    assert "at_terminal_tuple_t" in sv
    # The generated module must remain syntactically self-consistent.
    assert sv.count("module terminal_dut") == 1
    assert sv.rstrip().endswith("endmodule")


# ---------------------------------------------------------------------------
# End-to-end simulation via the bundled Verilator runner
# ---------------------------------------------------------------------------

def test_verilator_end_to_end_terminal_contract() -> None:
    if not VERILATOR_RUNNER.exists():
        pytest.skip("standalone Verilator runner not present")
    has_verilator = (
        shutil.which("verilator_bin") is not None
        or shutil.which("verilator") is not None
        or Path(r"F:\GSB\rt-1212\tools\cad\oss-cad-suite\bin\verilator_bin.exe").exists()
    )
    if not has_verilator:
        pytest.skip("Verilator toolchain not available in this environment")
    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    proc = subprocess.run(
        [sys.executable, "-B", str(VERILATOR_RUNNER)],
        cwd=str(TEST_DIR.parents[1]),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=600,
    )
    output = proc.stdout + proc.stderr
    assert proc.returncode == 0, output[-4000:]
    assert "TERMINAL_TUPLE_SIM_PASS mode=err failures=0" in proc.stdout
    assert "TERMINAL_TUPLE_SIM_PASS mode=noerr failures=0" in proc.stdout
    assert "VERILATOR_CHECK_ALL_PASS" in proc.stdout


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
