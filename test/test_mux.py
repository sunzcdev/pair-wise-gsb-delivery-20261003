# mypy: disable-error-code="type-arg, valid-type"
import io
import os
import shutil
import subprocess
import tempfile
import unittest

from gateforge.compiler import CompileModule
from gateforge.concepts import Mux
from gateforge.core import CompileCtx, ParseException


def _Compile(moduleFunc, moduleName: str) -> str:
    output = io.StringIO()
    CompileModule(moduleFunc, output, moduleName=moduleName)
    return output.getvalue()


def _FindTool(name: str):
    return shutil.which(name)


class TestMuxSelectSize(unittest.TestCase):
    """Selector width and argument validation, no Verilog toolchain required."""

    def test_width_covers_nominal_range(self):
        # A single position still needs a real (one bit) selector.
        self.assertEqual(Mux.GetSelectSize(1), 1)
        self.assertEqual(Mux.GetSelectSize(2), 1)
        self.assertEqual(Mux.GetSelectSize(3), 2)
        self.assertEqual(Mux.GetSelectSize(4), 2)
        self.assertEqual(Mux.GetSelectSize(5), 3)
        self.assertEqual(Mux.GetSelectSize(8), 3)

    def test_get_select_size_bad_value(self):
        with self.assertRaises(ParseException):
            Mux.GetSelectSize(0)
        with self.assertRaises(ParseException):
            Mux.GetSelectSize(-1)


class TestMuxStructure(unittest.TestCase):
    """Structural checks on the generated Verilog source."""

    def _CompileInCtx(self, moduleFunc, moduleName: str = "MuxModule") -> str:
        return _Compile(moduleFunc, moduleName)

    def test_bad_arguments(self):
        ctx = CompileCtx("test")
        CompileCtx.Open(ctx, 0)
        try:
            with self.assertRaises(ParseException):
                Mux(0)
            with self.assertRaises(ParseException):
                Mux(3, inputSize=0)
            with self.assertRaises(ParseException):
                Mux(3, enables=[True, True])
            with self.assertRaises(ParseException):
                Mux(3, enables=[False, False, False])
        finally:
            CompileCtx.Close()

    def test_three_positions_range_and_unknown_fallthrough(self):
        def Module():
            Mux(3, makePorts=True)

        result = self._CompileInCtx(Module, "ThreeMux")
        # Selector is two bits, able to represent the fourth (non-existent) value.
        self.assertIn("input wire[1:0] Mux_SEL", result)
        # Compact storage holds exactly the three effective elements.
        self.assertIn("input wire[2:0][0:0] Mux_IN", result)
        # Every legal position is readable, first and last included.
        self.assertIn("(Mux_SEL == 2'h0) ? Mux_IN[0]", result)
        self.assertIn("(Mux_SEL == 2'h2) ? Mux_IN[2]", result)
        # Out-of-range selection produces an unknown level rather than a business zero.
        self.assertIn("((Mux_SEL == 2'h2) ? Mux_IN[2] : 1'bx)", result)
        # Validity covers only the implemented physical range.
        self.assertIn("assign Mux_VALID = (Mux_SEL == 2'h2) | (Mux_SEL == 2'h1) | "
                      "(Mux_SEL == 2'h0) | 1'h0;", result)
        # A three-state status distinguishes valid / closed / invalid.
        self.assertIn("output wire[1:0] Mux_STATUS,", result)
        self.assertIn("assign Mux_STATUS =", result)
        self.assertIn("? 2'h0 :", result)   # valid branch
        self.assertIn("2'h1 : 2'h2", result)  # closed / invalid branches

    def test_single_position_keeps_selector_and_width(self):
        def Module():
            Mux(1, inputSize=8, makePorts=True)

        result = self._CompileInCtx(Module, "SingleMux")
        # A one-position device still exposes a real (one bit) selector and a full-width element.
        self.assertIn("input wire[0:0][7:0] Mux_IN", result)
        self.assertIn("input wire[0:0] Mux_SEL", result)
        self.assertIn("output wire[7:0] Mux_OUT", result)
        self.assertIn("output wire Mux_VALID", result)
        # Storage has exactly one element, no extra positions.
        self.assertNotIn("Mux_IN[1", result)

    def test_disabled_position_has_no_storage(self):
        def Module():
            # Position 2 is explicitly closed on a four-position nominal device.
            Mux(4, enables=[True, True, False, True], makePorts=True)

        result = self._CompileInCtx(Module, "DisabledMux")
        # Compact storage holds only the three effective elements.
        self.assertIn("input wire[2:0][0:0] Mux_IN", result)
        self.assertNotIn("Mux_IN[3]", result)
        # Public position 3 is remapped onto compact storage index 2.
        self.assertIn("(Mux_SEL == 2'h3) ? Mux_IN[2]", result)
        # The closed position never drives the output: it appears only in the VALID/STATUS
        # classification, never in the OUT selection chain.
        outChain = result.split("assign Mux_OUT =", 1)[1].split(";", 1)[0]
        self.assertNotIn("(Mux_SEL == 2'h2)", outChain)
        # But it is reported as explicitly closed (status == 1) rather than invalid.
        statusChain = result.split("assign Mux_STATUS =", 1)[1].split(";", 1)[0]
        self.assertIn("(Mux_SEL == 2'h2)", statusChain)
        self.assertIn("2'h1 : 2'h2", statusChain)

    def test_resources_grow_with_effective_elements(self):
        def Three():
            Mux(3, makePorts=True)

        def TwoOfFour():
            Mux(4, enables=[True, False, True, False], makePorts=True)

        three = self._CompileInCtx(Three, "Three")
        two = self._CompileInCtx(TwoOfFour, "TwoOfFour")
        # Three effective elements vs. two effective elements (two of four closed).
        self.assertIn("input wire[2:0][0:0] Mux_IN", three)
        self.assertIn("input wire[1:0][0:0] Mux_IN", two)

    def test_shared_parameter_names_stay_independent(self):
        def Module():
            Mux(3, inputSize=4, makePorts=True)
            Mux(2, inputSize=4, makePorts=True)

        result = _Compile(Module, "TwoMux")
        # Both instances keep the same public selection meaning under distinct public names.
        for token in ["Mux_IN", "Mux_SEL", "Mux_OUT", "Mux_VALID", "Mux_STATUS",
                      "Mux_0_IN", "Mux_0_SEL", "Mux_0_OUT", "Mux_0_VALID", "Mux_0_STATUS"]:
            self.assertIn(token, result)
        self.assertIn("(Mux_SEL == 2'h0) ? Mux_IN[0]", result)
        self.assertIn("(Mux_0_SEL == 1'h0) ? Mux_0_IN[0]", result)

    def test_explicit_names_are_used(self):
        def Module():
            Mux(3, name="Left", makePorts=True)
            Mux(3, name="Right", makePorts=True)

        result = _Compile(Module, "NamedMux")
        for token in ["Left_IN", "Left_SEL", "Right_IN", "Right_SEL"]:
            self.assertIn(token, result)

    def test_status_constants(self):
        self.assertEqual(Mux.STATUS_VALID, 0)
        self.assertEqual(Mux.STATUS_CLOSED, 1)
        self.assertEqual(Mux.STATUS_INVALID, 2)

    def test_generated_logic_is_purely_combinational(self):
        def Module():
            Mux(5, makePorts=True)

        result = self._CompileInCtx(Module, "CombMux")
        # No registers, no clocked behavior: switching has no fixed latency.
        self.assertNotIn("always", result)
        self.assertNotIn("posedge", result)
        self.assertNotIn("reg", result)


