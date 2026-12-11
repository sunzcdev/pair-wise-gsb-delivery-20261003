"""Typed observation ports with durable per-record declaration metadata.

The module is intentionally opt-in.  ``LegacyUnsignedObservation`` keeps the
original unconditional ``Q = A`` usage: a four-bit unsigned pattern is widened
by zero extension, so patterns 8 and 15 appear as 8 and 15 on an eight-bit
port.  ``TypedObservationRecorder`` adds the missing identity which a bare
numeric read cannot provide:

* every accepted queue slot stores the raw pattern together with the declared
  narrow width, signedness and a monotonic sequence number;
* a record which is already published but has not been read keeps its own
  format while the current configuration changes;
* reset/idle output uses the same constant ``-1`` default as the legacy
  literal, but ``STATUS``/``SEQ`` distinguish that default from a real first
  record whose signed four-bit pattern 15 also widens to ``-1``;
* the queue is a fixed-depth shift queue.  Pausing the reader leaves the stored
  records in place; empty reads do not allocate or advance state.

The narrow/wide formatting is combinational and therefore keeps the old
response latency.  Acceptance into the recorder is clocked, so a newly selected
configuration is captured on the next active clock and the first accepted
record is visible after that one clock edge.
"""

import pyxhdl as X
from pyxhdl import xlib as XL


# Observation source/status codes.  The numeric value is intentionally separate
# from the status so that a legal record equal to the reset default is not
# mistaken for the default.
OBS_DEFAULT = 0
OBS_IDLE = 1
OBS_RECORD = 2

STATUS_BITS = 2
FMT_WIDTH_BITS = 3   # Enough for widths 1..4 (encoded as 4'b100 for four).
SEQ_BITS = 8
DEFAULT_NARROW_BITS = 4
DEFAULT_WIDE_BITS = 8
DEFAULT_DEPTH = 4


class LegacyUnsignedObservation(X.Entity):
  """Original unsigned narrow-to-wide assignment semantics."""

  PORTS = 'A, =Q'

  @X.hdl_process(proc_mode='comb')
  def run():
    Q = A


class LegacySignedObservation(X.Entity):
  """Direct signed narrow-to-wide assignment; the source type is declared."""

  PORTS = 'A, =Q'

  @X.hdl_process(proc_mode='comb')
  def run():
    Q = A


class ResetDefaultLiteral(X.Entity):
  """The same constant negative-one reset default used by the original board."""

  PORTS = '=R'

  @X.hdl_process(proc_mode='comb')
  def run():
    R = XL.cast(-1, X.Sint(DEFAULT_WIDE_BITS))


def _sign_extend_expr(raw, src_bits, dst_bits):
  # Build arithmetic sign extension as a pure code-generation expression.
  # The sign bit and low part are selected directly from the stored raw word.
  if dst_bits == src_bits:
    return raw[:src_bits]

  sign_bit = raw[src_bits - 1]
  low_part = raw[:src_bits]
  extension = sign_bit
  for _ in range(dst_bits - src_bits - 1):
    extension = extension @ sign_bit

  return extension @ low_part


@X.hdl
def format_record(raw, width, is_signed, narrow_bits, wide_bits):
  # Return the narrow and wide representations of one stored declaration.
  narrow = X.mkwire(X.Uint(narrow_bits))
  wide = X.mkwire(X.Uint(wide_bits))
  narrow = 0
  wide = 0

  # The loop is unrolled at generation time.  ``width`` is a hardware value,
  # so each branch becomes a synthesizable mux rather than a variable part
  # select.  This also supports board variants with different narrow widths.
  for fmt_width in range(1, narrow_bits + 1):
    if width == fmt_width:
      if is_signed == 1:
        narrow = _sign_extend_expr(raw, fmt_width, narrow_bits)
        wide = _sign_extend_expr(raw, fmt_width, wide_bits)
      else:
        narrow = XL.cast(raw[:fmt_width], X.Uint(narrow_bits))
        wide = XL.cast(raw[:fmt_width], X.Uint(wide_bits))

  return narrow, wide


class ConfigurableObservationPort(X.Entity):
  """Combinational narrow/wide observation ends for the current declaration.

  This is the zero-latency path corresponding to the original ``Q = A`` board:
  both outputs follow ``A`` and the current format in the same combinational
  evaluation.  The clocked recorder below uses the same formatting function for
  records that have been accepted and published.
  """

  ARGS = dict(narrow_bits=DEFAULT_NARROW_BITS, wide_bits=DEFAULT_WIDE_BITS)

  PORTS = ('A, FMT_WIDTH, FMT_SIGNED, =NARROW_Q, =WIDE_Q, '
           '=REC_WIDTH, =REC_SIGNED')

  @X.hdl_process(proc_mode='comb')
  def run():
    REC_WIDTH = FMT_WIDTH
    REC_SIGNED = FMT_SIGNED
    NARROW_Q, WIDE_Q = format_record(
        A, FMT_WIDTH, FMT_SIGNED, narrow_bits, wide_bits)


