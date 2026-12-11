# amaranth: UnusedElaboratable=no

import unittest
from amaranth import *
from amaranth.sim import *

from amaranth_soc import wishbone
from amaranth_soc.wishbone import Monitor, MonitorState, MonitorResponse


def _build_system(*, ports, addr_width=8, data_width=32, granularity=None,
                  features=frozenset(), depth=None, time_width=32, use_grant=True):
    sig = wishbone.Signature(addr_width=addr_width, data_width=data_width,
                             granularity=granularity, features=features)
    arb = wishbone.Arbiter(addr_width=addr_width, data_width=data_width,
                           granularity=granularity, features=features)
    intrs = []
    for index in range(ports):
        intr = sig.create(path=(f"intr_{index}",))
        arb.add(intr)
        intrs.append(intr)

    mon = Monitor(addr_width=addr_width, data_width=data_width,
                  granularity=granularity, features=features, ports=ports,
                  depth=depth, time_width=time_width,
                  grant=arb.grant if use_grant else None)
    for intr in intrs:
        mon.add(intr)

    m = Module()
    m.submodules.arbiter = arb
    m.submodules.monitor = mon
    return m, arb, mon, intrs


class MonitorConstructorTestCase(unittest.TestCase):
    def test_simple(self):
        mon = Monitor(addr_width=8, data_width=32, ports=3)
        self.assertEqual(mon.ports, 3)
        self.assertEqual(mon.depth, 3)  # defaults to the number of ports
        self.assertEqual(mon.time_width, 32)
        self.assertEqual(mon.signature,
                         wishbone.Signature(addr_width=8, data_width=32))
        self.assertEqual(len(mon.port_state), 3)
        self.assertEqual(len(mon.port_active), 3)
        self.assertEqual(len(mon.port_arbitration_cycles), 3)
        self.assertEqual(len(mon.port_stall_cycles), 3)
        self.assertEqual(len(mon.port_wait_cycles), 3)
        self.assertIs(mon.event_layout["response"].shape, MonitorResponse)

    def test_layout_widths(self):
        mon = Monitor(addr_width=4, data_width=16, granularity=8, ports=4,
                      time_width=12)
        layout = mon.event_layout
        self.assertEqual(layout["adr"].shape, unsigned(4))
        self.assertEqual(layout["sel"].shape, unsigned(2))
        self.assertEqual(layout["dat_w"].shape, unsigned(16))
        self.assertEqual(layout["dat_r"].shape, unsigned(16))
        self.assertEqual(layout["port"].shape, unsigned(2))
        self.assertEqual(layout["start_time"].shape, unsigned(12))
        self.assertEqual(layout["end_time"].shape, unsigned(12))

    def test_single_port_field_width(self):
        mon = Monitor(addr_width=4, data_width=8, ports=1)
        self.assertEqual(mon.event_layout["port"].shape, unsigned(1))

    def test_wrong_ports(self):
        with self.assertRaisesRegex(TypeError,
                r"Number of ports must be a positive integer, not 0"):
            Monitor(addr_width=8, data_width=32, ports=0)
        with self.assertRaisesRegex(TypeError,
                r"Number of ports must be a positive integer, not 2.0"):
            Monitor(addr_width=8, data_width=32, ports=2.0)

    def test_wrong_depth(self):
        with self.assertRaisesRegex(TypeError,
                r"FIFO depth must be a positive integer, not 0"):
            Monitor(addr_width=8, data_width=32, ports=2, depth=0)

    def test_wrong_time_width(self):
        with self.assertRaisesRegex(TypeError,
                r"Time width must be a positive integer, not -1"):
            Monitor(addr_width=8, data_width=32, ports=2, time_width=-1)

    def test_add_wrong_type(self):
        mon = Monitor(addr_width=8, data_width=32, ports=2)
        with self.assertRaisesRegex(TypeError,
                r"Initiator bus must be an instance of wishbone\.Interface, not 'foo'"):
            mon.add("foo")

    def test_add_wrong_signature(self):
        mon = Monitor(addr_width=8, data_width=32, ports=2)
        other = wishbone.Interface(addr_width=4, data_width=32)
        with self.assertRaisesRegex(ValueError,
                r"which is not the same as monitor signature"):
            mon.add(other)

    def test_add_too_many(self):
        mon = Monitor(addr_width=8, data_width=32, ports=1)
        sig = wishbone.Signature(addr_width=8, data_width=32)
        mon.add(sig.create())
        with self.assertRaisesRegex(ValueError,
                r"Monitor already has all 1 ports attached"):
            mon.add(sig.create())


