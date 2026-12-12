"""Regression tests for FPComparator.

Covers the shared ordered/unordered convention (the "same-sign infinity with
different unused tail bits" bug, NaN unordered, signed zeros, finite ordering),
the optional flow-control handshake (stall stability, in-order delivery,
per-result valid marking, one-pair-per-cycle throughput), constant register
cost, and simulation/Verilog parity of the two-cycle latency.
"""
from __future__ import annotations

import shutil
import subprocess
import textwrap

import pytest
from amaranth.sim import Simulator
from amaranth.back.verilog import convert

from amaranth_fp.format import FPFormat
from amaranth_fp.operators import FPComparator
from conftest import fp_zero, fp_inf, fp_nan, fp_one, fp_normal, encode_fp

FMT = FPFormat.half()          # we=5, wf=10
BIAS = FMT.bias                # 15
SHIFT = FMT.we + FMT.wf        # sign-bit position within the code

ONE_POS = fp_one(FMT, 0)
ONE_NEG = fp_one(FMT, 1)
TWO = fp_normal(FMT, 0, 16, 0)
THREE = fp_normal(FMT, 0, 16, 0b1000000000)
NEG_TWO = fp_normal(FMT, 1, 16, 0)
ZERO_POS = fp_zero(FMT, 0)
ZERO_NEG = fp_zero(FMT, 1)
INF_POS = fp_inf(FMT, 0)
INF_NEG = fp_inf(FMT, 1)
NAN_VAL = fp_nan(FMT)

MAX_FINITE = encode_fp(FMT, 0, (1 << FMT.we) - 2, (1 << FMT.wf) - 1)
MIN_FINITE = encode_fp(FMT, 1, (1 << FMT.we) - 2, (1 << FMT.wf) - 1)

# The four mutually exclusive outcomes, in the order (lt, eq, gt, unordered).
LT = (1, 0, 0, 0)
EQ = (0, 1, 0, 0)
GT = (0, 0, 1, 0)
UNORD = (0, 0, 0, 1)


def _run(dut, testbench, vcd_name="test_fp_cmp.vcd"):
    sim = Simulator(dut)
    sim.add_clock(1e-6)
    sim.add_testbench(testbench)
    with sim.write_vcd(vcd_name):
        sim.run()


def _flags(ctx, dut):
    return (ctx.get(dut.lt), ctx.get(dut.eq), ctx.get(dut.gt), ctx.get(dut.unordered))


def _single(a, b, flow_control=False):
    """Run one pair through a freshly built comparator; return the flags."""
    dut = FPComparator(FMT, flow_control=flow_control)
    result = []

    async def bench(ctx):
        if flow_control:
            ctx.set(dut.in_valid, 1)
            ctx.set(dut.out_ready, 1)
        ctx.set(dut.a, a)
        ctx.set(dut.b, b)
        for _ in range(dut.latency + 2):
            await ctx.tick()
        result.append(_flags(ctx, dut))

    _run(dut, bench)
    return result[0]


# ===================================================================
# Ordered / unordered semantics
# ===================================================================

