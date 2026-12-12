#
# This file is part of LiteJESD204
#
# Copyright (c) 2016-2019 Florent Kermarrec <florent@enjoy-digital.fr>
# SPDX-License-Identifier: BSD-2-Clause

from math import ceil

from migen import *

from litex.gen import *


def seed_to_data(seed, random=True):
    return ((seed + 1)*0x31415979 + 1) & 0xffff if random else seed

def check_converter_data_width(jesd_settings, converter_data_width):
    n = jesd_settings.phy.n
    assert (converter_data_width >= n) and (converter_data_width % n == 0), \
        f"converter_data_width ({converter_data_width}) must be a non-zero multiple of N ({n})."

def lane_data_width_error(jesd_settings, converter_data_width, lane_data_width, required):
    # converter_data_width giving the required lane width: samples_per_clock*N with
    # samples_per_clock = required*L/(N'*M).
    ps                = jesd_settings.phy
    samples_per_clock = (required*ps.l)/(ps.np*ps.m)
    return (f"converter_data_width ({converter_data_width}) gives {lane_data_width}-bit lanes, "
            f"the core needs {required}-bit lanes (converter_data_width = {samples_per_clock*ps.n:g} "
            f"with L={ps.l}, M={ps.m}, N={ps.n}, N'={ps.np}).")

# Transport TX -------------------------------------------------------------------------------------

