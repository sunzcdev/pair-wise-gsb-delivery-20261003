import io
import json
import unittest

import pyrtl
from pyrtl.provenance import (
    CONSTANT,
    LIVE,
    REPORT_FORMAT,
    UNOBSERVABLE,
    BitFate,
    SignalFate,
    SignalProvenance,
)


def build_permit_circuit():
    """A small circuit with an internal 'permit' signal used to qualify data."""
    a = pyrtl.Input(1, "a")
    b = pyrtl.Input(1, "b")
    permit = pyrtl.WireVector(1, "permit")
    permit <<= a & b
    data = pyrtl.WireVector(1, "data")
    data <<= a ^ b
    out = pyrtl.Output(1, "out")
    out <<= permit | data
    return a, b, permit, data, out


class ProvenanceTestBase(unittest.TestCase):
    def setUp(self):
        pyrtl.reset_working_block()


class TestLiveMapping(ProvenanceTestBase):
    def test_permit_maps_to_live_equivalent_signal(self):
        a, b, permit, data, out = build_permit_circuit()
        prov = SignalProvenance()

        # Reference values from the unoptimized ("normal") design.
        sim = pyrtl.Simulation()
        reference = {}
        for av in (0, 1):
            for bv in (0, 1):
                sim.step({"a": av, "b": bv})
                reference[(av, bv)] = (sim.inspect("permit"), sim.inspect("out"))

        optimized = pyrtl.optimize(update_working_block=False, observer=prov)

        fate = prov.lookup("permit")
        self.assertEqual(fate.status, LIVE)
        self.assertTrue(fate.is_live)
        # The original name is gone from the optimized export, but the fate
        # points at a wire that really exists there.
        self.assertNotEqual(fate.signal, "permit")
        self.assertNotIn("permit", optimized.wirevector_by_name)
        self.assertIn(fate.signal, optimized.wirevector_by_name)

        osim = pyrtl.Simulation(block=optimized)
        for av in (0, 1):
            for bv in (0, 1):
                osim.step({"a": av, "b": bv})
                # External port values are preserved.
                self.assertEqual(osim.inspect("out"), reference[(av, bv)][1])
                # The old observation point still works via the original name.
                self.assertEqual(prov.inspect(osim, "permit"), reference[(av, bv)][0])
                self.assertEqual(prov.inspect(osim, "permit"), av & bv)

    def test_lookup_accepts_wirevectors(self):
        a, b, permit, data, out = build_permit_circuit()
        prov = SignalProvenance()
        pyrtl.optimize(update_working_block=False, observer=prov)
        self.assertEqual(prov.lookup(permit), prov.lookup("permit"))

    def test_unknown_signal_raises(self):
        build_permit_circuit()
        prov = SignalProvenance()
        with self.assertRaises(pyrtl.PyrtlError):
            prov.lookup("no_such_signal")

    def test_no_passes_reports_everything_live(self):
        build_permit_circuit()
        prov = SignalProvenance()
        for name in ("a", "b", "permit", "data", "out"):
            fate = prov.lookup(name)
            self.assertEqual(fate.status, LIVE)
            self.assertEqual(fate.signal, name)


class TestConstantFolding(ProvenanceTestBase):
    def test_folded_to_constant(self):
        a = pyrtl.Input(1, "a")
        permit = pyrtl.WireVector(1, "permit")
        permit <<= a & pyrtl.Const(0)
        grant = pyrtl.WireVector(1, "grant")
        grant <<= a | pyrtl.Const(1)
        out = pyrtl.Output(1, "out")
        out <<= permit ^ grant ^ a

        prov = SignalProvenance()
        pyrtl.optimize(update_working_block=False, observer=prov)

        permit_fate = prov.lookup("permit")
        self.assertEqual(permit_fate.status, CONSTANT)
        self.assertTrue(permit_fate.is_constant)
        self.assertEqual(permit_fate.value, 0)
        grant_fate = prov.lookup("grant")
        self.assertEqual(grant_fate.status, CONSTANT)
        self.assertEqual(grant_fate.value, 1)

    def test_multibit_constant_and_bit_fates(self):
        w4 = pyrtl.WireVector(4, "w4")
        w4 <<= pyrtl.Const(0b1010, 4)
        out = pyrtl.Output(4, "out")
        out <<= w4

        prov = SignalProvenance()
        pyrtl.optimize(update_working_block=False, observer=prov)

        fate = prov.lookup("w4")
        self.assertEqual(fate.status, CONSTANT)
        self.assertEqual(fate.value, 0b1010)
        bit_fates = prov.bit_fates("w4")
        self.assertEqual([f.status for f in bit_fates], [CONSTANT] * 4)
        self.assertEqual([f.value for f in bit_fates], [0, 1, 0, 1])

    def test_constant_inspect_returns_value(self):
        a = pyrtl.Input(1, "a")
        permit = pyrtl.WireVector(1, "permit")
        permit <<= a & pyrtl.Const(0)
        out = pyrtl.Output(1, "out")
        out <<= permit | a

        prov = SignalProvenance()
        optimized = pyrtl.optimize(update_working_block=False, observer=prov)
        sim = pyrtl.Simulation(block=optimized)
        sim.step({"a": 1})
        self.assertEqual(prov.inspect(sim, "permit"), 0)