@unittest.skipUnless(_FindTool("iverilog") and _FindTool("vvp"),
                     "iverilog/vvp not available in PATH")
class TestMuxBehavior(unittest.TestCase):
    """End-to-end behavioral checks through Icarus Verilog."""

    def _Run(self, moduleFunc, moduleName: str, testbench: str) -> str:
        tmpDir = tempfile.mkdtemp(prefix=f"GateForge_{moduleName}_")
        try:
            verilogPath = os.path.join(tmpDir, f"{moduleName}.v")
            with open(verilogPath, "w") as f:
                CompileModule(moduleFunc, f, moduleName=moduleName)
            tbPath = os.path.join(tmpDir, "tb.v")
            with open(tbPath, "w") as f:
                f.write(testbench)
            vvpPath = os.path.join(tmpDir, "tb.vvp")
            subprocess.run(["iverilog", "-g2012", "-o", vvpPath, verilogPath, tbPath],
                           check=True, capture_output=True, text=True)
            proc = subprocess.run(["vvp", vvpPath], check=True, capture_output=True, text=True)
            return proc.stdout
        finally:
            shutil.rmtree(tmpDir, ignore_errors=True)

    def test_three_positions(self):
        def Module():
            Mux(3, makePorts=True)

        tb = """
module tb;
  reg [2:0][0:0] IN; reg [1:0] SEL; wire OUT; wire VALID; wire [1:0] STATUS;
  integer errors = 0;
  ThreeMux dut(.Mux_IN(IN), .Mux_SEL(SEL), .Mux_OUT(OUT), .Mux_VALID(VALID),
               .Mux_STATUS(STATUS));
  task check(input [1:0] s, input d, input v, input [1:0] st);
    begin SEL = s; #1;
      if (VALID !== v) begin $display("BAD valid %0d", s); errors=errors+1; end
      if (STATUS !== st) begin $display("BAD status %0d got %0d", s, STATUS); errors=errors+1; end
      if (v && OUT !== d) begin $display("BAD out %0d", s); errors=errors+1; end
      if (!v && OUT !== 1'bx) begin $display("BAD x %0d got %b", s, OUT); errors=errors+1; end
    end
  endtask
  initial begin
    IN[0]=1'b0; IN[1]=1'b1; IN[2]=1'b0;
    check(2'd0, 1'b0, 1'b1, 2'd0);  // legal zero is a real valid zero
    check(2'd1, 1'b1, 1'b1, 2'd0);
    check(2'd2, 1'b0, 1'b1, 2'd0);
    check(2'd3, 1'bx, 1'b0, 2'd2);  // beyond nominal range -> invalid
    check(2'd1, 1'b1, 1'b1, 2'd0);
    IN[0]=1'b1; IN[1]=1'b0; IN[2]=1'b1;
    check(2'd0, 1'b1, 1'b1, 2'd0);
    check(2'd2, 1'b1, 1'b1, 2'd0);
    check(2'd3, 1'bx, 1'b0, 2'd2);
    if (errors==0) $display("PASS3"); else $display("FAIL3 %0d", errors);
    $finish;
  end
endmodule
"""
        out = self._Run(Module, "ThreeMux", tb)
        self.assertIn("PASS3", out)
        self.assertNotIn("FAIL", out)

    def test_single_position_width_preserved(self):
        def Module():
            Mux(1, inputSize=8, makePorts=True)

        tb = """
module tb;
  reg [0:0][7:0] IN; reg [0:0] SEL; wire [7:0] OUT; wire VALID; wire [1:0] STATUS;
  integer errors = 0;
  SingleMux dut(.Mux_IN(IN), .Mux_SEL(SEL), .Mux_OUT(OUT), .Mux_VALID(VALID),
                .Mux_STATUS(STATUS));
  initial begin
    IN[0] = 8'ha5; SEL = 1'd0; #1;
    if (OUT !== 8'ha5) begin $display("BAD data %h", OUT); errors=errors+1; end
    if (VALID !== 1'b1) begin $display("BAD valid"); errors=errors+1; end
    if (STATUS !== 2'd0) begin $display("BAD status %0d", STATUS); errors=errors+1; end
    IN[0] = 8'h5a; #1;
    if (OUT !== 8'h5a) begin $display("BAD data2 %h", OUT); errors=errors+1; end
    if (errors==0) $display("PASS1"); else $display("FAIL1 %0d", errors);
    $finish;
  end
endmodule
"""
        out = self._Run(Module, "SingleMux", tb)
        self.assertIn("PASS1", out)
        self.assertNotIn("FAIL", out)

    def test_disabled_position(self):
        def Module():
            Mux(4, enables=[True, True, False, True], makePorts=True)

        tb = """
module tb;
  reg [2:0][0:0] IN; reg [1:0] SEL; wire OUT; wire VALID; wire [1:0] STATUS;
  integer errors = 0;
  DisabledMux dut(.Mux_IN(IN), .Mux_SEL(SEL), .Mux_OUT(OUT), .Mux_VALID(VALID),
                  .Mux_STATUS(STATUS));
  task check(input [1:0] s, input d, input v, input [1:0] st);
    begin SEL = s; #1;
      if (VALID !== v) begin $display("BAD valid %0d", s); errors=errors+1; end
      if (STATUS !== st) begin $display("BAD status %0d got %0d", s, STATUS); errors=errors+1; end
      if (v && OUT !== d) begin $display("BAD out %0d", s); errors=errors+1; end
      if (!v && OUT !== 1'bx) begin $display("BAD x %0d got %b", s, OUT); errors=errors+1; end
    end
  endtask
  initial begin
    IN[0]=1'b0; IN[1]=1'b1; IN[2]=1'b1;
    check(2'd0, 1'b0, 1'b1, 2'd0);  // legal zero (valid)
    check(2'd1, 1'b1, 1'b1, 2'd0);
    check(2'd2, 1'bx, 1'b0, 2'd1);  // explicitly closed -> closed status
    check(2'd3, 1'b1, 1'b1, 2'd0);
    if (errors==0) $display("PASSD"); else $display("FAILD %0d", errors);
    $finish;
  end
endmodule
"""
        out = self._Run(Module, "DisabledMux", tb)
        self.assertIn("PASSD", out)
        self.assertNotIn("FAIL", out)


if __name__ == "__main__":
    unittest.main()
