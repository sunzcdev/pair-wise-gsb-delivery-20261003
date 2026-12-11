from pycachegen import (
    CacheConfig,
    CacheWrapper,
    DelayConfig,
    ReplacementPolicies,
    WritePolicies,
)

from .tb_utils import CacheWrapperBenchHelper, run_bench


# Test that a miss uses a free block before it evicts an occupied (dirty) one. The same semantics
# must hold for a fully associative (4 ways, 1 set) and a set associative (2 ways, 4 sets) cache.
def test():
    for num_ways, num_sets in ((4, 1), (2, 4)):
        dut = CacheWrapper(
            num_ports=1,
            byte_size=8,
            address_width=10,
            delay_config=DelayConfig(read_delay=3, write_delay=5),
            cache_configs=[
                CacheConfig(
                    data_width=16,
                    num_ways=num_ways,
                    num_sets=num_sets,
                    replacement_policy=ReplacementPolicies.LRU,
                    write_policy=WritePolicies.WRITE_BACK,
                    write_allocate=True,
                    block_size=1,
                )
            ],
            main_memory_data_width=16,
        )

        helper = CacheWrapperBenchHelper(dut)

        async def bench(ctx):
            index_bits = max(0, num_sets.bit_length() - 1)
            # first block of set 0
            base = 0
            # dirty block in the first way
            await helper.write(ctx, base, 0xAA00, False)

            # fill the remaining free ways with reads
            for i in range(1, num_ways):
                await helper.read(ctx, base + (i << index_bits), 0, False)

            # the dirty block and all filled blocks are still present -> nothing was evicted
            await helper.read(ctx, base, 0xAA00, True)
            for i in range(1, num_ways):
                await helper.read(ctx, base + (i << index_bits), 0, True)

            # the set is full now, so a real replacement happens via the LRU policy
            await helper.read(ctx, base + (num_ways << index_bits), 0, False)

        run_bench(dut=dut, bench=bench, vcd_filename=f"cache_wrapper_tb_35_{num_ways}x{num_sets}.vcd")
