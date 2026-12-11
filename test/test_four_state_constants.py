"""Acceptance tests for four-state ('x'/'z') constant preservation.

The scenario (case ``gf-optional-constant-overflow``) is:

* a four-bit constant with one 'z' and one 'x' bit is correct as a whole word;
* folding a single-bit/range slice through ``Const.__getitem__`` used to drop the
  masks and render both states as ``1'h0``, indistinguishable from a real zero;
* text diagnostics (``str(Const)``) must keep reporting the four-state pattern of
  a shortened observation range;
* the same bits keep their meaning across single-bit selection, non-adjacent
  concatenation, changed declared width and ``$signed`` context;
* the original overflow error boundary for a value too wide for its declaration is
  preserved while a legal explicit zero stays readable;
* parameterized generation yields equal bitmaps from independent origins with
  independently observable results;
* the Python-side interpretation agrees with real Icarus Verilog readback of the
  generated circuit, and partial undetermined state does not touch unrelated fields.
"""

import io
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from gateforge.compiler import CompileModule
from gateforge.core import CompileCtx, ParseException, RenderCtx
from gateforge.dsl import const, concat, wire


def RenderExpr(expr) -> str:
    output = io.StringIO()
    context = RenderCtx()
    context.output = output
    expr.Render(context)
    return output.getvalue()


