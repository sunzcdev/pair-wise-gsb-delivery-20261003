#
# This file is part of LitePCIe.
#
# Copyright (c) 2015-2023 Florent Kermarrec <florent@enjoy-digital.fr>
# SPDX-License-Identifier: BSD-2-Clause

from migen import *

from litex.gen import *

from litex.soc.interconnect.csr     import *
from litex.soc.interconnect.csr_bus import SRAM

from litepcie.common import *

# LitePCIeMSI --------------------------------------------------------------------------------------

class LitePCIeMSI(LiteXModule):
    def __init__(self, width=32):
        self.irqs   = Signal(width)
        self.source = stream.Endpoint(msi_layout())

        self.enable = CSRStorage(width, description="""MSI Enable Control.\n
           Write bit(s) to ``1`` to enable corresponding MSI IRQ(s).""")
        self.clear  = CSRStorage(width, description="""MSI Clear Control.\n
           Write bit(s) to ``1`` to clear corresponding MSI IRQ(s).""")
        self.vector = CSRStatus(width,  description="""MSI Vector Status.\n
           Current MSI IRQs vector value.""")

        # # #

        enable = Signal(width)
        clear  = Signal(width)
        vector = Signal(width)

        # Memorize and clear IRQ Vector ------------------------------------------------------------
        self.comb += If(self.clear.wr_stb, clear.eq(self.clear.storage))
        self.comb += enable.eq(self.enable.storage)
        self.comb += self.vector.status.eq(vector)
        self.sync += vector.eq(enable & ((vector & ~clear) | self.irqs))

        # Generate MSI -----------------------------------------------------------------------------
        msi = Signal(width)
        self.comb += self.source.valid.eq(msi != 0)
        self.sync += [
            msi.eq((msi | self.irqs) & enable),
            If(self.source.ready,
                msi.eq(self.irqs & enable)
            )
        ]

# LitePCIeMSIMultiVector ---------------------------------------------------------------------------

class LitePCIeMSIMultiVector(LiteXModule):
  def __init__(self, width=32):
        self.irqs   = Signal(width)
        self.source = stream.Endpoint(msi_layout())

        self.enable = CSRStorage(width, description="""MSI Enable Control.\n
           Write bit(s) to ``1`` to enable corresponding MSI IRQ(s).""")

        # # #

        enable = Signal(width)
        clear  = Signal(width)
        vector = Signal(width)

        # Memorize and clear IRQ Vector ------------------------------------------------------------
        self.comb += enable.eq(self.enable.storage)
        self.sync += vector.eq(enable & ((vector & ~clear) | self.irqs))

        # Generate MSI -----------------------------------------------------------------------------
        for i in reversed(range(width)): # Priority given to lower indexes.
            self.comb += [
                If(vector[i],
                    self.source.valid.eq(1),
                    self.source.dat.eq(i),
                    If(self.source.ready,
                        clear.eq(1 << i)
                    )
                )
            ]

# LitePCIeMSIX -------------------------------------------------------------------------------------

