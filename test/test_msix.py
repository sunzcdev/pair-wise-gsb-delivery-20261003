#
# This file is part of LitePCIe.
#
# Copyright (c) 2026 Enjoy-Digital <enjoy-digital.fr>
# SPDX-License-Identifier: BSD-2-Clause

import unittest
from types import SimpleNamespace

from migen import *

from litex.gen import *
from litex.soc.interconnect import stream

from litepcie.common import request_layout, completion_layout
from litepcie.core.msi import LitePCIeMSIX

# MSI-X Test Bench ---------------------------------------------------------------------------------

class MSIXTB(LiteXModule):
    def __init__(self, address_width, width=2, csr_ordering="big"):
        self.port = port = SimpleNamespace(channel=0,
            source = stream.Endpoint(request_layout(64, address_width=address_width)),
            sink   = stream.Endpoint(completion_layout(64)),
        )
        endpoint = SimpleNamespace(
            phy      = SimpleNamespace(id=0x400),
            crossbar = SimpleNamespace(get_master_port=lambda: port),
        )
        self.msix = msix = LitePCIeMSIX(endpoint, width=width, default_enable=1,
                                        csr_ordering=csr_ordering)

        self.irqs       = Signal(width)
        self.table_adr  = Signal(max=max(width, 2)) # Vector.
        self.table_word = Signal(2) # Word within the entry.
        self.table_we   = Signal()
        self.table_dw   = Signal(32)
        # The backend accepts every request by default; a test can drive ``ready`` low to stall it.
        self.ready      = Signal(reset=1)
        table_wp = msix.table.get_port(write_capable=True)
        self.specials += table_wp
        self.comb += [
            msix.irqs.eq(self.irqs),
            table_wp.adr.eq(Cat(self.table_word, self.table_adr)),
            table_wp.we.eq(self.table_we),
            table_wp.dat_w.eq(self.table_dw),
            port.source.ready.eq(self.ready),
        ]

# Test MSI-X ---------------------------------------------------------------------------------------

def entry(lower=0xfee01000, upper=0, data=0x45, mask=0):
    # Table entry as the host writes it: Lower Address, Upper Address, Data, Control.
    return [lower, upper, data, mask]