class TestUnobservable(ProvenanceTestBase):
    def test_dead_logic_is_unobservable(self):
        a = pyrtl.Input(1, "a")
        b = pyrtl.Input(1, "b")
        dead = pyrtl.WireVector(1, "dead")
        dead <<= a & b
        out = pyrtl.Output(1, "out")
        out <<= a

        prov = SignalProvenance()
        optimized = pyrtl.optimize(update_working_block=False, observer=prov)

        fate = prov.lookup("dead")
        self.assertEqual(fate.status, UNOBSERVABLE)
        self.assertTrue(fate.is_unobservable)
        with self.assertRaises(pyrtl.PyrtlError):
            prov.inspect(pyrtl.Simulation(block=optimized), "dead")

    def test_unobservable_through_alias_chain(self):
        # 'dead' is first aliased to the '&' output, which is then removed as
        # dead logic; the whole chain must resolve to unobservable.
        a = pyrtl.Input(1, "a")
        b = pyrtl.Input(1, "b")
        dead = pyrtl.WireVector(1, "dead")
        dead <<= a & b
        deeper = pyrtl.WireVector(1, "deeper")
        deeper <<= dead | b
        out = pyrtl.Output(1, "out")
        out <<= a

        prov = SignalProvenance(observe=["deeper"])
        pyrtl.optimize(update_working_block=False, observer=prov)
        self.assertEqual(prov.lookup("deeper").status, UNOBSERVABLE)


class TestMergedSignals(ProvenanceTestBase):
    def test_common_subexpression_merge_keeps_both_origins(self):
        a = pyrtl.Input(1, "a")
        b = pyrtl.Input(1, "b")
        c = pyrtl.Input(1, "c")
        px = pyrtl.WireVector(1, "px")
        px <<= a & b
        py = pyrtl.WireVector(1, "py")
        py <<= a & b
        o1 = pyrtl.Output(1, "o1")
        o1 <<= px | c
        o2 = pyrtl.Output(1, "o2")
        o2 <<= py & c

        prov = SignalProvenance()
        pyrtl.optimize(update_working_block=False, observer=prov)

        fx, fy = prov.lookup("px"), prov.lookup("py")
        self.assertEqual(fx.status, LIVE)
        self.assertEqual(fy.status, LIVE)
        # Both original wires ended up on the same actual wire ...
        self.assertEqual(fx.signal, fy.signal)
        # ... yet each keeps its own queryable entry.
        report = prov.report()
        self.assertEqual(report["fates"]["px"], {"status": LIVE, "signal": fx.signal})
        self.assertEqual(report["fates"]["py"], {"status": LIVE, "signal": fy.signal})

    def test_coincident_values_do_not_imply_same_source(self):
        a = pyrtl.Input(1, "a")
        b = pyrtl.Input(1, "b")
        s1 = pyrtl.WireVector(1, "s1")
        s1 <<= a
        s2 = pyrtl.WireVector(1, "s2")
        s2 <<= b
        out = pyrtl.Output(1, "out")
        out <<= s1 & s2

        prov = SignalProvenance()
        optimized = pyrtl.optimize(update_working_block=False, observer=prov)

        f1, f2 = prov.lookup("s1"), prov.lookup("s2")
        self.assertEqual(f1.signal, "a")
        self.assertEqual(f2.signal, "b")

        sim = pyrtl.Simulation(block=optimized)
        sim.step({"a": 1, "b": 1})
        # The values coincide in this test, but provenance is structural:
        # the two signals are still known to come from different sources.
        self.assertEqual(sim.inspect("a"), sim.inspect("b"))
        self.assertNotEqual(f1.signal, f2.signal)


