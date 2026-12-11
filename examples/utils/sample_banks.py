import pyxhdl as X


def bank_index_bits(num_banks):
  # Bits needed to address one bank (the index "num_banks - 1" must fit).
  return max(1, (num_banks - 1).bit_length())


def bank_count_bits(depth):
  # Bits needed to hold a per-bank sample count within "0 .. depth".
  return max(1, depth.bit_length())


class SampleBanks(X.Entity):
  """A small sample array split in independently managed banks.

  The plain way of clearing one group of samples is an in-place array update::

    BANK_DATA = SAMPLES
    BANK_DATA[PURGE_BANK] = 0

  which generates ``Q = A; Q[longint'(IDX)] = 8'd0;`` and reads back the whole
  cleared array (``17, 0, 51`` for a three-bank fixture holding 17, 34 and 51
  where the second bank is cleared).  Those values are correct, but the plain
  readback cannot tell *which* bank was really cleared, whether the sample
  offered on the same cycle was accepted, which bank took it, or whether a zero
  is a legal sample or an empty slot.

  This entity keeps the same physical layout (one sample accepted per cycle) and
  adds the information needed to locate the effect of every clock edge:

  * ``PUSHED``  - one bit per bank, strobed for the bank which really accepted
    the new sample this cycle.
  * ``PURGED``  - one bit per bank, strobed for the bank which was really
    cleared this cycle.
  * ``DROPPED`` - the push and/or purge addressed an index which is not an
    active bank (for example index 3 on a three-bank configuration); no storage
    is touched.
  * ``BANK_COUNT`` / ``BANK_VALID`` / ``BANK_FULL`` - the real occupancy of each
    bank, so a legal zero sample (``BANK_COUNT`` > 0) is distinct from an empty
    (cleared) bank (``BANK_COUNT`` == 0).
  * ``BANK_HEAD`` / ``BANK_DATA`` - the newest sample of each bank plus the full
    per-bank storage, so the banks which were not selected stay readable.

  Semantics (all inputs are sampled together on the rising clock edge):

  * A purge and a push selecting *different* banks both take effect on the same
    edge, and each one only touches its own bank.
  * A purge and a push selecting the *same* bank clear that bank and then accept
    the new sample into it, so the bank holds exactly one sample (the new one)
    and both ``PURGED`` and ``PUSHED`` report that bank.
  * Each bank is a shift queue: a new sample becomes ``data[i, 0]`` and the
    older ones move up one slot.  A push into a full bank drops its oldest
    sample, so ``BANK_COUNT`` stays at ``depth`` and the last ``depth`` samples
    are kept.
  * The published sample (``RD_DATA`` / ``RD_BANK`` / ``RD_VALID``) only accepts
    a newly pushed sample while it is free or being consumed.  While the
    receiver deasserts ``RD_READY`` the published sample keeps both its value
    and its bank tag, even if a later purge clears that very bank.

  The control state is one count per active bank; everything else is the
  storage itself.  An index which is not an active bank allocates nothing.
  """

  PORTS = ('CLK, RST_N, PUSH, PUSH_BANK, PUSH_DATA, PURGE, PURGE_BANK, RD_READY, '
           '=RD_DATA, =RD_BANK, =RD_VALID, =BANK_HEAD, =BANK_DATA, =BANK_COUNT, '
           '=BANK_VALID, =BANK_FULL, =PUSHED, =PURGED, =DROPPED')

  @X.hdl_process(kind=X.ROOT_PROCESS)
  def root(self):
    num_banks = BANK_VALID.dtype.nbits
    depth = BANK_DATA.dtype.array_shape[1]

    word_t = BANK_DATA.dtype.element_type()
    count_t = BANK_COUNT.dtype.element_type()

    data = X.mkreg(X.mkarray(word_t, num_banks, depth))
    count = X.mkreg(X.mkarray(count_t, num_banks))

    for i in range(num_banks):
      BANK_HEAD[i] = data[i, 0]
      # Published one element at a time, so the generated code only performs
      # single-element array accesses.
      for s in range(depth):
        BANK_DATA[i, s] = data[i, s]

      BANK_COUNT[i] = count[i]
      BANK_VALID[i] = count[i] != 0
      BANK_FULL[i] = count[i] == depth

  @X.hdl_process(sens='+CLK')
  def update(self):
    num_banks = BANK_VALID.dtype.nbits
    depth = BANK_DATA.dtype.array_shape[1]

    push_sel = X.mkwire(X.Bits(num_banks))
    purge_sel = X.mkwire(X.Bits(num_banks))

    if RST_N != 1:
      # Elementwise, so both backends see plain scalar assignments.
      for i in range(num_banks):
        count[i] = 0
        for s in range(depth):
          data[i, s] = 0

      push_sel = 0
      purge_sel = 0
      PUSHED = 0
      PURGED = 0
      DROPPED = 0
      RD_DATA = 0
      RD_BANK = 0
      RD_VALID = 0
    else:
      # The reports are per-cycle strobes: they must not be inferred from the
      # stored values, otherwise two banks holding the same sample could be
      # confused.
      PUSHED = 0
      PURGED = 0
      push_sel = 0
      purge_sel = 0

      for i in range(num_banks):
        purge_i = (PURGE == 1) and (PURGE_BANK == i)
        push_i = (PUSH == 1) and (PUSH_BANK == i)

        if purge_i:
          # Clearing a bank only touches its own row; the neighbouring banks
          # keep both their samples and their occupancy.
          count[i] = 0
          for s in range(depth):
            data[i, s] = 0

          PURGED[i] = 1
          purge_sel[i] = 1

          if push_i:
            # Same-position purge and push: the cleared bank ends up holding
            # exactly the accepted sample, and both strobes report the bank.
            data[i, 0] = PUSH_DATA
            count[i] = 1
            PUSHED[i] = 1
            push_sel[i] = 1
        elif push_i:
          # Shift queue: the new sample goes to slot 0 and everything else
          # moves up, dropping the oldest sample once the bank is full.
          for s in range(depth - 1, 0, -1):
            data[i, s] = data[i, s - 1]

          data[i, 0] = PUSH_DATA
          if count[i] != depth:
            count[i] = count[i] + 1

          PUSHED[i] = 1
          push_sel[i] = 1

      DROPPED = (((PUSH == 1) and (push_sel == 0)) or
                 ((PURGE == 1) and (purge_sel == 0)))

      # The published sample only gets replaced when the receiver is ready to
      # consume the current one (or nothing is published).  A purge never
      # touches it, so its value and bank tag survive while the receiver stalls.
      if PUSH == 1 and push_sel != 0 and (RD_VALID == 0 or RD_READY == 1):
        RD_DATA = PUSH_DATA
        RD_BANK = PUSH_BANK
        RD_VALID = 1
      elif RD_READY == 1:
        RD_VALID = 0


