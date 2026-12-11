import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import py_misc_utils.utils as pyu

import pyxhdl as X

import test_utils as tu

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from examples.utils.sample_banks import (SampleBanks, bank_count_bits,
                                         bank_index_bits)


def port_inputs(num_banks, depth, width):
  word_t = X.Bits(width)
  index_t = X.Uint(bank_index_bits(num_banks))
  count_t = X.Uint(bank_count_bits(depth))

  return dict(
    CLK=X.mkwire(X.BIT),
    RST_N=X.mkwire(X.BIT),
    PUSH=X.mkwire(X.BIT),
    PUSH_BANK=X.mkwire(index_t),
    PUSH_DATA=X.mkwire(word_t),
    PURGE=X.mkwire(X.BIT),
    PURGE_BANK=X.mkwire(index_t),
    RD_READY=X.mkwire(X.BIT),
    RD_DATA=X.mkreg(word_t),
    RD_BANK=X.mkreg(index_t),
    RD_VALID=X.mkreg(X.BIT),
    BANK_HEAD=X.mkreg(X.mkarray(word_t, num_banks)),
    BANK_DATA=X.mkreg(X.mkarray(word_t, num_banks, depth)),
    BANK_COUNT=X.mkreg(X.mkarray(count_t, num_banks)),
    BANK_VALID=X.mkreg(X.Bits(num_banks)),
    BANK_FULL=X.mkreg(X.Bits(num_banks)),
    PUSHED=X.mkreg(X.Bits(num_banks)),
    PURGED=X.mkreg(X.Bits(num_banks)),
    DROPPED=X.mkreg(X.BIT),
  )


class LegacyGroupClear(X.Entity):
  """The original in-place group clear, kept as the compatibility reference."""

  PORTS = 'A, IDX, =Q'

  @X.hdl_process(proc_mode='comb')
  def run():
    Q = A
    Q[IDX] = 0


class SampleBanks3(X.Entity):

  PORTS = SampleBanks.PORTS

  @X.hdl_process(kind=X.ROOT_PROCESS)
  def root(self):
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


class SampleBanks5(X.Entity):

  PORTS = SampleBanks.PORTS

  @X.hdl_process(kind=X.ROOT_PROCESS)
  def root(self):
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


_DEFAULT_TOOL_DIR = r'F:\GSB\rt-1212\tools\cad\oss-cad-suite\bin'


def _find_tool(name):
  path = shutil.which(name)
  if path is None:
    candidate = os.path.join(_DEFAULT_TOOL_DIR, name + '.exe')
    if os.path.isfile(candidate):
      path = candidate

  return path


def icarus_tools():
  iverilog = _find_tool('iverilog')
  vvp = _find_tool('vvp')
  if iverilog is None or vvp is None:
    return None

  return iverilog, vvp


def generate_entity_source(entity, inputs):
  code = tu.generate_code(entity, inputs, 'verilog')
  source = '\n'.join(code)
  marker = f'module {entity.__name__}'

  return source[source.rfind(marker):]


def run_icarus(design, testbench):
  tools = icarus_tools()
  if tools is None:
    raise unittest.SkipTest('Icarus Verilog is not available')
  iverilog, vvp = tools

  with tempfile.TemporaryDirectory(prefix='sample-banks-') as tmp_path:
    with open(os.path.join(tmp_path, 'dut.sv'), mode='w') as dfd:
      dfd.write(design)

    with open(os.path.join(tmp_path, 'tb.sv'), mode='w') as tfd:
      tfd.write(testbench)

    cresult = subprocess.run([iverilog, '-g2012', '-s', 'tb', '-o', 'run.vvp',
                              'dut.sv', 'tb.sv'],
                             cwd=tmp_path, capture_output=True, text=True)
    if cresult.returncode != 0:
      raise AssertionError('iverilog failed:\n' + cresult.stdout + cresult.stderr)

    rresult = subprocess.run([vvp, 'run.vvp'], cwd=tmp_path,
                             capture_output=True, text=True)
    if rresult.returncode != 0:
      raise AssertionError('vvp failed:\n' + rresult.stdout + rresult.stderr)

    return rresult.stdout.splitlines()


