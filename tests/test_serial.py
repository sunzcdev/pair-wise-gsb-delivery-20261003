# amaranth: UnusedElaboratable=no

from unittest import TestCase

from amaranth import *
from amaranth.lib.data import StructLayout
from amaranth.lib.fifo import SyncFIFO
from amaranth.lib.wiring import *
from amaranth.sim import *

from amaranth_stdio.serial import *


class _DummyPins:
    def __init__(self):
        self.rx = Signal(StructLayout({"i": 1}), init={"i": 1})
        self.tx = Signal(StructLayout({"o": 1}), init={"o": 1})


class AsyncSerialRXSignatureTestCase(TestCase):
    def test_simple(self):
        sig = AsyncSerialRX.Signature(divisor=10, divisor_bits=8, data_bits=7, parity="even")
        self.assertEqual(sig.divisor, 10)
        self.assertEqual(sig.divisor_bits, 8)
        self.assertEqual(sig.data_bits, 7)
        self.assertEqual(sig.parity, Parity.EVEN)
        self.assertEqual(sig.members, Signature({
            "divisor": In(unsigned(8), init=10),
            "data":    Out(unsigned(7)),
            "err":     Out(StructLayout({"overflow": 1, "frame": 1, "parity": 1})),
            "rdy":     Out(unsigned(1)),
            "ack":     In(unsigned(1)),
            "i":       In(unsigned(1), init=1),
        }).members)

    def test_defaults(self):
        sig = AsyncSerialRX.Signature(divisor=10)
        self.assertEqual(sig.divisor, 10)
        self.assertEqual(sig.divisor_bits, 4)
        self.assertEqual(sig.data_bits, 8)
        self.assertEqual(sig.parity, Parity.NONE)

    def test_eq(self):
        self.assertEqual(AsyncSerialRX.Signature(divisor=10, divisor_bits=8, data_bits=7, parity="even"),
                         AsyncSerialRX.Signature(divisor=10, divisor_bits=8, data_bits=7, parity="even"))
        # different divisor
        self.assertNotEqual(AsyncSerialRX.Signature(divisor=10, divisor_bits=8, data_bits=7, parity="even"),
                            AsyncSerialRX.Signature(divisor= 8, divisor_bits=8, data_bits=7, parity="even"))
        # different divisor_bits
        self.assertNotEqual(AsyncSerialRX.Signature(divisor=10, divisor_bits=8, data_bits=7, parity="even"),
                            AsyncSerialRX.Signature(divisor=10, divisor_bits=4, data_bits=7, parity="even"))
        # different data_bits
        self.assertNotEqual(AsyncSerialRX.Signature(divisor=10, divisor_bits=8, data_bits=7, parity="even"),
                            AsyncSerialRX.Signature(divisor=10, divisor_bits=8, data_bits=8, parity="even"))
        # different parity
        self.assertNotEqual(AsyncSerialRX.Signature(divisor=10, divisor_bits=8, data_bits=8, parity="even"),
                            AsyncSerialRX.Signature(divisor=10, divisor_bits=8, data_bits=8, parity="none"))

    def test_repr(self):
        sig = AsyncSerialRX.Signature(divisor=10, divisor_bits=8, data_bits=7, parity="even")
        self.assertEqual(repr(sig), "AsyncSerialRX.Signature(SignatureMembers({"
                                        "'divisor': In(unsigned(8), init=10), "
                                        "'data': Out(unsigned(7)), "
                                        "'err': Out(StructLayout({"
                                            "'overflow': 1, "
                                            "'frame': 1, "
                                            "'parity': 1})), "
                                        "'rdy': Out(unsigned(1)), "
                                        "'ack': In(unsigned(1)), "
                                        "'i': In(unsigned(1), init=1)}))")

    def test_wrong_divisor(self):
        with self.assertRaisesRegex(TypeError,
                r"Divisor initial value must be an integer greater than or equal to 5, not 4"):
            AsyncSerialRX.Signature(divisor=4)
        with self.assertRaisesRegex(TypeError,
                r"Divisor initial value must be an integer greater than or equal to 5, not 4"):
            AsyncSerialRX.Signature.check_parameters(divisor=4)

    def test_wrong_divisor_bits(self):
        with self.assertRaisesRegex(TypeError,
                r"Divisor bits must be an integer greater than or equal to 4, not 3"):
            AsyncSerialRX.Signature(divisor=8, divisor_bits=3)
        with self.assertRaisesRegex(TypeError,
                r"Divisor bits must be an integer greater than or equal to 4, not 3"):
            AsyncSerialRX.Signature.check_parameters(divisor=8, divisor_bits=3)

    def test_wrong_data_bits(self):
        with self.assertRaisesRegex(TypeError,
                r"Data bits must be a non-negative integer, not -1"):
            AsyncSerialRX.Signature(divisor=10, data_bits=-1)
        with self.assertRaisesRegex(TypeError,
                r"Data bits must be a non-negative integer, not -1"):
            AsyncSerialRX.Signature.check_parameters(divisor=10, data_bits=-1)

    def test_wrong_parity(self):
        with self.assertRaisesRegex(ValueError, r"'foo' is not a valid Parity"):
            AsyncSerialRX.Signature(divisor=10, parity="foo")
        with self.assertRaisesRegex(ValueError, r"'foo' is not a valid Parity"):
            AsyncSerialRX.Signature.check_parameters(divisor=10, parity="foo")


