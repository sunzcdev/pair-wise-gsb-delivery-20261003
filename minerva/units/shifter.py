from amaranth import *
from amaranth.lib import wiring
from amaranth.lib.wiring import In, Out


__all__ = ["Shifter"]


class Shifter(wiring.Component):
    """32-bit barrel shifter with information-loss reporting.

    Arguments (all sampled from the X stage)
    ----------------------------------------
    x_direction : ``In(1)``
        ``1`` for right shifts, ``0`` for left shifts.
    x_sext : ``In(1)``
        Arithmetic (sign-extending) right shift when high, together with
        ``x_direction``. Ignored for left shifts.
    x_shamt : ``In(5)``
        Shift distance, ``0`` to ``31``.
    x_src1 : ``In(32)``
        Operand to shift.
    x_ready : ``In(1)``
        High when the operation is accepted by the X stage.

    Members
    -------
    m_result : ``Out(32)``
        The shifted value. Its behavior is unchanged from previous revisions.
    m_shifted_out : ``Out(1)``
        High when the accepted operation discarded at least one set bit, i.e.
        when the result alone does not carry all of the operand's information.
        This lets a consumer doing e.g. fixed-point rounding tell ``0 >> 1``
        (no loss) from ``1 >> 1`` (loss) although both produce ``0``.

        For right shifts (logical and arithmetic) the discarded bits are the
        ``x_shamt`` least significant bits of ``x_src1``; the sign fill of an
        arithmetic shift is not information loss. For left shifts they are the
        ``x_shamt`` most significant bits. A distance of zero discards nothing,
        and the maximum distance (``31``) reports exactly the bits it drops.

        The flag is registered together with ``m_result`` and is only updated
        when ``x_ready`` is high: it belongs to the operation that was actually
        accepted, holds while the result is stalled downstream, and is not
        disturbed by unaccepted or cancelled candidates on the inputs.
    """

    x_direction:   In(1)
    x_sext:        In(1)
    x_shamt:       In(5)
    x_src1:        In(32)
    x_ready:       In(1)

    m_result:      Out(32)
    m_shifted_out: Out(1)

    def elaborate(self, platform):
        m = Module()

        x_operand = Signal(32)
        x_filler = Signal()
        m_direction = Signal()
        m_result = Signal(32)

        m.d.comb += [
            # left shifts are equivalent to right shifts with reversed bits
            x_operand.eq(Mux(self.x_direction, self.x_src1, self.x_src1[::-1])),
            x_filler.eq(Mux(self.x_direction & self.x_sext, self.x_src1[-1], 0))
        ]

        # The bits the equivalent right shift discards are the `x_shamt` least
        # significant bits of `x_operand`. Because a left shift is performed on
        # the reversed operand, those bits are exactly the most significant bits
        # of `x_src1` for left shifts, and the least significant bits of
        # `x_src1` for (logical or arithmetic) right shifts.
        x_shifted_out = Signal()
        m.d.comb += x_shifted_out.eq((x_operand & ((1 << self.x_shamt) - 1)).any())

        m_shifted_out = Signal()

        with m.If(self.x_ready):
            m.d.sync += [
                m_direction.eq(self.x_direction),
                m_result.eq(Cat(x_operand, x_filler.replicate(32)) >> self.x_shamt),
                m_shifted_out.eq(x_shifted_out),
            ]

        m.d.comb += [
            self.m_result.eq(Mux(m_direction, m_result, m_result[::-1])),
            self.m_shifted_out.eq(m_shifted_out),
        ]

        return m
