#
# Dual-source transactionalized FIFO.
#
# SPDX-License-Identifier: BSD-3-Clause

"""
This module contains a transactionalized FIFO with two independent write
sources (a *normal* source and an *urgent* source), a single read side and a
shared backing store.

Unlike :class:`amlib.utils.fifo.TransactionalizedFIFO`, every accepted word is
acknowledged through a standard ``valid``/``ready`` handshake, the two write
sources each own an independent transaction (which can be committed or rolled
back independently), and a configurable amount of storage is permanently
reserved for the urgent source so that an urgent message can always be taken
in even when the normal source has filled the buffer with uncommitted data.
"""

import unittest

from amaranth import Elaboratable, Module, Signal, Array, Mux
from amaranth.hdl.xfrm import DomainRenamer
from amaranth.sim import Simulator


# Source identifiers, used both for the per-source metadata and for the
# :attr:`DualSourceTransactionalFIFO.read_owner` output.
NORMAL = 0
URGENT = 1


class DualSourceTransactionalFIFO(Elaboratable):
    """ Transactionalized FIFO with two independent write sources.

    The FIFO owns ``depth`` physical slots which are shared between the two
    write sources.  Every source has its own write stream (``valid`` /
    ``ready`` / ``data``) and its own transaction control strobes
    (``commit`` / ``discard``).  A word is only *accepted* on a clock edge on
    which both ``valid`` and ``ready`` are asserted, and each accepted word is
    therefore acknowledged individually.  Accepted words stay in a private,
    rollback-able region of their source until that source commits them; only
    committed words become visible on the read side.  Discarding a source only
    removes that source's own uncommitted words and never touches data
    committed by the other source.

    ``urgent_reserved`` slots are always kept available for the urgent source.
    The normal source may use every other slot (including slots that are not
    currently needed by the urgent source), but it can never run the number of
    free slots down to the reservation.  This guarantees that an urgent message
    can always start and finish its transaction while the normal source is in
    the middle of its own transaction.

    The read side is transactionalized as well: words are presented in the
    order in which their transactions completed (the order inside a
    transaction is preserved), speculative reads can be committed (freeing the
    backing slots) or discarded (rewinding the read pointer so that the whole
    transaction can be read again).  A read data handshake is suppressed on an
    edge that carries a ``read_commit``/``read_discard`` strobe; those are
    occasional control events, so sustained one-word-per-cycle read throughput
    is still achieved on the data edges between them.

    Internally, free slots are tracked with a one-hot bitmap (allocation is a
    fixed-priority encoder, so releases and allocations can never alias), each
    source keeps its not-yet-committed words in a position-indexed array, and
    the committed readable words form a separately linked queue.  Keeping the
    uncommitted and committed link storage independent means accepting a new
    word can never corrupt a committed chain the read side is still walking.

    Tying all strobes and the read ``ready`` to ``1`` degrades the core to a
    plain non-transactionalized FIFO; using only the normal port retains the
    single-source transaction semantics of
    :class:`amlib.utils.fifo.TransactionalizedFIFO`.

    Parameters
    ----------
    width: int
        Width, in bits, of every stored word.
    depth: int
        Number of physical slots shared by both write sources.
    urgent_reserved: int
        Number of slots that are always kept available for the urgent source.
        It must be between ``1`` and ``depth``.
    name: str
        Optional name used to prefix internal signals for nicer debug output.
    domain: str
        Clock domain this module operates in.  Defaults to ``"sync"``.

    Write attributes (one set per source)
    -------------------------------------
    write_data_{normal,urgent}: Signal(width), input
        Word to enqueue.  Any value, including real zeros and two identical
        adjacent words, is accepted verbatim.
    write_valid_{normal,urgent}: Signal(), input
        Asserted by the source when ``write_data`` is valid.
    write_ready_{normal,urgent}: Signal(), output
        Asserted by the FIFO when it can accept ``write_data`` at the next
        clock edge.  A word is accepted exactly on edges where ``valid`` and
        ``ready`` are both high.
    write_commit_{normal,urgent}: Signal(), input
        Strobe; publishes all words accepted by this source since its last
        commit/discard so that they become readable.
    write_discard_{normal,urgent}: Signal(), input
        Strobe; rolls back all words accepted by this source since its last
        commit/discard and frees their slots.  A word accepted on the same
        edge belongs to the next transaction and is not affected.

    Read attributes
    ---------------
    read_data: Signal(width), output
        Oldest committed, not-yet-read word.  Valid when :attr:`read_valid`.
    read_owner: Signal(), output
        Source (:data:`NORMAL` or :data:`URGENT`) of :attr:`read_data`.
    read_valid: Signal(), output
        Asserted when a committed word is available to read.
    read_ready: Signal(), input
        A read handshake happens on every edge where :attr:`read_valid` and
        ``read_ready`` are both asserted, advancing to the next word.
    read_commit: Signal(), input
        Strobe; finalizes every speculative read performed since the last read
        commit/discard and frees the backing slots.
    read_discard: Signal(), input
        Strobe; rewinds the read pointer to the word at which the current read
        transaction started, so the same words can be read again.

    Status attributes
    -----------------
    empty: Signal(), output
        Asserted when no committed word is available to read.
    full: Signal(), output
        Asserted when no physical slot is free.
    space_available: Signal(range(0, depth + 1)), output
        Number of currently free physical slots.
    urgent_space_available: Signal(range(0, depth + 1)), output
        Number of words the urgent source can still accept.
    normal_space_available: Signal(range(0, depth + 1)), output
        Number of words the normal source can still accept while honoring the
        urgent reservation.
    """

    def __init__(self, *, width, depth, urgent_reserved=1, name=None,
                 domain="sync"):
        if not (1 <= urgent_reserved <= depth):
            raise ValueError(
                "urgent_reserved must be between 1 and depth "
                f"(got {urgent_reserved} for depth {depth})")

        self.width           = width
        self.depth           = depth
        self.urgent_reserved = urgent_reserved
        self.name            = name or "dualsource_fifo"
        self.domain          = domain

        index_range = range(0, depth + 1)
        # Extra value used as the "null" pointer for singly linked lists.
        self._sentinel = depth

        #
        # Normal write port
        #
        self.write_data_normal    = Signal(width)
        self.write_valid_normal   = Signal()
        self.write_ready_normal   = Signal()
        self.write_commit_normal  = Signal()
        self.write_discard_normal = Signal()

        #
        # Urgent write port
        #
        self.write_data_urgent    = Signal(width)
        self.write_valid_urgent   = Signal()
        self.write_ready_urgent   = Signal()
        self.write_commit_urgent  = Signal()
        self.write_discard_urgent = Signal()

        #
        # Read port
        #
        self.read_data    = Signal(width)
        self.read_owner   = Signal()
        self.read_valid   = Signal()
        self.read_ready   = Signal()
        self.read_commit  = Signal()
        self.read_discard = Signal()

        #
        # Status
        #
        self.empty                  = Signal()
        self.full                   = Signal()
        self.space_available        = Signal(index_range)
        self.urgent_space_available = Signal(index_range)
        self.normal_space_available = Signal(index_range)

    def elaborate(self, platform):
        m = Module()
        depth    = self.depth
        width    = self.width
        reserved = self.urgent_reserved
        sentinel = self._sentinel
        irange   = range(0, depth + 1)
        prefix   = self.name

        def slots(bits, name):
            return Array(
                Signal(bits, name=f"{prefix}_{name}_{i}")
                for i in range(depth))

        # Per-slot data and ownership.  Two independent link domains:
        #   commit_next  -> committed read queue (oldest -> newest)
        # Uncommitted words are kept in position-indexed arrays instead of a
        # linked list, so there is never a same-edge link timing hazard.
        slot_busy   = slots(1,      "busy")
        slot_owner  = slots(1,      "owner")
        commit_next = slots(irange, "commit_next")
        slot_data   = slots(width,  "data")

        # Free-slot bitmap: slot_free[i] is high exactly when slot i is free.
        # A bitmap cannot alias or wrap the way an indexed free ring can, so
        # allocating and releasing slots never corrupt each other.
        slot_free = Array(
            Signal(1, init=1, name=f"{prefix}_free_{i}")
            for i in range(depth))
        free_count = Signal(irange, init=depth)

        # Per-source uncommitted slot arrays, oldest at index 0.
        uc_slots = [slots(irange, f"uc_{s}") for s in ("n", "u")]
        uc_count = [Signal(irange, init=0, name=f"{prefix}_uc_count_{s}")
                    for s in (NORMAL, URGENT)]

        # Committed read queue pointers plus read-transaction bookkeeping.
        commit_head     = Signal(irange, init=sentinel)
        commit_tail     = Signal(irange, init=sentinel)
        rd_checkpoint   = Signal(irange, init=sentinel)
        rd_count        = Signal(irange, init=0)  # readable (not spec-read)
        spec_count      = Signal(irange, init=0)  # speculatively read
        committed_total = Signal(irange, init=0)  # all committed slots

        # ----------------------------- events -----------------------------
        ev_write_n = Signal(); ev_write_u = Signal()
        ev_commit_n = Signal(); ev_commit_u = Signal()
        ev_discard_n = Signal(); ev_discard_u = Signal()
        ev_read = Signal(); ev_rcommit = Signal(); ev_rdiscard = Signal()

        normal_quota = Signal(irange)
        m.d.comb += normal_quota.eq(
            Mux(free_count > reserved, free_count - reserved, 0))

        m.d.comb += [
            self.write_ready_urgent.eq(free_count >= 1),
            self.write_ready_normal.eq(normal_quota - ev_write_u >= 1),
            self.urgent_space_available.eq(free_count),
            self.normal_space_available.eq(normal_quota),
            self.space_available.eq(free_count),
            self.full.eq(free_count == 0),
            self.empty.eq(rd_count == 0),
            self.read_valid.eq(rd_count != 0),

            ev_write_n.eq(self.write_valid_normal & self.write_ready_normal),
            ev_write_u.eq(self.write_valid_urgent & self.write_ready_urgent),
            ev_commit_n.eq(self.write_commit_normal),
            ev_commit_u.eq(self.write_commit_urgent),
            ev_discard_n.eq(self.write_discard_normal),
            ev_discard_u.eq(self.write_discard_urgent),
            ev_read.eq(self.read_valid & self.read_ready),
            ev_rcommit.eq(self.read_commit & (spec_count != 0)),
            ev_rdiscard.eq(self.read_discard & (spec_count != 0)),
        ]
        # Raw read control strobes, used to suppress data handshakes even when
        # the strobe has no speculative words to act on.
        raw_rcommit = self.read_commit
        raw_rdiscard = self.read_discard

        # Allocate from the free bitmap with a fixed-priority encoder.  Urgent
        # always receives the lowest-numbered free slot; normal receives the
        # next free slot when both sources allocate on the same edge.  Each
        # slot's free-prefix count is a purely combinational constant derived
        # from the bitmap, so there is no sequential dependency chain.
        free_prefix = [0] * depth
        for i in range(1, depth):
            free_prefix[i] = free_prefix[i - 1] + slot_free[i - 1]

        def slot_with_rank(rank):
            result = Signal(irange, init=sentinel)
            for i in range(depth):
                with m.If(slot_free[i] & (free_prefix[i] == rank)):
                    m.d.comb += result.eq(i)
            return result

        idx_u = slot_with_rank(0)
        idx_n = slot_with_rank(1)

        # Words each source publishes this edge (old accepted + same-edge).
        commit_count_u = Signal(irange)
        commit_count_n = Signal(irange)
        m.d.comb += [
            commit_count_u.eq(Mux(ev_commit_u,
                                  uc_count[URGENT] + ev_write_u, 0)),
            commit_count_n.eq(Mux(ev_commit_n,
                                  uc_count[NORMAL] + ev_write_n, 0)),
        ]
        new_committed = commit_count_u + commit_count_n

        # ------------------------- free bitmap accounting -----------------
        pop_count = ev_write_n + ev_write_u
        effective_rcommit = ev_rcommit & ~ev_rdiscard
        rcommit_push = Mux(effective_rcommit, spec_count, 0)
        # A same-edge commit wins over a same-source discard, so a discard
        # only returns slots when no commit is happening for that source.
        discard_push = (
            Mux(ev_discard_u & ~ev_commit_u & (uc_count[URGENT] != 0),
                uc_count[URGENT], 0)
            + Mux(ev_discard_n & ~ev_commit_n & (uc_count[NORMAL] != 0),
                  uc_count[NORMAL], 0))
        push_count = rcommit_push + discard_push

        m.d.sync += free_count.eq(free_count - pop_count + push_count)

        # ------------------ per-source write side ------------------------
        for source, ev_write, ev_commit, ev_discard, data_port, idx in (
                (URGENT, ev_write_u, ev_commit_u, ev_discard_u,
                 self.write_data_urgent, idx_u),
                (NORMAL, ev_write_n, ev_commit_n, ev_discard_n,
                 self.write_data_normal, idx_n)):
            arr   = uc_slots[source]
            count = uc_count[source]
            # A write restarts the list when it is empty or the previous
            # transaction is being discarded.  A simultaneous commit wins, so in
            # that case the new word is appended to the chain being published.
            write_restarts = (count == 0) | (ev_discard & ~ev_commit)
            write_position = Mux(write_restarts, 0, count)

            with m.If(ev_write):
                m.d.sync += [
                    slot_busy[idx].eq(1),
                    slot_free[idx].eq(0),
                    slot_owner[idx].eq(source),
                    slot_data[idx].eq(data_port),
                    arr[write_position].eq(idx),
                ]

            # Discard releases the previously accepted words only.  A commit
            # on the same edge takes priority and publishes them instead, so the
            # discard must not free anything in that case.
            with m.If(ev_discard & ~ev_commit & (count != 0)):
                for k in range(depth):
                    with m.If(k < count):
                        m.d.sync += [
                            slot_busy[arr[k]].eq(0),
                            slot_free[arr[k]].eq(1),
                        ]

            # Next uncommitted count.  A same-edge write survives a discard as
            # the first word of the next transaction; a same-edge commit
            # publishes it, leaving the list empty.
            # Commit takes priority over discard when both strobes coincide.
            with m.If(ev_write & ev_commit):
                # The same-edge word is published, so nothing stays uncommitted.
                m.d.sync += count.eq(0)
            with m.Elif(ev_write & ev_discard):
                # The same-edge word opens the next transaction.
                m.d.sync += count.eq(1)
            with m.Elif(ev_commit | ev_discard):
                m.d.sync += count.eq(0)
            with m.Elif(ev_write):
                m.d.sync += count.eq(count + 1)

        # ------------- build committed links and splice ------------------
        # For each source, link its published slots in order using the stable
        # uc_slots array and append the same-edge slot as the terminating tail.
        chain_head = [Signal(irange), Signal(irange)]
        chain_tail = [Signal(irange), Signal(irange)]
        # Safe index of the last currently accepted uncommitted word.
        last_idx_u = Mux(uc_count[URGENT] == 0, 0, uc_count[URGENT] - 1)
        last_idx_n = Mux(uc_count[NORMAL] == 0, 0, uc_count[NORMAL] - 1)
        m.d.comb += [
            chain_head[URGENT].eq(
                Mux(uc_count[URGENT] == 0, idx_u, uc_slots[URGENT][0])),
            chain_tail[URGENT].eq(
                Mux(ev_write_u, idx_u, uc_slots[URGENT][last_idx_u])),
            chain_head[NORMAL].eq(
                Mux(uc_count[NORMAL] == 0, idx_n, uc_slots[NORMAL][0])),
            chain_tail[NORMAL].eq(
                Mux(ev_write_n, idx_n, uc_slots[NORMAL][last_idx_n])),
        ]

        for source, ev_commit, ev_write, same_idx in (
                (URGENT, ev_commit_u, ev_write_u, idx_u),
                (NORMAL, ev_commit_n, ev_write_n, idx_n)):
            arr   = uc_slots[source]
            count = uc_count[source]
            with m.If(ev_commit):
                # Links among the previously accepted words.  The owner guard
                # ensures a stale array entry left over from an earlier
                # transaction can never corrupt another source's chain.
                for k in range(depth - 1):
                    with m.If((k + 1 < count)
                              & (slot_owner[arr[k]] == source)
                              & (slot_owner[arr[k + 1]] == source)):
                        m.d.sync += commit_next[arr[k]].eq(arr[k + 1])
                # Link the last accepted word to the same-edge slot, or end it.
                with m.If((count != 0) & (slot_owner[arr[count - 1]] == source)):
                    with m.If(ev_write):
                        m.d.sync += commit_next[arr[count - 1]].eq(same_idx)
                    with m.Else():
                        m.d.sync += commit_next[arr[count - 1]].eq(sentinel)
                # The same-edge slot terminates the published chain.
                with m.If(ev_write):
                    m.d.sync += commit_next[same_idx].eq(sentinel)

        # Whether the previously committed queue is empty once this edge's read
        # commit (if any) has released its speculative slots.  This decides
        # whether a newly published chain starts the queue or is appended.
        old_queue_cleared = (
            committed_total == Mux(effective_rcommit, spec_count, 0))
        # The urgent chain starts a fresh queue when nothing readable remains.
        urgent_starts_fresh = old_queue_cleared

        # Urgent is appended first.
        with m.If(ev_commit_u & (commit_count_u != 0)):
            with m.If(urgent_starts_fresh):
                m.d.sync += commit_head.eq(chain_head[URGENT])
            with m.Else():
                m.d.sync += commit_next[commit_tail].eq(chain_head[URGENT])
            m.d.sync += commit_tail.eq(chain_tail[URGENT])

        normal_anchor = Mux(ev_commit_u & (commit_count_u != 0),
                            chain_tail[URGENT], commit_tail)
        # Normal starts the queue only if the old queue cleared and urgent did
        # not just publish the first chain.
        normal_empty = (old_queue_cleared
                        & ~(ev_commit_u & (commit_count_u != 0)))
        with m.If(ev_commit_n & (commit_count_n != 0)):
            with m.If(normal_empty):
                m.d.sync += commit_head.eq(chain_head[NORMAL])
            with m.Else():
                m.d.sync += commit_next[normal_anchor].eq(chain_head[NORMAL])
            m.d.sync += commit_tail.eq(chain_tail[NORMAL])

        # ----------------------------- read side --------------------------
        m.d.comb += [
            self.read_data.eq(slot_data[commit_head]),
            self.read_owner.eq(slot_owner[commit_head]),
        ]
        # Data handshakes are suppressed on any raw read control-strobe edge,
        # even when that strobe has no speculative words to act on, removing
        # every same-edge read/control corner case.
        do_read = ev_read & ~raw_rdiscard & ~raw_rcommit
        head_next = commit_next[commit_head]

        # Re-anchor condition: the head was parked at the sentinel and a
        # non-empty set of words is committed on this edge.
        re_anchor = ((commit_head == sentinel) & (new_committed != 0)
                     & ~ev_rdiscard)

        # The first slot of the newly committed chain on this edge.
        re_anchor_slot = Signal(irange)
        m.d.comb += re_anchor_slot.eq(
            Mux(ev_commit_u & (commit_count_u != 0),
                chain_head[URGENT], chain_head[NORMAL]))

        # Single prioritized update chain for every read-side register, so no
        # register is driven from more than one branch.
        with m.If(ev_rdiscard):
            m.d.sync += [commit_head.eq(rd_checkpoint), spec_count.eq(0)]
        with m.Elif(re_anchor):
            with m.If(do_read):
                # Present and immediately consume the first new word.
                m.d.sync += [
                    commit_head.eq(commit_next[re_anchor_slot]),
                    rd_checkpoint.eq(re_anchor_slot),
                    spec_count.eq(1),
                ]
            with m.Else():
                # Park on the first new word.
                m.d.sync += commit_head.eq(re_anchor_slot)
                with m.If(ev_rcommit):
                    # A same-edge read commit closes the previous read
                    # transaction: start fresh at the newly committed chain.
                    m.d.sync += [
                        spec_count.eq(0),
                        rd_checkpoint.eq(re_anchor_slot),
                    ]
                with m.Elif(spec_count == 0):
                    m.d.sync += rd_checkpoint.eq(re_anchor_slot)
        with m.Elif(ev_rcommit):
            m.d.sync += [rd_checkpoint.eq(commit_head), spec_count.eq(0)]
        with m.Elif(do_read):
            # When this read consumes the last word of the existing queue and
            # new words are committed on the same edge, continue into the newly
            # committed chain instead of parking at the sentinel.
            continue_to_new = (
                (head_next == sentinel) & (new_committed != 0))
            with m.If(continue_to_new):
                # The current handshake consumed the last old word; the next
                # word to present is the head of the newly committed chain.
                m.d.sync += commit_head.eq(re_anchor_slot)
            with m.Else():
                m.d.sync += commit_head.eq(head_next)
            with m.If(spec_count == 0):
                m.d.sync += [rd_checkpoint.eq(commit_head), spec_count.eq(1)]
            with m.Else():
                m.d.sync += spec_count.eq(spec_count + 1)

        # A read commit draining the queue parks the tail.
        queue_emptied = (effective_rcommit & (new_committed == 0)
                         & (committed_total == spec_count))
        with m.If(queue_emptied):
            m.d.sync += [commit_head.eq(sentinel), commit_tail.eq(sentinel)]

        m.d.sync += rd_count.eq(
            rd_count + new_committed
            + Mux(ev_rdiscard, spec_count, 0) - do_read)
        m.d.sync += committed_total.eq(
            committed_total + new_committed
            - Mux(effective_rcommit, spec_count, 0))

        # Read commit releases the speculative slots via commit_next links,
        # marking each one free in the bitmap.
        with m.If(effective_rcommit):
            released = rd_checkpoint
            for k in range(depth):
                with m.If(k < spec_count):
                    m.d.sync += [
                        slot_busy[released].eq(0),
                        slot_free[released].eq(1),
                    ]
                    released = commit_next[released]

        if self.domain != "sync":
            m = DomainRenamer({"sync": self.domain})(m)

        return m