LEGACY_TB = r"""
`timescale 1 ns / 100 ps
module tb;
  logic [7: 0] A[3];
  logic [1: 0] IDX;
  wire [7: 0] Q[3];

  LegacyGroupClear dut(.*);

  initial begin
    A[0] = 8'd17; A[1] = 8'd34; A[2] = 8'd51;
    IDX = 2'd1;
    #1 $display("ROW %0h %0h %0h", Q[0], Q[1], Q[2]);
    $finish;
  end
endmodule
"""


SEMANTICS_TB = r"""
`timescale 1 ns / 100 ps
module tb;
  logic CLK = 0;
  always #5 CLK = ~CLK;

  logic RST_N = 0;
  logic PUSH = 0;
  logic [1: 0] PUSH_BANK = 0;
  logic [7: 0] PUSH_DATA = 0;
  logic PURGE = 0;
  logic [1: 0] PURGE_BANK = 0;
  logic RD_READY = 0;

  logic [7: 0] RD_DATA;
  logic [1: 0] RD_BANK;
  logic RD_VALID;

  logic [7: 0] BANK_HEAD[3];
  logic [7: 0] BANK_DATA[3][4];
  logic [2: 0] BANK_COUNT[3];
  logic [2: 0] BANK_VALID, BANK_FULL, PUSHED, PURGED;
  logic DROPPED;

  SampleBanks dut(.*);

  integer errors = 0;

  task automatic check(input [63: 0] got, input [63: 0] want, input string tag);
    if (got !== want) begin
      errors = errors + 1;
      $display("MISMATCH %s got=%0h want=%0h", tag, got, want);
    end
  endtask

  initial begin
    repeat (3) @(posedge CLK);
    RST_N = 1;
    @(negedge CLK);
    #1;
    check(BANK_VALID, 3'b000, "reset_valid");
    check(RD_VALID, 1'b0, "reset_rd_valid");

    // Fill the three banks with 17, 34 and 51, one sample per cycle.
    PUSH = 1; PUSH_BANK = 0; PUSH_DATA = 8'd17;
    @(posedge CLK); #1;
    check(PUSHED, 3'b001, "fill0_pushed");
    check(DROPPED, 1'b0, "fill0_dropped");
    @(negedge CLK); PUSH = 0; #1;

    PUSH = 1; PUSH_BANK = 1; PUSH_DATA = 8'd34;
    @(posedge CLK); #1;
    check(PUSHED, 3'b010, "fill1_pushed");
    @(negedge CLK); PUSH = 0; #1;

    PUSH = 1; PUSH_BANK = 2; PUSH_DATA = 8'd51;
    @(posedge CLK); #1;
    check(PUSHED, 3'b100, "fill2_pushed");
    @(negedge CLK); PUSH = 0; #1;

    check(BANK_DATA[0][0], 8'd17, "fill_bank0");
    check(BANK_DATA[1][0], 8'd34, "fill_bank1");
    check(BANK_DATA[2][0], 8'd51, "fill_bank2");
    check(BANK_VALID, 3'b111, "fill_valid");

    // Clear only the second bank. The physical readback is 17, 0, 51.
    PURGE = 1; PURGE_BANK = 1;
    @(posedge CLK); #1;
    check(PURGED, 3'b010, "purge2_purged");
    check(PUSHED, 3'b000, "purge2_pushed");
    check(DROPPED, 1'b0, "purge2_dropped");
    @(negedge CLK); PURGE = 0; #1;

    check(BANK_DATA[0][0], 8'd17, "purge2_bank0");
    check(BANK_DATA[2][0], 8'd51, "purge2_bank2");
    check(BANK_COUNT[1], 3'd0, "purge2_count1");
    check(BANK_VALID, 3'b101, "purge2_valid");
    check(BANK_DATA[1][0], 8'd0, "purge2_data1_0");
    check(BANK_DATA[1][3], 8'd0, "purge2_data1_3");

    // Clear one bank while another bank accepts a new sample in the very same
    // clock edge.
    PURGE = 1; PURGE_BANK = 1; PUSH = 1; PUSH_BANK = 2; PUSH_DATA = 8'h5A;
    @(posedge CLK); #1;
    check(PURGED, 3'b010, "split_purged");
    check(PUSHED, 3'b100, "split_pushed");
    check(DROPPED, 1'b0, "split_dropped");
    @(negedge CLK); PURGE = 0; PUSH = 0; #1;

    check(BANK_COUNT[1], 3'd0, "split_count1");
    check(BANK_COUNT[2], 3'd2, "split_count2");
    check(BANK_HEAD[2], 8'h5A, "split_head2");
    check(BANK_DATA[2][0], 8'h5A, "split_data2_0");
    check(BANK_DATA[2][1], 8'd51, "split_data2_1");

    // Clear and push the same bank on the same edge.
    PURGE = 1; PURGE_BANK = 2; PUSH = 1; PUSH_BANK = 2; PUSH_DATA = 8'h7E;
    @(posedge CLK); #1;
    check(PURGED, 3'b100, "same_purged");
    check(PUSHED, 3'b100, "same_pushed");
    check(DROPPED, 1'b0, "same_dropped");
    @(negedge CLK); PURGE = 0; PUSH = 0; #1;

    check(BANK_COUNT[2], 3'd1, "same_count2");
    check(BANK_HEAD[2], 8'h7E, "same_head2");
    check(BANK_DATA[2][0], 8'h7E, "same_data2_0");
    check(BANK_DATA[2][1], 8'd0, "same_data2_1");

    // The receiver was stalled for the whole run, so the published sample kept
    // both its value and its bank tag (the first push, bank 0 -> 17).
    check(RD_VALID, 1'b1, "stalled_rd_valid");
    check(RD_DATA, 8'd17, "stalled_rd_data");
    check(RD_BANK, 2'd0, "stalled_rd_bank");

    RD_READY = 1;
    @(posedge CLK); #1;
    check(RD_VALID, 1'b0, "consume_rd_valid");
    @(negedge CLK); RD_READY = 0; #1;

    // A legal zero sample is data, not an empty slot.
    PUSH = 1; PUSH_BANK = 1; PUSH_DATA = 8'd0;
    @(posedge CLK); #1;
    check(PUSHED, 3'b010, "zero_pushed");
    check(DROPPED, 1'b0, "zero_dropped");
    @(negedge CLK); PUSH = 0; #1;

    check(BANK_COUNT[1], 3'd1, "zero_count1");
    check(BANK_VALID[1], 1'b1, "zero_valid1");
    check(BANK_HEAD[1], 8'd0, "zero_head1");
    check(RD_VALID, 1'b1, "zero_rd_valid");
    check(RD_DATA, 8'd0, "zero_rd_data");
    check(RD_BANK, 2'd1, "zero_rd_bank");

    // An index which is not an active bank touches no storage.
    PUSH = 1; PUSH_BANK = 2'd3; PUSH_DATA = 8'hAA;
    @(posedge CLK); #1;
    check(DROPPED, 1'b1, "bad_push_dropped");
    check(PUSHED, 3'b000, "bad_push_pushed");
    @(negedge CLK); PUSH = 0; #1;

    PURGE = 1; PURGE_BANK = 2'd3;
    @(posedge CLK); #1;
    check(DROPPED, 1'b1, "bad_purge_dropped");
    check(PURGED, 3'b000, "bad_purge_purged");
    @(negedge CLK); PURGE = 0; #1;

    check(BANK_HEAD[0], 8'd17, "bad_keep_head0");
    check(BANK_HEAD[1], 8'd0, "bad_keep_head1");
    check(BANK_HEAD[2], 8'h7E, "bad_keep_head2");
    check(BANK_VALID, 3'b111, "bad_keep_valid");

    // Clearing the bank which owns the published zero must not disturb it while
    // the receiver is stalled.
    PURGE = 1; PURGE_BANK = 1;
    @(posedge CLK); #1;
    check(PURGED, 3'b010, "late_purged");
    @(negedge CLK); PURGE = 0; #1;

    check(BANK_COUNT[1], 3'd0, "late_count1");
    check(BANK_VALID, 3'b101, "late_valid");
    check(RD_VALID, 1'b1, "late_rd_valid");
    check(RD_DATA, 8'd0, "late_rd_data");
    check(RD_BANK, 2'd1, "late_rd_bank");

    RD_READY = 1;
    @(posedge CLK); #1;
    check(RD_VALID, 1'b0, "final_rd_valid");
    @(negedge CLK); RD_READY = 0; #1;

    if (errors != 0)
      $display("ERRORS %0d", errors);
    else
      $display("OK");

    $finish;
  end
endmodule
"""