class LitePCIeMSIX(LiteXModule):
    def __init__(self, endpoint, width=32, default_enable=0, csr_ordering="big"):
        assert width <= 64
        assert csr_ordering in ["big", "little"]
        self.irqs           = Signal(width)
        self.enable         = CSRStorage(width, description="""MSI-X Enable Control.\n
           Write bit(s) to ``1`` to enable corresponding MSI-X IRQ(s).""",
           reset = default_enable*(2**width-1))
        if width <= 32:
            self.reserved0 = CSRStorage() # For 64-bit alignment.
        self.pba            = CSRStatus(width, description="""MSI-X PBA Table.""")
        if width <= 32:
            self.reserved1 = CSRStorage() # For 64-bit alignment.

        # Block-reason diagnostics. The PBA only reports that a vector is still pending; these
        # registers explain why its message has not been sent, keeping the two independent blocking
        # reasons (software mask vs address outside the endpoint scope) separately observable. The
        # per-vector bitmaps and the single last-blocked record are fixed-width state bounded by
        # `width`: polling never creates an event queue or grows the resource usage.
        diag_vec_bits = max(1, (width - 1).bit_length())
        self.mask_status = CSRStatus(width, description="""MSI-X Software Mask Status.\n
           Bit ``N`` is ``1`` when vector ``N``'s last scanned table entry has its Vector Control
           Mask bit (word 3, bit 0) set: the host explicitly masked the vector.""")
        self.addr_status = CSRStatus(width, description="""MSI-X Address Scope Status.\n
           Bit ``N`` is ``1`` when vector ``N``'s last scanned table entry has a non-zero Message
           Upper Address that this endpoint request path cannot express (address port narrower than
           64 bits). The vector stays pending instead of writing to the truncated address. Always
           ``0`` on a 64-bit address port, where the wide address is sent.""")
        self.block_last_vector = CSRStatus(diag_vec_bits, description="""MSI-X Last Blocked Vector.\n
           Index of the most recent scanned vector whose message was not issued.""")
        self.block_last_reason = CSRStatus(2, description="""MSI-X Last Block Reason.\n
           Bit 0: the entry is software-masked (Vector Control Mask). Bit 1: its Message Upper
           Address is outside the endpoint address scope. The two bits are independent and can
           both be set.""")
        self.block_last_addr_lo = CSRStatus(32, description="""MSI-X Last Blocked Address Lower.\n
           Lower 32 bits of the address of the most recent blocked entry, latched from the table.""")
        self.block_last_addr_hi = CSRStatus(32, description="""MSI-X Last Blocked Address Upper.\n
           Upper 32 bits of the address of the most recent blocked entry. It is non-zero when a
           32-bit endpoint cannot reach the programmed address.""")

        # MSI-X Table: 4 x 32-bit words per vector (Lower Address, Upper Address, Message Data, Vector
        # Control), masked by default. A 32-bit wide Memory maps word for word on the CSR bus and lets
        # the message generation read every bit column through its own port: with a 128-bit wide entry
        # the Vector Control reserved bits (31:1) were only ever read back by the CSR port, and Vivado
        # 2024.1 turned those dual-port LUTRAM columns into cells it could not place or route (DRC
        # RTSTAT-4/RTSTAT-6, no bitstream).
        self.specials.table = Memory(32, 4*width, init=[0, 0, 0, 0b1]*width)

        # # #

        enable = Signal(width)
        clear  = Signal(width)
        vector = Signal(width)

        # Memorize and clear IRQ Vector ------------------------------------------------------------
        self.comb += enable.eq(self.enable.storage)
        self.sync += vector.eq(enable & ((vector & ~clear) | self.irqs))
        # The host reads the PBA as little-endian QWORDs (bit N = vector N, vectors 0-31 at the lower
        # DWORD): with big CSR ordering, the upper 32-bit word of a 64-bit CSR is at the lower address.
        if (width > 32) and (csr_ordering == "big"):
            self.comb += self.pba.status.eq(Cat(vector[32:], vector[:32]))
        else:
            self.comb += self.pba.status.eq(vector)

        # Generate MSI-X ---------------------------------------------------------------------------
        msix_valid          = Signal()
        msix_num            = Signal(max=width)
        msix_clear          = Signal(width)
        msix_clear_on_ready = Signal(width)
        msix_skip           = Signal(width) # Pending IRQs found masked, skipped until next scan.
        msix_skip_set       = Signal(width)
        msix_pending        = Signal(width)

        # Masked IRQs remain pending (PBA) and are skipped to avoid blocking the other IRQs. Once all
        # pending IRQs have been skipped, re-scan them so IRQs unmasked by software are generated.
        self.comb += msix_pending.eq(vector & ~msix_skip)
        self.sync += [
            If(msix_pending == 0,
                msix_skip.eq(0)
            ).Else(
                msix_skip.eq((msix_skip | msix_skip_set) & vector)
            )
        ]

        for i in reversed(range(width)): # Priority given to lower indexes.
            self.comb += [
                If(msix_pending[i],
                    msix_valid.eq(1),
                    msix_num.eq(i),
                    msix_clear.eq(1 << i),
                )
            ]

        # Send MSI-X as TLP-Write ------------------------------------------------------------------
        self.port       = port       = endpoint.crossbar.get_master_port()
        self.table_port = table_port = self.table.get_port(has_re=True)
        self.specials += table_port

        # Table entry read: the 4 words of the vector are read one after the other.
        msix_vector  = Signal(max=max(width, 2))
        msix_word    = Signal(2)
        msix_adr_lsb = Signal(32) # Lower Address.
        msix_adr_msb = Signal(32) # Upper Address.
        msix_dat     = Signal(32) # Message Data.
        msix_ctrl    = Signal(32) # Vector Control.
        # The two independent reasons that can keep a vector pending, decoded from the latched entry
        # snapshot used for the current send opportunity.
        msix_cfg_mask = Signal()   # Table Vector Control bit 0 (software explicit mask).
        msix_addr_bad = Signal()   # Non-zero Upper Address beyond the endpoint address width.
        msix_reason   = Signal(2)  # Diagnostic encoding: bit 0 = mask, bit 1 = address scope.
        msix_mask     = Signal()   # Effective block: either reason (IRQ kept pending and skipped).
        msix_adr     = Signal(len(port.source.adr))
        self.comb += table_port.adr.eq(Cat(msix_word, msix_vector))
        self.comb += msix_cfg_mask.eq(msix_ctrl[0])
        if len(port.source.adr) >= 64:
            # A wide endpoint expresses the full 64-bit address: concatenate the Upper Address so
            # the Packetizer issues a 4-DW Memory Write when the high word is non-zero.
            self.comb += msix_adr.eq(Cat(msix_adr_lsb, msix_adr_msb))
            self.comb += msix_addr_bad.eq(0)
        else:
            # Upper Address can't be expressed on a 32-bit Endpoint: block the vector with the
            # independent address reason instead of writing to the truncated (wrong) address.
            self.comb += msix_adr.eq(msix_adr_lsb)
            self.comb += msix_addr_bad.eq(msix_adr_msb != 0)
        self.comb += [
            msix_reason.eq(Cat(msix_cfg_mask, msix_addr_bad)),
            msix_mask.eq(msix_cfg_mask | msix_addr_bad),
        ]

        # Diagnostic state: one reason bit per vector, updated only for the vector the FSM has just
        # scanned (the entry snapshot behind a real send opportunity). `diag_mask` resets all-one to
        # match the table's masked-by-default initialization; never a FIFO, so polling is bounded.
        diag_mask        = Signal(width, reset=(2**width - 1))
        diag_addr        = Signal(width)
        diag_onehot      = Signal(width)
        diag_last_vec    = Signal(diag_vec_bits)
        diag_last_reason = Signal(2)
        diag_last_lo     = Signal(32)
        diag_last_hi     = Signal(32)
        self.comb += diag_onehot.eq(Cat(*[msix_vector == i for i in range(width)]))
        # Expose the per-vector bitmaps through the CSRs, with the same big-order QWORD half swap as
        # the PBA so bit N keeps meaning vector N for the host little-endian QWORD reads.
        if (width > 32) and (csr_ordering == "big"):
            self.comb += [
                self.mask_status.status.eq(Cat(diag_mask[32:], diag_mask[:32])),
                self.addr_status.status.eq(Cat(diag_addr[32:], diag_addr[:32])),
            ]
        else:
            self.comb += [
                self.mask_status.status.eq(diag_mask),
                self.addr_status.status.eq(diag_addr),
            ]
        self.comb += [
            self.block_last_vector.status.eq(diag_last_vec),
            self.block_last_reason.status.eq(diag_last_reason),
            self.block_last_addr_lo.status.eq(diag_last_lo),
            self.block_last_addr_hi.status.eq(diag_last_hi),
        ]
        # Read-modify-write of the scanned vector's reason bits (one-hot selected by msix_vector).
        diag_mask_next = (diag_mask & ~diag_onehot) | (diag_onehot & Cat(*[msix_cfg_mask] * width))
        diag_addr_next = (diag_addr & ~diag_onehot) | (diag_onehot & Cat(*[msix_addr_bad] * width))

        # FSM.
        self.fsm = fsm = FSM(reset_state="IDLE")
        fsm.act("IDLE",
            If(msix_valid,
                NextValue(msix_clear_on_ready, msix_clear),
                NextValue(msix_vector, msix_num),
                NextValue(msix_word, 0),
                NextState("READ-TABLE")
            )
        )
        fsm.act("READ-TABLE",
            table_port.re.eq(1),
            NextState("LOAD-TABLE")
        )
        fsm.act("LOAD-TABLE",
            Case(msix_word, {
                0 : NextValue(msix_adr_lsb, table_port.dat_r),
                1 : NextValue(msix_adr_msb, table_port.dat_r),
                2 : NextValue(msix_dat,     table_port.dat_r),
                3 : NextValue(msix_ctrl,    table_port.dat_r),
            }),
            NextValue(msix_word, msix_word + 1),
            If(msix_word == 3,
                NextState("ISSUE-WRITE")
            ).Else(
                NextState("READ-TABLE")
            )
        )
        self.comb += [
            port.source.channel.eq(port.channel),
            port.source.first.eq(1),
            port.source.last.eq(1),
            port.source.adr.eq(msix_adr),
            port.source.req_id.eq(endpoint.phy.id),
            port.source.tag.eq(0),
            port.source.len.eq(1),
            port.source.dat.eq(msix_dat),
        ]
        fsm.act("ISSUE-WRITE",
            port.source.we.eq(1),
            # Update the scanned vector's reason bitmaps from the latched entry snapshot. This is a
            # single registered capture: it adds no FSM state or wait, so consecutive legal events
            # keep their cadence. While the backend stalls on ready=0 the latched entry (and hence
            # the driven address) stays unchanged and the capture is idempotent.
            NextValue(diag_mask, diag_mask_next),
            NextValue(diag_addr, diag_addr_next),
            If(msix_mask,
                # Blocked: Keep IRQ pending and skip it. Record the independent reasons together with
                # the exact vector and full table address this opportunity evaluated, so software can
                # tell a software mask from an unreachable wide address (and both at once).
                msix_skip_set.eq(msix_clear_on_ready),
                NextValue(diag_last_vec,     msix_vector),
                NextValue(diag_last_reason,  msix_reason),
                NextValue(diag_last_lo,      msix_adr_lsb),
                NextValue(diag_last_hi,      msix_adr_msb),
                NextState("IDLE")
            ).Else(
                port.source.valid.eq(1),
                If(port.source.ready,
                    clear.eq(msix_clear_on_ready),
                    NextState("IDLE")
                )
            )
        )
