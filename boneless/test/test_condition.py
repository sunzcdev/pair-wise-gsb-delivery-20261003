import unittest

from amaranth import Module
from amaranth.sim import Simulator

from ..gateware.core import ConditionTracker, ConditionView, CondSelector, CoreFSM
from ..arch.opcode import Instr
from ..arch.opcode import (
    R0, R1, R2, R3, R4, R5,
    MOVI, ADD, ADDI, AND, NOP,
)


FLAGS = ("z", "s", "c", "v")


def flags_as_int(ctx, view):
    value = 0
    for index, name in enumerate(FLAGS):
        value |= ctx.get(getattr(view, name)) << index
    return value


def make_flags(**overrides):
    value = dict(z=0, s=0, c=0, v=0)
    value.update(overrides)
    return value


class ConditionTrackerTestCase(unittest.TestCase):
    def setUp(self):
        self.dut = ConditionTracker()

    def simulate(self, testbench):
        sim = Simulator(self.dut)
        sim.add_clock(1e-6)
        sim.add_testbench(testbench)
        sim.run()

    async def _drive(self, ctx, flags=None, valid=0, cancel=0, stall=0):
        flags = make_flags() if flags is None else flags
        for name in FLAGS:
            ctx.set(getattr(self.dut.i_flags, name), flags.get(name, 0))
        ctx.set(self.dut.i_valid, valid)
        ctx.set(self.dut.i_cancel, cancel)
        ctx.set(self.dut.i_stall, stall)
        await ctx.tick()

    async def _retire(self, ctx, flags):
        await self._drive(ctx, flags, valid=1)

    def test_reset_is_empty_and_quiet(self):
        async def tb(ctx):
            self.assertEqual(flags_as_int(ctx, self.dut.o_flags), 0)
            self.assertEqual(ctx.get(self.dut.o_level), 0)
            self.assertEqual(ctx.get(self.dut.o_update), 0)
            for entry in self.dut.o_history:
                self.assertEqual(flags_as_int(ctx, entry), 0)
        self.simulate(tb)

    def test_retirement_visible_within_two_clocks(self):
        async def tb(ctx):
            await self._retire(ctx, make_flags(z=1, c=1))
            # one enabled clock after the commit edge the state is queryable
            self.assertEqual(flags_as_int(ctx, self.dut.o_flags), 0b0101)
            self.assertEqual(ctx.get(self.dut.o_level), 1)
            self.assertEqual(ctx.get(self.dut.o_update), 1)
            await self._drive(ctx)
            # the update strobe is exactly one clock wide
            self.assertEqual(ctx.get(self.dut.o_update), 0)
            self.assertEqual(flags_as_int(ctx, self.dut.o_flags), 0b0101)
        self.simulate(tb)

    def test_equal_value_rewrites_are_distinct_updates(self):
        async def tb(ctx):
            await self._retire(ctx, make_flags(z=1))
            await self._retire(ctx, make_flags(z=1))
            self.assertEqual(ctx.get(self.dut.o_level), 2)
            # two distinct events retained, newest at the head
            self.assertEqual(flags_as_int(ctx, self.dut.o_history[0]), 0b0001)
            self.assertEqual(flags_as_int(ctx, self.dut.o_history[1]), 0b0001)
            await self._retire(ctx, make_flags(z=1))
            # capacity is bounded by in-flight depth, not by execution steps
            self.assertEqual(ctx.get(self.dut.o_level), 2)
            self.assertEqual(flags_as_int(ctx, self.dut.o_history[1]), 0b0001)
        self.simulate(tb)

    def test_retaining_operation_keeps_visible_flags(self):
        async def tb(ctx):
            await self._retire(ctx, make_flags(s=1, v=1))
            visible = flags_as_int(ctx, self.dut.o_flags)
            level = ctx.get(self.dut.o_level)
            # a legal, flag-retaining operation (valid low) changes nothing
            await self._drive(ctx, make_flags(z=1, c=1), valid=0)
            self.assertEqual(flags_as_int(ctx, self.dut.o_flags), visible)
            self.assertEqual(ctx.get(self.dut.o_level), level)
            self.assertEqual(ctx.get(self.dut.o_update), 0)
            for _ in range(4):
                await self._drive(ctx, valid=0)
            self.assertEqual(flags_as_int(ctx, self.dut.o_flags), visible)
            self.assertEqual(ctx.get(self.dut.o_level), level)
        self.simulate(tb)

    def test_canceled_operation_is_flushed(self):
        async def tb(ctx):
            await self._retire(ctx, make_flags(c=1))
            visible = flags_as_int(ctx, self.dut.o_flags)
            level = ctx.get(self.dut.o_level)
            # canceled candidate never retires and must not be visible
            await self._drive(ctx, make_flags(z=1, s=1, v=1),
                              valid=1, cancel=1)
            self.assertEqual(flags_as_int(ctx, self.dut.o_flags), visible)
            self.assertEqual(ctx.get(self.dut.o_level), level)
            self.assertEqual(ctx.get(self.dut.o_update), 0)
            # a subsequent legal write follows its own operation rules
            await self._retire(ctx, make_flags(v=1))
            self.assertEqual(flags_as_int(ctx, self.dut.o_flags), 0b1000)
            self.assertEqual(ctx.get(self.dut.o_update), 1)
        self.simulate(tb)

    def test_stall_holds_branch_visible_state(self):
        async def tb(ctx):
            await self._retire(ctx, make_flags(c=0, z=1))
            held = flags_as_int(ctx, self.dut.o_flags)
            level = ctx.get(self.dut.o_level)
            # an equal-valued in-flight computation appears while stalled;
            # it must not change the branch-visible state ahead of retirement
            for _ in range(3):
                await self._drive(ctx, make_flags(c=1, z=1),
                                  valid=1, stall=1)
                self.assertEqual(flags_as_int(ctx, self.dut.o_flags), held)
                self.assertEqual(ctx.get(self.dut.o_level), level)
                self.assertEqual(ctx.get(self.dut.o_update), 0)
            # once the stall releases, the first legal write retires normally
            await self._retire(ctx, make_flags(c=1, z=1))
            self.assertEqual(flags_as_int(ctx, self.dut.o_flags), 0b0101)
            self.assertEqual(ctx.get(self.dut.o_level), level + 1)
        self.simulate(tb)

    def test_history_is_ordered_and_bounded(self):
        async def tb(ctx):
            await self._retire(ctx, make_flags(z=1))            # A: 0b0001
            await self._retire(ctx, make_flags(s=1))            # B: 0b0010
            await self._retire(ctx, make_flags(c=1))            # evicts A: 0b0100
            self.assertEqual(ctx.get(self.dut.o_level), 2)
            # newest state is at the head; oldest surviving state at the tail
            self.assertEqual(flags_as_int(ctx, self.dut.o_history[0]), 0b0100)
            self.assertEqual(flags_as_int(ctx, self.dut.o_history[1]), 0b0010)
            self.assertEqual(flags_as_int(ctx, self.dut.o_flags), 0b0100)
            await self._retire(ctx, make_flags(v=1))            # evicts B: 0b1000
            self.assertEqual(flags_as_int(ctx, self.dut.o_history[0]), 0b1000)
            self.assertEqual(flags_as_int(ctx, self.dut.o_history[1]), 0b0100)
        self.simulate(tb)

    def test_stall_releases_into_normal_operation(self):
        async def tb(ctx):
            for _ in range(2):
                await self._drive(ctx, make_flags(z=1), valid=1, stall=1)
            self.assertEqual(ctx.get(self.dut.o_level), 0)
            for _ in range(3):
                await self._retire(ctx, make_flags(z=1))
            self.assertEqual(ctx.get(self.dut.o_level), 2)
            self.assertEqual(flags_as_int(ctx, self.dut.o_flags), 0b0001)
        self.simulate(tb)