class TestMSIX(unittest.TestCase):
    def run_msix(self, address_width, actions):
        dut      = MSIXTB(address_width)
        requests = []
        pba      = []

        @passive
        def monitor():
            while True:
                if (yield dut.port.source.valid):
                    requests.append(((yield dut.port.source.adr), (yield dut.port.source.dat)))
                yield

        def stimulus():
            for action, *args in actions:
                if action == "table":
                    adr, words = args
                    for word, value in enumerate(words):
                        yield dut.table_adr.eq(adr)
                        yield dut.table_word.eq(word)
                        yield dut.table_dw.eq(value)
                        yield dut.table_we.eq(1)
                        yield
                    yield dut.table_we.eq(0)
                elif action == "irq":
                    yield dut.irqs.eq(args[0])
                    yield
                    yield dut.irqs.eq(0)
                elif action == "pba":
                    pba.append((yield dut.msix.pba.status))
                for _ in range(32):
                    yield

        run_simulation(dut, [stimulus(), monitor()])
        return requests, pba

    def run_msix_diag(self, address_width, actions, width=2, csr_ordering="big"):
        """Like run_msix, but a ``("diag",)`` action records the block-reason status."""
        dut      = MSIXTB(address_width, width=width, csr_ordering=csr_ordering)
        requests = []
        diags    = []

        @passive
        def monitor():
            while True:
                if (yield dut.port.source.valid):
                    requests.append(((yield dut.port.source.adr), (yield dut.port.source.dat)))
                yield

        def stimulus():
            for action, *args in actions:
                if action == "table":
                    adr, words = args
                    for word, value in enumerate(words):
                        yield dut.table_adr.eq(adr)
                        yield dut.table_word.eq(word)
                        yield dut.table_dw.eq(value)
                        yield dut.table_we.eq(1)
                        yield
                    yield dut.table_we.eq(0)
                elif action == "irq":
                    yield dut.irqs.eq(args[0])
                    yield
                    yield dut.irqs.eq(0)
                elif action == "diag":
                    diags.append({
                        "pba"        : (yield dut.msix.pba.status),
                        "mask"       : (yield dut.msix.mask_status.status),
                        "addr"       : (yield dut.msix.addr_status.status),
                        "last_vector": (yield dut.msix.block_last_vector.status),
                        "last_reason": (yield dut.msix.block_last_reason.status),
                        "last_lo"    : (yield dut.msix.block_last_addr_lo.status),
                        "last_hi"    : (yield dut.msix.block_last_addr_hi.status),
                    })
                for _ in range(32):
                    yield

        run_simulation(dut, [stimulus(), monitor()])
        return requests, diags

    def run_msix_stall(self, entry_words, stall_cycles=6, rewrite=None):
        """Stall the backend after ISSUE and optionally rewrite the table entry while it waits."""
        dut      = MSIXTB(32, width=2)
        requests = []
        trace    = []

        @passive
        def monitor():
            cycle = 0
            while True:
                valid = yield dut.port.source.valid
                ready = yield dut.ready
                adr   = yield dut.port.source.adr
                if valid:
                    trace.append((cycle, ready, adr))
                    if ready:
                        requests.append((adr, (yield dut.port.source.dat)))
                cycle += 1
                yield

        def stimulus():
            for word, value in enumerate(entry_words):
                yield dut.table_adr.eq(0)
                yield dut.table_word.eq(word)
                yield dut.table_dw.eq(value)
                yield dut.table_we.eq(1)
                yield
            yield dut.table_we.eq(0)
            yield dut.ready.eq(0)
            yield dut.irqs.eq(1)
            yield
            yield dut.irqs.eq(0)
            for _ in range(40):
                if (yield dut.port.source.valid):
                    break
                yield
            if rewrite is not None:
                word, value = rewrite
                yield dut.table_adr.eq(0)
                yield dut.table_word.eq(word)
                yield dut.table_dw.eq(value)
                yield dut.table_we.eq(1)
                yield
                yield dut.table_we.eq(0)
            for _ in range(stall_cycles):
                yield
            yield dut.ready.eq(1)
            for _ in range(20):
                yield

        run_simulation(dut, [stimulus(), monitor()])
        return requests, trace

    def test_msix_32b_address(self):
        for address_width in [32, 64]:
            requests, _ = self.run_msix(address_width, [("table", 0, entry()), ("irq", 0b01)])
            self.assertEqual(requests, [(0xfee01000, 0x45)])

    def test_msix_64b_address(self):
        requests, _ = self.run_msix(64, [("table", 0, entry(upper=0x1)), ("irq", 0b01)])
        self.assertEqual(requests, [(0x1_fee01000, 0x45)])

    def test_msix_64b_address_on_32b_endpoint_is_kept_pending(self):
        requests, pba = self.run_msix(32, [
            ("table", 0, entry(upper=0x1)),
            ("irq",   0b01),
            ("pba",),
            ("table", 0, entry(upper=0x0)),
        ])
        self.assertEqual(pba, [0b01])
        self.assertEqual(requests, [(0xfee01000, 0x45)])

    def test_msix_masked_is_kept_pending_and_generated_on_unmask(self):
        requests, pba = self.run_msix(64, [
            ("table", 0, entry(mask=1)),
            ("irq",   0b01),
            ("pba",),
            ("table", 0, entry(mask=0)),
            ("pba",),
        ])
        self.assertEqual(pba, [0b01, 0b00])
        self.assertEqual(requests, [(0xfee01000, 0x45)])

    def test_msix_masked_does_not_block_other_vectors(self):
        requests, pba = self.run_msix(64, [
            ("table", 0, entry(data=0x10, mask=1)),
            ("table", 1, entry(data=0x11, mask=0)),
            ("irq",   0b11),
            ("pba",),
        ])
        self.assertEqual(pba, [0b01])
        self.assertEqual(requests, [(0xfee01000, 0x11)])

    def test_msix_pba_qword_layout(self):
        # The host reads the PBA as little-endian QWORDs (bit N = vector N): vectors 0-31 must be in
        # the 32-bit CSR word at the PBA offset, i.e. the upper half of the CSR with big ordering.
        for csr_ordering in ["big", "little"]:
            with self.subTest(csr_ordering=csr_ordering):
                endpoint = SimpleNamespace(
                    phy      = SimpleNamespace(id=0x400),
                    crossbar = SimpleNamespace(get_master_port=lambda: SimpleNamespace(channel=0,
                        source = stream.Endpoint(request_layout(64, address_width=64)),
                        sink   = stream.Endpoint(completion_layout(64)),
                    )),
                )
                dut = LitePCIeMSIX(endpoint, width=64, default_enable=1, csr_ordering=csr_ordering)
                pba = []
                def stimulus():
                    yield dut.irqs.eq((1 << 33) | (1 << 0))
                    yield
                    yield dut.irqs.eq(0)
                    yield
                    pba.append((yield dut.pba.status))
                run_simulation(dut, stimulus())
                words = [pba[0] >> 32, pba[0] & 0xffffffff] # Words at PBA offset + 0 / + 4.
                if csr_ordering == "little":
                    words.reverse()
                self.assertEqual(words, [1 << 0, 1 << 1])

    def test_msix_diag_distinguishes_mask_from_unreachable(self):
        cases = [
            ("masked",      entry(upper=0x0, mask=1), 1, 0, 0x0, 0b01),
            ("unreachable", entry(upper=0x1, mask=0), 0, 1, 0x1, 0b10),
        ]
        for name, words, mask_bit, addr_bit, hi, reason in cases:
            with self.subTest(name=name):
                requests, diags = self.run_msix_diag(32, [
                    ("table", 0, words),
                    ("irq",   0b1),
                    ("diag",),
                ])
                self.assertEqual(requests, [])
                diag = diags[-1]
                self.assertEqual(diag["pba"] & 0b1, 0b1)
                self.assertEqual(diag["mask"] & 0b1, mask_bit)
                self.assertEqual(diag["addr"] & 0b1, addr_bit)
                self.assertEqual(diag["last_vector"], 0)
                self.assertEqual(diag["last_reason"], reason)
                self.assertEqual(diag["last_lo"], 0xfee01000)
                self.assertEqual(diag["last_hi"], hi)

    def test_msix_diag_both_reasons_are_independent(self):
        requests, diags = self.run_msix_diag(32, [
            ("table", 0, entry(upper=0x1, mask=1)),
            ("irq",   0b1),
            ("diag",),
        ])
        self.assertEqual(requests, [])
        diag = diags[-1]
        self.assertEqual(diag["mask"] & 0b1, 1)
        self.assertEqual(diag["addr"] & 0b1, 1)
        self.assertEqual(diag["last_reason"], 0b11)
        self.assertEqual((diag["last_lo"], diag["last_hi"]), (0xfee01000, 0x1))

    def test_msix_diag_wide_address_is_delivered_on_64b(self):
        requests, diags = self.run_msix_diag(64, [
            ("table", 0, entry(upper=0x1, mask=0)),
            ("irq",   0b1),
            ("diag",),
        ])
        self.assertEqual(requests, [(0x1_fee01000, 0x45)])
        diag = diags[-1]
        self.assertEqual(diag["pba"], 0)
        self.assertEqual(diag["mask"] & 0b1, 0)
        self.assertEqual(diag["addr"], 0)

    def test_msix_diag_correction_clears_reason_and_sends(self):
        for kind, blocked, corrected in [
            ("address", entry(upper=0x1, mask=0), entry(upper=0x0, mask=0)),
            ("mask",    entry(upper=0x0, mask=1), entry(upper=0x0, mask=0)),
        ]:
            with self.subTest(kind=kind):
                requests, diags = self.run_msix_diag(32, [
                    ("table", 0, blocked),
                    ("irq",   0b1),
                    ("diag",),
                    ("table", 0, corrected),
                    ("diag",),
                ])
                self.assertEqual(requests, [(0xfee01000, 0x45)])
                first, last = diags
                if kind == "address":
                    self.assertEqual((first["addr"] & 1, first["last_reason"]), (1, 0b10))
                else:
                    self.assertEqual((first["mask"] & 1, first["last_reason"]), (1, 0b01))
                self.assertEqual((last["pba"], last["addr"]), (0, 0))
                self.assertEqual(last["mask"] & 1, 0)

    def test_msix_diag_blocked_vector_does_not_block_other(self):
        cases = [
            (32, entry(data=0x10, upper=0x1, mask=0), 0b10),
            (64, entry(data=0x10, upper=0x0, mask=1), 0b01),
        ]
        for address_width, blocked_entry, reason in cases:
            with self.subTest(address_width=address_width):
                requests, diags = self.run_msix_diag(address_width, [
                    ("table", 0, blocked_entry),
                    ("table", 1, entry(data=0x11, mask=0)),
                    ("irq",   0b11),
                    ("diag",),
                ])
                self.assertEqual(requests, [(0xfee01000, 0x11)])
                diag = diags[-1]
                self.assertEqual(diag["pba"] & 0b1, 0b1)
                self.assertEqual(diag["last_vector"], 0)
                self.assertEqual(diag["last_reason"], reason)

    def test_msix_diag_qword_layout_for_64_vectors(self):
        for csr_ordering in ["big", "little"]:
            with self.subTest(csr_ordering=csr_ordering):
                requests, diags = self.run_msix_diag(32, [
                    ("table", 33, entry(upper=0x1, mask=0)),
                    ("irq",   1 << 33),
                    ("diag",),
                ], width=64, csr_ordering=csr_ordering)
                self.assertEqual(requests, [])
                diag = diags[-1]
                self.assertEqual(diag["last_vector"], 33)
                self.assertEqual(diag["last_reason"], 0b10)
                self.assertEqual(diag["last_hi"], 0x1)
                words = [diag["addr"] >> 32, diag["addr"] & 0xffffffff]
                if csr_ordering == "little":
                    words.reverse()
                self.assertEqual(words, [0, 1 << 1])

    def test_msix_diag_late_accept_keeps_latched_address(self):
        requests, trace = self.run_msix_stall(
            entry(lower=0x12345000, upper=0x0, data=0x5a),
            stall_cycles=6, rewrite=(1, 0x1),
        )
        self.assertEqual(requests, [(0x12345000, 0x5a)])
        self.assertTrue(trace)
        self.assertTrue(all(adr == 0x12345000 for _, _, adr in trace), trace)
        self.assertEqual(sum(1 for _, ready, _ in trace if ready), 1)
        self.assertGreaterEqual(len(trace), 5)

    def test_msix_diag_polling_is_stable(self):
        dut      = MSIXTB(32, width=2)
        requests = []
        samples  = []

        @passive
        def monitor():
            while True:
                if (yield dut.port.source.valid):
                    requests.append((yield dut.port.source.adr))
                yield

        def stimulus():
            for word, value in enumerate(entry(upper=0x1)):
                yield dut.table_adr.eq(0)
                yield dut.table_word.eq(word)
                yield dut.table_dw.eq(value)
                yield dut.table_we.eq(1)
                yield
            yield dut.table_we.eq(0)
            yield dut.irqs.eq(1)
            yield
            yield dut.irqs.eq(0)
            for _ in range(60):
                yield
            for _ in range(32):
                samples.append((
                    (yield dut.msix.pba.status),
                    (yield dut.msix.mask_status.status),
                    (yield dut.msix.addr_status.status),
                    (yield dut.msix.block_last_reason.status),
                    (yield dut.msix.block_last_vector.status),
                ))
                yield

        run_simulation(dut, [stimulus(), monitor()])
        self.assertEqual(requests, [])
        self.assertEqual(len(set(samples)), 1)

    def test_msix_diag_capture_visible_within_two_cycles(self):
        dut      = MSIXTB(32, width=2)
        observed = []

        @passive
        def recorder():
            cycle      = 0
            issue_cycle = None
            captured   = False
            while True:
                state  = yield dut.msix.fsm.state
                reason = yield dut.msix.block_last_reason.status
                issue  = dut.msix.fsm.encoding["ISSUE-WRITE"]
                if state == issue and issue_cycle is None:
                    issue_cycle = cycle
                if not captured and reason == 0b10:
                    observed.append((cycle, issue_cycle, cycle - issue_cycle))
                    captured = True
                cycle += 1
                yield

        def stimulus():
            for word, value in enumerate(entry(upper=0x1)):
                yield dut.table_adr.eq(0)
                yield dut.table_word.eq(word)
                yield dut.table_dw.eq(value)
                yield dut.table_we.eq(1)
                yield
            yield dut.table_we.eq(0)
            yield dut.irqs.eq(1)
            yield
            yield dut.irqs.eq(0)
            for _ in range(80):
                yield

        run_simulation(dut, [stimulus(), recorder()])
        self.assertEqual(len(observed), 1)
        _, issue_cycle, delta = observed[0]
        self.assertIsNotNone(issue_cycle)
        self.assertGreaterEqual(delta, 0)
        self.assertLessEqual(delta, 2)

    def test_msix_diag_preserves_legal_event_cadence(self):
        dut        = MSIXTB(64, width=2)
        handshakes = []

        @passive
        def monitor():
            cycle = 0
            while True:
                if (yield dut.port.source.valid) and (yield dut.port.source.ready):
                    handshakes.append((cycle, (yield dut.port.source.dat)))
                cycle += 1
                yield

        def stimulus():
            for vector, data in [(0, 0x40), (1, 0x41)]:
                for word, value in enumerate(entry(data=data)):
                    yield dut.table_adr.eq(vector)
                    yield dut.table_word.eq(word)
                    yield dut.table_dw.eq(value)
                    yield dut.table_we.eq(1)
                    yield
            yield dut.table_we.eq(0)
            yield dut.irqs.eq(0b11)
            yield
            yield dut.irqs.eq(0)
            for _ in range(120):
                yield

        run_simulation(dut, [stimulus(), monitor()])
        self.assertEqual([dat for _, dat in handshakes], [0x40, 0x41])
        self.assertEqual(handshakes[1][0] - handshakes[0][0], 10)

if __name__ == "__main__":
    unittest.main()
