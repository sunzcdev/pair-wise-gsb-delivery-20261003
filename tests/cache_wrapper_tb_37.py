from amaranth.sim import Simulator

from pycachegen import (
    CacheConfig,
    CacheWrapper,
    DelayConfig,
    ReplacementPolicies,
    WritePolicies,
)
from pycachegen.cache_config import InternalCacheConfig
from pycachegen.cache_directory import CacheDirectory
from pycachegen.interfaces import BlockStatus
from pycachegen.replacement_policy import ReplacementPolicy

from .tb_utils import CacheWrapperBenchHelper


def test_directory_distinguishes_zero_tag_valid_and_reserved():
    config = InternalCacheConfig(
        CacheConfig(16, 4, 2, ReplacementPolicies.LRU, WritePolicies.WRITE_BACK, True, 1),
        10,
        16,
        10,
        8,
    )
    directory = CacheDirectory(config)
    port = directory.port

    async def bench(ctx):
        # A tag of zero is still a real tag when valid and occupied are set.
        ctx.set(port.index, 0)
        ctx.set(port.write_way, 0)
        ctx.set(port.data_tag, 0)
        ctx.set(port.update_tag, 1)
        ctx.set(port.data_valid, 1)
        ctx.set(port.update_valid, 1)
        ctx.set(port.data_dirty, 1)
        ctx.set(port.update_dirty, 1)
        ctx.set(port.data_status, BlockStatus.OCCUPIED.value)
        ctx.set(port.update_status, 1)
        await ctx.tick()

        assert ctx.get(port.tag(0)) == 0
        assert ctx.get(port.valid_bits) & 1
        assert ctx.get(port.dirty_bits) & 1
        assert ctx.get(port.status(0)) == BlockStatus.OCCUPIED.value

        # A reserved way may carry a zero tag, but its valid bit stays clear.
        ctx.set(port.write_way, 1)
        ctx.set(port.data_tag, 0)
        ctx.set(port.update_tag, 1)
        ctx.set(port.data_valid, 0)
        ctx.set(port.update_valid, 1)
        ctx.set(port.data_status, BlockStatus.RESERVED.value)
        ctx.set(port.update_status, 1)
        await ctx.tick()

        assert ctx.get(port.tag(1)) == 0
        assert not (ctx.get(port.valid_bits) & 2)
        assert ctx.get(port.status(1)) == BlockStatus.RESERVED.value

    sim = Simulator(directory)
    sim.add_clock(1e-6)
    sim.add_testbench(bench)
    sim.run()


def test_two_way_four_set_occupancy_and_writeback_isolation():
    dut = CacheWrapper(
        num_ports=1,
        byte_size=8,
        address_width=10,
        delay_config=DelayConfig(read_delay=1, write_delay=1),
        cache_configs=[
            CacheConfig(
                data_width=16,
                num_ways=2,
                num_sets=4,
                replacement_policy=ReplacementPolicies.LRU,
                write_policy=WritePolicies.WRITE_BACK,
                write_allocate=True,
                block_size=1,
            )
        ],
        main_memory_data_width=16,
    )
    helper = CacheWrapperBenchHelper(dut)

    def address(set_index, tag):
        # block_size is one word and there are four sets, so the low two
        # address bits are the set index and the remaining bits are the tag.
        return (tag << 2) | set_index

    async def bench(ctx):
        # Fill both physical ways in every set. Tag 0 is written dirty; tag 1
        # is a zero-valued read miss.
        for set_index in range(4):
            await helper.write(ctx, address(set_index, 0), 0xA000 | set_index, False)
            await helper.read(ctx, address(set_index, 1), 0, False)

        for set_index in range(4):
            await helper.read(ctx, address(set_index, 0), 0xA000 | set_index, True)
            await helper.read(ctx, address(set_index, 1), 0, True)

        # Set 0 is full: its LRU dirty way is written back before tag 2 fills.
        await helper.read(ctx, address(0, 2), 0, False)
        await helper.read(ctx, address(0, 0), 0xA000 | 0, False)

        # The write-back and replacement in set 0 must not invalidate neighbors.
        for set_index in (1, 2, 3):
            await helper.read(ctx, address(set_index, 0), 0xA000 | set_index, True)
            await helper.read(ctx, address(set_index, 1), 0, True)

    sim = Simulator(dut)
    sim.add_clock(1e-6)
    sim.add_testbench(bench)
    sim.run()


def test_failed_reservation_is_isolated_to_selected_set():
    config = InternalCacheConfig(
        CacheConfig(16, 4, 2, ReplacementPolicies.LRU, WritePolicies.WRITE_BACK, True, 1),
        10,
        16,
        10,
        8,
    )
    dut = ReplacementPolicy(config)
    port = dut.port

    async def pulse(ctx, command, set_index, way):
        ctx.set(port.set, set_index)
        ctx.set(port.way, way)
        ctx.set(getattr(port, command), 1)
        await ctx.tick()
        ctx.set(getattr(port, command), 0)
        await ctx.tick()

    async def bench(ctx):
        # Reserve the raw LRU candidate in set 0. It is now occupied for
        # allocation accounting even though its fill has not completed.
        await pulse(ctx, "reserve", 0, 0)
        ctx.set(port.set, 0)
        await ctx.tick()
        assert ctx.get(port.empty_available) == 1
        assert ctx.get(port.empty_way) == 1
        assert ctx.get(port.policy_candidate) == 0
        assert ctx.get(port.policy_candidate_status) == BlockStatus.RESERVED.value
        assert ctx.get(port.selected_way) == 1
        assert ctx.get(port.selected_status) == BlockStatus.EMPTY.value

        # A failed/cancelled fill releases only that reservation.
        await pulse(ctx, "cancel", 0, 0)
        ctx.set(port.set, 0)
        await ctx.tick()
        assert ctx.get(port.empty_way) == 0

        # Commit a valid block in the neighboring set.
        await pulse(ctx, "fill", 1, 0)
        ctx.set(port.set, 1)
        await ctx.tick()
        assert ctx.get(port.occupied_bits) == 0b0001
        assert ctx.get(port.empty_way) == 1

        # A new failed reservation in set 0 must not change set 1's occupancy.
        await pulse(ctx, "reserve", 0, 0)
        ctx.set(port.set, 1)
        await ctx.tick()
        assert ctx.get(port.occupied_bits) == 0b0001
        assert ctx.get(port.empty_way) == 1
        assert ctx.get(port.policy_candidate_status) == BlockStatus.OCCUPIED.value
        assert ctx.get(port.selected_way) == 1

        await pulse(ctx, "cancel", 0, 0)
        ctx.set(port.set, 0)
        await ctx.tick()
        assert ctx.get(port.empty_way) == 0

    sim = Simulator(dut)
    sim.add_clock(1e-6)
    sim.add_testbench(bench)
    sim.run()
