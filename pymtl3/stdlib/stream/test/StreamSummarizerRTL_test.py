"""
========================================================================
StreamSummarizerRTL_test.py
========================================================================
Tests for the val/rdy stream summarizer.

The DUT consumes a stream of data elements plus a one-cycle ``last``
notification that terminates a segment, and emits one summary message per
segment.  These tests use an independent Python reference model and drive
the DUT cycle-by-cycle with randomized producer/consumer stalls so that
back-pressure, same-cycle data/end, zero-length segments, zero elements,
and accumulation wrap-around are all exercised.

Author : pymtl3 standard library
  Date : December 2026
"""

import random

import pytest

from pymtl3 import *
from pymtl3.stdlib.stream.StreamSummarizerRTL import StreamSummarizerRTL

#-------------------------------------------------------------------------
# Reference model
#-------------------------------------------------------------------------
# A segment is represented as a list of integer data values.  An empty
# list models a zero-length segment.

def ref_summary( segments, data_nbits ):
  mask = ( 1 << data_nbits ) - 1
  expected = []
  pos = 0
  for seg in segments:
    acc = 0
    for v in seg:
      acc = ( acc + v ) & mask
    n = len( seg )
    last_pos = 0 if n == 0 else pos + n - 1
    expected.append( ( acc, n, last_pos ) )
    pos += n
  return expected

#-------------------------------------------------------------------------
# Cycle-level test driver
#-------------------------------------------------------------------------

def run_dut( data_nbits, segments, src_stall, sink_stall, seed ):
  """Drive the DUT and return the list of observed summary tuples."""

  dut = StreamSummarizerRTL( data_nbits=data_nbits )
  dut.elaborate()
  dut.apply( DefaultPassGroup() )
  dut.sim_reset()

  rng = random.Random( seed )
  mask = ( 1 << data_nbits ) - 1
  DataType = dut.DataType

  # Flatten segments into per-cycle input events.  Each event is
  # (valid, value, last); a zero-length segment is a single event with
  # valid=0, last=1 that must be held until the DUT accepts the end
  # notification.
  events = []
  for seg in segments:
    if not seg:
      events.append( ( 0, 0, 1 ) )
    else:
      for i, v in enumerate( seg ):
        events.append( ( 1, v & mask, 1 if i == len( seg ) - 1 else 0 ) )

  idx = 0
  observed = []
  src_wait = 0
  sink_wait = 0
  max_cycles = 5000

  for _ in range( max_cycles ):

    # Present the current event, holding it (including a zero-length end
    # pulse) until the DUT actually accepts it.  Apply source stalls only
    # between events.
    if idx < len( events ) and src_wait == 0:
      in_val, in_msg, in_last = events[ idx ]
    else:
      in_val, in_msg, in_last = 0, 0, 0

    ordy = 1 if sink_wait == 0 else 0

    dut.recv.val  @= in_val
    dut.recv.msg  @= DataType( in_msg )
    dut.recv_last @= in_last
    dut.send.rdy  @= ordy

    dut.sim_eval_combinational()

    rdy      = int( dut.recv.rdy )
    send_val = int( dut.send.val )

    # Capture a consumed summary.
    if send_val and ordy:
      m = dut.send.msg
      observed.append( ( int( m.sum ), int( m.num_elems ),
                         int( m.last_pos ) ) )

    # Determine whether the presented event is accepted this cycle.
    accepted = False
    if idx < len( events ) and src_wait == 0:
      ev = events[ idx ]
      if ev[ 0 ] == 1:
        accepted = bool( rdy )          # data transfer handshake
      else:
        accepted = bool( rdy )          # zero-length end notification

    if accepted:
      idx += 1
      src_wait = rng.randrange( src_stall + 1 ) if src_stall else 0

    # Consumer stall scheduling for upcoming cycles.
    if sink_wait > 0:
      sink_wait -= 1
    elif sink_stall and rng.random() < 0.5:
      sink_wait = rng.randrange( 1, sink_stall + 1 )

    if src_wait > 0:
      src_wait -= 1

    dut.sim_tick()

    if idx == len( events ) and len( observed ) == len( segments ):
      break

  assert len( observed ) == len( segments ), (
    f"DUT produced {len(observed)} summaries, expected {len(segments)}: "
    f"{observed}" )
  return observed

