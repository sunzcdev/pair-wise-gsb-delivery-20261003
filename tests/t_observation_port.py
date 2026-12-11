import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))

import pyxhdl as X  # noqa: E402
from test_utils import generate_code  # noqa: E402


EXAMPLE_PATH = ROOT / 'examples' / 'utils' / 'observation_port.py'
SPEC = importlib.util.spec_from_file_location('gsb_observation_port', EXAMPLE_PATH)
observation_port = importlib.util.module_from_spec(SPEC)
sys.modules['gsb_observation_port'] = observation_port
SPEC.loader.exec_module(observation_port)


def icarus_tools():
  iverilog = shutil.which('iverilog') or r'F:\GSB\rt-1212\tools\cad\oss-cad-suite\bin\iverilog.exe'
  vvp = shutil.which('vvp') or r'F:\GSB\rt-1212\tools\cad\oss-cad-suite\bin\vvp.exe'
  if not Path(iverilog).is_file() or not Path(vvp).is_file():
    return None
  return iverilog, vvp


def generate_module(entity, inputs):
  source = '\n'.join(generate_code(entity, inputs, 'verilog'))
  marker = f'module {entity.__name__}'
  return source[source.rfind(marker):]


def run_icarus(design, testbench):
  tools = icarus_tools()
  if tools is None:
    raise unittest.SkipTest('Icarus Verilog is not available')

  iverilog, vvp = tools
  env = os.environ.copy()
  tool_dir = str(Path(iverilog).parent)
  env['PATH'] = tool_dir + os.pathsep + env.get('PATH', '')

  with tempfile.TemporaryDirectory(prefix='observation-test-') as temporary:
    work = Path(temporary)
    (work / 'dut.sv').write_text(design, encoding='utf-8')
    (work / 'tb.sv').write_text(testbench, encoding='utf-8')

    compile_result = subprocess.run(
        [iverilog, '-g2012', '-s', 'tb', '-o', 'run.vvp', 'dut.sv', 'tb.sv'],
        cwd=work, capture_output=True, text=True, env=env, timeout=60)
    if compile_result.returncode != 0:
      raise AssertionError('Icarus compilation failed:\n' +
                           compile_result.stdout + compile_result.stderr)

    simulation_result = subprocess.run(
        [vvp, 'run.vvp'], cwd=work, capture_output=True, text=True, env=env, timeout=60)
    if simulation_result.returncode != 0:
      raise AssertionError('Icarus simulation failed:\n' +
                           simulation_result.stdout + simulation_result.stderr)

    return simulation_result.stdout.splitlines()


RECORDER_TB = r'''
`timescale 1ns/100ps
module tb;
  logic CLK = 0;
  always #5 CLK = ~CLK;
  logic RST_N = 0;
  logic [3:0] A = 0;
  logic [2:0] FMT_WIDTH = 4;
  logic FMT_SIGNED = 0, ACCEPT = 0, READ = 0;
  logic READY, HEAD_VALID;
  logic [2:0] OCCUPY, STATUS, REC_WIDTH;
  logic REC_SIGNED;
  logic [7:0] SEQ;
  logic signed [7:0] WIDE_Q;
  logic [3:0] NARROW_Q;
  TypedObservationRecorder dut(.*);

  task automatic row(input string tag);
    #1;
    $display("ROW,%s,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0h,%0h",
             tag, RST_N, STATUS, HEAD_VALID, OCCUPY, READY, SEQ,
             REC_WIDTH, REC_SIGNED, WIDE_Q, NARROW_Q);
  endtask

  task automatic accept(input [3:0] a, input [2:0] w, input s);
    @(negedge CLK);
    A = a; FMT_WIDTH = w; FMT_SIGNED = s; ACCEPT = 1;
    @(posedge CLK); #1; ACCEPT = 0;
  endtask

  task automatic read_one;
    @(negedge CLK); READ = 1;
    @(posedge CLK); #1; READ = 0;
  endtask

  initial begin
    repeat (2) @(posedge CLK);
    row("reset");
    @(negedge CLK); RST_N = 1;
    @(posedge CLK); #1; row("idle");

    accept(8, 4, 0); row("u4_8_seq1");
    accept(15, 4, 0); row("u4_15_pending_seq2");
    accept(8, 4, 1); row("s4_8_newcfg_seq3_head_old");
    accept(15, 4, 1); row("s4_15_defaultlike_seq4_full");

    read_one; row("read_head_seq2_u15");
    read_one; row("read_head_seq3_s8_minus8");
    read_one; row("read_head_seq4_s15_minus1");
    read_one; row("drained_idle_default");

    accept(15, 4, 1); row("pause_seq5");
    repeat (3) @(posedge CLK); #1; row("paused_three_cycles");
    read_one; row("after_pause_read_empty");
    READ = 1;
    repeat (2) @(posedge CLK); #1;
    READ = 0;
    row("empty_repeated_reads");

    @(negedge CLK);
    A = 8; FMT_WIDTH = 4; FMT_SIGNED = 0; ACCEPT = 1; READ = 1;
    @(posedge CLK); #1; ACCEPT = 0; READ = 0;
    row("simultaneous_push_empty");

    @(negedge CLK);
    A = 15; FMT_WIDTH = 4; FMT_SIGNED = 0; ACCEPT = 1; READ = 1;
    @(posedge CLK); #1; ACCEPT = 0; READ = 0;
    row("simultaneous_pop_push_head_seq7");

    read_one; row("simultaneous_drain_idle");

    accept(4, 3, 1); row("width3_signed_100_minus4");
    read_one; row("width3_read_drain");
    $finish;
  end
endmodule
'''