class TypedObservationRecorder(X.Entity):
  """Small typed record queue with narrow/wide observation outputs.

  Port types are supplied by the generator inputs.  A typical Verilog setup
  uses ``A=X.mkwire(X.Uint(4))``, ``FMT_WIDTH=X.mkwire(X.Uint(3))``,
  ``NARROW_Q=X.mkwire(X.Uint(4))`` and ``WIDE_Q=X.mkwire(X.Sint(8))``.
  The signed wide port displays negative values naturally; ``REC_SIGNED``
  remains the authoritative declaration for consumers.
  """

  ARGS = dict(narrow_bits=DEFAULT_NARROW_BITS,
              wide_bits=DEFAULT_WIDE_BITS,
              depth=DEFAULT_DEPTH)

  PORTS = ('CLK, RST_N, A, FMT_WIDTH, FMT_SIGNED, ACCEPT, READ, '
           '=READY, =OCCUPY, =STATUS, =HEAD_VALID, =WIDE_Q, =NARROW_Q, '
           '=REC_WIDTH, =REC_SIGNED, =SEQ')

  @X.hdl_process(sens='+CLK')
  def update():
    occupy_t = X.Uint((depth + 1).bit_length())

    raw_t = X.Uint(narrow_bits)
    width_t = X.Uint(FMT_WIDTH_BITS)
    seq_t = X.Uint(SEQ_BITS)

    slot_raw = X.mkreg(X.mkarray(raw_t, depth))
    slot_width = X.mkreg(X.mkarray(width_t, depth))
    slot_signed = X.mkreg(X.mkarray(X.BIT, depth))
    slot_seq = X.mkreg(X.mkarray(seq_t, depth))

    occupy = X.mkreg(occupy_t)
    next_seq = X.mkreg(seq_t)

    if RST_N != 1:
      for i in range(depth):
        slot_raw[i] = 0
        slot_width[i] = 0
        slot_signed[i] = 0
        slot_seq[i] = 0
      occupy = 0
      next_seq = 1
    else:
      can_pop = (READ == 1) and (occupy != 0)
      can_push = (ACCEPT == 1) and ((occupy < depth) or can_pop)

      # A read compacts the published queue.  Non-blocking assignments use
      # the old slot values, so a pop and a push in the same active clock
      # retain FIFO order.
      if can_pop:
        for i in range(depth - 1):
          slot_raw[i] = slot_raw[i + 1]
          slot_width[i] = slot_width[i + 1]
          slot_signed[i] = slot_signed[i + 1]
          slot_seq[i] = slot_seq[i + 1]

        slot_raw[depth - 1] = 0
        slot_width[depth - 1] = 0
        slot_signed[depth - 1] = 0
        slot_seq[depth - 1] = 0

      if can_push:
        put_index = occupy - 1 if can_pop else occupy

        slot_raw[put_index] = A
        slot_width[put_index] = FMT_WIDTH
        slot_signed[put_index] = FMT_SIGNED
        slot_seq[put_index] = next_seq

        next_seq = next_seq + 1

      if can_push == 1 and can_pop == 0:
        occupy = occupy + 1
      elif can_pop == 1 and can_push == 0:
        occupy = occupy - 1

  @X.hdl_process(proc_mode='comb')
  def observe():
    READY = occupy < depth
    OCCUPY = occupy

    if RST_N != 1:
      # Reset default: the same -1 constant as ResetDefaultLiteral.  The
      # status and sequence make this distinguishable from a real record.
      STATUS = OBS_DEFAULT
      HEAD_VALID = 0
      WIDE_Q = -1
      NARROW_Q = (1 << narrow_bits) - 1
      REC_WIDTH = narrow_bits
      REC_SIGNED = 1
      SEQ = 0

    elif occupy == 0:
      # Reset has been released but no accepted record is waiting.  The port
      # still presents the compatible default, now marked IDLE rather than
      # DEFAULT.
      STATUS = OBS_IDLE
      HEAD_VALID = 0
      WIDE_Q = -1
      NARROW_Q = (1 << narrow_bits) - 1
      REC_WIDTH = narrow_bits
      REC_SIGNED = 1
      SEQ = 0

    else:
      # Slot zero is the oldest published, unread observation.  Its stored
      # format fields travel with the value and are unaffected by later
      # configuration changes or by records queued behind it.
      STATUS = OBS_RECORD
      HEAD_VALID = 1
      REC_WIDTH = slot_width[0]
      REC_SIGNED = slot_signed[0]
      SEQ = slot_seq[0]

      narrow_value, wide_value = format_record(
          slot_raw[0],
          slot_width[0],
          slot_signed[0],
          narrow_bits,
          wide_bits)

      NARROW_Q = narrow_value
      WIDE_Q = wide_value