#-------------------------------------------------------------------------
# Basic, hand-written scenarios
#-------------------------------------------------------------------------

def test_empty_segment():
  segs = [ [] ]
  assert run_dut( 8, segs, 0, 0, 1 ) == ref_summary( segs, 8 )

def test_single_zero_vs_empty():
  # Empty segment and a one-element-zero segment must be distinguishable
  # through num_elems even though both report sum == 0.
  segs = [ [], [0] ]
  obs = run_dut( 8, segs, 0, 0, 1 )
  assert obs == [ (0,0,0), (0,1,0) ]
  assert obs == ref_summary( segs, 8 )

def test_wraparound_zero():
  # 255 + 1 wraps to zero but num_elems == 2 distinguishes it from empty.
  segs = [ [255, 1], [] ]
  obs = run_dut( 8, segs, 0, 0, 1 )
  assert obs == [ (0,2,1), (0,0,0) ]
  assert obs == ref_summary( segs, 8 )

def test_basic_segment():
  segs = [ [10, 20, 30] ]
  assert run_dut( 8, segs, 0, 0, 1 ) == ref_summary( segs, 8 )

def test_data_and_end_same_cycle():
  # last asserted together with the final data element; the element is
  # included in the closing segment.
  segs = [ [1, 2, 3], [4] ]
  obs = run_dut( 8, segs, 0, 0, 1 )
  assert obs == ref_summary( segs, 8 )
  assert obs[0] == (6, 3, 2)
  assert obs[1] == (4, 1, 3)

def test_consecutive_zero_length():
  segs = [ [], [], [5], [] ]
  obs = run_dut( 8, segs, 0, 0, 1 )
  assert obs == ref_summary( segs, 8 )
  assert obs == [ (0,0,0), (0,0,0), (5,1,0), (0,0,0) ]

def test_global_positions_across_segments():
  segs = [ [1,2], [], [3,4,5], [6] ]
  obs = run_dut( 8, segs, 0, 0, 1 )
  assert obs == ref_summary( segs, 8 )
  # last positions: seg0 -> 1, empty -> 0, seg2 -> 4, seg3 -> 5
  assert [ o[2] for o in obs ] == [ 1, 0, 4, 5 ]

#-------------------------------------------------------------------------
# Back-pressure and randomized stall scenarios
#-------------------------------------------------------------------------

@pytest.mark.parametrize( "src_stall,sink_stall,seed",
  [ (0,0,1), (2,0,2), (0,3,3), (3,5,4), (1,1,5), (4,4,6) ] )
def test_stalls( src_stall, sink_stall, seed ):
  segs = [
    [10, 20, 30],
    [],
    [0],
    [255, 1],
    [7, 7, 7, 7],
    [],
    [1],
    [],
    [255, 255, 2],
  ]
  obs = run_dut( 8, segs, src_stall, sink_stall, seed )
  assert obs == ref_summary( segs, 8 )

def test_heavy_backpressure():
  # Long consumer stall forces both summary buffer entries to fill and
  # stalls the producer; summaries must retain their original range.
  segs = [ [i & 0xff for i in range( 1, 13 )], [255,1], [], [0], [9,9] ]
  obs = run_dut( 8, segs, 0, 8, 42 )
  assert obs == ref_summary( segs, 8 )

def test_randomized_mixed():
  rng = random.Random( 1234 )
  segs = []
  for _ in range( 30 ):
    kind = rng.randrange( 3 )
    if kind == 0:
      segs.append( [] )
    else:
      length = rng.randrange( 1, 8 )
      segs.append( [ rng.randrange( 256 ) for _ in range( length ) ] )
  obs = run_dut( 8, segs, 3, 4, 777 )
  assert obs == ref_summary( segs, 8 )

#-------------------------------------------------------------------------
# Two common input widths
#-------------------------------------------------------------------------

@pytest.mark.parametrize( "data_nbits", [8, 16] )
def test_two_widths( data_nbits ):
  top = ( 1 << data_nbits ) - 1
  segs = [
    [1, 2, 3],
    [],
    [0],
    [top, 1],                 # wraps to zero
    [top, top, 2],            # wraps to zero, three elements
    [12345 & top],
  ]
  obs = run_dut( data_nbits, segs, 2, 3, 99 )
  assert obs == ref_summary( segs, data_nbits )
  # The wrap-around segment reports zero sum but a non-zero count.
  assert obs[3][0] == 0 and obs[3][1] == 2
  assert obs[4][0] == 0 and obs[4][1] == 3