# ---------------------------------------------------------------------------
# Tests.  These use the modern (amaranth 0.5) asynchronous ``add_testbench``
# API directly rather than the deprecated ``add_sync_process`` generator API,
# so every ``ctx.tick()`` has exact one-edge semantics.
# ---------------------------------------------------------------------------
def _async_test(coro):
    """ Decorator turning an ``async def test_*(self, ctx)`` into a unittest.

    ``add_testbench`` only passes the simulation context, so the bound method
    is looked up by name at run time and invoked with that single argument.
    """
    name = coro.__name__

    def runner(self):
        async def bench(ctx):
            await coro(self, ctx)
        sim = Simulator(self.dut)
        sim.add_clock(1 / 100e6)
        sim.add_testbench(bench)
        sim.run()
    runner.__name__ = name
    return runner


class _FIFOTestBase(unittest.TestCase):
    DEPTH = 3
    RESERVED = 1
    HANDSHAKE_TIMEOUT = 200

    def setUp(self):
        self.dut = DualSourceTransactionalFIFO(
            width=8, depth=self.DEPTH, urgent_reserved=self.RESERVED)

    async def _init(self, ctx):
        dut = self.dut
        for signal in (dut.write_valid_normal, dut.write_valid_urgent,
                       dut.write_commit_normal, dut.write_discard_normal,
                       dut.write_commit_urgent, dut.write_discard_urgent,
                       dut.read_ready, dut.read_commit, dut.read_discard):
            ctx.set(signal, 0)
        await ctx.tick()

    async def _write(self, ctx, valid, ready, data, value):
        ctx.set(data, value)
        ctx.set(valid, 1)
        for _ in range(self.HANDSHAKE_TIMEOUT):
            if ctx.get(ready):
                break
            await ctx.tick()
        else:
            self.fail("write handshake timed out")
        await ctx.tick()
        ctx.set(valid, 0)

    async def write_normal(self, ctx, value):
        await self._write(ctx, self.dut.write_valid_normal,
                          self.dut.write_ready_normal,
                          self.dut.write_data_normal, value)

    async def write_urgent(self, ctx, value):
        await self._write(ctx, self.dut.write_valid_urgent,
                          self.dut.write_ready_urgent,
                          self.dut.write_data_urgent, value)

    async def read_word(self, ctx):
        dut = self.dut
        ctx.set(dut.read_ready, 1)
        for _ in range(self.HANDSHAKE_TIMEOUT):
            if ctx.get(dut.read_valid):
                break
            await ctx.tick()
        else:
            self.fail("read handshake timed out")
        value = ctx.get(dut.read_data)
        owner = ctx.get(dut.read_owner)
        await ctx.tick()
        ctx.set(dut.read_ready, 0)
        return value, owner

    async def strobe(self, ctx, signal):
        ctx.set(signal, 1)
        await ctx.tick()
        ctx.set(signal, 0)
        # The strobe takes effect on the edge above; wait one more edge so
        # that any following assertion observes the resulting state.
        await ctx.tick()


