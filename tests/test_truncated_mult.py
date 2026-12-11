import io
import random
import unittest

import pyrtl


def build_truncated_mult(a_bitwidth, b_bitwidth, result_bitwidth):
    """Build a truncated_mult circuit and return a Simulation for it."""
    pyrtl.reset_working_block()
    a = pyrtl.Input(bitwidth=a_bitwidth, name="a")
    b = pyrtl.Input(bitwidth=b_bitwidth, name="b")
    product = pyrtl.Output(bitwidth=result_bitwidth, name="product")
    overflow = pyrtl.Output(bitwidth=1, name="overflow")
    truncated_product, overflow_flag = pyrtl.truncated_mult(a, b, result_bitwidth)
    product <<= truncated_product
    overflow <<= overflow_flag
    return pyrtl.Simulation()


def check_pairs(testcase, a_bitwidth, b_bitwidth, result_bitwidth, pairs, sim=None):
    """Check that simulated (product, overflow) matches the full product."""
    if sim is None:
        sim = build_truncated_mult(a_bitwidth, b_bitwidth, result_bitwidth)
    for a_val, b_val in pairs:
        sim.step({"a": a_val, "b": b_val})
        full_product = a_val * b_val
        expected_product = full_product & ((1 << result_bitwidth) - 1)
        expected_overflow = int(full_product >> result_bitwidth != 0)
        testcase.assertEqual(
            (sim.inspect("product"), sim.inspect("overflow")),
            (expected_product, expected_overflow),
            msg=(
                f"a_bitwidth={a_bitwidth}, b_bitwidth={b_bitwidth}, "
                f"result_bitwidth={result_bitwidth}, a={a_val}, b={b_val}"
            ),
        )


class TestTruncatedMultInterface(unittest.TestCase):
    def setUp(self):
        pyrtl.reset_working_block()

    def test_return_bitwidths(self):
        a = pyrtl.Input(bitwidth=13, name="a")
        b = pyrtl.Input(bitwidth=9, name="b")
        truncated_product, overflow = pyrtl.truncated_mult(a, b, 5)
        self.assertEqual(truncated_product.bitwidth, 5)
        self.assertEqual(overflow.bitwidth, 1)

    def test_result_bitwidth_larger_than_product(self):
        a = pyrtl.Input(bitwidth=13, name="a")
        b = pyrtl.Input(bitwidth=9, name="b")
        truncated_product, overflow = pyrtl.truncated_mult(a, b, 30)
        self.assertEqual(truncated_product.bitwidth, 30)
        self.assertEqual(overflow.bitwidth, 1)

    def test_invalid_result_bitwidth(self):
        a = pyrtl.Input(bitwidth=4, name="a")
        b = pyrtl.Input(bitwidth=3, name="b")
        for bad_result_bitwidth in (0, -1, -8):
            with self.assertRaises(pyrtl.PyrtlError):
                pyrtl.truncated_mult(a, b, bad_result_bitwidth)

    def test_accepts_const_and_int_inputs(self):
        a = pyrtl.Input(bitwidth=4, name="a")
        truncated_product, overflow = pyrtl.truncated_mult(a, 3, 3)
        self.assertEqual(truncated_product.bitwidth, 3)
        self.assertEqual(overflow.bitwidth, 1)
        truncated_product, overflow = pyrtl.truncated_mult(
            pyrtl.Const(5, bitwidth=3), a, 4
        )
        self.assertEqual(truncated_product.bitwidth, 4)

    def test_full_precision_mult_unchanged(self):
        # The existing full-precision "*" operator must be unaffected.
        a = pyrtl.Input(bitwidth=13, name="a")
        b = pyrtl.Input(bitwidth=9, name="b")
        product = a * b
        self.assertEqual(product.bitwidth, 26)
        o = pyrtl.Output(bitwidth=26, name="o")
        o <<= product
        sim = pyrtl.Simulation()
        for a_val, b_val in ((0, 0), (8191, 511), (1234, 257), (31, 1)):
            sim.step({"a": a_val, "b": b_val})
            self.assertEqual(sim.inspect("o"), a_val * b_val)


