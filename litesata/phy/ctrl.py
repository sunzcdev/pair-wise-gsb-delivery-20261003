#
# This file is part of LiteSATA.
#
# Copyright (c) 2015-2024 Florent Kermarrec <florent@enjoy-digital.fr>
# Copyright (c) 2017 Johan Klockars <Johan.Klockars@hasselblad.com>
# Copyright (c) 2016 Olof Kindgren <olof.kindgren@gmail.com>
# SPDX-License-Identifier: BSD-2-Clause

from litex.gen import *

from litesata.common import *

from litex.gen.genlib.misc import WaitTimer

# LiteSATAPHYCtrl ----------------------------------------------------------------------------------

class LiteSATAPHYCtrl(LiteXModule):
    """SATA PHY Controller

    Manages link reset/initialization and OOB sequence.

    This modules is mainly a state machine that:
    - Commands and checks transceivers reset/initialization.
    - Manages the SATA OOB sequence with the device.
    - Wait for link to be stable before declaring it ready.
    - Re-initialize the link when invalid data are received.

    The state machine is robust enough to handle hot plug/ power off/on sequences of the device
    # without reseting the FPGA core.
    """
    def __init__(self, trx, crg, clk_freq):
        self.clk_freq = clk_freq
        self.ready    = Signal()
        self.sink     = sink   = stream.Endpoint(phy_description(32))
        self.source   = source = stream.Endpoint(phy_description(32))
        self.misalign = Signal()
        self.tx_idle  = Signal()
        self.rx_reset = Signal()
        self.tx_reset = Signal()
        self.rx_idle  = Signal()

        # # #

        # Always transmitting / receiving.
        self.comb += source.valid.eq(1)
        self.comb += sink.ready.eq(1)

        # Retry / Align count/timers.
        self.retry_timer = retry_timer = WaitTimer(self.us(10000))
        self.align_timer = align_timer = WaitTimer(self.us(873))
        align_count = Signal(4)

        # Drive Transceiver/CRG idle/reset from internal logic.
        self.sync += trx.tx_idle.eq(self.tx_idle)
        self.sync += crg.rx_reset.eq(self.rx_reset)
        self.sync += crg.tx_reset.eq(self.tx_reset)

        # TX polarity: alternate on each attempt (0, 1, 0...). Kept out of the FSM since the timers
        # reset it (a NextValue would be cleared at each retry).
        tx_polarity_next   = Signal()
        tx_polarity_update = Signal()
        self.sync += If(tx_polarity_update,
            trx.tx_polarity.eq(tx_polarity_next),
            tx_polarity_next.eq(~tx_polarity_next),
        )

        # FSM.
        self.fsm = fsm = ResetInserter()(FSM(reset_state="RESET"))
        self.comb += fsm.reset.eq(retry_timer.done | align_timer.done)
        fsm.act("RESET",
            self.tx_idle.eq(1),
            trx.rx_cdrhold.eq(1),
            self.rx_reset.eq(1),
            self.tx_reset.eq(1),
            NextState("AWAIT-CRG-RESET")
        )
        fsm.act("AWAIT-CRG-RESET",
            self.tx_idle.eq(1),
            trx.rx_cdrhold.eq(1),
            NextValue(align_count, 4-1),
            If(trx.ready,
                # Set RX polarity to 0 (we don't know it at this point).
                NextValue(trx.rx_polarity, 0),
                # Alternate TX polarity on each retry.
                tx_polarity_update.eq(1),
                NextState("COMINIT")
            )
        )
        fsm.act("COMINIT",
            self.tx_idle.eq(1),
            trx.rx_cdrhold.eq(1),
            trx.tx_cominit_stb.eq(1),
            If(trx.tx_cominit_ack & ~trx.rx_cominit_stb,
                NextState("AWAIT-COMINIT")
            )
        )
        fsm.act("AWAIT-COMINIT",
            self.tx_idle.eq(1),
            trx.rx_cdrhold.eq(1),
            retry_timer.wait.eq(1),
            If(trx.rx_cominit_stb,
                NextState("AWAIT-NO-COMINIT")
            )
        )
        fsm.act("AWAIT-NO-COMINIT",
            self.tx_idle.eq(1),
            trx.rx_cdrhold.eq(1),
            retry_timer.wait.eq(1),
            If(~trx.rx_cominit_stb,
                NextState("CALIBRATE")
            )
        )
        fsm.act("CALIBRATE",
            self.tx_idle.eq(1),
            trx.rx_cdrhold.eq(1),
            NextState("COMWAKE"),
        )
        fsm.act("COMWAKE",
            self.tx_idle.eq(1),
            trx.rx_cdrhold.eq(1),
            trx.tx_comwake_stb.eq(1),
            If(trx.tx_comwake_ack,
                NextState("AWAIT-COMWAKE")
            )
        )
        fsm.act("AWAIT-COMWAKE",
            self.tx_idle.eq(1),
            trx.rx_cdrhold.eq(1),
            retry_timer.wait.eq(1),
            If(trx.rx_comwake_stb,
                NextState("AWAIT-NO-COMWAKE")
            )
        )
        fsm.act("AWAIT-NO-COMWAKE",
            self.tx_idle.eq(1),
            trx.rx_cdrhold.eq(1),
            If(~trx.rx_comwake_stb,
                NextState("AWAIT-ALIGN")
            )
        )
        fsm.act("AWAIT-ALIGN",
            trx.rx_cdrhold.eq(1),
            source.data.eq(0x4a4a4a4a),  # D10.2
            source.charisk.eq(0b0000),
            align_timer.wait.eq(1),
            If(~trx.rx_idle,
                If(sink.valid & (self.sink.charisk == 0b0001) & (self.sink.data == primitives["ALIGN"]),
                    NextValue(trx.rx_polarity, 0),
                    NextState("SEND-ALIGN")
                ),
                If(sink.valid & (self.sink.charisk == 0b0001) & (self.sink.data == primitives["ALIGN_N"]),
                    NextValue(trx.rx_polarity, 1),
                    NextState("SEND-ALIGN")
                ),
            )
        )
        fsm.act("SEND-ALIGN",
            align_timer.wait.eq(1),
            source.data.eq(primitives["ALIGN"]),
            source.charisk.eq(0b0001),
            If(sink.valid & (sink.charisk == 0b0001),
                If(sink.data[0:8] == 0x7c,
                    NextValue(align_count, align_count - 1),
                ).Else(
                    NextValue(align_count, 4-1),
                )
            ),
            If(align_count == 0,
                NextState("READY")
            )
        )

        # Wait alignment stability for 5ms before declaring ctrl is ready, reset the RX part of
        # the transceiver when misalignment is detected.
        stability_timer = WaitTimer(5e-3*clk_freq)
        self.submodules += stability_timer

        fsm.act("READY",
            source.data.eq(primitives["SYNC"]),
            source.charisk.eq(0b0001),
            stability_timer.wait.eq(1),
            self.ready.eq(stability_timer.done),
            If(self.rx_idle,
                NextState("RESET"),
            ).Elif(self.misalign,
                self.rx_reset.eq(1),
                NextState("RESET_RX")
            )
        )
        fsm.act("RESET_RX",
            If(trx.ready,
                NextState("READY")
            )
        )

    def us(self, t):
        clk_period_us = 1e6/self.clk_freq
        return ceil(t/clk_period_us)

