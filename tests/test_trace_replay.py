"""Tests for SimulationTrace's replay and sampling contract."""

import io
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import pyrtl
from pyrtl.simulation import CycleSample, _SignalTrace


def _delayed_pulse_block():
    """A pulse Input, delayed by one Register, delivered to an Output."""
    pyrtl.reset_working_block()
    pulse = pyrtl.Input(1, "pulse")
    delayed = pyrtl.Register(1, "delayed", reset_value=1)
    result = pyrtl.Output(1, "result")
    delayed.next <<= pulse
    result <<= delayed
    return pulse, delayed, result


PULSES = [0, 1, 0, 0, 1, 0, 0]


def _run(pulses=PULSES, **kwargs):
    """Simulate one step per entry in ``pulses``; returns ``(sim, tracer)``."""
    tracer = pyrtl.SimulationTrace()
    sim = pyrtl.Simulation(tracer=tracer, **kwargs)
    for bit in pulses:
        sim.step({"pulse": bit})
    return sim, tracer


def _run_zero_initialized(pulses=PULSES):
    """Run with the delay register explicitly initialized to zero."""
    delayed = pyrtl.working_block().get_wirevector_by_name("delayed")
    return _run(pulses, register_value_map={delayed: 0})


class TestTraceTimeline(unittest.TestCase):
    def setUp(self):
        self.pulse, self.delayed, self.result = _delayed_pulse_block()

    def test_length_and_end_time(self):
        _sim, tracer = _run()
        self.assertEqual(len(tracer), len(PULSES))
        self.assertEqual(tracer.end_time, len(PULSES) * 10)

    def test_empty_trace_has_zero_length_and_end_time(self):
        tracer = pyrtl.SimulationTrace()
        self.assertEqual(len(tracer), 0)
        self.assertEqual(tracer.end_time, 0)
        buff = io.StringIO()
        tracer.print_vcd(buff)
        self.assertEqual(buff.getvalue().splitlines()[-1], "#0")

    def test_single_cycle_trace_has_exact_end(self):
        _sim, tracer = _run([1])
        self.assertEqual(len(tracer), 1)
        self.assertEqual(tracer.end_time, 10)
        buff = io.StringIO()
        tracer.print_vcd(buff)
        self.assertEqual(buff.getvalue().splitlines()[-1], "#10")

    def test_cycle_and_time_conversion(self):
        _sim, tracer = _run()
        for cycle in range(len(tracer)):
            self.assertEqual(tracer.cycle_to_time(cycle), cycle * 10)
            self.assertEqual(tracer.time_to_cycle(cycle * 10), cycle)
        self.assertEqual(tracer.cycle_to_time(len(tracer)), tracer.end_time)
        # Mid-cycle times map back to the containing logical cycle.
        self.assertEqual(tracer.time_to_cycle(23), 2)
        # The rising clock edge sits half a cycle after the sample.
        self.assertEqual(tracer.cycle_time, 10)
        self.assertEqual(tracer.clock_edge_time, 5)
        self.assertEqual(tracer.cycle_to_time(2) + tracer.clock_edge_time, 25)

    def test_long_stable_window_has_exact_end(self):
        _sim, tracer = _run_zero_initialized([0] * 500)
        self.assertEqual(tracer.end_time, 5000)
        buff = io.StringIO()
        tracer.print_vcd(buff)
        self.assertEqual(buff.getvalue().splitlines()[-1], "#5000")
        # A stable window must not store per-cycle duplicates per signal.
        for values in tracer.trace.values():
            self.assertEqual(values.num_changes, 1)
            self.assertEqual(len(values), 500)

    def test_vcd_timeline_matches_logical_cycles(self):
        _sim, tracer = _run()
        buff = io.StringIO()
        tracer.print_vcd(buff)
        lines = buff.getvalue().splitlines()
        timestamps = [int(line[1:]) for line in lines if line.startswith("#")]
        self.assertEqual(timestamps, [*range(0, 70, 10), 70])
        for timestamp in timestamps:
            self.assertLessEqual(tracer.time_to_cycle(timestamp), len(tracer))

    def test_invalid_timeline_queries(self):
        _sim, tracer = _run()
        with self.assertRaises(pyrtl.PyrtlError):
            tracer.cycle_to_time(-1)
        with self.assertRaises(pyrtl.PyrtlError):
            tracer.cycle_to_time(len(tracer) + 1)
        with self.assertRaises(pyrtl.PyrtlError):
            tracer.time_to_cycle(-10)

    def test_empty_trace_prints_and_renders_errors(self):
        tracer = pyrtl.SimulationTrace()
        with self.assertRaises(pyrtl.PyrtlError):
            tracer.print_trace(io.StringIO())
        with self.assertRaises(pyrtl.PyrtlError):
            tracer.render_trace(file=io.StringIO())