class MonitorSimulationTestCase(unittest.TestCase):
    def _drain(self, ctx, mon, events):
        # Sample the event stream; ready is held high by the testbench driver.
        if ctx.get(mon.events.valid):
            payload = mon.events.payload
            events.append({
                "port": ctx.get(payload.port),
                "adr": ctx.get(payload.adr),
                "sel": ctx.get(payload.sel),
                "we": ctx.get(payload.we),
                "dat_w": ctx.get(payload.dat_w),
                "dat_r": ctx.get(payload.dat_r),
                "response": MonitorResponse(ctx.get(payload.response)),
                "start_time": ctx.get(payload.start_time),
                "end_time": ctx.get(payload.end_time),
                "arbitration_cycles": ctx.get(payload.arbitration_cycles),
                "stall_cycles": ctx.get(payload.stall_cycles),
            })

    def test_stall_vs_arbitration_distinction(self):
        # The scenario from the task: one request is at the device and stalled; a second request
        # never got the bus. They look identical on the initiator signals but must differ here.
        m, arb, mon, (p0, p1) = _build_system( ports=2,
                                              features={"stall", "err", "rty"})

        async def testbench(ctx):
            ctx.set(mon.events.ready, 1)
            events = []

            ctx.set(p0.adr, 0x10); ctx.set(p0.cyc, 1); ctx.set(p0.stb, 1)
            ctx.set(p0.sel, 0b1111)
            ctx.set(arb.bus.stall, 1)
            await ctx.tick()
            self._drain(ctx, mon, events)
            self.assertEqual(ctx.get(mon.port_state[0]), MonitorState.STALLED)
            self.assertEqual(ctx.get(mon.port_active[0]), 1)

            # Second request, never granted.
            ctx.set(p1.adr, 0x20); ctx.set(p1.cyc, 1); ctx.set(p1.stb, 1)
            for _ in range(3):
                await ctx.tick()
                self._drain(ctx, mon, events)
                self.assertEqual(ctx.get(mon.port_state[0]), MonitorState.STALLED)
                self.assertEqual(ctx.get(mon.port_state[1]), MonitorState.ARBITRATION)
                self.assertEqual(ctx.get(mon.port_active[1]), 0)
                # The ungranted request must not be reported as a peripheral fault: no event.
                self.assertEqual(events, [])

            # Device recovers: the stalled port completes immediately, the other still waits.
            ctx.set(arb.bus.stall, 0)
            ctx.set(arb.bus.ack, 1)
            ctx.set(arb.bus.dat_r, 0xdeadbeef)
            await ctx.tick()
            self._drain(ctx, mon, events)
            self.assertEqual(ctx.get(mon.port_state[0]), MonitorState.DONE)
            self.assertEqual(ctx.get(mon.port_state[1]), MonitorState.ARBITRATION)
            self.assertEqual(len(events), 1)
            event = events[0]
            self.assertEqual(event["port"], 0)
            self.assertEqual(event["adr"], 0x10)
            self.assertEqual(event["dat_r"], 0xdeadbeef)
            self.assertEqual(event["response"], MonitorResponse.ACK)
            # STALL was held while the transfer waited; the count covers the continued stalled
            # cycles after the presenting cycle and before the response.
            self.assertEqual(event["stall_cycles"], 3)
            self.assertEqual(event["arbitration_cycles"], 0)

            ctx.set(arb.bus.ack, 0)
            ctx.set(p0.cyc, 0); ctx.set(p0.stb, 0)
            await ctx.tick()
            self._drain(ctx, mon, events)
            # p1's arbitration wait is now granted in a bounded interval.
            self.assertEqual(ctx.get(mon.port_active[1]), 1)

        sim = Simulator(m)
        sim.add_clock(1e-6)
        sim.add_testbench(testbench)
        sim.run()

    def test_withdrawn_ungranted_request_keeps_prior_event(self):
        m, arb, mon, (p0, p1) = _build_system( ports=2, features={"stall"})

        async def testbench(ctx):
            ctx.set(mon.events.ready, 1)
            events = []

            # First transfer completes and is recorded.
            ctx.set(p0.adr, 0x01); ctx.set(p0.cyc, 1); ctx.set(p0.stb, 1)
            ctx.set(arb.bus.ack, 1); ctx.set(arb.bus.dat_r, 0x1111)
            await ctx.tick()
            self._drain(ctx, mon, events)
            ctx.set(arb.bus.ack, 0)
            ctx.set(p0.cyc, 0); ctx.set(p0.stb, 0)
            await ctx.tick()

            # p1 requests but never gets the bus, then withdraws.
            ctx.set(p1.adr, 0x02); ctx.set(p1.cyc, 1); ctx.set(p1.stb, 1)
            await ctx.tick()
            self.assertEqual(ctx.get(mon.port_state[1]), MonitorState.ARBITRATION)
            ctx.set(p1.cyc, 0); ctx.set(p1.stb, 0)
            await ctx.tick()
            self._drain(ctx, mon, events)
            self.assertEqual(ctx.get(mon.port_state[1]), MonitorState.IDLE)

            # The earlier, granted transaction's event is untouched; no event for the withdrawn one.
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["port"], 0)
            self.assertEqual(events[0]["adr"], 0x01)

        sim = Simulator(m)
        sim.add_clock(1e-6)
        sim.add_testbench(testbench)
        sim.run()

    def test_round_robin_matches_arbiter(self):
        # Three persistent requesters; the monitor's ownership view must follow the real Arbiter's
        # round-robin grant (checked through who actually receives ACK) with bounded waits.
        m, arb, mon, intrs = _build_system( ports=3)

        async def testbench(ctx):
            ctx.set(mon.events.ready, 1)
            events = []
            for intr in intrs:
                ctx.set(intr.stb, 1); ctx.set(intr.sel, 0b1111)
                ctx.set(intr.cyc, 1)
            ctx.set(arb.bus.ack, 1)

            served = set()
            for _ in range(12):
                # Capture the completion of the current owner before any signals change.
                for index, intr in enumerate(intrs):
                    if (ctx.get(mon.port_active[index]) and ctx.get(intr.stb)
                            and ctx.get(intr.ack) and index not in served):
                        served.add(index)
                        self.assertEqual(
                            sum(ctx.get(mon.port_active[j]) for j in range(3)), 1)
                await ctx.tick()
                self._drain(ctx, mon, events)
                # Release only after the completion edge, matching a real initiator that keeps
                # STB asserted until the response is observed.
                for index, intr in enumerate(intrs):
                    if index in served and ctx.get(intr.cyc):
                        ctx.set(intr.cyc, 0)
                        ctx.set(intr.stb, 0)

            # Every port gets served within a bounded number of cycles; no port is starved.
            self.assertEqual(served, {0, 1, 2})
            # The monitor's event origins match the real arbiter's ACK routing.
            self.assertEqual(sorted(event["port"] for event in events), [0, 1, 2])

        sim = Simulator(m)
        sim.add_clock(1e-6)
        sim.add_testbench(testbench)
        sim.run()

    def test_internal_grant_fallback(self):
        # Without an external grant the monitor reconstructs round-robin ownership itself. It still
        # classifies and records every non-overlapping transaction correctly (the recommended,
        # cycle-accurate setup passes the arbiter's grant explicitly).
        m, arb, mon, (p0, p1) = _build_system(ports=2, use_grant=False)

        async def testbench(ctx):
            ctx.set(mon.events.ready, 1)
            events = []

            for port, intr, adr in ((0, p0, 0x0a), (1, p1, 0x0b)):
                ctx.set(intr.adr, adr); ctx.set(intr.cyc, 1); ctx.set(intr.stb, 1)
                ctx.set(arb.bus.ack, 1)
                await ctx.tick().until(intr.ack)
                self._drain(ctx, mon, events)
                ctx.set(arb.bus.ack, 0)
                ctx.set(intr.cyc, 0); ctx.set(intr.stb, 0)
                await ctx.tick()

            self.assertEqual([e["port"] for e in events], [0, 1])
            self.assertEqual([e["adr"] for e in events], [0x0a, 0x0b])

        sim = Simulator(m)
        sim.add_clock(1e-6)
        sim.add_testbench(testbench)
        sim.run()

    def test_zero_wait_transfer_timing_unchanged(self):
        # A regular, non-waiting request keeps its one-cycle beat.
        m, arb, mon, (p0,) = _build_system( ports=1)

        async def testbench(ctx):
            ctx.set(mon.events.ready, 1)
            events = []
            ctx.set(p0.adr, 0x05); ctx.set(p0.cyc, 1); ctx.set(p0.stb, 1)
            ctx.set(p0.sel, 0b1111); ctx.set(p0.dat_w, 0xabcd)
            ctx.set(arb.bus.ack, 1); ctx.set(arb.bus.dat_r, 0x1234)
            await ctx.tick()
            self._drain(ctx, mon, events)
            self.assertEqual(ctx.get(p0.ack), 1)
            self.assertEqual(events[0]["stall_cycles"], 0)
            self.assertEqual(events[0]["arbitration_cycles"], 0)
            # A zero-wait transfer begins and ends within the same labelled cycle.
            self.assertEqual(events[0]["start_time"], events[0]["end_time"])

        sim = Simulator(m)
        sim.add_clock(1e-6)
        sim.add_testbench(testbench)
        sim.run()

    def test_identical_readback_two_distinct_events(self):
        m, arb, mon, (p0,) = _build_system( ports=1)

        async def testbench(ctx):
            ctx.set(mon.events.ready, 1)
            events = []

            for adr in (0x30, 0x40):
                ctx.set(p0.adr, adr); ctx.set(p0.cyc, 1); ctx.set(p0.stb, 1)
                ctx.set(arb.bus.ack, 1); ctx.set(arb.bus.dat_r, 0x5555)
                await ctx.tick()
                self._drain(ctx, mon, events)
                ctx.set(arb.bus.ack, 0)
                ctx.set(p0.cyc, 0); ctx.set(p0.stb, 0)
                await ctx.tick()

            self.assertEqual(len(events), 2)
            self.assertEqual([e["dat_r"] for e in events], [0x5555, 0x5555])
            # Same read data, but distinct addresses and distinct time windows.
            self.assertEqual([e["adr"] for e in events], [0x30, 0x40])
            self.assertNotEqual(events[0]["end_time"], events[1]["end_time"])
            self.assertLess(events[0]["end_time"], events[1]["start_time"])

        sim = Simulator(m)
        sim.add_clock(1e-6)
        sim.add_testbench(testbench)
        sim.run()

    def test_back_to_back_in_one_bus_cycle(self):
        # Two transfers within a single asserted CYC must be recorded as separate events with
        # per-transfer counters reset between them.
        m, arb, mon, (p0,) = _build_system(ports=1, features={"stall"})

        async def testbench(ctx):
            ctx.set(mon.events.ready, 1)
            events = []

            ctx.set(p0.cyc, 1)
            # First transfer: present, then hold STALL for two cycles, then respond.
            ctx.set(p0.stb, 1); ctx.set(p0.adr, 0x70)
            ctx.set(arb.bus.stall, 1)
            await ctx.tick()
            await ctx.tick()
            await ctx.tick()
            ctx.set(arb.bus.stall, 0); ctx.set(arb.bus.ack, 1)
            await ctx.tick()
            self._drain(ctx, mon, events)
            ctx.set(arb.bus.ack, 0)
            # Keep CYC high; wait out a cycle with no STB before the next transfer, and make sure
            # the first event has left the FIFO head.
            ctx.set(p0.stb, 0)
            await ctx.tick()
            self.assertEqual(len(events), 1)
            # Second, genuinely zero-wait transfer: STALL stays low, ACK on the presenting cycle.
            ctx.set(p0.stb, 1); ctx.set(p0.adr, 0x71)
            ctx.set(arb.bus.stall, 0); ctx.set(arb.bus.ack, 1)
            await ctx.tick()
            self._drain(ctx, mon, events)
            ctx.set(arb.bus.ack, 0); ctx.set(p0.cyc, 0); ctx.set(p0.stb, 0)
            await ctx.tick()

            self.assertEqual(len(events), 2)
            self.assertEqual([e["adr"] for e in events], [0x70, 0x71])
            # The first accumulated continued stall cycles; the second's counters restart at zero.
            self.assertEqual(events[0]["stall_cycles"], 2)
            self.assertEqual(events[1]["stall_cycles"], 0)
            self.assertEqual(events[1]["arbitration_cycles"], 0)
            self.assertLess(events[0]["end_time"], events[1]["start_time"])

        sim = Simulator(m)
        sim.add_clock(1e-6)
        sim.add_testbench(testbench)
        sim.run()

    def test_err_and_rty_responses(self):
        m, arb, mon, (p0,) = _build_system( ports=1,
                                           features={"stall", "err", "rty"})

        async def testbench(ctx):
            ctx.set(mon.events.ready, 1)
            events = []

            ctx.set(p0.cyc, 1); ctx.set(p0.stb, 1)
            ctx.set(arb.bus.err, 1)
            await ctx.tick()
            self._drain(ctx, mon, events)
            ctx.set(arb.bus.err, 0); ctx.set(p0.cyc, 0); ctx.set(p0.stb, 0)
            await ctx.tick()

            ctx.set(p0.cyc, 1); ctx.set(p0.stb, 1)
            ctx.set(arb.bus.rty, 1)
            await ctx.tick()
            self._drain(ctx, mon, events)
            ctx.set(arb.bus.rty, 0); ctx.set(p0.cyc, 0); ctx.set(p0.stb, 0)
            await ctx.tick()

            self.assertEqual([e["response"] for e in events],
                             [MonitorResponse.ERR, MonitorResponse.RTY])

        sim = Simulator(m)
        sim.add_clock(1e-6)
        sim.add_testbench(testbench)
        sim.run()

    def test_no_stall_feature_compatibility(self):
        # Without the STALL feature, a classic subordinate that has not answered yet is reported
        # as STALLED, exactly like a pipelined subordinate holding STALL high.
        m, arb, mon, (p0,) = _build_system( ports=1)

        async def testbench(ctx):
            ctx.set(mon.events.ready, 1)
            ctx.set(p0.cyc, 1); ctx.set(p0.stb, 1)
            # No ACK for a few cycles: the standard initiator sees STALL synthesized by the shim.
            for _ in range(3):
                await ctx.tick()
                self.assertEqual(ctx.get(mon.port_state[0]), MonitorState.STALLED)
            ctx.set(arb.bus.ack, 1)
            await ctx.tick()
            self.assertEqual(ctx.get(mon.port_state[0]), MonitorState.DONE)

        sim = Simulator(m)
        sim.add_clock(1e-6)
        sim.add_testbench(testbench)
        sim.run()

    def test_data_widths(self):
        for data_width, granularity in ((8, 8), (16, 8), (32, 16), (64, 32)):
            m, arb, mon, (p0,) = _build_system( ports=1, data_width=data_width,
                                               granularity=granularity)

            async def testbench(ctx):
                ctx.set(mon.events.ready, 1)
                events = []
                ctx.set(p0.cyc, 1); ctx.set(p0.stb, 1)
                ctx.set(p0.sel, (1 << (data_width // granularity)) - 1)
                ctx.set(arb.bus.ack, 1)
                await ctx.tick()
                self._drain(ctx, mon, events)
                self.assertEqual(events[0]["response"], MonitorResponse.ACK)
                self.assertEqual(mon.event_layout.size, mon._fifo.width)

            sim = Simulator(m)
            sim.add_clock(1e-6)
            sim.add_testbench(testbench)
            sim.run()

    def test_overrun_and_paused_observer(self):
        # A paused observer does not block normal requests; diagnostics are bounded by FIFO depth,
        # and overflow is signalled instead of stalling the bus.
        m, arb, mon, (p0,) = _build_system( ports=1, depth=2)

        async def testbench(ctx):
            # Observer holds ready low: nothing is drained.
            ctx.set(mon.events.ready, 0)

            for _ in range(4):
                ctx.set(p0.cyc, 1); ctx.set(p0.stb, 1)
                ctx.set(arb.bus.ack, 1)
                await ctx.tick()
                # The bus transaction still completes every cycle.
                self.assertEqual(ctx.get(p0.ack), 1)
                ctx.set(arb.bus.ack, 0)
                ctx.set(p0.cyc, 0); ctx.set(p0.stb, 0)
                await ctx.tick()

            self.assertEqual(ctx.get(mon.overrun), 1)

            # Drain the retained (bounded) diagnostics, counting the cycles on which the FIFO
            # presents an entry and the stream accepts it.
            ctx.set(mon.events.ready, 1)
            drained = 0
            for _ in range(6):
                if ctx.get(mon.events.valid) and ctx.get(mon.events.ready):
                    drained += 1
                await ctx.tick()
            self.assertEqual(drained, mon.depth)  # exactly the FIFO depth was retained
            self.assertEqual(ctx.get(mon.events.valid), 0)
            self.assertEqual(ctx.get(mon.overrun), 1)

            # The sticky flag can be cleared.
            ctx.set(mon.clear, 1)
            await ctx.tick()
            ctx.set(mon.clear, 0)
            self.assertEqual(ctx.get(mon.overrun), 0)

        sim = Simulator(m)
        sim.add_clock(1e-6)
        sim.add_testbench(testbench)
        sim.run()

    def test_wait_duration_readable(self):
        m, arb, mon, (p0,) = _build_system( ports=1, features={"stall"},
                                           time_width=8)

        async def testbench(ctx):
            ctx.set(mon.events.ready, 1)
            events = []
            ctx.set(p0.cyc, 1); ctx.set(p0.stb, 1)
            ctx.set(arb.bus.stall, 1)
            for _ in range(5):
                await ctx.tick()
            ctx.set(arb.bus.stall, 0)
            ctx.set(arb.bus.ack, 1)
            await ctx.tick()
            self._drain(ctx, mon, events)
            event = events[0]
            # The count covers the continued stalled cycles after the presenting cycle.
            self.assertEqual(event["stall_cycles"], 4)
            # The actual elapsed duration is directly readable from the paired timestamps: the
            # presenting cycle plus every continued stalled cycle up to the response.
            self.assertEqual(event["end_time"] - event["start_time"],
                             event["stall_cycles"] + 1)

        sim = Simulator(m)
        sim.add_clock(1e-6)
        sim.add_testbench(testbench)
        sim.run()


if __name__ == "__main__":
    unittest.main()