class FourStateConstantRender(unittest.TestCase):
    """Generation-time folding and diagnostic behavior (no external simulator)."""

    def setUp(self):
        self.compileCtx = CompileCtx("four_state_test")
        CompileCtx.Open(self.compileCtx, 0)

    def tearDown(self):
        CompileCtx.Close()

    def test_full_word_literal(self):
        self.assertEqual(RenderExpr(const("4'b1xz0")), "4'b1xz0")

    def test_single_bit_selection_preserves_state(self):
        literal = const("4'b1xz0")
        self.assertEqual(RenderExpr(literal[3]), "1'h1")
        self.assertEqual(RenderExpr(literal[2]), "1'bx")
        self.assertEqual(RenderExpr(literal[1]), "1'bz")
        self.assertEqual(RenderExpr(literal[0]), "1'h0")
        # Slicing must not mutate the source constant.
        self.assertEqual(RenderExpr(literal), "4'b1xz0")
        self.assertEqual([literal.GetBitState(i) for i in range(4)],
                         ["0", "z", "x", "1"])
        self.assertTrue(literal.hasUndeterminedBits)
        self.assertTrue(literal.hasZBits and literal.hasXBits)
        self.assertFalse(const("1'b0").hasUndeterminedBits)

    def test_range_selection_preserves_state(self):
        literal = const("4'b1xz0")
        self.assertEqual(RenderExpr(literal[3:2]), "2'b1x")
        self.assertEqual(RenderExpr(literal[2:1]), "2'bxz")
        self.assertEqual(RenderExpr(literal[1:0]), "2'bz0")

        wide = const("8'b1xz0_0011")
        self.assertEqual(RenderExpr(wide[1:0]), "2'h3")
        self.assertEqual(RenderExpr(wide[3:2]), "2'h0")
        self.assertEqual(RenderExpr(wide[6:5]), "2'bxz")
        self.assertEqual(RenderExpr(wide[6:5][0]), "1'bz")

    def test_changed_declared_width(self):
        self.assertEqual(RenderExpr(const("8'b1xz0")), "8'b00001xz0")
        wider = const("8'b1xz0")
        self.assertEqual(RenderExpr(wider[7:4]), "4'h0")
        self.assertEqual(RenderExpr(wider[3:2]), "2'b1x")
        self.assertEqual(RenderExpr(wider[1:0]), "2'bz0")
        # Compact and fully expanded forms carry the same four-state bitmap.
        compact = const("8'b1xz0")
        expanded = const("8'b00001xz0")
        self.assertEqual(compact.value, expanded.value)
        self.assertEqual(compact.zMask, expanded.zMask)
        self.assertEqual(compact.xMask, expanded.xMask)

    def test_non_adjacent_concatenation(self):
        literal = const("4'b1xz0")
        self.assertEqual(RenderExpr(concat(literal[3], literal[1])),
                         "{1'h1, 1'bz}")
        self.assertEqual(RenderExpr(concat(literal[3], literal[2], literal[0])),
                         "{1'h1, 1'bx, 1'h0}")

    def test_signed_context(self):
        literal = const("4'b1xz0")
        self.assertEqual(RenderExpr(literal.signed), "$signed(4'b1xz0)")
        self.assertEqual(RenderExpr(literal[2:1].signed), "$signed(2'bxz)")

    def test_diagnostics_distinguish_undetermined_from_zero(self):
        zBit = const("1'bz")
        xBit = const("1'bx")
        zero = const("1'b0")
        self.assertNotEqual(str(zBit).split("[")[0], str(zero).split("[")[0])
        self.assertNotEqual(str(xBit).split("[")[0], str(zero).split("[")[0])
        self.assertIn("z", str(zBit).split("[")[0])
        self.assertIn("x", str(xBit).split("[")[0])

        literal = const("4'b1xz0")
        # The folded z bit must not share the diagnostic text of a real zero.
        self.assertNotEqual(str(literal[1]).split("[")[0],
                            str(literal[0]).split("[")[0])
        self.assertEqual(str(literal[0]).split("[")[0], str(zero).split("[")[0])
        shortened = str(literal[2:1]).split("[")[0]
        self.assertIn("x", shortened)
        self.assertIn("z", shortened)

    def test_repeated_queries_are_stable_and_independent(self):
        literal = const("4'b1xz0")
        first = literal[1]
        second = literal[1]
        self.assertIsNot(first, second)
        self.assertEqual(RenderExpr(first), RenderExpr(second))
        self.assertEqual(RenderExpr(first), "1'bz")
        self.assertEqual(first.zMask, second.zMask)
        self.assertEqual(RenderExpr(literal[1]), "1'bz")
        self.assertEqual(RenderExpr(literal), "4'b1xz0")

    def test_parameterized_instances_same_bitmap_distinct_origin(self):
        # Two literal constructions on distinct source lines share the bitmap but have
        # independent objects and distinct origins.
        first = const("2'bz0")
        second = const("2'bz0")
        self.assertIsNot(first, second)
        self.assertEqual((first.value, first.zMask, first.xMask),
                         (second.value, second.zMask, second.xMask))
        self.assertNotEqual(first.srcFrame.lineno, second.srcFrame.lineno)
        self.assertEqual(str(first).split("[")[0], str(second).split("[")[0])
        # Querying one instance does not affect the other.
        self.assertEqual(RenderExpr(first[1]), "1'bz")
        self.assertEqual(RenderExpr(second[0]), "1'h0")
        self.assertEqual(RenderExpr(first), "2'bz0")

        # A parameterized generator returns fresh independent instances for equal arguments.
        def generate(pattern):
            return const(pattern)

        generatedFirst = generate("2'bz0")
        generatedSecond = generate("2'bz0")
        self.assertIsNot(generatedFirst, generatedSecond)
        self.assertEqual(RenderExpr(generatedFirst), RenderExpr(generatedSecond))
        self.assertEqual(RenderExpr(generatedFirst[1]), "1'bz")

    def test_error_boundaries_are_preserved(self):
        # Determined value whose minimal width exceeds the explicit declaration keeps
        # the original ParseException boundary.
        for factory in (lambda: const("2'b100"),
                        lambda: const(4, 2),
                        lambda: const(-1, 1),
                        lambda: const(-4, 2),
                        lambda: const("-1'h1"),
                        lambda: const("5'hffff"),
                        lambda: const("5'b12")):
            with self.assertRaises(ParseException):
                factory()

        # Four-state literals are bounded by the same declared width.
        with self.assertRaises(ParseException):
            const("2'b1xz0")
        # Negative values combined with x/z have a clear diagnostic instead of being
        # silently mis-rendered.
        with self.assertRaises(ParseException):
            const("-4'b1xz0")
        # Illegal sizes/ranges are reported explicitly.
        with self.assertRaises(ParseException):
            const(0, 0)
        with self.assertRaises(ParseException):
            const(0, -1)

        # Legal explicit zero remains readable through the same selection.
        self.assertEqual(RenderExpr(const(0, 4)), "4'h0")
        self.assertEqual(RenderExpr(const("4'h0")), "4'h0")
        self.assertEqual(RenderExpr(const("4'b0000")[1]), "1'h0")

        # Established negative determined constant rendering is unchanged.
        self.assertEqual(RenderExpr(const(-2)), "-'h2")
        self.assertEqual(RenderExpr(const(-2, 3)), "-3'h2")
        self.assertEqual(RenderExpr(const(-1, 2)), "-2'h1")

    def test_question_mark_is_z_alias(self):
        self.assertEqual(RenderExpr(const("'h?1")), "'bzzzz0001")
        self.assertEqual(RenderExpr(const("4'b?1")), "4'bzzz1")
        self.assertEqual(RenderExpr(const("8'b?1")), "8'bzzzzzzz1")
        self.assertEqual(RenderExpr(const("8'b1?0z")), "8'b00001z0z")
        self.assertEqual(RenderExpr(const("8'b1?0z")[2]), "1'bz")
        self.assertEqual(RenderExpr(const("8'b1?0z")[3]), "1'h1")

    def test_undetermined_constant_as_index_is_rejected(self):
        w = wire("w", 8)
        with self.assertRaises(ParseException):
            w[const("1'bz")]
        with self.assertRaises(ParseException):
            w[const("1'bx"):0]
        # Determined constant indices keep working.
        self.assertEqual(RenderExpr(w[const(3, 3)]), "w[3]")
        self.assertEqual(RenderExpr(w[const("3'd5"):2]), "w[5:2]")

    def test_ordinary_determined_constants_keep_compact_resources(self):
        # Fully determined constants still use the compact hex literal form.
        self.assertEqual(RenderExpr(const(0xDEADBEEF, 32)), "32'hdeadbeef")
        self.assertEqual(RenderExpr(const(0)), "'h0")
        self.assertEqual(RenderExpr(const(True)), "1'h1")
        # A wide four-state pattern is emitted as a single literal at declared width,
        # with per-bit cost linear in the actual width.
        wide = const("64'b" + "x" * 8 + "z" * 8 + "0" * 48)
        text = RenderExpr(wide)
        self.assertTrue(text.startswith("64'b"))
        self.assertEqual(len(text) - len("64'b"), 64)
        # Digits are MSB-first: eight x bits occupy [63:56], eight z bits [55:48].
        self.assertEqual(RenderExpr(wide[63]), "1'bx")
        self.assertEqual(RenderExpr(wide[56]), "1'bx")
        self.assertEqual(RenderExpr(wide[55]), "1'bz")
        self.assertEqual(RenderExpr(wide[48]), "1'bz")
        self.assertEqual(RenderExpr(wide[0]), "1'h0")