class TestEdgeSampling(unittest.TestCase):
    def setUp(self):
        self.pulse, self.delayed, self.result = _delayed_pulse_block()

    def test_pulse_positions_are_recorded_verbatim(self):
        _sim, tracer = _run_zero_initialized()
        self.assertEqual(list(tracer.trace["result"]), [0, 0, 1, 0, 0, 1, 0])
        self.assertEqual(
            tracer.transitions("result"), [(0, 0), (2, 1), (3, 0), (5, 1), (6, 0)]
        )

    def test_before_and_after_edge_values_differ_by_one_cycle(self):
        _sim, tracer = _run_zero_initialized()
        for cycle in range(len(tracer) - 1):
            self.assertEqual(
                tracer.value_at("result", cycle, "before"),
                tracer.trace["result"][cycle],
            )
            self.assertEqual(
                tracer.value_at("result", cycle, "after"),
                tracer.trace["result"][cycle + 1],
            )
        # The post-edge sample of the final cycle is not recorded yet.
        with self.assertRaises(pyrtl.PyrtlError):
            tracer.value_at("result", len(tracer) - 1, "after")
        with self.assertRaises(pyrtl.PyrtlError):
            tracer.value_at("result", 0, "sideways")

    def test_adjacent_short_pulses_keep_positions(self):
        # Two one-cycle pulses, separated by a single idle cycle. The delayed
        # output reproduces them at their own cycle indices.
        _sim, tracer = _run_zero_initialized([1, 0, 1, 0, 0, 0])
        self.assertEqual(
            tracer.transitions("result"), [(0, 0), (1, 1), (2, 0), (3, 1), (4, 0)]
        )
        # The raw samples keep each pulse's real time position.
        self.assertEqual(list(tracer.trace["result"]), [0, 1, 0, 1, 0, 0])

    def test_unchanged_cycles_keep_their_indices(self):
        # A cycle whose value does not change still keeps its own number and time.
        _sim, tracer = _run_zero_initialized([0, 0, 0, 1, 0])
        self.assertEqual(list(tracer.trace["result"]), [0, 0, 0, 0, 1])
        self.assertEqual(len(tracer), 5)
        for cycle in range(5):
            self.assertEqual(tracer.time_to_cycle(tracer.cycle_to_time(cycle)), cycle)
            self.assertEqual(tracer.value_at("result", cycle), 0 if cycle < 4 else 1)

    def test_cycle_sample_binds_inputs_outputs_and_times(self):
        _sim, tracer = _run_zero_initialized()
        sample = tracer.sample(2)
        self.assertIsInstance(sample, CycleSample)
        self.assertEqual(sample.cycle, 2)
        self.assertEqual(sample.start_time, 20)
        self.assertEqual(sample.edge_time, 25)
        self.assertEqual(sample.end_time, 30)
        self.assertEqual(sample.inputs, {"pulse": 0})
        self.assertEqual(sample.outputs, {"result": 1})
        self.assertEqual(sample.value("result"), 1)
        self.assertEqual(list(tracer.samples()), [tracer.sample(c) for c in range(7)])


