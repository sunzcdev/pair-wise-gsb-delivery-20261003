"""Directed read/write interleaving test for the segmented read path.

Builds the segmented fixture with the passthrough CPUIF and runs
``rw_sequence_tb.cpp`` which checks, cycle by cycle:

* a slow read response immediately followed by a short (fast) read request;
* a write presented right after a read is stalled exactly one cycle and then
  accepted (and its data lands in the addressed register);
* illegal addresses (both outside and inside the slow region window) terminate
  with err=1, data=0 - never a neighbouring valid register's value.
"""
import pathlib
import subprocess
import sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from acceptance import (  # noqa: E402
    build_trace_sim,
    export_variant,
    lint_generated,
)


def _tools_ok():
    import os
    cad = pathlib.Path(os.environ.get(
        "GSB_CAD_ROOT", r"F:\GSB\rt-1212\tools\cad\oss-cad-suite"))
    return (cad / "bin" / "verilator_bin.exe").exists() and (
        pathlib.Path(r"F:\GSB\rt-1212\tools\llvm\llvm-mingw-20261202-ucrt-x86_64\bin\g++.exe").exists()
        or bool(__import__("shutil").which("g++")))


@pytest.mark.skipif(not _tools_ok(), reason="Verilator + g++ required")
def test_rw_interleaving(tmp_path):
    sv_dir = tmp_path / "seg"
    export_variant(sv_dir, "segmented")
    lint_generated(sv_dir)
    exe = build_trace_sim(sv_dir, tmp_path, "rwseq",
                          tb_cpp=HERE / "rw_sequence_tb.cpp")
    proc = subprocess.run([str(exe)], capture_output=True, text=True, timeout=240)
    out = proc.stdout + proc.stderr
    assert "RW_FAIL" not in out and "RW_CHECK_FAIL" not in out, out[-3000:]
    assert "RW_PASS" in out, out[-3000:]
    assert proc.returncode == 0, out[-3000:]
