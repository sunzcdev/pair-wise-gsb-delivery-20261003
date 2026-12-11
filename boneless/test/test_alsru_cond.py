import unittest

from amaranth import Fragment
from amaranth.sim import Simulator

from ..gateware.alsru import ALSRU


class _TB:
    """Small synchronous testbench helper around one ALSRU instance."""

    def __init__(self, dut):
        self.dut = dut

    def run(self, body):
        sim = Simulator(self.dut)
        sim.add_clock(1e-6)
        sim.add_testbench(body)
        sim.run()


def _set_gates(ctx, dut, *, en=1, cond=1, cancel=0, stall=0):
    ctx.set(dut.c_en, en)
    ctx.set(dut.c_cond, cond)
    ctx.set(dut.c_cancel, cancel)
    ctx.set(dut.c_stall, stall)


class ConditionalCommitTestCase(unittest.TestCase):
    def setUp(self):
        self.width = 8
        self.dut = ALSRU(self.width)

    def _run(self, body):
        _TB(self.dut).run(body)

    def test_undriven_request_holds_by_default(self):
        """With no request the unit holds, so input changes cannot leak."""
        dut = self.dut
        rows = []

        async def tb(ctx):
            ctx.set(dut.c_op, dut.Op.B)
            ctx.set(dut.i_b, 0x55)
            await ctx.tick()  # c_en defaults low: no commit
            rows.append(ctx.get(dut.r_o))

            ctx.set(dut.i_b, 0xAA)
            await ctx.tick()
            rows.append(ctx.get(dut.r_o))

        self._run(tb)
        self.assertEqual(rows, [0, 0])

    def test_retained_sample_is_not_overwritten_without_request(self):
        """The 85 -> 170 sample: an ungranted cycle must not replace r_o."""
        dut = self.dut
        rows = []

        async def tb(ctx):
            ctx.set(dut.c_op, dut.Op.B)
            ctx.set(dut.i_b, 85)
            _set_gates(ctx, dut)
            await ctx.tick()
            rows.append(("first", ctx.get(dut.r_o)))

            # Input changes without any granted request.
            ctx.set(dut.i_b, 170)
            _set_gates(ctx, dut, en=0)
            rows.append(("view_only", ctx.get(dut.o_o)))
            await ctx.tick()
            rows.append(("held", ctx.get(dut.r_o)))

            # The following shift consumes the retained value.
            ctx.set(dut.c_op, dut.Op.SLR)
            ctx.set(dut.c_dir, dut.Dir.R)
            ctx.set(dut.i_h, 0)
            ctx.set(dut.c_en, 0)
            rows.append(("shift", ctx.get(dut.o_o)))

        self._run(tb)
        self.assertEqual(rows, [("first", 85), ("view_only", 170),
                                ("held", 85), ("shift", 85 >> 1)])

    def test_condition_false_holds_old_value(self):
        dut = self.dut
        rows = []

        async def tb(ctx):
            ctx.set(dut.c_op, dut.Op.B)
            ctx.set(dut.i_b, 0x33)
            _set_gates(ctx, dut)
            await ctx.tick()

            ctx.set(dut.i_b, 0x44)
            _set_gates(ctx, dut, en=1, cond=0)
            rows.append(("cond_false_update", ctx.get(dut.o_update)))
            await ctx.tick()
            rows.append(("cond_false_held", ctx.get(dut.r_o)))

        self._run(tb)
        self.assertEqual(rows, [("cond_false_update", 0), ("cond_false_held", 0x33)])

    def test_ungranted_holds_even_with_condition_true(self):
        dut = self.dut
        rows = []

        async def tb(ctx):
            ctx.set(dut.c_op, dut.Op.B)
            ctx.set(dut.i_b, 0x21)
            _set_gates(ctx, dut)
            await ctx.tick()

            ctx.set(dut.i_b, 0x22)
            _set_gates(ctx, dut, en=0, cond=1)
            rows.append(("ungranted_update", ctx.get(dut.o_update)))
            await ctx.tick()
            rows.append(("ungranted_held", ctx.get(dut.r_o)))

        self._run(tb)
        self.assertEqual(rows, [("ungranted_update", 0), ("ungranted_held", 0x21)])

    def test_equal_value_commit_is_still_observable(self):
        dut = self.dut
        rows = []

        async def tb(ctx):
            ctx.set(dut.c_op, dut.Op.B)
            ctx.set(dut.i_b, 0x55)
            _set_gates(ctx, dut)
            await ctx.tick()
            rows.append(("first", ctx.get(dut.r_o), ctx.get(dut.o_update)))

            # Commit the same value again: r_o is unchanged but a real
            # write occurred.
            rows.append(("pre_equal", ctx.get(dut.o_update), ctx.get(dut.o_hold)))
            await ctx.tick()
            rows.append(("after_equal", ctx.get(dut.r_o)))

        self._run(tb)
        self.assertEqual(rows, [("first", 0x55, 1),
                                ("pre_equal", 1, 0),
                                ("after_equal", 0x55)])

    def test_status_outputs_are_mutually_exclusive(self):
        dut = self.dut

        async def tb(ctx):
            for en, cond, cancel, stall in [
                    (1, 1, 0, 0), (0, 1, 0, 0), (1, 0, 0, 0),
                    (1, 1, 1, 0), (1, 1, 0, 1), (1, 1, 1, 1)]:
                _set_gates(ctx, dut, en=en, cond=cond, cancel=cancel, stall=stall)
                update = ctx.get(dut.o_update)
                cancel_o = ctx.get(dut.o_cancel)
                hold = ctx.get(dut.o_hold)
                self.assertEqual(update + cancel_o + hold, 1,
                                 msg=f"en={en} cond={cond} cancel={cancel} stall={stall}")

        self._run(tb)

    def test_cancelled_operation_does_not_commit(self):
        dut = self.dut
        rows = []

        async def tb(ctx):
            ctx.set(dut.c_op, dut.Op.B)
            ctx.set(dut.i_b, 0x12)
            _set_gates(ctx, dut)
            await ctx.tick()

            # A requested+cancelled write must be classified as cancel, not
            # as update or hold, and must not alter r_o.
            ctx.set(dut.i_b, 0xEE)
            _set_gates(ctx, dut, en=1, cond=1, cancel=1)
            rows.append(("cancel_strobe", ctx.get(dut.o_cancel),
                         ctx.get(dut.o_update), ctx.get(dut.o_hold)))
            await ctx.tick()
            rows.append(("after_cancel", ctx.get(dut.r_o)))

            # Next legal write is governed by its own rules.
            ctx.set(dut.i_b, 0x7F)
            _set_gates(ctx, dut)
            await ctx.tick()
            rows.append(("after_next", ctx.get(dut.r_o)))

        self._run(tb)
        self.assertEqual(rows, [("cancel_strobe", 1, 0, 0),
                                ("after_cancel", 0x12),
                                ("after_next", 0x7F)])

    def test_cancel_does_not_roll_back_other_commits(self):
        dut = self.dut
        rows = []

        async def tb(ctx):
            ctx.set(dut.c_op, dut.Op.B)
            for value in (0x10, 0x20, 0x33, 0x40):
                ctx.set(dut.i_b, value)
                _set_gates(ctx, dut)
                await ctx.tick()
                rows.append((value, ctx.get(dut.r_o), ctx.get(dut.o_update)))

            # Interleave one cancellation between two commits.
            ctx.set(dut.i_b, 0x99)
            _set_gates(ctx, dut, cancel=1)
            rows.append(("cancel", ctx.get(dut.o_cancel), ctx.get(dut.r_o)))
            await ctx.tick()
            rows.append(("held_after_cancel", ctx.get(dut.r_o)))

            ctx.set(dut.i_b, 0x50)
            _set_gates(ctx, dut)
            await ctx.tick()
            rows.append(("next", ctx.get(dut.r_o)))

        self._run(tb)
        self.assertEqual(rows[:4], [(0x10, 0x10, 1), (0x20, 0x20, 1),
                                    (0x33, 0x33, 1), (0x40, 0x40, 1)])
        self.assertEqual(rows[-3:], [("cancel", 1, 0x40),
                                     ("held_after_cancel", 0x40),
                                     ("next", 0x50)])
        # The cancelled candidate never became the retained value.
        self.assertNotIn(0x99, [r_o for (_, r_o, _) in rows[:4]])

    def test_stall_defers_commit_consistently(self):
        dut = self.dut
        rows = []

        async def tb(ctx):
            ctx.set(dut.c_op, dut.Op.SLR)
            ctx.set(dut.c_dir, dut.Dir.R)
            ctx.set(dut.i_h, 0)
            ctx.set(dut.i_b, 0x2A)
            ctx.set(dut.r_o, 0x54)
            _set_gates(ctx, dut, en=0)
            await ctx.tick()

            for _ in range(3):
                _set_gates(ctx, dut, stall=1)
                rows.append((ctx.get(dut.r_o), ctx.get(dut.o_o), ctx.get(dut.o_h)))
                await ctx.tick()
            for (r_o, o_o, o_h) in rows:
                self.assertEqual(r_o, 0x54)
                self.assertEqual(o_o, 0x2A)
                self.assertEqual(o_h, 0)

            _set_gates(ctx, dut)
            await ctx.tick()
            rows.append(("released", ctx.get(dut.r_o)))

        self._run(tb)
        self.assertEqual(rows[-1], ("released", 0x2A))

    def test_stall_takes_precedence_over_cancel(self):
        """While stalled, a pending operation is neither committed nor
        cancelled; the hand-over data and the selection stay consistent."""
        dut = self.dut
        rows = []

        async def tb(ctx):
            ctx.set(dut.c_op, dut.Op.SLR)
            ctx.set(dut.c_dir, dut.Dir.R)
            ctx.set(dut.i_h, 0)
            ctx.set(dut.i_b, 0x2A)
            ctx.set(dut.r_o, 0x54)
            _set_gates(ctx, dut, en=0)
            await ctx.tick()

            _set_gates(ctx, dut, en=1, cond=1, cancel=1, stall=1)
            rows.append(("stall_cancel", ctx.get(dut.o_update),
                         ctx.get(dut.o_cancel), ctx.get(dut.o_hold),
                         ctx.get(dut.r_o), ctx.get(dut.o_o), ctx.get(dut.o_h)))
            await ctx.tick()
            rows.append(("after", ctx.get(dut.r_o)))

        self._run(tb)
        self.assertEqual(rows, [("stall_cancel", 0, 0, 1, 0x54, 0x2A, 0),
                                ("after", 0x54)])

    def test_stall_free_single_commit_per_cycle(self):
        dut = self.dut
        rows = []

        async def tb(ctx):
            ctx.set(dut.c_op, dut.Op.B)
            _set_gates(ctx, dut)
            for value in (1, 2, 3, 4, 5):
                ctx.set(dut.i_b, value)
                rows.append(ctx.get(dut.o_update))
                await ctx.tick()
                self.assertEqual(ctx.get(dut.r_o), value)

        self._run(tb)
        self.assertEqual(rows, [1, 1, 1, 1, 1])

    def test_holds_are_not_work_history(self):
        dut = self.dut
        states = []

        async def tb(ctx):
            ctx.set(dut.i_b, 0x5A)
            _set_gates(ctx, dut, en=0)
            for _ in range(8):
                states.append(ctx.get(dut.r_o))
                await ctx.tick()

        self._run(tb)
        self.assertEqual(states, [0] * 8)

    def test_all_ops_unchanged_when_committed(self):
        """Arithmetic/shift output values are unaffected by the gate."""
        dut = self.dut
        expected = {}

        async def tb(ctx):
            ctx.set(dut.i_a, 0xF0)
            ctx.set(dut.i_b, 0x0F)
            ctx.set(dut.i_c, 0)
            ctx.set(dut.i_h, 0)
            ctx.set(dut.r_o, 0x81)
            _set_gates(ctx, dut)
            for op in (dut.Op.A, dut.Op.B, dut.Op.nB, dut.Op.AaB, dut.Op.AoB,
                       dut.Op.AxB, dut.Op.ApB):
                ctx.set(dut.c_op, op)
                expected[op] = ctx.get(dut.o_o)

        self._run(tb)
        self.assertEqual(expected[dut.Op.A], 0xF0)
        self.assertEqual(expected[dut.Op.B], 0x0F)
        self.assertEqual(expected[dut.Op.nB], 0xF0)
        self.assertEqual(expected[dut.Op.AaB], 0x00)
        self.assertEqual(expected[dut.Op.AoB], 0xFF)
        self.assertEqual(expected[dut.Op.AxB], 0xFF)
        self.assertEqual(expected[dut.Op.ApB], 0xFF)


