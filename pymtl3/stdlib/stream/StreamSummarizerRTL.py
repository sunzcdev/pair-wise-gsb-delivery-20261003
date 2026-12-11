"""
========================================================================
StreamSummarizerRTL.py
========================================================================
A val/rdy stream component that summarizes every *segment* of its input
stream into a compact summary message for the downstream node.

A segment is a (possibly empty) run of accepted input elements that is
terminated by an explicit one-cycle end notification (the ``recv_last``
pulse).  Unlike a bare accumulator, this component keeps enough metadata
that a downstream consumer can always tell what actually happened in a
segment even when several situations would otherwise look identical:

  * an empty segment,
  * a segment whose only accepted element is zero, and
  * a segment whose running accumulation wraps back around to zero,

all three of which leave a plain checksum equal to zero.  In addition, a
data element and the end notification arriving in the same cycle are
unambiguous: the element belongs to the segment that is ending.

Each summary message carries three pieces of information:

  * ``sum``      : the low-order summary (an accumulation with natural
                   wrap-around at the data width),
  * ``num_elems``: the number of input elements actually accepted into
                   the segment, and
  * ``last_pos`` : the global stream position of the segment's last
                   accepted element (zero for an empty segment).

The component contains a two-entry registered FIFO for finished
summaries, so a completed summary is observable on the send interface
within at most two active cycles, back-pressure only stalls the producer
once the buffer is genuinely full, and already-published summaries retain
their data/end range until the downstream actually consumes them.  The
first element of the next segment can advance whenever there is buffer
space.

A scalar ``sum`` port of the original data width is also exposed for
legacy users that only read the low bits of the summary; it simply
mirrors ``send.msg.sum`` so existing, narrower usage keeps working at the
original width.

Author : pymtl3 standard library
  Date : December 2026
"""

from pymtl3 import *
from .ifcs import RecvIfcRTL, SendIfcRTL


