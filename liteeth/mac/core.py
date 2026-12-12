#
# This file is part of LiteEth.
#
# Copyright (c) 2015-2021 Florent Kermarrec <florent@enjoy-digital.fr>
# Copyright (c) 2015-2017 Sebastien Bourdeauducq <sb@m-labs.hk>
# Copyright (c) 2021 David Sawatzke <d-git@sawatzke.dev>
# Copyright (c) 2017-2018 whitequark <whitequark@whitequark.org>
# Copyright (c) 2023 LumiGuide Fietsdetectie B.V. <goemansrowan@gmail.com>
# SPDX-License-Identifier: BSD-2-Clause

from migen.genlib.cdc import MultiReg, PulseSynchronizer

from litex.gen import *

from litex.soc.interconnect.stream import BufferizeEndpoints, DIR_SINK
from litex.soc.interconnect.packet import PacketFIFO

from liteeth.common import *
from liteeth.fifo import PacketDropFIFO
from liteeth.mac import crc, gap, padding, preamble
from liteeth.mac.common import *

# MAC CDC ------------------------------------------------------------------------------------------

class _LiteEthMACCDCFrameMonitor(LiteXModule):
    """Observe one clock side of a ready/valid frame stream.

    The monitor is deliberately independent from the FIFO storage. It keeps the cumulative
    observations in reset-less registers, so a local reset still aborts the active frame but does
    not erase the fact that earlier frames completed or were cancelled.
    """
    IDLE      = 0
    ACTIVE    = 1
    COMPLETE  = 2
    CANCELLED = 3

    def __init__(self, frame_id_width):
        self.xfer       = Signal()
        self.first      = Signal()
        self.last       = Signal()
        self.frame_id   = Signal(frame_id_width)
        self.reset      = Signal()

        # Current frame state.
        self.frame_active     = Signal(reset_less=True)
        self.frame_start      = Signal()
        self.frame_end        = Signal()
        self.frame_complete   = Signal()
        self.frame_cancel     = Signal()
        self.frame_state      = Signal(2, reset_less=True)
        self.frame_id_latched = Signal(frame_id_width, reset_less=True)
        self.frame_words      = Signal(32, reset_less=True)
        self.frame_word_start = Signal(32, reset_less=True)
        self.frame_word_end   = Signal(32, reset_less=True)

        # Frame identifier supplied to the other side of the CDC.
        self.next_frame_id = Signal(frame_id_width, reset_less=True)
        self.frame_id_out  = Signal(frame_id_width, reset_less=True)

        # Cumulative observations. These survive resets by design.
        self.frame_count      = Signal(32, reset_less=True)
        self.complete_count   = Signal(32, reset_less=True)
        self.cancel_count     = Signal(32, reset_less=True)
        self.word_count       = Signal(32, reset_less=True)
        self.cancelled_words  = Signal(32, reset_less=True)

        # Last completed/cancelled frame. Complete and cancelled results have separate slots, so
        # reading (or missing) one outcome cannot make the other outcome disappear.
        self.complete_frame_id    = Signal(frame_id_width, reset_less=True)
        self.complete_word_start  = Signal(32, reset_less=True)
        self.complete_word_end    = Signal(32, reset_less=True)
        self.cancel_frame_id      = Signal(frame_id_width, reset_less=True)
        self.cancel_word_start    = Signal(32, reset_less=True)
        self.cancel_word_end      = Signal(32, reset_less=True)

        # # #

        self.comb += self.frame_id_out.eq(
            Mux(self.frame_active, self.frame_id_latched, self.next_frame_id))

        start_req = self.xfer & ~self.reset & (~self.frame_active | self.first)
        end_req   = self.xfer & ~self.reset & self.last
        abort_req = self.reset & self.frame_active

        self.sync += [
            self.frame_start.eq(start_req),
            self.frame_end.eq(end_req | abort_req),
            self.frame_complete.eq(end_req),
            self.frame_cancel.eq(abort_req),

            If(abort_req,
                self.cancel_count.eq(self.cancel_count + 1),
                self.cancelled_words.eq(self.cancelled_words + self.frame_words),
                self.cancel_frame_id.eq(self.frame_id_latched),
                self.cancel_word_start.eq(self.frame_word_start),
                self.cancel_word_end.eq(self.word_count),
                self.frame_word_end.eq(self.word_count),
                self.frame_state.eq(self.CANCELLED),
                self.frame_active.eq(0),
                self.frame_words.eq(0),
            ).Else(
                If(start_req,
                    self.frame_count.eq(self.frame_count + 1),
                    self.frame_id_latched.eq(self.frame_id),
                    self.next_frame_id.eq(self.frame_id + 1),
                    self.frame_word_start.eq(self.word_count),
                    self.frame_words.eq(1),
                    self.frame_state.eq(self.ACTIVE),
                    self.frame_active.eq(1),
                ).Elif(self.xfer & ~self.reset & self.frame_active,
                    self.frame_words.eq(self.frame_words + 1),
                ),
                If(self.xfer & ~self.reset,
                    self.word_count.eq(self.word_count + 1),
                ),
                If(end_req,
                    self.complete_count.eq(self.complete_count + 1),
                    self.complete_frame_id.eq(
                        Mux(self.frame_active, self.frame_id_latched, self.frame_id)),
                    self.complete_word_start.eq(
                        Mux(self.frame_active, self.frame_word_start, self.word_count)),
                    self.complete_word_end.eq(self.word_count + 1),
                    self.frame_word_end.eq(self.word_count + 1),
                    self.frame_state.eq(self.COMPLETE),
                    self.frame_active.eq(0),
                    self.frame_words.eq(Mux(start_req, 1, self.frame_words + 1)),
                ),
            ),
        ]


