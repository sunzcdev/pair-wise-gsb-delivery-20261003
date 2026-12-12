import shutil
import unittest

from amaranth import *
from amaranth.asserts import *
from amaranth.sim import *

from minerva.units.divider import *
from minerva.isa import Funct3
from minerva.test.utils import FormalTestCase


def test_op(funct3, src1, src2, result):
    def test(self):
        sim = Simulator(self.dut)

        async def testbench(ctx):
            ctx.set(self.dut.x_op, funct3)
            ctx.set(self.dut.x_src1, src1)
            ctx.set(self.dut.x_src2, src2)
            ctx.set(self.dut.x_valid, 1)
            ctx.set(self.dut.x_ready, 1)
            await ctx.tick()
            ctx.set(self.dut.x_valid, 0)
            await ctx.tick()
            while ctx.get(self.dut.m_busy):
                await ctx.tick()
            self.assertEqual(ctx.get(self.dut.m_result), result)

        sim.add_clock(1e-6)
        sim.add_testbench(testbench)
        with sim.write_vcd(vcd_file="dump.vcd"):
            sim.run()

    return test


class DividerTestCase(unittest.TestCase):
    def setUp(self):
        self.dut = Divider()

    # Test cases are taken from the riscv-compliance testbench:
    # https://github.com/riscv/riscv-compliance/tree/master/riscv-test-suite/rv32im

    # DIV ------------------------------------------------------------------------

    test_div_0   = test_op(Funct3.DIV,  0x00000000, 0x00000000, result=0xffffffff)
    test_div_1   = test_op(Funct3.DIV,  0x00000000, 0x00000001, result=0x00000000)
    test_div_2   = test_op(Funct3.DIV,  0x00000000, 0xffffffff, result=0x00000000)
    test_div_3   = test_op(Funct3.DIV,  0x00000000, 0x7fffffff, result=0x00000000)
    test_div_4   = test_op(Funct3.DIV,  0x00000000, 0x80000000, result=0x00000000)

    test_div_5   = test_op(Funct3.DIV,  0x00000001, 0x00000000, result=0xffffffff)
    test_div_6   = test_op(Funct3.DIV,  0x00000001, 0x00000001, result=0x00000001)
    test_div_7   = test_op(Funct3.DIV,  0x00000001, 0xffffffff, result=0xffffffff)
    test_div_8   = test_op(Funct3.DIV,  0x00000001, 0x7fffffff, result=0x00000000)
    test_div_9   = test_op(Funct3.DIV,  0x00000001, 0x80000000, result=0x00000000)

    test_div_10  = test_op(Funct3.DIV,  0xffffffff, 0x00000000, result=0xffffffff)
    test_div_11  = test_op(Funct3.DIV,  0xffffffff, 0x00000001, result=0xffffffff)
    test_div_12  = test_op(Funct3.DIV,  0xffffffff, 0xffffffff, result=0x00000001)
    test_div_13  = test_op(Funct3.DIV,  0xffffffff, 0x7fffffff, result=0x00000000)
    test_div_14  = test_op(Funct3.DIV,  0xffffffff, 0x80000000, result=0x00000000)

    test_div_15  = test_op(Funct3.DIV,  0x7fffffff, 0x00000000, result=0xffffffff)
    test_div_16  = test_op(Funct3.DIV,  0x7fffffff, 0x00000001, result=0x7fffffff)
    test_div_17  = test_op(Funct3.DIV,  0x7fffffff, 0xffffffff, result=0x80000001)
    test_div_18  = test_op(Funct3.DIV,  0x7fffffff, 0x7fffffff, result=0x00000001)
    test_div_19  = test_op(Funct3.DIV,  0x7fffffff, 0x80000000, result=0x00000000)

    test_div_20  = test_op(Funct3.DIV,  0x80000000, 0x00000000, result=0xffffffff)
    test_div_21  = test_op(Funct3.DIV,  0x80000000, 0x00000001, result=0x80000000)
    test_div_22  = test_op(Funct3.DIV,  0x80000000, 0xffffffff, result=0x80000000)
    test_div_23  = test_op(Funct3.DIV,  0x80000000, 0x7fffffff, result=0xffffffff)
    test_div_24  = test_op(Funct3.DIV,  0x80000000, 0x80000000, result=0x00000001)

    # DIVU -----------------------------------------------------------------------

    test_divu_0  = test_op(Funct3.DIVU, 0x00000000, 0x00000000, result=0xffffffff)
    test_divu_1  = test_op(Funct3.DIVU, 0x00000000, 0x00000001, result=0x00000000)
    test_divu_2  = test_op(Funct3.DIVU, 0x00000000, 0xffffffff, result=0x00000000)
    test_divu_3  = test_op(Funct3.DIVU, 0x00000000, 0x7fffffff, result=0x00000000)
    test_divu_4  = test_op(Funct3.DIVU, 0x00000000, 0x80000000, result=0x00000000)

    test_divu_5  = test_op(Funct3.DIVU, 0x00000001, 0x00000000, result=0xffffffff)
    test_divu_6  = test_op(Funct3.DIVU, 0x00000001, 0x00000001, result=0x00000001)
    test_divu_7  = test_op(Funct3.DIVU, 0x00000001, 0xffffffff, result=0x00000000)
    test_divu_8  = test_op(Funct3.DIVU, 0x00000001, 0x7fffffff, result=0x00000000)
    test_divu_9  = test_op(Funct3.DIVU, 0x00000001, 0x80000000, result=0x00000000)

    test_divu_10 = test_op(Funct3.DIVU, 0xffffffff, 0x00000000, result=0xffffffff)
    test_divu_11 = test_op(Funct3.DIVU, 0xffffffff, 0x00000001, result=0xffffffff)
    test_divu_12 = test_op(Funct3.DIVU, 0xffffffff, 0xffffffff, result=0x00000001)
    test_divu_13 = test_op(Funct3.DIVU, 0xffffffff, 0x7fffffff, result=0x00000002)
    test_divu_14 = test_op(Funct3.DIVU, 0xffffffff, 0x80000000, result=0x00000001)

    test_divu_15 = test_op(Funct3.DIVU, 0x7fffffff, 0x00000000, result=0xffffffff)
    test_divu_16 = test_op(Funct3.DIVU, 0x7fffffff, 0x00000001, result=0x7fffffff)
    test_divu_17 = test_op(Funct3.DIVU, 0x7fffffff, 0xffffffff, result=0x00000000)
    test_divu_18 = test_op(Funct3.DIVU, 0x7fffffff, 0x7fffffff, result=0x00000001)
    test_divu_19 = test_op(Funct3.DIVU, 0x7fffffff, 0x80000000, result=0x00000000)

    test_divu_20 = test_op(Funct3.DIVU, 0x80000000, 0x00000000, result=0xffffffff)
    test_divu_21 = test_op(Funct3.DIVU, 0x80000000, 0x00000001, result=0x80000000)
    test_divu_22 = test_op(Funct3.DIVU, 0x80000000, 0xffffffff, result=0x00000000)
    test_divu_23 = test_op(Funct3.DIVU, 0x80000000, 0x7fffffff, result=0x00000001)
    test_divu_24 = test_op(Funct3.DIVU, 0x80000000, 0x80000000, result=0x00000001)

    # REM ------------------------------------------------------------------------

    test_rem_0   = test_op(Funct3.REM,  0x00000000, 0x00000000, result=0x00000000)
    test_rem_1   = test_op(Funct3.REM,  0x00000000, 0x00000001, result=0x00000000)
    test_rem_2   = test_op(Funct3.REM,  0x00000000, 0xffffffff, result=0x00000000)
    test_rem_3   = test_op(Funct3.REM,  0x00000000, 0x7fffffff, result=0x00000000)
    test_rem_4   = test_op(Funct3.REM,  0x00000000, 0x80000000, result=0x00000000)

    test_rem_5   = test_op(Funct3.REM,  0x00000001, 0x00000000, result=0x00000001)
    test_rem_6   = test_op(Funct3.REM,  0x00000001, 0x00000001, result=0x00000000)
    test_rem_7   = test_op(Funct3.REM,  0x00000001, 0xffffffff, result=0x00000000)
    test_rem_8   = test_op(Funct3.REM,  0x00000001, 0x7fffffff, result=0x00000001)
    test_rem_9   = test_op(Funct3.REM,  0x00000001, 0x80000000, result=0x00000001)

    test_rem_10  = test_op(Funct3.REM,  0xffffffff, 0x00000000, result=0xffffffff)
    test_rem_11  = test_op(Funct3.REM,  0xffffffff, 0x00000001, result=0x00000000)
    test_rem_12  = test_op(Funct3.REM,  0xffffffff, 0xffffffff, result=0x00000000)
    test_rem_13  = test_op(Funct3.REM,  0xffffffff, 0x7fffffff, result=0xffffffff)
    test_rem_14  = test_op(Funct3.REM,  0xffffffff, 0x80000000, result=0xffffffff)

    test_rem_15  = test_op(Funct3.REM,  0x7fffffff, 0x00000000, result=0x7fffffff)
    test_rem_16  = test_op(Funct3.REM,  0x7fffffff, 0x00000001, result=0x00000000)
    test_rem_17  = test_op(Funct3.REM,  0x7fffffff, 0xffffffff, result=0x00000000)
    test_rem_18  = test_op(Funct3.REM,  0x7fffffff, 0x7fffffff, result=0x00000000)
    test_rem_19  = test_op(Funct3.REM,  0x7fffffff, 0x80000000, result=0x7fffffff)

    test_rem_20  = test_op(Funct3.REM,  0x80000000, 0x00000000, result=0x80000000)
    test_rem_21  = test_op(Funct3.REM,  0x80000000, 0x00000001, result=0x00000000)
    test_rem_22  = test_op(Funct3.REM,  0x80000000, 0xffffffff, result=0x00000000)
    test_rem_23  = test_op(Funct3.REM,  0x80000000, 0x7fffffff, result=0xffffffff)
    test_rem_24  = test_op(Funct3.REM,  0x80000000, 0x80000000, result=0x00000000)

    # REMU -----------------------------------------------------------------------

    test_remu_0  = test_op(Funct3.REMU, 0x00000000, 0x00000000, result=0x00000000)
    test_remu_1  = test_op(Funct3.REMU, 0x00000000, 0x00000001, result=0x00000000)
    test_remu_2  = test_op(Funct3.REMU, 0x00000000, 0xffffffff, result=0x00000000)
    test_remu_3  = test_op(Funct3.REMU, 0x00000000, 0x7fffffff, result=0x00000000)
    test_remu_4  = test_op(Funct3.REMU, 0x00000000, 0x80000000, result=0x00000000)

    test_remu_5  = test_op(Funct3.REMU, 0x00000001, 0x00000000, result=0x00000001)
    test_remu_6  = test_op(Funct3.REMU, 0x00000001, 0x00000001, result=0x00000000)
    test_remu_7  = test_op(Funct3.REMU, 0x00000001, 0xffffffff, result=0x00000001)
    test_remu_8  = test_op(Funct3.REMU, 0x00000001, 0x7fffffff, result=0x00000001)
    test_remu_9  = test_op(Funct3.REMU, 0x00000001, 0x80000000, result=0x00000001)

    test_remu_10 = test_op(Funct3.REMU, 0xffffffff, 0x00000000, result=0xffffffff)
    test_remu_11 = test_op(Funct3.REMU, 0xffffffff, 0x00000001, result=0x00000000)
    test_remu_12 = test_op(Funct3.REMU, 0xffffffff, 0xffffffff, result=0x00000000)
    test_remu_13 = test_op(Funct3.REMU, 0xffffffff, 0x7fffffff, result=0x00000001)
    test_remu_14 = test_op(Funct3.REMU, 0xffffffff, 0x80000000, result=0x7fffffff)

    test_remu_15 = test_op(Funct3.REMU, 0x7fffffff, 0x00000000, result=0x7fffffff)
    test_remu_16 = test_op(Funct3.REMU, 0x7fffffff, 0x00000001, result=0x00000000)
    test_remu_17 = test_op(Funct3.REMU, 0x7fffffff, 0xffffffff, result=0x7fffffff)
    test_remu_18 = test_op(Funct3.REMU, 0x7fffffff, 0x7fffffff, result=0x00000000)
    test_remu_19 = test_op(Funct3.REMU, 0x7fffffff, 0x80000000, result=0x7fffffff)

    test_remu_20 = test_op(Funct3.REMU, 0x80000000, 0x00000000, result=0x80000000)
    test_remu_21 = test_op(Funct3.REMU, 0x80000000, 0x00000001, result=0x00000000)
    test_remu_22 = test_op(Funct3.REMU, 0x80000000, 0xffffffff, result=0x80000000)
    test_remu_23 = test_op(Funct3.REMU, 0x80000000, 0x7fffffff, result=0x00000001)
    test_remu_24 = test_op(Funct3.REMU, 0x80000000, 0x80000000, result=0x00000000)