class AsyncSerialRXTestCase(TestCase):
    async def _rx_period(self, ctx, dut):
        await ctx.tick().repeat(ctx.get(dut.divisor))

    async def _rx_bits(self, ctx, dut, bits, pins=None):
        rx_i = dut.i if pins is None else pins.rx.i
        for bit in bits:
            await self._rx_period(ctx, dut)
            ctx.set(rx_i, bit)

    def _rx_test(self, dut, bits, *, data=None, errors=None, pins=None):
        async def testbench(ctx):
            self.assertFalse(ctx.get(dut.rdy))
            ctx.set(dut.ack, 1)
            await self._rx_bits(ctx, dut, bits, pins)
            await ctx.tick().until(dut.rdy)
            if data is not None:
                self.assertFalse(ctx.get(dut.err.overflow))
                self.assertFalse(ctx.get(dut.err.frame))
                self.assertFalse(ctx.get(dut.err.parity))
                self.assertEqual(ctx.get(dut.data), data)
            if errors is not None:
                for error in errors:
                    self.assertTrue(ctx.get(getattr(dut.err, error)))

        sim = Simulator(dut)
        sim.add_clock(1e-6)
        sim.add_testbench(testbench)
        with sim.write_vcd(vcd_file="test.vcd"):
            sim.run()

    def test_signature(self):
        dut = AsyncSerialRX(divisor=10, divisor_bits=8, data_bits=7, parity="even")
        self.assertIsInstance(dut.signature, AsyncSerialRX.Signature)
        self.assertEqual(dut.signature.divisor, 10)
        self.assertEqual(dut.signature.divisor_bits, 8)
        self.assertEqual(dut.signature.data_bits, 7)
        self.assertEqual(dut.signature.parity, Parity.EVEN)

    def test_defaults(self):
        dut = AsyncSerialRX(divisor=10)
        self.assertEqual(dut.signature.divisor, 10)
        self.assertEqual(dut.signature.divisor_bits, 4)
        self.assertEqual(dut.signature.data_bits, 8)
        self.assertEqual(dut.signature.parity, Parity.NONE)

    def test_8n1(self):
        dut = AsyncSerialRX(divisor=5, data_bits=8, parity="none")
        self._rx_test(dut, [0, 1,0,1,0,1,1,1,0, 1], data=0b01110101)

    def test_16n1(self):
        dut = AsyncSerialRX(divisor=5, data_bits=16, parity="none")
        self._rx_test(dut, [0, 1,0,1,0,1,1,1,0,1,1,1,1,0,0,0,0, 1],
                      data=0b0000111101110101)

    def test_8m1(self):
        dut = AsyncSerialRX(divisor=5, data_bits=8, parity="mark")
        self._rx_test(dut, [0, 1,0,1,0,1,1,1,0, 1, 1], data=0b01110101)
        self._rx_test(dut, [0, 1,0,1,0,1,1,0,0, 1, 1], data=0b00110101)
        self._rx_test(dut, [0, 1,0,1,0,1,1,1,0, 0, 1], errors={"parity"})

    def test_8s1(self):
        dut = AsyncSerialRX(divisor=5, data_bits=8, parity="space")
        self._rx_test(dut, [0, 1,0,1,0,1,1,1,0, 0, 1], data=0b01110101)
        self._rx_test(dut, [0, 1,0,1,0,1,1,0,0, 0, 1], data=0b00110101)
        self._rx_test(dut, [0, 1,0,1,0,1,1,1,0, 1, 1], errors={"parity"})

    def test_8e1(self):
        dut = AsyncSerialRX(divisor=5, data_bits=8, parity="even")
        self._rx_test(dut, [0, 1,0,1,0,1,1,1,0, 1, 1], data=0b01110101)
        self._rx_test(dut, [0, 1,0,1,0,1,1,0,0, 0, 1], data=0b00110101)
        self._rx_test(dut, [0, 1,0,1,0,1,1,1,0, 0, 1], errors={"parity"})

    def test_8o1(self):
        dut = AsyncSerialRX(divisor=5, data_bits=8, parity="odd")
        self._rx_test(dut, [0, 1,0,1,0,1,1,1,0, 0, 1], data=0b01110101)
        self._rx_test(dut, [0, 1,0,1,0,1,1,0,0, 1, 1], data=0b00110101)
        self._rx_test(dut, [0, 1,0,1,0,1,1,1,0, 1, 1], errors={"parity"})

    def test_8n1_pins(self):
        pins = _DummyPins()
        dut = AsyncSerialRX(divisor=5, data_bits=8, parity="none", pins=pins)
        self._rx_test(dut, [0, 1,0,1,0,1,1,1,0, 1], data=0b01110101, pins=pins)

    def test_err_frame(self):
        dut = AsyncSerialRX(divisor=5)
        self._rx_test(dut, [0, 0,0,0,0,0,0,0,0, 0], errors={"frame"})

    def test_err_overflow(self):
        dut = AsyncSerialRX(divisor=5)

        async def testbench(ctx):
            self.assertFalse(ctx.get(dut.rdy))
            await self._rx_bits(ctx, dut, [0, 0,0,0,0,0,0,0,0, 1])
            await self._rx_period(ctx, dut)
            await ctx.tick()
            self.assertFalse(ctx.get(dut.rdy))
            self.assertTrue(ctx.get(dut.err.overflow))

        sim = Simulator(dut)
        sim.add_clock(1e-6)
        sim.add_testbench(testbench)
        with sim.write_vcd(vcd_file="test.vcd"):
            sim.run()

    def test_fifo(self):
        m = Module()
        m.submodules.dut  = dut  = AsyncSerialRX(divisor=5)
        m.submodules.fifo = fifo = SyncFIFO(width=8, depth=4)

        m.d.comb += [
            dut.ack.eq(fifo.w_rdy),
            fifo.w_en.eq(dut.rdy),
            fifo.w_data.eq(dut.data),
        ]

        async def testbench(ctx):
            await self._rx_bits(ctx, dut, [0, 1,0,1,0,1,0,1,0, 1,
                                           0, 0,1,0,1,0,1,0,1, 1])
            self.assertTrue(ctx.get(fifo.r_rdy))
            self.assertEqual(ctx.get(fifo.r_data), 0x55)
            ctx.set(fifo.r_en, 1)
            await ctx.tick()
            fifo_r_data_value, = await ctx.tick().sample(fifo.r_data).until(fifo.r_rdy)
            self.assertEqual(fifo_r_data_value, 0xAA)
            self.assertFalse(ctx.get(fifo.r_rdy))

        sim = Simulator(m)
        sim.add_clock(1e-6)
        sim.add_testbench(testbench)
        with sim.write_vcd(vcd_file="test.vcd"):
            sim.run()


