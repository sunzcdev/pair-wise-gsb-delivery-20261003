# amaranth: UnusedElaboratable=no

import unittest

from amaranth import *
from amaranth.back import verilog
from amaranth.sim import Simulator

from amaranth_soc import gpio


def resource_address(dut, name):
    for _resource, resource_name, (start, _end) in dut.bus.memory_map.resources():
        if resource_name[-1] == name:
            return start
    raise KeyError(name)


async def csr_read(ctx, dut, address):
    ctx.set(dut.bus.addr, address)
    ctx.set(dut.bus.r_stb, 1)
    await ctx.tick()
    value = ctx.get(dut.bus.r_data)
    ctx.set(dut.bus.r_stb, 0)
    return value


async def csr_write(ctx, dut, address, data):
    ctx.set(dut.bus.addr, address)
    ctx.set(dut.bus.w_data, data)
    ctx.set(dut.bus.w_stb, 1)
    await ctx.tick()
    ctx.set(dut.bus.w_stb, 0)
    await ctx.tick()


async def wait_cycles(ctx, count):
    for _ in range(count):
        await ctx.tick()


def run_sim(dut, testbench):
    simulator = Simulator(dut)
    simulator.add_clock(1e-6)
    simulator.add_testbench(testbench)
    simulator.run()