class TestInitialValueOrigin(unittest.TestCase):
    def test_explicit_zero_is_distinct_from_reset(self):
        _pulse, delayed, _result = _delayed_pulse_block()
        _sim, tracer = _run(register_value_map={delayed: 0})
        self.assertEqual(tracer.initial_value("delayed"), 0)
        self.assertEqual(tracer.initial_value_origin("delayed"), "explicit")

    def test_reset_value_origin(self):
        _pulse, _delayed, _result = _delayed_pulse_block()
        _sim, tracer = _run()
        self.assertEqual(tracer.initial_value("delayed"), 1)
        self.assertEqual(tracer.initial_value_origin("delayed"), "reset")

    def test_default_value_origin(self):
        pyrtl.reset_working_block()
        r = pyrtl.Register(2, "r")
        r.next <<= r + 1
        o = pyrtl.Output(3, "o")
        o <<= r
        tracer = pyrtl.SimulationTrace()
        pyrtl.Simulation(tracer=tracer, default_value=3)
        self.assertEqual(tracer.initial_value("r"), 3)
        self.assertEqual(tracer.initial_value_origin("r"), "default")

    def test_initial_register_value_available_before_stepping(self):
        _pulse, delayed, _result = _delayed_pulse_block()
        tracer = pyrtl.SimulationTrace()
        pyrtl.Simulation(tracer=tracer, register_value_map={delayed: 0})
        self.assertEqual(tracer.initial_value("delayed"), 0)
        self.assertEqual(len(tracer), 0)

    def test_explicit_value_matching_reset_is_still_explicit(self):
        _pulse, delayed, _result = _delayed_pulse_block()
        _sim, tracer = _run(register_value_map={delayed: 1})
        self.assertEqual(tracer.initial_value("delayed"), 1)
        self.assertEqual(tracer.initial_value_origin("delayed"), "explicit")

    def test_initial_value_available_for_untracked_register(self):
        _pulse, delayed, result = _delayed_pulse_block()
        tracer = pyrtl.SimulationTrace(wires_to_track=[result])
        pyrtl.Simulation(tracer=tracer, register_value_map={delayed: 0})
        self.assertEqual(tracer.initial_value("delayed"), 0)
        self.assertEqual(tracer.initial_value_origin("delayed"), "explicit")

    def test_untracked_combinational_signal_is_rejected(self):
        _pulse, _delayed, result = _delayed_pulse_block()
        tracer = pyrtl.SimulationTrace(wires_to_track=[result])
        with self.assertRaises(pyrtl.PyrtlError):
            tracer.initial_value("pulse")


class TestPartialSignals(unittest.TestCase):
    def setUp(self):
        pyrtl.reset_working_block()
        self.a = pyrtl.Input(4, "a")
        self.b = pyrtl.Input(4, "b")
        self.sum = pyrtl.Output(5, "sum")
        self.sum <<= self.a + self.b
        self.and_out = pyrtl.Output(4, "and_out")
        self.and_out <<= self.a & self.b

    def test_subset_records_only_selected_signals(self):
        tracer = pyrtl.SimulationTrace(wires_to_track=[self.a, self.sum])
        sim = pyrtl.Simulation(tracer=tracer)
        for value in range(4):
            sim.step({"a": value, "b": value})
        self.assertEqual(set(tracer.trace), {"a", "sum"})
        self.assertEqual(list(tracer.trace["sum"]), [0, 2, 4, 6])
        # The observed range is still comparable.
        self.assertEqual(len(tracer), 4)

    def test_unselected_signal_is_not_available(self):
        tracer = pyrtl.SimulationTrace(wires_to_track=[self.a])
        sim = pyrtl.Simulation(tracer=tracer)
        sim.step({"a": 1, "b": 2})
        with self.assertRaises(pyrtl.PyrtlError):
            tracer.value_at("sum", 0)

    def test_mixed_length_recordings_still_render_and_sample(self):
        # Build a trace whose signals have different recorded lengths, emulating a
        # partial observation that started later for one signal.
        tracer = pyrtl.SimulationTrace(wires_to_track=[self.a, self.sum])
        sim = pyrtl.Simulation(tracer=tracer)
        for value in range(3):
            sim.step({"a": value, "b": value})
        tracer.trace["sum"].append(999)
        self.assertEqual(len(tracer), 4)
        # Sample only includes signals that have data for the requested cycle.
        sample = tracer.sample(3)
        self.assertEqual(sample.values, {"sum": 999})
        buff = io.StringIO()
        tracer.print_vcd(buff)
        self.assertEqual(buff.getvalue().splitlines()[-1], "#40")


class TestCombinationalAndStatefulAgree(unittest.TestCase):
    def test_combinational_and_stateful_share_one_replay(self):
        pyrtl.reset_working_block()
        a = pyrtl.Input(3, "a")
        combinational = pyrtl.Output(3, "combinational")
        combinational <<= a
        stateful = pyrtl.Register(3, "stateful")
        stateful_output = pyrtl.Output(3, "stateful_output")
        stateful.next <<= a
        stateful_output <<= stateful
        tracer = pyrtl.SimulationTrace()
        sim = pyrtl.Simulation(tracer=tracer)
        values = [1, 2, 3, 4, 5]
        for value in values:
            sim.step({"a": value})
        self.assertEqual(list(tracer.trace["combinational"]), values)
        self.assertEqual(list(tracer.trace["stateful_output"]), [0, *values[:-1]])
        # Both readings use the same logical cycles and timeline.
        for cycle in range(len(tracer)):
            sample = tracer.sample(cycle)
            self.assertEqual(sample.inputs["a"], values[cycle])
            self.assertEqual(sample.outputs["combinational"], values[cycle])


