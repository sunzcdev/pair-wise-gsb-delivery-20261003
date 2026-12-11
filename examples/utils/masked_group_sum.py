import pyxhdl as X
from pyxhdl import xlib as XL


# A group mask bit selects (one bit per input channel) which of the current input
# readings participate into a group sum. The mask is a regular data input, so it
# can be changed on every cycle and the combinational results always describe the
# selection that was active while the inputs/mask were sampled.
#
# Each group exposes three independent pieces of information per cycle:
#
#   SUM     : the full-width unsigned sum of the selected readings (no truncation,
#             so wrapping/overflow can never be confused with a real result).
#   COUNT   : the number of channels actually selected by the mask this cycle.
#             A group whose mask is all-zero gets COUNT == 0 ("empty group"),
#             which is distinct from a group whose selected readings sum to zero
#             (COUNT > 0, SUM == 0: a perfectly legal zero).
#   OVFL    : set whenever the full sum does not fit into the original reading
#             width. SUM[0: width] keeps the same low-bits value the old
#             truncating sum used to return, while OVFL explains the wraparound.
#   ACTIVE  : the per-channel activity vector, that is the input mask actually
#             accepted for the group. OR-reducing it yields the group valid bit.
class MaskedGroupSum(X.Entity):

  PORTS = 'DIN, MASK:u*, =SUM, =COUNT, =OVFL, =ACTIVE'

  @X.hdl_process(proc_mode='comb')
  def run():
    nchannels = DIN.dtype.array_shape[0]
    width = DIN.dtype.nbits
    ngroups = MASK.dtype.array_shape[0]

    # nchannels readings of "width" bits need width + log2(nchannels) bits for a
    # sum that can never wrap.
    sum_t = X.Uint(width + nchannels.bit_length())

    SUM = X.mkwire(X.mkarray(sum_t, ngroups))
    COUNT = X.mkwire(X.mkarray(X.Uint(nchannels.bit_length()), ngroups))
    OVFL = X.mkwire(X.Bits(ngroups))
    ACTIVE = X.mkwire(X.mkarray(X.Uint(nchannels), ngroups))

    for g in range(ngroups):
      group_sum = X.mkwire(sum_t)
      group_count = X.mkwire(X.Uint(nchannels.bit_length()))

      group_sum = 0
      group_count = 0
      ACTIVE[g] = MASK[g]

      for c in range(nchannels):
        if MASK[g, c] == 1:
          group_sum = group_sum + XL.cast(DIN[c], sum_t)
          group_count = group_count + 1

      SUM[g] = group_sum
      COUNT[g] = group_count
      # Any sum bit beyond the reading width means the low-bits-only result
      # would have wrapped.
      OVFL[g] = group_sum[width:] != 0


# Registered wrapper: captures the combinational result on a clock edge, giving
# the recorder side one valid beat of latency at most. A group with no selected
# input (empty) does not need to remember anything from past cycles: its output
# register simply reports COUNT == 0 and VALID == 0, independently of what the
# other groups are doing.
class GroupSampler(X.Entity):
  PORTS = ('CLK, RST_N, DIN, MASK:u*, '
           '=SUM, =COUNT, =OVFL, =VALID, =ACTIVE')
  ARGS = dict(init=0)

  @X.hdl_process(kind=X.ROOT_PROCESS)
  def root(self):
    nchannels = DIN.dtype.array_shape[0]
    ngroups = MASK.dtype.array_shape[0]
    width = DIN.dtype.nbits

    sum_t = X.Uint(width + nchannels.bit_length())

    comb_sum = X.mkwire(X.mkarray(sum_t, ngroups))
    comb_count = X.mkwire(X.mkarray(X.Uint(nchannels.bit_length()), ngroups))
    comb_ovfl = X.mkwire(X.Bits(ngroups))
    comb_active = X.mkwire(X.mkarray(X.Uint(nchannels), ngroups))

    MaskedGroupSum(DIN=DIN,
                   MASK=MASK,
                   SUM=comb_sum,
                   COUNT=comb_count,
                   OVFL=comb_ovfl,
                   ACTIVE=comb_active)

  @X.hdl_process(sens='+CLK')
  def run(self):
    if RST_N != 1:
      SUM = init
      COUNT = 0
      OVFL = 0
      VALID = 0
      ACTIVE = 0
    else:
      SUM = comb_sum
      COUNT = comb_count
      OVFL = comb_ovfl
      ACTIVE = comb_active
      for g in range(MASK.dtype.array_shape[0]):
        VALID[g] = comb_active[g] != 0