class ConditionViewTestCase(unittest.TestCase):
    def test_matches_cond_selector_for_retired_flags(self):
        design = Module()
        design.submodules.tracker = tracker = ConditionTracker()
        design.submodules.view = view = ConditionView()
        design.d.comb += view.i_flags.eq(tracker.o_flags)

        async def tb(ctx):
            # retire a state with z=1 and c=0 (a plain zero, no wrap)
            ctx.set(tracker.i_valid, 1)
            ctx.set(tracker.i_flags.z, 1)
            ctx.set(tracker.i_flags.c, 0)
            await ctx.tick()
            ctx.set(tracker.i_valid, 0)
            for cond in ConditionView.Cond:
                ctx.set(view.c_cond, cond)
                got = ctx.get(view.o_flag)
                z, s, c, v = 1, 0, 0, 0
                # expected value straight from the CondSelector equations
                if cond == CondSelector.Cond.Z:
                    expect = z
                elif cond == CondSelector.Cond.S:
                    expect = s
                elif cond == CondSelector.Cond.C:
                    expect = c
                elif cond == CondSelector.Cond.V:
                    expect = v
                elif cond == CondSelector.Cond.nCoZ:
                    expect = (~c & 1) | z
                elif cond == CondSelector.Cond.SxV:
                    expect = s ^ v
                elif cond == CondSelector.Cond.SxVoZ:
                    expect = (s ^ v) | z
                else:  # Cond.A
                    expect = 1
                self.assertEqual(got, expect, msg=f"cond={cond}")
        sim = Simulator(design)
        sim.add_clock(1e-6)
        sim.add_testbench(tb)
        sim.run()