class DualSourceTransactionalFIFOTest(_FIFOTestBase):
    """ Scenarios required by the specification, depth == 3. """

    @_async_test
    async def test_reservation_lets_urgent_in_while_normal_full(self, ctx):
        dut = self.dut
        await self._init(ctx)
        reserved = self.RESERVED

        # Normal source may only fill depth - reserved slots while the urgent
        # reservation is active; the interface reports full from its point of
        # view even though the read side is still empty.
        for value in (0x10, 0x20):
            await self.write_normal(ctx, value)
        self.assertEqual(ctx.get(dut.space_available), reserved)
        self.assertEqual(ctx.get(dut.normal_space_available), 0)
        self.assertEqual(ctx.get(dut.write_ready_normal), 0)
        self.assertEqual(ctx.get(dut.empty), 1)

        # The urgent message can still be accepted and immediately committed.
        await self.write_urgent(ctx, 0xEE)
        await self.strobe(ctx, dut.write_commit_urgent)
        self.assertEqual(ctx.get(dut.empty), 0)

        # Reading yields the urgent transaction first.
        value, owner = await self.read_word(ctx)
        self.assertEqual((value, owner), (0xEE, URGENT))

        # ... after which the normal source can still commit its own words.
        await self.strobe(ctx, dut.write_commit_normal)
        for expected in (0x10, 0x20):
            value, owner = await self.read_word(ctx)
            self.assertEqual((value, owner), (expected, NORMAL))
        self.assertEqual(ctx.get(dut.empty), 1)

    @_async_test
    async def test_zeros_and_duplicate_words(self, ctx):
        dut = self.dut
        await self._init(ctx)
        # Real zeros and identical adjacent words must be accepted verbatim.
        # Capacity is reclaimed by committing/draining between batches so the
        # reservation for the urgent source is always honored.
        first_batch = (0, 0)
        for value in first_batch:
            await self.write_normal(ctx, value)
        await self.strobe(ctx, dut.write_commit_normal)
        for expected in first_batch:
            value, _ = await self.read_word(ctx)
            self.assertEqual(value, expected)
        await self.strobe(ctx, dut.read_commit)

        second_batch = (0x42, 0x42)
        for value in second_batch:
            await self.write_normal(ctx, value)
        await self.strobe(ctx, dut.write_commit_normal)
        for expected in second_batch:
            value, _ = await self.read_word(ctx)
            self.assertEqual(value, expected)
        await self.strobe(ctx, dut.read_commit)

        # A trailing real zero in its own transaction.
        await self.write_normal(ctx, 0)
        await self.strobe(ctx, dut.write_commit_normal)
        value, _ = await self.read_word(ctx)
        self.assertEqual(value, 0)
        await self.strobe(ctx, dut.read_commit)
        self.assertEqual(ctx.get(dut.empty), 1)

    @_async_test
    async def test_independent_transactions_and_discard(self, ctx):
        dut = self.dut
        await self._init(ctx)

        # Normal source holds an uncommitted transaction.
        await self.write_normal(ctx, 0x01)
        await self.write_normal(ctx, 0x02)

        # The urgent source starts and finishes its own transaction using the
        # reserved slot.
        await self.write_urgent(ctx, 0xA1)
        await self.strobe(ctx, dut.write_commit_urgent)

        # The normal source aborts; the urgent result must survive untouched.
        await self.strobe(ctx, dut.write_discard_normal)
        value, owner = await self.read_word(ctx)
        self.assertEqual((value, owner), (0xA1, URGENT))
        self.assertEqual(ctx.get(dut.empty), 1)

        # The two normal slots were returned by the rollback; the urgent word
        # still occupies its slot until the read is committed.
        self.assertEqual(ctx.get(dut.space_available), self.DEPTH - 1)
        await self.strobe(ctx, dut.read_commit)
        self.assertEqual(ctx.get(dut.space_available), self.DEPTH)

        # A fresh normal transaction works after the rollback.
        await self.write_normal(ctx, 0x07)
        await self.strobe(ctx, dut.write_commit_normal)
        value, owner = await self.read_word(ctx)
        self.assertEqual((value, owner), (0x07, NORMAL))

    @_async_test
    async def test_normal_uses_free_capacity_when_urgent_idle(self, ctx):
        dut = self.dut
        await self._init(ctx)
        self.assertEqual(ctx.get(dut.normal_space_available),
                         self.DEPTH - self.RESERVED)
        self.assertEqual(ctx.get(dut.urgent_space_available), self.DEPTH)

        # Normal may use all non-reserved slots while urgent is idle.
        for value in (0x01, 0x02):
            await self.write_normal(ctx, value)
        self.assertEqual(ctx.get(dut.normal_space_available), 0)
        self.assertEqual(ctx.get(dut.write_ready_normal), 0)

        # Once urgent holds a slot, normal may borrow that extra capacity and
        # together they fill the whole store.
        await self.write_urgent(ctx, 0x55)
        self.assertEqual(ctx.get(dut.full), 1)
        self.assertEqual(ctx.get(dut.write_ready_normal), 0)
        self.assertEqual(ctx.get(dut.write_ready_urgent), 0)

    @_async_test
    async def test_read_completion_order_and_rewind(self, ctx):
        dut = self.dut
        await self._init(ctx)

        await self.write_normal(ctx, 1)
        await self.write_normal(ctx, 2)
        await self.strobe(ctx, dut.write_commit_normal)

        await self.write_urgent(ctx, 9)
        await self.strobe(ctx, dut.write_commit_urgent)

        expected_sequence = ((1, NORMAL), (2, NORMAL), (9, URGENT))
        # Speculatively read every word in completion order.
        for expected, expected_owner in expected_sequence:
            value, owner = await self.read_word(ctx)
            self.assertEqual((value, owner), (expected, expected_owner))

        # Discard the read: the same transaction becomes readable again.
        await self.strobe(ctx, dut.read_discard)
        for expected, expected_owner in expected_sequence:
            value, owner = await self.read_word(ctx)
            self.assertEqual((value, owner), (expected, expected_owner))

        # Committing frees the backing slots and empties the FIFO.
        await self.strobe(ctx, dut.read_commit)
        self.assertEqual(ctx.get(dut.empty), 1)
        self.assertEqual(ctx.get(dut.space_available), self.DEPTH)

    @_async_test
    async def test_partial_read_commit_then_discard(self, ctx):
        dut = self.dut
        await self._init(ctx)
        for value in (1, 2):
            await self.write_normal(ctx, value)
        await self.strobe(ctx, dut.write_commit_normal)

        v, _ = await self.read_word(ctx)
        self.assertEqual(v, 1)
        await self.strobe(ctx, dut.read_commit)
        # One of the two occupied slots is released; the third was already free.
        self.assertEqual(ctx.get(dut.space_available), 2)

        v, _ = await self.read_word(ctx)
        self.assertEqual(v, 2)
        await self.strobe(ctx, dut.read_discard)
        # Word 2 starts the new read transaction and reappears after rewind.
        value, _ = await self.read_word(ctx)
        self.assertEqual(value, 2)
        await self.strobe(ctx, dut.read_commit)
        self.assertEqual(ctx.get(dut.empty), 1)

    @_async_test
    async def test_same_cycle_write_discard(self, ctx):
        dut = self.dut
        await self._init(ctx)
        await self.write_normal(ctx, 0x11)

        # Accept a new word and roll back the old transaction in one cycle.
        ctx.set(dut.write_data_normal, 0x33)
        ctx.set(dut.write_valid_normal, 1)
        ctx.set(dut.write_discard_normal, 1)
        self.assertEqual(ctx.get(dut.write_ready_normal), 1)
        await ctx.tick()
        ctx.set(dut.write_valid_normal, 0)
        ctx.set(dut.write_discard_normal, 0)
        await ctx.tick()

        # Only the new word belongs to the next transaction.
        await self.strobe(ctx, dut.write_commit_normal)
        value, owner = await self.read_word(ctx)
        self.assertEqual((value, owner), (0x33, NORMAL))
        self.assertEqual(ctx.get(dut.empty), 1)
        # The word still occupies its slot until the read is committed.
        self.assertEqual(ctx.get(dut.space_available), self.DEPTH - 1)
        await self.strobe(ctx, dut.read_commit)
        self.assertEqual(ctx.get(dut.space_available), self.DEPTH)

    @_async_test
    async def test_same_cycle_discard_with_other_source_write(self, ctx):
        dut = self.dut
        await self._init(ctx)
        await self.write_normal(ctx, 0x11)
        await self.write_normal(ctx, 0x22)

        # Normal rollback while the urgent source takes a slot on the same
        # edge; no storage collision and independent ownership.
        ctx.set(dut.write_data_urgent, 0xE1)
        ctx.set(dut.write_valid_urgent, 1)
        ctx.set(dut.write_discard_normal, 1)
        self.assertEqual(ctx.get(dut.write_ready_urgent), 1)
        await ctx.tick()
        ctx.set(dut.write_valid_urgent, 0)
        ctx.set(dut.write_discard_normal, 0)
        await ctx.tick()

        await self.strobe(ctx, dut.write_commit_urgent)
        value, owner = await self.read_word(ctx)
        self.assertEqual((value, owner), (0xE1, URGENT))
        # The urgent word still occupies its slot until the read is committed.
        self.assertEqual(ctx.get(dut.space_available), self.DEPTH - 1)
        await self.strobe(ctx, dut.read_commit)
        self.assertEqual(ctx.get(dut.space_available), self.DEPTH)