# ---------------------------------------------------------------------------
# Test helpers. These are explicit-argument @X.hdl functions (the same pattern
# used by ram.bitmux), so they work unchanged from any entity geometry.
# ---------------------------------------------------------------------------

@X.hdl
def comb_random_checks(DIN, MASK, SUM, COUNT, OVFL, ACTIVE,
                       num_channels, num_groups, width, num_tests):
  import random

  from pyxhdl import testbench as TB
  from pyxhdl import xlib as XL

  channel_mask = (1 << num_channels) - 1
  value_mask = (1 << width) - 1

  XL.assign(DIN, 0)
  XL.assign(MASK, 0)

  for _ in range(num_tests):
    values = [random.randint(0, value_mask) for _ in range(num_channels)]
    masks = [random.randint(0, channel_mask) for _ in range(num_groups)]

    for c, value in enumerate(values):
      DIN[c] = value
    for g, mask in enumerate(masks):
      MASK[g] = mask

    XL.wait_for(1e-9)

    for g, mask in enumerate(masks):
      selected = [values[c] for c in range(num_channels) if mask & (1 << c)]
      total = sum(selected)

      TB.compare_value(SUM[g], total,
                       msg=f' : group={g}, mask={mask:b}')
      TB.compare_value(COUNT[g], len(selected),
                       msg=f' : group={g}, mask={mask:b}')
      TB.compare_value(OVFL[g], 1 if total > value_mask else 0,
                       msg=f' : group={g}, mask={mask:b}')
      TB.compare_value(ACTIVE[g], mask,
                       msg=f' : group={g}, mask={mask:b}')


# Directed combinational beat: 255 + 1 wraps the 8-bit view to zero while the
# wide sum keeps the real value, next to an empty group and a legal-zero group.
@X.hdl
def comb_directed_checks(DIN, MASK, SUM, COUNT, OVFL, ACTIVE,
                         num_channels, num_groups, width):
  from pyxhdl import testbench as TB
  from pyxhdl import xlib as XL

  XL.assign(DIN, 0)
  for c in range(num_channels):
    DIN[c] = 0
  DIN[0] = 255
  if num_channels > 1:
    DIN[1] = 1

  wrap_mask = 0b011 if num_channels > 1 else 0b001
  zero_mask = 0b100 if num_channels > 2 else wrap_mask
  for g in range(num_groups):
    if g == 0:
      MASK[g] = wrap_mask
    elif g == 1:
      MASK[g] = 0
    else:
      MASK[g] = zero_mask

  XL.wait_for(1e-9)

  wrap_total = 256 if num_channels > 1 else 255
  TB.compare_value(SUM[0], wrap_total)
  TB.compare_value(SUM[0, :width], 0 if num_channels > 1 else 255)
  TB.compare_value(COUNT[0], 2 if num_channels > 1 else 1)
  TB.compare_value(OVFL[0], 1 if num_channels > 1 else 0)
  TB.compare_value(ACTIVE[0], wrap_mask)

  TB.compare_value(SUM[1], 0)
  TB.compare_value(COUNT[1], 0)
  TB.compare_value(OVFL[1], 0)
  TB.compare_value(ACTIVE[1], 0)

  for g in range(2, num_groups):
    TB.compare_value(SUM[g], 0)
    TB.compare_value(COUNT[g], 1)
    TB.compare_value(OVFL[g], 0)
    TB.compare_value(ACTIVE[g], zero_mask)

  XL.finish()


