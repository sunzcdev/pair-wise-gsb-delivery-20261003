"""Cycle-accurate tests for identity-preserving BusArbiter read returns.

The tests exercise the new ``o_read_*`` transaction interface directly on
``BusArbiter``.  The legacy ``o_data`` mux and the original CoreFSM timing are
covered by ``boneless/test/test_core.py``.
"""

import unittest

from amaranth.back import verilog
from amaranth.sim import Simulator

from ..gateware.core import BusArbiter, ReadReturnTracker


MEM = 0
EXT = 1


def simulate(dut, stimulus):
    simulator = Simulator(dut)
    simulator.add_clock(1e-6)
    simulator.add_testbench(stimulus)
    simulator.run()


async def admit(ctx, dut, source, address, data=None):
    """Present one actual data-read grant through the legacy controls."""
    ctx.set(dut.c_dir, dut.Dir.LD)
    ctx.set(dut.c_en, 1)
    ctx.set(dut.c_pc, 0)
    ctx.set(dut.c_xbus, source)
    ctx.set(dut.c_addr, dut.Addr.IND)
    ctx.set(dut.i_ptr, address)
    if source == EXT:
        ctx.set(dut.i_ext_data, 0 if data is None else data)
    else:
        ctx.set(dut.i_mem_data, 0 if data is None else data)
    await ctx.tick()
    ctx.set(dut.c_en, 0)


async def respond(ctx, dut, source, data):
    """Pulse one independent source response and wait for its capture edge."""
    if source == EXT:
        ctx.set(dut.i_ext_data, data)
        ctx.set(dut.i_ext_response, 1)
    else:
        ctx.set(dut.i_mem_data, data)
        ctx.set(dut.i_mem_response, 1)
    await ctx.tick()
    if source == EXT:
        ctx.set(dut.i_ext_response, 0)
    else:
        ctx.set(dut.i_mem_response, 0)


async def take(ctx, dut):
    ctx.set(dut.i_read_take, 1)
    await ctx.tick()
    ctx.set(dut.i_read_take, 0)


async def transaction(ctx, dut, source, address, data):
    await admit(ctx, dut, source, address)
    admitted = (ctx.get(dut.o_read_sent), ctx.get(dut.o_read_id),
                ctx.get(dut.o_read_source))
    await respond(ctx, dut, source, data)
    published = (ctx.get(dut.o_read_valid), ctx.get(dut.o_read_data),
                  ctx.get(dut.o_read_id), ctx.get(dut.o_read_source),
                  ctx.get(dut.o_read_addr), ctx.get(dut.o_read_response))
    await take(ctx, dut)
    consumed = (ctx.get(dut.o_read_taken), ctx.get(dut.o_read_valid),
                ctx.get(dut.o_read_source))
    return admitted, published, consumed


