"""Collector-facing fast acceptance for rdl-read-fanin-fast-path (76860).

Runs the segmented-mode cycle-accurate Verilator check plus lint.  The full
three-mode + Yosys timing + resource/legacy suite is in ``acceptance.py`` and
can be run directly::

    .venv\\Scripts\\python.exe tests\\test_read_fast_path\\acceptance.py
"""
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from acceptance import run_quick  # noqa: E402


def _tools_available():
    import os
    cad = pathlib.Path(os.environ.get(
        "GSB_CAD_ROOT", r"F:\GSB\rt-1212\tools\cad\oss-cad-suite"))
    return (cad / "bin" / "verilator_bin.exe").exists() and (
        pathlib.Path(r"F:\GSB\rt-1212\tools\llvm\llvm-mingw-20261202-ucrt-x86_64\bin\g++.exe").exists()
        or bool(__import__("shutil").which("g++")))


@pytest.mark.skipif(not _tools_available(), reason="Verilator + g++ required")
def test_segmented_fast_path_acceptance():
    result = run_quick()
    assert result["ok"], json_dumps(result)
    seg = result["checks"]["segmented_trace"]
    phases = seg["phases"]

    fast = phases["fast_burst"]
    assert fast["n_requests"] == 16 and fast["n_responses"] == 16
    assert all(d == 0 for d in fast["deltas"]), fast["deltas"]
    assert fast["consecutive_responses"]

    slow = phases["slow_burst"]
    assert slow["n_requests"] == 32 and slow["n_responses"] == 32
    assert all(d == 1 for d in slow["deltas"]), slow["deltas"]
    assert slow["consecutive_responses"]

    mixed = phases["mixed"]
    assert mixed["n_requests"] == 16 and mixed["n_responses"] == 16
    assert seg["errors"] == []


def json_dumps(obj):
    import json
    return json.dumps(obj, indent=2, default=str)