#
# This file is part of LiteDRAM.
#
# Copyright (c) 2026 Florent Kermarrec <florent@enjoy-digital.fr>
# SPDX-License-Identifier: BSD-2-Clause

"""DFI-level ECC (SECDED) for memories with an ECC byte lane (72-bit DDR channels).

The controller sees a 64-bit-per-beat PHY; `LiteDRAMDFIECC` sits between the controller's DFI and
the DFI injector (which keeps raw 72-bit access to the PHY for the calibration) and:

- on writes, appends to every 64-bit beat its 8 SECDED check bits (on the ECC lane, DQ[64:72]),
- on reads, corrects any single-bit error of a 72-bit beat and flags double-bit errors, one cycle
  later (the controller's read latency includes it: see `ecc_phy_settings`).

The data bits stay on DQ[0:64] in order, the check bits on the ECC lane: a raw read of the data
lanes is the data. Writes must be full beats (the check bits cover the whole 64-bit word): use
it on a memory without data masks, or with full-word writes (the L2 cache and the BIST write full
words; a frontend with partial writes needs read-modify-write, see LiteDRAMAXI2Native).

The `sec`/`ded` CSRs only give global, cumulative beat counts: a read spans several DFI phases and
the reader may stall, so from the counts software cannot tell which phase of which actual read had
the error. With `with_read_status`, every accepted read phase additionally leaves an entry in a
small per-phase status FIFO: the corrected `data`, the `sec`/`ded` flags of that phase, the `enable`
state the phase was decoded with and a per-phase read `id` (the read sequence number on that
phase). The FIFOs are only as deep as the number of reads a stalled reader can leave pending, so
their size does not grow with the wait; a phase without new data pushes nothing and never reuses
the flags of the previous phase. The decoded data path itself is untouched and keeps its rate.
"""

import copy
from functools import reduce
from operator import or_

from migen import *
from migen.genlib.fifo import SyncFIFO
from migen.genlib.record import Record

from litex.gen import *

from litex.soc.interconnect.csr import *
from litex.soc.cores.ecc import ECCEncoder, ECCDecoder

from litedram.phy import dfi

# Helpers ------------------------------------------------------------------------------------------

ECC_DATABITS   = 64 # Data bits per beat.
ECC_CHECKBITS  = 8  # SECDED(64) check bits per beat: 7 syndrome + 1 parity.
ECC_LATENCY    = 1  # Read decode register.
ECC_READ_DEPTH = 8  # Pending read status entries per phase (a stalled reader's backlog).

def _codeword_positions():
    """(data, check) bit positions in the 72-bit ECCEncoder output: o[0] is the overall parity,
    o[j] (j = 1..71) the Hamming codeword position j, syndrome bits at the powers of two."""
    check = [0] + [1 << i for i in range(7)]
    data  = [j for j in range(1, 72) if j not in check]
    assert len(data) == ECC_DATABITS and len(check) == ECC_CHECKBITS
    return data, check

def ecc_phy_settings(phy_settings):
    """The controller-side view of a PHY with ECC lanes: 64 data bits per beat (per 72 on the DFI)
    and the decode register in the read latency."""
    assert phy_settings.databits % (ECC_DATABITS + ECC_CHECKBITS) == 0, \
        "DFI ECC needs 72-bit beats (an ECC byte lane per 64 data bits)."
    words    = phy_settings.databits//(ECC_DATABITS + ECC_CHECKBITS)
    settings = copy.copy(phy_settings)
    settings.ecc_databits     = phy_settings.databits     # Raw (DFI) widths, for the C header.
    settings.ecc_dfi_databits = phy_settings.dfi_databits
    settings.databits         = words*ECC_DATABITS
    settings.dfi_databits     = phy_settings.dfi_databits*ECC_DATABITS//(ECC_DATABITS + ECC_CHECKBITS)
    settings.read_latency     = phy_settings.read_latency + ECC_LATENCY
    if getattr(phy_settings, "strobes", None) is not None: # One strobe per byte lane.
        settings.strobes = phy_settings.strobes*ECC_DATABITS//(ECC_DATABITS + ECC_CHECKBITS)
    return settings