class TestBitLevelFates(ProvenanceTestBase):
    def test_mixed_constant_and_variable_bus(self):
        av = pyrtl.Input(4, "av")
        bus = pyrtl.WireVector(8, "bus")
        bus <<= pyrtl.concat(av, pyrtl.Const(0b0101, 4))
        out = pyrtl.Output(8, "out")
        out <<= bus

        prov = SignalProvenance()
        pyrtl.optimize(update_working_block=False, observer=prov)

        self.assertEqual(prov.lookup("bus").status, LIVE)
        for i in range(4):
            bf = prov.lookup_bit("bus", i)
            self.assertEqual(bf.status, CONSTANT)
            self.assertEqual(bf.value, (0b0101 >> i) & 1)
        for i in range(4, 8):
            bf = prov.lookup_bit("bus", i)
            self.assertEqual(bf.status, LIVE)
            self.assertEqual(bf.signal, "av")
            self.assertEqual(bf.signal_bit, i - 4)

    def test_slice_bit_traces_to_origin_bit(self):
        w8 = pyrtl.Input(8, "w8")
        lo = pyrtl.WireVector(4, "lo")
        lo <<= w8[0:4]
        out = pyrtl.Output(4, "out")
        out <<= lo

        prov = SignalProvenance()
        pyrtl.optimize(update_working_block=False, observer=prov)

        bf = prov.lookup_bit("lo", 2)
        self.assertEqual((bf.status, bf.signal, bf.signal_bit), (LIVE, "w8", 2))

    def test_bit_index_out_of_range_raises(self):
        build_permit_circuit()
        prov = SignalProvenance()
        with self.assertRaises(pyrtl.PyrtlError):
            prov.lookup_bit("permit", 1)


class TestObservationScope(ProvenanceTestBase):
    def build_chain(self, length=8):
        a = pyrtl.Input(1, "a")
        prev = a
        for i in range(length):
            w = pyrtl.WireVector(1, f"w{i}")
            w <<= prev & a
            prev = w
        out = pyrtl.Output(1, "out")
        out <<= prev

    def test_report_size_follows_requested_scope(self):
        self.build_chain()
        scoped = SignalProvenance(observe=["w3"])
        pyrtl.optimize(update_working_block=False, observer=scoped)
        scoped_report = scoped.report()
        self.assertEqual(list(scoped_report["fates"]), ["w3"])
        self.assertEqual(len(scoped_report["origins"]), 1)
        self.assertEqual(scoped.lookup("w3").status, LIVE)
        # Signals outside the requested scope cannot be resolved.
        with self.assertRaises(pyrtl.PyrtlError):
            scoped.lookup("w4")

    def test_full_scope_covers_all_signals(self):
        self.build_chain()
        all_names = {w.name for w in pyrtl.working_block().wirevector_set}
        self.assertTrue({"a", "out"} | {f"w{i}" for i in range(8)} <= all_names)
        full = SignalProvenance()
        pyrtl.optimize(update_working_block=False, observer=full)
        report = full.report()
        self.assertEqual(set(report["fates"]), all_names)

    def test_observe_accepts_wirevectors_and_validates(self):
        self.build_chain()
        w2 = pyrtl.working_block().wirevector_by_name["w2"]
        prov = SignalProvenance(observe=[w2])
        self.assertEqual(prov.observed_signals, ["w2"])
        with self.assertRaises(pyrtl.PyrtlError):
            SignalProvenance(observe=["ghost"])


class TestNoObserverOverhead(ProvenanceTestBase):
    @staticmethod
    def signature(block):
        nets = sorted(str(net) for net in block.logic)
        wires = sorted(w.name for w in block.wirevector_set)
        return nets, wires

    def test_observer_does_not_change_optimization_result(self):
        build_permit_circuit()
        prov = SignalProvenance()
        observed = pyrtl.optimize(update_working_block=False, observer=prov)
        plain = pyrtl.optimize(update_working_block=False)
        # The optimized circuit is identical with and without diagnostics:
        # no temporary data paths are retained for the report.
        self.assertEqual(self.signature(observed), self.signature(plain))

    def test_circuit_with_registers_unchanged_by_observer(self):
        a = pyrtl.Input(1, "a")
        r = pyrtl.Register(1, "r")
        r.next <<= a
        out = pyrtl.Output(1, "out")
        out <<= r
        prov = SignalProvenance()
        observed = pyrtl.optimize(update_working_block=False, observer=prov)
        plain = pyrtl.optimize(update_working_block=False)
        self.assertEqual(self.signature(observed), self.signature(plain))