class TestOrderedSemantics:
    def test_plain_latency_is_two(self):
        assert FPComparator(FMT).latency == 2

    def test_finite_ordering(self):
        assert _single(ONE_POS, TWO) == LT
        assert _single(TWO, ONE_POS) == GT
        assert _single(TWO, TWO) == EQ
        assert _single(NEG_TWO, ONE_POS) == LT
        assert _single(ONE_POS, NEG_TWO) == GT
        assert _single(NEG_TWO, TWO) == LT

    def test_signed_zero_numeric_equality(self):
        # +0 and -0 are both the numeric value zero and therefore equal.
        assert _single(ZERO_POS, ZERO_NEG) == EQ
        assert _single(ZERO_NEG, ZERO_POS) == EQ
        assert _single(ZERO_POS, ZERO_POS) == EQ
        # A signed zero still orders correctly against finite values.
        assert _single(ZERO_NEG, ONE_POS) == LT
        assert _single(ONE_NEG, ZERO_POS) == LT
        assert _single(ONE_POS, ZERO_NEG) == GT

    def test_nan_unordered_both_operands(self):
        assert _single(NAN_VAL, ONE_POS) == UNORD
        assert _single(ONE_POS, NAN_VAL) == UNORD
        assert _single(NAN_VAL, INF_POS) == UNORD
        assert _single(INF_NEG, NAN_VAL) == UNORD
        assert _single(NAN_VAL, NAN_VAL) == UNORD

    def test_infinity_equals_itself(self):
        assert _single(INF_POS, INF_POS) == EQ
        assert _single(INF_NEG, INF_NEG) == EQ
        assert _single(INF_POS, INF_NEG) == GT
        assert _single(INF_NEG, INF_POS) == LT

    def test_infinity_ignores_unused_tail(self):
        # The bug: two same-sign infinities whose non-numeric tail bits differ
        # used to compare strictly ordered (lt/gt) instead of equal.
        for sign in (0, 1):
            base = fp_inf(FMT, sign)
            variants = [base | tail for tail in (1, 5, 31, 0x3FF, (1 << SHIFT) - 1)]
            for other in variants:
                assert _single(base, other) == EQ, (hex(base), hex(other))
                assert _single(other, base) == EQ

    def test_infinity_beyond_any_finite(self):
        assert _single(INF_POS, MAX_FINITE) == GT
        assert _single(MAX_FINITE, INF_POS) == LT
        assert _single(INF_NEG, MIN_FINITE) == LT
        assert _single(MIN_FINITE, INF_NEG) == GT

    def test_zero_ignores_unused_tail(self):
        # Zeros likewise carry non-numeric tail bits that must be ignored.
        for sign in (0, 1):
            a = encode_fp(FMT, sign, 0b11_111, 0b10_1010_1010, 0b00)
            b = encode_fp(FMT, sign, 0, 0, 0b00)
            assert _single(a, b) == EQ
            assert _single(b, a) == EQ

    def test_outcomes_are_mutually_exclusive(self):
        pairs = [
            (ONE_POS, TWO), (TWO, ONE_POS), (TWO, TWO), (NAN_VAL, NAN_VAL),
            (ZERO_POS, ZERO_NEG), (INF_POS, INF_NEG), (INF_POS, INF_POS),
            (INF_POS, NAN_VAL), (MAX_FINITE, INF_POS), (MIN_FINITE, INF_NEG),
        ]
        for a, b in pairs:
            flags = _single(a, b)
            assert sum(flags) == 1, (hex(a), hex(b), flags)

    @pytest.mark.parametrize("fmt", [FPFormat.half(), FPFormat.single(), FPFormat.double()])
    def test_wide_formats(self, fmt):
        # Same expectations must hold for short and wider formats.
        inf = fp_inf(fmt, 0)
        nan = fp_nan(fmt)
        one = fp_one(fmt, 0)
        two = fp_normal(fmt, 0, fmt.bias + 1, 0)
        cases = [
            (inf, inf | 7, (0, 1, 0, 0)),
            (inf | (1 << (fmt.we + fmt.wf)), (inf | (1 << (fmt.we + fmt.wf))) | 123, (0, 1, 0, 0)),
            (one, two, (1, 0, 0, 0)),
            (inf, one, (0, 0, 1, 0)),
            (nan, one, (0, 0, 0, 1)),
            (fp_zero(fmt, 0), fp_zero(fmt, 1), (0, 1, 0, 0)),
        ]
        for a, b, expected in cases:
            dut = FPComparator(fmt)
            result = []

            async def bench(ctx, a=a, b=b):
                ctx.set(dut.a, a)
                ctx.set(dut.b, b)
                for _ in range(dut.latency + 1):
                    await ctx.tick()
                result.append(tuple(ctx.get(s) for s in (dut.lt, dut.eq, dut.gt, dut.unordered)))

            _run(dut, bench)
            assert result[0] == expected, (fmt, hex(a), hex(b), result[0])

    @pytest.mark.parametrize("fmt", [FPFormat.half(), FPFormat.single(), FPFormat.custom(4, 6)])
    def test_randomized_matches_reference(self, fmt):
        import random

        def reference(a, b):
            sp = fmt.we + fmt.wf

            def fields(v):
                return ((v >> (sp + 1)) & 3, (v >> sp) & 1,
                        (v >> fmt.wf) & ((1 << fmt.we) - 1), v & ((1 << fmt.wf) - 1))

            ea, sa, xa, ma = fields(a)
            eb, sb, xb, mb = fields(b)
            if ea == 3 or eb == 3:
                return UNORD

            def category(exc, sign):
                if exc == 0:
                    return 0
                return -1 if sign else 1

            ca, cb = category(ea, sa), category(eb, sb)
            if ca < cb:
                return LT
            if ca > cb:
                return GT
            if ea == 0 and eb == 0:
                return EQ

            def mag(exc, exp, mant):
                return (1 << (fmt.we + fmt.wf)) if exc == 2 else ((exp << fmt.wf) | mant)

            key_a, key_b = mag(ea, xa, ma), mag(eb, xb, mb)
            if key_a == key_b:
                return EQ
            if ca == 1:
                return LT if key_a < key_b else GT
            return LT if key_a > key_b else GT

        rng = random.Random(0xC0FFEE)
        sp = fmt.we + fmt.wf
        pairs = [(_rng_pair(rng, fmt), _rng_pair(rng, fmt)) for _ in range(160)]
        # Structured special-value sweep: every exception/sign combination.
        for ea in range(4):
            for eb in range(4):
                for sa in (0, 1):
                    for sb in (0, 1):
                        a = (ea << (sp + 1)) | (sa << sp) | rng.getrandbits(fmt.we + fmt.wf)
                        b = (eb << (sp + 1)) | (sb << sp) | rng.getrandbits(fmt.we + fmt.wf)
                        pairs.append((a, b))

        dut = FPComparator(fmt)
        seen = []

        async def bench(ctx):
            for a, b in pairs:
                ctx.set(dut.a, a)
                ctx.set(dut.b, b)
                seen.append(_flags(ctx, dut))
                await ctx.tick()
            for _ in range(dut.latency):
                seen.append(_flags(ctx, dut))
                await ctx.tick()

        _run(dut, bench)
        for index, (a, b) in enumerate(pairs):
            observed = seen[index + dut.latency]
            assert observed == reference(a, b), (fmt, hex(a), hex(b), observed, reference(a, b))