class DividerKillTestCase(unittest.TestCase):
    def setUp(self):
        self.dut = Divider()

    def run_sim(self, testbench):
        sim = Simulator(self.dut)
        sim.add_clock(1e-6)
        sim.add_testbench(testbench)
        sim.run()

    def test_cancel_releases_busy_within_two_cycles(self):
        async def testbench(ctx):
            # Start a long division.
            ctx.set(self.dut.x_op, Funct3.DIV)
            ctx.set(self.dut.x_src1, 0x00001234)
            ctx.set(self.dut.x_src2, 0x00000011)
            ctx.set(self.dut.x_valid, 1)
            ctx.set(self.dut.x_ready, 1)
            await ctx.tick()
            ctx.set(self.dut.x_valid, 0)
            # The division is now in flight.
            for _ in range(4):
                self.assertEqual(ctx.get(self.dut.m_busy), 1)
                await ctx.tick()
            # The instruction that started it is killed.
            ctx.set(self.dut.m_kill, 1)
            await ctx.tick()
            ctx.set(self.dut.m_kill, 0)
            # The unit must release acceptance within at most two cycles.
            for _ in range(2):
                if not ctx.get(self.dut.m_busy):
                    break
                await ctx.tick()
            self.assertEqual(ctx.get(self.dut.m_busy), 0)

        self.run_sim(testbench)

    def test_cancel_then_identical_operands(self):
        # After a cancelled long division, a new division with identical
        # operands must be accepted immediately and run to completion on
        # its own; the first not-busy after the cancel belongs to the
        # cancelled run, not to the new request.
        async def testbench(ctx):
            ctx.set(self.dut.x_op, Funct3.DIV)
            ctx.set(self.dut.x_src1, 0x00001234)
            ctx.set(self.dut.x_src2, 0x00000011)
            ctx.set(self.dut.x_ready, 1)
            # First acceptance.
            ctx.set(self.dut.x_valid, 1)
            await ctx.tick()
            ctx.set(self.dut.x_valid, 0)
            for _ in range(4):
                self.assertEqual(ctx.get(self.dut.m_busy), 1)
                await ctx.tick()
            # The first division is killed; the unit is released at once.
            ctx.set(self.dut.m_kill, 1)
            await ctx.tick()
            ctx.set(self.dut.m_kill, 0)
            self.assertEqual(ctx.get(self.dut.m_busy), 0)
            # Input gap while the pipeline refills.
            for _ in range(4):
                self.assertEqual(ctx.get(self.dut.m_busy), 0)
                await ctx.tick()
            # An identical division arrives; it is accepted immediately.
            ctx.set(self.dut.x_valid, 1)
            await ctx.tick()
            ctx.set(self.dut.x_valid, 0)
            self.assertEqual(ctx.get(self.dut.m_busy), 1)
            # It completes after its own full run, with its own result.
            cycles = 0
            while ctx.get(self.dut.m_busy):
                await ctx.tick()
                cycles += 1
            self.assertGreaterEqual(cycles, 30)
            self.assertEqual(ctx.get(self.dut.m_result), 0x00000112)

        self.run_sim(testbench)

    def test_cancel_then_divide_by_zero(self):
        # A cancel and a divide-by-zero immediate result may appear on
        # adjacent cycles; the result read afterwards is the one that was
        # actually accepted.
        async def testbench(ctx):
            ctx.set(self.dut.x_op, Funct3.DIV)
            ctx.set(self.dut.x_src1, 0x00001234)
            ctx.set(self.dut.x_src2, 0x00000011)
            ctx.set(self.dut.x_ready, 1)
            ctx.set(self.dut.x_valid, 1)
            await ctx.tick()
            ctx.set(self.dut.x_valid, 0)
            await ctx.tick()
            await ctx.tick()
            # Cancel the long division...
            ctx.set(self.dut.m_kill, 1)
            await ctx.tick()
            ctx.set(self.dut.m_kill, 0)
            self.assertEqual(ctx.get(self.dut.m_busy), 0)
            # ...and accept a divide-by-zero on the next cycle.
            ctx.set(self.dut.x_src2, 0x00000000)
            ctx.set(self.dut.x_valid, 1)
            await ctx.tick()
            ctx.set(self.dut.x_valid, 0)
            # Short path: no busy cycle, immediate special value.
            self.assertEqual(ctx.get(self.dut.m_busy), 0)
            self.assertEqual(ctx.get(self.dut.m_result), 0xffffffff)

        self.run_sim(testbench)

    def test_cancel_then_signed_overflow(self):
        async def testbench(ctx):
            ctx.set(self.dut.x_op, Funct3.DIV)
            ctx.set(self.dut.x_src1, 0x00001234)
            ctx.set(self.dut.x_src2, 0x00000011)
            ctx.set(self.dut.x_ready, 1)
            ctx.set(self.dut.x_valid, 1)
            await ctx.tick()
            ctx.set(self.dut.x_valid, 0)
            await ctx.tick()
            ctx.set(self.dut.m_kill, 1)
            await ctx.tick()
            ctx.set(self.dut.m_kill, 0)
            self.assertEqual(ctx.get(self.dut.m_busy), 0)
            # Signed overflow (-2**31 / -1) returns immediately.
            ctx.set(self.dut.x_src1, 0x80000000)
            ctx.set(self.dut.x_src2, 0xffffffff)
            ctx.set(self.dut.x_valid, 1)
            await ctx.tick()
            ctx.set(self.dut.x_valid, 0)
            self.assertEqual(ctx.get(self.dut.m_busy), 0)
            self.assertEqual(ctx.get(self.dut.m_result), 0x80000000)

        self.run_sim(testbench)

    def test_completed_result_retained_while_waiting(self):
        # A completed result that is still waiting to be committed must be
        # retained across input gaps and kill pulses while idle.
        async def testbench(ctx):
            ctx.set(self.dut.x_op, Funct3.DIV)
            ctx.set(self.dut.x_src1, 0xdeadbeef)
            ctx.set(self.dut.x_src2, 0x00000000)
            ctx.set(self.dut.x_ready, 1)
            ctx.set(self.dut.x_valid, 1)
            await ctx.tick()
            ctx.set(self.dut.x_valid, 0)
            self.assertEqual(ctx.get(self.dut.m_result), 0xffffffff)
            # Killing while idle has no effect on the retained result.
            ctx.set(self.dut.m_kill, 1)
            await ctx.tick()
            ctx.set(self.dut.m_kill, 0)
            self.assertEqual(ctx.get(self.dut.m_busy), 0)
            self.assertEqual(ctx.get(self.dut.m_result), 0xffffffff)
            # Neither does a legal input gap.
            for _ in range(3):
                await ctx.tick()
            self.assertEqual(ctx.get(self.dut.m_result), 0xffffffff)

        self.run_sim(testbench)

    def test_legal_input_gap_does_not_cancel(self):
        # x_valid deasserting while a division is in flight (e.g. a bubble
        # in the previous pipeline stage, with backpressure) is not a
        # cancellation; the division completes normally.
        async def testbench(ctx):
            ctx.set(self.dut.x_op, Funct3.DIVU)
            ctx.set(self.dut.x_src1, 0xfffffffe)
            ctx.set(self.dut.x_src2, 0x00000002)
            ctx.set(self.dut.x_valid, 1)
            ctx.set(self.dut.x_ready, 1)
            await ctx.tick()
            ctx.set(self.dut.x_valid, 0)
            ctx.set(self.dut.x_ready, 0)
            for _ in range(10):
                await ctx.tick()
                self.assertEqual(ctx.get(self.dut.m_busy), 1)
            ctx.set(self.dut.x_ready, 1)
            while ctx.get(self.dut.m_busy):
                await ctx.tick()
            self.assertEqual(ctx.get(self.dut.m_result), 0x7fffffff)

        self.run_sim(testbench)

    def test_same_operands_twice_without_cancel(self):
        # Repeating the same operands without any cancel: each run is
        # accepted and completes on its own.
        async def testbench(ctx):
            ctx.set(self.dut.x_op, Funct3.DIV)
            ctx.set(self.dut.x_src1, 0x00001234)
            ctx.set(self.dut.x_src2, 0x00000011)
            ctx.set(self.dut.x_ready, 1)
            for _ in range(2):
                ctx.set(self.dut.x_valid, 1)
                await ctx.tick()
                ctx.set(self.dut.x_valid, 0)
                while ctx.get(self.dut.m_busy):
                    await ctx.tick()
                self.assertEqual(ctx.get(self.dut.m_result), 0x00000112)

        self.run_sim(testbench)