@X.hdl
def reg_random_checks(CLK, RST_N, DIN, MASK, SUM, COUNT, OVFL, VALID, ACTIVE,
                      num_channels, num_groups, width, num_tests):
  import random

  from pyxhdl import testbench as TB

  channel_mask = (1 << num_channels) - 1
  value_mask = (1 << width) - 1

  RST_N = 0
  MASK = 0
  DIN = 0

  TB.wait_rising(CLK)

  # Coming out of reset every group reads as empty: no stale history, and the
  # all-zero VALID makes an empty group distinguishable from a legal zero later.
  for g in range(num_groups):
    TB.compare_value(SUM[g], 0)
    TB.compare_value(COUNT[g], 0)
    TB.compare_value(OVFL[g], 0)
    TB.compare_value(VALID[g], 0)
    TB.compare_value(ACTIVE[g], 0)

  RST_N = 1

  for _ in range(num_tests):
    values = [random.randint(0, value_mask) for _ in range(num_channels)]
    masks = [random.randint(0, channel_mask) for _ in range(num_groups)]

    for c, value in enumerate(values):
      DIN[c] = value
    for g, mask in enumerate(masks):
      MASK[g] = mask

    expected = []
    for mask in masks:
      selected = [values[c] for c in range(num_channels) if mask & (1 << c)]
      total = sum(selected)
      expected.append((total,
                       len(selected),
                       1 if total > value_mask else 0,
                       1 if selected else 0))

    TB.wait_rising(CLK)

    for g, (total, count, ovfl, valid) in enumerate(expected):
      TB.compare_value(SUM[g], total,
                       msg=f' : group={g}, mask={masks[g]:b}')
      # The low "width" bits keep the exact value the old truncating sum
      # returned, while OVFL marks the wraparound.
      TB.compare_value(SUM[g, :width], total & value_mask,
                       msg=f' : group={g}, mask={masks[g]:b}')
      TB.compare_value(COUNT[g], count,
                       msg=f' : group={g}, mask={masks[g]:b}')
      TB.compare_value(OVFL[g], ovfl,
                       msg=f' : group={g}, mask={masks[g]:b}')
      TB.compare_value(VALID[g], valid,
                       msg=f' : group={g}, mask={masks[g]:b}')
      TB.compare_value(ACTIVE[g], masks[g],
                       msg=f' : group={g}, mask={masks[g]:b}')