class TestTruncatedMultDirected(unittest.TestCase):
    """Directed tests for the 13-bit x 9-bit, keep-low-5-bits configuration."""

    def setUp(self):
        pyrtl.reset_working_block()
        self.sim = build_truncated_mult(13, 9, 5)

    def test_zero_product(self):
        # A product that is truly zero: no low bits, no overflow.
        check_pairs(self, 13, 9, 5, [(0, 0), (0, 511), (8191, 0)], sim=self.sim)

    def test_low_bits_zero_high_bits_nonzero(self):
        # Products whose low 5 bits are exactly zero but with high bits set.
        check_pairs(self, 13, 9, 5, [(32, 1), (64, 3), (4096, 2)], sim=self.sim)

    def test_largest_product_without_overflow(self):
        # 31 is the largest product that still fits entirely in 5 bits.
        check_pairs(self, 13, 9, 5, [(31, 1), (1, 31)], sim=self.sim)

    def test_smallest_product_with_overflow(self):
        # 32 is the smallest product that overflows 5 bits.
        check_pairs(self, 13, 9, 5, [(32, 1), (1, 32)], sim=self.sim)

    def test_extreme_inputs(self):
        check_pairs(
            self,
            13,
            9,
            5,
            [(8191, 511), (8191, 1), (1, 511), (8191, 510), (8190, 511)],
            sim=self.sim,
        )


class TestTruncatedMultExhaustiveAndRandom(unittest.TestCase):
    def setUp(self):
        pyrtl.reset_working_block()

    def test_exhaustive_small_bitwidths(self):
        for result_bitwidth in range(1, 8):
            pairs = [(a, b) for a in range(16) for b in range(8)]
            check_pairs(self, 4, 3, result_bitwidth, pairs)

    def test_exhaustive_narrow_bitwidths(self):
        for result_bitwidth in range(1, 5):
            pairs = [(a, b) for a in range(4) for b in range(4)]
            check_pairs(self, 2, 2, result_bitwidth, pairs)

    def test_one_bit_inputs(self):
        for result_bitwidth in (1, 2, 5):
            pairs = [(a, b) for a in range(2) for b in range(2)]
            check_pairs(self, 1, 1, result_bitwidth, pairs)

    def test_one_bit_by_wide_input(self):
        for result_bitwidth in (1, 5, 9, 10):
            pairs = [(a, b) for a in range(2) for b in range(0, 512, 37)]
            check_pairs(self, 1, 9, result_bitwidth, pairs)
            pairs = [(a, b) for a in range(0, 8192, 531) for b in range(2)]
            check_pairs(self, 13, 1, result_bitwidth, pairs)

    def test_random_13x9_keep_5(self):
        random.seed(13)
        pairs = [(random.randrange(8192), random.randrange(512)) for _ in range(500)]
        check_pairs(self, 13, 9, 5, pairs)

    def test_swapped_operand_widths_consistent(self):
        # Multiplying a 13-bit value by a 9-bit value must give the same low
        # bits and overflow regardless of operand order.
        random.seed(9)
        pairs = [(random.randrange(8192), random.randrange(512)) for _ in range(200)]
        check_pairs(self, 13, 9, 5, pairs)
        check_pairs(self, 9, 13, 5, [(b, a) for a, b in pairs])

    def test_wider_asymmetric_bitwidths(self):
        random.seed(17)
        pairs = [(random.randrange(1 << 17), random.randrange(1 << 6))
                 for _ in range(500)]
        pairs += [(0, 0), ((1 << 17) - 1, (1 << 6) - 1), (1 << 7, 1), ((1 << 7) - 1, 1)]
        check_pairs(self, 17, 6, 7, pairs)
        check_pairs(self, 6, 17, 7, [(b, a) for a, b in pairs])

    def test_result_bitwidth_covers_full_product(self):
        random.seed(22)
        pairs = [(random.randrange(8192), random.randrange(512)) for _ in range(100)]
        # The full product of 13-bit and 9-bit values fits in 22 bits, so the
        # overflow flag must always be 0 at or above 22 bits.
        check_pairs(self, 13, 9, 22, pairs)
        check_pairs(self, 13, 9, 30, pairs)


class TestTruncatedMultCombinational(unittest.TestCase):
    def setUp(self):
        pyrtl.reset_working_block()

    def test_no_registers_created(self):
        build_truncated_mult(13, 9, 5)
        registers = pyrtl.working_block().wirevector_subset(pyrtl.Register)
        self.assertEqual(len(registers), 0)

    def test_outputs_do_not_depend_on_previous_cycle(self):
        # Drive inputs that produce a wide (overflowing) result, then switch to
        # inputs with a small product. The outputs must reflect only the
        # current inputs, with no extra clock cycles.
        sim = build_truncated_mult(13, 9, 5)
        sim.step({"a": 8191, "b": 511})
        self.assertEqual((sim.inspect("product"), sim.inspect("overflow")), (1, 1))
        sim.step({"a": 3, "b": 7})
        self.assertEqual((sim.inspect("product"), sim.inspect("overflow")), (21, 0))
        sim.step({"a": 32, "b": 1})
        self.assertEqual((sim.inspect("product"), sim.inspect("overflow")), (0, 1))
        sim.step({"a": 0, "b": 0})
        self.assertEqual((sim.inspect("product"), sim.inspect("overflow")), (0, 0))

    def test_fast_simulation_consistent(self):
        pyrtl.reset_working_block()
        a = pyrtl.Input(bitwidth=13, name="a")
        b = pyrtl.Input(bitwidth=9, name="b")
        product = pyrtl.Output(bitwidth=5, name="product")
        overflow = pyrtl.Output(bitwidth=1, name="overflow")
        truncated_product, overflow_flag = pyrtl.truncated_mult(a, b, 5)
        product <<= truncated_product
        overflow <<= overflow_flag
        sim = pyrtl.Simulation()
        fast_sim = pyrtl.FastSimulation()
        random.seed(5)
        for _ in range(100):
            a_val, b_val = random.randrange(8192), random.randrange(512)
            sim.step({"a": a_val, "b": b_val})
            fast_sim.step({"a": a_val, "b": b_val})
            self.assertEqual(sim.inspect("product"), fast_sim.inspect("product"))
            self.assertEqual(sim.inspect("overflow"), fast_sim.inspect("overflow"))