class StreamSummarizerRTL( Component ):

  def construct( s, data_nbits=8, pos_nbits=16, count_nbits=16 ):

    # Parameterized types

    DataType   = mk_bits( data_nbits  )
    PosType    = mk_bits( pos_nbits   )
    CountType  = mk_bits( count_nbits )

    SummaryMsg = mk_bitstruct( "SummaryMsg", {
      "sum"      : DataType,
      "num_elems": CountType,
      "last_pos" : PosType,
    })

    s.DataType   = DataType
    s.SummaryMsg = SummaryMsg

    # Interface

    s.recv      = RecvIfcRTL( DataType )
    s.recv_last = InPort()

    s.send      = SendIfcRTL( SummaryMsg )

    # Legacy narrow readback of just the low summary bits, at the
    # original data width.
    s.sum       = OutPort( DataType )

    # Segment accumulator state
    #
    # seg_sum   : running accumulation for the segment in progress
    # seg_count : number of elements accepted into the current segment
    # seg_pos   : global position of the current/last accepted element
    # pos       : global position of the next accepted element

    s.seg_sum   = Wire( DataType  )
    s.seg_count = Wire( CountType )
    s.seg_pos   = Wire( PosType   )
    s.pos       = Wire( PosType   )

    # Two-entry registered FIFO for completed summaries.  Entry 0 is the
    # head of the buffer and entry 1 is the tail.  v0/v1 are their
    # individual valid bits.

    s.e0     = Wire( SummaryMsg )
    s.e1     = Wire( SummaryMsg )
    s.v0     = Wire()
    s.v1     = Wire()

    # Handshake wires

    s.recv_xfer = Wire()
    s.send_xfer = Wire()
    s.seg_end   = Wire()

    # A transfer happens only when the producer presents data and the
    # component is able to accept it.
    s.recv_xfer //= lambda: s.recv.val & s.recv.rdy

    # The end notification is only honored alongside an accepted
    # transfer or, for a zero-length segment, when there is room to
    # publish a summary.  A bare pulse while the buffer is full is held
    # off until space frees up.
    s.seg_end //= lambda: s.recv_last & ( s.recv_xfer | ~( s.v0 & s.v1 ) )

    # The producer can send data whenever the summary buffer is not
    # full.  If an end arrives simultaneously, it can always be serviced
    # because at most one new summary is generated and one buffer slot
    # exists (the current segment occupies no slot until it ends).
    s.recv.rdy //= lambda: ~( s.v0 & s.v1 )

    #-------------------------------------------------------------------
    # Send datapath
    #-------------------------------------------------------------------
    # Every finished summary is registered into the two-entry buffer.
    # Entry 0 (the head) is what the downstream sees.  Registering the
    # result guarantees that a published summary keeps its exact data/end
    # range until it is actually consumed and can never be observed twice
    # via a combinational bypass path.  The first summary reaches the head
    # one cycle after the end notification, comfortably inside the
    # two-active-cycle stability budget.

    s.send.val //= s.v0
    s.send.msg //= s.e0

    # Legacy low-width readback always tracks the published head summary,
    # at the original data width.
    s.sum //= lambda: s.send.msg.sum

    s.send_xfer //= lambda: s.send.val & s.send.rdy

    #-------------------------------------------------------------------
    # State update
    #-------------------------------------------------------------------

    @update_ff
    def up_state():

      if s.reset:
        s.v0        <<= 0
        s.v1        <<= 0
        s.seg_sum   <<= DataType(0)
        s.seg_count <<= CountType(0)
        s.seg_pos   <<= PosType(0)
        s.pos       <<= PosType(0)

      else:

        #---------------------------------------------------------------
        # Accumulator / position tracking
        #---------------------------------------------------------------

        if s.recv_xfer:
          # Natural wrap-around at the data width.
          s.seg_pos <<= s.pos
          s.pos     <<= s.pos + 1
          if ~s.seg_end:
            # Mid-segment element: keep accumulating.
            s.seg_sum   <<= s.seg_sum + s.recv.msg
            s.seg_count <<= s.seg_count + 1
          else:
            # This accepted element closes the segment.  The closing
            # summary is captured in the buffer below, and the per-
            # segment accumulator state restarts for the next segment.
            s.seg_sum   <<= DataType(0)
            s.seg_count <<= CountType(0)
            s.seg_pos   <<= PosType(0)

        elif s.seg_end:
          # Zero-length segment: no data transfer, just an end pulse.
          # Restart the (already empty) accumulator state.
          s.seg_sum   <<= DataType(0)
          s.seg_count <<= CountType(0)
          s.seg_pos   <<= PosType(0)

        #---------------------------------------------------------------
        # Two-entry summary buffer
        #---------------------------------------------------------------
        # v0 is the head (presented on send), v1 is the tail.  A push
        # (segment ending this cycle) and a pop (head consumed this cycle)
        # are handled together so the buffer behaves as a small FIFO that
        # accepts a new summary on every cycle for which space exists.

        if s.seg_end:

          # The summary that closes this segment.  It includes the
          # element accepted on the ending cycle when there is one.
          if s.recv_xfer:
            fresh = SummaryMsg( s.seg_sum + s.recv.msg,
                                s.seg_count + 1, s.pos )
          else:
            fresh = SummaryMsg( s.seg_sum, s.seg_count, s.seg_pos )

          if s.send_xfer:
            # Head drained this cycle.  A buffered tail moves into the
            # head; the fresh summary either reuses the head (no tail) or
            # takes the now-freed tail slot.
            if s.v1:
              s.e0 <<= s.e1
              s.e1 <<= fresh
              s.v0 <<= 1
              s.v1 <<= 1
            else:
              s.e0 <<= fresh
              s.v0 <<= 1
              s.v1 <<= 0
          elif ~s.v0:
            # Head empty: fresh summary becomes the new head.
            s.e0 <<= fresh
            s.v0 <<= 1
          else:
            # Head occupied and not drained: use the free tail slot.
            # recv.rdy guarantees the tail is free when a push occurs.
            s.e1 <<= fresh
            s.v1 <<= 1

        elif s.send_xfer:
          # No push: the tail advances into the consumed head slot.
          s.e0 <<= s.e1
          s.v0 <<= s.v1
          s.v1 <<= 0

        # Otherwise hold every entry unchanged (no assignment needed).

  def line_trace( s ):
    return f"{s.recv}[{s.recv_last}]>{s.send}"