class TestSampleBanks(unittest.TestCase):

  def test_three_banks(self):
    inputs = port_inputs(3, 4, 8)

    tu.run(self, tu.test_name(self, pyu.fname()), SampleBanks3, inputs)

  def test_five_banks(self):
    inputs = port_inputs(5, 8, 16)

    tu.run(self, tu.test_name(self, pyu.fname()), SampleBanks5, inputs)

  def test_legacy_clear_readback(self):
    inputs = dict(
      A=X.mkwire(X.Uint(3, 8)),
      IDX=X.mkwire(X.Uint(2)),
      Q=X.mkwire(X.Uint(3, 8)),
    )

    design = generate_entity_source(LegacyGroupClear, inputs)

    rows = run_icarus(design, LEGACY_TB)
    # The pre-existing behaviour is preserved: 17, 0, 51.
    self.assertIn('ROW 11 0 33', rows)

  def test_semantics(self):
    inputs = port_inputs(3, 4, 8)

    design = generate_entity_source(SampleBanks3, inputs)

    rows = run_icarus(design, SEMANTICS_TB)
    mismatches = [row for row in rows if row.startswith('MISMATCH')]

    self.assertEqual(mismatches, [], '\n'.join(rows))
    self.assertIn('OK', rows, '\n'.join(rows))