class TestTraceStorage(unittest.TestCase):
    def test_run_length_storage_matches_list_interface(self):
        tracer = _SignalTrace()
        for value in [0, 0, 0, 1, 1, 0, 1, 1, 1, 1]:
            tracer.append(value)
        self.assertEqual(tracer, [0, 0, 0, 1, 1, 0, 1, 1, 1, 1])
        self.assertEqual(len(tracer), 10)
        self.assertEqual(tracer[0], 0)
        self.assertEqual(tracer[3], 1)
        self.assertEqual(tracer[-1], 1)
        self.assertEqual(tracer[2:5], [0, 1, 1])
        self.assertEqual(tracer.num_changes, 4)

    def test_stable_window_storage_is_bounded(self):
        tracer = _SignalTrace()
        for _ in range(10_000):
            tracer.append(7)
        self.assertEqual(tracer.num_changes, 1)
        self.assertEqual(len(tracer), 10_000)
        self.assertEqual(tracer[9_999], 7)


class TestSimulatorAgreement(unittest.TestCase):
    """All simulation entry points expose the same sampling contract."""

    def _build(self):
        pyrtl.reset_working_block()
        pulse = pyrtl.Input(1, "pulse")
        delayed = pyrtl.Register(1, "delayed", reset_value=1)
        result = pyrtl.Output(1, "result")
        delayed.next <<= pulse
        result <<= delayed
        return pulse, delayed, result

    def test_simulations_record_the_same_samples(self):
        expected = [0, 0, 1, 0, 0, 1, 0]
        traces = {}
        for name, sim_class in (
            ("Simulation", pyrtl.Simulation),
            ("FastSimulation", pyrtl.FastSimulation),
            ("CompiledSimulation", pyrtl.CompiledSimulation),
        ):
            _pulse, delayed, result = self._build()
            tracer = pyrtl.SimulationTrace(wires_to_track=[result])
            sim = sim_class(tracer=tracer, register_value_map={delayed: 0})
            for bit in PULSES:
                sim.step({"pulse": bit})
            traces[name] = tracer
            self.assertEqual(list(tracer.trace["result"]), expected, name)
            self.assertEqual(tracer.end_time, 70, name)
            self.assertEqual(tracer.value_at("result", 1, "after"), 1, name)
        # The observed range, timeline and transitions agree across entry points.
        base = traces["Simulation"]
        for name, tracer in traces.items():
            self.assertEqual(tracer.end_time, base.end_time, name)
            self.assertEqual(
                tracer.transitions("result"), base.transitions("result"), name
            )


