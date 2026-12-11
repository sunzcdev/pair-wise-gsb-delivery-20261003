#  This file is part of the myhdl library, a Python package for using
#  Python as a Hardware Description Language.
#
#  Copyright (C) 2026 MyHDL contributors
#
#  The myhdl library is free software; you can redistribute it and/or
#  modify it under the terms of the GNU Lesser General Public License as
#  published by the Free Software Foundation; either version 2.1 of the
#  License, or (at your option) any later version.
#
#  This library is distributed in the hope that it will be useful, but
#  WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
#  Lesser General Public License for more details.
#
#  You should have received a copy of the GNU Lesser General Public
#  License along with this library; if not, write to the Free Software
#  Foundation, Inc., 59 Temple Place, Suite 330, Boston, MA 02111-1307 USA

"""Independent parallel lane range search with per-lane result and progress.

The conversion story behind this module is a nested loop with an early
``break`` inside an outer loop over independent groups ("lanes")::

    for lane in range(lanes):
        if lane_en[lane]:
            for index in range(max_len):
                if index == limit[lane]:
                    break
                result[lane] = data[start[lane] + index]

When several lanes happen to return the same value, a single packed output
cannot show which lane finished its own range for real and which still has
positions left.  Each lane therefore needs its own *result*, its own *actually
searched extent* and its own *termination reason*, and an early stop in one
lane must never change the accepted input or remaining range of another lane.

This module provides two opt-in building blocks:

* :func:`lane_search_comb` is the pure combinational parallel search core.
  Every lane scans its own contiguous range ``[start[lane],
  start[lane] + length[lane])`` of the per-position legality bitmap ``legal``
  in the same evaluation.  The lanes are unrolled by the Verilog converter
  into independent loop bodies: there is no global multi-cycle wait and the
  hardware grows only with the configured number of lanes and span.

* :func:`lane_search` is the clocked, registered version.  A per-lane request
  strobe ``req[lane]`` accepts the current range descriptors at a rising clock
  edge; the search is evaluated in that same edge and the per-lane result,
  searched extent, reason and acceptance ordinal are stored in disjoint
  registers.  Those slots stay stable across arbitrarily many cycles without
  a new request (the result remains readable while a consumer is not reading)
  and each lane can accept its next range independently without touching the
  state of the other lanes.

For every lane the interface exposes four independently readable facts:

``result_valid[lane]`` / ``found[lane]`` (one bit)
    Set when the lane stopped at its *first* legal position
    (``SEARCH_FOUND``).  It is the lane's own "returned one" even when two
    lanes produce identical positions or values.

``hit_pos`` field ``lane`` (``pos_w`` bits)
    The global position of the first legal candidate found.  Zero for lanes
    that did not find a legal position.

``checked`` field ``lane`` (``len_w`` bits)
    The number of positions actually examined before termination.  Together
    with the sampled ``start`` this reconstructs the real searched interval
    ``[start, start + checked)``; it is exactly ``length`` for a complete
    range with no hit and zero for an empty range.

``cut_pos`` field ``lane`` (``pos_w`` bits)
    The exclusive end of the actually searched interval, i.e.
    ``start + checked``: the limit position at which the lane ended.

``reason`` field ``lane`` (two bits)
    One of :data:`SEARCH_IDLE`, :data:`SEARCH_FOUND`,
    :data:`SEARCH_LIMIT` and :data:`SEARCH_EMPTY`, so a reader can tell the
    true termination cause instead of inferring it from an equal data value.

``seq`` field ``lane`` (``id_width`` bits, clocked block only)
    One-based acceptance ordinal for that lane: the number of ranges it has
    accepted so far (the first request leaves 1 in the field), incremented on
    every ``req[lane]`` and wrapped modulo ``2 ** id_width``.  The storage is
    a :class:`~myhdl.modbv.modbv` vector and the update is explicitly masked,
    so a long run never raises a bounds error in the Python simulator and the
    generated Verilog wraps naturally.

The existing plain single-range loop patterns (for example
``myhdl.test.conversion.toVerilog.test_loops`` and the ``early_loop``
reproducer used by the case evidence) are untouched; this module only adds
the new opt-in components and their constants.
"""

from myhdl._Signal import Signal
from myhdl._intbv import intbv
from myhdl._modbv import modbv
from myhdl._always import always
from myhdl._always_comb import always_comb
from myhdl._block import block

#: Lane has no settled search result yet (clocked slot after reset).
SEARCH_IDLE = 0
#: The lane found its first legal position and stopped early.
SEARCH_FOUND = 1
#: The lane examined its whole requested range without a legal position.
SEARCH_LIMIT = 2
#: The lane was accepted with a zero-length range; nothing could be checked.
SEARCH_EMPTY = 3