# LiteSATAPHYEarlyAlign ----------------------------------------------------------------------------

class LiteSATAPHYEarlyAlign(LiteXModule):
    """Early ALIGN candidate of the COMWAKE/ALIGN handoff.

    A drive can answer the COMWAKE of the host with a genuine ALIGN primitive before the wake
    handshake is over, and the primitive can be gone before the controller reaches its ALIGN
    state. This module keeps such an early primitive as a single in-flight candidate:

    - ``capture`` is the early part of the round (COMWAKE sent, COMWAKE detection of the drive
      not released yet): a qualified ALIGN, straight or inverted, in flight while it is set is
      sampled with its polarity. Qualification is the acceptance range of the exchange: K28.3
      on the first byte and the whole dword (ALIGN or ALIGN_N).
    - ``handoff`` is the ALIGN state of the controller, the only phase where the candidate is
      usable. A primitive therefore counts only when it was inside the acceptance range and the
      handshake is in the phase that accepts it.
    - ``consume`` ends the candidate when the handoff uses it.
    - ``confirm`` records the normal completion of a round (entry into READY).
    - ``restart`` opens a new round (power-up, timer retry, lost link).

    One candidate slot and one round counter serve every round: the state follows the phases
    that are active and the primitive in flight, never the number of primitives seen or the time
    spent waiting, so a longer wait leaves no more observations pending.

    The candidate belongs to the round that sampled it. Opening a round clears the candidate and
    increments ``epoch``, and sampling is inhibited on that cycle, so a primitive received on the
    boundary belongs to the round that ends there. An early observation of a previous round can
    therefore never make the current one usable early, whether the round ended by a re-training,
    by a short clock stop or by an ALIGN timeout. The status keeps the outcomes apart:

    - ``pending``:   an early observation exists, the ALIGN state is still to come.
    - ``confirmed``: the normal alignment of a round completed. This history is not cleared by a
                     later round: ``confirmed_epoch`` is the identity of the round that
                     confirmed, so a confirmation always keeps the same stable identity.
    - ``discarded``: opening a new round voided an early observation of the round that just
                     ended, because that round never confirmed its alignment.

    ``via_early`` tells which qualified physical phase the current round used: set when the
    handoff consumed the early candidate, clear when the ALIGN was received in the ALIGN state
    itself. With ``epoch`` it identifies the sample, even when a later round receives the very
    same dword pattern.
    """
    def __init__(self, sink):
        # Control.
        self.capture = Signal()
        self.handoff = Signal()
        self.consume = Signal()
        self.confirm = Signal()
        self.restart = Signal()

        # Status.
        self.epoch           = Signal(8)  # Identity of the current round.
        self.valid           = Signal()   # Candidate usable in the current phase.
        self.pending         = Signal()   # Early observation, ALIGN state still to come.
        self.polarity        = Signal()   # Polarity of the sampled primitive (1: ALIGN_N).
        self.via_early       = Signal()   # Current round used the early candidate.
        self.confirmed       = Signal()   # A round completed its normal alignment.
        self.confirmed_epoch = Signal(8)  # Identity of the round that confirmed.
        self.discarded       = Signal()   # Early observation voided by a restart.

        # # #

        candidate    = Signal()
        early_round  = Signal()  # This round sampled an early primitive.
        round_ok     = Signal()  # This round confirmed its alignment.

        # Qualified primitive: K28.3 on the first byte, whole dword, in flight.
        aligned = sink.valid & (sink.charisk == 0b0001) & \
            ((sink.data == primitives["ALIGN"]) | (sink.data == primitives["ALIGN_N"]))

        self.comb += [
            self.valid.eq(candidate & self.handoff),
            self.pending.eq(candidate & ~self.handoff),
        ]

        self.sync += [
            If(self.restart,
                # New round: new identity, no candidate. An early observation of the round that
                # ends here without a confirmation is void; the confirmation history stays.
                self.epoch.eq(self.epoch + 1),
                self.via_early.eq(0),
                candidate.eq(0),
                If(early_round & ~round_ok,
                    self.discarded.eq(1)
                ),
                early_round.eq(0),
                round_ok.eq(0),
            ).Else(
                If(self.confirm,
                    self.confirmed.eq(1),
                    self.confirmed_epoch.eq(self.epoch),
                    self.discarded.eq(0),
                    candidate.eq(0),
                    round_ok.eq(1),
                # The handoff accepted the candidate: it is spent within this round.
                ).Elif(self.consume,
                    candidate.eq(0),
                    self.via_early.eq(1),
                # Sample in the wake phase only; restart wins over a primitive on the boundary.
                ).Elif(self.capture & aligned,
                    candidate.eq(1),
                    early_round.eq(1),
                    self.polarity.eq(sink.data == primitives["ALIGN_N"]),
                    # A fresh observation replaces the report of an older one.
                    self.discarded.eq(0),
                )
            ),
        ]

# LiteSATAPHYLinkMonitor ---------------------------------------------------------------------------

class LiteSATAPHYLinkMonitor(LiteXModule):
    """Debounced link up/down events derived from the PHY ready signal.

    link_up rises as soon as ready is asserted (ready already includes the controller's stability
    time) and falls only once ready has stayed low for down_cycles, so the short re-initializations
    performed by the controller (misalignment, idle retries) do not generate events while a device
    unplug does. connect/disconnect are single-cycle pulses (EventSourcePulse compatible).
    """
    def __init__(self, ready, down_cycles):
        self.link_up    = Signal()
        self.connect    = Signal()
        self.disconnect = Signal()

        # # #

        self.timer = timer = WaitTimer(down_cycles)
        link_up_d = Signal()
        self.comb += timer.wait.eq(~ready)
        self.sync += [
            If(ready,
                self.link_up.eq(1)
            ).Elif(timer.done,
                self.link_up.eq(0)
            ),
            link_up_d.eq(self.link_up),
            self.connect.eq(self.link_up & ~link_up_d),
            self.disconnect.eq(~self.link_up & link_up_d),
        ]
