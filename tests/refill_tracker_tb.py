import pytest

from amaranth.sim import Simulator

from pycachegen import (
    CacheConfig,
    RefillStates,
    RefillTracker,
    ReplacementPolicies,
    WritePolicies,
)
from pycachegen.cache_config import InternalCacheConfig


def _build_config(block_size, be_data_width):
    cache_config = CacheConfig(
        data_width=16,
        num_ways=1,
        num_sets=4,
        replacement_policy=ReplacementPolicies.FIFO,
        write_policy=WritePolicies.WRITE_THROUGH,
        write_allocate=False,
        block_size=block_size,
    )
    return InternalCacheConfig(
        cache_config=cache_config,
        address_width=8,
        be_data_width=be_data_width,
        be_address_width=8 - ((be_data_width // 16).bit_length() - 1),
        byte_size=8,
    )


def _make_sim(dut):
    sim = Simulator(dut)
    sim.add_clock(1e-6)
    return sim


class RefillTrackerDriver:
    """Small driver around the RefillTracker port for readable test sequences."""

    def __init__(self, dut):
        self.port = dut.port

    def _clear_pulses(self, ctx):
        p = self.port
        ctx.set(p.start_refill, 0)
        ctx.set(p.conflict_request, 0)
        ctx.set(p.response_valid, 0)
        ctx.set(p.flush, 0)

    async def tick(self, ctx, count=1):
        self._clear_pulses(ctx)
        await ctx.tick().repeat(count)

    async def query(self, ctx, index, tag):
        p = self.port
        ctx.set(p.index, index)
        ctx.set(p.tag, tag)

    async def start_refill(self, ctx, index, tag):
        p = self.port
        ctx.set(p.index, index)
        ctx.set(p.tag, tag)
        ctx.set(p.start_refill, 1)
        await ctx.tick()
        ctx.set(p.start_refill, 0)

    async def conflict(self, ctx, index, tag):
        p = self.port
        ctx.set(p.index, index)
        ctx.set(p.tag, tag)
        ctx.set(p.conflict_request, 1)
        await ctx.tick()
        ctx.set(p.conflict_request, 0)

    async def response(self, ctx, index, tag, last):
        p = self.port
        ctx.set(p.response_index, index)
        ctx.set(p.response_tag, tag)
        ctx.set(p.response_last, int(last))
        ctx.set(p.response_valid, 1)
        await ctx.tick()
        ctx.set(p.response_valid, 0)

    async def flush(self, ctx):
        ctx.set(self.port.flush, 1)
        await ctx.tick()
        ctx.set(self.port.flush, 0)


def test_single_beat_direct_mapped_conflict():
    """Two addresses sharing the same lower bits (same index) with identical memory content.

    Reproduces the scenario from the issue: a first fill, a qualified hit afterwards, then a colliding replacement
    during which the recycled tag must not impersonate a hit and the final tag identifies which address is really
    readable once the replacement ends.
    """
    dut = RefillTracker(_build_config(block_size=1, be_data_width=16))
    drv = RefillTrackerDriver(dut)
    p = dut.port

    index = 0
    low_tag = 0b000001  # address with low index bits
    high_tag = 0b000010  # colliding address with the same index but a different tag

    async def bench(ctx):
        await drv.tick(ctx)

        # Nothing has been filled yet: no qualified hit, set is INVALID and not busy.
        await drv.query(ctx, index, low_tag)
        assert ctx.get(p.state) == RefillStates.INVALID.value
        assert ctx.get(p.qualified_hit) == 0
        assert ctx.get(p.busy) == 0
        assert ctx.get(p.in_flight) == 0

        # First read of the low address: a miss starts the first refill.
        await drv.start_refill(ctx, index, low_tag)
        await drv.query(ctx, index, low_tag)
        # While the backend is filling, even an equal tag is not a qualified hit (no stale impersonation).
        assert ctx.get(p.state) == RefillStates.FILLING.value
        assert ctx.get(p.qualified_hit) == 0
        assert ctx.get(p.in_flight) == 1
        assert ctx.get(p.busy) == 1
        assert ctx.get(p.final_tag) == low_tag

        # Backend finishes the single-beat line fill: replacement ends, data is really readable.
        await drv.response(ctx, index, low_tag, last=True)
        await drv.query(ctx, index, low_tag)
        assert ctx.get(p.state) == RefillStates.VALID.value
        assert ctx.get(p.qualified_hit) == 1
        assert ctx.get(p.final_tag) == low_tag
        assert ctx.get(p.busy) == 0

        # The colliding address (same lower bits) misses and starts a replacement for the same set.
        await drv.start_refill(ctx, index, high_tag)
        await drv.query(ctx, index, low_tag)
        # The recycled low tag must briefly NOT count as a hit during the active replacement.
        assert ctx.get(p.state) == RefillStates.FILLING.value
        assert ctx.get(p.qualified_hit) == 0
        assert ctx.get(p.final_tag) == high_tag
        await drv.query(ctx, index, high_tag)
        assert ctx.get(p.qualified_hit) == 0  # not yet filled, so still no hit

        # A late, invalid response for the recycled low tag is rejected and changes nothing.
        await drv.response(ctx, index, low_tag, last=True)
        await drv.query(ctx, index, high_tag)
        assert ctx.get(p.state) == RefillStates.FILLING.value
        assert ctx.get(p.qualified_hit) == 0

        # The legitimate response for the new tag completes the replacement.
        await drv.response(ctx, index, high_tag, last=True)
        await drv.query(ctx, index, high_tag)
        assert ctx.get(p.state) == RefillStates.VALID.value
        assert ctx.get(p.qualified_hit) == 1
        assert ctx.get(p.final_tag) == high_tag
        # The old address is now genuinely gone.
        await drv.query(ctx, index, low_tag)
        assert ctx.get(p.qualified_hit) == 0

        # Re-accessing the low address misses again, refills, and finally becomes the readable one.
        await drv.start_refill(ctx, index, low_tag)
        await drv.response(ctx, index, low_tag, last=True)
        await drv.query(ctx, index, low_tag)
        assert ctx.get(p.qualified_hit) == 1
        assert ctx.get(p.final_tag) == low_tag
        await drv.query(ctx, index, high_tag)
        assert ctx.get(p.qualified_hit) == 0

    sim = _make_sim(dut)
    sim.add_testbench(bench)
    sim.run()


def test_conflict_state_then_superseding_response():
    """The independent CONFLICT state: another same-index address arrives while a fill is active."""
    dut = RefillTracker(_build_config(block_size=1, be_data_width=16))
    drv = RefillTrackerDriver(dut)
    p = dut.port

    index = 1
    tag_a = 0b010101
    tag_b = 0b101010

    async def bench(ctx):
        await drv.start_refill(ctx, index, tag_a)
        # The second, colliding address arrives before the backend responded.
        await drv.conflict(ctx, index, tag_b)
        await drv.query(ctx, index, tag_b)
        assert ctx.get(p.state) == RefillStates.CONFLICT.value
        assert ctx.get(p.qualified_hit) == 0
        assert ctx.get(p.in_flight) == 1
        assert ctx.get(p.final_tag) == tag_b

        # A response for the superseded tag_a arrives late and must be ignored.
        await drv.response(ctx, index, tag_a, last=True)
        await drv.query(ctx, index, tag_b)
        assert ctx.get(p.state) == RefillStates.CONFLICT.value
        assert ctx.get(p.qualified_hit) == 0

        # Only the response matching the current in-flight tag finishes the replacement.
        await drv.response(ctx, index, tag_b, last=True)
        await drv.query(ctx, index, tag_b)
        assert ctx.get(p.state) == RefillStates.VALID.value
        assert ctx.get(p.qualified_hit) == 1
        assert ctx.get(p.final_tag) == tag_b

    sim = _make_sim(dut)
    sim.add_testbench(bench)
    sim.run()


def test_wrong_selection_response_is_ignored():
    """A response with a wrong set selection must not alter another set's qualification."""
    dut = RefillTracker(_build_config(block_size=1, be_data_width=16))
    drv = RefillTrackerDriver(dut)
    p = dut.port

    async def bench(ctx):
        await drv.start_refill(ctx, 0, tag := 0b000011)
        # A response carrying the right tag but targeting a different, idle set is ignored.
        await drv.response(ctx, 2, tag, last=True)
        await drv.query(ctx, 0, tag)
        assert ctx.get(p.state) == RefillStates.FILLING.value
        assert ctx.get(p.qualified_hit) == 0
        # The correctly selected response completes the refill.
        await drv.response(ctx, 0, tag, last=True)
        await drv.query(ctx, 0, tag)
        assert ctx.get(p.state) == RefillStates.VALID.value
        assert ctx.get(p.qualified_hit) == 1

    sim = _make_sim(dut)
    sim.add_testbench(bench)
    sim.run()


def test_independent_sets_progress_in_parallel():
    """Sets are independent: a busy set does not block qualified hits or fills of another set."""
    dut = RefillTracker(_build_config(block_size=1, be_data_width=16))
    drv = RefillTrackerDriver(dut)
    p = dut.port

    async def bench(ctx):
        # Set 0 gets a completed line.
        await drv.start_refill(ctx, 0, 0b000111)
        await drv.response(ctx, 0, 0b000111, last=True)
        # Set 1 starts a refill and stays busy.
        await drv.start_refill(ctx, 1, 0b001000)

        # Set 0 still answers qualified hits in parallel while set 1 is in flight.
        await drv.query(ctx, 0, 0b000111)
        assert ctx.get(p.qualified_hit) == 1
        await drv.query(ctx, 1, 0b001000)
        assert ctx.get(p.qualified_hit) == 0
        assert ctx.get(p.busy) == 1

        # Completing set 1 leaves set 0 untouched.
        await drv.response(ctx, 1, 0b001000, last=True)
        await drv.query(ctx, 0, 0b000111)
        assert ctx.get(p.qualified_hit) == 1
        await drv.query(ctx, 1, 0b001000)
        assert ctx.get(p.qualified_hit) == 1
        assert ctx.get(p.busy) == 0

    sim = _make_sim(dut)
    sim.add_testbench(bench)
    sim.run()


@pytest.mark.parametrize("block_size,be_data_width,beats", [(1, 16, 1), (4, 32, 2)])
def test_multi_beat_block_refill(block_size, be_data_width, beats):
    """A block refill only qualifies as a hit after the final beat, across common storage widths."""
    dut = RefillTracker(_build_config(block_size, be_data_width))
    drv = RefillTrackerDriver(dut)
    p = dut.port
    index = 3
    tag = 0b000100

    async def bench(ctx):
        await drv.start_refill(ctx, index, tag)
        for beat in range(beats):
            last = beat == beats - 1
            await drv.query(ctx, index, tag)
            assert ctx.get(p.qualified_hit) == 0
            assert ctx.get(p.in_flight) == 1
            await drv.response(ctx, index, tag, last=last)
        await drv.query(ctx, index, tag)
        assert ctx.get(p.state) == RefillStates.VALID.value
        assert ctx.get(p.qualified_hit) == 1
        assert ctx.get(p.final_tag) == tag

    sim = _make_sim(dut)
    sim.add_testbench(bench)
    sim.run()


def test_flush_invalidates_every_set():
    dut = RefillTracker(_build_config(block_size=1, be_data_width=16))
    drv = RefillTrackerDriver(dut)
    p = dut.port

    async def bench(ctx):
        await drv.start_refill(ctx, 0, 0b000001)
        await drv.response(ctx, 0, 0b000001, last=True)
        await drv.start_refill(ctx, 1, 0b000010)
        assert ctx.get(p.busy) == 1

        await drv.flush(ctx)
        for index in range(4):
            await drv.query(ctx, index, 0)
            assert ctx.get(p.state) == RefillStates.INVALID.value
            assert ctx.get(p.qualified_hit) == 0
        assert ctx.get(p.busy) == 0

    sim = _make_sim(dut)
    sim.add_testbench(bench)
    sim.run()