class AsyncSerialTXSignatureTestCase(TestCase):
    def test_simple(self):
        sig = AsyncSerialTX.Signature(divisor=10, divisor_bits=8, data_bits=7, parity="even")
        self.assertEqual(sig.divisor, 10)
        self.assertEqual(sig.divisor_bits, 8)
        self.assertEqual(sig.data_bits, 7)
        self.assertEqual(sig.parity, Parity.EVEN)
        self.assertEqual(sig.members, Signature({
            "divisor": In(unsigned(8), init=10),
            "data":    In(unsigned(7)),
            "rdy":     Out(unsigned(1)),
            "ack":     In(unsigned(1)),
            "o":       Out(unsigned(1), init=1),
        }).members)

    def test_defaults(self):
        sig = AsyncSerialTX.Signature(divisor=10)
        self.assertEqual(sig.divisor, 10)
        self.assertEqual(sig.divisor_bits, 4)
        self.assertEqual(sig.data_bits, 8)
        self.assertEqual(sig.parity, Parity.NONE)

    def test_eq(self):
        self.assertEqual(AsyncSerialTX.Signature(divisor=10, divisor_bits=8, data_bits=7, parity="even"),
                         AsyncSerialTX.Signature(divisor=10, divisor_bits=8, data_bits=7, parity="even"))
        # different divisor
        self.assertNotEqual(AsyncSerialTX.Signature(divisor=10, divisor_bits=8, data_bits=7, parity="even"),
                            AsyncSerialTX.Signature(divisor= 8, divisor_bits=8, data_bits=7, parity="even"))
        # different divisor_bits
        self.assertNotEqual(AsyncSerialTX.Signature(divisor=10, divisor_bits=8, data_bits=7, parity="even"),
                            AsyncSerialTX.Signature(divisor=10, divisor_bits=4, data_bits=7, parity="even"))
        # different data_bits
        self.assertNotEqual(AsyncSerialTX.Signature(divisor=10, divisor_bits=8, data_bits=7, parity="even"),
                            AsyncSerialTX.Signature(divisor=10, divisor_bits=8, data_bits=8, parity="even"))
        # different parity
        self.assertNotEqual(AsyncSerialTX.Signature(divisor=10, divisor_bits=8, data_bits=8, parity="even"),
                            AsyncSerialTX.Signature(divisor=10, divisor_bits=8, data_bits=8, parity="none"))

    def test_repr(self):
        sig = AsyncSerialTX.Signature(divisor=10, divisor_bits=8, data_bits=7, parity="even")
        self.assertEqual(repr(sig), "AsyncSerialTX.Signature(SignatureMembers({"
                                        "'divisor': In(unsigned(8), init=10), "
                                        "'data': In(unsigned(7)), "
                                        "'rdy': Out(unsigned(1)), "
                                        "'ack': In(unsigned(1)), "
                                        "'o': Out(unsigned(1), init=1)}))")

    def test_wrong_divisor(self):
        with self.assertRaisesRegex(TypeError,
                r"Divisor initial value must be an integer greater than or equal to 1, not 0"):
            AsyncSerialTX.Signature(divisor=0)
        with self.assertRaisesRegex(TypeError,
                r"Divisor initial value must be an integer greater than or equal to 1, not 0"):
            AsyncSerialTX.Signature.check_parameters(divisor=0)

    def test_wrong_divisor_bits(self):
        with self.assertRaisesRegex(TypeError,
                r"Divisor bits must be an integer greater than or equal to 4, not 3"):
            AsyncSerialTX.Signature(divisor=8, divisor_bits=3)
        with self.assertRaisesRegex(TypeError,
                r"Divisor bits must be an integer greater than or equal to 4, not 3"):
            AsyncSerialTX.Signature.check_parameters(divisor=8, divisor_bits=3)

    def test_wrong_data_bits(self):
        with self.assertRaisesRegex(TypeError,
                r"Data bits must be a non-negative integer, not -1"):
            AsyncSerialTX.Signature(divisor=10, data_bits=-1)
        with self.assertRaisesRegex(TypeError,
                r"Data bits must be a non-negative integer, not -1"):
            AsyncSerialTX.Signature.check_parameters(divisor=10, data_bits=-1)

    def test_wrong_parity(self):
        with self.assertRaisesRegex(ValueError, r"'foo' is not a valid Parity"):
            AsyncSerialTX.Signature(divisor=10, parity="foo")
        with self.assertRaisesRegex(ValueError, r"'foo' is not a valid Parity"):
            AsyncSerialTX.Signature.check_parameters(divisor=10, parity="foo")