# Deterministic registered beats covering the ambiguous cases a random stream
# can miss: wrapped readings versus empty groups, legal zeros, mask changes while
# data flows, independent group activity and the fixed upper-limit bit pattern.
@X.hdl
def reg_directed_checks(CLK, DIN, MASK, SUM, COUNT, OVFL, VALID, ACTIVE,
                        num_channels, num_groups, width):
  from pyxhdl import testbench as TB

  channel_mask = (1 << num_channels) - 1
  value_mask = (1 << width) - 1

  # Beat 1: 255 + 1 wraps the 8-bit observation to zero but the wide sum is 256;
  # an empty group and a legal-zero group sit side by side.
  DIN = 0
  DIN[0] = 255
  if num_channels > 1:
    DIN[1] = 1
  if num_channels > 2:
    DIN[2] = 0

  wrap_mask = 0b011 if num_channels > 1 else 0b001
  zero_mask = 0b100 if num_channels > 2 else wrap_mask
  for g in range(num_groups):
    if g == 0:
      MASK[g] = wrap_mask
    elif g == 1:
      MASK[g] = 0
    else:
      MASK[g] = zero_mask

  TB.wait_rising(CLK)

  wrap_total = 256 if num_channels > 1 else 255
  TB.compare_value(SUM[0], wrap_total)
  TB.compare_value(SUM[0, :width], 0 if num_channels > 1 else 255)
  TB.compare_value(COUNT[0], 2 if num_channels > 1 else 1)
  TB.compare_value(OVFL[0], 1 if num_channels > 1 else 0)
  TB.compare_value(VALID[0], 1)
  TB.compare_value(ACTIVE[0], wrap_mask)

  TB.compare_value(SUM[1], 0)
  TB.compare_value(COUNT[1], 0)
  TB.compare_value(OVFL[1], 0)
  TB.compare_value(VALID[1], 0)
  TB.compare_value(ACTIVE[1], 0)

  for g in range(2, num_groups):
    TB.compare_value(SUM[g], 0)
    TB.compare_value(COUNT[g], 1)
    TB.compare_value(OVFL[g], 0)
    TB.compare_value(VALID[g], 1)
    TB.compare_value(ACTIVE[g], zero_mask)

  # Beat 2: change the masks on the fly. The previous beat's results already
  # matched the old selection; group 0 stops reading (becomes empty) while group
  # 1 independently keeps advancing with its own valid inputs.
  DIN[0] = 17
  if num_channels > 1:
    DIN[1] = 5
  MASK[0] = 0
  MASK[1] = wrap_mask
  for g in range(2, num_groups):
    MASK[g] = 0

  TB.wait_rising(CLK)

  TB.compare_value(SUM[0], 0)
  TB.compare_value(COUNT[0], 0)
  TB.compare_value(OVFL[0], 0)
  TB.compare_value(VALID[0], 0)
  TB.compare_value(ACTIVE[0], 0)

  beat2_total = 22 if num_channels > 1 else 17
  TB.compare_value(SUM[1], beat2_total)
  TB.compare_value(SUM[1, :width], beat2_total)
  TB.compare_value(COUNT[1], 2 if num_channels > 1 else 1)
  TB.compare_value(OVFL[1], 0)
  TB.compare_value(VALID[1], 1)
  TB.compare_value(ACTIVE[1], wrap_mask)

  for g in range(2, num_groups):
    TB.compare_value(VALID[g], 0)

  # Beat 3: every channel maxed out, the sum reaches the fixed upper-limit bit
  # pattern (nchannels * (2**width - 1)) with a deterministic bit order.
  for c in range(num_channels):
    DIN[c] = value_mask
  for g in range(num_groups):
    MASK[g] = channel_mask

  TB.wait_rising(CLK)

  max_total = num_channels * value_mask
  for g in range(num_groups):
    TB.compare_value(SUM[g], max_total)
    TB.compare_value(SUM[g, :width], max_total & value_mask)
    TB.compare_value(COUNT[g], num_channels)
    TB.compare_value(OVFL[g], 1)
    TB.compare_value(VALID[g], 1)
    TB.compare_value(ACTIVE[g], channel_mask)

  from pyxhdl import xlib as XL
  XL.finish()


# Pure combinational test: no clocked state, results follow DIN/MASK within the
# same cycle, so changing the mask re-selects the readings immediately and the
# previously emitted (sampled) result stays associated with the old selection.
class TestComb(X.Entity):

  ARGS = dict(num_tests=40,
              num_channels=8,
              num_groups=3,
              width=8)

  @X.hdl_process(kind=X.ROOT_PROCESS)
  def root(self):
    DIN = X.mkreg(X.mkarray(X.Uint(width), num_channels))
    MASK = X.mkreg(X.mkarray(X.Uint(num_channels), num_groups))
    sum_t = X.Uint(width + num_channels.bit_length())
    SUM = X.mkreg(X.mkarray(sum_t, num_groups))
    COUNT = X.mkreg(X.mkarray(X.Uint(num_channels.bit_length()), num_groups))
    OVFL = X.mkreg(X.Bits(num_groups))
    ACTIVE = X.mkreg(X.mkarray(X.Uint(num_channels), num_groups))

    MaskedGroupSum(DIN=DIN,
                   MASK=MASK,
                   SUM=SUM,
                   COUNT=COUNT,
                   OVFL=OVFL,
                   ACTIVE=ACTIVE)

  @X.hdl_process(kind=X.INIT_PROCESS)
  def test_run(self):
    comb_random_checks(DIN, MASK, SUM, COUNT, OVFL, ACTIVE,
                       num_channels, num_groups, width, num_tests)
    comb_directed_checks(DIN, MASK, SUM, COUNT, OVFL, ACTIVE,
                         num_channels, num_groups, width)