def parse_recorder_rows(lines):
  rows = {}
  for line in lines:
    if not line.startswith('ROW,'):
      continue
    parts = line.strip().split(',')
    wide_raw = int(parts[10], 16)
    narrow_raw = int(parts[11], 16)
    rows[parts[1]] = dict(
        rst=int(parts[2]), status=int(parts[3]), head_valid=int(parts[4]),
        occupy=int(parts[5]), ready=int(parts[6]), seq=int(parts[7]),
        width=int(parts[8]), signed=int(parts[9]), wide_raw=wide_raw,
        wide_signed=wide_raw - 256 if wide_raw >= 128 else wide_raw,
        narrow_raw=narrow_raw)
  return rows


class ObservationPortTest(unittest.TestCase):

  def test_legacy_unsigned_signed_and_reset_literal(self):
    unsigned_inputs = dict(
        A=X.mkwire(X.Uint(4)), Q=X.mkwire(X.Uint(8)))
    unsigned_tb = r'''
module tb;
  logic [3:0] A;
  logic [7:0] Q;
  LegacyUnsignedObservation dut(.*);
  initial begin
    A = 8;
    #5 $display("LEGACY_U %0d %h", Q, Q);
    A = 15;
    #5 $display("LEGACY_U %0d %h", Q, Q);
    $finish;
  end
endmodule
'''
    lines = run_icarus(
        generate_module(observation_port.LegacyUnsignedObservation, unsigned_inputs),
        unsigned_tb)
    values = [line for line in lines if line.startswith('LEGACY_U ')]
    self.assertEqual(values, ['LEGACY_U 8 08', 'LEGACY_U 15 0f'], values)

    signed_inputs = dict(
        A=X.mkwire(X.Sint(4)), Q=X.mkwire(X.Sint(8)))
    signed_tb = r'''
module tb;
  logic signed [3:0] A;
  logic signed [7:0] Q;
  LegacySignedObservation dut(.*);
  initial begin
    A = 8;
    #5 $display("LEGACY_S %0d %h", Q, Q);
    A = 15;
    #5 $display("LEGACY_S %0d %h", Q, Q);
    $finish;
  end
endmodule
'''
    lines = run_icarus(
        generate_module(observation_port.LegacySignedObservation, signed_inputs),
        signed_tb)
    values = [line for line in lines if line.startswith('LEGACY_S ')]
    self.assertEqual(values, ['LEGACY_S -8 f8', 'LEGACY_S -1 ff'], values)

    reset_inputs = dict(R=X.mkwire(X.Sint(8)))
    reset_tb = r'''
module tb;
  logic signed [7:0] R;
  ResetDefaultLiteral dut(.*);
  initial begin
    #1 $display("RESET_DEFAULT %0d %h", R, R);
    $finish;
  end
endmodule
'''
    lines = run_icarus(
        generate_module(observation_port.ResetDefaultLiteral, reset_inputs),
        reset_tb)
    self.assertIn('RESET_DEFAULT -1 ff', lines)

  def test_typed_recorder_preserves_records_types_and_boundaries(self):
    inputs = dict(
        CLK=X.mkwire(X.BIT), RST_N=X.mkwire(X.BIT), A=X.mkwire(X.Uint(4)),
        FMT_WIDTH=X.mkwire(X.Uint(3)), FMT_SIGNED=X.mkwire(X.BIT),
        ACCEPT=X.mkwire(X.BIT), READ=X.mkwire(X.BIT), READY=X.mkwire(X.BIT),
        OCCUPY=X.mkwire(X.Uint(3)), STATUS=X.mkwire(X.Uint(2)),
        HEAD_VALID=X.mkwire(X.BIT), WIDE_Q=X.mkwire(X.Sint(8)),
        NARROW_Q=X.mkwire(X.Uint(4)), REC_WIDTH=X.mkwire(X.Uint(3)),
        REC_SIGNED=X.mkwire(X.BIT), SEQ=X.mkwire(X.Uint(8)))

    design = generate_module(observation_port.TypedObservationRecorder, inputs)
    rows = parse_recorder_rows(run_icarus(design, RECORDER_TB))

    self.assertEqual(rows['reset'], dict(
        rst=0, status=observation_port.OBS_DEFAULT, head_valid=0, occupy=0,
        ready=1, seq=0, width=4, signed=1, wide_raw=0xff, wide_signed=-1,
        narrow_raw=0xf))
    self.assertEqual(rows['idle']['status'], observation_port.OBS_IDLE)
    self.assertEqual((rows['idle']['wide_signed'], rows['idle']['seq']), (-1, 0))

    self.assertEqual(rows['u4_8_seq1'], dict(
        rst=1, status=observation_port.OBS_RECORD, head_valid=1, occupy=1,
        ready=1, seq=1, width=4, signed=0, wide_raw=0x08, wide_signed=8,
        narrow_raw=0x8))
    # Two later records are queued, but the head still belongs to seq 1 and
    # keeps its original unsigned-four-bit declaration.
    self.assertEqual((rows['u4_15_pending_seq2']['seq'],
                      rows['u4_15_pending_seq2']['occupy'],
                      rows['u4_15_pending_seq2']['wide_signed']), (1, 2, 8))
    self.assertEqual((rows['s4_8_newcfg_seq3_head_old']['seq'],
                      rows['s4_8_newcfg_seq3_head_old']['signed'],
                      rows['s4_8_newcfg_seq3_head_old']['wide_signed']), (1, 0, 8))
    self.assertEqual((rows['s4_15_defaultlike_seq4_full']['occupy'],
                      rows['s4_15_defaultlike_seq4_full']['ready']), (4, 0))

    self.assertEqual((rows['read_head_seq2_u15']['seq'],
                      rows['read_head_seq2_u15']['signed'],
                      rows['read_head_seq2_u15']['wide_signed'],
                      rows['read_head_seq2_u15']['narrow_raw']), (2, 0, 15, 0xf))
    self.assertEqual((rows['read_head_seq3_s8_minus8']['seq'],
                      rows['read_head_seq3_s8_minus8']['signed'],
                      rows['read_head_seq3_s8_minus8']['wide_raw'],
                      rows['read_head_seq3_s8_minus8']['wide_signed']),
                     (3, 1, 0xf8, -8))
    # The decisive ambiguous case: signed pattern 15 has the same eight-bit
    # bitmap and numeric value as the reset default, but this row is a real
    # accepted record with STATUS=RECORD and SEQ=4.
    self.assertEqual(rows['read_head_seq4_s15_minus1'], dict(
        rst=1, status=observation_port.OBS_RECORD, head_valid=1, occupy=1,
        ready=1, seq=4, width=4, signed=1, wide_raw=0xff, wide_signed=-1,
        narrow_raw=0xf))
    self.assertEqual(rows['drained_idle_default']['status'],
                     observation_port.OBS_IDLE)
    self.assertEqual((rows['drained_idle_default']['seq'],
                      rows['drained_idle_default']['occupy']), (0, 0))

    # Pausing reads does not consume or alter the published record.
    self.assertEqual((rows['pause_seq5']['status'], rows['pause_seq5']['seq'],
                      rows['pause_seq5']['wide_signed'], rows['pause_seq5']['occupy']),
                     (observation_port.OBS_RECORD, 5, -1, 1))
    self.assertEqual(rows['paused_three_cycles'], rows['pause_seq5'])
    self.assertEqual(rows['after_pause_read_empty']['status'],
                     observation_port.OBS_IDLE)
    self.assertEqual(rows['empty_repeated_reads']['occupy'], 0)

    # One-cycle accept/read overlap keeps throughput and FIFO order.
    self.assertEqual((rows['simultaneous_push_empty']['seq'],
                      rows['simultaneous_push_empty']['wide_signed']), (6, 8))
    self.assertEqual((rows['simultaneous_pop_push_head_seq7']['seq'],
                      rows['simultaneous_pop_push_head_seq7']['signed'],
                      rows['simultaneous_pop_push_head_seq7']['wide_signed'],
                      rows['simultaneous_pop_push_head_seq7']['occupy']), (7, 0, 15, 1))
    self.assertEqual(rows['simultaneous_drain_idle']['status'],
                     observation_port.OBS_IDLE)

    # A narrower signed board format is interpreted with its own range.
    self.assertEqual((rows['width3_signed_100_minus4']['width'],
                      rows['width3_signed_100_minus4']['signed'],
                      rows['width3_signed_100_minus4']['wide_raw'],
                      rows['width3_signed_100_minus4']['wide_signed'],
                      rows['width3_signed_100_minus4']['narrow_raw']),
                     (3, 1, 0xfc, -4, 0xc))
    self.assertEqual(rows['width3_read_drain']['status'],
                     observation_port.OBS_IDLE)


  def test_width_change_keeps_pending_record_format(self):
    inputs = dict(
        CLK=X.mkwire(X.BIT), RST_N=X.mkwire(X.BIT), A=X.mkwire(X.Uint(4)),
        FMT_WIDTH=X.mkwire(X.Uint(3)), FMT_SIGNED=X.mkwire(X.BIT),
        ACCEPT=X.mkwire(X.BIT), READ=X.mkwire(X.BIT), READY=X.mkwire(X.BIT),
        OCCUPY=X.mkwire(X.Uint(3)), STATUS=X.mkwire(X.Uint(2)),
        HEAD_VALID=X.mkwire(X.BIT), WIDE_Q=X.mkwire(X.Sint(8)),
        NARROW_Q=X.mkwire(X.Uint(4)), REC_WIDTH=X.mkwire(X.Uint(3)),
        REC_SIGNED=X.mkwire(X.BIT), SEQ=X.mkwire(X.Uint(8)))
    testbench = r'''
`timescale 1ns/100ps
module tb;
  logic CLK = 0;
  always #5 CLK = ~CLK;
  logic RST_N = 0;
  logic [3:0] A = 0;
  logic [2:0] FMT_WIDTH = 4;
  logic FMT_SIGNED = 0, ACCEPT = 0, READ = 0;
  logic READY, HEAD_VALID;
  logic [2:0] OCCUPY, STATUS, REC_WIDTH;
  logic REC_SIGNED;
  logic [7:0] SEQ;
  logic signed [7:0] WIDE_Q;
  logic [3:0] NARROW_Q;
  TypedObservationRecorder dut(.*);

  task automatic row(input string tag);
    #1;
    $display("ROW,%s,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0h,%0h",
             tag, RST_N, STATUS, HEAD_VALID, OCCUPY, READY, SEQ,
             REC_WIDTH, REC_SIGNED, WIDE_Q, NARROW_Q);
  endtask

  task automatic accept(input [3:0] a, input [2:0] w, input s);
    @(negedge CLK);
    A = a; FMT_WIDTH = w; FMT_SIGNED = s; ACCEPT = 1;
    @(posedge CLK); #1; ACCEPT = 0;
  endtask

  task automatic read_one;
    @(negedge CLK); READ = 1;
    @(posedge CLK); #1; READ = 0;
  endtask

  initial begin
    repeat (2) @(posedge CLK);
    @(negedge CLK); RST_N = 1;
    @(posedge CLK); #1;

    accept(15, 4, 0);
    row("old_width4_unsigned_seq1");
    accept(4, 3, 1);
    row("new_width3_signed_seq2_behind_old");
    read_one;
    row("read_old_record_reveals_new_head");
    read_one;
    row("final_drained");
    $finish;
  end
endmodule
'''
    rows = parse_recorder_rows(
        run_icarus(generate_module(observation_port.TypedObservationRecorder, inputs),
                   testbench))

    self.assertEqual(rows['old_width4_unsigned_seq1'], dict(
        rst=1, status=observation_port.OBS_RECORD, head_valid=1, occupy=1,
        ready=1, seq=1, width=4, signed=0, wide_raw=0x0f, wide_signed=15,
        narrow_raw=0xf))
    # Reconfiguring to width 3/signed does not rewrite the published old
    # record.  The head is still seq 1 with its original U4 declaration.
    self.assertEqual(rows['new_width3_signed_seq2_behind_old'], dict(
        rst=1, status=observation_port.OBS_RECORD, head_valid=1, occupy=2,
        ready=1, seq=1, width=4, signed=0, wide_raw=0x0f, wide_signed=15,
        narrow_raw=0xf))
    # After consuming the old record, the next record is interpreted using
    # the configuration stored with that later acceptance (S3 pattern 100
    # is -4 after sign extension to eight bits).
    self.assertEqual(rows['read_old_record_reveals_new_head'], dict(
        rst=1, status=observation_port.OBS_RECORD, head_valid=1, occupy=1,
        ready=1, seq=2, width=3, signed=1, wide_raw=0xfc, wide_signed=-4,
        narrow_raw=0xc))
    self.assertEqual(rows['final_drained']['status'],
                     observation_port.OBS_IDLE)
    self.assertEqual(rows['final_drained']['occupy'], 0)

  def test_configurable_combinational_ends_keep_direct_timing(self):
    inputs = dict(
        A=X.mkwire(X.Uint(4)), FMT_WIDTH=X.mkwire(X.Uint(3)),
        FMT_SIGNED=X.mkwire(X.BIT), NARROW_Q=X.mkwire(X.Uint(4)),
        WIDE_Q=X.mkwire(X.Sint(8)), REC_WIDTH=X.mkwire(X.Uint(3)),
        REC_SIGNED=X.mkwire(X.BIT))
    testbench = r'''
module tb;
  logic [3:0] A;
  logic [2:0] FMT_WIDTH;
  logic FMT_SIGNED;
  logic [3:0] NARROW_Q;
  logic signed [7:0] WIDE_Q;
  logic [2:0] REC_WIDTH;
  logic REC_SIGNED;
  ConfigurableObservationPort dut(.*);
  initial begin
    A = 8; FMT_WIDTH = 4; FMT_SIGNED = 0;
    #5 $display("LIVE_U8 dec=%0d hex=%h width=%0d signed=%0d",
                WIDE_Q, WIDE_Q, REC_WIDTH, REC_SIGNED);
    A = 15;
    #5 $display("LIVE_U15 dec=%0d hex=%h width=%0d signed=%0d",
                WIDE_Q, WIDE_Q, REC_WIDTH, REC_SIGNED);
    FMT_SIGNED = 1;
    A = 8;
    #5 $display("LIVE_S8 dec=%0d hex=%h width=%0d signed=%0d",
                WIDE_Q, WIDE_Q, REC_WIDTH, REC_SIGNED);
    A = 15;
    #5 $display("LIVE_S15 dec=%0d hex=%h width=%0d signed=%0d",
                WIDE_Q, WIDE_Q, REC_WIDTH, REC_SIGNED);
    FMT_WIDTH = 3;
    A = 4;
    #5 $display("LIVE_S3 dec=%0d hex=%h width=%0d signed=%0d narrow=%h",
                WIDE_Q, WIDE_Q, REC_WIDTH, REC_SIGNED, NARROW_Q);
    $finish;
  end
endmodule
'''
    lines = run_icarus(
        generate_module(observation_port.ConfigurableObservationPort, inputs),
        testbench)
    live = [line for line in lines if line.startswith('LIVE_')]
    self.assertEqual(live[:4], [
        'LIVE_U8 dec=8 hex=08 width=4 signed=0',
        'LIVE_U15 dec=15 hex=0f width=4 signed=0',
        'LIVE_S8 dec=-8 hex=f8 width=4 signed=1',
        'LIVE_S15 dec=-1 hex=ff width=4 signed=1',
    ], live)
    self.assertTrue(
        any(line.startswith('LIVE_S3 dec=-4 hex=fc width=3 signed=1 narrow=c')
            for line in live), live)


if __name__ == '__main__':
  unittest.main()
