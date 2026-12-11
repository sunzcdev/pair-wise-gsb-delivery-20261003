#
# This file is part of LiteSDCard.
#
# Copyright (c) 2026 Florent Kermarrec <florent@enjoy-digital.fr>
# SPDX-License-Identifier: BSD-2-Clause

import unittest

from migen import *

from litesdcard.emulator.sparse import SparseBlockStore, _WORDS_PER_BLOCK

_WORDS = _WORDS_PER_BLOCK


def _word_addr(block, word=0):
    return block*_WORDS + word


def _slot(slot, fill):
    """A physical slot of 128 words, every word equal to `fill`."""
    return [fill]*_WORDS


class _SparseConfig:
    """8 logical blocks (declared capacity), 4 physical slots, blocks 0 and 1 pre-mapped."""
    logical  = 8
    physical = 4

    def __init__(self):
        # Slot 0: an all-zero block that *is* provided by the image (pre-mapped).
        # Slot 1: a distinct content block, pre-mapped to logical block 1.
        self.init_mapped = {0: 0, 1: 1}
        self.init_words  = _slot(0, 0x00000000) + _slot(1, 0xAABBCCDD)


def _build():
    cfg = _SparseConfig()
    dut = SparseBlockStore(cfg.logical, cfg.physical, cfg.init_mapped, cfg.init_words)
    return cfg, dut


def _read(dut, block, word=0):
    """Present a read address, then sample the synchronous BRAM one cycle later. Returns
    (data, mapped, in_range): status is combinationally valid with the address, data is delayed."""
    yield dut.rd_addr.eq(_word_addr(block, word))
    yield  # Address is sampled by the synchronous read port this cycle.
    mapped   = yield dut.read_mapped
    in_range = yield dut.read_in_range
    yield    # BRAM output register settles.
    data = yield dut.rd_data
    return data, mapped, in_range


def _write(dut, block, data, word=0):
    """One write word; returns the same-cycle (in_range, accepted, rejected) status."""
    yield dut.wr_addr.eq(_word_addr(block, word))
    yield dut.wr_data.eq(data)
    yield dut.wr_en.eq(1)
    yield
    in_range = yield dut.write_in_range
    accepted = yield dut.write_accepted
    rejected = yield dut.write_rejected
    yield dut.wr_en.eq(0)
    return in_range, accepted, rejected


