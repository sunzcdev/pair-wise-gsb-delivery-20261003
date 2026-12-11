"""Verilog conversion + Icarus simulation checks for ``myhdl.lane_search``.

The native MyHDL semantics are covered in
``myhdl/test/core/test_lane_search.py``.  This module converts the new
``lane_search`` / ``lane_search_comb`` blocks with the production
``_ToVerilogConvertor`` and checks the *generated hardware* in real Icarus
Verilog simulations:

* a clocked per-lane event table replays the two-equal-lanes, hold,
  independent early-stop, empty-range and ordinal-wrap narrative;
* narrow and wide configurations keep every lane checking on every accepted
  tick against an independent Python reference;
* the combinational core is differentially checked over curated and random
  vectors directly in Icarus;
* the generated RTL is a single clocked/combinational process with no
  inferred latch and with per-lane indexed part-select state;
* the original case reproducer ``early_loop`` (nested lane loop with a
  runtime break limit, ``enable=3; idx=2; data=15`` -> bitmap ``3``) keeps
  generating and simulating the same result.
"""

import random
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from myhdl import always_comb, block, Signal, intbv
from myhdl import (lane_search, lane_search_comb,
                   make_lane_search_signals,
                   make_lane_search_comb_signals,
                   lane_field_widths,
                   SEARCH_FOUND, SEARCH_LIMIT, SEARCH_EMPTY)

_IVERILOG = shutil.which("iverilog")
_VVP = shutil.which("vvp")
pytestmark = pytest.mark.skipif(
    not (_IVERILOG and _VVP), reason="Icarus Verilog (iverilog/vvp) not found")

_EVENT_RE = re.compile(
    r"^EVENT (\d+) (\d+) (\d+) (\d+) (\d+) (\d+) (\d+)$")
_VECTOR_RE = re.compile(r"^V (\d+) (\d+) (\d+) (\d+) (\d+) (\d+)$")


def _field(packed, lane, width):
    return (int(packed) >> (lane * width)) & ((1 << width) - 1)


def _pack(values, width):
    packed = 0
    for lane, value in enumerate(values):
        packed |= int(value) << (lane * width)
    return packed


def _reference_lane(start, length, legal, max_len):
    if length <= 0:
        return SEARCH_EMPTY, 0, 0
    checked = 0
    for k in range(max_len):
        if k >= length:
            break
        pos = start + k
        checked += 1
        if (legal >> pos) & 1:
            return SEARCH_FOUND, checked, pos
    return SEARCH_LIMIT, checked, 0


def _reference_clocked_rows(steps, lanes, pos_w, len_w, id_w, max_len):
    """Model the clocked block's per-lane held register slots."""
    state = [{
        "valid": 0, "hit": 0, "checked": 0, "cut": 0,
        "reason": 0, "seq": 0,
    } for _ in range(lanes)]
    rows = []
    for req, starts, lengths, legal in steps:
        for lane in range(lanes):
            if (req >> lane) & 1:
                reason, checked, hit = _reference_lane(
                    starts[lane], lengths[lane], legal, max_len)
                slot = state[lane]
                slot["valid"] = 1 if reason == SEARCH_FOUND else 0
                slot["hit"] = hit
                slot["checked"] = checked
                slot["cut"] = starts[lane] + checked
                slot["reason"] = reason
                slot["seq"] = (slot["seq"] + 1) & ((1 << id_w) - 1)
        rows.append((
            _pack([state[l]["valid"] for l in range(lanes)], 1),
            _pack([state[l]["hit"] for l in range(lanes)], pos_w),
            _pack([state[l]["checked"] for l in range(lanes)], len_w),
            _pack([state[l]["cut"] for l in range(lanes)], pos_w),
            _pack([state[l]["reason"] for l in range(lanes)], 2),
            _pack([state[l]["seq"] for l in range(lanes)], id_w),
        ))
    return rows


def _convert_block(block_obj, signals, config, work, name):
    kwargs = dict(signals)
    kwargs.update(config)
    block_obj(**kwargs).convert(hdl="Verilog", path=str(work),
                                testbench=False)
    return work / (name + ".v")