class WidthIndependenceTestCase(unittest.TestCase):
    def test_width_8_and_16_follow_same_rule(self):
        for width in (8, 16):
            with self.subTest(width=width):
                dut = ALSRU(width)
                rows = []

                async def tb(ctx, dut=dut, width=width):
                    ctx.set(dut.c_op, dut.Op.B)
                    ctx.set(dut.i_b, 0x0A)
                    _set_gates(ctx, dut)
                    await ctx.tick()

                    ctx.set(dut.i_b, 0x14)
                    _set_gates(ctx, dut, en=0)
                    await ctx.tick()
                    rows.append(ctx.get(dut.r_o))

                _TB(dut).run(tb)
                self.assertEqual(rows, [0x0A])


class ReferenceModelTestCase(unittest.TestCase):
    """Cycle-by-cycle cross-check against a plain Python reference model."""

    def test_random_sequences_match_reference(self):
        import random

        for width in (8, 16):
            with self.subTest(width=width):
                dut = ALSRU(width)
                mask = (1 << width) - 1
                rng = random.Random(0xC0FFEE + width)

                # Generate a stimulus trace once so the reference and the
                # simulator see identical inputs.
                trace = []
                for _ in range(96):
                    trace.append({
                        "op":    rng.randrange(9),
                        "b":     rng.randrange(mask + 1),
                        "a":     rng.randrange(mask + 1),
                        "en":    rng.randrange(2),
                        "cond":  rng.randrange(2),
                        "cancel": rng.randrange(2),
                        "stall": rng.randrange(2),
                    })

                ops = list(dut.Op)
                observed = []

                async def tb(ctx):
                    for step in trace:
                        ctx.set(dut.c_op, ops[step["op"]])
                        ctx.set(dut.i_a, step["a"])
                        ctx.set(dut.i_b, step["b"])
                        ctx.set(dut.c_dir, dut.Dir.L)
                        ctx.set(dut.i_h, 0)
                        _set_gates(ctx, dut, en=step["en"], cond=step["cond"],
                                   cancel=step["cancel"], stall=step["stall"])
                        observed.append((ctx.get(dut.r_o),
                                         ctx.get(dut.o_update),
                                         ctx.get(dut.o_cancel),
                                         ctx.get(dut.o_hold)))
                        await ctx.tick()

                _TB(dut).run(tb)

                r_o = 0
                for step, got in zip(trace, observed):
                    granted = step["en"] and not step["stall"]
                    commit = granted and not step["cancel"] and step["cond"]
                    cancel = granted and step["cancel"]
                    expect = (r_o, int(commit), int(cancel),
                              int(not (commit or cancel)))
                    self.assertEqual(got, expect,
                                     msg=f"width={width} step={step}")
                    if commit:
                        r_o = expected_output(step["op"], r_o, step["a"],
                                              step["b"], width) & mask