class AsyncSerialTXTestCase(TestCase):
    async def _tx_period(self, ctx, dut):
        await ctx.tick().repeat(ctx.get(dut.divisor))

    def _tx_test(self, dut, data, *, bits, pins=None):
        tx_o = dut.o if pins is None else pins.tx.o

        async def testbench(ctx):
            self.assertTrue(ctx.get(dut.rdy))
            ctx.set(dut.data, data)
            ctx.set(dut.ack, 1)
            await ctx.tick().until(dut.rdy)
            for bit in bits:
                await self._tx_period(ctx, dut)
                self.assertEqual(ctx.get(tx_o), bit)

        sim = Simulator(dut)
        sim.add_clock(1e-6)
        sim.add_testbench(testbench)
        with sim.write_vcd(vcd_file="test.vcd"):
            sim.run()

    def test_signature(self):
        dut = AsyncSerialTX(divisor=10, divisor_bits=8, data_bits=7, parity="even")
        self.assertIsInstance(dut.signature, AsyncSerialTX.Signature)
        self.assertEqual(dut.signature.divisor, 10)
        self.assertEqual(dut.signature.divisor_bits, 8)
        self.assertEqual(dut.signature.data_bits, 7)
        self.assertEqual(dut.signature.parity, Parity.EVEN)

    def test_defaults(self):
        dut = AsyncSerialTX(divisor=10)
        self.assertEqual(dut.signature.divisor, 10)
        self.assertEqual(dut.signature.divisor_bits, 4)
        self.assertEqual(dut.signature.data_bits, 8)
        self.assertEqual(dut.signature.parity, Parity.NONE)

    def test_8n1(self):
        dut = AsyncSerialTX(divisor=1, data_bits=8, parity="none")
        self._tx_test(dut, 0b01110101, bits=[0, 1,0,1,0,1,1,1,0, 1])

    def test_16n1(self):
        dut = AsyncSerialTX(divisor=1, data_bits=16, parity="none")
        self._tx_test(dut, 0b0000111101110101, bits=[0, 1,0,1,0,1,1,1,0,1,1,1,1,0,0,0,0, 1])

    def test_8m1(self):
        dut = AsyncSerialTX(divisor=1, data_bits=8, parity="mark")
        self._tx_test(dut, 0b01110101, bits=[0, 1,0,1,0,1,1,1,0, 1, 1])
        self._tx_test(dut, 0b00110101, bits=[0, 1,0,1,0,1,1,0,0, 1, 1])

    def test_8s1(self):
        dut = AsyncSerialTX(divisor=1, data_bits=8, parity="space")
        self._tx_test(dut, 0b01110101, bits=[0, 1,0,1,0,1,1,1,0, 0, 1])
        self._tx_test(dut, 0b00110101, bits=[0, 1,0,1,0,1,1,0,0, 0, 1])

    def test_8e1(self):
        dut = AsyncSerialTX(divisor=1, data_bits=8, parity="even")
        self._tx_test(dut, 0b01110101, bits=[0, 1,0,1,0,1,1,1,0, 1, 1])
        self._tx_test(dut, 0b00110101, bits=[0, 1,0,1,0,1,1,0,0, 0, 1])

    def test_8o1(self):
        dut = AsyncSerialTX(divisor=1, data_bits=8, parity="odd")
        self._tx_test(dut, 0b01110101, bits=[0, 1,0,1,0,1,1,1,0, 0, 1])
        self._tx_test(dut, 0b00110101, bits=[0, 1,0,1,0,1,1,0,0, 1, 1])

    def test_8n1_pins(self):
        pins = _DummyPins()
        dut = AsyncSerialTX(divisor=1, data_bits=8, parity="none", pins=pins)
        self._tx_test(dut, 0b01110101, bits=[0, 1,0,1,0,1,1,1,0, 1], pins=pins)

    def test_fifo(self):
        m = Module()
        m.submodules.tx   = dut  = AsyncSerialTX(divisor=1)
        m.submodules.fifo = fifo = SyncFIFO(width=8, depth=4)

        m.d.comb += [
            dut.ack.eq(fifo.r_rdy),
            dut.data.eq(fifo.r_data),
            fifo.r_en.eq(fifo.r_rdy & dut.rdy),
        ]

        async def testbench(ctx):
            self.assertTrue(ctx.get(fifo.w_rdy))
            ctx.set(fifo.w_en, 1)
            ctx.set(fifo.w_data, 0x55)
            await ctx.tick()
            self.assertTrue(ctx.get(fifo.w_rdy))
            ctx.set(fifo.w_data, 0xAA)
            await ctx.tick()
            ctx.set(fifo.w_en, 0)
            for bit in [0, 1,0,1,0,1,0,1,0, 1]:
                await self._tx_period(ctx, dut)
                self.assertEqual(ctx.get(dut.o), bit)
            await ctx.tick()
            for bit in [0, 0,1,0,1,0,1,0,1, 1]:
                await self._tx_period(ctx, dut)
                self.assertEqual(ctx.get(dut.o), bit)

        sim = Simulator(m)
        sim.add_clock(1e-6)
        sim.add_testbench(testbench)
        with sim.write_vcd(vcd_file="test.vcd"):
            sim.run()


class AsyncSerialSignatureTestCase(TestCase):
    def test_simple(self):
        sig = AsyncSerial.Signature(divisor=10, divisor_bits=8, data_bits=7, parity="even")
        self.assertEqual(sig.divisor, 10)
        self.assertEqual(sig.divisor_bits, 8)
        self.assertEqual(sig.data_bits, 7)
        self.assertEqual(sig.parity, Parity.EVEN)
        self.assertEqual(sig.members, Signature({
            "divisor": In(unsigned(8), init=10),
            "rx": Out(AsyncSerialRX.Signature(divisor=10, divisor_bits=8, data_bits=7, parity="even")),
            "tx": Out(AsyncSerialTX.Signature(divisor=10, divisor_bits=8, data_bits=7, parity="even")),
        }).members)

    def test_defaults(self):
        sig = AsyncSerial.Signature(divisor=10)
        self.assertEqual(sig.divisor, 10)
        self.assertEqual(sig.divisor_bits, 4)
        self.assertEqual(sig.data_bits, 8)
        self.assertEqual(sig.parity, Parity.NONE)

    def test_eq(self):
        self.assertEqual(AsyncSerial.Signature(divisor=10, divisor_bits=8, data_bits=7, parity="even"),
                         AsyncSerial.Signature(divisor=10, divisor_bits=8, data_bits=7, parity="even"))
        # different divisor
        self.assertNotEqual(AsyncSerial.Signature(divisor=10, divisor_bits=8, data_bits=7, parity="even"),
                            AsyncSerial.Signature(divisor= 8, divisor_bits=8, data_bits=7, parity="even"))
        # different divisor_bits
        self.assertNotEqual(AsyncSerial.Signature(divisor=10, divisor_bits=8, data_bits=7, parity="even"),
                            AsyncSerial.Signature(divisor=10, divisor_bits=4, data_bits=7, parity="even"))
        # different data_bits
        self.assertNotEqual(AsyncSerial.Signature(divisor=10, divisor_bits=8, data_bits=7, parity="even"),
                            AsyncSerial.Signature(divisor=10, divisor_bits=8, data_bits=8, parity="even"))
        # different parity
        self.assertNotEqual(AsyncSerial.Signature(divisor=10, divisor_bits=8, data_bits=8, parity="even"),
                            AsyncSerial.Signature(divisor=10, divisor_bits=8, data_bits=8, parity="none"))

    def test_repr(self):
        sig = AsyncSerial.Signature(divisor=10, divisor_bits=8, data_bits=7, parity="even")
        self.assertEqual(repr(sig), "AsyncSerial.Signature(SignatureMembers({"
                                        "'divisor': In(unsigned(8), init=10), "
                                        "'rx': Out(AsyncSerialRX.Signature(SignatureMembers({"
                                            "'divisor': In(unsigned(8), init=10), "
                                            "'data': Out(unsigned(7)), "
                                            "'err': Out(StructLayout({"
                                                "'overflow': 1, "
                                                "'frame': 1, "
                                                "'parity': 1})), "
                                            "'rdy': Out(unsigned(1)), "
                                            "'ack': In(unsigned(1)), "
                                            "'i': In(unsigned(1), init=1)}))), "
                                        "'tx': Out(AsyncSerialTX.Signature(SignatureMembers({"
                                            "'divisor': In(unsigned(8), init=10), "
                                            "'data': In(unsigned(7)), "
                                            "'rdy': Out(unsigned(1)), "
                                            "'ack': In(unsigned(1)), "
                                            "'o': Out(unsigned(1), init=1)})))}))")

    def test_wrong_divisor(self):
        with self.assertRaisesRegex(TypeError,
                r"Divisor initial value must be an integer greater than or equal to 5, not 4"):
            AsyncSerial.Signature(divisor=4)
        with self.assertRaisesRegex(TypeError,
                r"Divisor initial value must be an integer greater than or equal to 5, not 4"):
            AsyncSerial.Signature.check_parameters(divisor=4)

    def test_wrong_divisor_bits(self):
        with self.assertRaisesRegex(TypeError,
                r"Divisor bits must be an integer greater than or equal to 4, not 3"):
            AsyncSerial.Signature(divisor=8, divisor_bits=3)
        with self.assertRaisesRegex(TypeError,
                r"Divisor bits must be an integer greater than or equal to 4, not 3"):
            AsyncSerial.Signature.check_parameters(divisor=8, divisor_bits=3)

    def test_wrong_data_bits(self):
        with self.assertRaisesRegex(TypeError,
                r"Data bits must be a non-negative integer, not -1"):
            AsyncSerial.Signature(divisor=10, data_bits=-1)
        with self.assertRaisesRegex(TypeError,
                r"Data bits must be a non-negative integer, not -1"):
            AsyncSerial.Signature.check_parameters(divisor=10, data_bits=-1)

    def test_wrong_parity(self):
        with self.assertRaisesRegex(ValueError, r"'foo' is not a valid Parity"):
            AsyncSerial.Signature(divisor=10, parity="foo")
        with self.assertRaisesRegex(ValueError, r"'foo' is not a valid Parity"):
            AsyncSerial.Signature.check_parameters(divisor=10, parity="foo")