def _run_icarus(work, dut_file, tb_name, tb_source, top):
    (work / tb_name).write_text(tb_source, encoding="utf-8")
    compiled = subprocess.run(
        [_IVERILOG, "-g2012", "-s", top, "-o", "run.vvp",
         dut_file.name, tb_name],
        cwd=work, capture_output=True, text=True, timeout=60)
    if compiled.returncode != 0:
        pytest.fail("iverilog compile failed:\nSTDOUT:\n%s\nSTDERR:\n%s"
                    % (compiled.stdout, compiled.stderr))
    sim = subprocess.run([_VVP, "run.vvp"], cwd=work,
                         capture_output=True, text=True, timeout=60)
    if sim.returncode != 0:
        pytest.fail("vvp failed:\n%s" % sim.stderr)
    return sim.stdout


def _build_clocked_tb(steps, lanes, space, max_len, id_w):
    pos_w, len_w, _, _ = lane_field_widths(space, max_len, id_w)
    lines = [
        "`timescale 1ns/1ps",
        "module tb_lane_search;",
        "  reg clk = 1'b0;",
        "  always #5 clk = ~clk;",
        "  reg rst = 1'b1;",
        f"  reg [{lanes}-1:0] req = 0;",
        f"  reg [{lanes*pos_w-1}:0] start = 0;",
        f"  reg [{lanes*len_w-1}:0] length = 0;",
        f"  reg [{space}-1:0] legal = 0;",
        f"  wire [{lanes}-1:0] result_valid;",
        f"  wire [{lanes*pos_w-1}:0] hit_pos;",
        f"  wire [{lanes*len_w-1}:0] checked;",
        f"  wire [{lanes*pos_w-1}:0] cut_pos;",
        f"  wire [{lanes*2-1}:0] reason;",
        f"  wire [{lanes*id_w-1}:0] seq;",
        "  lane_search dut (.*);",
        "  integer i;",
        "  initial begin",
        "    req = 0; start = 0; length = 0; legal = 0;",
        "    repeat (2) @(negedge clk);",
        "    rst = 1'b0;",
        f"    for (i = 0; i < {len(steps)}; i = i + 1) begin",
    ]
    for i, (req, starts, lengths, legal) in enumerate(steps):
        lines += [
            f"      if (i == {i}) begin",
            f"        req = {lanes}'d{req};",
            f"        start = {lanes*pos_w}'h{_pack(starts, pos_w):x};",
            f"        length = {lanes*len_w}'h{_pack(lengths, len_w):x};",
            f"        legal = {space}'h{legal:x};",
            "      end",
        ]
    lines += [
        "      @(posedge clk);",
        "      @(negedge clk);",
        '      $display("EVENT %0d %0d %0d %0d %0d %0d %0d", i,',
        "               result_valid, hit_pos, checked, cut_pos, reason, seq);",
        "      req = 0;",
        "    end",
        '    $display("DONE");',
        "    $finish;",
        "  end",
        "endmodule",
    ]
    return "\n".join(lines)


_NARRATIVE_STEPS = [
    (0b11, [0, 0], [2, 2], 0xFF),          # both equal FOUND at 0
    (0b00, [7, 7], [1, 1], 0x00),          # hold: descriptors move
    (0b00, [7, 7], [1, 1], 0x00),          # hold again
    (0b01, [2, 0], [2, 2], 0xF0),          # lane0 LIMIT only
    (0b10, [0, 0], [0, 0], 0xFF),          # lane1 EMPTY only
    (0b01, [0, 0], [2, 2], 0xFF),          # lane0 new FOUND
]


