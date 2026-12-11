"""Randomized property-based verification for ``DualSourceTransactionalFIFO``.

Each run drives both write sources and the read side with random valid/ready
and commit/discard strobes, while a pure-Python reference model tracks the
expected contents.  On every clock edge the test asserts:

* the free-slot count always matches the number of physically held words
  (no slot leaks or double allocation);
* ``empty``/``read_valid``/``full`` and the per-source ready/quota status match
  the reference state;
* every presented word (value and owner) matches the committed completion
  order, transaction by transaction.

Run directly with ``python stress_sim.py``.
"""
import random
from amaranth.sim import Simulator
from amlib.utils.dualsourcefifo import DualSourceTransactionalFIFO, NORMAL, URGENT

def run(depth, reserved, seed, cycles=3000):
    random.seed(seed)
    dut = DualSourceTransactionalFIFO(width=8, depth=depth, urgent_reserved=reserved)
    uc_n, uc_u = [], []
    ring, head = [], 0
    val = 1

    async def tb(ctx):
        nonlocal val, uc_n, uc_u, ring, head
        for _ in range(cycles):
            n_valid = random.random() < 0.5
            u_valid = random.random() < 0.5
            n_data = val & 0xFF
            u_data = (val | 0x80) & 0xFF
            c_n = random.random() < 0.10
            d_n = random.random() < 0.06
            c_u = random.random() < 0.10
            d_u = random.random() < 0.06
            r_rdy = random.random() < 0.6
            r_c = random.random() < 0.08
            r_d = random.random() < 0.06
            ctx.set(dut.write_data_normal, n_data)
            ctx.set(dut.write_valid_normal, int(n_valid))
            ctx.set(dut.write_data_urgent, u_data)
            ctx.set(dut.write_valid_urgent, int(u_valid))
            ctx.set(dut.write_commit_normal, int(c_n))
            ctx.set(dut.write_discard_normal, int(d_n))
            ctx.set(dut.write_commit_urgent, int(c_u))
            ctx.set(dut.write_discard_urgent, int(d_u))
            ctx.set(dut.read_ready, int(r_rdy))
            ctx.set(dut.read_commit, int(r_c))
            ctx.set(dut.read_discard, int(r_d))

            ready_n = ctx.get(dut.write_ready_normal)
            ready_u = ctx.get(dut.write_ready_urgent)
            read_valid = ctx.get(dut.read_valid)
            do_n = bool(n_valid and ready_n)
            do_u = bool(u_valid and ready_u)
            do_r = bool(r_rdy and read_valid and not r_d and not r_c)

            if do_u:
                uc_u.append((u_data, URGENT)); val += 1
            if do_n:
                uc_n.append((n_data, NORMAL)); val += 1

            # Write commits first (commit wins over a same-source discard), so
            # committed words are readable on this same edge like the hardware.
            if c_u:
                ring.extend(uc_u); uc_u = []
            if c_n:
                ring.extend(uc_n); uc_n = []
            if d_u and not c_u:
                uc_u = uc_u[-1:] if do_u else []
            if d_n and not c_n:
                uc_n = uc_n[-1:] if do_n else []

            # Read control then speculative read.
            if r_d and head != 0:
                head = 0
            elif r_c and head != 0:
                ring = ring[head:]; head = 0
            if do_r:
                assert head < len(ring), "read with empty reference"
                item = ring[head]
                rtl_item = (ctx.get(dut.read_data), ctx.get(dut.read_owner))
                assert rtl_item == item, f"data {rtl_item} != {item}"
                head += 1

            await ctx.tick()

            busy = len(uc_n) + len(uc_u) + len(ring)
            free = ctx.get(dut.space_available)
            assert free == depth - busy, f"slot leak free={free} busy={busy}"
            readable = len(ring) - head
            assert ctx.get(dut.empty) == (readable == 0), "empty mismatch"
            assert ctx.get(dut.read_valid) == (readable > 0), "valid mismatch"
            if readable > 0:
                rtl_head = (ctx.get(dut.read_data), ctx.get(dut.read_owner))
                assert rtl_head == ring[head], f"head {rtl_head} != {ring[head]}"
            assert ctx.get(dut.full) == (free == 0), "full mismatch"
            assert ctx.get(dut.write_ready_urgent) == (free >= 1), "urgent ready"
            assert ctx.get(dut.normal_space_available) == max(0, free - reserved), "quota"

    sim = Simulator(dut); sim.add_clock(1e-8); sim.add_testbench(tb); sim.run()
    print(f"depth={depth} reserved={reserved} seed={seed}: OK")

for depth, reserved in ((3,1),(3,2),(3,3),(5,1),(5,3)):
    for seed in range(6):
        run(depth, reserved, seed)
print("ALL STRESS TESTS PASSED")