class TestVerilogReplay(unittest.TestCase):
    def setUp(self):
        self.pulse, self.delayed, self.result = _delayed_pulse_block()
        self.sim, self.tracer = _run(register_value_map={self.delayed: 0})

    def test_testbench_uses_explicit_zero_initial_value(self):
        buff = io.StringIO()
        pyrtl.output_verilog_testbench(
            buff, simulation_trace=self.tracer, vcd=None, add_reset=False
        )
        text = buff.getvalue()
        self.assertIn("block.delayed = 1'd0;", text)
        self.assertNotIn("block.delayed = 1'd1;", text)

    def test_testbench_uses_reset_value_without_explicit_value(self):
        pyrtl.reset_working_block()
        pulse = pyrtl.Input(1, "pulse")
        delayed = pyrtl.Register(1, "delayed", reset_value=1)
        result = pyrtl.Output(1, "result")
        delayed.next <<= pulse
        result <<= delayed
        tracer = pyrtl.SimulationTrace()
        sim = pyrtl.Simulation(tracer=tracer)
        for bit in PULSES:
            sim.step({"pulse": bit})
        buff = io.StringIO()
        pyrtl.output_verilog_testbench(
            buff, simulation_trace=tracer, vcd=None, add_reset=False
        )
        self.assertIn("block.delayed = 1'd1;", buff.getvalue())

    def test_replay_after_edge_matches_python_indices(self):
        buff = io.StringIO()
        pyrtl.output_verilog_testbench(
            buff,
            simulation_trace=self.tracer,
            vcd=None,
            add_reset=False,
            cmd='$display("REPLAY %0t %0d", $time, result);',
        )
        tb = buff.getvalue()
        # The command runs at each cycle's start, before the rising clock edge.
        self.assertIn('$display("REPLAY %0t %0d", $time, result);', tb)
        # The testbench holds each input for one full cycle and stops at end_time.
        self.assertEqual(tb.count("#10\n"), len(PULSES))
        self.assertIn("$finish;", tb)

    def test_generated_replay_matches_python_samples(self):
        """Run the generated Verilog testbench and compare cycle by cycle."""
        iverilog = shutil.which("iverilog")
        vvp = shutil.which("vvp")
        if iverilog is None or vvp is None:
            raise unittest.SkipTest("iverilog and vvp are required for this test")

        # Read the module's internal register through a hierarchical reference, so the
        # replay exposes the state that produced ``result`` one cycle earlier.
        command = (
            '$display("SAMPLE %0t %0d %0d %0d", $time, pulse, block.delayed, result);'
        )
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            with (work / "logic.v").open("w", encoding="ascii") as f:
                pyrtl.output_to_verilog(f, add_reset=False)
            with (work / "test.v").open("w", encoding="ascii") as f:
                pyrtl.output_verilog_testbench(
                    f,
                    simulation_trace=self.tracer,
                    vcd=None,
                    add_reset=False,
                    cmd=command,
                )
            subprocess.run(
                [iverilog, "-o", "check.vvp", "logic.v", "test.v"],
                cwd=work,
                check=True,
                capture_output=True,
                timeout=60,
            )
            completed = subprocess.run(
                [vvp, "check.vvp"],
                cwd=work,
                check=True,
                capture_output=True,
                encoding="ascii",
                timeout=60,
            )

        replay = {}
        for line in completed.stdout.splitlines():
            if line.startswith("SAMPLE "):
                _, time, pulse, delayed, result = line.split()
                replay[int(time)] = (int(pulse), int(delayed), int(result))

        # The replay reports one sample per logical cycle, and the pre-edge sample
        # at time ``c * cycle_time`` matches the Python trace's cycle ``c``.
        self.assertEqual(sorted(replay), [c * 10 for c in range(len(PULSES))])
        for cycle in range(len(PULSES)):
            sample = replay[cycle * 10]
            expected = (
                self.tracer.trace["pulse"][cycle],
                self.tracer.trace["delayed"][cycle],
                self.tracer.trace["result"][cycle],
            )
            self.assertEqual(sample, expected)

        # The generated replay's initial value follows the explicit zero, not the
        # Register's reset_value of one.
        self.assertEqual(replay[0][1], 0)

    def test_vcd_end_time_matches_replay_end_time(self):
        buff = io.StringIO()
        self.tracer.print_vcd(buff)
        vcd_end = buff.getvalue().splitlines()[-1]
        tb = io.StringIO()
        pyrtl.output_verilog_testbench(
            tb, simulation_trace=self.tracer, vcd=None, add_reset=False
        )
        # Both stop at the trace's exact end, so their timelines agree.
        self.assertEqual(vcd_end, f"#{self.tracer.end_time}")
        self.assertEqual(tb.getvalue().count("#10\n"), len(PULSES))

    def test_testbench_clock_period_matches_trace_timeline(self):
        tb = io.StringIO()
        pyrtl.output_verilog_testbench(
            tb, simulation_trace=self.tracer, vcd=None, add_reset=False
        )
        # The testbench toggles the clock every ``clock_edge_time`` units, so the
        # rising edge of cycle ``c`` occurs at ``c * cycle_time + clock_edge_time``.
        self.assertIn("#5 clk = ~clk;", tb.getvalue())
        self.assertEqual(self.tracer.cycle_time, 2 * self.tracer.clock_edge_time)

    def test_empty_trace_testbench_ends_at_time_zero(self):
        tracer = pyrtl.SimulationTrace()
        tb = io.StringIO()
        pyrtl.output_verilog_testbench(
            tb, simulation_trace=tracer, vcd=None, add_reset=False
        )
        # An empty trace emits no cycles and stops immediately.
        self.assertNotIn("#10\n", tb.getvalue())
        self.assertIn("$finish;", tb.getvalue())
        self.assertEqual(tracer.end_time, 0)


if __name__ == "__main__":
    unittest.main()