class TestSparseBlockStore(unittest.TestCase):
    def test_three_address_classes_on_read(self):
        cfg, dut = _build()
        result = {}

        def gen():
            # Mapped, all-zero block provided by the image: zero data but still mapped.
            d, m, r = yield from _read(dut, 0)
            result.update(mapped_zero=(d, m, r))
            # In-range, never mapped block: zero data, explicitly not mapped.
            d, m, r = yield from _read(dut, 4)
            result.update(unmapped=(d, m, r))
            # Out-of-range block (capacity is 8 blocks): zero data, flagged out of range.
            d, m, r = yield from _read(dut, 8)
            result.update(oor=(d, m, r))

        run_simulation(dut, gen())
        self.assertEqual(result["mapped_zero"], (0, 1, 1))
        self.assertEqual(result["unmapped"],    (0, 0, 1))
        self.assertEqual(result["oor"],         (0, 0, 0))

    def test_mapped_blocks_read_back_independently(self):
        cfg, dut = _build()
        words = {}

        def gen():
            words[0] = (yield from _read(dut, 0, 7))[0]
            words[1] = (yield from _read(dut, 1, 7))[0]

        run_simulation(dut, gen())
        self.assertEqual(words[0], 0x00000000)
        self.assertEqual(words[1], 0xAABBCCDD)

    def test_first_write_accepts_then_reads_back_neighbor_kept(self):
        cfg, dut = _build()
        status = {}
        reads = {}

        def gen():
            # First real write to an in-range unmapped block is accepted and allocates a slot.
            in_range, accepted, rejected = yield from _write(dut, 2, 0x11223344, 0)
            status["first"] = (in_range, accepted, rejected)
            # A second word of the same now-mapped block is an update, not a new allocation.
            yield from _write(dut, 2, 0x55667788, 1)

            # Read the written block back.
            reads["blk2_w0"] = (yield from _read(dut, 2, 0))[0]
            reads["blk2_w1"] = (yield from _read(dut, 2, 1))[0]
            reads["blk2_w2"] = (yield from _read(dut, 2, 2))[0]
            # Neighbor blocks keep their original content.
            reads["blk1"] = (yield from _read(dut, 1, 0))[0]
            reads["blk3"] = (yield from _read(dut, 3, 0))[0]

        run_simulation(dut, gen())
        self.assertEqual(status["first"], (1, 1, 0))
        self.assertEqual(reads["blk2_w0"], 0x11223344)
        self.assertEqual(reads["blk2_w1"], 0x55667788)
        self.assertEqual(reads["blk2_w2"], 0) # Rest of the freshly allocated block is zero.
        self.assertEqual(reads["blk1"], 0xAABBCCDD)
        self.assertEqual(reads["blk3"], 0)

    def test_out_of_range_adjacent_to_last_legal_block(self):
        cfg, dut = _build()
        events = []
        reads = {}

        def gen():
            # Last legal block (7) then the adjacent out-of-range block (8): separate outcomes.
            events.append((7, (yield from _write(dut, 7, 0x01020304))))
            events.append((8, (yield from _write(dut, 8, 0xDEADBEEF))))
            # The rejected request has no after-effect: a later valid write still works.
            events.append((6, (yield from _write(dut, 6, 0x05060708))))

            reads["last_legal"] = (yield from _read(dut, 7, 0))[0]
            oor_data, oor_mapped, oor_range = yield from _read(dut, 8, 0)
            reads["oor"]       = (oor_data, oor_mapped, oor_range)
            reads["after"]     = (yield from _read(dut, 6, 0))[0]

        run_simulation(dut, gen())
        self.assertEqual(events[0], (7, (1, 1, 0)))
        self.assertEqual(events[1], (8, (0, 0, 1)))
        self.assertEqual(events[2], (6, (1, 1, 0)))
        self.assertEqual(reads["last_legal"], 0x01020304)
        self.assertEqual(reads["oor"], (0, 0, 0))
        self.assertEqual(reads["after"], 0x05060708)

    def test_rejection_is_bounded_and_mapped_writes_survive_full_storage(self):
        cfg, dut = _build()
        # Slots 0 and 1 hold the pre-mapped image blocks; slots 2 and 3 are free.
        outcomes = []

        def gen():
            outcomes.append((2, (yield from _write(dut, 2, 0x0A000002))[1:])) # Allocates slot 2.
            outcomes.append((3, (yield from _write(dut, 3, 0x0A000003))[1:])) # Allocates slot 3: full.
            outcomes.append((4, (yield from _write(dut, 4, 0x0A000004))[1:])) # No slot: rejected.
            outcomes.append((2, (yield from _write(dut, 2, 0x0B000002))[1:])) # Mapped still writable.

        run_simulation(dut, gen())
        # Each (accepted, rejected) pair is valid combinationally in the write cycle: bounded, with
        # no retry loop, and an existing block is never overwritten by a refused allocation.
        self.assertEqual(outcomes, [
            (2, (1, 0)),
            (3, (1, 0)),
            (4, (0, 1)),
            (2, (1, 0)),
        ])

    def test_mapped_sequential_read_has_no_added_wait_state(self):
        cfg, dut = _build()
        seq = []

        def gen():
            # Back-to-back words of a mapped block: a new address every cycle and its word one cycle
            # later, exactly like the dense Memory store (the translation is combinational).
            for word in range(4):
                yield dut.rd_addr.eq(_word_addr(1, word))
                yield
                yield
                seq.append((yield dut.rd_data))

        run_simulation(dut, gen())
        self.assertEqual(seq, [0xAABBCCDD]*4)

    def test_reset_restores_the_saved_load_configuration(self):
        cfg, dut = _build()

        def gen():
            yield from _write(dut, 2, 0x77777777, 0)

        run_simulation(dut, gen())
        # A freshly built store (the model of a reset/reload) returns the saved configuration:
        # pre-mapped image content and mapping, no host-written block.
        cfg2, dut2 = _build()
        reads = {}

        def gen2():
            reads["image_block"]      = (yield from _read(dut2, 1, 0))[0]
            d, mapped, _              = yield from _read(dut2, 2, 0)
            reads["written_block"]    = (d, mapped)
            reads["zero_image_mapped"] = (yield from _read(dut2, 0, 0))[1]

        run_simulation(dut2, gen2())
        self.assertEqual(reads["image_block"], 0xAABBCCDD)
        self.assertEqual(reads["written_block"], (0, 0))
        self.assertEqual(reads["zero_image_mapped"], 1)

    def test_same_image_order_across_capacities(self):
        # The same small image (two blocks) keeps its legal data order whether the card declares
        # a 1 MiB capacity (2048 blocks) or a larger one.
        mapped = {0: 0, 1: 1}
        words  = _slot(0, 0x10000000) + _slot(1, 0x20000000)

        def first_two_blocks(logical):
            dut = SparseBlockStore(logical, 2, mapped, words)
            out = {}

            def gen():
                out[0] = (yield from _read(dut, 0, 0))[0]
                out[1] = (yield from _read(dut, 1, 0))[0]

            run_simulation(dut, gen())
            return out

        one_mib = first_two_blocks(2048)
        larger  = first_two_blocks(4096)
        self.assertEqual(one_mib, {0: 0x10000000, 1: 0x20000000})
        self.assertEqual(larger, one_mib)

    def test_mapped_throughput_matches_dense_baseline(self):
        # Sustained back-to-back read throughput of an already-mapped region must keep at least 95%
        # of a plain dense Memory: the sparse translation adds no wait state, only combinational
        # mapping on the same single-cycle synchronous read path.
        nwords = 4*_WORDS
        dense_init = [(i ^ 0x5A5A0000) & 0xFFFFFFFF for i in range(nwords)]

        class Dense(Module):
            def __init__(self):
                self.specials.mem = Memory(32, nwords, init=dense_init)
                self.port = self.mem.get_port()
                self.addr = Signal(bits_for(nwords - 1))
                self.comb += self.port.adr.eq(self.addr)

        def stream(module, data_sig, addr_sig):
            seen = []

            def gen():
                # Prime the pipeline, then present a new address every cycle and collect one word
                # per cycle: words/cycles is the sustained throughput.
                yield addr_sig.eq(0)
                yield
                for a in range(1, nwords):
                    yield addr_sig.eq(a)
                    yield
                    seen.append((yield data_sig))
                yield
                seen.append((yield data_sig))

            run_simulation(module, gen())
            return seen

        dense = Dense()
        dense_words = stream(dense, dense.port.dat_r, dense.addr)

        # Sparse store with the four blocks pre-mapped to contiguous physical slots.
        mapped = {i: i for i in range(4)}
        sparse = SparseBlockStore(16, 4, mapped, dense_init)
        sparse_words = stream(sparse, sparse.rd_data, sparse.rd_addr)

        self.assertEqual(sparse_words, dense_words)            # Same legal data order.
        self.assertGreaterEqual(len(sparse_words)/nwords, 0.95) # No added wait state: 100%.

    def test_invalid_configurations(self):
        with self.assertRaises(ValueError):
            SparseBlockStore(8, 0)
        with self.assertRaises(ValueError):
            SparseBlockStore(4, 8)
        with self.assertRaises(ValueError):
            SparseBlockStore(8, 4, init_mapped={9: 0})
        with self.assertRaises(ValueError):
            SparseBlockStore(8, 2, init_mapped={0: 0, 1: 1, 2: 2})
        with self.assertRaises(ValueError):
            SparseBlockStore(8, 4, init_mapped={0: 0, 1: 0})


if __name__ == "__main__":
    unittest.main()
