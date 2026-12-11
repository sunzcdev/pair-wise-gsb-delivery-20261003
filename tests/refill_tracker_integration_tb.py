import pytest

from amaranth.sim import Simulator

from pycachegen import (
    CacheConfig,
    CacheWrapper,
    DelayConfig,
    RefillStates,
    ReplacementPolicies,
    WritePolicies,
)


def _make_dut(block_size, main_memory_data_width):
    return CacheWrapper(
        num_ports=1,
        byte_size=8,
        address_width=8,
        delay_config=DelayConfig(read_delay=3, write_delay=4),
        cache_configs=[
            CacheConfig(
                data_width=16,
                num_ways=1,  # direct mapped
                num_sets=4,
                replacement_policy=ReplacementPolicies.FIFO,
                write_policy=WritePolicies.WRITE_THROUGH,
                write_allocate=False,
                block_size=block_size,
            )
        ],
        main_memory_data_width=main_memory_data_width,
    )


def _tag_of(dut, address):
    cfg = dut.cache_configs[0]
    return (address >> (cfg.index_width + cfg.word_offset_width)) & ((1 << cfg.tag_width) - 1)


def _index_of(dut, address):
    cfg = dut.cache_configs[0]
    return (address >> cfg.word_offset_width) & ((1 << cfg.index_width) - 1)


async def _do_read(ctx, dut, address):
    """Issue one read and wait until it is fully completed and the port is ready again."""
    fe = dut.fe_0
    ctx.set(fe.address, address)
    ctx.set(fe.write_strobe, 0)
    ctx.set(fe.request_valid, 1)
    await ctx.tick()
    ctx.set(fe.request_valid, 0)
    while not ctx.get(fe.read_data_valid):
        await ctx.tick()
    data = ctx.get(fe.read_data)
    while not ctx.get(fe.port_ready):
        await ctx.tick()
    return data


async def _observe(ctx, dut, address):
    """Point the query port at an address and return (qualified_hit, final_tag, state)."""
    l1 = dut.l1_cache
    ctx.set(dut.fe_0.address, address)
    await ctx.tick()
    return ctx.get(l1.qualified_hit_o), ctx.get(l1.final_tag_o), ctx.get(l1.refill_tracker.port.state)


@pytest.mark.parametrize(
    "block_size,main_memory_data_width",
    [(1, 16), (4, 32)],
)
def test_direct_mapped_conflict_qualification_and_final_tag(block_size, main_memory_data_width):
    dut = _make_dut(block_size, main_memory_data_width)
    cfg = dut.cache_configs[0]
    l1 = dut.l1_cache

    # With 4 sets and word addressing, addresses 0 and 16 map to the same index but have different tags.
    low_address = 0
    colliding_address = 16
    assert _index_of(dut, low_address) == _index_of(dut, colliding_address)
    assert _tag_of(dut, low_address) != _tag_of(dut, colliding_address)

    async def bench(ctx):
        # First read of the low address: miss + refill.
        assert await _do_read(ctx, dut, low_address) == 0

        # After the replacement finished the line is genuinely readable: qualified hit and matching final tag.
        qualified, final_tag, state = await _observe(ctx, dut, low_address)
        assert state == RefillStates.VALID.value
        assert qualified == 1
        assert final_tag == _tag_of(dut, low_address)

        # The colliding address starts a replacement of the only way of this set.
        assert await _do_read(ctx, dut, colliding_address) == 0

        # Once it completes, the final tag identifies the colliding address as the one that is really readable.
        qualified, final_tag, state = await _observe(ctx, dut, colliding_address)
        assert state == RefillStates.VALID.value
        assert qualified == 1
        assert final_tag == _tag_of(dut, colliding_address)

        # The recycled low address must not be reported as a qualified hit anymore even though the data value (0)
        # happens to be identical in memory.
        qualified, final_tag, state = await _observe(ctx, dut, low_address)
        assert state == RefillStates.VALID.value
        assert qualified == 0
        assert final_tag == _tag_of(dut, colliding_address)

        # Re-accessing the low address misses, refills and finally becomes the readable line again.
        assert await _do_read(ctx, dut, low_address) == 0
        qualified, final_tag, state = await _observe(ctx, dut, low_address)
        assert state == RefillStates.VALID.value
        assert qualified == 1
        assert final_tag == _tag_of(dut, low_address)

        # A normal, non-conflicting hit in a different set is still answered on the original single-cycle response
        # path: the tracker reports VALID there as well. Pick an address that deterministically maps to index 2 for
        # both tested block sizes.
        other_address = 2 << cfg.word_offset_width
        assert _index_of(dut, other_address) == 2
        assert _index_of(dut, other_address) != _index_of(dut, low_address)
        assert await _do_read(ctx, dut, other_address) == 0
        # second access is a regular hit
        assert await _do_read(ctx, dut, other_address) == 0
        qualified, final_tag, state = await _observe(ctx, dut, other_address)
        assert state == RefillStates.VALID.value
        assert qualified == 1
        assert final_tag == _tag_of(dut, other_address)

    sim = Simulator(dut)
    sim.add_clock(1e-6)
    sim.add_testbench(bench)
    sim.run()


def test_qualified_hit_matches_observable_hit_for_resident_line():
    """For an unconflicted resident line the new qualification agrees with the cache's own hit statistic."""
    dut = _make_dut(block_size=1, main_memory_data_width=16)
    l1 = dut.l1_cache
    address = 0

    async def bench(ctx):
        await _do_read(ctx, dut, address)  # miss
        # second read is a hit
        fe = dut.fe_0
        ctx.set(fe.address, address)
        ctx.set(fe.write_strobe, 0)
        ctx.set(fe.request_valid, 1)
        await ctx.tick()
        ctx.set(fe.request_valid, 0)
        while not ctx.get(fe.port_ready):
            await ctx.tick()
        assert ctx.get(dut.hit_o_0) == 1
        assert ctx.get(l1.qualified_hit_o) == 1
        assert ctx.get(l1.final_tag_o) == _tag_of(dut, address)

    sim = Simulator(dut)
    sim.add_clock(1e-6)
    sim.add_testbench(bench)
    sim.run()