class TestPortsAndClock(ProvenanceTestBase):
    def test_register_and_port_behavior_preserved(self):
        a = pyrtl.Input(1, "a")
        b = pyrtl.Input(1, "b")
        r = pyrtl.Register(1, "r")
        r.next <<= a
        permit = pyrtl.WireVector(1, "permit")
        permit <<= r & b
        out = pyrtl.Output(1, "out")
        out <<= permit

        prov = SignalProvenance()
        stimulus = [
            {"a": 1, "b": 1},
            {"a": 0, "b": 1},
            {"a": 1, "b": 0},
            {"a": 1, "b": 1},
            {"a": 0, "b": 0},
        ]
        sim = pyrtl.Simulation()
        expected = []
        for st in stimulus:
            sim.step(st)
            expected.append((sim.inspect("out"), sim.inspect("permit")))

        optimized = pyrtl.optimize(update_working_block=False, observer=prov)
        self.assertEqual(prov.lookup("r").status, LIVE)

        osim = pyrtl.Simulation(block=optimized)
        for want, st in zip(expected, stimulus):
            osim.step(st)
            self.assertEqual(osim.inspect("out"), want[0])
            self.assertEqual(prov.inspect(osim, "permit"), want[1])


class TestRepeatedOptimization(ProvenanceTestBase):
    def test_consecutive_optimizations_keep_identifiers_interpretable(self):
        build_permit_circuit()
        prov = SignalProvenance()
        opt1 = pyrtl.optimize(update_working_block=False, observer=prov)
        fate1 = prov.lookup("permit")
        self.assertEqual(fate1.status, LIVE)
        # A second optimization round on the already-optimized block.
        pyrtl.optimize(update_working_block=False, block=opt1, observer=prov)
        fate2 = prov.lookup("permit")
        self.assertEqual(fate1, fate2)

    def test_in_place_repeated_optimization(self):
        build_permit_circuit()
        prov = SignalProvenance()
        pyrtl.optimize(observer=prov)
        pyrtl.optimize(observer=prov)
        self.assertEqual(prov.lookup("permit").status, LIVE)

    def test_reports_are_repeatable(self):
        def run():
            pyrtl.reset_working_block()
            pyrtl.wire._reset_wire_indexers()
            build_permit_circuit()
            prov = SignalProvenance()
            pyrtl.optimize(update_working_block=False, observer=prov)
            return prov.report()

        self.assertEqual(run(), run())


class TestReport(ProvenanceTestBase):
    def test_report_is_json_serializable_and_complete(self):
        build_permit_circuit()
        all_names = {w.name for w in pyrtl.working_block().wirevector_set}
        prov = SignalProvenance()
        pyrtl.optimize(update_working_block=False, observer=prov)
        report = prov.report(include_bits=True)
        self.assertEqual(report["format"], REPORT_FORMAT)
        # Deterministic positional identifiers for the original signals.
        indices = [origin["index"] for origin in report["origins"]]
        self.assertEqual(indices, sorted(indices))
        self.assertEqual(
            {origin["id"] for origin in report["origins"]},
            all_names,
        )
        self.assertIn("permit", all_names)
        # Round-trips through JSON unchanged.
        self.assertEqual(json.loads(json.dumps(report)), report)

    def test_report_signals_correspond_to_generated_artifacts(self):
        a = pyrtl.Input(1, "a")
        b = pyrtl.Input(1, "b")
        permit = pyrtl.WireVector(1, "permit")
        permit <<= a & b
        o1 = pyrtl.Output(1, "o1")
        o1 <<= permit | a
        o2 = pyrtl.Output(1, "o2")
        o2 <<= permit & b

        prov = SignalProvenance()
        original = pyrtl.working_block()
        optimized = pyrtl.optimize(update_working_block=False, observer=prov)
        fate = prov.report()["fates"]["permit"]
        self.assertEqual(fate["status"], "live")

        # The generated signal exists in the optimized netlist ...
        self.assertIn(fate["signal"], optimized.wirevector_by_name)
        # ... and in the Verilog generated from it (the fanout of two keeps
        # the exporter from inlining the wire).
        buffer = io.StringIO()
        pyrtl.output_to_verilog(buffer, block=optimized)
        self.assertIn(fate["signal"], buffer.getvalue())

        # The value carried by the generated signal independently matches the
        # original signal's value in the unoptimized design.
        reference_sim = pyrtl.Simulation(tracer=None, block=original)
        optimized_sim = pyrtl.Simulation(tracer=None, block=optimized)
        for av in (0, 1):
            for bv in (0, 1):
                reference_sim.step({"a": av, "b": bv})
                optimized_sim.step({"a": av, "b": bv})
                self.assertEqual(
                    optimized_sim.inspect(fate["signal"]),
                    reference_sim.inspect("permit"),
                )

    def test_fate_repr_and_equality(self):
        build_permit_circuit()
        prov = SignalProvenance()
        pyrtl.optimize(update_working_block=False, observer=prov)
        fate = prov.lookup("permit")
        self.assertIn("permit", repr(fate))
        self.assertEqual(fate, prov.lookup("permit"))
        self.assertNotEqual(fate, prov.lookup("data"))
        bit_fate = prov.lookup_bit("permit", 0)
        self.assertIsInstance(bit_fate, BitFate)
        self.assertIn("permit[0]", repr(bit_fate))
        self.assertIsInstance(fate, SignalFate)