@pytest.mark.parametrize("lanes,space,max_len,id_w", [
    (2, 8, 4, 2),   # evidence-like width with wrapping ordinals
    (2, 4, 2, 4),   # narrow specification
    (4, 16, 8, 4),  # wider specification
])
def test_clocked_event_table_matches_reference_in_icarus(
        lanes, space, max_len, id_w):
    rng = random.Random(768913 + lanes * 31 + space)
    steps = list(_NARRATIVE_STEPS) if lanes == 2 and space == 8 else []
    for _ in range(16):
        req = rng.randrange(1 << lanes)
        starts = [rng.randrange(0, space - max_len + 1) for _ in range(lanes)]
        lengths = [rng.randrange(0, max_len + 1) for _ in range(lanes)]
        legal = rng.randrange(1 << space)
        steps.append((req, starts, lengths, legal))

    pos_w, len_w, _, _ = lane_field_widths(space, max_len, id_w)
    expected = _reference_clocked_rows(
        steps, lanes, pos_w, len_w, id_w, max_len)

    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        signals = make_lane_search_signals(
            lanes=lanes, space=space, max_len=max_len, id_width=id_w)
        dut_file = _convert_block(
            lane_search, signals,
            dict(lanes=lanes, space=space, max_len=max_len, id_width=id_w),
            work, "lane_search")
        tb = _build_clocked_tb(steps, lanes, space, max_len, id_w)
        output = _run_icarus(work, dut_file, "tb_lane_search.v", tb,
                             "tb_lane_search")

    rows = []
    for line in output.splitlines():
        match = _EVENT_RE.match(line.strip())
        if match:
            rows.append(tuple(int(x) for x in match.groups()[1:]))
    assert len(rows) == len(steps), output
    for index, (got, exp) in enumerate(zip(rows, expected)):
        assert got == exp, "step %d\n got=%s\n exp=%s\n%s" % (
            index, got, exp, output)

    # The headline narrative must carry the exact two-equal-lanes witness:
    # both lanes FOUND at position 0 with checked=cut=1 and distinct seq=1
    # in the id_width=2 configuration.
    if (lanes, space, max_len, id_w) == (2, 8, 4, 2):
        first = rows[0]
        valid, hit, checked, cut, reason, seq = first
        assert valid == 0b11
        assert [_field(hit, l, pos_w) for l in range(2)] == [0, 0]
        assert [_field(checked, l, len_w) for l in range(2)] == [1, 1]
        assert [_field(cut, l, pos_w) for l in range(2)] == [1, 1]
        assert [_field(reason, l, 2) for l in range(2)] == [
            SEARCH_FOUND, SEARCH_FOUND]
        assert [_field(seq, l, id_w) for l in range(2)] == [1, 1]
        # The lane0-only LIMIT step leaves lane1 on its FOUND slot.
        lane0_limit = rows[3]
        _, _, _, _, reason3, _ = lane0_limit
        assert [_field(reason3, l, 2) for l in range(2)] == [
            SEARCH_LIMIT, SEARCH_FOUND]


def _build_comb_tb(vectors, lanes, space, max_len):
    pos_w, len_w, _, _ = lane_field_widths(space, max_len)
    lines = [
        "`timescale 1ns/1ps",
        "module tb_lane_search_comb;",
        f"  reg [{lanes-1}:0] lane_en;",
        f"  reg [{lanes*pos_w-1}:0] start;",
        f"  reg [{lanes*len_w-1}:0] length;",
        f"  reg [{space-1}:0] legal;",
        f"  wire [{lanes-1}:0] found;",
        f"  wire [{lanes*pos_w-1}:0] hit_pos;",
        f"  wire [{lanes*len_w-1}:0] checked;",
        f"  wire [{lanes*pos_w-1}:0] cut_pos;",
        f"  wire [{lanes*2-1}:0] reason;",
        "  lane_search_comb dut (.*);",
        "  integer i;",
        "  initial begin",
    ]
    for i, (le, starts, lengths, legal) in enumerate(vectors):
        lines += [
            f"    lane_en = {lanes}'d{le};",
            f"    start = {lanes*pos_w}'h{_pack(starts, pos_w):x};",
            f"    length = {lanes*len_w}'h{_pack(lengths, len_w):x};",
            f"    legal = {space}'h{legal:x};",
            "    #1;",
            f'    $display("V {i} %0d %0d %0d %0d %0d", found, hit_pos,',
            "             checked, cut_pos, reason);",
        ]
    lines += ['    $display("DONE");', "    $finish;", "  end", "endmodule"]
    return "\n".join(lines)