class DividerSpec(Elaboratable):
    def __init__(self, divider):
        self.divider = divider

    def elaborate(self, platform):
        m = Module()
        m.submodules.dut = dut = self.divider

        # Drive every input arbitrarily: any number of cancellations or
        # waits may happen.
        m.d.comb += [
            dut.x_op   .eq(AnySeq(3)),
            dut.x_src1 .eq(AnySeq(32)),
            dut.x_src2 .eq(AnySeq(32)),
            dut.x_valid.eq(AnySeq(1)),
            dut.x_ready.eq(AnySeq(1)),
            dut.m_kill .eq(AnySeq(1)),
        ]

        # The active state of the unit is bounded: no busy run may exceed
        # the length of one full division.
        busy_cycles = Signal(range(64))
        with m.If(dut.m_busy):
            m.d.sync += busy_cycles.eq(busy_cycles + 1)
        with m.Else():
            m.d.sync += busy_cycles.eq(0)
        m.d.comb += Assert(busy_cycles < 34)

        # A cancelled division releases the unit on the next cycle.
        killed = Signal()
        with m.If(dut.m_busy & dut.m_kill):
            m.d.sync += killed.eq(1)
        with m.Elif(~dut.m_busy):
            m.d.sync += killed.eq(0)
        with m.If(killed):
            m.d.comb += Assert(~dut.m_busy)

        return m


class DividerFormalTestCase(FormalTestCase):
    @unittest.skipUnless(shutil.which("pdm"),
                         "formal verification toolchain not available")
    def test_divider(self):
        self.assertFormal(DividerSpec(Divider()), mode="bmc", depth=40)
