#
# This file is part of LiteSDCard.
#
# Copyright (c) 2026 Florent Kermarrec <florent@enjoy-digital.fr>
# SPDX-License-Identifier: BSD-2-Clause

from migen import *

# Sparse block store -------------------------------------------------------------------------------

# Word granularity used by the emulator PHY: a 512-bytes block holds 128 x 32-bits words.
_WORDS_PER_BLOCK = 512//4


class SparseBlockStore(Module):
    """Sparse, block-addressed card store with a logical capacity larger than its backing storage.

    A dense store allocates one word of memory for every block of the declared capacity.  A sparse
    test card instead keeps a small number of *physical* blocks, regardless of the capacity it
    reports to the host, and translates the logical block address from the card to a physical slot:

    - A block present in the mapping (``read_mapped``) reads back its stored content; blocks loaded
      from the image are pre-mapped, so an all-zero block that the image does provide is still
      reported as mapped.
    - A block inside the capacity that has never been mapped reads as zeros, like a fresh card, and
      ``read_mapped`` is low: the read data alone does not claim an image source.
    - An address at or beyond the capacity is out of range.  Reads return zeros and writes are
      rejected in the same cycle (``write_rejected``): they neither allocate a slot nor change any
      stored word.

    The first write to an in-range, not-yet-mapped block allocates the next free physical slot and
    the block stays mapped afterwards.  When every physical slot is already used, further writes to
    unmapped blocks are rejected (``write_rejected``) instead of corrupting an existing block.

    The translation is purely combinational on the address the PHY presents, so an already-mapped
    sequential read or write keeps the single-cycle latency of a dense store; only the reported
    mapping/status signals are added.  The block store runs in the ``sd_ll`` clock domain of the
    emulator and is reset-less: its content is the data saved in the build configuration, restored
    as-is after a reset.
    """
    def __init__(self, logical_nblocks, physical_nblocks, init_mapped=None, init_words=None,
                 clock_domain="sys"):
        # Logical (declared) capacity and physical (backing storage) sizes, in blocks.
        if physical_nblocks <= 0:
            raise ValueError("SparseBlockStore physical_nblocks must be positive.")
        if physical_nblocks > logical_nblocks:
            raise ValueError("SparseBlockStore cannot back more blocks than its logical capacity.")
        init_mapped = dict(init_mapped or {})
        if any(not (0 <= addr < logical_nblocks) for addr in init_mapped):
            raise ValueError("SparseBlockStore pre-mapped block outside of the logical capacity.")
        if len(init_mapped) > physical_nblocks:
            raise ValueError("SparseBlockStore more pre-mapped blocks than physical slots.")
        if len(set(init_mapped.values())) != len(init_mapped):
            raise ValueError("SparseBlockStore physical slots must be unique.")
        if any(not (0 <= slot < physical_nblocks) for slot in init_mapped.values()):
            raise ValueError("SparseBlockStore pre-mapped slot outside of the physical storage.")

        self.logical_nblocks  = logical_nblocks
        self.physical_nblocks = physical_nblocks

        block_bits     = bits_for(logical_nblocks - 1)
        word_bits      = bits_for(_WORDS_PER_BLOCK - 1)
        self.block_bits = block_bits

        # PHY-facing ports (same word-level handshake as the dense Memory store). Addresses are one
        # bit wider than the largest legal index so an out-of-range block survives to the range
        # check instead of being truncated into a valid block.
        # Read: address in, one-cycle synchronous data out.
        self.rd_addr       = Signal(block_bits + 1 + word_bits)
        self.rd_data       = Signal(32)
        # Write: address/data/enable, one word per enable pulse.
        self.wr_addr       = Signal(block_bits + 1 + word_bits)
        self.wr_data       = Signal(32)
        self.wr_en         = Signal()

        # Deterministic read/write status for the three address classes.
        self.read_mapped     = Signal() # Logical block has a backing slot (image or written).
        self.read_in_range   = Signal() # Logical block is inside the declared capacity.
        self.write_in_range  = Signal() # Write targets a block inside the declared capacity.
        self.write_mapped    = Signal() # Write targets an already-mapped block.
        self.write_accepted  = Signal() # Write updates a slot (mapped, or a newly allocated one).
        self.write_rejected  = Signal() # Write is out of range or no physical slot is free.

        # Block (high) and word-in-block (low) parts of the addresses. The block index is one bit
        # wider than strictly needed so an out-of-range address is not truncated before the range
        # check; the array lookup uses a separately clamped index.
        rd_block = Signal(block_bits + 1)
        wr_block = Signal(block_bits + 1)
        self.comb += [
            rd_block.eq(self.rd_addr[word_bits:]),
            wr_block.eq(self.wr_addr[word_bits:]),
        ]

        # Backing storage: one dense memory over the physical slots, initialized like a dense store.
        # Provided words cover the pre-mapped slots first; the remaining free slots start at zero.
        depth = physical_nblocks*_WORDS_PER_BLOCK
        init_words = [] if init_words is None else list(init_words)
        if len(init_words) > depth:
            raise ValueError("SparseBlockStore init_words exceed the physical storage.")
        init_words += [0]*(depth - len(init_words))
        self.specials.mem = Memory(32, depth, init=init_words)
        self.specials.rd_port = self.mem.get_port(has_re=False, clock_domain=clock_domain)
        self.specials.wr_port = self.mem.get_port(write_capable=True, clock_domain=clock_domain)

        # Logical-to-physical translation, built as synthesizable lookup arrays.
        # present[block]: the block holds real (image or written) data.
        # slot[block]:    the physical slot it maps to (only valid when present).
        slot_bits     = bits_for(physical_nblocks - 1)
        present = Array(Signal(name=f"present_{i}") for i in range(logical_nblocks))
        slot    = Array(Signal(slot_bits, name=f"slot_{i}") for i in range(logical_nblocks))
        for addr, phys in init_mapped.items():
            present[addr].reset = 1
            slot[addr].reset    = phys

        # Next free physical slot; pre-mapped slots occupy the first len(init_mapped) slots.
        next_free = Signal(bits_for(physical_nblocks), reset=len(init_mapped))

        # Range checks use the full block index (one extra bit, no truncation). The array lookup
        # uses a separately clamped index, which is only ever sampled when the block is in range.
        rd_index = Signal(block_bits)
        wr_index = Signal(block_bits)
        self.comb += [
            rd_index.eq(rd_block[:block_bits]),
            wr_index.eq(wr_block[:block_bits]),
            self.read_in_range.eq(rd_block < logical_nblocks),
            self.write_in_range.eq(wr_block < logical_nblocks),
            self.read_mapped.eq(self.read_in_range & present[rd_index]),
            self.write_mapped.eq(self.write_in_range & present[wr_index]),
        ]

        # Reads: translate to the physical slot, or read slot 0 and override with zeros when absent.
        # The physical address is built at the full memory depth width so the slot bits are not lost.
        phys_bits = bits_for(depth - 1)
        rd_phys = Signal(slot_bits)
        rd_phys_addr = Signal(phys_bits)
        self.comb += [
            rd_phys.eq(slot[rd_index]),
            rd_phys_addr.eq(Cat(self.rd_addr[:word_bits], rd_phys)),
            self.rd_port.adr.eq(rd_phys_addr),
            self.rd_data.eq(Mux(self.read_mapped, self.rd_port.dat_r, 0)),
        ]

        # Writes: out-of-range blocks are refused; in-range unmapped blocks allocate a free slot on
        # their first word, then the rest of the block updates the same slot.
        can_allocate = Signal()
        self.comb += [
            can_allocate.eq(self.write_in_range & ~present[wr_index] &
                            (next_free < physical_nblocks)),
            self.write_accepted.eq(self.wr_en & (self.write_mapped | can_allocate)),
            self.write_rejected.eq(self.wr_en & ~(self.write_mapped | can_allocate)),
        ]

        wr_phys = Signal(slot_bits)
        wr_phys_addr = Signal(phys_bits)
        self.comb += [
            wr_phys.eq(Mux(present[wr_index], slot[wr_index], next_free)),
            wr_phys_addr.eq(Cat(self.wr_addr[:word_bits], wr_phys)),
            self.wr_port.adr.eq(wr_phys_addr),
            self.wr_port.dat_w.eq(self.wr_data),
            self.wr_port.we.eq(self.write_accepted),
        ]

        self.sync += [
            # Allocate the slot on the first accepted write word of a new block.
            If(can_allocate,
                present[wr_index].eq(1),
                slot[wr_index].eq(next_free),
                next_free.eq(next_free + 1),
            ),
        ]
