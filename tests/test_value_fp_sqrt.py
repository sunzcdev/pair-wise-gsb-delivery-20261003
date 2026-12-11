"""Contract tests for FPSqrt: signed zeros, invalid negatives and RNE accuracy.

This is the regression suite for the
``fp-sqrt-negative-zero-definition`` acceptance case.  It exercises the
internal FloPoCo encoding ``[exception(2) | sign(1) | exponent(we) | mant(wf)]``
used by :class:`amaranth_fp.operators.FPSqrt` in both the short format
(FP16-like, we=5/wf=10) and a common wide format (FP32-like, we=8/wf=23).

Covered guarantees
------------------
* ``+0`` and ``-0`` are both valid zero results and keep their own sign bit;
* negative finite inputs and negative infinity produce the distinct invalid
  state (exception ``11``), never a signed zero or a normal value;
* ``+inf -> +inf`` and NaN propagates as NaN;
* positive normals are rounded round-to-nearest-even with at most one
  representable step; named boundary vectors (smallest normal, sharp
  rounding-boundary/near-tie cases, max finite) have pinned exact words;
* a back-to-back stream accepts one item per cycle and emits results in the
  same order at the fixed ``latency == 5`` offset, so sign/exception/value
  tags of adjacent items never cross between entries;
* the design emits synthesizable Verilog.
"""
from __future__ import annotations

import random
from fractions import Fraction
from math import frexp, isqrt, sqrt

import pytest
from amaranth import Elaboratable, Module, Signal
from amaranth.sim import Simulator

from amaranth_fp.format import FPFormat
from amaranth_fp.operators import FPSqrt
from amaranth_fp.conversions.output_ieee import OutputIEEE

from conftest import (
    decode_exc,
    decode_sign,
    decode_exp,
    decode_mant,
    encode_fp,
    fp_zero,
    fp_inf,
    fp_nan,
    fp_one,
)

FMT16 = FPFormat.half()    # we=5,  wf=10  (short format)
FMT32 = FPFormat.single()  # we=8,  wf=23  (common wide format)
FORMATS = [FMT16, FMT32]


# ---------------------------------------------------------------------------
# Independent exact reference (round-to-nearest-even, integer/Fraction only)
# ---------------------------------------------------------------------------

def _pack(fmt: FPFormat, exc: int, sign: int, exp: int, mant: int) -> int:
    return encode_fp(fmt, sign, exp, mant, exc)


