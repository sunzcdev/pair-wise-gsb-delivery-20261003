from pycachegen import (
    CacheConfig,
    CacheWrapper,
    DelayConfig,
    ReplacementPolicies,
    WritePolicies,
)

from .tb_utils import CacheWrapperBenchHelper, run_bench


# Test the reservation semantics of a partially returned fill on the replacement policy component:
# a reserved block already counts as occupied, but a cancellation (e.g. an aborted fill) turns it back
# into a free block. The occupancy state is sized by the cache configuration, and every set behaves the
# same, so an unrelated set keeps its own free blocks.
def test():
    from pycachegen.cache_config import InternalCacheConfig
    from pycachegen.interfaces import BlockStatus
    from pycachegen.replacement_policy import ReplacementPolicy
    from amaranth.sim import Simulator

    num_ways, num_sets = 4, 2
    config = InternalCacheConfig(
        CacheConfig(16, num_ways, num_sets, ReplacementPolicies.LRU, WritePolicies.WRITE_BACK, True, 1),
        10,
        16,
        10,
        8,
    )
    dut = ReplacementPolicy(config)
    policy = dut.port

    async def settle(ctx, s, w):
        ctx.set(policy.set, s)
        ctx.set(policy.way, w)
        await ctx.tick()

    async def bench(ctx):
        await settle(ctx, 0, 0)
        assert ctx.get(policy.empty_available) == 1
        assert ctx.get(policy.empty_way) == 0

        # Reserve way 1 for an in-flight fill: it is no longer free but not yet a usable hit.
        ctx.set(policy.set, 0)
        ctx.set(policy.way, 1)
        ctx.set(policy.reserve, 1)
        await ctx.tick()
        ctx.set(policy.reserve, 0)
        await settle(ctx, 0, 0)
        assert ctx.get(policy.empty_available) == 1
        assert ctx.get(policy.empty_way) == 0

        # Cancel the reservation: way 1 is free again. The lowest free way is still 0.
        ctx.set(policy.set, 0)
        ctx.set(policy.way, 1)
        ctx.set(policy.cancel, 1)
        await ctx.tick()
        ctx.set(policy.cancel, 0)
        await settle(ctx, 0, 0)
        assert ctx.get(policy.empty_available) == 1
        assert ctx.get(policy.empty_way) == 0

        # Fill all ways of set 0: there is no free block left, the policy candidate is used.
        for way in range(num_ways):
            ctx.set(policy.set, 0)
            ctx.set(policy.way, way)
            ctx.set(policy.reserve, 1)
            await ctx.tick()
            ctx.set(policy.reserve, 0)
            ctx.set(policy.set, 0)
            ctx.set(policy.way, way)
            ctx.set(policy.fill, 1)
            await ctx.tick()
            ctx.set(policy.fill, 0)
        await settle(ctx, 0, 0)
        assert ctx.get(policy.empty_available) == 0
        assert ctx.get(policy.occupied_bits) == (1 << num_ways) - 1
        assert ctx.get(policy.selected_status) == BlockStatus.OCCUPIED.value

        # Invalidate way 2: it becomes free again and is the stable lowest free way.
        ctx.set(policy.set, 0)
        ctx.set(policy.way, 2)
        ctx.set(policy.invalidate, 1)
        await ctx.tick()
        ctx.set(policy.invalidate, 0)
        await settle(ctx, 0, 0)
        assert ctx.get(policy.empty_available) == 1
        assert ctx.get(policy.empty_way) == 2
        assert ctx.get(policy.selected_status) == BlockStatus.EMPTY.value

        # Another set is unaffected and still has its own free blocks.
        await settle(ctx, 1, 0)
        assert ctx.get(policy.empty_available) == 1
        assert ctx.get(policy.empty_way) == 0
        assert ctx.get(policy.occupied_bits) == 0

    sim = Simulator(dut)
    sim.add_clock(1e-6)
    sim.add_testbench(bench)
    sim.run()