class LiteJESD204BTransportTX(Module):
    """Transport TX layer
    inputs:
    - jesd_settings:        JESD204B settings
    - converter_data_width: Converters' data width
    cf section 5.1.3
    """
    def __init__(self, jesd_settings, converter_data_width):
        check_converter_data_width(jesd_settings, converter_data_width)

        # Compute parameters
        samples_per_clock = converter_data_width//jesd_settings.phy.n
        samples_per_frame = jesd_settings.transport.s
        tail_bits         = jesd_settings.phy.np - jesd_settings.phy.n
        lane_data_width   = (samples_per_clock*
                             jesd_settings.phy.np*
                             jesd_settings.nconverters)//jesd_settings.nlanes

        # Endpoints
        self.sink = Record([("converter"+str(i), converter_data_width)
            for i in range(jesd_settings.nconverters)])
        self.source = Record([("lane"+str(i), lane_data_width)
            for i in range(jesd_settings.nlanes)])

        # # #

        current_sample = 0
        current_octet  = 0
        while current_sample < samples_per_clock:
            # Frame's samples
            frame_samples = []
            for j in range(jesd_settings.nconverters):
                for i in range(samples_per_frame):
                    converter_data = getattr(self.sink, "converter"+str(j))
                    sample = Signal(jesd_settings.phy.n)
                    self.comb += sample.eq(
                        converter_data[(current_sample+i)*jesd_settings.phy.n:
                        (current_sample+i+1)*jesd_settings.phy.n])
                    frame_samples.append(sample)

            # Frame's words (zero tail bits)
            frame_words = [sample << tail_bits for sample in frame_samples] # no control bits

            # Frame's nibbles
            frame_nibbles = []
            for word in frame_words:
                for i in reversed(range(jesd_settings.nibbles_per_word)):
                    nibble = Signal(4)
                    self.comb += nibble.eq(word[4*i:4*(i+1)])
                    frame_nibbles.append(nibble)

            # Frame's octets
            frame_octets = []
            for i in range(len(frame_nibbles)//2):
                octet = Signal(8)
                self.comb += octet.eq(Cat(frame_nibbles[2*i+1],
                                          frame_nibbles[2*i]))
                frame_octets.append(octet)

            # Lanes' octets for a frame
            for i in range(jesd_settings.nlanes):
                frame_lane_octets = frame_octets[
                    i*jesd_settings.octets_per_lane:
                    (i+1)*jesd_settings.octets_per_lane]
                lane_data = getattr(self.source, "lane"+str(i))
                for j, octet in enumerate(frame_lane_octets):
                    self.comb += lane_data[
                        8*(current_octet+j):
                        8*(current_octet+j+1)].eq(octet)

            current_sample += samples_per_frame
            current_octet += jesd_settings.octets_per_lane

# Transport RX -------------------------------------------------------------------------------------

class LiteJESD204BTransportRX(Module):
    """Transport RX layer
    inputs:
    - jesd_settings:        JESD204B settings
    - converter_data_width: Converters' data width
    cf section 5.1.3

    The lane-to-converter unpacking is combinational and unchanged by default. A bounded
    sample-group assembler (:class:`LiteJESD204BSampleGroupAssembler`) is added when
    ``group_window`` is set: the unpacked converter words feed it, and its ``sink.valid*``
    and ``sink.round*`` inputs carry the per-converter sample identity. Its grouped output
    and status are available as ``self.group``.
    """
    def __init__(self, jesd_settings, converter_data_width, *,
                 group_window=0, group_timeout=None, group_round_width=0,
                 group_queue_depth=2):
        check_converter_data_width(jesd_settings, converter_data_width)

        # Compute parameters
        samples_per_clock = converter_data_width//jesd_settings.phy.n
        samples_per_frame = jesd_settings.transport.s
        tail_bits         = jesd_settings.phy.np - jesd_settings.phy.n
        lane_data_width   = (samples_per_clock*
                             jesd_settings.phy.np*
                             jesd_settings.nconverters)//jesd_settings.nlanes

        # Endpoints
        self.sink = Record([("lane"+str(i), lane_data_width)
            for i in range(jesd_settings.nlanes)])
        self.source = Record([("converter"+str(i), converter_data_width)
            for i in range(jesd_settings.nconverters)])

        # # #

        current_sample = 0
        current_octet = 0
        while current_sample < samples_per_clock:
            # Frame's octets
            frame_octets = []
            for i in range(jesd_settings.nlanes):
                frame_lane_octets = []
                lane_data = getattr(self.sink, "lane"+str(i))
                for j in range(jesd_settings.octets_per_lane):
                    frame_lane_octets.append(lane_data[
                        8*(current_octet+j):
                        8*(current_octet+j+1)])
                frame_octets += frame_lane_octets

            # Frame's nibbles
            frame_nibbles = []
            for octet in frame_octets:
                for j in reversed(range(2)):
                    frame_nibbles.append(octet[4*j:4*(j+1)])

            # Frame's words
            frame_words = []
            for j in range(jesd_settings.nconverters):
                for i in range(samples_per_frame):
                    word = Signal(jesd_settings.nibbles_per_word*4)
                    for k in range(jesd_settings.nibbles_per_word):
                        self.comb += word[4*k:4*(k+1)].eq(frame_nibbles.pop())
                    frame_words.append(word)

            # Frame's samples (discard tail bits)
            frame_samples = [word[tail_bits:] for word in frame_words] # no control bits

            # Converters' samples for a frame
            for j in range(jesd_settings.nconverters):
                for i in range(samples_per_frame):
                    converter_data = getattr(self.source, "converter"+str(j))
                    self.comb += converter_data[
                        (current_sample+i)*jesd_settings.phy.n:
                        (current_sample+i+1)*jesd_settings.phy.n].eq(frame_samples.pop())

            current_sample += samples_per_frame
            current_octet  += jesd_settings.octets_per_lane

        # Optional bounded sample-group assembly for staggered converter arrivals. Disabled by
        # default so that the combinational unpack path (and its cycle-accurate waveform meaning)
        # is unchanged. The assembler aligns one round of ``samples_per_clock`` converter beats.
        if group_window:
            assembler = LiteJESD204BSampleGroupAssembler(
                nconverters      = jesd_settings.nconverters,
                data_width       = converter_data_width,
                window           = group_window,
                timeout          = group_timeout,
                round_width      = group_round_width,
                queue_depth      = group_queue_depth)
            self.submodules += assembler
            self.group = assembler
            self.comb += [
                assembler.sink.data[c*converter_data_width:(c + 1)*converter_data_width].eq(
                    getattr(self.source, "converter" + str(c)))
                for c in range(jesd_settings.nconverters)
            ]

# Sample-group assembly (staggered converters) -----------------------------------------------------
#
# ``LiteJESD204BTransportRX`` above unpacks lanes into converter words combinationally: the
# ``source`` record always shows the words of the last lane beats and carries no per-sample
# identity. When the converters of one sample group do not arrive on the same beat, that record
# can show a mixed-age pair (the new round of converter 0 beside the previous round of converter 1)
# that looks complete although the two words do not share a sampling window. The same values can
# recur in different rounds, so membership is decided from the converter/round identity, never
# from a data change.
#
# ``LiteJESD204BSampleGroupAssembler`` is the synthesizable, bounded reassembly engine. One early
# converter waits for the others inside a finite window, a late converter completes the group with
# the identity it carried, and samples outside the current window are rejected instead of being
# patched into a newer group. The state is fixed by the configuration (window, queue depth and
# number of converters): it does not grow with traffic or with read cycles.

class LiteJESD204BSampleGroupAssembler(Module):
    """Assemble M staggered converter channels into common-round sample groups.

    Two bounded stages separate the two meanings that the bare converter readback mixes:

    - a *reorder window* of ``window`` round slots collects the converters of a round by round
      index, so a slot never mixes two rounds even when the words happen to be equal;
    - an *output queue* of ``queue_depth`` groups holds the rounds whose converters have all
      arrived. Its head is the presented group on ``source`` and stays valid, with stable words,
      until the downstream takes it.

    A round is published (moved from the window to the output queue) only once every converter of
    that round has arrived. A round with a missing converter waits at most ``timeout`` beats and
    is then dropped alone, so the groups that follow keep their original order.

    Inputs (one sample per converter beat, taken on the edge where ``sink.valid[c]`` is set):

    - ``sink.data[c]``: sample word of converter ``c``;
    - ``sink.valid[c]``: converter ``c`` presents a sample on this beat;
    - ``sink.round[c]``: verifiable sampling position (round index) of the sample. With
      ``round_width=0`` each converter numbers its accepted beats and uses that ordinal;
    - ``sink.ready``: downstream ready to take the presented group (default 1);
    - ``clear``: synchronous clear of the buffers, sticky flags and counters.

    Outputs:

    - ``source.valid``/``source.data[c]``/``source.round``: the presented group, with a
      valid/ready handshake against ``sink.ready``;
    - ``observed[c]``: converter ``c`` produced at least one sample since reset/clear. A zero word
      still sets it, so a true zero differs from a converter never observed;
    - ``open_active``/``open_round``/``pending[c]``/``pending_mask``: state of the window head;
    - ``window_occupancy``/``window_full``/``queue_level``/``queue_full``/``stalled``: the
      acceptance capacity of the window and the downstream backpressure of the queue;
    - ``status``: packed readback, see the layout below;
    - one-cycle ``ev_*`` pulses and non-destructive counters ``samples_accepted``,
      ``groups_published``, ``groups_delivered``, ``timeouts``, ``boundary_rejects``,
      ``cross_rounds``, ``capacity_rejects`` and ``stalled_cycles``.

    ``status`` bit layout (low to high):

    ======  ==========================================================
    bit 0   ``source.valid`` (a complete group is presented)
    bit 1   ``open_active`` (a round is held in the window)
    bit 2   ``open_complete`` (the window head is complete)
    bit 3   ``queue_full``
    bits 4  ``observed`` mask, ``nconverters`` bits
    +4..    sticky ``timeout``/``boundary``/``cross``/``capacity``
    ======  ==========================================================

    Behaviour:

    - A group is published only when every converter of one round has arrived. A combination that
      mixes two rounds is never published, even if the two words equal an earlier group.
    - An early converter waits in its round slot; a late converter with the same round completes
      the group on a later beat. In lockstep one group is published per channel beat, and a
      completed group adds at most one pipeline beat, inside the allowed two valid channel beats.
    - A sample of an already-retired round, or a second sample for a converter already present in
      a round, is a boundary fault: it never patches a newer group. A sample farther ahead than
      the window is a capacity fault.
    - A timed-out round is dropped alone and counted; the published groups and the recovered
      groups keep the original round order.
    - When the downstream stalls, the published head group and its words stay valid; newer legal
      samples keep filling the window, the completed rounds queue behind the stalled head, and once
      the window or the queue is full the next samples are counted as capacity rejections instead
      of overwriting a confirmed result.
    - Two converters presenting different rounds on the same beat keep independent slots: the
      assembler raises ``ev_cross``/``cross_rounds`` and never merges them.
    - ``clear`` returns every register, flag and counter to its reset value. State grows with the
      configured window, queue depth and number of converters, not with traffic or read cycles.
    """

    def __init__(self, nconverters, data_width, window=8, timeout=None,
                 round_width=8, queue_depth=2, counter_width=32):
        self.nconverters = nconverters
        self.data_width  = data_width
        self.window      = window
        self.queue_depth = queue_depth
        assert nconverters >= 1 and data_width >= 1 and window >= 1 and queue_depth >= 1

        self.sequence_mode = (round_width == 0)
        CW                 = max(1, counter_width)
        self.round_width   = CW if self.sequence_mode else round_width
        self.timeout       = max(1, window if timeout is None else timeout)

        TW = self.round_width
        M  = nconverters
        W  = window
        Q  = queue_depth

        head_bits = max(1, (W - 1).bit_length())
        qptr_bits = max(1, (Q - 1).bit_length())
        qlvl_bits = max(2, (Q + 1).bit_length())
        wait_bits = max(2, self.timeout.bit_length())
        occ_bits  = max(2, (W + 1).bit_length())

        # Converter-side input and grouped output.
        self.sink = Record([("data", M*data_width), ("valid", M), ("round", M*TW), ("ready", 1)])
        self.sink.ready.reset = 1
        self.source = Record([("data", M*data_width), ("round", TW), ("valid", 1)])
        self.clear  = Signal()

        # Reorder window: per slot, per converter valid/data, plus a round tag per slot.
        self._slot_valid = [[Signal(name=f"slot_valid_c{c}_q{q}") for q in range(W)]
                            for c in range(M)]
        self._slot_data  = [[Signal(data_width, name=f"slot_data_c{c}_q{q}") for q in range(W)]
                            for c in range(M)]
        self._slot_round = [Signal(TW, name=f"slot_round_q{q}") for q in range(W)]
        self.head       = Signal(head_bits, name="window_head")
        self.head_round = Signal(TW, name="window_head_round")
        self.started    = Signal(name="window_started")
        self.wait       = Signal(wait_bits, name="round_wait")

        # Output queue of published groups.
        self._q_round = [Signal(TW, name=f"outq_round_{q}") for q in range(Q)]
        self._q_data  = [[Signal(data_width, name=f"outq_data_c{c}_q{q}") for q in range(Q)]
                         for c in range(M)]
        self._q_head  = Signal(qptr_bits, name="outq_head")
        self._q_tail  = Signal(qptr_bits, name="outq_tail")
        self.queue_level = Signal(qlvl_bits, name="queue_level")
        self.queue_full  = Signal(name="queue_full")

        # Per-converter observation (a true zero is data).
        self.observed   = [Signal(name=f"observed_{c}")               for c in range(M)]
        self.last_data  = [Signal(data_width, name=f"last_data_{c}")  for c in range(M)]
        self.last_round = [Signal(TW, name=f"last_round_{c}")         for c in range(M)]

        # Window state readback.
        self.open_active   = Signal(name="open_active")
        self.open_round    = Signal(TW, name="open_round")
        self.open_complete = Signal(name="open_complete")
        self.pending       = [Signal(name=f"pending_{c}") for c in range(M)]
        self.pending_mask  = Signal(M, name="pending_mask")
        self.window_occupancy = Signal(occ_bits, name="window_occupancy")
        self.window_full   = Signal(name="window_full")
        self.stalled       = Signal(name="output_stalled")

        # Status and sticky flags.
        self.status = Signal(4 + M + 4, name="group_status")
        self.sticky_timeout  = Signal(name="sticky_timeout")
        self.sticky_boundary = Signal(name="sticky_boundary")
        self.sticky_cross    = Signal(name="sticky_cross_round")
        self.sticky_capacity = Signal(name="sticky_capacity")

        # One-cycle events and non-destructive counters.
        self.ev_accept   = Signal(name="event_sample_accepted")
        self.ev_publish  = Signal(name="event_group_published")
        self.ev_deliver  = Signal(name="event_group_delivered")
        self.ev_timeout  = Signal(name="event_round_timeout")
        self.ev_boundary = Signal(name="event_boundary_reject")
        self.ev_cross    = Signal(name="event_cross_round")
        self.ev_capacity = Signal(name="event_capacity_reject")
        self.samples_accepted = Signal(CW, name="samples_accepted")
        self.groups_published = Signal(CW, name="groups_published")
        self.groups_delivered = Signal(CW, name="groups_delivered")
        self.timeouts         = Signal(CW, name="round_timeouts")
        self.boundary_rejects = Signal(CW, name="boundary_rejects")
        self.cross_rounds     = Signal(CW, name="cross_round_events")
        self.capacity_rejects = Signal(CW, name="capacity_rejects")
        self.stalled_cycles   = Signal(CW, name="output_stalled_cycles")

        # # #

        data  = [self.sink.data[c*data_width:(c + 1)*data_width] for c in range(M)]
        valid = [self.sink.valid[c]                              for c in range(M)]
        if self.sequence_mode:
            self._seq = [Signal(CW, name=f"sequence_{c}") for c in range(M)]
            rin = list(self._seq)
        else:
            rin = [self.sink.round[c*TW:(c + 1)*TW] for c in range(M)]

        # Window occupancy (combinational view of the registers).
        slot_used = [Reduce("OR", [self._slot_valid[c][q] for c in range(M)]) for q in range(W)]
        occupied  = sum([Mux(slot_used[q], 1, 0) for q in range(W)], 0)

        head    = self.head
        head_rd = self.head_round
        slot_at_head = [Array(self._slot_valid[c])[head] for c in range(M)]
        head_complete = (occupied != 0) & Reduce("AND", slot_at_head)

        # Output queue handshake.
        pop = self.source.valid & self.sink.ready
        q_room = (self.queue_level - Mux(pop, 1, 0)) < Q

        # Rebase when nothing has been received yet: the lowest valid round presented sets the base,
        # so no valid sample of the first beat is behind it. After that, the expected round only
        # moves forward through retire, so a late sample of a retired round is behind the base and a
        # boundary fault, never a fresh round.
        low_round = rin[0]
        got       = Constant(0, 1)
        for c in range(M):
            take      = valid[c] & (~got | (rin[c] < low_round))
            low_round = Mux(take, rin[c], low_round)
            got       = got | valid[c]
        rebase     = ~self.started & got
        base_round = Mux(rebase, low_round, head_rd)
        base_head  = Mux(rebase, 0, head)

        # Per-sample slot addressing (in-window rounds only) and classification.
        idx_bits = max(1, (2*W - 1).bit_length())
        slot    = []
        behind  = []
        infront = []
        in_win  = []
        for c in range(M):
            full = rin[c] - base_round              # width TW+1; the top bit is a borrow
            off  = full[:TW]
            behind.append(full[TW])
            infront.append(~full[TW])
            inside = ~full[TW] & (off < W)
            in_win.append(inside)
            raw = Signal(idx_bits, name=f"slot_raw_{c}")
            # Keep the index small: only in-window rounds address a real slot.
            self.comb += raw.eq(Mux(inside, base_head + off[:head_bits], 0))
            wr = Signal(head_bits, name=f"slot_wrapped_{c}")
            self.comb += If(raw >= W, wr.eq(raw - W)).Else(wr.eq(raw))
            slot.append(wr)

        # Duplicate: the target slot already holds this converter, or the head round is already
        # complete and being published, so a sample landing in its slot is late, not new data.
        already   = [Array(self._slot_valid[c])[slot[c]] for c in range(M)]
        land_head = head_complete & ~rebase
        duplicate = [valid[c] & in_win[c] & (already[c] | ((slot[c] == head) & land_head))
                     for c in range(M)]

        stale    = [valid[c] & behind[c] & ~rebase for c in range(M)]
        forward  = [valid[c] & infront[c] & ~in_win[c] for c in range(M)]
        accept   = [valid[c] & in_win[c] & ~duplicate[c] for c in range(M)]

        # Head completeness after this beat's accepted samples.
        contrib = [slot_at_head[c] | (accept[c] & (slot[c] == head)) for c in range(M)]
        head_would_complete = Reduce("AND", contrib) & (occupied != 0)
        publish = head_would_complete & q_room

        # A head round with a missing converter is dropped after ``timeout`` beats and counted; a
        # head slot that received nothing while another round is already held is skipped silently
        # (that round moved on, so it can never complete and is not a timeout).
        head_empty_now = ~Reduce("OR", slot_at_head) & ~Reduce("OR", [accept[c] & (slot[c] == head)
                                                                      for c in range(M)])
        gap_skip     = (occupied != 0) & head_empty_now
        timeout_fire = (occupied != 0) & ~head_would_complete & ~gap_skip & \
                       (self.wait >= (self.timeout - 1))
        retire = publish | timeout_fire | gap_skip

        # Cross-round: converters presenting different rounds on one beat (kept independent).
        cross_terms = [valid[i] & valid[j] & (rin[i] != rin[j])
                       for i in range(M) for j in range(i + 1, M)]
        cross_now = Reduce("OR", cross_terms) if cross_terms else Constant(0, 1)

        bnd_add = sum([Mux(stale[c] | duplicate[c], 1, 0) for c in range(M)], 0)
        cap_add = sum([Mux(forward[c], 1, 0) for c in range(M)], 0)
        acc_add = sum([Mux(accept[c], 1, 0) for c in range(M)], 0)

        next_head = Mux(head == W - 1, 0, head + 1)
        next_qt   = Mux(self._q_tail == Q - 1, 0, self._q_tail + 1)
        next_qh   = Mux(self._q_head == Q - 1, 0, self._q_head + 1)

        # Combinational output head and status.
        self.comb += [
            self.source.valid.eq(self.queue_level != 0),
            self.source.round.eq(Array(self._q_round)[self._q_head]),
            *[self.source.data[c*data_width:(c + 1)*data_width].eq(
                Array(self._q_data[c])[self._q_head]) for c in range(M)],
            self.open_active.eq(occupied != 0),
            self.open_round.eq(head_rd),
            self.open_complete.eq(head_would_complete),
            self.pending_mask.eq(Cat(*contrib)),
            *[self.pending[c].eq(contrib[c]) for c in range(M)],
            self.window_occupancy.eq(occupied),
            self.window_full.eq(occupied == W),
            self.queue_full.eq(self.queue_level == Q),
            self.stalled.eq((self.queue_level != 0) & ~self.sink.ready),
            self.status.eq(Cat(
                self.source.valid, self.open_active, head_would_complete, self.queue_level == Q,
                Cat(*self.observed),
                self.sticky_timeout, self.sticky_boundary, self.sticky_cross, self.sticky_capacity)),
        ]

        update = []

        # Per-channel observation and sequence numbering.
        for c in range(M):
            update.append(If(valid[c],
                self.observed[c].eq(1),
                self.last_data[c].eq(data[c]),
                self.last_round[c].eq(rin[c])))
            if self.sequence_mode:
                update.append(If(accept[c], self._seq[c].eq(self._seq[c] + 1)))

        # Accept writes into the window.
        for c in range(M):
            update.append(If(accept[c],
                Array(self._slot_valid[c])[slot[c]].eq(1),
                Array(self._slot_data[c])[slot[c]].eq(data[c]),
                Array(self._slot_round)[slot[c]].eq(rin[c])))

        # Publish the completed head round into the output queue; retire the window head.
        pub_data = [Mux(accept[c] & (slot[c] == head), data[c], Array(self._slot_data[c])[head])
                    for c in range(M)]
        update.append(If(publish,
            Array(self._q_round)[self._q_tail].eq(head_rd),
            *[Array(self._q_data[c])[self._q_tail].eq(pub_data[c]) for c in range(M)],
            self._q_tail.eq(next_qt)))
        update.append(If(pop, self._q_head.eq(next_qh)))
        update.append(self.queue_level.eq(
            self.queue_level + Mux(publish, 1, 0) - Mux(pop, 1, 0)))

        # Advance the window head on publish, timeout or gap skip; otherwise age the wait.
        update.append(If(retire,
            *[Array(self._slot_valid[c])[head].eq(0) for c in range(M)],
            self.head.eq(next_head),
            self.head_round.eq(head_rd + 1),
            self.wait.eq(0),
        ).Elif(rebase,
            self.head.eq(0),
            self.head_round.eq(low_round),
            self.started.eq(1),
            self.wait.eq(0),
        ).Elif((occupied != 0) & ~head_would_complete,
            self.wait.eq(self.wait + 1),
        ).Else(
            self.wait.eq(0)
        ))

        # Events, counters and sticky flags.
        update += [
            self.ev_accept.eq(acc_add != 0),
            self.ev_publish.eq(publish),
            self.ev_deliver.eq(pop),
            self.ev_timeout.eq(timeout_fire),
            self.ev_boundary.eq(bnd_add != 0),
            self.ev_cross.eq(cross_now != 0),
            self.ev_capacity.eq(cap_add != 0),
            self.samples_accepted.eq(self.samples_accepted + acc_add),
            self.groups_published.eq(self.groups_published + Mux(publish, 1, 0)),
            self.groups_delivered.eq(self.groups_delivered + Mux(pop, 1, 0)),
            self.timeouts.eq(self.timeouts + Mux(timeout_fire, 1, 0)),
            self.boundary_rejects.eq(self.boundary_rejects + bnd_add),
            self.cross_rounds.eq(self.cross_rounds + Mux(cross_now != 0, 1, 0)),
            self.capacity_rejects.eq(self.capacity_rejects + cap_add),
            self.stalled_cycles.eq(self.stalled_cycles +
                Mux((self.queue_level != 0) & ~self.sink.ready, 1, 0)),
            self.sticky_timeout.eq(self.sticky_timeout | timeout_fire),
            self.sticky_boundary.eq(self.sticky_boundary | (bnd_add != 0)),
            self.sticky_cross.eq(self.sticky_cross | (cross_now != 0)),
            self.sticky_capacity.eq(self.sticky_capacity | (cap_add != 0)),
        ]

        # Synchronous clear.
        reset = []
        for c in range(M):
            reset += [
                self.observed[c].eq(0), self.last_data[c].eq(0), self.last_round[c].eq(0),
                *[self._slot_valid[c][q].eq(0) for q in range(W)],
                *[self._slot_data[c][q].eq(0)  for q in range(W)],
                *[self._q_data[c][q].eq(0)     for q in range(Q)],
            ]
            if self.sequence_mode:
                reset.append(self._seq[c].eq(0))
        reset += [self._slot_round[q].eq(0) for q in range(W)]
        reset += [self._q_round[q].eq(0) for q in range(Q)]
        reset += [
            self.head.eq(0), self.head_round.eq(0), self.started.eq(0), self.wait.eq(0),
            self._q_head.eq(0), self._q_tail.eq(0), self.queue_level.eq(0),
            self.sticky_timeout.eq(0), self.sticky_boundary.eq(0),
            self.sticky_cross.eq(0), self.sticky_capacity.eq(0),
            self.ev_accept.eq(0), self.ev_publish.eq(0), self.ev_deliver.eq(0),
            self.ev_timeout.eq(0), self.ev_boundary.eq(0), self.ev_cross.eq(0),
            self.ev_capacity.eq(0),
            self.samples_accepted.eq(0), self.groups_published.eq(0),
            self.groups_delivered.eq(0), self.timeouts.eq(0),
            self.boundary_rejects.eq(0), self.cross_rounds.eq(0),
            self.capacity_rejects.eq(0), self.stalled_cycles.eq(0),
        ]
        self.sync += [If(self.clear, *reset).Else(*update)]

# STPL Generator (TX) ------------------------------------------------------------------------------

class LiteJESD204BSTPLGenerator(Module):
    """Simple Transport Layer Pattern Generator
    cf section 5.1.6.2
    """
    def __init__(self, jesd_settings, converter_data_width, random=True):
        self.source = Record([("converter"+str(i), converter_data_width)
            for i in range(jesd_settings.nconverters)])
        self.errors = Signal(32) # unused

        # # #

        samples_per_clock = converter_data_width//jesd_settings.phy.n
        samples_per_frame = jesd_settings.transport.s

        for i in range(jesd_settings.nconverters):
            converter = getattr(self.source, "converter"+str(i))
            for j in range(samples_per_clock):
                data = seed_to_data((i << 8) | j%samples_per_frame, random) & (2**jesd_settings.phy.n - 1)
                self.comb += converter[j*jesd_settings.phy.n:
                                       (j+1)*jesd_settings.phy.n].eq(data)

# STPL Checker (RX) --------------------------------------------------------------------------------

class LiteJESD204BSTPLChecker(Module):
    """Simple Transport Layer Pattern Checker
    cf section 5.1.6.2
    errors: number of link clocks with at least one mismatching sample, counted while enable is
    set, cleared by clear.
    """
    def __init__(self, jesd_settings, converter_data_width, random=True):
        self.sink = Record([("converter"+str(i), converter_data_width)
            for i in range(jesd_settings.nconverters)])
        self.enable = Signal(reset=1) # Input:  Error counting enable.
        self.clear  = Signal()        # Input:  Error count clear.
        self.errors = Signal(32)      # Output: Error count.

        # # #

        samples_per_clock = converter_data_width//jesd_settings.phy.n
        samples_per_frame = jesd_settings.transport.s

        # Per-sample mismatches.
        mismatches = []
        for i in range(jesd_settings.nconverters):
            converter = getattr(self.sink, "converter"+str(i))
            for j in range(samples_per_clock):
                data     = seed_to_data((i << 8) | j%samples_per_frame, random) & (2**jesd_settings.phy.n - 1)
                mismatch = Signal()
                self.comb += mismatch.eq(converter[j*jesd_settings.phy.n:(j+1)*jesd_settings.phy.n] != data)
                mismatches.append(mismatch)

        # Error count (link clocks with at least one mismatching sample).
        self.sync += [
            If(self.clear,
                self.errors.eq(0)
            ).Elif(self.enable & Reduce("OR", mismatches),
                self.errors.eq(self.errors + 1)
            )
        ]