class BusReadIdentityTestCase(unittest.TestCase):
    def test_late_external_keeps_published_local_result(self):
        dut = BusArbiter()
        trace = []

        async def stimulus(ctx):
            await ctx.tick()

            # External request is admitted first.  Its early input value 31 is
            # only source data until a real response event arrives.
            await admit(ctx, dut, EXT, 0x1000, data=31)
            trace.append(("ext_admitted",
                          ctx.get(dut.o_read_sent),
                          ctx.get(dut.o_read_ext_sent),
                          ctx.get(dut.o_read_sent_count),
                          ctx.get(dut.o_read_inflight)))

            # A local request is admitted while the external transaction is
            # still pending and returns 19 first.
            await admit(ctx, dut, MEM, 0x2000, data=19)
            trace.append(("local_admitted",
                          ctx.get(dut.o_read_mem_sent),
                          ctx.get(dut.o_read_sent_count),
                          ctx.get(dut.o_read_inflight)))

            await respond(ctx, dut, MEM, 19)
            trace.append(("local_published",
                          ctx.get(dut.o_read_valid),
                          ctx.get(dut.o_read_data),
                          ctx.get(dut.o_read_source),
                          ctx.get(dut.o_read_id),
                          ctx.get(dut.o_read_addr),
                          ctx.get(dut.o_read_response)))

            # The physical local input changes to 43 without a new request or
            # response.  The already published record must remain 19.
            ctx.set(dut.i_mem_data, 43)
            trace.append(("local_input_changed",
                          ctx.get(dut.o_read_valid),
                          ctx.get(dut.o_read_data),
                          ctx.get(dut.o_read_id)))
            await ctx.tick()
            trace.append(("local_waits",
                          ctx.get(dut.o_read_valid),
                          ctx.get(dut.o_read_data),
                          ctx.get(dut.o_read_response),
                          ctx.get(dut.o_read_level)))

            await take(ctx, dut)
            trace.append(("local_taken",
                          ctx.get(dut.o_read_taken),
                          ctx.get(dut.o_read_valid),
                          ctx.get(dut.o_read_mem_take_count),
                          ctx.get(dut.o_read_take_count),
                          ctx.get(dut.o_read_inflight)))

            # The genuinely delayed external response 97 now arrives and is
            # bound to the earlier external transaction, not to the local one.
            await respond(ctx, dut, EXT, 97)
            trace.append(("ext_late_published",
                          ctx.get(dut.o_read_valid),
                          ctx.get(dut.o_read_data),
                          ctx.get(dut.o_read_source),
                          ctx.get(dut.o_read_id),
                          ctx.get(dut.o_read_addr),
                          ctx.get(dut.o_read_ext_response)))

            ctx.set(dut.i_ext_data, 99)
            trace.append(("ext_input_changed",
                          ctx.get(dut.o_read_data),
                          ctx.get(dut.o_read_id)))
            await take(ctx, dut)
            trace.append(("ext_taken",
                          ctx.get(dut.o_read_taken),
                          ctx.get(dut.o_read_ext_take_count),
                          ctx.get(dut.o_read_take_count),
                          ctx.get(dut.o_read_valid),
                          ctx.get(dut.o_read_inflight)))

        simulate(dut, stimulus)

        self.assertEqual(trace[0], ("ext_admitted", 1, 1, 1, 1))
        self.assertEqual(trace[1], ("local_admitted", 1, 2, 2))
        self.assertEqual(trace[2], ("local_published", 1, 19, MEM, 2, 0x2000, 1))
        self.assertEqual(trace[3], ("local_input_changed", 1, 19, 2))
        self.assertEqual(trace[4], ("local_waits", 1, 19, 0, 1))
        self.assertEqual(trace[5], ("local_taken", 1, 0, 1, 1, 1))
        self.assertEqual(trace[6], ("ext_late_published", 1, 97, EXT, 1, 0x1000, 1))
        self.assertEqual(trace[7], ("ext_input_changed", 97, 1))
        self.assertEqual(trace[8], ("ext_taken", 1, 1, 2, 0, 0))

    def test_equal_address_and_value_requests_have_distinct_identity(self):
        dut = BusArbiter()
        results = []

        async def stimulus(ctx):
            results.append(await transaction(ctx, dut, MEM, 0x1234, 0x55))
            results.append(await transaction(ctx, dut, MEM, 0x1234, 0x55))
            results.append((
                ctx.get(dut.o_read_sent_count),
                ctx.get(dut.o_read_response_count),
                ctx.get(dut.o_read_take_count),
                ctx.get(dut.o_read_mem_take_count),
                ctx.get(dut.o_read_ext_take_count),
            ))

        simulate(dut, stimulus)

        self.assertEqual(results[0], (
            (1, 1, MEM),
            (1, 0x55, 1, MEM, 0x1234, 1),
            (1, 0, MEM),
        ))
        self.assertEqual(results[1], (
            (1, 2, MEM),
            (1, 0x55, 2, MEM, 0x1234, 1),
            (1, 0, MEM),
        ))
        self.assertEqual(results[2], (2, 2, 2, 2, 0))

    def test_two_sources_same_value_are_separately_counted(self):
        dut = BusArbiter()
        trace = []

        async def stimulus(ctx):
            await admit(ctx, dut, EXT, 0x40, 0x55)
            await admit(ctx, dut, MEM, 0x40, 0x55)
            await respond(ctx, dut, MEM, 0x55)
            trace.append(("mem_first", ctx.get(dut.o_read_source),
                          ctx.get(dut.o_read_id), ctx.get(dut.o_read_data)))
            await take(ctx, dut)
            await respond(ctx, dut, EXT, 0x55)
            trace.append(("ext_second", ctx.get(dut.o_read_source),
                          ctx.get(dut.o_read_id), ctx.get(dut.o_read_data)))
            await take(ctx, dut)
            trace.append(("counts", ctx.get(dut.o_read_mem_take_count),
                          ctx.get(dut.o_read_ext_take_count),
                          ctx.get(dut.o_read_take_count)))

        simulate(dut, stimulus)
        self.assertEqual(trace[0], ("mem_first", MEM, 2, 0x55))
        self.assertEqual(trace[1], ("ext_second", EXT, 1, 0x55))
        self.assertEqual(trace[2], ("counts", 1, 1, 2))

    def test_three_events_and_waiting_level_are_distinct(self):
        tracker = ReadReturnTracker(depth=2)
        trace = []

        async def stimulus(ctx):
            ctx.set(tracker.i_req_valid, 1)
            ctx.set(tracker.i_req_source, MEM)
            ctx.set(tracker.i_req_addr, 0xABCD)
            await ctx.tick()
            trace.append(("sent", ctx.get(tracker.o_sent),
                           ctx.get(tracker.o_req_ready),
                           ctx.get(tracker.o_inflight)))

            ctx.set(tracker.i_req_valid, 0)
            await ctx.tick()
            trace.append(("sent_pulse_cleared", ctx.get(tracker.o_sent)))

            ctx.set(tracker.i_mem_data, 7)
            ctx.set(tracker.i_mem_response, 1)
            await ctx.tick()
            trace.append(("response", ctx.get(tracker.o_response),
                          ctx.get(tracker.o_valid),
                          ctx.get(tracker.o_data),
                          ctx.get(tracker.o_addr)))
            ctx.set(tracker.i_mem_response, 0)
            await ctx.tick()
            trace.append(("waiting", ctx.get(tracker.o_response),
                          ctx.get(tracker.o_valid),
                          ctx.get(tracker.o_level),
                          ctx.get(tracker.o_data)))

            ctx.set(tracker.i_take, 1)
            await ctx.tick()
            trace.append(("taken", ctx.get(tracker.o_taken),
                          ctx.get(tracker.o_valid),
                          ctx.get(tracker.o_take_count),
                          ctx.get(tracker.o_inflight)))

        simulate(tracker, stimulus)
        self.assertEqual(trace[0], ("sent", 1, 1, 1))
        self.assertEqual(trace[1], ("sent_pulse_cleared", 0))
        self.assertEqual(trace[2], ("response", 1, 1, 7, 0xABCD))
        self.assertEqual(trace[3], ("waiting", 0, 1, 1, 7))
        self.assertEqual(trace[4], ("taken", 1, 0, 1, 0))

    def test_bounded_table_backpressure_and_completion_order(self):
        dut = BusArbiter(read_depth=2)
        published = []
        tail = []
        full_trace = []

        async def stimulus(ctx):
            await admit(ctx, dut, MEM, 1, 11)
            await admit(ctx, dut, MEM, 2, 22)
            full_trace.append((
                ctx.get(dut.o_read_req_ready),
                ctx.get(dut.o_read_inflight),
                ctx.get(dut.o_read_sent_count)))
            # The fixed-depth table is full; another candidate is not admitted.
            await admit(ctx, dut, MEM, 3, 33)
            full_trace.append((
                ctx.get(dut.o_read_req_ready),
                ctx.get(dut.o_read_sent_count),
                ctx.get(dut.o_read_inflight)))

            await respond(ctx, dut, MEM, 11)
            await respond(ctx, dut, MEM, 22)
            published.append(ctx.get(dut.o_read_data))
            self.assertEqual(ctx.get(dut.o_read_level), 2)
            ctx.set(dut.i_mem_data, 99)
            self.assertEqual(ctx.get(dut.o_read_data), 11)

            await take(ctx, dut)
            published.append(ctx.get(dut.o_read_data))
            self.assertEqual(ctx.get(dut.o_read_req_ready), 1)

            # A slot freed by the slow consumer can admit the next request.
            await admit(ctx, dut, MEM, 3, 33)
            await respond(ctx, dut, MEM, 33)
            await take(ctx, dut)  # remove record 22
            published.append(ctx.get(dut.o_read_data))
            await take(ctx, dut)  # remove record 33
            tail.append(("after_last_take",
                         ctx.get(dut.o_read_valid),
                         ctx.get(dut.o_read_level),
                         ctx.get(dut.o_read_inflight)))

            for _ in range(8):
                await ctx.tick()
            tail.append(("idle_counts",
                ctx.get(dut.o_read_sent_count),
                ctx.get(dut.o_read_response_count),
                ctx.get(dut.o_read_take_count),
                ctx.get(dut.o_read_level),
                ctx.get(dut.o_read_inflight),
                ctx.get(dut.o_read_req_ready),
            ))

        simulate(dut, stimulus)
        self.assertEqual(published, [11, 22, 33])
        self.assertEqual(tail[0], ("after_last_take", 0, 0, 0))
        self.assertEqual(tail[1], ("idle_counts", 3, 3, 3, 0, 0, 1))
        self.assertEqual(full_trace, [(0, 2, 2), (0, 2, 2)])

    def test_cancelled_unsubmitted_read_does_not_accept_late_data(self):
        dut = BusArbiter()
        trace = []

        async def stimulus(ctx):
            ctx.set(dut.c_dir, dut.Dir.LD)
            ctx.set(dut.c_en, 1)
            ctx.set(dut.c_pc, 0)
            ctx.set(dut.c_xbus, MEM)
            ctx.set(dut.c_addr, dut.Addr.IND)
            ctx.set(dut.i_ptr, 0x7777)
            ctx.set(dut.i_read_cancel, 1)
            await ctx.tick()
            trace.append(("cancelled", ctx.get(dut.o_read_cancelled),
                          ctx.get(dut.o_read_cancel_count),
                          ctx.get(dut.o_read_sent_count),
                          ctx.get(dut.o_read_inflight)))
            ctx.set(dut.i_read_cancel, 0)
            ctx.set(dut.c_en, 0)

            # Data from the canceled candidate arrives later with a response
            # strobe.  There is no pending transaction to claim it.
            ctx.set(dut.i_mem_data, 97)
            ctx.set(dut.i_mem_response, 1)
            await ctx.tick()
            trace.append(("late_stray", ctx.get(dut.o_read_mem_stray),
                          ctx.get(dut.o_read_stray_count),
                          ctx.get(dut.o_read_response_count),
                          ctx.get(dut.o_read_valid)))
            ctx.set(dut.i_mem_response, 0)

            # The next legal request gets the first identity and its own 19.
            _, published, _ = await transaction(
                ctx, dut, MEM, 0x8888, 19)
            trace.append(("next_request", published[1], published[2],
                          published[3], ctx.get(dut.o_read_mem_take_count)))

        simulate(dut, stimulus)
        self.assertEqual(trace[0], ("cancelled", 1, 1, 0, 0))
        self.assertEqual(trace[1], ("late_stray", 1, 1, 0, 0))
        self.assertEqual(trace[2], ("next_request", 19, 1, MEM, 1))

    def test_simultaneous_source_responses_keep_completion_order(self):
        dut = BusArbiter(read_depth=2)
        trace = []

        async def stimulus(ctx):
            await admit(ctx, dut, MEM, 0x10, 11)
            await admit(ctx, dut, EXT, 0x20, 97)
            ctx.set(dut.i_mem_data, 11)
            ctx.set(dut.i_ext_data, 97)
            ctx.set(dut.i_mem_response, 1)
            ctx.set(dut.i_ext_response, 1)
            await ctx.tick()
            trace.append(("both_ready",
                          ctx.get(dut.o_read_level),
                          ctx.get(dut.o_read_data),
                          ctx.get(dut.o_read_source),
                          ctx.get(dut.o_read_id),
                          ctx.get(dut.o_read_mem_response),
                          ctx.get(dut.o_read_ext_response),
                          ctx.get(dut.o_read_response_count)))
            ctx.set(dut.i_mem_response, 0)
            ctx.set(dut.i_ext_response, 0)

            await take(ctx, dut)
            trace.append(("after_mem_take",
                          ctx.get(dut.o_read_valid),
                          ctx.get(dut.o_read_data),
                          ctx.get(dut.o_read_source),
                          ctx.get(dut.o_read_id),
                          ctx.get(dut.o_read_mem_take_count),
                          ctx.get(dut.o_read_ext_take_count)))
            await take(ctx, dut)
            trace.append(("after_ext_take",
                          ctx.get(dut.o_read_valid),
                          ctx.get(dut.o_read_take_count),
                          ctx.get(dut.o_read_inflight)))

        simulate(dut, stimulus)
        self.assertEqual(trace[0],
                         ("both_ready", 2, 11, MEM, 1, 1, 1, 2))
        self.assertEqual(trace[1],
                         ("after_mem_take", 1, 97, EXT, 2, 1, 0))
        self.assertEqual(trace[2], ("after_ext_take", 0, 2, 0))

    def test_take_and_next_response_in_same_cycle_do_not_lose_record(self):
        dut = BusArbiter(read_depth=3)
        trace = []

        async def stimulus(ctx):
            await admit(ctx, dut, MEM, 1, 11)
            await admit(ctx, dut, MEM, 2, 22)
            await admit(ctx, dut, EXT, 3, 97)

            await respond(ctx, dut, MEM, 11)
            self.assertEqual(ctx.get(dut.o_read_data), 11)

            # Consume record 11 while record 22's response arrives in the same
            # clock edge.
            ctx.set(dut.i_read_take, 1)
            ctx.set(dut.i_mem_data, 22)
            ctx.set(dut.i_mem_response, 1)
            await ctx.tick()
            ctx.set(dut.i_read_take, 0)
            ctx.set(dut.i_mem_response, 0)
            trace.append(("take_and_respond",
                          ctx.get(dut.o_read_taken),
                          ctx.get(dut.o_read_response),
                          ctx.get(dut.o_read_valid),
                          ctx.get(dut.o_read_data),
                          ctx.get(dut.o_read_id),
                          ctx.get(dut.o_read_level),
                          ctx.get(dut.o_read_take_count),
                          ctx.get(dut.o_read_response_count)))

            await take(ctx, dut)  # consume 22
            await respond(ctx, dut, EXT, 97)
            trace.append(("ext_after_mem",
                          ctx.get(dut.o_read_data),
                          ctx.get(dut.o_read_source),
                          ctx.get(dut.o_read_id),
                          ctx.get(dut.o_read_level)))
            await take(ctx, dut)
            trace.append(("empty", ctx.get(dut.o_read_valid),
                          ctx.get(dut.o_read_inflight),
                          ctx.get(dut.o_read_take_count)))

        simulate(dut, stimulus)
        self.assertEqual(trace[0],
                         ("take_and_respond", 1, 1, 1, 22, 2, 1, 1, 2))
        self.assertEqual(trace[1], ("ext_after_mem", 97, EXT, 3, 1))
        self.assertEqual(trace[2], ("empty", 0, 0, 3))

    def test_new_interface_and_core_fsm_are_synthesizable(self):
        arbiter_src = verilog.convert(
            BusArbiter(), name="bus_arbiter_identity", emit_src=False)
        tracker_src = verilog.convert(
            ReadReturnTracker(), name="read_return_tracker", emit_src=False)
        self.assertNotIn("$latch", arbiter_src)
        self.assertNotIn("$latch", tracker_src)
        for token in (
            "o_read_valid", "o_read_data", "o_read_source", "o_read_id",
            "o_read_sent", "o_read_response", "o_read_taken",
            "o_read_level", "o_read_mem_take_count",
        ):
            self.assertIn(token, arbiter_src)
        for token in ("i_req_valid", "i_mem_response", "i_ext_response",
                      "i_take", "o_req_ready"):
            self.assertIn(token, tracker_src)

        # The extended arbiter remains usable as the CoreFSM's bus unit.
        from ..gateware.core import CoreFSM
        core_src = verilog.convert(CoreFSM(), name="boneless_core_extended",
                                  emit_src=False)
        self.assertNotIn("$latch", core_src)


if __name__ == "__main__":
    unittest.main()