class TestTruncatedMultVerilog(unittest.TestCase):
    def setUp(self):
        pyrtl.reset_working_block()

    def check_verilog_round_trip(self, a_bitwidth, b_bitwidth, result_bitwidth, pairs):
        a = pyrtl.Input(bitwidth=a_bitwidth, name="a")
        b = pyrtl.Input(bitwidth=b_bitwidth, name="b")
        product = pyrtl.Output(bitwidth=result_bitwidth, name="product")
        overflow = pyrtl.Output(bitwidth=1, name="overflow")
        truncated_product, overflow_flag = pyrtl.truncated_mult(a, b, result_bitwidth)
        product <<= truncated_product
        overflow <<= overflow_flag

        sim = pyrtl.Simulation()
        expected = []
        for a_val, b_val in pairs:
            sim.step({"a": a_val, "b": b_val})
            expected.append((sim.inspect("product"), sim.inspect("overflow")))

        buffer = io.StringIO()
        pyrtl.output_to_verilog(buffer, add_reset=False)

        pyrtl.reset_working_block()
        pyrtl.input_from_verilog(buffer.getvalue())
        sim = pyrtl.Simulation()
        for (a_val, b_val), expected_values in zip(pairs, expected):
            sim.step({"a": a_val, "b": b_val})
            self.assertEqual(
                (sim.inspect("product"), sim.inspect("overflow")), expected_values
            )

    def test_verilog_13x9_keep_5(self):
        random.seed(59)
        pairs = [(0, 0), (31, 1), (32, 1), (8191, 511), (8191, 0)]
        pairs += [(random.randrange(8192), random.randrange(512)) for _ in range(50)]
        self.check_verilog_round_trip(13, 9, 5, pairs)

    def test_verilog_wider_asymmetric(self):
        random.seed(67)
        pairs = [(0, 0), ((1 << 17) - 1, (1 << 6) - 1), (1 << 7, 1)]
        pairs += [(random.randrange(1 << 17), random.randrange(1 << 6))
                  for _ in range(50)]
        self.check_verilog_round_trip(17, 6, 7, pairs)


class TestTruncatedMultLogicReduction(unittest.TestCase):
    def setUp(self):
        pyrtl.reset_working_block()

    @staticmethod
    def synthesized_net_count(build):
        pyrtl.reset_working_block()
        build()
        pyrtl.synthesize()
        pyrtl.optimize()
        return len(pyrtl.working_block().logic)

    def test_13x9_keep_5_reduces_combinational_logic(self):
        def baseline():
            # Existing approach: slice the low bits out of the full-width
            # product and OR the high bits for the overflow flag.
            a = pyrtl.Input(bitwidth=13, name="a")
            b = pyrtl.Input(bitwidth=9, name="b")
            full_product = a * b
            product = pyrtl.Output(bitwidth=5, name="product")
            overflow = pyrtl.Output(bitwidth=1, name="overflow")
            product <<= full_product[:5]
            overflow <<= pyrtl.or_all_bits(full_product[5:])

        def truncated():
            a = pyrtl.Input(bitwidth=13, name="a")
            b = pyrtl.Input(bitwidth=9, name="b")
            product = pyrtl.Output(bitwidth=5, name="product")
            overflow = pyrtl.Output(bitwidth=1, name="overflow")
            truncated_product, overflow_flag = pyrtl.truncated_mult(a, b, 5)
            product <<= truncated_product
            overflow <<= overflow_flag

        baseline_nets = self.synthesized_net_count(baseline)
        truncated_nets = self.synthesized_net_count(truncated)
        self.assertLessEqual(
            truncated_nets,
            baseline_nets * 0.9,
            msg=(
                f"truncated_mult generated {truncated_nets} nets, expected at "
                f"least a 10% reduction from the {baseline_nets} net baseline"
            ),
        )


if __name__ == "__main__":
    unittest.main()
