import unittest

from amaranth.sim import Simulator

from minerva.core import Minerva


# Exercise the cancellation of an in-flight division whose instruction is
# discarded by a trap.
#
# The program below enables timer interrupts, then executes a long
# division with the timer interrupt line already asserted. The interrupt
# is taken while the division occupies the M stage: the division must be
# cancelled (its busy run must end within two cycles instead of running
# its full length), the trap handler must run, and the division must be
# re-executed after mret and produce the correct result.
#
# 0x00  addi x1, x0, 0x40      # handler address
# 0x04  csrrw x0, mtvec, x1
# 0x08  addi x2, x0, 0x80      # mie.mtie
# 0x0c  csrrw x0, mie, x2
# 0x10  addi x3, x0, 1000      # dividend
# 0x14  addi x4, x0, 7         # divisor
# 0x18  addi x7, x0, 0x100     # data pointer
# 0x1c  addi x6, x0, 0x42      # handler flag value
# 0x20  csrrsi x0, mstatus, 8  # mstatus.mie
# 0x24  div  x5, x3, x4        # long division, interrupted
# 0x28  sw   x5, 4(x7)         # store result
# 0x2c  jal  x0, 0             # spin
# 0x40  sw   x6, 0(x7)         # handler: mark flag
# 0x44  mret
PROGRAM = {
    0x00: 0x04000093,
    0x01: 0x30509073,
    0x02: 0x08000113,
    0x03: 0x30411073,
    0x04: 0x3e800193,
    0x05: 0x00700213,
    0x06: 0x10000393,
    0x07: 0x04200313,
    0x08: 0x30046073,
    0x09: 0x0241c2b3,
    0x0a: 0x0053a223,
    0x0b: 0x0000006f,
    0x10: 0x0063a023,
    0x11: 0x30200073,
}

FLAG_ADDR   = 0x40 # 0x100 >> 2
RESULT_ADDR = 0x41 # 0x104 >> 2


class CoreDividerKillTestCase(unittest.TestCase):
    def test_interrupted_division_is_cancelled(self):
        mem = dict(PROGRAM)
        writes = []
        busy_runs = []
        trap_cycles = []

        core = Minerva(with_muldiv=True)
        sim = Simulator(core)

        cycles = 300
        cycle = [0]

        async def serve_ibus(ctx):
            bus = core.ibus
            ctx.set(bus.dat_r, 0)
            ctx.set(bus.err, 0)
            for _ in range(cycles):
                if ctx.get(bus.cyc) and ctx.get(bus.stb):
                    ctx.set(bus.ack, 1)
                    ctx.set(bus.dat_r, mem.get(ctx.get(bus.adr), 0))
                else:
                    ctx.set(bus.ack, 0)
                await ctx.tick()

        async def serve_dbus(ctx):
            bus = core.dbus
            ctx.set(bus.dat_r, 0)
            ctx.set(bus.err, 0)
            for _ in range(cycles):
                if ctx.get(bus.cyc) and ctx.get(bus.stb):
                    ctx.set(bus.ack, 1)
                    adr = ctx.get(bus.adr)
                    if ctx.get(bus.we):
                        sel = ctx.get(bus.sel)
                        wdata = ctx.get(bus.dat_w)
                        old = mem.get(adr, 0)
                        for i in range(4):
                            if (sel >> i) & 1:
                                old = (old & ~(0xff << (8 * i)) & 0xffffffff) \
                                    | (wdata & (0xff << (8 * i)))
                        mem[adr] = old
                        writes.append((adr, old, cycle[0]))
                    ctx.set(bus.dat_r, mem.get(adr, 0))
                else:
                    ctx.set(bus.ack, 0)
                await ctx.tick()

        async def monitor(ctx):
            ctx.set(core.timer_interrupt, 1)
            ctx.set(core.external_interrupt, 0)
            ctx.set(core.software_interrupt, 0)
            ctx.set(core.fast_interrupt, 0)
            busy_start = None
            for i in range(cycles):
                cycle[0] = i
                busy = ctx.get(core._divider.m_busy)
                if busy and busy_start is None:
                    busy_start = i
                if not busy and busy_start is not None:
                    busy_runs.append((busy_start, i))
                    busy_start = None
                if ctx.get(core._exception.m_trap) and ctx.get(core._m.valid):
                    trap_cycles.append(i)
                    # Acknowledge the interrupt so it is not taken again
                    # once the handler re-enables interrupts with mret.
                    ctx.set(core.timer_interrupt, 0)
                await ctx.tick()

        sim.add_clock(1e-6)
        sim.add_testbench(serve_ibus)
        sim.add_testbench(serve_dbus)
        sim.add_testbench(monitor)
        sim.run()

        # The interrupt was taken while a division occupied the M stage.
        self.assertTrue(trap_cycles)
        first_trap = trap_cycles[0]
        cancelled = [run for run in busy_runs
                     if run[0] <= first_trap <= run[1]]
        self.assertEqual(len(cancelled), 1)
        # The cancelled division released the unit within two cycles
        # instead of running its full length.
        self.assertLessEqual(cancelled[0][1] - first_trap, 2)
        # The trap handler ran...
        self.assertEqual(mem.get(FLAG_ADDR), 0x42)
        # ...and the division was re-executed after mret, producing the
        # correct quotient (1000 / 7 = 142).
        self.assertEqual(mem.get(RESULT_ADDR), 142)
        # The re-executed division ran to completion on its own.
        last_run = busy_runs[-1]
        self.assertGreaterEqual(last_run[1] - last_run[0], 30)


if __name__ == "__main__":
    unittest.main()