class Test(X.Entity):

  ARGS = dict(clock_frequency=100e6,
              width=8,
              num_banks=3,
              depth=4)

  @X.hdl_process(kind=X.ROOT_PROCESS)
  def root(self):
    from . import clock

    bank_bits = bank_index_bits(num_banks)
    count_bits = bank_count_bits(depth)

    CLK = X.mkreg(X.BIT)

    clock.Clock(CLK=CLK,
                frequency=clock_frequency)

    RST_N = X.mkreg(X.BIT)

    PUSH = X.mkreg(X.BIT)
    PUSH_BANK = X.mkreg(X.Uint(bank_bits))
    PUSH_DATA = X.mkreg(X.Bits(width))
    PURGE = X.mkreg(X.BIT)
    PURGE_BANK = X.mkreg(X.Uint(bank_bits))
    RD_READY = X.mkreg(X.BIT)

    RD_DATA = X.mkreg(X.Bits(width))
    RD_BANK = X.mkreg(X.Uint(bank_bits))
    RD_VALID = X.mkreg(X.BIT)

    BANK_HEAD = X.mkreg(X.mkarray(X.Bits(width), num_banks))
    BANK_DATA = X.mkreg(X.mkarray(X.Bits(width), num_banks, depth))
    BANK_COUNT = X.mkreg(X.mkarray(X.Uint(count_bits), num_banks))
    BANK_VALID = X.mkreg(X.Bits(num_banks))
    BANK_FULL = X.mkreg(X.Bits(num_banks))
    PUSHED = X.mkreg(X.Bits(num_banks))
    PURGED = X.mkreg(X.Bits(num_banks))
    DROPPED = X.mkreg(X.BIT)

    SampleBanks(CLK=CLK,
                RST_N=RST_N,
                PUSH=PUSH,
                PUSH_BANK=PUSH_BANK,
                PUSH_DATA=PUSH_DATA,
                PURGE=PURGE,
                PURGE_BANK=PURGE_BANK,
                RD_READY=RD_READY,
                RD_DATA=RD_DATA,
                RD_BANK=RD_BANK,
                RD_VALID=RD_VALID,
                BANK_HEAD=BANK_HEAD,
                BANK_DATA=BANK_DATA,
                BANK_COUNT=BANK_COUNT,
                BANK_VALID=BANK_VALID,
                BANK_FULL=BANK_FULL,
                PUSHED=PUSHED,
                PURGED=PURGED,
                DROPPED=DROPPED)

  @X.hdl_process(kind=X.INIT_PROCESS)
  def test_run(self):
    from pyxhdl import xlib as XL
    from pyxhdl import testbench as TB

    max_index = (1 << bank_index_bits(num_banks)) - 1

    RST_N = 0
    PUSH = 0
    PUSH_BANK = 0
    PUSH_DATA = 0
    PURGE = 0
    PURGE_BANK = 0
    RD_READY = 0

    TB.wait_rising(CLK)
    TB.wait_rising(CLK)

    RST_N = 1
    TB.wait_rising(CLK)

    # Fill the three banks with 17, 34 and 51 (one sample per cycle).
    for bank, value in ((0, 17), (1, 34), (2, 51)):
      PUSH = 1
      PUSH_BANK = bank
      PUSH_DATA = value

      TB.wait_rising(CLK)

      TB.compare_value(PUSHED, 1 << bank, msg=f' : push bank={bank}')
      TB.compare_value(DROPPED, 0)

      PUSH = 0

    TB.compare_value(BANK_HEAD[0], 17)
    TB.compare_value(BANK_HEAD[1], 34)
    TB.compare_value(BANK_HEAD[2], 51)
    TB.compare_value(BANK_COUNT[0], 1)
    TB.compare_value(BANK_COUNT[1], 1)
    TB.compare_value(BANK_COUNT[2], 1)
    TB.compare_value(BANK_VALID, 0b111)

    # Clear only the second bank: the physical readback is 17, 0, 51, while the
    # strobes and the per-bank occupancy locate the bank really cleared.
    PURGE = 1
    PURGE_BANK = 1

    TB.wait_rising(CLK)

    TB.compare_value(PURGED, 0b010)
    TB.compare_value(PUSHED, 0b000)
    TB.compare_value(DROPPED, 0)

    PURGE = 0

    TB.compare_value(BANK_HEAD[0], 17)
    TB.compare_value(BANK_HEAD[2], 51)
    TB.compare_value(BANK_COUNT[0], 1)
    TB.compare_value(BANK_COUNT[1], 0)
    TB.compare_value(BANK_COUNT[2], 1)
    TB.compare_value(BANK_VALID, 0b101)

    for slot in range(depth):
      TB.compare_value(BANK_DATA[1, slot], 0)

    # Clear one bank while a new sample is accepted by a different bank on the
    # very same clock edge.
    PURGE = 1
    PURGE_BANK = 1
    PUSH = 1
    PUSH_BANK = 2
    PUSH_DATA = 0x5A

    TB.wait_rising(CLK)

    TB.compare_value(PURGED, 0b010)
    TB.compare_value(PUSHED, 0b100)
    TB.compare_value(DROPPED, 0)

    PURGE = 0
    PUSH = 0

    TB.compare_value(BANK_COUNT[1], 0)
    TB.compare_value(BANK_COUNT[2], 2)
    TB.compare_value(BANK_HEAD[2], 0x5A)
    TB.compare_value(BANK_DATA[2, 0], 0x5A)
    TB.compare_value(BANK_DATA[2, 1], 51)

    # Clear and push the same bank on the same clock edge: the bank keeps
    # exactly the accepted sample.
    PURGE = 1
    PURGE_BANK = 2
    PUSH = 1
    PUSH_BANK = 2
    PUSH_DATA = 0x7E

    TB.wait_rising(CLK)

    TB.compare_value(PURGED, 0b100)
    TB.compare_value(PUSHED, 0b100)
    TB.compare_value(DROPPED, 0)

    PURGE = 0
    PUSH = 0

    TB.compare_value(BANK_COUNT[2], 1)
    TB.compare_value(BANK_HEAD[2], 0x7E)
    TB.compare_value(BANK_DATA[2, 0], 0x7E)
    TB.compare_value(BANK_DATA[2, 1], 0)

    # The receiver was stalled all along, so the published sample kept both its
    # value and the bank which produced it (bank 0, the very first push).
    TB.compare_value(RD_VALID, 1)
    TB.compare_value(RD_DATA, 17)
    TB.compare_value(RD_BANK, 0)

    RD_READY = 1
    TB.wait_rising(CLK)
    RD_READY = 0

    TB.compare_value(RD_VALID, 0)

    # A legal zero sample is data, not an empty slot.
    PUSH = 1
    PUSH_BANK = 1
    PUSH_DATA = 0

    TB.wait_rising(CLK)

    TB.compare_value(PUSHED, 0b010)
    TB.compare_value(DROPPED, 0)

    PUSH = 0

    TB.compare_value(BANK_COUNT[1], 1)
    TB.compare_value(BANK_VALID[1], 1)
    TB.compare_value(BANK_HEAD[1], 0)
    TB.compare_value(RD_VALID, 1)
    TB.compare_value(RD_DATA, 0)
    TB.compare_value(RD_BANK, 1)

    # An index which is not an active bank touches no storage at all.
    if max_index >= num_banks:
      PUSH = 1
      PUSH_BANK = num_banks
      PUSH_DATA = 0xAA

      TB.wait_rising(CLK)

      TB.compare_value(DROPPED, 1)
      TB.compare_value(PUSHED, 0)

      PUSH = 0

      PURGE = 1
      PURGE_BANK = num_banks

      TB.wait_rising(CLK)

      TB.compare_value(DROPPED, 1)
      TB.compare_value(PURGED, 0)

      PURGE = 0

      TB.compare_value(BANK_HEAD[0], 17)
      TB.compare_value(BANK_HEAD[1], 0)
      TB.compare_value(BANK_HEAD[2], 0x7E)
      TB.compare_value(BANK_COUNT[0], 1)
      TB.compare_value(BANK_COUNT[1], 1)
      TB.compare_value(BANK_COUNT[2], 1)
      TB.compare_value(BANK_VALID, 0b111)

    # Clearing the bank which owns the published zero sample must not disturb
    # that value while the receiver is stalled.
    PURGE = 1
    PURGE_BANK = 1

    TB.wait_rising(CLK)

    TB.compare_value(PURGED, 0b010)

    PURGE = 0

    TB.compare_value(BANK_COUNT[1], 0)
    TB.compare_value(BANK_VALID[0], 1)
    TB.compare_value(BANK_VALID[1], 0)
    TB.compare_value(BANK_VALID[2], 1)
    TB.compare_value(RD_VALID, 1)
    TB.compare_value(RD_DATA, 0)
    TB.compare_value(RD_BANK, 1)

    RD_READY = 1
    TB.wait_rising(CLK)
    RD_READY = 0

    TB.compare_value(RD_VALID, 0)

    XL.finish()


UNIT_TESTS = (Test,)