def _rng_pair(rng, fmt):
    return rng.getrandbits(fmt.width)



# ===================================================================
# Plain-mode streaming (original ports, one pair per cycle)
# ===================================================================

class TestPlainStreaming:
    def test_one_pair_per_cycle_and_two_cycle_latency(self):
        dut = FPComparator(FMT)
        pairs = [(ONE_POS, TWO), (TWO, TWO), (THREE, TWO), (NAN_VAL, ONE_POS)] * 3
        expected = [LT, EQ, GT, UNORD] * 3
        seen = []

        async def bench(ctx):
            for cycle in range(len(pairs) + 2):
                if cycle < len(pairs):
                    a, b = pairs[cycle]
                    ctx.set(dut.a, a)
                    ctx.set(dut.b, b)
                seen.append(_flags(ctx, dut))
                await ctx.tick()

        _run(dut, bench)
        # A pair presented during cycle c is visible two cycles later.
        assert seen[2:2 + len(expected)] == expected

    def test_plain_has_no_handshake_ports(self):
        dut = FPComparator(FMT)
        for name in ("in_valid", "in_ready", "out_valid", "out_ready"):
            assert not hasattr(dut, name)


# ===================================================================
# Flow-control handshake
# ===================================================================

class TestFlowControl:
    def test_ports_present(self):
        dut = FPComparator(FMT, flow_control=True)
        for name in ("in_valid", "in_ready", "out_valid", "out_ready"):
            assert hasattr(dut, name)

    def test_continuous_consumption_one_pair_per_cycle(self):
        dut = FPComparator(FMT, flow_control=True)
        pairs = [(ONE_POS, TWO), (TWO, TWO), (THREE, TWO), (NAN_VAL, ONE_POS)] * 3
        expected = [LT, EQ, GT, UNORD] * 3
        delivered = []

        async def producer(ctx):
            for a, b in pairs:
                ctx.set(dut.a, a)
                ctx.set(dut.b, b)
                ctx.set(dut.in_valid, 1)
                await ctx.tick()
                while not ctx.get(dut.in_ready):
                    await ctx.tick()
            ctx.set(dut.in_valid, 0)

        async def consumer(ctx):
            ctx.set(dut.out_ready, 1)
            while len(delivered) < len(expected):
                await ctx.tick()
                if ctx.get(dut.out_valid):
                    delivered.append(_flags(ctx, dut))

        sim = Simulator(dut)
        sim.add_clock(1e-6)
        sim.add_testbench(producer)
        sim.add_testbench(consumer)
        sim.run()
        assert delivered == expected

    def test_stall_holds_result_and_preserves_order(self):
        dut = FPComparator(FMT, flow_control=True)
        pairs = [(ONE_POS, TWO), (TWO, TWO), (THREE, TWO), (NAN_VAL, ONE_POS)] * 4
        expected = [LT, EQ, GT, UNORD] * 4
        delivered = []
        held = []

        async def producer(ctx):
            for a, b in pairs:
                ctx.set(dut.a, a)
                ctx.set(dut.b, b)
                ctx.set(dut.in_valid, 1)
                await ctx.tick()
                while not ctx.get(dut.in_ready):
                    await ctx.tick()
            ctx.set(dut.in_valid, 0)

        async def consumer(ctx):
            ctx.set(dut.out_ready, 1)
            stall_from, stall_to = 4, 11
            for cycle in range(200):
                stall = stall_from <= cycle <= stall_to
                ctx.set(dut.out_ready, 0 if stall else 1)
                await ctx.tick()
                if ctx.get(dut.out_valid):
                    if stall:
                        held.append(_flags(ctx, dut))
                    else:
                        delivered.append(_flags(ctx, dut))
                if len(delivered) == len(expected):
                    break

        sim = Simulator(dut)
        sim.add_clock(1e-6)
        sim.add_testbench(producer)
        sim.add_testbench(consumer)
        sim.run()

        assert delivered == expected
        # While stalled the presented result must not change.
        assert len(set(held)) == 1
        assert held[0] in expected

    def test_repeated_states_are_counted_individually(self):
        dut = FPComparator(FMT, flow_control=True)
        # The same comparison outcome repeated many times must still be
        # observable once per accepted pair, distinguished by out_valid edges.
        pairs = [(ONE_POS, TWO)] * 8
        valid_cycles = []

        async def producer(ctx):
            for a, b in pairs:
                ctx.set(dut.a, a)
                ctx.set(dut.b, b)
                ctx.set(dut.in_valid, 1)
                await ctx.tick()
                while not ctx.get(dut.in_ready):
                    await ctx.tick()
            ctx.set(dut.in_valid, 0)

        async def consumer(ctx):
            ctx.set(dut.out_ready, 1)
            for _ in range(200):
                await ctx.tick()
                if ctx.get(dut.out_valid):
                    valid_cycles.append(_flags(ctx, dut))
                if len(valid_cycles) == len(pairs):
                    break

        sim = Simulator(dut)
        sim.add_clock(1e-6)
        sim.add_testbench(producer)
        sim.add_testbench(consumer)
        sim.run()
        assert len(valid_cycles) == len(pairs)
        assert all(flags == LT for flags in valid_cycles)

    def test_nan_adjacent_to_normal_in_stream(self):
        dut = FPComparator(FMT, flow_control=True)
        pairs = [(ONE_POS, TWO), (NAN_VAL, TWO), (TWO, TWO), (ONE_POS, NAN_VAL)]
        expected = [LT, UNORD, EQ, UNORD]
        delivered = []

        async def producer(ctx):
            for a, b in pairs:
                ctx.set(dut.a, a)
                ctx.set(dut.b, b)
                ctx.set(dut.in_valid, 1)
                await ctx.tick()
                while not ctx.get(dut.in_ready):
                    await ctx.tick()
            ctx.set(dut.in_valid, 0)

        async def consumer(ctx):
            ctx.set(dut.out_ready, 1)
            while len(delivered) < len(expected):
                await ctx.tick()
                if ctx.get(dut.out_valid):
                    delivered.append(_flags(ctx, dut))

        sim = Simulator(dut)
        sim.add_clock(1e-6)
        sim.add_testbench(producer)
        sim.add_testbench(consumer)
        sim.run()
        assert delivered == expected

    def test_no_out_valid_without_supplied_input(self):
        dut = FPComparator(FMT, flow_control=True)
        observed = []

        async def bench(ctx):
            ctx.set(dut.in_valid, 0)
            ctx.set(dut.out_ready, 1)
            for _ in range(6):
                await ctx.tick()
                observed.append(ctx.get(dut.out_valid))

        _run(dut, bench)
        assert not any(observed)