@pytest.mark.parametrize("lanes,space,max_len", [
    (2, 8, 4),
    (2, 4, 2),
    (4, 16, 8),
])
def test_comb_core_differential_in_icarus(lanes, space, max_len):
    pos_w, len_w, _, _ = lane_field_widths(space, max_len)
    rng = random.Random(768919 + lanes)
    vectors = [
        (0b11, [0] * lanes, [max_len] * lanes, (1 << space) - 1),
        (0b00, [0] * lanes, [0] * lanes, 0),
    ]
    for _ in range(48):
        le = rng.randrange(1 << lanes)
        starts = [rng.randrange(0, space - max_len + 1) for _ in range(lanes)]
        lengths = [rng.randrange(0, max_len + 1) for _ in range(lanes)]
        legal = rng.randrange(1 << space)
        vectors.append((le, starts, lengths, legal))

    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        signals = make_lane_search_comb_signals(
            lanes=lanes, space=space, max_len=max_len)
        dut_file = _convert_block(
            lane_search_comb, signals,
            dict(lanes=lanes, space=space, max_len=max_len),
            work, "lane_search_comb")
        tb = _build_comb_tb(vectors, lanes, space, max_len)
        output = _run_icarus(work, dut_file, "tb_comb.v", tb,
                             "tb_lane_search_comb")

    got = {}
    for line in output.splitlines():
        match = _VECTOR_RE.match(line.strip())
        if match:
            values = tuple(int(x) for x in match.groups())
            got[values[0]] = values[1:]
    assert len(got) == len(vectors), output

    for i, (le, starts, lengths, legal) in enumerate(vectors):
        found, hit_p, chk_p, cut_p, reason_p = got[i]
        exp_found = 0
        for lane in range(lanes):
            reason, checked, hit = _reference_lane(
                starts[lane], lengths[lane], legal, max_len)
            g_reason = _field(reason_p, lane, 2)
            g_checked = _field(chk_p, lane, len_w)
            g_hit = _field(hit_p, lane, pos_w)
            g_cut = _field(cut_p, lane, pos_w)
            if (le >> lane) & 1:
                assert g_reason == reason, (i, lane, output)
                assert g_checked == checked
                assert g_hit == hit
                assert g_cut == starts[lane] + checked
                if reason == SEARCH_FOUND:
                    exp_found |= 1 << lane
            else:
                assert g_reason == 0
                assert g_checked == 0
                assert g_hit == 0
                assert g_cut == 0
        assert found == exp_found, (i, output)


def test_generated_rtl_is_clean_and_per_lane_state_is_disjoint():
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        signals = make_lane_search_signals(lanes=2, space=8, max_len=4,
                                          id_width=4)
        clk_src = _convert_block(
            lane_search, signals,
            dict(lanes=2, space=8, max_len=4, id_width=4),
            work, "lane_search").read_text(encoding="utf-8")

        comb_signals = make_lane_search_comb_signals(
            lanes=2, space=8, max_len=4)
        comb_src = _convert_block(
            lane_search_comb, comb_signals,
            dict(lanes=2, space=8, max_len=4),
            work, "lane_search_comb").read_text(encoding="utf-8")

    assert clk_src.count("always @(posedge clk)") == 1
    assert "always @*" not in clk_src and "always @(*)" not in clk_src
    assert "latch" not in clk_src.lower()
    # Per-lane fields use variable-base indexed part selects and the ordinal
    # update is masked to its field width (wrap-safe generated hardware).
    assert "reason[reason_base+:2] <= code;" in clk_src
    assert "seq[seq_base+:4] <= ((seq[seq_base+:4] + 1) & 15);" in clk_src
    assert "if (req[lane])" in clk_src
    # One break block per inner scan; both cutoff and first-hit disable the
    # same inner loop label, and the outer lane loop has no shared exit.
    assert clk_src.count("disable MYHDL") == 2
    assert "disable" in comb_src
    assert comb_src.count("always @(") == 1
    assert "posedge" not in comb_src
    assert "reason[reason_base+:2] = code;" in comb_src
    assert "cut_pos[pos_base+:pos_w]" not in comb_src  # literal width used


@block
def early_loop(enable, data, idx, value_out):
    """The exact task-evidence reproducer: two lanes, inner break limit."""
    @always_comb
    def process():
        value_out.next = 0
        for lane in range(2):
            if enable[lane]:
                for index in range(4):
                    if index == idx:
                        break
                    value_out.next[lane] = data[index]
    return process


_EARLY_TB = r"""
`timescale 1ns/10ps
module tb_early_loop;
  logic [1:0] enable, idx;
  logic [3:0] data; wire [1:0] value_out;
  early_loop dut (.*);
  initial begin
    enable = 2'b11; idx = 2'd2; data = 4'b1111;
    #5 $display("%0d", value_out);
    $finish;
  end
endmodule
"""


def test_original_early_loop_reproducer_still_returns_bitmap_3():
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        enable = Signal(intbv(0)[2:])
        data = Signal(intbv(0)[4:])
        idx = Signal(intbv(0)[2:])
        value_out = Signal(intbv(0)[2:])
        early_loop(enable, data, idx, value_out).convert(
            hdl="Verilog", path=str(work), testbench=False)
        output = _run_icarus(work, work / "early_loop.v", "tb_early.v",
                             _EARLY_TB, "tb_early_loop")
    values = [line.strip() for line in output.splitlines()
              if re.fullmatch(r"\d+", line.strip())]
    assert values == ["3"], output


def main():
    """Run the Icarus checks directly and print the event tables."""
    raise SystemExit(pytest.main([__file__, "-v", "-s"]))


if __name__ == "__main__":
    main()