class DualSourceTransactionalFIFOWrapTest(_FIFOTestBase):
    """ Physical storage wraparound and throughput, depth == 5. """

    DEPTH = 5
    RESERVED = 1

    @_async_test
    async def test_wraparound_repeated_fill_drain(self, ctx):
        dut = self.dut
        await self._init(ctx)
        for round_index in range(3):
            base = round_index * 0x10
            # Normal fills the non-reserved slots, urgent takes the last one.
            for value in range(base + 1, base + self.DEPTH):
                await self.write_normal(ctx, value)
            await self.write_urgent(ctx, base + self.DEPTH)
            self.assertEqual(ctx.get(dut.full), 1)

            await self.strobe(ctx, dut.write_commit_normal)
            await self.strobe(ctx, dut.write_commit_urgent)

            for expected in range(base + 1, base + self.DEPTH + 1):
                value, _ = await self.read_word(ctx)
                self.assertEqual(value, expected)
            await self.strobe(ctx, dut.read_commit)
            self.assertEqual(ctx.get(dut.empty), 1)
            self.assertEqual(ctx.get(dut.space_available), self.DEPTH)

    @_async_test
    async def test_throughput_one_word_per_cycle(self, ctx):
        dut = self.dut
        await self._init(ctx)
        # Back-to-back writes and reads: one word per cycle with no wait
        # states while there is no storage conflict.
        payload = [0xA0 + i for i in range(self.DEPTH)]
        for value in payload:
            ctx.set(dut.write_data_urgent, value)
            ctx.set(dut.write_valid_urgent, 1)
            self.assertEqual(ctx.get(dut.write_ready_urgent), 1)
            await ctx.tick()
        ctx.set(dut.write_valid_urgent, 0)
        await self.strobe(ctx, dut.write_commit_urgent)

        received = []
        for _ in payload:
            ctx.set(dut.read_ready, 1)
            self.assertEqual(ctx.get(dut.read_valid), 1)
            received.append(ctx.get(dut.read_data))
            await ctx.tick()
        ctx.set(dut.read_ready, 0)
        self.assertEqual(received, payload)
        await self.strobe(ctx, dut.read_commit)

    @_async_test
    async def test_continuous_urgent_then_normal_resumes(self, ctx):
        dut = self.dut
        # Saturate with urgent traffic first.
        for value in (1, 2, 3, 4, 5):
            await self.write_urgent(ctx, value)
        self.assertEqual(ctx.get(dut.write_ready_urgent), 0)
        await self.strobe(ctx, dut.write_commit_urgent)
        for _ in range(5):
            await self.read_word(ctx)
        await self.strobe(ctx, dut.read_commit)

        # Once the urgent quota is freed, normal traffic flows again up to its
        # reservation-limited quota (depth - reserved == 4 words).
        normal_payload = (6, 7, 8, 9)
        for value in normal_payload:
            await self.write_normal(ctx, value)
        self.assertEqual(ctx.get(dut.normal_space_available), 0)
        self.assertEqual(ctx.get(dut.write_ready_normal), 0)
        await self.strobe(ctx, dut.write_commit_normal)
        for expected in normal_payload:
            value, owner = await self.read_word(ctx)
            self.assertEqual((value, owner), (expected, NORMAL))
        # After the read commits, the urgent reservation is available again.
        await self.strobe(ctx, dut.read_commit)
        await self.write_urgent(ctx, 0xF0)
        self.assertEqual(ctx.get(dut.write_ready_urgent), 1)

    @_async_test
    async def test_identical_words_across_commits(self, ctx):
        dut = self.dut
        await self._init(ctx)
        await self.write_normal(ctx, 0x5A)
        await self.strobe(ctx, dut.write_commit_normal)
        await self.write_normal(ctx, 0x5A)
        await self.strobe(ctx, dut.write_commit_normal)
        first, _ = await self.read_word(ctx)
        second, _ = await self.read_word(ctx)
        self.assertEqual((first, second), (0x5A, 0x5A))

    @_async_test
    async def test_legacy_single_source_semantics(self, ctx):
        dut = self.dut
        await self._init(ctx)
        # Only the normal port is used; commit/discard behave like the legacy
        # single-source transactionalized FIFO, including read rollback.
        for value in (0x01, 0x02, 0x03, 0x04):
            await self.write_normal(ctx, value)
        await self.strobe(ctx, dut.write_discard_normal)
        self.assertEqual(ctx.get(dut.space_available), self.DEPTH)
        self.assertEqual(ctx.get(dut.empty), 1)

        await self.write_normal(ctx, 0x77)
        await self.strobe(ctx, dut.write_commit_normal)
        value, owner = await self.read_word(ctx)
        self.assertEqual((value, owner), (0x77, NORMAL))
        await self.strobe(ctx, dut.read_discard)
        value, owner = await self.read_word(ctx)
        self.assertEqual((value, owner), (0x77, NORMAL))
        await self.strobe(ctx, dut.read_commit)


if __name__ == "__main__":
    unittest.main()