class _BankModel:
  """Reference model of the SampleBanks contract (one call per clock edge)."""

  def __init__(self, num_banks, depth):
    self.num_banks = num_banks
    self.depth = depth
    self.data = [[0] * depth for _ in range(num_banks)]
    self.count = [0] * num_banks
    self.rd_data = 0
    self.rd_bank = 0
    self.rd_valid = 0

  def step(self, push, push_bank, push_data, purge, purge_bank, rd_ready):
    push_sel, purge_sel = 0, 0

    for i in range(self.num_banks):
      purge_i = purge == 1 and purge_bank == i
      push_i = push == 1 and push_bank == i

      if purge_i:
        self.count[i] = 0
        self.data[i] = [0] * self.depth
        purge_sel |= 1 << i
        if push_i:
          self.data[i][0] = push_data
          self.count[i] = 1
          push_sel |= 1 << i
      elif push_i:
        self.data[i] = [push_data] + self.data[i][: self.depth - 1]
        if self.count[i] != self.depth:
          self.count[i] += 1
        push_sel |= 1 << i

    dropped = 1 if ((push == 1 and push_sel == 0) or
                    (purge == 1 and purge_sel == 0)) else 0

    if push == 1 and push_sel != 0 and (self.rd_valid == 0 or rd_ready == 1):
      self.rd_data, self.rd_bank, self.rd_valid = push_data, push_bank, 1
    elif rd_ready == 1:
      self.rd_valid = 0

    valid = sum(1 << i for i in range(self.num_banks) if self.count[i] != 0)
    full = sum(1 << i for i in range(self.num_banks) if self.count[i] == self.depth)

    return dict(push_sel=push_sel, purge_sel=purge_sel, dropped=dropped,
                valid=valid, full=full, count=list(self.count),
                data=[list(row) for row in self.data],
                rd=(self.rd_data, self.rd_bank, self.rd_valid))


def _random_stimulus(num_banks, depth, width, cycles, seed):
  import random

  rnd = random.Random(seed)
  max_index = (1 << bank_index_bits(num_banks)) - 1
  invalid = [v for v in range(max_index + 1) if v >= num_banks]

  def pick_index():
    if invalid and rnd.random() < 0.25:
      return rnd.choice(invalid)

    return rnd.randrange(num_banks)

  model = _BankModel(num_banks, depth)
  stim = []
  for _ in range(cycles):
    push = rnd.randint(0, 1)
    purge = rnd.randint(0, 1)
    push_bank = pick_index()
    purge_bank = pick_index()
    push_data = rnd.randint(0, 2 ** width - 1)
    rd_ready = rnd.randint(0, 1)

    snap = model.step(push, push_bank, push_data, purge, purge_bank, rd_ready)
    stim.append((push, push_bank, push_data, purge, purge_bank, rd_ready, snap))

  return stim


