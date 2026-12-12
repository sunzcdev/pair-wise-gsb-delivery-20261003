"""Floating-point comparator (pipelined, 2 stages).

Operates on the internal FloPoCo format::

    [exception(2) | sign(1) | exponent(we) | mantissa(wf)]

Exception encoding: ``00`` = zero, ``01`` = normal, ``10`` = infinity,
``11`` = NaN.

The comparator implements a single, IEEE-754-style ordered/unordered
convention for every input pair:

* If either operand is NaN the result is *unordered*: ``lt = eq = gt = 0``
  and ``unordered = 1``.
* ``+0`` and ``-0`` compare equal and both have numeric value zero.
* Infinity compares as the extreme of its sign: ``+inf`` is greater than
  every finite value and ``-inf`` is smaller than every finite value.
* The exponent and mantissa fields of an infinity (and of a zero) do **not**
  participate in the numeric value.  Two same-signed infinities therefore
  compare equal no matter what their unused tail bits are, and a zero with
  arbitrary tail bits is still zero.
* Finite values are ordered by sign, then exponent, then mantissa.

Exactly one of ``lt``/``eq``/``gt``/``unordered`` is asserted for every
accepted operand pair.

The operator has a fixed latency of two clock cycles.  By default it keeps
the original ports (``a``, ``b`` and the four result flags) and accepts a new
pair on every cycle.  Passing ``flow_control=True`` adds a standard
valid/ready handshake so that a consumer may temporarily stop:

* ``in_valid`` / ``in_ready`` gate acceptance of operand pairs.
* ``out_valid`` / ``out_ready`` gate delivery of results.

While ``out_ready`` is low the already-presented result (and the pair that
was accepted just before the stall) are held stable and are delivered in
their original order once the consumer resumes.  Results are marked
individually by ``out_valid``, so repeated identical states can still be
counted from the interface.  Continuous consumption still processes one pair
per clock, and the stall cost is a fixed, bounded number of registers
(independent of how many pairs are compared).
"""
from __future__ import annotations

from amaranth import *

from ..format import FPFormat
from ..pipelined import PipelinedComponent

__all__ = ["FPComparator"]


