# amaranth: UnusedElaboratable=no

import unittest

from amaranth import *
from amaranth.sim import Simulator
from amaranth.back import verilog

from amaranth_soc import gpio


class GpioObservationTestCase(unittest.TestCase):
    def make_dut(self, **overrides):
        parameters = {
            "pin_count": 4,
            "addr_width": 3,
            "data_width": 8,
            "input_stages": 2,
            "observe_cycles": 4,
        }
        parameters.update(overrides)
        return gpio.Peripheral(**parameters)

    @staticmethod
    def resource_range(dut, name):
        for info in dut.bus.memory_map.all_resources():
            path = tuple(
                "".join(str(part) for part in path_part)
                if isinstance(path_part, tuple) else str(path_part)
                for path_part in info.path
            )
            if path == (name,):
                return info.start, info.end
        raise KeyError(name)

    def run_simulation(self, dut, testbench):
        simulator = Simulator(dut)
        simulator.add_clock(1e-6)
        simulator.add_testbench(testbench)
        simulator.run()

    async def write_word(self, ctx, dut, addr, data):
        ctx.set(dut.bus.addr, addr)
        ctx.set(dut.bus.w_data, data)
        ctx.set(dut.bus.w_stb, 1)
        await ctx.tick()
        ctx.set(dut.bus.w_stb, 0)
        await ctx.tick()

    async def read_word(self, ctx, dut, addr):
        ctx.set(dut.bus.addr, addr)
        ctx.set(dut.bus.r_stb, 1)
        await ctx.tick()
        data = ctx.get(dut.bus.r_data)
        ctx.set(dut.bus.r_stb, 0)
        return data

    async def write_register(self, ctx, dut, name, words):
        start, end = self.resource_range(dut, name)
        for offset, word in enumerate(words):
            await self.write_word(ctx, dut, start + offset, word)

    async def read_register(self, ctx, dut, name):
        start, end = self.resource_range(dut, name)
        return [await self.read_word(ctx, dut, start + offset)
                for offset in range(end - start)]

    async def status(self, ctx, dut, pin):
        words = await self.read_register(ctx, dut, "Status")
        pins_per_word = dut.bus.data_width // 2
        field_index = pin // pins_per_word
        bit_index = (pin % pins_per_word) * 2
        return gpio.DriveStatus((words[field_index] >> bit_index) & 0b11)

    async def conflict(self, ctx, dut, pin):
        words = await self.read_register(ctx, dut, "Conflict")
        return (words[pin // dut.bus.data_width] >> (pin % dut.bus.data_width)) & 1

    @staticmethod
    def direct_status(ctx, dut, pin):
        return gpio.DriveStatus(ctx.get(dut._status.f.pin[pin].r_data))

    async def configure_push_pull_low(self, ctx, dut, pins=(0, 1, 2, 3)):
        mode_addr = self.resource_range(dut, "Mode")[0]
        output_addr = self.resource_range(dut, "Output")[0]
        mode_word = 0
        for pin in pins:
            mode_word |= gpio.PinMode.PUSH_PULL.value << (2 * pin)
        await self.write_word(ctx, dut, mode_addr, mode_word)
        await self.write_word(ctx, dut, output_addr, 0)
        for pin in pins:
            ctx.set(dut.pins[pin].i, 0)
        for _ in range(12):
            await ctx.tick()

    def test_register_map_and_parameter_validation(self):
        dut = self.make_dut()
        self.assertEqual(dut.observe_cycles, 4)
        self.assertEqual(self.resource_range(dut, "Mode"), (0, 1))
        self.assertEqual(self.resource_range(dut, "Input"), (1, 2))
        self.assertEqual(self.resource_range(dut, "Output"), (2, 3))
        self.assertEqual(self.resource_range(dut, "SetClr"), (3, 4))
        self.assertEqual(self.resource_range(dut, "Status"), (4, 5))
        self.assertEqual(self.resource_range(dut, "Conflict"), (5, 6))

        narrow = gpio.Peripheral(pin_count=4, addr_width=2, data_width=8)
        self.assertEqual(narrow.bus.addr_width, 3)
        self.assertEqual(self.resource_range(narrow, "Mode")[0], 0)
        self.assertEqual(self.resource_range(narrow, "SetClr")[0], 3)
        self.assertEqual(self.resource_range(narrow, "Status")[0], 4)

        explicit = self.make_dut(observe_cycles=6)
        self.assertEqual(explicit.observe_cycles, 6)

        with self.assertRaisesRegex(TypeError, r"Observation cycles must be a non-negative"):
            self.make_dut(observe_cycles="four")
        with self.assertRaisesRegex(TypeError, r"Observation cycles must be a non-negative"):
            self.make_dut(observe_cycles=-1)
        with self.assertRaisesRegex(ValueError,
                r"Observation cycles must be greater than input stages 3, not 3"):
            self.make_dut(input_stages=3, observe_cycles=3)

    def test_pending_then_confirmed(self):
        dut = self.make_dut(input_stages=2, observe_cycles=4)

        async def testbench(ctx):
            await self.configure_push_pull_low(ctx, dut)
            await self.write_word(ctx, dut, self.resource_range(dut, "Output")[0], 1)
            ctx.set(dut.pins[0].i, 1)
            await ctx.tick()
            self.assertEqual(await self.status(ctx, dut, 0), gpio.DriveStatus.PENDING)
            for _ in range(10):
                await ctx.tick()
            self.assertEqual(await self.status(ctx, dut, 0), gpio.DriveStatus.CONFIRMED)
            self.assertEqual(await self.conflict(ctx, dut, 0), 0)

        self.run_simulation(dut, testbench)

    def test_conflict_recovery_latch_and_clear_while_active(self):
        dut = self.make_dut(input_stages=2, observe_cycles=4)

        async def testbench(ctx):
            conflict_addr = self.resource_range(dut, "Conflict")[0]
            await self.configure_push_pull_low(ctx, dut)
            self.assertEqual(await self.status(ctx, dut, 0), gpio.DriveStatus.CONFIRMED)

            await self.write_word(ctx, dut, self.resource_range(dut, "Output")[0], 1)
            ctx.set(dut.pins[0].i, 0)
            for _ in range(12):
                await ctx.tick()
            self.assertEqual(await self.status(ctx, dut, 0), gpio.DriveStatus.CONFLICT)
            self.assertEqual(await self.conflict(ctx, dut, 0), 1)

            ctx.set(dut.pins[0].i, 1)
            for _ in range(12):
                await ctx.tick()
            self.assertEqual(await self.status(ctx, dut, 0), gpio.DriveStatus.CONFIRMED)
            self.assertEqual(await self.conflict(ctx, dut, 0), 1)

            ctx.set(dut.pins[0].i, 0)
            for _ in range(12):
                await ctx.tick()
            self.assertEqual(await self.status(ctx, dut, 0), gpio.DriveStatus.CONFLICT)
            self.assertEqual(await self.conflict(ctx, dut, 0), 1)

            await self.write_word(ctx, dut, conflict_addr, 0b0001)
            self.assertEqual(await self.conflict(ctx, dut, 0), 0)
            self.assertEqual(await self.status(ctx, dut, 0), gpio.DriveStatus.CONFLICT)
            for _ in range(12):
                await ctx.tick()
            self.assertEqual(await self.conflict(ctx, dut, 0), 0)

            ctx.set(dut.pins[0].i, 1)
            for _ in range(12):
                await ctx.tick()
            self.assertEqual(await self.status(ctx, dut, 0), gpio.DriveStatus.CONFIRMED)
            self.assertEqual(await self.conflict(ctx, dut, 0), 0)

        self.run_simulation(dut, testbench)

    def test_pins_are_independent_and_legacy_registers_keep_working(self):
        dut = self.make_dut()

        async def testbench(ctx):
            input_addr = self.resource_range(dut, "Input")[0]
            output_addr = self.resource_range(dut, "Output")[0]
            setclr_addr = self.resource_range(dut, "SetClr")[0]
            await self.configure_push_pull_low(ctx, dut)

            ctx.set(dut.pins[0].i, 1)
            for _ in range(12):
                await ctx.tick()
            self.assertEqual(await self.status(ctx, dut, 0), gpio.DriveStatus.CONFLICT)
            self.assertEqual(await self.status(ctx, dut, 1), gpio.DriveStatus.CONFIRMED)
            self.assertEqual(await self.conflict(ctx, dut, 0), 1)
            self.assertEqual(await self.conflict(ctx, dut, 1), 0)

            ctx.set(dut.pins[2].i, 1)
            ctx.set(dut.pins[3].i, 1)
            for _ in range(3):
                await ctx.tick()
            input_value = await self.read_word(ctx, dut, input_addr)
            self.assertEqual(input_value & 0b1100, 0b1100)

            await self.write_word(ctx, dut, output_addr, 0b0101)
            await ctx.tick()
            self.assertEqual(ctx.get(dut.pins[0].o), 1)
            self.assertEqual(ctx.get(dut.pins[2].o), 1)
            self.assertEqual(ctx.get(dut.pins[1].o), 0)

            await self.write_word(ctx, dut, setclr_addr, 0b00000100)
            await ctx.tick()
            self.assertEqual(ctx.get(dut.pins[1].o), 1)

        self.run_simulation(dut, testbench)

    def test_input_mode_and_open_drain_release_stop_judgement(self):
        dut = self.make_dut()

        async def testbench(ctx):
            mode_addr = self.resource_range(dut, "Mode")[0]
            output_addr = self.resource_range(dut, "Output")[0]
            conflict_addr = self.resource_range(dut, "Conflict")[0]

            await self.write_word(ctx, dut, mode_addr, 0x55)
            await self.write_word(ctx, dut, output_addr, 0b0001)
            ctx.set(dut.pins[0].i, 0)
            for _ in range(12):
                await ctx.tick()
            self.assertEqual(await self.status(ctx, dut, 0), gpio.DriveStatus.CONFLICT)
            self.assertEqual(await self.conflict(ctx, dut, 0), 1)

            # Pin 0 switches to INPUT_ONLY (00); pins 1..3 remain push-pull (01).
            await self.write_word(ctx, dut, mode_addr, 0x54)
            self.assertEqual(ctx.get(dut.pins[0].oe), 0)
            self.assertEqual(self.direct_status(ctx, dut, 0), gpio.DriveStatus.RELEASED)
            self.assertEqual(await self.status(ctx, dut, 0), gpio.DriveStatus.RELEASED)
            self.assertEqual(await self.conflict(ctx, dut, 0), 1)

            # A released open-drain pin may be held low by another device without conflict.
            await self.write_word(ctx, dut, mode_addr, 0xAA)
            await self.write_word(ctx, dut, output_addr, 0x0F)
            ctx.set(dut.pins[0].i, 0)
            for _ in range(12):
                await ctx.tick()
            self.assertEqual(ctx.get(dut.pins[0].oe), 0)
            self.assertEqual(self.direct_status(ctx, dut, 0), gpio.DriveStatus.RELEASED)
            self.assertEqual(await self.status(ctx, dut, 0), gpio.DriveStatus.RELEASED)
            self.assertEqual(await self.conflict(ctx, dut, 0), 1)

            # The same open-drain pin now actively pulls low and matches the line.
            await self.write_word(ctx, dut, output_addr, 0x0E)
            for _ in range(12):
                await ctx.tick()
            self.assertEqual(ctx.get(dut.pins[0].oe), 1)
            self.assertEqual(await self.status(ctx, dut, 0), gpio.DriveStatus.CONFIRMED)

            # Another device holds the actively pulled-down line high.
            ctx.set(dut.pins[0].i, 1)
            for _ in range(12):
                await ctx.tick()
            self.assertEqual(await self.status(ctx, dut, 0), gpio.DriveStatus.CONFLICT)
            self.assertEqual(await self.conflict(ctx, dut, 0), 1)

            # Releasing the open-drain driver stops the old judgement immediately; the latch stays.
            await self.write_word(ctx, dut, output_addr, 0x0F)
            self.assertEqual(ctx.get(dut.pins[0].oe), 0)
            self.assertEqual(self.direct_status(ctx, dut, 0), gpio.DriveStatus.RELEASED)
            self.assertEqual(await self.status(ctx, dut, 0), gpio.DriveStatus.RELEASED)
            self.assertEqual(await self.conflict(ctx, dut, 0), 1)

            await self.write_word(ctx, dut, conflict_addr, 0b0001)
            self.assertEqual(await self.conflict(ctx, dut, 0), 0)

        self.run_simulation(dut, testbench)

    def test_stale_sample_of_old_generation_does_not_confirm_new_value(self):
        dut = self.make_dut(input_stages=3, observe_cycles=5)

        async def testbench(ctx):
            input_addr = self.resource_range(dut, "Input")[0]
            output_addr = self.resource_range(dut, "Output")[0]
            await self.configure_push_pull_low(ctx, dut, pins=(0,))
            self.assertEqual(await self.status(ctx, dut, 0), gpio.DriveStatus.CONFIRMED)

            await self.write_word(ctx, dut, output_addr, 1)
            ctx.set(dut.pins[0].i, 1)
            for _ in range(3):
                self.assertNotEqual(await self.status(ctx, dut, 0),
                                    gpio.DriveStatus.CONFIRMED)
                self.assertNotEqual(await self.status(ctx, dut, 0),
                                    gpio.DriveStatus.CONFLICT)

            input_value = await self.read_word(ctx, dut, input_addr)
            output_value = await self.read_word(ctx, dut, output_addr)
            self.assertEqual(output_value & 1, 1)
            if input_value & 1 == 0:
                self.assertEqual(await self.status(ctx, dut, 0), gpio.DriveStatus.PENDING)

            for _ in range(16):
                await ctx.tick()
            self.assertEqual(await self.status(ctx, dut, 0), gpio.DriveStatus.CONFIRMED)
            self.assertEqual(await self.conflict(ctx, dut, 0), 0)

        self.run_simulation(dut, testbench)

    def test_sync_stages_and_both_push_pull_directions(self):
        cases = [
            (0, 2),
            (1, 2),
            (2, 3),
            (2, 4),
            (3, 5),
            (4, 8),
        ]
        for input_stages, observe_cycles in cases:
            with self.subTest(input_stages=input_stages, observe_cycles=observe_cycles):
                dut = self.make_dut(input_stages=input_stages,
                                    observe_cycles=observe_cycles)

                async def testbench(ctx):
                    mode_addr = self.resource_range(dut, "Mode")[0]
                    output_addr = self.resource_range(dut, "Output")[0]
                    conflict_addr = self.resource_range(dut, "Conflict")[0]
                    await self.write_word(ctx, dut, mode_addr, 0x55)
                    await self.write_word(ctx, dut, output_addr, 0)
                    ctx.set(dut.pins[0].i, 0)
                    for _ in range(4 * observe_cycles):
                        await ctx.tick()
                    self.assertEqual(await self.status(ctx, dut, 0),
                                     gpio.DriveStatus.CONFIRMED)

                    for value in (1, 0, 1):
                        await self.write_word(ctx, dut, output_addr, value)
                        ctx.set(dut.pins[0].i, value)
                        for _ in range(4 * observe_cycles):
                            await ctx.tick()
                        self.assertEqual(await self.status(ctx, dut, 0),
                                         gpio.DriveStatus.CONFIRMED)
                        self.assertEqual(await self.read_word(ctx, dut, conflict_addr) & 1, 0)

                self.run_simulation(dut, testbench)

    def test_overlapping_adjacent_pin_updates(self):
        dut = self.make_dut(input_stages=2, observe_cycles=4)

        async def testbench(ctx):
            mode_addr = self.resource_range(dut, "Mode")[0]
            output_addr = self.resource_range(dut, "Output")[0]
            setclr_addr = self.resource_range(dut, "SetClr")[0]
            conflict_addr = self.resource_range(dut, "Conflict")[0]
            await self.write_word(ctx, dut, mode_addr, 0x55)
            await self.write_word(ctx, dut, output_addr, 0)
            ctx.set(dut.pins[0].i, 0)
            ctx.set(dut.pins[1].i, 0)
            for _ in range(12):
                await ctx.tick()
            self.assertEqual(await self.status(ctx, dut, 0), gpio.DriveStatus.CONFIRMED)
            self.assertEqual(await self.status(ctx, dut, 1), gpio.DriveStatus.CONFIRMED)

            # One bus cycle writes Output pin 0; the next writes SetClr pin 1. The strobe stays
            # valid across the two adjacent-pin updates.
            ctx.set(dut.bus.addr, output_addr)
            ctx.set(dut.bus.w_data, 0b0001)
            ctx.set(dut.bus.w_stb, 1)
            await ctx.tick()

            ctx.set(dut.bus.addr, setclr_addr)
            ctx.set(dut.bus.w_data, 0b00000100)
            await ctx.tick()
            ctx.set(dut.bus.w_stb, 0)

            for _ in range(4):
                await ctx.tick()
            ctx.set(dut.pins[1].i, 1)
            for _ in range(16):
                await ctx.tick()

            self.assertEqual(ctx.get(dut.pins[0].o), 1)
            self.assertEqual(ctx.get(dut.pins[1].o), 1)
            self.assertEqual(await self.status(ctx, dut, 0), gpio.DriveStatus.CONFLICT)
            self.assertEqual(await self.status(ctx, dut, 1), gpio.DriveStatus.CONFIRMED)
            self.assertEqual((await self.read_word(ctx, dut, conflict_addr)) & 0b11, 0b01)

        self.run_simulation(dut, testbench)

    def test_back_to_back_writes_keep_bus_cadence(self):
        dut = self.make_dut()

        async def testbench(ctx):
            output_addr = self.resource_range(dut, "Output")[0]
            ctx.set(dut.bus.addr, output_addr)
            ctx.set(dut.bus.w_stb, 1)
            for value in (0b0000, 0b0001, 0b0010, 0b0100):
                ctx.set(dut.bus.w_data, value)
                await ctx.tick()
            ctx.set(dut.bus.w_stb, 0)
            await ctx.tick()

            self.assertEqual(ctx.get(dut.pins[0].o), 0)
            self.assertEqual(ctx.get(dut.pins[1].o), 0)
            self.assertEqual(ctx.get(dut.pins[2].o), 1)

        self.run_simulation(dut, testbench)

    def test_multi_word_pin_count(self):
        dut = self.make_dut(pin_count=9, addr_width=4, data_width=8,
                            input_stages=2, observe_cycles=4)

        async def testbench(ctx):
            mode_start, mode_end = self.resource_range(dut, "Mode")
            output_start, output_end = self.resource_range(dut, "Output")
            mode_words = [0x55, 0x55, 0x01]
            mode_words += [0] * (mode_end - mode_start - len(mode_words))
            await self.write_register(ctx, dut, "Mode", mode_words)
            await self.write_register(ctx, dut, "Output",
                                      [0] * (output_end - output_start))
            for pin in range(9):
                ctx.set(dut.pins[pin].i, 0)
            for _ in range(20):
                await ctx.tick()

            status_words = await self.read_register(ctx, dut, "Status")
            self.assertEqual(gpio.DriveStatus(status_words[2] & 0b11),
                             gpio.DriveStatus.CONFIRMED)

            ctx.set(dut.pins[8].i, 1)
            for _ in range(20):
                await ctx.tick()
            status_words = await self.read_register(ctx, dut, "Status")
            conflict_words = await self.read_register(ctx, dut, "Conflict")
            self.assertEqual(gpio.DriveStatus(status_words[2] & 0b11),
                             gpio.DriveStatus.CONFLICT)
            self.assertEqual(conflict_words[1] & 0b1, 1)
            self.assertEqual(gpio.DriveStatus(status_words[0] & 0b11),
                             gpio.DriveStatus.CONFIRMED)

            # Clear the latched conflict for pin 8, which lives in the second Conflict data word.
            await self.write_register(ctx, dut, "Conflict", [0x00, 0x01])
            conflict_words = await self.read_register(ctx, dut, "Conflict")
            self.assertEqual(conflict_words[1] & 0b1, 0)
            status_words = await self.read_register(ctx, dut, "Status")
            self.assertEqual(gpio.DriveStatus(status_words[2] & 0b11),
                             gpio.DriveStatus.CONFLICT)

        self.run_simulation(dut, testbench)

    def test_verilog_is_synthesizable_for_narrow_and_wide_pin_maps(self):
        cases = [
            (4, 8, 3, 2, 4),
            (1, 8, 2, 0, 2),
            (9, 8, 5, 3, 5),
            (20, 16, 6, 1, 3),
        ]
        for pin_count, data_width, addr_width, input_stages, observe_cycles in cases:
            with self.subTest(pin_count=pin_count, data_width=data_width):
                dut = gpio.Peripheral(
                    pin_count=pin_count,
                    addr_width=addr_width,
                    data_width=data_width,
                    input_stages=input_stages,
                    observe_cycles=observe_cycles,
                )
                ports = [
                    dut.bus.addr,
                    dut.bus.r_stb,
                    dut.bus.w_stb,
                    dut.bus.w_data,
                    dut.bus.r_data,
                    dut.alt_mode,
                    *[pin.i for pin in dut.pins],
                    *[pin.o for pin in dut.pins],
                    *[pin.oe for pin in dut.pins],
                ]
                verilog.convert(dut, ports=ports)


if __name__ == "__main__":
    unittest.main()