def expected_output(op_index, r_o, a, b, width):
    """Data-path model; only the operations used by the trace are needed.

    ``c_dir`` is fixed to left and ``i_h`` to 0 by the stimulus, so the shift
    operation reduces to ``r_o << 1``.
    """
    ops = list(ALSRU.Op)
    op = ops[op_index]
    if op == ALSRU.Op.A:
        return a
    if op == ALSRU.Op.B:
        return b
    if op == ALSRU.Op.nB:
        return ~b
    if op == ALSRU.Op.AaB:
        return a & b
    if op == ALSRU.Op.AoB:
        return a | b
    if op == ALSRU.Op.AxB:
        return a ^ b
    if op == ALSRU.Op.ApB:
        return a + b
    if op == ALSRU.Op.AmB:
        return a - b - 1
    if op == ALSRU.Op.SLR:
        return r_o << 1
    raise AssertionError(op)


class SynthesisShapeTestCase(unittest.TestCase):
    """Only the r_o register may be clocked, and it must not become a latch."""

    def test_only_retained_register_is_sequential(self):
        for width in (8, 16):
            with self.subTest(width=width):
                frag = Fragment.get(ALSRU(width), platform=None)
                driven = frag.statements["sync"]._lhs_signals()
                names = {signal.name for signal in driven}
                self.assertEqual(names, {"r_o"})
                for signal in driven:
                    self.assertEqual(signal.shape().width, width)

    def test_no_combinational_hold_feedback(self):
        """The retained register must be clocked, never combinationally held."""
        for width in (8, 16):
            with self.subTest(width=width):
                frag = Fragment.get(ALSRU(width), platform=None)
                comb_lhs = frag.statements["comb"]._lhs_signals()
                self.assertNotIn("r_o", {signal.name for signal in comb_lhs})


if __name__ == "__main__":
    unittest.main()