class FPComparator(PipelinedComponent):
    """Pipelined floating-point comparator (2-cycle latency).

    Parameters
    ----------
    fmt : FPFormat
        Floating-point format (defines we, wf).
    flow_control : bool, optional
        When ``True``, expose a valid/ready handshake so the consumer can
        stop the pipeline (see class docstring).  When ``False`` (the
        default) the original always-accepting ports are used.

    Attributes
    ----------
    a : Signal(fmt.width), in
    b : Signal(fmt.width), in
    lt : Signal(1), out
    eq : Signal(1), out
    gt : Signal(1), out
    unordered : Signal(1), out

    With ``flow_control=True`` additionally:

    in_valid : Signal(1), in
        Operand pair ``a``/``b`` is valid this cycle.
    in_ready : Signal(1), out
        The comparator can accept a pair this cycle.
    out_valid : Signal(1), out
        The four result flags hold a valid comparison.
    out_ready : Signal(1), in
        The consumer accepts the presented result this cycle.
    """

    def __init__(self, fmt: FPFormat, flow_control: bool = False) -> None:
        super().__init__()
        self.fmt = fmt
        self.flow_control = flow_control
        self.a = Signal(fmt.width, name="a")
        self.b = Signal(fmt.width, name="b")
        self.lt = Signal(name="lt")
        self.eq = Signal(name="eq")
        self.gt = Signal(name="gt")
        self.unordered = Signal(name="unordered")
        self.latency = 2

        if flow_control:
            self.in_valid = Signal(name="in_valid")
            self.in_ready = Signal(name="in_ready")
            self.out_valid = Signal(name="out_valid")
            self.out_ready = Signal(name="out_ready")

    def elaborate(self, platform) -> Module:
        m = Module()
        fmt = self.fmt
        we = fmt.we
        wf = fmt.wf
        sign_pos = wf + we

        # A magnitude key orders finite values and maps "special" magnitudes
        # to values that ignore their non-numeric tail fields.  The extra top
        # bit keeps infinity strictly above every finite magnitude.
        key_w = we + wf + 1
        inf_key = 1 << (we + wf)

        # ==================================================================
        # Stage 0 (combinational): unpack and classify
        # ==================================================================
        a_mant = self.a[:wf]
        a_exp = self.a[wf:wf + we]
        a_sign = self.a[sign_pos]
        a_exc = self.a[sign_pos + 1:]

        b_mant = self.b[:wf]
        b_exp = self.b[wf:wf + we]
        b_sign = self.b[sign_pos]
        b_exc = self.b[sign_pos + 1:]

        a_is_nan = a_exc == 0b11
        b_is_nan = b_exc == 0b11
        either_nan = a_is_nan | b_is_nan

        a_is_zero = a_exc == 0b00
        b_is_zero = b_exc == 0b00
        a_is_inf = a_exc == 0b10
        b_is_inf = b_exc == 0b10

        # Strictly negative value (zero is treated as non-negative so that
        # -0 compares as the value zero rather than as a negative number).
        a_is_neg = Signal(name="a_is_neg")
        b_is_neg = Signal(name="b_is_neg")
        m.d.comb += [
            a_is_neg.eq(a_sign & ~a_is_zero),
            b_is_neg.eq(b_sign & ~b_is_zero),
        ]

        # Numeric magnitude key: zero -> 0, infinity -> inf_key (ignoring the
        # exponent/mantissa tail), finite -> {0, exponent, mantissa}.
        a_key = Signal(key_w, name="a_key")
        b_key = Signal(key_w, name="b_key")
        m.d.comb += [
            a_key.eq(Mux(a_is_zero, 0,
                         Mux(a_is_inf, inf_key,
                             (a_exp << wf) | a_mant))),
            b_key.eq(Mux(b_is_zero, 0,
                         Mux(b_is_inf, inf_key,
                             (b_exp << wf) | b_mant))),
        ]

        # ==================================================================
        # Stage 0 -> 1 pipeline register
        # ==================================================================
        nan_r1 = Signal(name="nan_r1")
        a_neg_r1 = Signal(name="a_neg_r1")
        b_neg_r1 = Signal(name="b_neg_r1")
        a_key_r1 = Signal(key_w, name="a_key_r1")
        b_key_r1 = Signal(key_w, name="b_key_r1")

        # ==================================================================
        # Stage 1 (combinational): ordered / unordered decision
        # ==================================================================
        r_lt = Signal(name="r_lt")
        r_eq = Signal(name="r_eq")
        r_gt = Signal(name="r_gt")
        r_unord = Signal(name="r_unord")

        m.d.comb += r_unord.eq(nan_r1)

        with m.If(nan_r1):
            m.d.comb += [r_lt.eq(0), r_eq.eq(0), r_gt.eq(0)]
        with m.Elif(a_neg_r1 & ~b_neg_r1):
            # a strictly negative, b zero or positive
            m.d.comb += [r_lt.eq(1), r_eq.eq(0), r_gt.eq(0)]
        with m.Elif(b_neg_r1 & ~a_neg_r1):
            # a zero or positive, b strictly negative
            m.d.comb += [r_lt.eq(0), r_eq.eq(0), r_gt.eq(1)]
        with m.Else():
            # Same non-negative category (zeros / positives) or both strictly
            # negative: magnitudes decide, with the direction inverted for
            # negative values.
            with m.If(a_key_r1 == b_key_r1):
                m.d.comb += [r_lt.eq(0), r_eq.eq(1), r_gt.eq(0)]
            with m.Elif(a_neg_r1):
                with m.If(a_key_r1 > b_key_r1):
                    m.d.comb += [r_lt.eq(1), r_eq.eq(0), r_gt.eq(0)]
                with m.Else():
                    m.d.comb += [r_lt.eq(0), r_eq.eq(0), r_gt.eq(1)]
            with m.Else():
                with m.If(a_key_r1 > b_key_r1):
                    m.d.comb += [r_lt.eq(0), r_eq.eq(0), r_gt.eq(1)]
                with m.Else():
                    m.d.comb += [r_lt.eq(1), r_eq.eq(0), r_gt.eq(0)]

        # ==================================================================
        # Stage 1 -> 2 pipeline register (output)
        # ==================================================================
        lt_r2 = Signal(name="lt_r2")
        eq_r2 = Signal(name="eq_r2")
        gt_r2 = Signal(name="gt_r2")
        unord_r2 = Signal(name="unord_r2")

        if not self.flow_control:
            # Original always-accepting path: a plain two-stage pipeline that
            # takes a new pair every cycle and needs no validity tracking.
            m.d.sync += [
                nan_r1.eq(either_nan),
                a_neg_r1.eq(a_is_neg),
                b_neg_r1.eq(b_is_neg),
                a_key_r1.eq(a_key),
                b_key_r1.eq(b_key),
                lt_r2.eq(r_lt),
                eq_r2.eq(r_eq),
                gt_r2.eq(r_gt),
                unord_r2.eq(r_unord),
            ]
        else:
            # Elastic path: valid/ready handshake with a two-deep result
            # holding capability so a consumer may briefly stop.
            valid_r1 = Signal(name="valid_r1")
            valid_r2 = Signal(name="valid_r2")
            m.d.comb += self.out_valid.eq(valid_r2)

            # Stage 1 may advance when the output register is free or being
            # consumed; stage 0 may advance when stage 1 is free or advancing.
            advance1 = Signal(name="advance1")
            advance0 = Signal(name="advance0")
            m.d.comb += [
                advance1.eq(~valid_r2 | self.out_ready),
                advance0.eq(~valid_r1 | advance1),
                self.in_ready.eq(advance0),
            ]

            # Freeze bank 2 (the presented result) unless it can advance.  This
            # keeps the delivered flags stable across a consumer stall.
            with m.If(advance1):
                m.d.sync += valid_r2.eq(valid_r1)
                with m.If(valid_r1):
                    m.d.sync += [
                        lt_r2.eq(r_lt),
                        eq_r2.eq(r_eq),
                        gt_r2.eq(r_gt),
                        unord_r2.eq(r_unord),
                    ]

            # Freeze bank 1 unless it can advance; only latch data for an
            # accepted (valid) pair.
            with m.If(advance0):
                m.d.sync += valid_r1.eq(self.in_valid)
                with m.If(self.in_valid):
                    m.d.sync += [
                        nan_r1.eq(either_nan),
                        a_neg_r1.eq(a_is_neg),
                        b_neg_r1.eq(b_is_neg),
                        a_key_r1.eq(a_key),
                        b_key_r1.eq(b_key),
                    ]

        m.d.comb += [
            self.lt.eq(lt_r2),
            self.eq.eq(eq_r2),
            self.gt.eq(gt_r2),
            self.unordered.eq(unord_r2),
        ]

        self.add_latency(self.lt, 2)
        self.add_latency(self.eq, 2)
        self.add_latency(self.gt, 2)
        self.add_latency(self.unordered, 2)

        return m