# Non power-of-two geometry for the combinational path.
class TestCombSmall(X.Entity):

  ARGS = dict(num_tests=15,
              num_channels=3,
              num_groups=2,
              width=8)

  @X.hdl_process(kind=X.ROOT_PROCESS)
  def root(self):
    DIN = X.mkreg(X.mkarray(X.Uint(width), num_channels))
    MASK = X.mkreg(X.mkarray(X.Uint(num_channels), num_groups))
    sum_t = X.Uint(width + num_channels.bit_length())
    SUM = X.mkreg(X.mkarray(sum_t, num_groups))
    COUNT = X.mkreg(X.mkarray(X.Uint(num_channels.bit_length()), num_groups))
    OVFL = X.mkreg(X.Bits(num_groups))
    ACTIVE = X.mkreg(X.mkarray(X.Uint(num_channels), num_groups))

    MaskedGroupSum(DIN=DIN,
                   MASK=MASK,
                   SUM=SUM,
                   COUNT=COUNT,
                   OVFL=OVFL,
                   ACTIVE=ACTIVE)

  @X.hdl_process(kind=X.INIT_PROCESS)
  def test_run(self):
    comb_random_checks(DIN, MASK, SUM, COUNT, OVFL, ACTIVE,
                       num_channels, num_groups, width, num_tests)
    comb_directed_checks(DIN, MASK, SUM, COUNT, OVFL, ACTIVE,
                         num_channels, num_groups, width)


class Test(X.Entity):

  ARGS = dict(num_tests=40,
              num_channels=8,
              num_groups=3,
              width=8,
              clock_frequency=100e6) | GroupSampler.ARGS

  @X.hdl_process(kind=X.ROOT_PROCESS)
  def root(self):
    import py_misc_utils.utils as pyu

    from . import clock

    CLK = X.mkreg(X.BIT)

    clock.Clock(CLK=CLK,
                frequency=clock_frequency)

    RST_N = X.mkreg(X.BIT)
    DIN = X.mkreg(X.mkarray(X.Uint(width), num_channels))
    MASK = X.mkreg(X.mkarray(X.Uint(num_channels), num_groups))
    sum_t = X.Uint(width + num_channels.bit_length())
    SUM = X.mkreg(X.mkarray(sum_t, num_groups))
    COUNT = X.mkreg(X.mkarray(X.Uint(num_channels.bit_length()), num_groups))
    OVFL = X.mkreg(X.Bits(num_groups))
    VALID = X.mkreg(X.Bits(num_groups))
    ACTIVE = X.mkreg(X.mkarray(X.Uint(num_channels), num_groups))

    GroupSampler(CLK=CLK,
                 RST_N=RST_N,
                 DIN=DIN,
                 MASK=MASK,
                 SUM=SUM,
                 COUNT=COUNT,
                 OVFL=OVFL,
                 VALID=VALID,
                 ACTIVE=ACTIVE,
                 **pyu.mget(locals(), *GroupSampler.ARGS.keys(), as_dict=True))

  @X.hdl_process(kind=X.INIT_PROCESS)
  def test_run(self):
    reg_random_checks(CLK, RST_N, DIN, MASK, SUM, COUNT, OVFL, VALID, ACTIVE,
                      num_channels, num_groups, width, num_tests)
    reg_directed_checks(CLK, DIN, MASK, SUM, COUNT, OVFL, VALID, ACTIVE,
                        num_channels, num_groups, width)