class AsyncSerialTestCase(TestCase):
    def test_signature(self):
        dut = AsyncSerial(divisor=10, divisor_bits=8, data_bits=7, parity="even")
        self.assertIsInstance(dut.signature, AsyncSerial.Signature)
        self.assertEqual(dut.signature.divisor, 10)
        self.assertEqual(dut.signature.divisor_bits, 8)
        self.assertEqual(dut.signature.data_bits, 7)
        self.assertEqual(dut.signature.parity, Parity.EVEN)

    def test_defaults(self):
        dut = AsyncSerial(divisor=10)
        self.assertEqual(dut.signature.divisor, 10)
        self.assertEqual(dut.signature.divisor_bits, 4)
        self.assertEqual(dut.signature.data_bits, 8)
        self.assertEqual(dut.signature.parity, Parity.NONE)

    def test_loopback(self):
        m = Module()
        m.submodules.dut = dut = AsyncSerial(divisor=5)

        m.d.comb += dut.rx.i.eq(dut.tx.o)

        async def testbench(ctx):
            self.assertTrue(ctx.get(dut.tx.rdy))
            ctx.set(dut.tx.data, 0xAA)
            ctx.set(dut.tx.ack, 1)
            await ctx.tick()
            ctx.set(dut.tx.ack, 0)
            ctx.set(dut.rx.ack, 1)
            await ctx.tick()
            await ctx.tick().until(dut.rx.rdy)
            self.assertEqual(ctx.get(dut.rx.data), 0xAA)

        sim = Simulator(m)
        sim.add_clock(1e-6)
        sim.add_testbench(testbench)
        with sim.write_vcd(vcd_file="test.vcd"):
            sim.run()

    def test_loopback_pins(self):
        pins = _DummyPins()

        m = Module()
        m.submodules.dut = dut = AsyncSerial(divisor=5, pins=pins)

        m.d.comb += pins.rx.i.eq(pins.tx.o)

        async def testbench(ctx):
            self.assertTrue(ctx.get(dut.tx.rdy))
            ctx.set(dut.tx.data, 0xAA)
            ctx.set(dut.tx.ack, 1)
            await ctx.tick()
            ctx.set(dut.tx.ack, 0)
            ctx.set(dut.rx.ack, 1)
            await ctx.tick()
            await ctx.tick().until(dut.rx.rdy)
            self.assertEqual(ctx.get(dut.rx.data), 0xAA)

        sim = Simulator(m)
        sim.add_clock(1e-6)
        sim.add_testbench(testbench)
        with sim.write_vcd(vcd_file="test.vcd"):
            sim.run()