def _rne_sqrt_positive_word(fmt: FPFormat, exp_field: int, mant: int) -> int:
    """Exact correctly-rounded sqrt of a positive normal internal word.

    The input value is ``(1 + mant/2**wf) * 2**(exp_field - bias)`` and the
    result is encoded in the same internal format with RNE.  Exact half-way
    decisions are resolved by tie-to-even using integer arithmetic.
    """
    we, wf = fmt.we, fmt.wf
    bias = fmt.bias
    significand = (1 << wf) | mant
    power = exp_field - bias - wf          # x = significand * 2**power

    y = sqrt(float(Fraction(significand) * Fraction(2) ** power))
    _, exp_frexp = frexp(y)
    out_eo = exp_frexp - 1                 # 2**out_eo <= y < 2**(out_eo + 1)

    grid_exp = out_eo - wf                 # output ULP = 2**grid_exp
    k2 = power - 2 * grid_exp              # z**2 = significand * 2**k2
    z_squared = Fraction(significand) * Fraction(2) ** k2

    # floor(z) exactly by scaling the integer square root.
    shift = max(0, (-k2 + 1) // 2)
    floor_z = isqrt(significand << (k2 + 2 * shift)) >> shift

    half = Fraction(2 * floor_z + 1, 2)
    delta = z_squared - half * half
    if delta > 0:
        k_rounded = floor_z + 1
    elif delta < 0:
        k_rounded = floor_z
    else:  # exact tie -> round to even
        k_rounded = floor_z if (floor_z & 1) == 0 else floor_z + 1

    if k_rounded >= (1 << (wf + 1)):      # rounding carry into next exponent
        return _pack(fmt, 0b01, 0, out_eo + 1 + bias, 0)
    return _pack(fmt, 0b01, 0, out_eo + bias, k_rounded - (1 << wf))


def reference_sqrt(fmt: FPFormat, word: int) -> int:
    """Expected FPSqrt output word for the full special/normal contract."""
    exc = decode_exc(fmt, word)
    sign = decode_sign(fmt, word)
    exp = decode_exp(fmt, word)
    mant = decode_mant(fmt, word)

    if exc == 0b00:                        # signed zero: preserve the sign
        return fp_zero(fmt, sign)
    if exc == 0b11:                        # NaN propagates as canonical NaN
        return fp_nan(fmt)
    if exc == 0b10:                        # infinity
        return fp_nan(fmt) if sign else fp_inf(fmt, 0)
    if sign:                               # negative finite -> invalid
        return fp_nan(fmt)
    return _rne_sqrt_positive_word(fmt, exp, mant)


def ulp_distance_normal(fmt: FPFormat, got: int, expected: int) -> int | None:
    """ULP distance between two normal internal words on a common grid."""
    if decode_exc(fmt, got) != 0b01 or decode_exc(fmt, expected) != 0b01:
        return None
    wf = fmt.wf
    eg, mg = decode_exp(fmt, got), decode_mant(fmt, got)
    er, mr = decode_exp(fmt, expected), decode_mant(fmt, expected)
    grid_exp = min(eg, er) - fmt.bias - wf
    vg = Fraction((1 << wf) | mg) * Fraction(2) ** (eg - fmt.bias - wf)
    vr = Fraction((1 << wf) | mr) * Fraction(2) ** (er - fmt.bias - wf)
    grid = Fraction(2) ** grid_exp
    return abs(int(vg / grid) - int(vr / grid))


# ---------------------------------------------------------------------------
# Simulation helpers
# ---------------------------------------------------------------------------

def _single_shot(fmt: FPFormat, word: int) -> int:
    """Drive one item through the pipeline and read the result after latency."""
    dut = FPSqrt(fmt)
    result = {}

    async def bench(ctx):
        ctx.set(dut.a, word)
        for _ in range(dut.latency):
            await ctx.tick()
        result["o"] = ctx.get(dut.o)

    sim = Simulator(dut)
    sim.add_clock(1e-6)
    sim.add_testbench(bench)
    sim.run()
    return result["o"]


def _stream(fmt: FPFormat, words: list[int]) -> tuple[list[int], int]:
    """Feed ``words`` back-to-back (one per cycle) and return the output trace.

    Item ``i`` exits at ``trace[i + latency - 1]`` (the same alignment as the
    single-shot convention).  The trace includes the feed ticks plus a drain.
    """
    dut = FPSqrt(fmt)
    latency = dut.latency
    trace: list[int] = []

    async def bench(ctx):
        for word in words:
            ctx.set(dut.a, word)
            await ctx.tick()
            trace.append(ctx.get(dut.o))
        for _ in range(latency + 8):
            await ctx.tick()
            trace.append(ctx.get(dut.o))

    sim = Simulator(dut)
    sim.add_clock(1e-6)
    sim.add_testbench(bench)
    sim.run()
    return trace, latency


# ---------------------------------------------------------------------------
# 1. Signed zeros keep their own sign; invalid negatives are a distinct class
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fmt", FORMATS, ids=["fp16", "fp32"])
class TestFPSqrtSpecialContract:
    def test_latency_is_five_cycles(self, fmt):
        # The measurement chain keeps its original 5-beat path timing.
        assert FPSqrt(fmt).latency == 5

    def test_positive_zero_stays_positive_zero(self, fmt):
        got = _single_shot(fmt, fp_zero(fmt, 0))
        assert got == fp_zero(fmt, 0)
        assert (decode_exc(fmt, got), decode_sign(fmt, got)) == (0b00, 0)

    def test_negative_zero_keeps_negative_sign(self, fmt):
        """Core regression: -0 must remain a valid signed zero, not +0."""
        got = _single_shot(fmt, fp_zero(fmt, 1))
        assert got == fp_zero(fmt, 1)
        assert decode_exc(fmt, got) == 0b00
        assert decode_sign(fmt, got) == 1
        assert decode_exp(fmt, got) == 0
        assert decode_mant(fmt, got) == 0

    def test_negative_finite_is_invalid_nan(self, fmt):
        # -1.0 is the representative real-negative measurement input.
        got = _single_shot(fmt, fp_one(fmt, sign=1))
        assert got == fp_nan(fmt)
        assert decode_exc(fmt, got) == 0b11

    @pytest.mark.parametrize("exp_field,mant", [(0, 1), (1, 0), (10, 123)],
                             ids=["small-neg", "min-normal-neg", "mid-neg"])
    def test_negative_finite_range_all_invalid(self, fmt, exp_field, mant):
        word = encode_fp(fmt, 1, exp_field, mant, 0b01)
        got = _single_shot(fmt, word)
        assert decode_exc(fmt, got) == 0b11
        assert decode_exc(fmt, got) != 0b00  # never a (signed) zero

    def test_negative_infinity_is_invalid(self, fmt):
        got = _single_shot(fmt, fp_inf(fmt, 1))
        assert got == fp_nan(fmt)
        assert decode_exc(fmt, got) == 0b11

    def test_positive_infinity_stays_positive_infinity(self, fmt):
        got = _single_shot(fmt, fp_inf(fmt, 0))
        assert got == fp_inf(fmt, 0)
        assert decode_sign(fmt, got) == 0

    def test_nan_propagates(self, fmt):
        assert _single_shot(fmt, fp_nan(fmt)) == fp_nan(fmt)


# ---------------------------------------------------------------------------
# 2. Pinned boundary / rounding vectors (exact RNE words)
# ---------------------------------------------------------------------------

# Expected internal words come from the exact integer reference and were
# cross-checked against cycle-accurate Amaranth simulation of FPSqrt.
PINNED_BOUNDARIES = {
    FMT16: [
        ("one",          0x13C00, 0x13C00),   # sqrt(1.0) = 1.0
        ("two",          0x14000, 0x13DA8),   # sqrt(2.0) = 1.41421... RNE
        ("four",         0x14400, 0x14000),   # sqrt(4.0) = 2.0
        ("half",         0x13800, 0x139A8),   # sqrt(0.5) = 0.70710...
        ("nine",         0x14880, 0x14200),   # sqrt(9.0) = 3.0
        ("min_normal",   0x10400, 0x12000),   # sqrt(2^-14) = 2^-7
        ("max_finite",   0x17BFF, 0x15BFF),   # sqrt(65504) -> 255.875
        # 1 + 2^-10 is a hair below the sqrt midpoint of 1.0 and the next
        # representable value; remainder/sticky must round deterministically.
        ("near_tie_low", 0x13C01, 0x13C00),
        # Sharp lower-exponent boundary case (E=0, max fraction).
        ("low_exp_edge", 0x103FF, 0x11FFF),
    ],
    FMT32: [
        ("one",              0x13F800000, 0x13F800000),
        ("two",              0x140000000, 0x13FB504F3),  # sqrt(2) RNE
        ("four",             0x140800000, 0x140000000),
        ("half",             0x13F000000, 0x13F3504F3),
        ("nine",             0x141100000, 0x140400000),   # sqrt(9) = 3.0
        ("min_normal",       0x100800000, 0x120000000),   # sqrt(2^-126)
        ("max_finite",       0x17F7FFFFF, 0x15F7FFFFF),   # sqrt(FLT_MAX)
        ("near_tie_low",     0x13F800001, 0x13F800000),
        # x = 4 - 2^-22 (one ULP below 4.0); root rounds down to the top
        # mantissa of the [1,2) bucket: a sharp tie-adjacent decision.
        ("below_four",       0x1407FFFFF, 0x13FFFFFFF),
        ("min_normal_plus",  0x100800001, 0x120000000),
    ],
}


class TestFPSqrtPinnedBoundaries:
    @pytest.mark.parametrize("label,word,expected", PINNED_BOUNDARIES[FMT16],
                             ids=[v[0] for v in PINNED_BOUNDARIES[FMT16]])
    def test_fp16_boundary_words(self, label, word, expected):
        got = _single_shot(FMT16, word)
        assert got == expected, f"{label}: got 0x{got:05X}, expected 0x{expected:05X}"

    @pytest.mark.parametrize("label,word,expected", PINNED_BOUNDARIES[FMT32],
                             ids=[v[0] for v in PINNED_BOUNDARIES[FMT32]])
    def test_fp32_boundary_words(self, label, word, expected):
        got = _single_shot(FMT32, word)
        assert got == expected, f"{label}: got 0x{got:09X}, expected 0x{expected:09X}"


# ---------------------------------------------------------------------------
# 3. Back-to-back streaming: one item per beat, tags stay with their item
# ---------------------------------------------------------------------------

def _mixed_stream_words(fmt: FPFormat) -> list[int]:
    b = fmt.bias
    return [
        fp_zero(fmt, 0),                          # +0  (valid, sign 0)
        fp_zero(fmt, 1),                          # -0  (valid, sign 1)
        fp_one(fmt, sign=0),                      # +1
        fp_one(fmt, sign=1),                      # -1  -> invalid
        fp_inf(fmt, 0),                           # +inf
        fp_inf(fmt, 1),                           # -inf -> invalid
        fp_nan(fmt),                              # NaN
        encode_fp(fmt, 0, b + 2, 0, 0b01),        # +4 -> +2
        encode_fp(fmt, 0, 1, 0, 0b01),            # smallest normal
        encode_fp(fmt, 0, (1 << fmt.we) - 2,
                  (1 << fmt.wf) - 1, 0b01),       # max finite
        fp_zero(fmt, 1),                          # -0 again, same display range
        encode_fp(fmt, 1, b, 1, 0b01),            # near-tie positive
        encode_fp(fmt, 1, b + 5, 0x123, 0b01),    # ordinary positive
        encode_fp(fmt, 1, b - 3, 0x321, 0b01),    # ordinary positive
        fp_zero(fmt, 0),                          # +0 again
        encode_fp(fmt, 1, 20, 500, 0b01),         # negative finite -> invalid
    ]


@pytest.mark.parametrize("fmt", FORMATS, ids=["fp16", "fp32"])
class TestFPSqrtStreamOrdering:
    def test_mixed_stream_matches_reference_in_entry_order(self, fmt):
        pattern = _mixed_stream_words(fmt)
        words = pattern * 4                      # repeated adjacency stress
        trace, latency = _stream(fmt, words)

        # Fixed-latency alignment: item i is trace[i + latency - 1].
        aligned = trace[latency - 1:latency - 1 + len(words)]
        expected = [reference_sqrt(fmt, w) for w in words]
        assert aligned == expected

        # Explicit sign/exc/validity checks on every negative-zero slot,
        # which is the metadata the measurement chain relies on.
        for repeat in range(4):
            neg_zero_index = repeat * len(pattern) + 1
            out = aligned[neg_zero_index]
            assert decode_exc(fmt, out) == 0b00
            assert decode_sign(fmt, out) == 1
            # The immediately following +1 and preceding +0 keep their own
            # classes and are not replaced by the zero's metadata.
            assert aligned[neg_zero_index - 1] == fp_zero(fmt, 0)
            assert decode_exc(fmt, aligned[neg_zero_index + 1]) == 0b01
            assert decode_sign(fmt, aligned[neg_zero_index + 1]) == 0

    def test_no_bubbles_in_steady_state_output(self, fmt):
        """Every feed cycle contributes one aligned result (throughput 1/c)."""
        words = [encode_fp(fmt, 0, fmt.bias + (i % 8), (i * 97) & ((1 << fmt.wf) - 1),
                           0b01) for i in range(64)]
        trace, latency = _stream(fmt, words)
        aligned = trace[latency - 1:latency - 1 + len(words)]
        assert len(aligned) == len(words)
        # Each aligned slot is a well-formed normal result for these inputs.
        for w, out in zip(words, aligned):
            assert out == reference_sqrt(fmt, w)


# ---------------------------------------------------------------------------
# 4. Accuracy campaigns: <= 1 ULP contract, exact RNE on the short format
# ---------------------------------------------------------------------------

class TestFPSqrtAccuracy:
    def test_fp16_exhaustive_positive_normals_exact_rne(self):
        """Every positive internal FP16 normal encoding (E=0..30, all M)."""
        fmt = FMT16
        words = [encode_fp(fmt, 0, e, m, 0b01)
                 for e in range(1 << fmt.we)
                 for m in range(1 << fmt.wf)]
        trace, latency = _stream(fmt, words)
        assert latency == 5
        for i, word in enumerate(words):
            got = trace[i + latency - 1]
            expected = reference_sqrt(fmt, word)
            assert got == expected, (
                f"fp16 mismatch at E={(word >> fmt.wf) & 0x1F} "
                f"M={word & ((1 << fmt.wf) - 1)}: "
                f"got 0x{got:05X} expected 0x{expected:05X}")

    def test_fp32_deterministic_campaign_within_one_ulp(self):
        """Boundary sweep plus a fixed PRNG sample of wide-format positives."""
        fmt = FMT32
        rng = random.Random(76873)
        words: list[int] = []
        for e in (0, 1, 2, 3, 126, 127, 128, 129, 252, 253, 254):
            for m in (0, 1, 2, 3, (1 << fmt.wf) - 3,
                      (1 << fmt.wf) - 2, (1 << fmt.wf) - 1):
                words.append(encode_fp(fmt, 0, e, m, 0b01))
        for _ in range(1200):
            words.append(encode_fp(fmt, 0, rng.randrange(1 << fmt.we),
                                  rng.randrange(1 << fmt.wf), 0b01))

        trace, latency = _stream(fmt, words)
        max_ulp = 0
        for i, word in enumerate(words):
            got = trace[i + latency - 1]
            expected = reference_sqrt(fmt, word)
            ulp = ulp_distance_normal(fmt, got, expected)
            assert ulp is not None and ulp <= 1, (
                f"fp32 >1 ULP at word 0x{word:09X}: got 0x{got:09X} "
                f"ref 0x{expected:09X} ulp={ulp}")
            max_ulp = max(max_ulp, ulp)
            # The restoring datapath with remainder sticky is exact RNE on
            # the whole deterministic campaign, not merely within tolerance.
            assert got == expected, (
                f"fp32 non-RNE at 0x{word:09X}: got 0x{got:09X} "
                f"ref 0x{expected:09X} ulp={ulp}")
        assert max_ulp == 0


# ---------------------------------------------------------------------------
# 5. Generated artifact: Amaranth -> Verilog elaborates the same interface
# ---------------------------------------------------------------------------

def test_fp16_verilog_artifact_emits():
    from amaranth.back import verilog

    dut = FPSqrt(FMT16)
    text = verilog.convert(dut, ports=[dut.a, dut.o])
    assert "module" in text
    assert "posedge clk" in text
    # The signed-zero tag registers must be present in the generated RTL.
    assert "sign_r4" in text or "sign_r" in text


# ---------------------------------------------------------------------------
# 6. End-to-end measurement chain: FPSqrt -> IEEE output converter
# ---------------------------------------------------------------------------

class _SqrtToIEEEChain(Elaboratable):
    """FPSqrt followed by the internal->IEEE output converter."""

    def __init__(self, fmt: FPFormat) -> None:
        self.fmt = fmt
        self.a = Signal(fmt.width, name="a")
        self.ieee_o = Signal(fmt.ieee_width, name="ieee_o")
        self.sqrt = FPSqrt(fmt)
        self.to_ieee = OutputIEEE(fmt)
        self.latency = self.sqrt.latency + self.to_ieee.latency

    def elaborate(self, platform) -> Module:
        m = Module()
        m.submodules.sqrt = self.sqrt
        m.submodules.to_ieee = self.to_ieee
        m.d.comb += self.sqrt.a.eq(self.a)
        m.d.comb += self.to_ieee.fp_in.eq(self.sqrt.o)
        m.d.comb += self.ieee_o.eq(self.to_ieee.ieee_out)
        return m


@pytest.mark.parametrize("fmt", FORMATS, ids=["fp16", "fp32"])
class TestFPSqrtIEEEChain:
    def test_signed_zero_reaches_ieee_output(self, fmt):
        """The threshold-side sign of -0 survives into the IEEE-facing word."""
        dut = _SqrtToIEEEChain(fmt)
        sign_bit = 1 << (fmt.we + fmt.wf)
        cases = [
            (fp_zero(fmt, 0), 0),                                  # +0 -> IEEE +0
            (fp_zero(fmt, 1), sign_bit),                           # -0 -> IEEE -0
            (encode_fp(fmt, 0, fmt.bias + 2, 0, 0b01),
             (fmt.bias + 1) << fmt.wf),                            # sqrt(4)=2.0
            (fp_one(fmt, sign=1),
             (((1 << fmt.we) - 1) << fmt.wf) | (1 << (fmt.wf - 1))),  # invalid qNaN
            (fp_inf(fmt, 0), ((1 << fmt.we) - 1) << fmt.wf),       # +inf
            (fp_inf(fmt, 1),
             (((1 << fmt.we) - 1) << fmt.wf) | (1 << (fmt.wf - 1))),  # -inf -> qNaN
        ]
        observed = {}

        async def bench(ctx):
            for idx, (word, _expected) in enumerate(cases):
                ctx.set(dut.a, word)
                for _ in range(dut.latency):
                    await ctx.tick()
                observed[idx] = ctx.get(dut.ieee_o)

        sim = Simulator(dut)
        sim.add_clock(1e-6)
        sim.add_testbench(bench)
        sim.run()

        for idx, (_word, expected) in enumerate(cases):
            assert observed[idx] == expected, (
                f"chain case {idx}: got 0x{observed[idx]:X} "
                f"expected 0x{expected:X}")