class TestIndividualPasses(ProvenanceTestBase):
    def test_inverter_chain_fates(self):
        a = pyrtl.Input(1, "a")
        w1 = pyrtl.WireVector(1, "w1")
        w1 <<= ~a
        w2 = pyrtl.WireVector(1, "w2")
        w2 <<= ~w1
        w3 = pyrtl.WireVector(1, "w3")
        w3 <<= ~w2
        out = pyrtl.Output(1, "out")
        out <<= w3

        prov = SignalProvenance()
        optimized = pyrtl.optimize(update_working_block=False, observer=prov)

        # The chain a -> ~ -> ~ -> ~ -> out collapses to a single inverter:
        # w1 and w3 (both ~a) resolve to the surviving inverter's output,
        # while w2's value no longer appears anywhere.
        f1, f2, f3 = prov.lookup("w1"), prov.lookup("w2"), prov.lookup("w3")
        self.assertEqual(f1.status, LIVE)
        self.assertEqual(f2.status, UNOBSERVABLE)
        self.assertEqual(f3.status, LIVE)
        self.assertEqual(f1.signal, f3.signal)

        sim = pyrtl.Simulation(tracer=None, block=optimized)
        for av in (0, 1):
            sim.step({"a": av})
            self.assertEqual(prov.inspect(sim, "w1"), 1 - av)
            self.assertEqual(prov.inspect(sim, "w3"), 1 - av)
            self.assertEqual(sim.inspect("out"), 1 - av)

    def test_constant_propagation_observer(self):
        a = pyrtl.Input(1, "a")
        w = pyrtl.WireVector(1, "w")
        w <<= a & pyrtl.Const(0)
        out = pyrtl.Output(1, "out")
        out <<= w

        prov = SignalProvenance()
        pyrtl.constant_propagation(pyrtl.working_block(), observer=prov)
        # 'w' itself still exists (constant propagation alone does not remove
        # wire nets), but its bit now traces to a constant.
        self.assertEqual(prov.lookup("w").status, LIVE)
        bf = prov.lookup_bit("w", 0)
        self.assertEqual(bf.status, CONSTANT)
        self.assertEqual(bf.value, 0)

    def test_common_subexp_elimination_observer(self):
        a = pyrtl.Input(1, "a")
        b = pyrtl.Input(1, "b")
        px = pyrtl.WireVector(1, "px")
        px <<= a & b
        py = pyrtl.WireVector(1, "py")
        py <<= a & b
        o1 = pyrtl.Output(1, "o1")
        o1 <<= px
        o2 = pyrtl.Output(1, "o2")
        o2 <<= py

        prov = SignalProvenance()
        pyrtl.common_subexp_elimination(pyrtl.working_block(), observer=prov)
        # The two identical '&' nets are merged; both dest wires resolve to
        # the same producer.
        self.assertEqual(prov.lookup("px").status, LIVE)
        self.assertEqual(prov.lookup("py").status, LIVE)


if __name__ == "__main__":
    unittest.main()