class AsyncSerialRXFIFOSignatureTestCase(TestCase):
    def test_simple(self):
        sig = AsyncSerialRXFIFO.Signature(divisor=10, divisor_bits=8, data_widths=(8, 9),
                                          parity="even", depth=8)
        self.assertEqual(sig.divisor, 10)
        self.assertEqual(sig.divisor_bits, 8)
        self.assertEqual(sig.data_widths, (8, 9))
        self.assertEqual(sig.parity, Parity.EVEN)
        self.assertEqual(sig.depth, 8)
        self.assertEqual(sig.members, Signature({
            "divisor":      In(unsigned(8), init=10),
            "data_bits":    In(unsigned(4), init=8),
            "r_data":       Out(unsigned(9)),
            "r_data_bits":  Out(unsigned(4)),
            "r_err":        Out(StructLayout({"frame": 1, "parity": 1})),
            "r_rdy":        Out(unsigned(1)),
            "r_en":         In(unsigned(1)),
            "overflow":     Out(unsigned(1)),
            "overflow_ack": In(unsigned(1)),
            "i":            In(unsigned(1), init=1),
        }).members)

    def test_defaults(self):
        sig = AsyncSerialRXFIFO.Signature(divisor=10)
        self.assertEqual(sig.divisor, 10)
        self.assertEqual(sig.divisor_bits, 4)
        self.assertEqual(sig.data_widths, (8,))
        self.assertEqual(sig.parity, Parity.NONE)
        self.assertEqual(sig.depth, 4)

    def test_eq(self):
        args = dict(divisor=10, data_widths=(8, 9), parity="even", depth=4)
        self.assertEqual(AsyncSerialRXFIFO.Signature(**args),
                         AsyncSerialRXFIFO.Signature(**args))
        self.assertNotEqual(AsyncSerialRXFIFO.Signature(**args),
                            AsyncSerialRXFIFO.Signature(divisor=8, data_widths=(8, 9),
                                                        parity="even", depth=4))
        self.assertNotEqual(AsyncSerialRXFIFO.Signature(**args),
                            AsyncSerialRXFIFO.Signature(divisor=10, data_widths=(8,),
                                                        parity="even", depth=4))
        self.assertNotEqual(AsyncSerialRXFIFO.Signature(**args),
                            AsyncSerialRXFIFO.Signature(divisor=10, data_widths=(8, 9),
                                                        parity="none", depth=4))
        self.assertNotEqual(AsyncSerialRXFIFO.Signature(**args),
                            AsyncSerialRXFIFO.Signature(divisor=10, data_widths=(8, 9),
                                                        parity="even", depth=8))

    def test_wrong_divisor(self):
        with self.assertRaisesRegex(TypeError,
                r"Divisor initial value must be an integer greater than or equal to 5, not 4"):
            AsyncSerialRXFIFO.Signature(divisor=4)

    def test_wrong_data_widths(self):
        with self.assertRaisesRegex(TypeError, r"non-empty iterable"):
            AsyncSerialRXFIFO.Signature(divisor=10, data_widths=())
        with self.assertRaisesRegex(TypeError, r"non-empty iterable"):
            AsyncSerialRXFIFO.Signature(divisor=10, data_widths=(-1,))
        with self.assertRaisesRegex(TypeError, r"non-empty iterable"):
            AsyncSerialRXFIFO.Signature(divisor=10, data_widths=(9, 8))
        with self.assertRaisesRegex(TypeError, r"non-empty iterable"):
            AsyncSerialRXFIFO.Signature(divisor=10, data_widths=(8, 8))

    def test_zero_data_width_supported(self):
        # Width 0 is legal (a frame of just start + stop bits), matching AsyncSerialRX.
        sig = AsyncSerialRXFIFO.Signature(divisor=10, data_widths=(0, 8, 9))
        self.assertEqual(sig.data_widths, (0, 8, 9))

    def test_wrong_depth(self):
        with self.assertRaisesRegex(TypeError, r"FIFO depth must be a positive integer, not 0"):
            AsyncSerialRXFIFO.Signature(divisor=10, depth=0)

    def test_wrong_parity(self):
        with self.assertRaisesRegex(ValueError, r"'foo' is not a valid Parity"):
            AsyncSerialRXFIFO.Signature(divisor=10, parity="foo")