# Small non power-of-two geometry for the registered path.
class TestSmall(X.Entity):

  ARGS = dict(num_tests=15,
              num_channels=3,
              num_groups=2,
              width=8,
              clock_frequency=100e6) | GroupSampler.ARGS

  @X.hdl_process(kind=X.ROOT_PROCESS)
  def root(self):
    import py_misc_utils.utils as pyu

    from . import clock

    CLK = X.mkreg(X.BIT)

    clock.Clock(CLK=CLK,
                frequency=clock_frequency)

    RST_N = X.mkreg(X.BIT)
    DIN = X.mkreg(X.mkarray(X.Uint(width), num_channels))
    MASK = X.mkreg(X.mkarray(X.Uint(num_channels), num_groups))
    sum_t = X.Uint(width + num_channels.bit_length())
    SUM = X.mkreg(X.mkarray(sum_t, num_groups))
    COUNT = X.mkreg(X.mkarray(X.Uint(num_channels.bit_length()), num_groups))
    OVFL = X.mkreg(X.Bits(num_groups))
    VALID = X.mkreg(X.Bits(num_groups))
    ACTIVE = X.mkreg(X.mkarray(X.Uint(num_channels), num_groups))

    GroupSampler(CLK=CLK,
                 RST_N=RST_N,
                 DIN=DIN,
                 MASK=MASK,
                 SUM=SUM,
                 COUNT=COUNT,
                 OVFL=OVFL,
                 VALID=VALID,
                 ACTIVE=ACTIVE,
                 **pyu.mget(locals(), *GroupSampler.ARGS.keys(), as_dict=True))

  @X.hdl_process(kind=X.INIT_PROCESS)
  def test_run(self):
    reg_random_checks(CLK, RST_N, DIN, MASK, SUM, COUNT, OVFL, VALID, ACTIVE,
                      num_channels, num_groups, width, num_tests)
    reg_directed_checks(CLK, DIN, MASK, SUM, COUNT, OVFL, VALID, ACTIVE,
                        num_channels, num_groups, width)


# Wider configuration with more channels per group, exercising the fixed bit
# layout of the extended sum close to the representable limit while keeping a
# steady data flow: every group receives its full input count each cycle.
class TestWide(X.Entity):

  ARGS = dict(num_tests=40,
              num_channels=16,
              num_groups=4,
              width=8,
              clock_frequency=100e6) | GroupSampler.ARGS

  @X.hdl_process(kind=X.ROOT_PROCESS)
  def root(self):
    import py_misc_utils.utils as pyu

    from . import clock

    CLK = X.mkreg(X.BIT)

    clock.Clock(CLK=CLK,
                frequency=clock_frequency)

    RST_N = X.mkreg(X.BIT)
    DIN = X.mkreg(X.mkarray(X.Uint(width), num_channels))
    MASK = X.mkreg(X.mkarray(X.Uint(num_channels), num_groups))
    sum_t = X.Uint(width + num_channels.bit_length())
    SUM = X.mkreg(X.mkarray(sum_t, num_groups))
    COUNT = X.mkreg(X.mkarray(X.Uint(num_channels.bit_length()), num_groups))
    OVFL = X.mkreg(X.Bits(num_groups))
    VALID = X.mkreg(X.Bits(num_groups))
    ACTIVE = X.mkreg(X.mkarray(X.Uint(num_channels), num_groups))

    GroupSampler(CLK=CLK,
                 RST_N=RST_N,
                 DIN=DIN,
                 MASK=MASK,
                 SUM=SUM,
                 COUNT=COUNT,
                 OVFL=OVFL,
                 VALID=VALID,
                 ACTIVE=ACTIVE,
                 **pyu.mget(locals(), *GroupSampler.ARGS.keys(), as_dict=True))

  @X.hdl_process(kind=X.INIT_PROCESS)
  def test_run(self):
    reg_random_checks(CLK, RST_N, DIN, MASK, SUM, COUNT, OVFL, VALID, ACTIVE,
                      num_channels, num_groups, width, num_tests)
    reg_directed_checks(CLK, DIN, MASK, SUM, COUNT, OVFL, VALID, ACTIVE,
                        num_channels, num_groups, width)


UNIT_TESTS = (TestCombSmall, TestComb, TestSmall, Test, TestWide)
