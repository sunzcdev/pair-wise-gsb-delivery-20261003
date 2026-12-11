from amaranth import *
from amaranth.lib import enum, data, wiring
from amaranth.lib.wiring import In, Out


__all__ = ["ALSRU"]


class _XMux(enum.Enum, shape=2):
    A   = 0b00
    AaB = 0b01
    AoB = 0b10
    AxB = 0b11
    x   = 0


class _YMux(enum.Enum, shape=2):
    Z   = 0b00
    S   = 0b01
    B   = 0b10
    nB  = 0b11


class _OMux(enum.Enum, shape=1):
    XpY = 0b0
    Y   = 0b1


class _OpWord(data.Struct):
    x: _XMux
    y: _YMux
    o: _OMux


class ALSRU(wiring.Component):
    """ALSRU optimized for 4-LUT architecture with no adder pre-inversion.

    On iCE40 with Yosys, ABC, and -relut this synthesizes to the optimal 4n+2+ceil((n-1)/3) LUTs.

    The retained value ``r_o`` is the intermediate result that the next shift
    instruction rotates (``Op.SLR``), and is the only cycle-carrying state of
    the unit.  It is committed (replaced by ``o_o``) only in a cycle where

    * the operation is requested and granted (``c_en`` is asserted),
    * the condition of a conditional operation holds (``c_cond``),
    * the operation is not cancelled (``c_cancel``), and
    * the pipeline is not stalled (``c_stall``).

    In every other cycle the last genuinely committed value is retained, so a
    transient change on ``i_a``/``i_b`` alone can never leak into a later
    shift.  With the request signals left undriven (``c_en`` low, ``c_cond``
    high, ``c_cancel``/``c_stall`` low) the unit therefore holds; a caller
    requests an update by asserting ``c_en``.  Stalls defer a commit instead
    of performing it (and therefore do not add work history); a cancelled
    operation never commits, and the other, already committed values are not
    rolled back by it.

    Three mutually exclusive status outputs make the per-cycle disposition
    observable, which is what distinguishes a real update whose result happens
    to equal the retained value from a plain hold, and both from a cancelled
    conditional operation:

    * ``o_update``: the clock edge of this cycle commits ``o_o`` into ``r_o``
                    (asserted even when the committed value is unchanged),
    * ``o_cancel``: a requested conditional operation is cancelled this cycle,
    * ``o_hold``:   neither of the above; ``r_o`` keeps its previous value
                    (this includes cycles with no request, where the
                    condition does not hold, and where the pipeline is
                    stalled).

    The outputs describe the cycle during which the clock edge commits, i.e.,
    they are valid before the edge that updates ``r_o``.
    """

    # The block diagram of an unit cell is as follows:
    #
    #              A-|‾\       CO
    #                |3 |-X-·  |   O       SLn+1
    #              B-|_/    |_|‾\  |  ___    |
    #                       ._|4 |-·-|D Q|-R-·
    #              B-|‾\    | |_/    |>  |   |
    #   SRn+1-|‾\    |2 |-Y-·  |      ‾‾‾  SRn-1
    #         |1 |-S-|_/       CI
    #   SLn-1-|_/
    #
    # LUT 1 computes: R<<1, R>>1
    # LUT 2 computes: B, ~B, 0, S
    # LUT 3 computes: A&B, A|B, A^B, A
    # LUT 4 computes: X+Y, Y
    #
    # To compute:
    #      A:          X=A    Y=0   O=X+Y
    #      B:                 Y=B   O=Y
    #     ~B:                 Y=~B  O=Y
    #    A&B:          X=A&B  Y=0   O=X+Y
    #    A|B:          X=A|B  Y=0   O=X+Y
    #    A^B:          X=A^B  Y=0   O=X+Y
    #    A+B:          X=A    Y=B   O=X+Y
    #    A-B:          X=A    Y=~B  O=X+Y  (pre-invert CI)
    #   R<<1: S=SLn-1         Y=S   O=Y    (pre-load R)
    #   R>>1: S=SRn+1         Y=S   O=Y    (pre-load R)

    class Op(enum.IntEnum, shape=5):
        A   = Cat(_XMux.A,   _YMux.Z,  _OMux.XpY,)
        B   = Cat(_XMux.x,   _YMux.B,  _OMux.Y,  )
        nB  = Cat(_XMux.x,   _YMux.nB, _OMux.Y,  )
        AaB = Cat(_XMux.AaB, _YMux.Z,  _OMux.XpY,)
        AoB = Cat(_XMux.AoB, _YMux.Z,  _OMux.XpY,)
        AxB = Cat(_XMux.AxB, _YMux.Z,  _OMux.XpY,)
        ApB = Cat(_XMux.A,   _YMux.B,  _OMux.XpY,)
        AmB = Cat(_XMux.A,   _YMux.nB, _OMux.XpY,)
        SLR = Cat(_XMux.x,   _YMux.S,  _OMux.Y,  )

    class Dir(enum.Enum, shape=1):
        L   = 0b0
        R   = 0b1

    def __init__(self, width):
        self.width = width

        super().__init__({
            "i_a":   In(width),
            "i_b":   In(width),
            "i_c":   In(1),
            "o_o":   Out(width),

            "o_z":   Out(1), # zero out
            "o_s":   Out(1), # sign out
            "o_c":   Out(1), # carry out
            "o_v":   Out(1), # overflow out

            "c_op":  In(self.Op),

            # With no operation granted (``c_en`` low, the default) the unit
            # only holds the previously committed intermediate value, so that
            # input activity on ``i_a``/``i_b`` never overwrites it on its own.
            # A caller that wants an update asserts ``c_en`` together with a
            # satisfied condition (``c_cond``), and may withdraw it with
            # ``c_cancel`` or defer it with ``c_stall``.
            "c_cond":   In(1, init=1), # condition of a conditional operation holds
            "c_en":     In(1), # operation is requested/granted this cycle
            "c_cancel": In(1), # requested operation is cancelled
            "c_stall":  In(1), # pipeline stalled; defer the commit

            "o_update": Out(1), # r_o is committed (a real update) this clock edge
            "o_hold":   Out(1), # r_o keeps its previous value this clock edge
            "o_cancel": Out(1), # requested conditional operation is cancelled

            "i_h":   In(1), # shift in
            "o_h":   Out(1), # shift out

            "c_dir": In(self.Dir),
        })

        self.r_o = Signal(width)

    def elaborate(self, platform):
        m = Module()

        dec_op = Signal(_OpWord)
        m.d.comb += dec_op.eq(self.c_op)

        s_s = Signal(self.width)
        with m.Switch(self.c_dir):
            with m.Case(self.Dir.L):
                m.d.comb += s_s.eq(Cat(self.i_h, self.r_o[:-1]))
                m.d.comb += self.o_h.eq(self.r_o[-1])
            with m.Case(self.Dir.R):
                m.d.comb += s_s.eq(Cat(self.r_o[ 1:], self.i_h))
                m.d.comb += self.o_h.eq(self.r_o[ 0])

        s_x = Signal(self.width)
        with m.Switch(dec_op.x):
            with m.Case(_XMux.AaB):
                m.d.comb += s_x.eq(self.i_a & self.i_b)
            with m.Case(_XMux.AoB):
                m.d.comb += s_x.eq(self.i_a | self.i_b)
            with m.Case(_XMux.AxB):
                m.d.comb += s_x.eq(self.i_a ^ self.i_b)
            with m.Case(_XMux.A):
                m.d.comb += s_x.eq(self.i_a)

        s_y = Signal(self.width)
        with m.Switch(dec_op.y):
            with m.Case(_YMux.Z):
                m.d.comb += s_y.eq(0)
            with m.Case(_YMux.S):
                m.d.comb += s_y.eq(s_s)
            with m.Case(_YMux.B):
                m.d.comb += s_y.eq(self.i_b)
            with m.Case(_YMux.nB):
                m.d.comb += s_y.eq(~self.i_b)

        s_p = Signal(self.width)
        m.d.comb += Cat(s_p, self.o_c).eq(s_x + s_y + self.i_c)

        with m.Switch(dec_op.o):
            with m.Case(_OMux.XpY):
                m.d.comb += self.o_o.eq(s_p)
            with m.Case(_OMux.Y):
                m.d.comb += self.o_o.eq(s_y)

        # http://teaching.idallen.com/cst8214/08w/notes/overflow.txt
        with m.Switch(Cat(s_x[-1], s_y[-1], self.o_o[-1])):
            with m.Case(0b100):
                m.d.comb += self.o_v.eq(1)
            with m.Case(0b011):
                m.d.comb += self.o_v.eq(1)

        m.d.comb += self.o_z.eq(self.o_o == 0)
        m.d.comb += self.o_s.eq(self.o_o[-1])

        # Conditional commit of the retained intermediate result.
        #
        # A cycle is *active* when an operation is requested (c_en) and the
        # downstream side is not stalled (c_stall).  Only an active operation
        # can have an effect: it commits unless it is cancelled or its
        # condition does not hold.  Every other cycle -- no request, condition
        # not met, cancelled, or stalled -- simply holds the previously
        # committed value.  This is what keeps input activity on i_a/i_b alone
        # from ever overwriting the value the next shift will consume, and it
        # is why a stall defers an update rather than performing it (so a
        # stall adds no work history).  While stalled the operation is still
        # pending, so a concurrent cancel is not reported either: what the
        # unit would hand over and the selection that goes with it stay
        # consistent until the stall is released.
        s_active = Signal()
        s_commit = Signal()
        s_cancel = Signal()
        m.d.comb += [
            s_active.eq(self.c_en & ~self.c_stall),
            s_cancel.eq(s_active & self.c_cancel),
            s_commit.eq(s_active & ~self.c_cancel & self.c_cond),
        ]

        with m.If(s_commit):
            m.d.sync += self.r_o.eq(self.o_o)
        # else: r_o keeps the last genuinely committed value (hold).

        m.d.comb += [
            self.o_update.eq(s_commit),
            self.o_cancel.eq(s_cancel),
            self.o_hold  .eq(~(s_commit | s_cancel)),
        ]

        return m

# -------------------------------------------------------------------------------------------------

import argparse
from amaranth import cli


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("-w", "--width", type=int, default=16)
    cli.main_parser(parser)

    args  = parser.parse_args()
    alsru = ALSRU(args.width)
    cli.main_runner(parser, args, alsru, name="alsru")