#-------------------------------------------------------------------------
# Legacy narrow sum readback
#-------------------------------------------------------------------------

def test_legacy_sum_port():
  dut = StreamSummarizerRTL( data_nbits=8 )
  dut.elaborate(); dut.apply( DefaultPassGroup() ); dut.sim_reset()

  def tick( val, msg, last, ordy ):
    dut.recv.val @= val; dut.recv.msg @= msg; dut.recv_last @= last
    dut.send.rdy @= ordy
    dut.sim_eval_combinational()
    s = int( dut.sum )
    dut.sim_tick()
    return s

  # No published summary yet: sum mirrors the empty head entry (zero).
  tick( 1, 40, 0, 1 )
  tick( 1, 2, 1, 1 )
  # The end is accepted on the previous cycle; the registered summary is
  # visible on the send interface (and the legacy sum port) this cycle.
  s = tick( 0, 0, 0, 1 )
  assert s == 42

#-------------------------------------------------------------------------
# Timing: latency and throughput
#-------------------------------------------------------------------------

def test_latency_at_most_two_cycles():
  # With a ready downstream, a summary for a segment whose end is accepted
  # on cycle T must be visible on the send interface no later than T+2.
  dut = StreamSummarizerRTL( data_nbits=8 )
  dut.elaborate(); dut.apply( DefaultPassGroup() ); dut.sim_reset()

  end_cycle = 1
  visible_cycle = None

  def tick( cycle, val, msg, last, ordy ):
    nonlocal visible_cycle
    dut.recv.val @= val; dut.recv.msg @= msg; dut.recv_last @= last
    dut.send.rdy @= ordy
    dut.sim_eval_combinational()
    if int( dut.send.val ) and ordy and visible_cycle is None:
      visible_cycle = cycle
    dut.sim_tick()

  # Single-element segment: data + end together on cycle 1, downstream
  # always ready.
  tick( 1, 1, 11, 1, 1 )
  for c in range( 2, 6 ):
    tick( c, 0, 0, 0, 1 )

  assert visible_cycle is not None
  assert visible_cycle - end_cycle <= 2

def test_full_throughput_back_to_back_segments():
  # Under continuous input and a ready downstream, single-element segments
  # back-to-back must each be accepted every cycle (no throughput loss)
  # and every summary must come out in order with correct content.
  dut = StreamSummarizerRTL( data_nbits=8 )
  dut.elaborate(); dut.apply( DefaultPassGroup() ); dut.sim_reset()

  nseg = 10
  observed = []

  for i in range( nseg ):
    # One element per segment, ending every cycle, downstream always ready.
    dut.recv.val @= 1
    dut.recv.msg @= ( i + 1 )
    dut.recv_last @= 1
    dut.send.rdy @= 1
    dut.sim_eval_combinational()

    assert int( dut.recv.rdy ) == 1, "must accept one element every cycle"
    if int( dut.send.val ):
      m = dut.send.msg
      observed.append( ( int( m.sum ), int( m.num_elems ),
                         int( m.last_pos ) ) )
    dut.sim_tick()

  # Drain the registered summaries.
  for _ in range( 5 ):
    dut.recv.val @= 0; dut.recv_last @= 0; dut.send.rdy @= 1
    dut.sim_eval_combinational()
    if int( dut.send.val ):
      m = dut.send.msg
      observed.append( ( int( m.sum ), int( m.num_elems ),
                         int( m.last_pos ) ) )
    dut.sim_tick()

  expected = [ ( i + 1, 1, i ) for i in range( nseg ) ]
  assert observed == expected

def test_same_cycle_data_and_end_boundary():
  # When the final element and the end notification coincide, the element
  # must be counted inside the closing segment and the next segment must
  # start clean on the following cycle.
  segs = [ [200, 56], [10] ]   # first segment: 200+56 wraps to 0 (8-bit)
  obs = run_dut( 8, segs, 0, 0, 1 )
  assert obs == [ (0, 2, 1), (10, 1, 2) ]