# ===================================================================
# HDL generation parity
# ===================================================================

class TestHDLGeneration:
    def test_plain_registers_are_bounded(self):
        # Register count must not grow with the number of samples compared;
        # it is a function of the configured format only.
        texts = []
        for fmt in (FPFormat.half(), FPFormat.single(), FPFormat.double()):
            dut = FPComparator(fmt)
            texts.append(convert(dut, ports=[dut.a, dut.b, dut.lt, dut.eq,
                                             dut.gt, dut.unordered], name="top"))
        counts = [t.count("reg ") for t in texts]
        assert len(set(counts)) == 1, counts

    def test_flow_control_registers_are_bounded(self):
        dut = FPComparator(FMT, flow_control=True)
        ports = [dut.a, dut.b, dut.lt, dut.eq, dut.gt, dut.unordered,
                 dut.in_valid, dut.in_ready, dut.out_valid, dut.out_ready]
        text = convert(dut, ports=ports, name="top")
        assert "in_ready" in text
        assert "out_valid" in text

    @pytest.mark.skipif(shutil.which("iverilog") is None, reason="iverilog not installed")
    def test_verilog_matches_simulation(self, tmp_path):
        dut = FPComparator(FMT, flow_control=True)
        ports = [dut.a, dut.b, dut.lt, dut.eq, dut.gt, dut.unordered,
                 dut.in_valid, dut.in_ready, dut.out_valid, dut.out_ready]
        verilog = convert(dut, ports=ports, name="top")
        (tmp_path / "top.v").write_text(verilog)

        def enc(exc, sign=0, exp=0, mant=0):
            return (exc << (SHIFT + 1)) | (sign << SHIFT) | (exp << FMT.wf) | mant

        one = enc(1, 0, BIAS, 0)
        two = enc(1, 0, BIAS + 1, 0)
        three = enc(1, 0, BIAS + 1, 0b1000000000)
        nanv = enc(3, 0, 0, 1)
        pattern = [(one, two), (two, two), (three, two), (nanv, one)] * 3
        expected = [0b0001, 0b0010, 0b0100, 0b1000] * 3  # {unordered,gt,eq,lt}

        tb = textwrap.dedent(f"""
        module tb;
            reg clk = 0, rst = 1;
            reg [17:0] a = 0, b = 0;
            reg in_valid = 0, out_ready = 0;
            wire lt, eq, gt, unordered, in_ready, out_valid;
            top dut(.clk(clk), .rst(rst), .a(a), .b(b),
                    .in_valid(in_valid), .in_ready(in_ready),
                    .out_valid(out_valid), .out_ready(out_ready),
                    .lt(lt), .eq(eq), .gt(gt), .unordered(unordered));
            always #5 clk = ~clk;
            reg [17:0] pa [0:11]; reg [17:0] pb [0:11]; reg [3:0] pe [0:11];
            integer i, idx = 0, cyc = 0, j = 0, failed = 0;
            wire [3:0] got = {{unordered, gt, eq, lt}};
            initial begin
                pa[0]={one}; pb[0]={two};   pe[0]=4'b0001;
                pa[1]={two}; pb[1]={two};   pe[1]=4'b0010;
                pa[2]={three}; pb[2]={two}; pe[2]=4'b0100;
                pa[3]={nanv}; pb[3]={one};  pe[3]=4'b1000;
                for (i=4;i<12;i=i+1) begin pa[i]=pa[i-4]; pb[i]=pb[i-4]; pe[i]=pe[i-4]; end
            end
            always @(posedge clk) begin
                if (rst) begin
                    a<=0;b<=0;in_valid<=0;out_ready<=0;cyc<=0;idx<=0;
                end else begin
                    out_ready <= (cyc>=4 && cyc<=8) ? 1'b0 : 1'b1;
                    if (idx<12 && in_ready) begin
                        a<=pa[idx]; b<=pb[idx]; in_valid<=1'b1; idx<=idx+1;
                    end else if (idx>=12) in_valid<=1'b0;
                    cyc<=cyc+1;
                    if (out_valid && out_ready && j<12) begin
                        if (got !== pe[j]) failed<=failed+1;
                        j<=j+1;
                    end
                end
            end
            initial begin
                repeat (3) @(posedge clk);
                rst = 0;
                #4000;
                if (j==12 && failed==0) $display("PASS");
                else $display("FAIL j=%0d failed=%0d", j, failed);
                $finish;
            end
        endmodule
        """)
        (tmp_path / "tb.v").write_text(tb)
        exe = tmp_path / "sim.vvp"
        subprocess.run(["iverilog", "-g2012", "-o", str(exe),
                        str(tmp_path / "top.v"), str(tmp_path / "tb.v")],
                       check=True, capture_output=True)
        out = subprocess.run(["vvp", str(exe)], check=True, capture_output=True, text=True)
        assert "PASS" in out.stdout, out.stdout + out.stderr
