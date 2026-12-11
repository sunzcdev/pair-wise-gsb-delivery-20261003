import unittest

from amaranth import *
from amaranth.sim import *

from minerva.units.shifter import Shifter


def shift_model(direction, sext, shamt, src1):
    """Reference model: (m_result, m_shifted_out) for one accepted operation."""
    mask = 0xffffffff
    if direction:  # right shift
        result = src1 >> shamt
        if sext and src1 & 0x80000000:
            result |= (mask << (32 - shamt)) & mask if shamt else 0
        discarded = src1 & ((1 << shamt) - 1)
    else:  # left shift
        result = (src1 << shamt) & mask
        discarded = src1 >> (32 - shamt) if shamt else 0
    return result, int(discarded != 0)


class ShifterTestCase(unittest.TestCase):
    def run_ops(self, ops):
        """Drive `ops` (accepted back-to-back) and return per-op observations.

        Yields the pair observed on the cycle after each operation is accepted.
        """
        dut = Shifter()
        observed = []

        async def testbench(ctx):
            ctx.set(dut.x_ready, 1)
            for direction, sext, shamt, src1 in ops:
                ctx.set(dut.x_direction, direction)
                ctx.set(dut.x_sext, sext)
                ctx.set(dut.x_shamt, shamt)
                ctx.set(dut.x_src1, src1)
                await ctx.tick()
                observed.append((ctx.get(dut.m_result), ctx.get(dut.m_shifted_out)))

        sim = Simulator(dut)
        sim.add_clock(1e-6)
        sim.add_testbench(testbench)
        sim.run()
        return observed

    def test_ordinary_results_unchanged(self):
        # The historical right-shift behavior must be preserved bit for bit.
        ops = [(1, 0, 1, value) for value in (0, 1, 2, 3)]
        observed = self.run_ops(ops)
        self.assertEqual([result for result, _ in observed], [0, 0, 1, 1])

    def test_equal_results_distinct_loss(self):
        # 0 >> 1 and 1 >> 1 both yield 0, but only the second discarded a set bit.
        observed = self.run_ops([(1, 0, 1, 0), (1, 0, 1, 1)])
        self.assertEqual(observed, [(0, 0), (0, 1)])

    def test_left_shift_discards_high_bits(self):
        observed = self.run_ops([
            (0, 0, 1, 0x00000000),  # nothing to discard
            (0, 0, 1, 0x80000000),  # top bit shifts out
            (0, 0, 1, 0x00000001),  # only survives
            (0, 0, 31, 0xffffffff), # all but the lowest bit is discarded
        ])
        self.assertEqual(observed, [
            (0x00000000, 0),
            (0x00000000, 1),
            (0x00000002, 0),
            (0x80000000, 1),
        ])

    def test_right_shift_variants(self):
        observed = self.run_ops([
            (1, 0, 1, 0x80000001),  # srl: low bit discarded, sign not kept
            (1, 1, 1, 0x80000001),  # sra: sign fill is not information loss
            (1, 0, 31, 0xffffffff), # srl max distance
            (1, 1, 31, 0xffffffff), # sra max distance
        ])
        self.assertEqual(observed, [
            (0x40000000, 1),
            (0xc0000000, 1),  # the discarded bit (bit 0) is the one that counts
            (0x00000001, 1),
            (0xffffffff, 1),
        ])

        # Sign fill alone must never be reported as loss.
        observed = self.run_ops([
            (1, 1, 1, 0x80000000),
            (1, 1, 8, 0xff000000),
        ])
        self.assertEqual(observed, [(0xc0000000, 0), (0xffff0000, 0)])

    def test_zero_distance_never_loses(self):
        observed = self.run_ops([
            (1, 0, 0, 0xffffffff),
            (1, 1, 0, 0xffffffff),
            (0, 0, 0, 0xffffffff),
        ])
        self.assertEqual(observed, [
            (0xffffffff, 0),
            (0xffffffff, 0),
            (0xffffffff, 0),
        ])

    def test_full_sweep_matches_model(self):
        values = [0x00000000, 0x00000001, 0x80000000, 0xffffffff, 0x12345678, 0xdeadbeef]
        ops, expected = [], []
        for direction in (0, 1):
            for sext in (0, 1):
                if not direction and sext:
                    continue  # sign extension is meaningless for left shifts
                for shamt in (0, 1, 7, 16, 31):
                    for value in values:
                        ops.append((direction, sext, shamt, value))
                        expected.append(shift_model(direction, sext, shamt, value))
        self.assertEqual(self.run_ops(ops), expected)

    def test_paused_output_holds(self):
        dut = Shifter()
        seen = []

        async def testbench(ctx):
            ctx.set(dut.x_ready, 1)
            ctx.set(dut.x_direction, 1)
            ctx.set(dut.x_sext, 0)
            ctx.set(dut.x_shamt, 1)
            ctx.set(dut.x_src1, 1)
            await ctx.tick()
            seen.append((ctx.get(dut.m_result), ctx.get(dut.m_shifted_out)))
            # Downstream stalls: the inputs keep changing, but nothing is accepted.
            ctx.set(dut.x_ready, 0)
            for value in (0, 1, 2, 0xffffffff, 0):
                ctx.set(dut.x_src1, value)
                ctx.set(dut.x_shamt, 0)
                ctx.set(dut.x_direction, 0)
                await ctx.tick()
                seen.append((ctx.get(dut.m_result), ctx.get(dut.m_shifted_out)))
            # Resume with an identical operands request; it gets its own identity.
            ctx.set(dut.x_ready, 1)
            ctx.set(dut.x_direction, 1)
            ctx.set(dut.x_shamt, 1)
            ctx.set(dut.x_src1, 1)
            await ctx.tick()
            seen.append((ctx.get(dut.m_result), ctx.get(dut.m_shifted_out)))

        sim = Simulator(dut)
        sim.add_clock(1e-6)
        sim.add_testbench(testbench)
        sim.run()

        self.assertEqual(seen[0], (0, 1))
        self.assertEqual(seen[1:6], [(0, 1)] * 5)  # held through the stall
        self.assertEqual(seen[6], (0, 1))          # next accepted op, own value

    def test_unaccepted_candidate_does_not_disturb(self):
        dut = Shifter()
        seen = []

        async def testbench(ctx):
            ctx.set(dut.x_ready, 1)
            ctx.set(dut.x_direction, 1)
            ctx.set(dut.x_shamt, 1)
            ctx.set(dut.x_src1, 2)  # accepted: result 1, nothing lost
            await ctx.tick()
            seen.append((ctx.get(dut.m_result), ctx.get(dut.m_shifted_out)))
            # A candidate that would report loss is presented but not accepted.
            ctx.set(dut.x_ready, 0)
            ctx.set(dut.x_src1, 1)
            ctx.set(dut.x_shamt, 1)
            await ctx.tick()
            seen.append((ctx.get(dut.m_result), ctx.get(dut.m_shifted_out)))

        sim = Simulator(dut)
        sim.add_clock(1e-6)
        sim.add_testbench(testbench)
        sim.run()

        self.assertEqual(seen, [(1, 0), (1, 0)])

    def test_one_accepted_per_cycle(self):
        # Back-to-back accepted operations each produce their own observation.
        ops = [
            (1, 0, 1, 1),
            (1, 0, 1, 1),
            (1, 0, 1, 0),
            (0, 0, 1, 1),
        ]
        self.assertEqual(self.run_ops(ops), [(0, 1), (0, 1), (0, 0), (2, 0)])