class GpioObservationTestCase(unittest.TestCase):
    def test_register_map_and_compatibility(self):
        dut = gpio.Peripheral(
            pin_count=4,
            addr_width=8,
            data_width=8,
            input_stages=2,
            confirm_timeout=5,
            observation_timeout=7,
        )

        self.assertEqual(dut.confirm_timeout, 7)
        self.assertTrue(dut.observation_csr)
        self.assertIs(dut.pending, dut.observation_pending)
        self.assertIs(dut.confirmed, dut.observation_confirmed)
        self.assertIs(dut.conflict, dut.observation_conflict)
        self.assertEqual(
            [resource_address(dut, name) for name in
             ("Mode", "Input", "Output", "SetClr", "Pending", "Confirmed", "Conflict")],
            [0, 1, 2, 3, 4, 5, 6],
        )

        narrow = gpio.Peripheral(pin_count=4, addr_width=2, data_width=8)
        self.assertFalse(narrow.observation_csr)
        self.assertEqual(narrow.bus.addr_width, 2)

    def test_invalid_timeout(self):
        for kwargs in (
            {"confirm_timeout": 0},
            {"confirm_timeout": -1},
            {"confirm_timeout": "too long"},
            {"observation_timeout": 0},
        ):
            with self.assertRaises(TypeError):
                gpio.Peripheral(pin_count=1, addr_width=4, data_width=8, **kwargs)

    def test_push_pull_conflict_sticky_recovery_and_clear(self):
        dut = gpio.Peripheral(
            pin_count=4, addr_width=8, data_width=8,
            input_stages=2, confirm_timeout=4,
        )
        mode_a = resource_address(dut, "Mode")
        input_a = resource_address(dut, "Input")
        output_a = resource_address(dut, "Output")
        pending_a = resource_address(dut, "Pending")
        confirmed_a = resource_address(dut, "Confirmed")
        conflict_a = resource_address(dut, "Conflict")

        async def testbench(ctx):
            self.assertEqual(await csr_read(ctx, dut, pending_a), 0x0)
            self.assertEqual(await csr_read(ctx, dut, confirmed_a), 0x0)
            self.assertEqual(await csr_read(ctx, dut, conflict_a), 0x0)

            await csr_write(ctx, dut, mode_a, 0x01)  # pin 0: push-pull
            ctx.set(dut.pins[0].i, 0)
            await wait_cycles(ctx, 4)
            self.assertEqual(ctx.get(dut.observation_confirmed) & 1, 1)

            await csr_write(ctx, dut, output_a, 0x01)  # drive pin 0 high
            ctx.set(dut.pins[0].i, 0)                 # board keeps it low
            self.assertEqual(ctx.get(dut.observation_pending) & 1, 1)
            self.assertEqual(ctx.get(dut.observation_confirmed) & 1, 0)
            self.assertEqual(ctx.get(dut.observation_conflict) & 1, 0)

            await wait_cycles(ctx, 2)
            self.assertEqual(ctx.get(dut.observation_pending) & 1, 1)
            self.assertEqual(ctx.get(dut.observation_conflict) & 1, 0)

            await wait_cycles(ctx, 3)
            self.assertEqual(ctx.get(dut.observation_conflict) & 1, 1)
            self.assertEqual(ctx.get(dut.observation_pending) & 1, 0)
            self.assertEqual(await csr_read(ctx, dut, conflict_a), 0x1)

            # A temporary recovery must not erase the timed-out conflict trace.
            ctx.set(dut.pins[0].i, 1)
            await wait_cycles(ctx, 4)
            self.assertEqual(await csr_read(ctx, dut, input_a), 0x1)
            self.assertEqual(ctx.get(dut.observation_conflict) & 1, 1)
            self.assertEqual(await csr_read(ctx, dut, conflict_a), 0x1)

            # Write-one-to-clear restarts observation with the current high setting.
            await csr_write(ctx, dut, conflict_a, 0x01)
            await wait_cycles(ctx, 4)
            self.assertEqual(ctx.get(dut.observation_conflict) & 1, 0)
            self.assertEqual(ctx.get(dut.observation_confirmed) & 1, 1)
            self.assertEqual(await csr_read(ctx, dut, pending_a), 0x0)
            self.assertEqual(await csr_read(ctx, dut, confirmed_a), 0x1)
            self.assertEqual(await csr_read(ctx, dut, conflict_a), 0x0)

        run_sim(dut, testbench)

    def test_stale_matching_read_after_same_value_rewrite(self):
        dut = gpio.Peripheral(
            pin_count=1, addr_width=8, data_width=8,
            input_stages=2, confirm_timeout=32,
        )
        mode_a = resource_address(dut, "Mode")
        input_a = resource_address(dut, "Input")
        output_a = resource_address(dut, "Output")
        confirmed_a = resource_address(dut, "Confirmed")

        async def testbench(ctx):
            await csr_write(ctx, dut, mode_a, 0x01)
            ctx.set(dut.pins[0].i, 0)
            await wait_cycles(ctx, 4)

            await csr_write(ctx, dut, output_a, 0x00)
            await wait_cycles(ctx, 4)
            self.assertEqual(ctx.get(dut.observation_confirmed) & 1, 1)

            # Start a high round and let its old synchronized sample appear.
            await csr_write(ctx, dut, output_a, 0x01)
            ctx.set(dut.pins[0].i, 1)

            # Rewrite the same pin before the new round's pipeline eligibility completes.
            await csr_write(ctx, dut, output_a, 0x01)
            await wait_cycles(ctx, 1)
            self.assertEqual(ctx.get(dut._input.f.pin[0].r_data), 1)

            # This software read matches the stale/old value, but must not verify the rewrite.
            input_value = await csr_read(ctx, dut, input_a)
            self.assertEqual(input_value & 1, 1)
            self.assertEqual(ctx.get(dut.observation_pending) & 1, 1)
            self.assertEqual(ctx.get(dut.observation_confirmed) & 1, 0)
            self.assertEqual(await csr_read(ctx, dut, confirmed_a), 0x00)

            await wait_cycles(ctx, 2)
            self.assertEqual(ctx.get(dut.observation_confirmed) & 1, 1)
            self.assertEqual(await csr_read(ctx, dut, confirmed_a), 0x1)

        run_sim(dut, testbench)

    def test_stale_old_value_does_not_match_latest_target(self):
        dut = gpio.Peripheral(
            pin_count=1, addr_width=8, data_width=8,
            input_stages=2, confirm_timeout=32,
        )
        mode_a = resource_address(dut, "Mode")
        input_a = resource_address(dut, "Input")
        output_a = resource_address(dut, "Output")

        async def testbench(ctx):
            await csr_write(ctx, dut, mode_a, 0x01)
            ctx.set(dut.pins[0].i, 0)
            await wait_cycles(ctx, 4)

            await csr_write(ctx, dut, output_a, 0x01)
            ctx.set(dut.pins[0].i, 1)
            await csr_write(ctx, dut, output_a, 0x00)
            ctx.set(dut.pins[0].i, 0)

            await wait_cycles(ctx, 1)
            stale_input = await csr_read(ctx, dut, input_a)
            self.assertEqual(stale_input & 1, 1)
            self.assertEqual(ctx.get(dut.observation_pending) & 1, 1)
            self.assertEqual(ctx.get(dut.observation_confirmed) & 1, 0)

            await wait_cycles(ctx, 4)
            self.assertEqual(await csr_read(ctx, dut, input_a), 0x0)
            self.assertEqual(ctx.get(dut.observation_confirmed) & 1, 1)

        run_sim(dut, testbench)

    def test_open_drain_release_ignores_legal_external_low(self):
        dut = gpio.Peripheral(
            pin_count=1, addr_width=8, data_width=8,
            input_stages=2, confirm_timeout=4,
        )
        mode_a = resource_address(dut, "Mode")
        input_a = resource_address(dut, "Input")
        output_a = resource_address(dut, "Output")
        setclr_a = resource_address(dut, "SetClr")
        conflict_a = resource_address(dut, "Conflict")

        async def testbench(ctx):
            await csr_write(ctx, dut, mode_a, 0x02)  # pin 0: open-drain
            ctx.set(dut.pins[0].i, 0)
            await wait_cycles(ctx, 4)
            self.assertEqual(ctx.get(dut.pins[0].oe), 1)
            self.assertEqual(ctx.get(dut.observation_confirmed) & 1, 1)

            # Output=1 releases the open-drain driver. Another device may hold the line low.
            await csr_write(ctx, dut, output_a, 0x01)
            self.assertEqual(ctx.get(dut.pins[0].oe), 0)
            self.assertEqual(ctx.get(dut.observation_pending), 0)
            self.assertEqual(ctx.get(dut.observation_confirmed), 0)
            self.assertEqual(ctx.get(dut.observation_conflict), 0)

            ctx.set(dut.pins[0].i, 0)
            await wait_cycles(ctx, 10)
            self.assertEqual(await csr_read(ctx, dut, input_a), 0x0)
            self.assertEqual(await csr_read(ctx, dut, conflict_a), 0x0)
            self.assertEqual(ctx.get(dut.observation_conflict), 0)

            # Driving the open-drain pin low again arms a new judgement round.
            await csr_write(ctx, dut, output_a, 0x00)
            await wait_cycles(ctx, 4)
            self.assertEqual(ctx.get(dut.pins[0].oe), 1)
            self.assertEqual(ctx.get(dut.observation_confirmed) & 1, 1)

            # SetClr set is another valid way to release an open-drain pin.
            await csr_write(ctx, dut, setclr_a, 0x01)
            self.assertEqual(ctx.get(dut.pins[0].oe), 0)
            self.assertEqual(ctx.get(dut.observation_pending), 0)
            self.assertEqual(ctx.get(dut.observation_confirmed), 0)
            self.assertEqual(ctx.get(dut.observation_conflict), 0)
            await wait_cycles(ctx, 10)
            self.assertEqual(await csr_read(ctx, dut, conflict_a), 0x0)

        run_sim(dut, testbench)

    def test_switch_to_input_stops_old_round_before_timeout(self):
        dut = gpio.Peripheral(
            pin_count=1, addr_width=8, data_width=8,
            input_stages=2, confirm_timeout=4,
        )
        mode_a = resource_address(dut, "Mode")
        input_a = resource_address(dut, "Input")
        output_a = resource_address(dut, "Output")
        conflict_a = resource_address(dut, "Conflict")

        async def testbench(ctx):
            await csr_write(ctx, dut, mode_a, 0x01)
            await csr_write(ctx, dut, output_a, 0x01)
            ctx.set(dut.pins[0].i, 0)

            await wait_cycles(ctx, 2)
            self.assertEqual(ctx.get(dut.observation_pending) & 1, 1)
            self.assertEqual(ctx.get(dut.observation_conflict) & 1, 0)

            await csr_write(ctx, dut, mode_a, 0x00)  # input-only
            self.assertEqual(ctx.get(dut.pins[0].oe), 0)
            self.assertEqual(ctx.get(dut.observation_pending), 0)
            self.assertEqual(ctx.get(dut.observation_confirmed), 0)
            self.assertEqual(ctx.get(dut.observation_conflict), 0)

            await wait_cycles(ctx, 10)
            self.assertEqual(await csr_read(ctx, dut, input_a), 0x0)
            self.assertEqual(await csr_read(ctx, dut, conflict_a), 0x0)
            self.assertEqual(ctx.get(dut.observation_conflict), 0)

        run_sim(dut, testbench)

    def test_adjacent_pins_overlapping_updates_are_independent(self):
        dut = gpio.Peripheral(
            pin_count=4, addr_width=8, data_width=8,
            input_stages=2, confirm_timeout=4,
        )
        mode_a = resource_address(dut, "Mode")
        input_a = resource_address(dut, "Input")
        output_a = resource_address(dut, "Output")
        setclr_a = resource_address(dut, "SetClr")
        pending_a = resource_address(dut, "Pending")
        confirmed_a = resource_address(dut, "Confirmed")
        conflict_a = resource_address(dut, "Conflict")

        async def testbench(ctx):
            # pin 0/1 push-pull, pin 2 open-drain, pin 3 input.
            await csr_write(ctx, dut, mode_a, 0x25)
            ctx.set(dut.pins[0].i, 0)
            ctx.set(dut.pins[1].i, 1)
            ctx.set(dut.pins[2].i, 0)
            ctx.set(dut.pins[3].i, 0)

            # One Output word updates adjacent pins 0 and 1 in the same round.
            await csr_write(ctx, dut, output_a, 0x03)
            await wait_cycles(ctx, 8)

            self.assertEqual(ctx.get(dut.observation_pending), 0x0)
            self.assertEqual(ctx.get(dut.observation_confirmed), 0x6)
            self.assertEqual(ctx.get(dut.observation_conflict), 0x1)
            self.assertEqual(await csr_read(ctx, dut, input_a), 0x2)
            self.assertEqual(await csr_read(ctx, dut, pending_a), 0x0)
            self.assertEqual(await csr_read(ctx, dut, confirmed_a), 0x6)
            self.assertEqual(await csr_read(ctx, dut, conflict_a), 0x1)

            # One SetClr word clears adjacent pins 0 and 1 simultaneously.
            await csr_write(ctx, dut, setclr_a, 0x0A)
            await wait_cycles(ctx, 8)

            self.assertEqual(ctx.get(dut.pins[0].o), 0)
            self.assertEqual(ctx.get(dut.pins[0].oe), 1)
            self.assertEqual(ctx.get(dut.pins[1].o), 0)
            self.assertEqual(ctx.get(dut.pins[1].oe), 1)
            self.assertEqual(ctx.get(dut.pins[2].oe), 1)

            self.assertEqual(ctx.get(dut.observation_pending), 0x0)
            self.assertEqual(ctx.get(dut.observation_confirmed), 0x5)
            self.assertEqual(ctx.get(dut.observation_conflict), 0x2)
            self.assertEqual(await csr_read(ctx, dut, input_a), 0x2)
            self.assertEqual(await csr_read(ctx, dut, confirmed_a), 0x5)
            self.assertEqual(await csr_read(ctx, dut, conflict_a), 0x2)

        run_sim(dut, testbench)

    def test_sync_stage_count_changes_confirmation_alignment(self):
        for stages in (0, 1, 2, 3):
            with self.subTest(input_stages=stages):
                dut = gpio.Peripheral(
                    pin_count=1, addr_width=8, data_width=8,
                    input_stages=stages, confirm_timeout=20,
                )
                mode_a = resource_address(dut, "Mode")
                output_a = resource_address(dut, "Output")

                async def testbench(ctx, stages=stages):
                    await csr_write(ctx, dut, mode_a, 0x01)
                    await csr_write(ctx, dut, output_a, 0x01)
                    ctx.set(dut.pins[0].i, 1)

                    confirmed_after = None
                    for cycle in range(12):
                        await ctx.tick()
                        if ctx.get(dut.observation_confirmed) & 1:
                            confirmed_after = cycle + 1
                            break

                    self.assertEqual(confirmed_after, stages + 1)
                    await wait_cycles(ctx, 2)
                    self.assertEqual(ctx.get(dut.observation_confirmed) & 1, 1)

                run_sim(dut, testbench)

    def test_large_pin_count_spans_csr_words(self):
        pin_count = 16
        dut = gpio.Peripheral(
            pin_count=pin_count, addr_width=8, data_width=8,
            input_stages=2, confirm_timeout=6,
        )
        mode_a = resource_address(dut, "Mode")
        output_a = resource_address(dut, "Output")
        pending_a = resource_address(dut, "Pending")
        confirmed_a = resource_address(dut, "Confirmed")
        conflict_a = resource_address(dut, "Conflict")

        async def testbench(ctx):
            for offset in range(4):
                await csr_write(ctx, dut, mode_a + offset, 0x55)
            await wait_cycles(ctx, 4)
            self.assertEqual(ctx.get(dut.observation_confirmed), (1 << pin_count) - 1)

            await csr_write(ctx, dut, output_a, 0xFF)
            await csr_write(ctx, dut, output_a + 1, 0xFF)
            for n in range(pin_count):
                ctx.set(dut.pins[n].i, 0)

            await wait_cycles(ctx, 10)
            mask = (1 << pin_count) - 1
            self.assertEqual(ctx.get(dut.observation_conflict), mask)
            self.assertEqual(ctx.get(dut.observation_pending), 0)
            self.assertEqual(ctx.get(dut.observation_confirmed), 0)

            self.assertEqual(await csr_read(ctx, dut, pending_a), 0x00)
            self.assertEqual(await csr_read(ctx, dut, pending_a + 1), 0x00)
            self.assertEqual(await csr_read(ctx, dut, confirmed_a), 0x00)
            self.assertEqual(await csr_read(ctx, dut, confirmed_a + 1), 0x00)
            self.assertEqual(await csr_read(ctx, dut, conflict_a), 0xFF)
            self.assertEqual(await csr_read(ctx, dut, conflict_a + 1), 0xFF)

        run_sim(dut, testbench)

    def test_large_configuration_is_synthesizable(self):
        dut = gpio.Peripheral(
            pin_count=32,
            addr_width=16,
            data_width=8,
            input_stages=4,
            confirm_timeout=64,
        )
        source = verilog.convert(dut, name="gpio_observation_large", emit_src=False)
        self.assertIn("gpio_observation_large", source)
        self.assertIn("always", source)


if __name__ == "__main__":
    unittest.main()
