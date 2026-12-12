"""Posit to floating-point conversion (pipelined)."""
from __future__ import annotations

from amaranth import *

from ..pipelined import PipelinedComponent
from ..format import FPFormat
from .posit_format import PositFormat

__all__ = ["Posit2FP"]


class Posit2FP(PipelinedComponent):
    """Convert posit to FP internal (FloPoCo) format.

    Finite posit encodings are decoded according to the source format
    (regime, exponent, fraction) and re-encoded into the target format
    with round-to-nearest-even.  Values whose (rounded) exponent falls
    outside the target normal range saturate: overflow maps to the
    infinity class, underflow flushes to a signed zero.  Posit zero and
    NaR map to the FP zero and NaN exception classes respectively.

    Parameters
    ----------
    posit_fmt : PositFormat
    fp_fmt : FPFormat
    """

    def __init__(self, posit_fmt: PositFormat, fp_fmt: FPFormat) -> None:
        super().__init__()
        if posit_fmt.es > posit_fmt.n - 2:
            raise ValueError(
                f"es must be <= n-2 for a decodable posit, got es={posit_fmt.es} n={posit_fmt.n}"
            )
        self.posit_fmt = posit_fmt
        self.fp_fmt = fp_fmt
        self.posit_in = Signal(posit_fmt.n, name="posit_in")
        self.fp_out = Signal(fp_fmt.width, name="fp_out")
        self.latency = 3

    def elaborate(self, platform) -> Module:
        m = Module()
        pn = self.posit_fmt.n
        es = self.posit_fmt.es
        we = self.fp_fmt.we
        wf = self.fp_fmt.wf
        fw = self.fp_fmt.width
        bias = self.fp_fmt.bias

        # Stage 0: sign, special cases, magnitude (two's complement).
        sign = Signal(name="p_sign")
        is_zero = Signal(name="p_is_zero")
        is_nar = Signal(name="p_is_nar")
        abs_val = Signal(pn, name="p_abs")
        m.d.comb += [
            sign.eq(self.posit_in[pn - 1]),
            is_zero.eq(self.posit_in == 0),
            is_nar.eq(self.posit_in == (1 << (pn - 1))),
        ]
        with m.If(sign):
            m.d.comb += abs_val.eq(~self.posit_in + 1)
        with m.Else():
            m.d.comb += abs_val.eq(self.posit_in)

        sign_r1 = Signal(name="sign_r1")
        is_zero_r1 = Signal(name="is_zero_r1")
        is_nar_r1 = Signal(name="is_nar_r1")
        abs_r1 = Signal(pn, name="abs_r1")
        m.d.sync += [
            sign_r1.eq(sign), is_zero_r1.eq(is_zero),
            is_nar_r1.eq(is_nar), abs_r1.eq(abs_val),
        ]

        # Stage 1: regime run-length count, exponent/fraction extraction.
        regime_bit = Signal(name="regime_bit")
        m.d.comb += regime_bit.eq(abs_r1[pn - 2])

        # run = number of consecutive bits equal to regime_bit, from pn-2 down.
        run = Signal(range(pn), name="run")
        m.d.comb += run.eq(pn - 1)
        for i in reversed(range(1, pn - 1)):
            with m.If(abs_r1[pn - 2 - i] != regime_bit):
                m.d.comb += run.eq(i)

        # Regime value k: run of 1s -> k = run-1; run of 0s -> k = -run.
        k = Signal(signed(pn.bit_length() + 1), name="k")
        with m.If(regime_bit):
            m.d.comb += k.eq(run - 1)
        with m.Else():
            m.d.comb += k.eq(-run)

        # Left-align the bits following sign+regime+terminator: the top es
        # bits are the exponent field, the rest is the MSB-aligned fraction.
        shift_amt = Signal(range(pn + 2), name="shift_amt")
        m.d.comb += shift_amt.eq(run + 2)
        payload = Signal(pn, name="payload")
        m.d.comb += payload.eq((abs_r1 << shift_amt)[:pn])

        fw_frac = max(pn - es, 1)
        frac_aligned = Signal(fw_frac, name="frac_aligned")
        m.d.comb += frac_aligned.eq(payload[:fw_frac])
        if es > 0:
            exp_field = Signal(es, name="exp_field")
            m.d.comb += exp_field.eq(payload[pn - es:])
        else:
            exp_field = Const(0, 1)

        # Unbiased binary exponent: e = k*2^es + exp_field.
        # Width must also hold the biased exponent e + bias (+1 rounding carry).
        e_w = max((pn - 1) << es, 2 * bias + 1).bit_length() + 1
        e_val = Signal(signed(e_w), name="e_val")
        m.d.comb += e_val.eq((k << es) + exp_field)

        sign_r2 = Signal(name="sign_r2")
        is_zero_r2 = Signal(name="is_zero_r2")
        is_nar_r2 = Signal(name="is_nar_r2")
        e_r2 = Signal(signed(e_w), name="e_r2")
        frac_r2 = Signal(fw_frac, name="frac_r2")
        m.d.sync += [
            sign_r2.eq(sign_r1), is_zero_r2.eq(is_zero_r1),
            is_nar_r2.eq(is_nar_r1), e_r2.eq(e_val),
            frac_r2.eq(frac_aligned),
        ]

        # Stage 2: round-to-nearest-even to wf bits, saturate, pack.
        mant_norm = Signal(wf, name="mant_norm")
        e_norm = Signal(signed(e_w + 1), name="e_norm")
        rshift = fw_frac - wf
        if rshift > 0:
            keep = Signal(wf, name="keep")
            round_bit = Signal(name="round_bit")
            sticky = Signal(name="sticky")
            m.d.comb += [
                keep.eq(frac_r2[rshift:]),
                round_bit.eq(frac_r2[rshift - 1]),
            ]
            if rshift > 1:
                m.d.comb += sticky.eq(frac_r2[:rshift - 1].any())
            else:
                m.d.comb += sticky.eq(0)
            round_up = Signal(name="round_up")
            m.d.comb += round_up.eq(round_bit & (sticky | keep[0]))
            rounded = Signal(wf + 1, name="rounded")
            m.d.comb += rounded.eq(keep + round_up)
            with m.If(rounded[wf]):
                # Rounding overflowed the significand: 1.11..1 -> 10.0.
                m.d.comb += [mant_norm.eq(0), e_norm.eq(e_r2 + 1)]
            with m.Else():
                m.d.comb += [mant_norm.eq(rounded[:wf]), e_norm.eq(e_r2)]
        else:
            m.d.comb += [
                mant_norm.eq(frac_r2 << (-rshift)),
                e_norm.eq(e_r2),
            ]

        eb = Signal(signed(e_w + 2), name="eb")
        m.d.comb += eb.eq(e_norm + bias)

        fp_exc = Signal(2, name="fp_exc")
        fp_sign = Signal(name="fp_sign")
        fp_exp = Signal(we, name="fp_exp")
        fp_mant = Signal(wf, name="fp_mant")
        with m.If(is_nar_r2):
            m.d.comb += [fp_exc.eq(0b11), fp_sign.eq(0), fp_exp.eq(0), fp_mant.eq(0)]
        with m.Elif(is_zero_r2):
            m.d.comb += [fp_exc.eq(0b00), fp_sign.eq(0), fp_exp.eq(0), fp_mant.eq(0)]
        with m.Elif(eb < 1):
            # Underflow: flush to (signed) zero.
            m.d.comb += [fp_exc.eq(0b00), fp_sign.eq(sign_r2), fp_exp.eq(0), fp_mant.eq(0)]
        with m.Elif(eb > 2 * bias):
            # Overflow: saturate to (signed) infinity.
            m.d.comb += [fp_exc.eq(0b10), fp_sign.eq(sign_r2), fp_exp.eq(0), fp_mant.eq(0)]
        with m.Else():
            m.d.comb += [
                fp_exc.eq(0b01),
                fp_sign.eq(sign_r2),
                fp_exp.eq(eb[:we]),
                fp_mant.eq(mant_norm),
            ]

        out_r = Signal(fw, name="p2fp_out")
        m.d.sync += out_r.eq(Cat(fp_mant, fp_exp, fp_sign, fp_exc))
        m.d.comb += self.fp_out.eq(out_r)

        return m