def _gray_encode(value):
    return value ^ (value >> 1)


def _gray_decode(value):
    result = value
    shift  = 1
    while shift < len(value):
        result ^= result >> shift
        shift <<= 1
    return result


class _LiteEthMACCDCResetlessSync(LiteXModule):
    """Gray-coded counter synchronizer whose destination copy survives local resets."""
    def __init__(self, width, stages=2):
        self.i = Signal(width)
        self.o = Signal(width)

        # # #

        regs = [Signal(width, reset_less=True) for _ in range(stages)]
        self.sync += regs[0].eq(self.i)
        for src, dst in zip(regs, regs[1:]):
            self.sync += dst.eq(src)
        self.comb += self.o.eq(regs[-1])


class LiteEthMACCDC(LiteXModule):
    """Stream clock-domain crossing with a reset common to both clock domains.

    sys and the PHY clock domains are reset independently (SoC reboot, PHY init/restart, ex
    1000BASE-X autoneg). A one-sided AsyncFIFO reset desynchronizes its pointers, replaying stale
    words or stalling the datapath, so either reset also resets the other side: the read side reset
    follows the write side one and is released last. Domain resets are expected to last at least a
    few cycles of the other domain.

    Frame observations separate three events: a frame accepted on the sink side, the natural end
    of the frame on the source side, and a reset that aborts an active frame. The first two are
    counted and crossed to both clock domains; aborted tails are counted independently. A frame
    identifier travels with the stream, so acceptance, physical end and a reset-time cancellation
    can be associated with the same frame even when adjacent frames carry identical data.
    """
    def __init__(self, layout, cd_from, cd_to, depth, buffered):
        self.sink       = stream.Endpoint(layout)
        self.source     = stream.Endpoint(layout)
        self.ext_rst_to = Signal() # Write side reset, synchronized to cd_to (resets the read side).

        # # #

        # Common Reset.
        write_ext_rst = Signal() # cd_to reset, synchronized to cd_from.
        write_rst     = Signal() # Write side reset (cd_from).
        self.specials += [
            MultiReg(ResetSignal(cd_to, allow_reset_less=True), write_ext_rst, odomain=cd_from),
            MultiReg(write_rst, self.ext_rst_to, odomain=cd_to),
        ]
        self.comb += write_rst.eq(ResetSignal(cd_from, allow_reset_less=True) | write_ext_rst)

        # Frame tracking. The identifier is only used inside the CDC; it is wide enough to keep
        # every frame that can be in flight at the configured depth distinct.
        frame_id_width = max(1, (depth - 1).bit_length() + 1)
        if isinstance(layout, stream.EndpointDescription):
            payload_layout = list(layout.payload_layout)
            param_layout   = list(layout.param_layout)
        else:
            payload_layout = list(layout)
            param_layout   = []
        internal_description = stream.EndpointDescription(
            payload_layout = payload_layout,
            param_layout   = param_layout + [("_frame_id", frame_id_width)],
        )
        self.frame_id_width = frame_id_width

        self.sink_monitor = sink_monitor = ClockDomainsRenamer(cd_from)(
            _LiteEthMACCDCFrameMonitor(frame_id_width))
        self.source_monitor = source_monitor = ClockDomainsRenamer(cd_to)(
            _LiteEthMACCDCFrameMonitor(frame_id_width))
        self.submodules += sink_monitor, source_monitor

        # AsyncFIFO.
        cdc = stream.AsyncFIFO(internal_description, depth, buffered=buffered)
        cdc = ResetInserter(["write", "read"])(cdc)
        cdc = ClockDomainsRenamer({"write": cd_from, "read": cd_to})(cdc)
        self.submodules += cdc
        self.comb += [
            cdc.reset_write.eq(write_ext_rst),
            cdc.reset_read.eq(self.ext_rst_to),
            self.sink.connect(cdc.sink),
            cdc.sink._frame_id.eq(sink_monitor.frame_id_out),
            cdc.source.connect(self.source, omit={"valid", "_frame_id"}),
            # Mask the read side while either side is in reset.
            self.source.valid.eq(cdc.source.valid & ~self.ext_rst_to & ~ResetSignal(cd_to, allow_reset_less=True)),

            # Sink-side observations.
            sink_monitor.xfer.eq(self.sink.valid & self.sink.ready),
            sink_monitor.first.eq(self.sink.first),
            sink_monitor.last.eq(self.sink.last),
            sink_monitor.frame_id.eq(sink_monitor.frame_id_out),
            sink_monitor.reset.eq(write_rst),

            # Source-side observations.
            source_monitor.xfer.eq(self.source.valid & self.source.ready),
            source_monitor.first.eq(cdc.source.first),
            source_monitor.last.eq(cdc.source.last),
            source_monitor.frame_id.eq(cdc.source._frame_id),
            source_monitor.reset.eq(self.ext_rst_to | ResetSignal(cd_to, allow_reset_less=True)),
        ]

        # Expose the sink/source observations under stable names. Signals without a side prefix
        # are the same-frame observations on the source (line) side and its synchronized view of
        # sink acceptance.
        for prefix, monitor in (("sink", sink_monitor), ("source", source_monitor)):
            for name in (
                "frame_active", "frame_start", "frame_end", "frame_complete", "frame_cancel",
                "frame_state", "frame_id_latched", "frame_words", "frame_word_start",
                "frame_word_end", "frame_count", "complete_count", "cancel_count", "word_count",
                "cancelled_words", "complete_frame_id", "complete_word_start", "complete_word_end",
                "cancel_frame_id", "cancel_word_start", "cancel_word_end",
            ):
                setattr(self, f"{prefix}_{name}", getattr(monitor, name))

        # Cross the acceptance and physical-end counts with Gray coding. Both sides can therefore
        # read how many frames the other side accepted/completed without consuming a stream slot.
        sink_accept_gray    = Signal(32)
        sink_complete_gray  = Signal(32)
        source_end_gray     = Signal(32)
        source_cancel_gray  = Signal(32)
        self.comb += [
            sink_accept_gray.eq(_gray_encode(sink_monitor.frame_count)),
            sink_complete_gray.eq(_gray_encode(sink_monitor.complete_count)),
            source_end_gray.eq(_gray_encode(source_monitor.complete_count)),
            source_cancel_gray.eq(_gray_encode(source_monitor.cancel_count)),
        ]
        source_accept_sync   = _LiteEthMACCDCResetlessSync(32)
        source_complete_sync = _LiteEthMACCDCResetlessSync(32)
        sink_end_sync        = _LiteEthMACCDCResetlessSync(32)
        sink_cancel_sync     = _LiteEthMACCDCResetlessSync(32)
        self.submodules += [
            ClockDomainsRenamer(cd_to)(source_accept_sync),
            ClockDomainsRenamer(cd_to)(source_complete_sync),
            ClockDomainsRenamer(cd_from)(sink_end_sync),
            ClockDomainsRenamer(cd_from)(sink_cancel_sync),
        ]
        self.comb += [
            source_accept_sync.i.eq(sink_accept_gray),
            source_complete_sync.i.eq(sink_complete_gray),
            sink_end_sync.i.eq(source_end_gray),
            sink_cancel_sync.i.eq(source_cancel_gray),
        ]
        source_accept_count   = Signal(32)
        source_complete_count = Signal(32)
        sink_end_count        = Signal(32)
        sink_cancel_count     = Signal(32)
        self.comb += [
            source_accept_count.eq(_gray_decode(source_accept_sync.o)),
            source_complete_count.eq(_gray_decode(source_complete_sync.o)),
            sink_end_count.eq(_gray_decode(sink_end_sync.o)),
            sink_cancel_count.eq(_gray_decode(sink_cancel_sync.o)),
        ]

        self.sink_accepted_count   = sink_monitor.frame_count
        self.sink_completed_count  = sink_monitor.complete_count
        self.sink_ended_count      = sink_end_count
        self.sink_cancelled_count  = sink_monitor.cancel_count
        self.source_accepted_count = source_accept_count
        self.source_completed_count = source_monitor.complete_count
        self.source_ended_count    = source_monitor.complete_count
        self.source_cancelled_count = source_monitor.cancel_count
        self.sink_remote_cancelled_count   = sink_cancel_count
        self.source_remote_accepted_count  = source_accept_count
        self.source_remote_completed_count = source_complete_count
        self.sink_in_flight        = Signal(32)
        self.source_in_flight      = Signal(32)
        self.comb += [
            self.sink_in_flight.eq(Mux(sink_monitor.frame_count >= sink_end_count,
                sink_monitor.frame_count - sink_end_count, 0)),
            self.source_in_flight.eq(Mux(source_accept_count >= source_monitor.complete_count,
                source_accept_count - source_monitor.complete_count, 0)),
        ]

        # Compact aliases for users that care about the line-side frame outcome.
        self.frame_accept_count    = source_accept_count
        self.frame_complete_count  = source_monitor.complete_count
        self.frame_cancel_count    = source_monitor.cancel_count
        self.frame_in_flight       = self.source_in_flight