#: Number of bits per lane in the packed ``reason`` vector.
REASON_WIDTH = 2


def lane_field_widths(space=8, max_len=4, id_width=4):
    """Return the packed field widths used by the lane search interfaces.

    ``pos_w`` covers global positions ``0 .. space - 1`` *and* the exclusive
    searched end ``start + checked`` which may equal ``space``, so it is
    ``space.bit_length()`` (for ``space`` a power of two this is one bit wider
    than the maximum index).  ``len_w`` covers lengths and checked counts
    ``0 .. max_len``.  ``reason_w`` is fixed at two bits and ``id_w`` is the
    per-lane acceptance-ordinal width.
    """
    pos_w = max(1, int(space).bit_length())
    len_w = max(1, int(max_len).bit_length())
    return pos_w, len_w, REASON_WIDTH, int(id_width)


def make_lane_search_comb_signals(lanes=2, space=8, max_len=4):
    """Create the signal bundle for :func:`lane_search_comb`.

    The returned dictionary holds every port signal.  Descriptor and status
    vectors pack one fixed-width field per lane in lane order.
    """
    lanes = int(lanes)
    pos_w, len_w, reason_w, _ = lane_field_widths(space, max_len)
    return {
        "lane_en": Signal(intbv(0)[lanes:]),
        "start": Signal(intbv(0)[lanes * pos_w:]),
        "length": Signal(intbv(0)[lanes * len_w:]),
        "legal": Signal(intbv(0)[int(space):]),
        "found": Signal(intbv(0)[lanes:]),
        "hit_pos": Signal(intbv(0)[lanes * pos_w:]),
        "checked": Signal(intbv(0)[lanes * len_w:]),
        "cut_pos": Signal(intbv(0)[lanes * pos_w:]),
        "reason": Signal(intbv(0)[lanes * reason_w:]),
    }


def make_lane_search_signals(lanes=2, space=8, max_len=4, id_width=4):
    """Create the signal bundle for the clocked :func:`lane_search` block."""
    lanes = int(lanes)
    pos_w, len_w, reason_w, id_w = lane_field_widths(space, max_len, id_width)
    return {
        "clk": Signal(bool(0)),
        "rst": Signal(bool(0)),
        "req": Signal(intbv(0)[lanes:]),
        "start": Signal(intbv(0)[lanes * pos_w:]),
        "length": Signal(intbv(0)[lanes * len_w:]),
        "legal": Signal(intbv(0)[int(space):]),
        "result_valid": Signal(intbv(0)[lanes:]),
        "hit_pos": Signal(intbv(0)[lanes * pos_w:]),
        "checked": Signal(intbv(0)[lanes * len_w:]),
        "cut_pos": Signal(intbv(0)[lanes * pos_w:]),
        "reason": Signal(intbv(0)[lanes * reason_w:]),
        "seq": Signal(modbv(0)[lanes * id_w:]),
    }


@block
def lane_search_comb(lane_en, start, length, legal,
                     found, hit_pos, checked, cut_pos, reason,
                     lanes=2, space=8, max_len=4):
    """Combinational parallel search over independently bounded lane ranges.

    Args:
        lane_en: one bit per lane; when low the lane is inactive this
            evaluation and all of its status fields are cleared.
        start: packed ``lanes`` fields of ``pos_w`` bits; field ``lane`` is
            the first global position of that lane's range.
        length: packed ``lanes`` fields of ``len_w`` bits; field ``lane`` is
            the number of contiguous positions in the range.  A zero value
            denotes an empty range.
        legal: ``space``-bit per-position legality bitmap; bit ``p`` is one
            when position ``p`` is a legal candidate.
        found: one bit per lane, set iff the lane found its first legal
            position.
        hit_pos: packed per-lane first legal global position.
        checked: packed per-lane count of examined positions.
        cut_pos: packed per-lane exclusive end of the searched interval.
        reason: packed two-bit per-lane :data:`SEARCH_*` termination code.
        lanes: number of parallel groups (the narrow/wide configuration).
        space: number of addressable positions in ``legal``.
        max_len: maximum supported range length; the generated scan iterates
            this fixed bound and breaks at the runtime per-lane length.

    Returns:
        The single combinational instantiator.
    """
    lanes = int(lanes)
    max_len = int(max_len)
    pos_w, len_w, reason_w, _ = lane_field_widths(space, max_len)

    @always_comb
    def process():
        found.next = 0
        hit_pos.next = 0
        checked.next = 0
        cut_pos.next = 0
        reason.next = 0

        for lane in range(lanes):
            pos_base = lane * pos_w
            len_base = lane * len_w
            reason_base = lane * reason_w

            if lane_en[lane]:
                lo = int(start[pos_base + pos_w:pos_base])
                ln = int(length[len_base + len_w:len_base])

                if ln <= 0:
                    reason.next[reason_base + reason_w:reason_base] = SEARCH_EMPTY
                    cut_pos.next[pos_base + pos_w:pos_base] = lo
                else:
                    code = SEARCH_LIMIT
                    n_checked = 0
                    first_hit = 0

                    for k in range(max_len):
                        if k >= ln:
                            break
                        pos = lo + k
                        n_checked = n_checked + 1
                        if legal[pos]:
                            code = SEARCH_FOUND
                            first_hit = pos
                            break

                    checked.next[len_base + len_w:len_base] = n_checked
                    cut_pos.next[pos_base + pos_w:pos_base] = lo + n_checked
                    hit_pos.next[pos_base + pos_w:pos_base] = first_hit
                    reason.next[reason_base + reason_w:reason_base] = code
                    if code == SEARCH_FOUND:
                        found.next[lane] = 1

    return process