def _FourStateCircuit():
    word = wire("WORD", 4).output.port
    zOut = wire("ZOUT").output.port
    xOut = wire("XOUT").output.port
    zeroOut = wire("ZERO").output.port
    other = wire("OTHER", 8).output.port
    pair = wire("PAIR", 2).output.port
    literal = const("4'b1xz0")
    word <<= literal
    zOut <<= literal[1]
    xOut <<= literal[2]
    zeroOut <<= const("1'b0")
    other <<= const(0xA5, 8)
    pair <<= concat(literal[3], literal[1])


_TESTBENCH = """
module tb;
  wire [3:0] WORD;
  wire ZOUT, XOUT, ZERO;
  wire [7:0] OTHER;
  wire [1:0] PAIR;
  FourStateCircuit dut (.WORD(WORD), .ZOUT(ZOUT), .XOUT(XOUT), .ZERO(ZERO),
                        .OTHER(OTHER), .PAIR(PAIR));
  initial #1 begin
    // raw word selections, folded slice outputs, non-adjacent concat LSB, real zero
    $display("CANON %b %b %b %b %b %b",
             WORD[1], WORD[2], ZOUT, XOUT, PAIR[0], ZERO);
    $display("WORD %b OTHER %b PAIR %b", WORD, OTHER, PAIR);
  end
endmodule
"""