class ZeroVersusWrapIntegrationTestCase(unittest.TestCase):
    """End-to-end identity scenario on the retiring core.

    Two arithmetic instructions leave a zero data word: one computes 0+0
    (zero input, no carry) and the other computes 0xffff+1 (carry wrap).
    The debug retirement interface must expose distinct condition states and
    record one update event per actual flag-writing instruction, even when a
    later instruction produces the same data value again.
    """

    def _build(self, code):
        from amaranth.lib import memory
        depth = 16
        # NOP is a legal, flag-retaining instruction: it keeps the core
        # running through the unused memory without retiring any flag event.
        fill = Instr.assemble([NOP(0)])[0]
        words = [*code, *[fill] * (depth - len(code))]
        mem_data = memory.MemoryData(shape=16, depth=depth, init=words)
        dut = CoreFSM(reset_pc=8, reset_w=0, mem_data=mem_data)
        return dut

    def test_zero_and_wrap_are_distinct_retirements(self):
        code = Instr.assemble([
            MOVI(R0, 0x0000),
            MOVI(R1, 0xffff),
            ADD(R2, R0, R0),     # 0+0      -> data 0x0000, Z=1 C=0
            ADD(R3, R1, R1),     # -1 + -1  -> 0xfffe,   Z=0 C=1
            ADDI(R4, R1, 1),     # 0xffff+1 -> 0x0000,  Z=1 C=1 (wrap)
            AND(R5, R0, R0),     # 0&0      -> 0x0000,  Z=1, retains C,V
        ])
        dut = self._build(code)

        async def tb(ctx):
            updates = []
            pending = False
            for _ in range(200):
                await ctx.tick()
                if pending:
                    # the edge after the retirement strobe: the committed
                    # flags are now the visible condition state
                    updates.append((
                        ctx.get(dut.o_cond_flags.z),
                        ctx.get(dut.o_cond_flags.s),
                        ctx.get(dut.o_cond_flags.c),
                        ctx.get(dut.o_cond_flags.v),
                    ))
                    pending = False
                    if len(updates) >= 4:
                        break
                elif ctx.get(dut.o_cond_update):
                    pending = True
            # four flag-writing instructions retired, each recorded once
            self.assertEqual(len(updates), 4)
            # ADD 0+0: zero data, no carry
            self.assertEqual(updates[0], (1, 0, 0, 0))
            # ADD 0xffff+0xffff: nonzero data, carry set
            self.assertEqual(updates[1], (0, 1, 1, 0))
            # ADDI 0xffff+1: zero data again; carry distinguishes the wrap
            # from the plain zero above even though the data word is identical
            self.assertEqual(updates[2], (1, 0, 1, 0))
            # AND 0&0 also yields zero data; the debug record carries the
            # ALSRU's raw carry/overflow for this operation, so this third
            # zero-result retirement is again distinguishable from the first
            self.assertEqual(updates[3], (1, 0, 0, 0))
            self.assertEqual(ctx.get(dut.o_cond_level),
                             ConditionTracker.depth)
        sim = Simulator(dut)
        sim.add_clock(1e-6)
        sim.add_testbench(tb)
        sim.run()

    def test_stall_freezes_retirement_history(self):
        code = Instr.assemble([
            MOVI(R0, 0x0000),
            ADD(R1, R0, R0),
            ADD(R2, R0, R0),
            ADD(R3, R0, R0),
        ])
        dut = self._build(code)

        async def tb(ctx):
            stalls_seen = 0
            frozen_level = None
            for _ in range(220):
                if ctx.get(dut.o_done) and stalls_seen < 4:
                    ctx.set(dut.i_stall, 1)
                    stalls_seen += 1
                    frozen_level = ctx.get(dut.o_cond_level)
                elif ctx.get(dut.o_done):
                    ctx.set(dut.i_stall, 0)
                await ctx.tick()
                if stalls_seen and ctx.get(dut.i_stall):
                    # while stalled the debug record must not move at all
                    self.assertEqual(ctx.get(dut.o_cond_update), 0)
                    if frozen_level is not None:
                        self.assertEqual(ctx.get(dut.o_cond_level),
                                         frozen_level)
            # history never exceeds in-flight capacity regardless of run length
            self.assertLessEqual(ctx.get(dut.o_cond_level),
                                 ConditionTracker.depth)
        sim = Simulator(dut)
        sim.add_clock(1e-6)
        sim.add_testbench(tb)
        sim.run()

    def test_cancel_discards_candidate_on_core(self):
        code = Instr.assemble([
            MOVI(R0, 0x0000),
            ADD(R1, R0, R0),
            ADD(R2, R0, R0),
        ])
        dut = self._build(code)

        async def tb(ctx):
            retired = 0
            canceled = 0
            for _ in range(160):
                # The flush control is sampled on the retirement edge, so arm
                # it whenever an ALU-class instruction is the one in flight.
                is_alu = (ctx.get(dut.r_insn) & 0xe000) == 0
                ctx.set(dut.i_cancel, 1 if is_alu else 0)
                if is_alu and ctx.get(dut.o_done):
                    canceled += 1
                await ctx.tick()
                if ctx.get(dut.o_cond_update):
                    retired += 1
            self.assertGreater(canceled, 0)
            self.assertEqual(retired, 0)
            self.assertEqual(ctx.get(dut.o_cond_level), 0)
            # once flushing stops, a normal legal write retires again
            ctx.set(dut.i_cancel, 0)
            saw_update = False
            for _ in range(80):
                await ctx.tick()
                if ctx.get(dut.o_cond_update):
                    saw_update = True
                    break
            self.assertTrue(saw_update)
        sim = Simulator(dut)
        sim.add_clock(1e-6)
        sim.add_testbench(tb)
        sim.run()