@block
def lane_search(clk, rst, req, start, length, legal,
                result_valid, hit_pos, checked, cut_pos, reason, seq,
                lanes=2, space=8, max_len=4, id_width=4):
    """Clocked multi-lane search with independent held result slots.

    On a rising ``clk`` edge with synchronous ``rst`` high every per-lane
    status register and ordinal is cleared.  Otherwise each lane whose
    ``req[lane]`` bit is high accepts the currently driven ``start``,
    ``length`` and ``legal`` descriptors, runs the bounded first-legal scan in
    that same edge and updates only that lane's disjoint output fields.
    Lanes without a request keep their previous result, searched extent,
    reason and ordinal, so one lane's early finish or new range never changes
    another lane's accepted input or remaining range.  Outputs are ordinary
    registers and therefore remain readable across arbitrary hold windows.

    Args:
        clk: rising-edge clock.
        rst: synchronous active-high reset.
        req: one bit per lane; per-lane accept strobe for a new range.
        start, length, legal: descriptor/legality inputs as in
            :func:`lane_search_comb`.
        result_valid: registered per-lane ``SEARCH_FOUND`` qualification.
        hit_pos, checked, cut_pos, reason: registered per-lane scan facts.
        seq: packed per-lane one-based accepted-range ordinal, wrapped
            modulo ``2 ** id_width``.
        lanes, space, max_len, id_width: configuration widths/counts.

    Returns:
        The single clocked instantiator.
    """
    lanes = int(lanes)
    max_len = int(max_len)
    id_width = int(id_width)
    pos_w, len_w, reason_w, _ = lane_field_widths(space, max_len, id_width)
    seq_mask = (1 << id_width) - 1

    @always(clk.posedge)
    def process():
        if rst:
            result_valid.next = 0
            hit_pos.next = 0
            checked.next = 0
            cut_pos.next = 0
            reason.next = 0
            seq.next = 0
        else:
            for lane in range(lanes):
                if req[lane]:
                    pos_base = lane * pos_w
                    len_base = lane * len_w
                    reason_base = lane * reason_w
                    seq_base = lane * id_width

                    # Initialize in this lane's outer scope so the analyzer
                    # and the generated RTL see a definite value on every
                    # path through the empty/range branches below.
                    code = SEARCH_IDLE
                    n_checked = 0
                    first_hit = 0

                    lo = int(start[pos_base + pos_w:pos_base])
                    ln = int(length[len_base + len_w:len_base])

                    if ln <= 0:
                        code = SEARCH_EMPTY
                    else:
                        code = SEARCH_LIMIT

                        for k in range(max_len):
                            if k >= ln:
                                break
                            pos = lo + k
                            n_checked = n_checked + 1
                            if legal[pos]:
                                code = SEARCH_FOUND
                                first_hit = pos
                                break

                    result_valid.next[lane] = 1 if code == SEARCH_FOUND else 0
                    hit_pos.next[pos_base + pos_w:pos_base] = first_hit
                    checked.next[len_base + len_w:len_base] = n_checked
                    cut_pos.next[pos_base + pos_w:pos_base] = lo + n_checked
                    reason.next[reason_base + reason_w:reason_base] = code
                    seq.next[seq_base + id_width:seq_base] = (
                        int(seq[seq_base + id_width:seq_base]) + 1
                    ) & seq_mask

    return process