# MAC Core -----------------------------------------------------------------------------------------

class LiteEthMACCore(LiteXModule):
    """
    LiteEth MAC TX/RX datapath core.

    The core builds the TX/RX pipelines around optional CDC, data-width conversion,
    padding, CRC/preamble and inter-frame gap stages.

    Parameters:
    - phy                   : PHY instance connected to the MAC.
    - dw                    : MAC-side data width.
    - with_sys_datapath     : Run formatting/checking stages in sys when enabled.
    - with_preamble_crc     : Enable preamble/CRC insertion and checking.
    - with_padding          : Enable minimum-frame padding insertion and checking.
    - tx_cdc_depth          : TX CDC FIFO depth.
    - tx_cdc_buffered       : Use a buffered TX CDC FIFO.
    - rx_cdc_depth          : RX CDC FIFO depth.
    - rx_cdc_buffered       : Use a buffered RX CDC FIFO.
    - eth_mtu               : Maximum Ethernet frame size used by padding checks.
    - with_store_and_forward: Store-and-forward packet FIFOs at the PHY: True, False or "auto".
    - sys_clk_freq          : System clock frequency, used by "auto" store-and-forward (defaults to the
                              SoC one when available).
    """
    def __init__(self, phy, dw,
        with_sys_datapath      = False,
        with_preamble_crc      = True,
        with_padding           = True,
        tx_cdc_depth           = 32,
        tx_cdc_buffered        = False,
        rx_cdc_depth           = 32,
        rx_cdc_buffered        = False,
        eth_mtu                = eth_mtu_default,
        with_store_and_forward = "auto",
        sys_clk_freq           = None,
        ):

        # Endpoints.
        # ----------
        # TX/RX stream endpoints exposed to the MAC crossbar or Wishbone interface.
        self.sink   = stream.Endpoint(eth_phy_description(dw))
        self.source = stream.Endpoint(eth_phy_description(dw))

        # Parameters.
        # -----------
        # Local data widths used to select CDC/converter ordering.
        core_dw = dw
        phy_dw  = phy.dw

        # Clock domain selections based on datapath configuration.
        if with_sys_datapath:
            cd_tx       = "sys"
            cd_rx       = "sys"
            datapath_dw = core_dw
        else:
            cd_tx       = "eth_tx"
            cd_rx       = "eth_rx"
            datapath_dw = phy_dw

        # Override preamble/CRC and padding if specified by PHY.
        if hasattr(phy, "with_preamble_crc"):
            with_preamble_crc = phy.with_preamble_crc
        if hasattr(phy, "with_padding"):
            with_padding = phy.with_padding

        # Store-and-forward packet FIFOs at the PHY interface. "auto" is a link-rate heuristic;
        # a PHY that cannot pause mid-frame requires buffering or an uninterrupted upstream stream.
        # See doc/packet_contracts.md for pipeline ownership and the maximum-frame contract.
        assert with_store_and_forward in [True, False, "auto"]
        if with_store_and_forward == "auto":
            if sys_clk_freq is None:
                sys_clk_freq = getattr(LiteXContext.top, "sys_clk_freq", None)
            with_store_and_forward = getattr(phy, "with_store_and_forward",
                eth_needs_store_and_forward(phy, dw=dw, sys_clk_freq=sys_clk_freq))
        self.with_store_and_forward = with_store_and_forward

        # CSRs.
        # -----
        # Expose the optional preamble/CRC feature state to software.
        if with_preamble_crc:
            self.preamble_crc = CSRStatus(reset=1, description="Preamble/CRC support enabled.")

        # TX Data-Path (Core --> PHY).
        # ------------------------------------------------------------------------------------------
        class TXDatapath(LiteXModule):
            """TX pipeline from the MAC core interface to the PHY."""
            def __init__(self):
                # Pipeline stages are appended in packet-processing order.
                self.pipeline = []
                # sys reset, synchronized to eth_tx by the CDC.
                self.cdc_rst  = Signal()

            def to_cd(self, module, cd):
                """Move a stage to its clock domain; eth_tx stages are also reset with sys, so no
                partial frame is left behind (ex in the packet FIFO) on a SoC reset."""
                if cd == "eth_tx":
                    module = ResetInserter()(module)
                    self.comb += module.reset.eq(self.cdc_rst)
                return ClockDomainsRenamer(cd)(module)

            def add_cdc(self, dw):
                """Add a sys -> eth_tx clock-domain crossing stage."""
                tx_cdc = LiteEthMACCDC(eth_phy_description(dw),
                    cd_from  = "sys",
                    cd_to    = "eth_tx",
                    depth    = tx_cdc_depth,
                    buffered = tx_cdc_buffered,
                )
                self.comb += self.cdc_rst.eq(tx_cdc.ext_rst_to)
                self.submodules += tx_cdc
                self.pipeline.append(tx_cdc)

            def add_converter(self, cd):
                """Add a stride converter in the selected clock domain."""
                tx_converter = stream.StrideConverter(
                    description_from = eth_phy_description(core_dw),
                    description_to   = eth_phy_description(phy_dw))
                tx_converter = self.to_cd(tx_converter, cd)
                self.submodules += tx_converter
                self.pipeline.append(tx_converter)

            def add_padding(self):
                """Add minimum-frame padding insertion."""
                tx_padding = padding.LiteEthMACPaddingInserter(datapath_dw, (eth_min_frame_length - eth_fcs_length))
                tx_padding = self.to_cd(tx_padding, cd_tx)
                self.submodules += tx_padding
                self.pipeline.append(tx_padding)

            def add_crc(self):
                """Add FCS insertion."""
                tx_crc = crc.LiteEthMACCRC32Inserter(eth_phy_description(datapath_dw))
                tx_crc = BufferizeEndpoints({"sink": DIR_SINK})(tx_crc) # FIXME: Still required?
                tx_crc = self.to_cd(tx_crc, cd_tx)
                self.submodules += tx_crc
                self.pipeline.append(tx_crc)

            def add_preamble(self):
                """Add Ethernet preamble insertion."""
                tx_preamble = preamble.LiteEthMACPreambleInserter(datapath_dw)
                tx_preamble = self.to_cd(tx_preamble, cd_tx)
                self.submodules += tx_preamble
                self.pipeline.append(tx_preamble)

            def add_gap(self):
                """Add inter-frame gap insertion in the PHY TX domain."""
                tx_gap = gap.LiteEthMACGap(phy_dw, cycles=getattr(phy, "tx_gap_cycles", None))
                tx_gap = self.to_cd(tx_gap, "eth_tx")
                self.submodules += tx_gap
                self.pipeline.append(tx_gap)

            def add_packet_fifo(self):
                """Hold each frame whole before starting it, so the PHY can be fed at line rate."""
                if eth_needs_pipelining(phy):
                    tx_buffer = stream.Buffer(eth_phy_description(phy_dw), pipe_valid=True, pipe_ready=True)
                    tx_buffer = self.to_cd(tx_buffer, "eth_tx")
                    self.submodules += tx_buffer
                    self.pipeline.append(tx_buffer)

                tx_packet_fifo = PacketFIFO(eth_phy_description(phy_dw),
                    payload_depth = eth_packet_fifo_depth(eth_mtu, phy_dw),
                    param_depth   = 4,
                    buffered      = True,
                )
                tx_packet_fifo = self.to_cd(tx_packet_fifo, "eth_tx")
                self.submodules += tx_packet_fifo
                self.pipeline.append(tx_packet_fifo)

            def add_domain_switch(self):
                """Add CDC/converter stages in the order required by the data widths."""
                dw = core_dw
                if core_dw < phy_dw:
                    dw = phy_dw
                    self.add_converter("sys")
                self.add_cdc(dw)
                if core_dw > phy_dw:
                    self.add_converter("eth_tx")

            def do_finalize(self):
                """Finalize the stream pipeline once all stages have been selected."""
                self.submodules += stream.Pipeline(*self.pipeline)

        self.tx_datapath = tx_datapath = TXDatapath()
        # Start from the MAC-side sink endpoint.
        tx_datapath.pipeline.append(self.sink)
        # Cross into eth_tx early when the datapath is PHY-clocked.
        if not with_sys_datapath:
            tx_datapath.add_domain_switch()
        # Optional frame formatting stages.
        if with_padding:
            tx_datapath.add_padding()
        if with_preamble_crc:
            tx_datapath.add_crc()
            tx_datapath.add_preamble()
        # Cross into eth_tx late when the datapath is system-clocked.
        if with_sys_datapath:
            tx_datapath.add_domain_switch()
        # Buffer complete frames before they reach the PHY to prevent TX underruns.
        if with_store_and_forward:
            tx_datapath.add_packet_fifo()
        # Insert the gap after buffering, in eth_tx: a FIFO would otherwise remove idle cycles.
        if not getattr(phy, "integrated_ifg_inserter", False):
            tx_datapath.add_gap()
        # End at the PHY sink endpoint.
        tx_datapath.pipeline.append(phy)

        # RX Data-Path (PHY --> Core).
        # ------------------------------------------------------------------------------------------
        class RXDatapath(LiteXModule):
            """RX pipeline from the PHY to the MAC core interface."""
            def __init__(self):
                # Pipeline stages are appended in packet-processing order.
                self.pipeline = []
                # Error counters are only meaningful when preamble/CRC checking is present.
                if with_preamble_crc:
                    self.preamble_errors = CSRStatus(32, description="Preamble error count.")
                    self.crc_errors      = CSRStatus(32, description="CRC error count.")
                if with_store_and_forward:
                    self.drops = CSRStatus(32, description="Receive packet drop count.")

            def add_preamble(self):
                """Add preamble checking and synchronize the error counter."""
                rx_preamble = preamble.LiteEthMACPreambleChecker(datapath_dw)
                rx_preamble = ClockDomainsRenamer(cd_rx)(rx_preamble)
                self.submodules += rx_preamble
                self.pipeline.append(rx_preamble)

                # Synchronize preamble error to sys domain.
                ps = PulseSynchronizer(cd_rx, "sys")
                self.submodules += ps
                self.comb += ps.i.eq(rx_preamble.error)
                self.sync += If(ps.o, self.preamble_errors.status.eq(self.preamble_errors.status + 1))

            def add_crc(self):
                """Add FCS checking and synchronize the error counter."""
                rx_crc = crc.LiteEthMACCRC32Checker(eth_phy_description(datapath_dw))
                rx_crc = BufferizeEndpoints({"sink": DIR_SINK})(rx_crc) # FIXME: Still required?
                rx_crc = ClockDomainsRenamer(cd_rx)(rx_crc)
                self.submodules += rx_crc
                self.pipeline.append(rx_crc)

                # source.error is combinational from be through the per-lane CRC engine
                # select. Buffering here avoids disturbing error/last alignment inside the checker.
                if eth_needs_pipelining(phy):
                    rx_crc_buffer = stream.Buffer(eth_phy_description(datapath_dw),
                        pipe_valid=True, pipe_ready=True)
                    rx_crc_buffer = ClockDomainsRenamer(cd_rx)(rx_crc_buffer)
                    self.submodules += rx_crc_buffer
                    self.pipeline.append(rx_crc_buffer)

                # Synchronize CRC error to sys domain.
                ps = PulseSynchronizer(cd_rx, "sys")
                self.submodules += ps
                self.comb += ps.i.eq(rx_crc.error),
                self.sync += If(ps.o, self.crc_errors.status.eq(self.crc_errors.status + 1))

            def add_padding(self):
                """Add minimum-frame padding checking."""
                rx_padding = padding.LiteEthMACPaddingChecker(datapath_dw, (eth_min_frame_length - eth_fcs_length), eth_mtu=eth_mtu)
                rx_padding = ClockDomainsRenamer(cd_rx)(rx_padding)
                self.submodules += rx_padding
                self.pipeline.append(rx_padding)

            def add_converter(self, cd):
                """Add a stride converter in the selected clock domain."""
                rx_converter = stream.StrideConverter(
                    description_from = eth_phy_description(phy_dw),
                    description_to   = eth_phy_description(core_dw))
                rx_converter = ClockDomainsRenamer(cd)(rx_converter)
                self.submodules += rx_converter
                self.pipeline.append(rx_converter)

            def add_cdc(self, dw):
                """Add an eth_rx -> sys clock-domain crossing stage."""
                rx_cdc = LiteEthMACCDC(eth_phy_description(dw),
                    cd_from  = "eth_rx",
                    cd_to    = "sys",
                    depth    = rx_cdc_depth,
                    buffered = rx_cdc_buffered,
                )
                self.submodules += rx_cdc
                self.pipeline.append(rx_cdc)

            def add_packet_drop_fifo(self, dw):
                """Buffer whole frames ahead of the CDC, dropping if stalled."""
                if eth_needs_pipelining(phy):
                    rx_buffer = stream.Buffer(eth_phy_description(dw), pipe_valid=True, pipe_ready=False)
                    rx_buffer = ClockDomainsRenamer("eth_rx")(rx_buffer)
                    self.submodules += rx_buffer
                    self.pipeline.append(rx_buffer)

                rx_packet_fifo = PacketDropFIFO(eth_phy_description(dw),
                    payload_depth = eth_packet_fifo_depth(eth_mtu, dw),
                )
                rx_packet_fifo = ClockDomainsRenamer("eth_rx")(rx_packet_fifo)
                self.submodules += rx_packet_fifo
                self.pipeline.append(rx_packet_fifo)

                # Synchronize the drop count to sys.
                ps = PulseSynchronizer("eth_rx", "sys")
                self.submodules += ps
                self.comb += ps.i.eq(rx_packet_fifo.drop)
                self.sync += If(ps.o, self.drops.status.eq(self.drops.status + 1))

            def add_domain_switch(self):
                """Add converter/CDC stages in the order required by the data widths."""
                dw = phy_dw
                if phy_dw < core_dw:
                    dw = core_dw
                    self.add_converter("eth_rx")
                if with_store_and_forward:
                    self.add_packet_drop_fifo(dw)
                self.add_cdc(dw)
                if phy_dw > core_dw:
                    self.add_converter("sys")

            def do_finalize(self):
                """Finalize the stream pipeline once all stages have been selected."""
                self.submodules += stream.Pipeline(*self.pipeline)

        self.rx_datapath = rx_datapath = RXDatapath()
        # Start from the PHY source endpoint.
        rx_datapath.pipeline.append(phy)
        # Cross back to sys early when the datapath is system-clocked.
        if with_sys_datapath:
            rx_datapath.add_domain_switch()
        # Optional frame checking stages.
        if with_preamble_crc:
            rx_datapath.add_preamble()
            rx_datapath.add_crc()
        if with_padding:
            rx_datapath.add_padding()
        # Cross back to sys late when the datapath is PHY-clocked.
        if not with_sys_datapath:
            rx_datapath.add_domain_switch()
        # End at the MAC-side source endpoint.
        rx_datapath.pipeline.append(self.source)