@unittest.skipUnless(shutil.which("iverilog") is not None and shutil.which("vvp") is not None,
                     "Icarus Verilog (iverilog/vvp) is not available")
class FourStateVerilogReadback(unittest.TestCase):
    """Compare the Python interpretation with real Verilog simulation."""

    def _compile_to_file(self, func, moduleName: str, directory: Path) -> Path:
        path = directory / f"{moduleName}.v"
        with open(path, "w", encoding="ascii") as stream:
            CompileModule(func, stream, moduleName=moduleName)
        return path

    def _run_iverilog(self, directory: Path, sources, topTb: str):
        compileCmd = ["iverilog", "-g2012", "-o", "accept.vvp", *sources, topTb]
        compiled = subprocess.run(compileCmd, cwd=directory, capture_output=True,
                                  text=True, timeout=90)
        self.assertEqual(compiled.returncode, 0,
                         f"iverilog failed:\n{compiled.stdout}\n{compiled.stderr}")
        simulated = subprocess.run(["vvp", "accept.vvp"], cwd=directory,
                                   capture_output=True, text=True, timeout=30)
        self.assertEqual(simulated.returncode, 0,
                         f"vvp failed:\n{simulated.stdout}\n{simulated.stderr}")
        return simulated.stdout.strip().splitlines()

    def test_generated_circuit_readback(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            self._compile_to_file(_FourStateCircuit, "FourStateCircuit", directory)
            (directory / "tb.v").write_text(_TESTBENCH, encoding="ascii")
            lines = self._run_iverilog(directory,
                                       ["FourStateCircuit.v"], "tb.v")
        self.assertEqual(lines[0], "CANON z x z x z 0")
        self.assertEqual(lines[1], "WORD 1xz0 OTHER 10100101 PAIR 1z")

    def test_parameterized_instances_same_bitmap_distinct_results(self):
        def ParameterizedCircuit(width):
            out = wire("OUT", width).output.port
            zSel = wire("ZSEL").output.port
            xSel = wire("XSEL").output.port
            pattern = "0" * (width - 4) + "1xz0"
            literal = const(f"{width}'b{pattern}")
            out <<= literal
            zSel <<= literal[1]
            xSel <<= literal[2]

        tb = """
module tb;
  wire [3:0] O4; wire Z4, X4;
  ParamFour p4 (.OUT(O4), .ZSEL(Z4), .XSEL(X4));
  wire [7:0] O8; wire Z8, X8;
  ParamEight p8 (.OUT(O8), .ZSEL(Z8), .XSEL(X8));
  initial #1 begin
    $display("P4 %b %b %b", O4, Z4, X4);
    $display("P8 %b %b %b", O8, Z8, X8);
  end
endmodule
"""
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            for moduleName, width in (("ParamFour", 4), ("ParamEight", 8)):
                path = directory / f"{moduleName}.v"
                with open(path, "w", encoding="ascii") as stream:
                    CompileModule(ParameterizedCircuit, stream, moduleName=moduleName,
                                  moduleKwargs={"width": width})
                text = path.read_text(encoding="ascii")
                self.assertIn(f"module {moduleName}(", text)
                self.assertIn("1xz0", text)
            (directory / "tb_param.v").write_text(tb, encoding="ascii")
            lines = self._run_iverilog(directory,
                                       ["ParamFour.v", "ParamEight.v"], "tb_param.v")
        self.assertEqual(lines[0], "P4 1xz0 z x")
        self.assertEqual(lines[1], "P8 00001xz0 z x")


if __name__ == "__main__":
    unittest.main()