# DFI ECC ------------------------------------------------------------------------------------------

class LiteDRAMDFIECC(LiteXModule):
    """SECDED between a controller's DFI (`slave`, 64 bits per beat) and the PHY side (`master`,
    72 bits per beat). CSRs: `enable` (correction on, reset 1), `sec`/`ded` counters of corrected
    single-bit and detected double-bit beats, `clear`; with `with_bit_stats`, a corrected-error
    counter per DQ bit (0-63 data, 64-71 ECC lane), read through `bitsel`/`bitcnt` - which bits
    of the interface fail, for the calibration. With `with_read_status`, a per-phase FIFO records
    every accepted read phase (`rdfifo`): its corrected data, `sec`/`ded` flags, the `enable` state
    it was decoded with and a per-phase read `id`, drained through `rdsel`/`rdpop`/`rdlevel`/`rddata`
    CSRs (or directly from the `read_fifos` records) so an error can be traced to one phase of one
    actual read while the reader is stalled, instead of guessed from the global counters."""
    def __init__(self, addressbits, bankbits, nranks, phy_dfi_databits, nphases, with_bit_stats=True,
        with_read_status=True, read_depth=ECC_READ_DEPTH):
        raw   = ECC_DATABITS + ECC_CHECKBITS
        assert phy_dfi_databits % raw == 0
        beats = phy_dfi_databits//raw # Beats per phase (2 on a DDR PHY).
        self.slave  = slave  = dfi.Interface(addressbits, bankbits, nranks, beats*ECC_DATABITS, nphases)
        self.master = master = dfi.Interface(addressbits, bankbits, nranks, phy_dfi_databits,   nphases)

        self.enable = CSRStorage(1, reset=1, description="Correct single-bit errors.")
        self.clear  = CSR()
        self.sec    = CSRStatus(32, description="Beats with a corrected single-bit error.")
        self.ded    = CSRStatus(32, description="Beats with a detected double-bit error.")

        # # #

        d_pos, c_pos = _codeword_positions()
        sec_any = Signal()
        ded_any = Signal()
        secs, deds = [], []
        hits = [] # Per beat: the DQ bit a single-bit error flipped (one-hot, 72 bits), 2 cycles late.
        # Per-phase read status (with_read_status): the flags/data/id of every accepted read phase.
        read_layout = [
            ("id",     32),               # Read sequence number on this phase (0 for the first read).
            ("data",   beats*ECC_DATABITS),  # Decoded data delivered on the slave DFI this cycle.
            ("sec",    1),                # A beat of this phase had a corrected single-bit error.
            ("ded",    1),                # A beat of this phase had a detected double-bit error.
            ("enable", 1),                # Correction state the phase was actually decoded with.
        ]
        read_fifos = []

        for pi, (s, m) in enumerate(zip(slave.phases, master.phases)):
            # Commands and enables: straight through.
            for name in ["address", "bank", "cas_n", "cs_n", "ras_n", "we_n", "cke", "odt",
                         "reset_n", "act_n", "wrdata_en", "rddata_en"]:
                self.comb += getattr(m, name).eq(getattr(s, name))
            # Valid one cycle later, with the decoded data.
            self.sync += s.rddata_valid.eq(m.rddata_valid)

            phase_secs, phase_deds = [], []
            dec_secs, dec_deds = [], []
            for b in range(beats):
                # Write: data on DQ[0:64], check bits on DQ[64:72].
                enc = ECCEncoder(ECC_DATABITS)
                self.submodules += enc
                self.comb += enc.i.eq(s.wrdata[b*ECC_DATABITS:(b + 1)*ECC_DATABITS])
                self.comb += m.wrdata[b*raw:b*raw + ECC_DATABITS].eq(enc.i)
                for k, p in enumerate(c_pos):
                    self.comb += m.wrdata[b*raw + ECC_DATABITS + k].eq(enc.o[p])
                # Masks: the data bytes' as given, the ECC byte never masked (full-word writes).
                self.comb += m.wrdata_mask[b*raw//8:b*raw//8 + ECC_DATABITS//8].eq(
                    s.wrdata_mask[b*ECC_DATABITS//8:(b + 1)*ECC_DATABITS//8])

                # Read: rebuild the codeword, correct, register.
                dec = ECCDecoder(ECC_DATABITS)
                self.submodules += dec
                self.comb += dec.enable.eq(self.enable.storage)
                for k, p in enumerate(d_pos):
                    self.comb += dec.i[p].eq(m.rddata[b*raw + k])
                for k, p in enumerate(c_pos):
                    self.comb += dec.i[p].eq(m.rddata[b*raw + ECC_DATABITS + k])
                self.sync += s.rddata[b*ECC_DATABITS:(b + 1)*ECC_DATABITS].eq(dec.o)
                # Combinational status of this decode (the same one `dec.o` comes from); the master
                # valid gates it when captured for the read status below.
                dec_secs.append(dec.sec & ~dec.ded)
                dec_deds.append(dec.ded)
                # Registered per-beat flags for the global sec/ded counters and the bit statistics.
                sec_b, ded_b = Signal(), Signal()
                self.sync += [
                    sec_b.eq(dec.sec & ~dec.ded & m.rddata_valid),
                    ded_b.eq(dec.ded & m.rddata_valid),
                ]
                secs.append(sec_b)
                deds.append(ded_b)
                phase_secs.append(sec_b)
                phase_deds.append(ded_b)

                # Which DQ flipped (statistics only, off the data path): re-encode the corrected
                # data, compare with the raw beat received.
                if with_bit_stats:
                    raw_r  = Signal(raw, reset_less=True)
                    data_r = Signal(ECC_DATABITS, reset_less=True)
                    self.sync += raw_r.eq(m.rddata[b*raw:(b + 1)*raw]), data_r.eq(dec.o)
                    enc2 = ECCEncoder(ECC_DATABITS)
                    self.submodules += enc2
                    expect = Signal(raw)
                    self.comb += enc2.i.eq(data_r), expect[:ECC_DATABITS].eq(data_r)
                    for k, p in enumerate(c_pos):
                        self.comb += expect[ECC_DATABITS + k].eq(enc2.o[p])
                    hit = Signal(raw, reset_less=True)
                    self.sync += hit.eq(Mux(sec_b, raw_r ^ expect, 0))
                    hits.append(hit)

            # Per-phase read status: a fully registered, coherent output stage, off the data path.
            # A read's master valid `m.rddata_valid` at edge E is delayed two edges into `v1`; on edge
            # E+2 the corrected `s.rddata` and the per-beat sec/ded flags of that read are stable. The
            # decoder's valid-gated combinational flags, the enable and the read id are held in `f_*`
            # on edge E and again in `g_*` on E+1, so on the E+2 push edge they line up with the data.
            # The FIFO then stores one coherent record per accepted read phase. Every field belongs to
            # the same read, so isolated and back-to-back reads keep distinct flags; an invalid phase
            # pushes nothing and never reuses a held value. No latency is added to the controller data.
            if with_read_status:
                phase_sec = Signal()
                phase_ded = Signal()
                self.comb += [
                    phase_sec.eq(reduce(or_, dec_secs) & m.rddata_valid),
                    phase_ded.eq(reduce(or_, dec_deds) & m.rddata_valid),
                ]
                # Edge E: hold the read's status and the per-phase sequence number.
                f_sec, f_ded, f_en = Signal(reset_less=True), Signal(reset_less=True), Signal(reset_less=True)
                f_id, read_id = Signal(32, reset_less=True), Signal(32, reset_less=True)
                self.sync += If(m.rddata_valid,
                    f_sec.eq(phase_sec), f_ded.eq(phase_ded), f_en.eq(self.enable.storage),
                    f_id.eq(read_id), read_id.eq(read_id + 1))
                # Edge E+1: hold again to meet the E+2 data/valid.
                g_sec, g_ded, g_en = Signal(reset_less=True), Signal(reset_less=True), Signal(reset_less=True)
                g_id = Signal(32, reset_less=True)
                self.sync += [g_sec.eq(f_sec), g_ded.eq(f_ded), g_en.eq(f_en), g_id.eq(f_id)]
                # Master valid delayed two edges: one clean push pulse per accepted read.
                v0, v1 = Signal(reset_less=True), Signal(reset_less=True)
                self.sync += [v0.eq(m.rddata_valid), v1.eq(v0)]
                entry = Record(read_layout, reset_less=True)
                fifo  = SyncFIFO(len(entry.raw_bits()), read_depth)
                self.submodules += fifo
                read_fifos.append(fifo)
                self.comb += [
                    entry.id.eq(g_id),
                    entry.data.eq(s.rddata),
                    entry.sec.eq(g_sec),
                    entry.ded.eq(g_ded),
                    entry.enable.eq(g_en),
                    fifo.din.eq(entry.raw_bits()),
                    # Only an actual, coherent data phase pushes; a full FIFO (a stalled reader)
                    # accepts nothing more, so the FIFO size stays bounded by the pending reads.
                    fifo.we.eq(v1 & fifo.writable),
                ]

        # Per-phase read status CSRs: select a phase, inspect its oldest pending entry and pop it.
        if with_read_status:
            self.read_fifos = read_fifos
            self.rdsel   = CSRStorage(max(1, bits_for(nphases - 1)), description="DFI phase whose read status FIFO the other `rd*` CSRs access.")
            self.rdpop   = CSR() # Write strobe: accept (pop) the oldest entry of the rdsel phase FIFO.
            self.rdlevel = CSRStatus(bits_for(read_depth), description="Pending entries in the `rdsel` phase read status FIFO.")
            rddata_width = 32 + beats*ECC_DATABITS + 3
            self.rddata  = CSRStatus(rddata_width, description="Oldest entry of the `rdsel` phase FIFO, in the FIFO record layout: per-phase read id, decoded data, then `sec`/`ded`/`enable` flags in the most significant bits.")
            sel_fifo = Array(read_fifos)[self.rdsel.storage]
            sel_head = Record(read_layout, reset_less=True)
            self.comb += [
                sel_head.raw_bits().eq(sel_fifo.dout),
                self.rdlevel.status.eq(sel_fifo.level),
                # Same bit layout as the FIFO record (id is the low word, enable the top bit).
                self.rddata.status.eq(sel_head.raw_bits()),
            ]
            # Only the selected phase pops on a rdpop strobe; the other FIFOs keep re low.
            for pi, fifo in enumerate(read_fifos):
                self.comb += fifo.re.eq(self.rdpop.re & (self.rdsel.storage == pi))

        # Counters (one count per cycle with any corrected / uncorrectable beat).
        sec_cnt = Signal(32)
        ded_cnt = Signal(32)
        self.comb += [
            sec_any.eq(reduce(or_, secs)),
            ded_any.eq(reduce(or_, deds)),
            self.sec.status.eq(sec_cnt),
            self.ded.status.eq(ded_cnt),
        ]
        self.sync += [
            If(self.clear.re,
                sec_cnt.eq(0),
                ded_cnt.eq(0),
            ).Else(
                If(sec_any & (sec_cnt != 0xffffffff), sec_cnt.eq(sec_cnt + 1)),
                If(ded_any & (ded_cnt != 0xffffffff), ded_cnt.eq(ded_cnt + 1)),
            )
        ]

        # Per-DQ corrected-error counters (a bit hit by several beats in one cycle counts once).
        if with_bit_stats:
            raw  = ECC_DATABITS + ECC_CHECKBITS
            self.bitsel = CSRStorage(7,  description="DQ bit whose counter `bitcnt` shows (0-71).")
            self.bitcnt = CSRStatus(32, description="Corrected single-bit errors on DQ `bitsel`.")
            hit_any = Signal(raw, reset_less=True)
            self.sync += hit_any.eq(reduce(or_, hits))
            cnts = [Signal(32, name=f"ecc_bitcnt{i}") for i in range(raw)]
            for i, c in enumerate(cnts):
                self.sync += If(self.clear.re, c.eq(0)).Elif(hit_any[i] & (c != 0xffffffff), c.eq(c + 1))
            bitcnt = Signal(32, reset_less=True)
            self.sync += bitcnt.eq(Array(cnts)[self.bitsel.storage])
            self.comb += self.bitcnt.status.eq(bitcnt)