def _model_testbench(num_banks, depth, width, stim):
  ibits = bank_index_bits(num_banks)
  cbits = bank_count_bits(depth)

  L = []
  L.append('`timescale 1 ns / 100 ps')
  L.append('module tb;')
  L.append('  logic CLK = 0;')
  L.append('  always #5 CLK = ~CLK;')
  L.append('  logic RST_N, PUSH, PURGE, RD_READY;')
  L.append(f'  logic [{ibits - 1}: 0] PUSH_BANK, PURGE_BANK, RD_BANK;')
  L.append(f'  logic [{width - 1}: 0] PUSH_DATA, RD_DATA;')
  L.append('  logic RD_VALID;')
  L.append(f'  logic [{width - 1}: 0] BANK_HEAD[{num_banks}];')
  L.append(f'  logic [{width - 1}: 0] BANK_DATA[{num_banks}][{depth}];')
  L.append(f'  logic [{cbits - 1}: 0] BANK_COUNT[{num_banks}];')
  L.append(f'  logic [{num_banks - 1}: 0] BANK_VALID, BANK_FULL, PUSHED, PURGED;')
  L.append('  logic DROPPED;')
  L.append('  SampleBanks dut(.*);')
  L.append('  integer errors;')
  L.append('  initial begin')
  L.append('    errors = 0;')
  L.append('    RST_N = 0; PUSH = 0; PURGE = 0; RD_READY = 0;')
  L.append('    PUSH_BANK = 0; PURGE_BANK = 0; PUSH_DATA = 0;')
  L.append('    repeat (3) @(posedge CLK);')
  L.append('    RST_N = 1;')
  L.append('    @(negedge CLK);')

  for n, (push, pb, pdata, purge, pbank, rd_ready, snap) in enumerate(stim):
    L.append(f'    PUSH = {push}; PUSH_BANK = {pb}; PUSH_DATA = {pdata}; '
             f'PURGE = {purge}; PURGE_BANK = {pbank}; RD_READY = {rd_ready};')
    L.append('    @(posedge CLK); #1;')

    def check(expr, want, tag):
      L.append(f'    if ({expr} !== {want}) begin errors = errors + 1; '
               f'$display("MISMATCH cycle {n} {tag} got=%0h want=%0h", '
               f'{expr}, {want}); end')

    check('PUSHED', f"{num_banks}'d{snap['push_sel']}", 'PUSHED')
    check('PURGED', f"{num_banks}'d{snap['purge_sel']}", 'PURGED')
    check('DROPPED', f"1'b{snap['dropped']}", 'DROPPED')
    check('BANK_VALID', f"{num_banks}'d{snap['valid']}", 'BANK_VALID')
    check('BANK_FULL', f"{num_banks}'d{snap['full']}", 'BANK_FULL')
    check('RD_VALID', f"1'b{snap['rd'][2]}", 'RD_VALID')
    if snap['rd'][2]:
      check('RD_DATA', f"{width}'d{snap['rd'][0]}", 'RD_DATA')
      check('RD_BANK', f"{ibits}'d{snap['rd'][1]}", 'RD_BANK')

    for i in range(num_banks):
      check(f'BANK_COUNT[{i}]', f"{cbits}'d{snap['count'][i]}", f'BANK_COUNT[{i}]')
      check(f'BANK_HEAD[{i}]', f"{width}'d{snap['data'][i][0]}", f'BANK_HEAD[{i}]')
      for s in range(depth):
        check(f'BANK_DATA[{i}][{s}]', f"{width}'d{snap['data'][i][s]}",
              f'BANK_DATA[{i}][{s}]')

    L.append('    @(negedge CLK);')

  L.append('    if (errors != 0) $display("ERRORS %0d", errors);')
  L.append('    else $display("OK");')
  L.append('    $finish;')
  L.append('  end')
  L.append('endmodule')

  return '\n'.join(L)


class TestSampleBanksModel(unittest.TestCase):
  """Randomized checks of the generated HDL against the reference model."""

  CONFIGS = ((3, 4, 8), (5, 8, 12), (2, 1, 8), (7, 2, 4), (1, 1, 4), (2, 2, 4))

  def _check_config(self, num_banks, depth, width):
    inputs = port_inputs(num_banks, depth, width)
    design = generate_entity_source(SampleBanks, inputs)

    for seed in range(3):
      stim = _random_stimulus(num_banks, depth, width, 60, seed)
      tb = _model_testbench(num_banks, depth, width, stim)

      rows = run_icarus(design, tb)
      mismatches = [row for row in rows if row.startswith('MISMATCH')]

      self.assertEqual(mismatches, [], f'cfg={(num_banks, depth, width)} seed={seed}\n' +
                       '\n'.join(rows))
      self.assertIn('OK', rows, f'cfg={(num_banks, depth, width)} seed={seed}\n' +
                    '\n'.join(rows))

  def test_configs(self):
    for config in self.CONFIGS:
      self._check_config(*config)