class AsyncSerialRXFIFOTestCase(TestCase):
    async def _period(self, ctx, dut):
        await ctx.tick().repeat(ctx.get(dut.divisor))

    def _parity_bit(self, parity, value, width):
        data = value & ((1 << width) - 1)
        if parity == "none":
            return None
        if parity == "mark":
            return 1
        if parity == "space":
            return 0
        reduction = bin(data).count("1") & 1
        return reduction if parity == "even" else 1 - reduction

    def _frame(self, value, width, parity):
        bits = [0]  # start bit
        bits += [(value >> k) & 1 for k in range(width)]
        parity_bit = self._parity_bit(parity, value, width)
        if parity_bit is not None:
            bits.append(parity_bit)
        bits.append(1)  # stop bit
        return bits

    async def _send(self, ctx, dut, value, width, *, parity="none"):
        # Standard framing: the testbench changes the line at bit-period boundaries while the
        # receiver samples each bit at its midpoint. Frames are back-to-back with no idle bit on
        # the wire: each bit (including the stop bit) is applied before advancing, so the stop bit
        # of one frame and the start bit of the next are adjacent bit periods at the original
        # serial rate. A width reconfiguration done by the caller between two ``_send`` calls
        # therefore takes effect at the next frame's actual start edge.
        bits = self._frame(value, width, parity)
        for bit in bits:
            ctx.set(dut.i, bit)
            await self._period(ctx, dut)
        ctx.set(dut.i, 1)

    async def _read_entry(self, ctx, dut):
        await ctx.tick().until(dut.r_rdy)
        entry = (ctx.get(dut.r_data), ctx.get(dut.r_data_bits),
                 ctx.get(dut.r_err.frame), ctx.get(dut.r_err.parity))
        ctx.set(dut.r_en, 1)
        await ctx.tick()
        ctx.set(dut.r_en, 0)
        return entry

    def _run(self, dut, testbench):
        sim = Simulator(dut)
        sim.add_clock(1e-6)
        sim.add_testbench(testbench)
        with sim.write_vcd(vcd_file="test.vcd"):
            sim.run()

    def test_9bit_word_keeps_ninth_bit(self):
        # The report that started it all: a 9-bit word of 346 (0b101011010) must not be folded
        # down to its low 8 bits (90) with the ninth bit silently treated as a stop bit.
        dut = AsyncSerialRXFIFO(divisor=5, data_widths=(8, 9))

        async def testbench(ctx):
            self.assertFalse(ctx.get(dut.r_rdy))
            ctx.set(dut.data_bits, 9)
            await self._send(ctx, dut, 346, 9)
            data, width, frame_err, _ = await self._read_entry(ctx, dut)
            self.assertEqual(data, 346)
            self.assertEqual(width, 9)
            self.assertFalse(frame_err)
            self.assertFalse(ctx.get(dut.r_rdy))

        self._run(dut, testbench)

    def test_width_is_owned_at_frame_start(self):
        # The width sampled at the start bit is held for the whole frame. Changing the width
        # while a 9-bit frame is in flight cannot truncate it, and the new width only applies to
        # the frame that starts afterwards.
        dut = AsyncSerialRXFIFO(divisor=5, data_widths=(8, 9))

        async def testbench(ctx):
            # Keep width 9 asserted while the start edge arrives and is sampled, then change the
            # configuration while the frame is in flight. The latched width stays 9 for the whole
            # frame; the new width 8 only applies to the frame that starts afterwards.
            ctx.set(dut.data_bits, 9)
            ctx.set(dut.i, 0)  # start bit; width 9 is what is latched at the start edge
            await self._period(ctx, dut)
            ctx.set(dut.data_bits, 8)  # reconfigure after the frame has started
            for k in range(9):
                ctx.set(dut.i, (346 >> k) & 1)
                await self._period(ctx, dut)
            ctx.set(dut.i, 1)  # stop bit
            await self._period(ctx, dut)
            # The next (8-bit) frame uses the new width.
            await self._send(ctx, dut, 165, 8)

            data, width, frame_err, _ = await self._read_entry(ctx, dut)
            self.assertEqual((data, width, frame_err), (346, 9, 0))
            data, width, frame_err, _ = await self._read_entry(ctx, dut)
            self.assertEqual((data, width, frame_err), (165, 8, 0))
            self.assertFalse(ctx.get(dut.r_rdy))

        self._run(dut, testbench)

    def test_8bit_default_keeps_legacy_usage(self):
        # With the default configuration the receiver behaves like an ordinary 8-bit receiver:
        # same baud timing, same payload, no extra idle gap.
        dut = AsyncSerialRXFIFO(divisor=5)

        async def testbench(ctx):
            await self._send(ctx, dut, 0xA5, 8)
            data, width, frame_err, _ = await self._read_entry(ctx, dut)
            self.assertEqual((data, width, frame_err), (0xA5, 8, 0))

        self._run(dut, testbench)

    def test_back_to_back_9bit_and_8bit_no_idle_gap(self):
        # Adjacent 9-bit and 8-bit frames, with no idle time between them, must each be recovered
        # with their own value and width. The boundary stays distinguishable.
        dut = AsyncSerialRXFIFO(divisor=5, data_widths=(8, 9))

        async def testbench(ctx):
            ctx.set(dut.data_bits, 9)
            await self._send(ctx, dut, 346, 9)
            # The previous frame has fully returned to IDLE, so reconfiguring now makes the new
            # width take effect at the start of the next frame.
            ctx.set(dut.data_bits, 8)
            await self._send(ctx, dut, 165, 8)
            ctx.set(dut.data_bits, 9)
            await self._send(ctx, dut, 511, 9)

            self.assertEqual((await self._read_entry(ctx, dut))[:2], (346, 9))
            self.assertEqual((await self._read_entry(ctx, dut))[:2], (165, 8))
            self.assertEqual((await self._read_entry(ctx, dut))[:2], (511, 9))
            self.assertFalse(ctx.get(dut.r_rdy))

        self._run(dut, testbench)

    def test_back_to_back_no_idle_gap_on_the_wire(self):
        # Frames of alternating width back-to-back, with the width already configured before each
        # start edge, must be received at the original serial rate with no inserted idle bit.
        dut = AsyncSerialRXFIFO(divisor=5, data_widths=(8, 9))

        async def testbench(ctx):
            ctx.set(dut.data_bits, 9)
            await self._send(ctx, dut, 346, 9)
            ctx.set(dut.data_bits, 8)
            await self._send(ctx, dut, 165, 8)
            ctx.set(dut.data_bits, 9)
            await self._send(ctx, dut, 511, 9)

            self.assertEqual((await self._read_entry(ctx, dut))[:2], (346, 9))
            self.assertEqual((await self._read_entry(ctx, dut))[:2], (165, 8))
            self.assertEqual((await self._read_entry(ctx, dut))[:2], (511, 9))
            self.assertFalse(ctx.get(dut.r_rdy))

        self._run(dut, testbench)

    def test_same_value_trailing_bits_are_distinguishable(self):
        # Several frames whose stop bits are all "1" and whose payloads keep the line high at the
        # boundary must not merge. Adjacent equal trailing bits remain attributable per frame.
        dut = AsyncSerialRXFIFO(divisor=5, data_widths=(8, 9))

        async def testbench(ctx):
            ctx.set(dut.data_bits, 9)
            await self._send(ctx, dut, 0b111111111, 9)  # every data bit and stop bit is 1
            ctx.set(dut.data_bits, 8)
            await self._send(ctx, dut, 0b11111111, 8)   # again all ones, one bit narrower
            ctx.set(dut.data_bits, 9)
            await self._send(ctx, dut, 346, 9)

            data, width, frame_err, _ = await self._read_entry(ctx, dut)
            self.assertEqual((data, width, frame_err), (0x1FF, 9, 0))
            data, width, frame_err, _ = await self._read_entry(ctx, dut)
            self.assertEqual((data, width, frame_err), (0xFF, 8, 0))
            data, width, frame_err, _ = await self._read_entry(ctx, dut)
            self.assertEqual((data, width, frame_err), (346, 9, 0))

        self._run(dut, testbench)

    def test_backpressure_and_observable_capacity(self):
        # While the reader is stopped, completed frames keep filling the FIFO up to its depth,
        # each with its width attached. The next frame that does not fit is dropped with a sticky
        # overflow flag; its bits are never used to complete another frame.
        depth = 4
        dut = AsyncSerialRXFIFO(divisor=5, data_widths=(8, 9), depth=depth)

        async def testbench(ctx):
            values = [(0x15A, 9), (0xA5, 8), (0x100, 9), (0x55, 8)]
            for value, width in values:
                ctx.set(dut.data_bits, width)
                await self._send(ctx, dut, value, width)
            # FIFO is now full; one more frame cannot be delivered.
            self.assertTrue(ctx.get(dut.r_rdy))
            ctx.set(dut.data_bits, 9)
            await self._send(ctx, dut, 0x1FF, 9)
            self.assertTrue(ctx.get(dut.overflow))

            # The four buffered frames come out in order, value and width still together.
            for value, width in values:
                data, got_width, frame_err, _ = await self._read_entry(ctx, dut)
                self.assertEqual(data, value)
                self.assertEqual(got_width, width)
                self.assertFalse(frame_err)
            self.assertFalse(ctx.get(dut.r_rdy))

            # Clearing the sticky flag, then receiving again, works normally.
            ctx.set(dut.overflow_ack, 1)
            await ctx.tick()
            ctx.set(dut.overflow_ack, 0)
            self.assertFalse(ctx.get(dut.overflow))
            ctx.set(dut.data_bits, 8)
            await self._send(ctx, dut, 165, 8)
            data, width, frame_err, _ = await self._read_entry(ctx, dut)
            self.assertEqual((data, width, frame_err), (165, 8, 0))

        self._run(dut, testbench)

    def test_frame_error_is_reported_not_silent(self):
        # A frame whose stop bit is low is delivered with the frame error flag set, so the
        # application always has a clue that the frame was malformed.
        dut = AsyncSerialRXFIFO(divisor=5, data_widths=(8, 9))

        async def testbench(ctx):
            ctx.set(dut.data_bits, 9)
            bits = self._frame(346, 9, "none")
            bits[-1] = 0  # corrupt the stop bit
            for bit in bits:
                ctx.set(dut.i, bit)
                await self._period(ctx, dut)
            ctx.set(dut.i, 1)
            data, width, frame_err, _ = await self._read_entry(ctx, dut)
            self.assertEqual((data, width), (346, 9))
            self.assertTrue(frame_err)

        self._run(dut, testbench)

    def test_unsupported_width_is_flagged(self):
        # Requesting a width that is not among the supported ones clamps to the narrowest width
        # and flags the frame, rather than silently mis-framing the line.
        dut = AsyncSerialRXFIFO(divisor=5, data_widths=(8, 9))

        async def testbench(ctx):
            ctx.set(dut.data_bits, 7)  # not supported
            await self._send(ctx, dut, 0b11010110101, 11)
            await ctx.tick().until(dut.r_rdy)
            self.assertTrue(ctx.get(dut.r_err.frame))
            self.assertEqual(ctx.get(dut.r_data_bits), 8)
            ctx.set(dut.r_en, 1)
            await ctx.tick()
            ctx.set(dut.r_en, 0)

            # A supported width again produces a clean frame.
            ctx.set(dut.data_bits, 9)
            await self._send(ctx, dut, 346, 9)
            data, width, frame_err, _ = await self._read_entry(ctx, dut)
            self.assertEqual((data, width, frame_err), (346, 9, 0))

        self._run(dut, testbench)

    def test_9bit_parity(self):
        dut = AsyncSerialRXFIFO(divisor=5, data_widths=(8, 9), parity="even")

        async def testbench(ctx):
            ctx.set(dut.data_bits, 9)
            await self._send(ctx, dut, 346, 9, parity="even")
            data, width, frame_err, parity_err = await self._read_entry(ctx, dut)
            self.assertEqual((data, width), (346, 9))
            self.assertFalse(frame_err)
            self.assertFalse(parity_err)

            # A corrupted parity bit is reported on the entry itself.
            bits = self._frame(346, 9, "even")
            bits[-2] ^= 1
            for bit in bits:
                ctx.set(dut.i, bit)
                await self._period(ctx, dut)
            await ctx.tick().until(dut.r_rdy)
            self.assertTrue(ctx.get(dut.r_err.parity))
            self.assertFalse(ctx.get(dut.r_err.frame))
            ctx.set(dut.r_en, 1)
            await ctx.tick()
            ctx.set(dut.r_en, 0)

        self._run(dut, testbench)

    def test_result_available_within_two_cycles(self):
        # A completed frame becomes readable no later than two clock cycles after its last
        # (stop) bit period.
        dut = AsyncSerialRXFIFO(divisor=5, data_widths=(8, 9))

        async def testbench(ctx):
            ctx.set(dut.data_bits, 9)
            bits = self._frame(346, 9, "none")
            for bit in bits:
                ctx.set(dut.i, bit)
                await self._period(ctx, dut)
            ctx.set(dut.i, 1)
            # The last wait ended on the cycle the stop bit is sampled (frame completion).
            for cycles in range(2):
                if ctx.get(dut.r_rdy):
                    break
                await ctx.tick()
            self.assertTrue(ctx.get(dut.r_rdy))
            self.assertEqual(ctx.get(dut.r_data), 346)
            self.assertEqual(ctx.get(dut.r_data_bits), 9)

        self._run(dut, testbench)

    def test_idle_does_not_borrow_bits(self):
        # After a frame completes, an idle line never causes bits of a later frame to be folded
        # into the earlier one, regardless of a configuration change during the idle time.
        dut = AsyncSerialRXFIFO(divisor=5, data_widths=(8, 9))

        async def testbench(ctx):
            ctx.set(dut.data_bits, 8)
            await self._send(ctx, dut, 0x5A, 8)
            # Idle for a while and change the configuration while nothing is arriving.
            await self._period(ctx, dut)
            await self._period(ctx, dut)
            ctx.set(dut.data_bits, 9)
            await self._send(ctx, dut, 346, 9)

            self.assertEqual((await self._read_entry(ctx, dut))[:2], (0x5A, 8))
            self.assertEqual((await self._read_entry(ctx, dut))[:2], (346, 9))
            self.assertFalse(ctx.get(dut.r_rdy))

        self._run(dut, testbench)

    def test_pins(self):
        pins = _DummyPins()
        dut = AsyncSerialRXFIFO(divisor=5, data_widths=(8, 9), pins=pins)

        async def testbench(ctx):
            ctx.set(dut.data_bits, 9)
            bits = self._frame(346, 9, "none")
            for bit in bits:
                ctx.set(pins.rx.i, bit)
                await self._period(ctx, dut)
            ctx.set(pins.rx.i, 1)
            await ctx.tick().until(dut.r_rdy)
            self.assertEqual(ctx.get(dut.r_data), 346)
            self.assertEqual(ctx.get(dut.r_data_bits), 9)

        self._run(dut, testbench)
