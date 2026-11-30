"""Unit tests for the native no-JVM replacements: VAV analyzer, TraceReplayer, coverage, and NativeDebugSession."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TLX_BIN = REPO_ROOT / "_build/native/bin/tlx"

sys.path.insert(0, str(REPO_ROOT / "tools/inv_checking_tool/src"))
sys.path.insert(0, str(REPO_ROOT / "tools/trace_debugger/src"))

from debugger.breakpoint import Breakpoint  # noqa: E402
from debugger.native_session import NativeDebugSession  # noqa: E402
from trace_replay_tool import TraceReplayer  # noqa: E402


def _load_vav():
    spec = importlib.util.spec_from_file_location(
        "vav_analyzer", REPO_ROOT / "tools/spec_analyzer/src/spec_mcp/vav_analyzer.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["vav_analyzer"] = mod
    spec.loader.exec_module(mod)
    return mod.analyze_spec_vav


analyze_spec_vav = _load_vav()


def test_vav_analyzer_detects_missing_and_duplicate_without_false_positives(tmp_path: Path) -> None:
    spec = tmp_path / "Vav.tla"
    spec.write_text(
        "---- MODULE Vav ----\n"
        "EXTENDS Naturals\n"
        "VARIABLES x, y\n"
        "vars == <<x, y>>\n"
        "Init == x = 0 /\\ y = 0\n"
        "Good == x' = x + 1 /\\ UNCHANGED y\n"
        "GoodAlias == UNCHANGED vars\n"
        "MissingBranch == IF x = 0 THEN x' = 1 /\\ y' = 1 ELSE x' = 2\n"
        "CaseMissing == CASE x = 0 -> (x' = 1 /\\ y' = 1) [] OTHER -> x' = 2\n"
        "DupAssign == x' = 1 /\\ x' = 2 /\\ UNCHANGED y\n"
        "Next == Good \\/ GoodAlias \\/ MissingBranch \\/ CaseMissing \\/ DupAssign\n"
        "====\n"
    )
    issues, raw = analyze_spec_vav(str(spec))
    found = {(i["function"], i["type"]) for i in issues}
    assert ("MissingBranch", "MISSING") in found
    assert ("CaseMissing", "MISSING") in found
    assert ("DupAssign", "DUPLICATE") in found
    assert not any(i["function"] in {"Good", "GoodAlias"} for i in issues)
    assert "[MISSING] MissingBranch" in raw
    assert "[MISSING] CaseMissing" in raw
    assert "[DUPLICATE] DupAssign" in raw


@pytest.mark.skipif(not TLX_BIN.is_file(), reason="requires built native tlx binary")
def test_trace_replayer_evaluates_alias_without_jvm(tmp_path: Path) -> None:
    (tmp_path / "Spec.tla").write_text(
        "---- MODULE Spec ----\n"
        "EXTENDS Naturals\n"
        "VARIABLE x\n"
        "Init == x = 0\n"
        "Next == x' = x + 1\n"
        "MyAlias == [x |-> x, doubled |-> x * 2]\n"
        "====\n"
    )
    (tmp_path / "Alias.cfg").write_text("ALIAS MyAlias\n")
    in_trace = tmp_path / "in.json"
    in_trace.write_text(
        json.dumps({"counterexample": {"state": [[1, {"x": 0}], [2, {"x": 3}], [3, {"x": 5}]], "action": []}})
    )
    out_json = tmp_path / "out.json"
    txt_file, json_file = asyncio.run(
        TraceReplayer().replay("Spec.tla", str(in_trace), str(tmp_path), str(out_json), config_file="Alias.cfg")
    )
    assert Path(txt_file).is_file()
    data = json.loads(Path(json_file).read_text())
    assert [(s[0], s[1]["x"], s[1]["doubled"]) for s in data["counterexample"]["state"]] == [
        (1, 0, 0),
        (2, 3, 6),
        (3, 5, 10),
    ]


@pytest.mark.skipif(not TLX_BIN.is_file(), reason="requires built native tlx binary")
def test_tlc_coverage_uses_native_tlx(tmp_path: Path) -> None:
    (tmp_path / "Cov.tla").write_text(
        "---- MODULE Cov ----\n"
        "EXTENDS Naturals\n"
        "VARIABLE x\n"
        "Init == x = 0\n"
        "Next == x < 3 /\\ x' = x + 1\n"
        "Spec == Init /\\ [][Next]_x\n"
        "====\n"
    )
    (tmp_path / "Cov.cfg").write_text("SPECIFICATION Spec\nCHECK_DEADLOCK FALSE\n")
    res = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts/tlc/tlc_coverage.py"),
            "model",
            "--spec-dir",
            str(tmp_path),
            "--spec-file",
            "Cov.tla",
            "--config-file",
            "Cov.cfg",
            "--modules",
            "Cov",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "COVERAGE: 100.00%" in res.stdout


@pytest.mark.skipif(not TLX_BIN.is_file(), reason="requires built native tlx binary")
def test_native_debug_session_hits_variables_and_eval(tmp_path: Path) -> None:
    (tmp_path / "Simple.tla").write_text(
        "---- MODULE Simple ----\n"
        "EXTENDS Naturals\n"
        "CONSTANT Offset\n"
        "VARIABLE x\n"
        "Init == x = 0\n"
        "Next == x' = x + 1\n"
        "Inv == x < 2\n"
        "Spec == Init /\\ [][Next]_x\n"
        "====\n"
    )
    (tmp_path / "Fail.cfg").write_text(
        "SPECIFICATION Spec\n"
        "CONSTANTS\n"
        "    Offset = 10\n"
        "INVARIANT Inv\n"
        "CHECK_DEADLOCK FALSE\n"
    )
    session = NativeDebugSession(
        tlx_bin=str(TLX_BIN),
        spec_file="Simple.tla",
        config_file="Fail.cfg",
        trace_file="unused.ndjson",
        work_dir=str(tmp_path),
    )
    assert session.start()
    try:
        session.set_breakpoints([Breakpoint(line=6, condition='TLCGet("level") = 2', description="Next at level 2")])
        captured: list[tuple[str, int, int, dict, object]] = []

        def on_hit(file_name: str, line: int, frame_id: int) -> None:
            vars_dict = session.get_variables_at_breakpoint(["x"], frame_id)
            eval_val = session.evaluate_at_breakpoint("x + Offset", frame_id)
            captured.append((file_name, line, frame_id, vars_dict, eval_val))

        stats = session.run_until_done(timeout=30, on_breakpoint_hit=on_hit)
        assert stats.total_hits > 0
        assert captured == [("Simple.tla", 6, 2, {"x": 1}, "11")]
    finally:
        session.close()


@pytest.mark.skipif(not TLX_BIN.is_file(), reason="requires built native tlx binary")
def test_native_debug_session_probes_failing_conjuncts_and_arbitrary_conditions(tmp_path: Path) -> None:
    (tmp_path / "FailBranch.tla").write_text(
        "---- MODULE FailBranch ----\n"
        "EXTENDS Naturals\n"
        "VARIABLE x\n"
        "Init == x = 0\n"
        "Step ==\n"
        "  /\\ x = 0\n"
        "  /\\ x = 999\n"
        "  /\\ x' = 1\n"
        "Spec == Init /\\ [][Step]_x\n"
        "====\n"
    )
    (tmp_path / "FailBranch.cfg").write_text("SPECIFICATION Spec\nCHECK_DEADLOCK FALSE\n")
    session = NativeDebugSession(
        tlx_bin=str(TLX_BIN),
        spec_file="FailBranch.tla",
        config_file="FailBranch.cfg",
        trace_file="unused.ndjson",
        work_dir=str(tmp_path),
    )
    assert session.start()
    try:
        session.set_breakpoints(
            [
                Breakpoint(line=6, condition="x = 0", description="guard 1"),
                Breakpoint(line=7, condition="x = 0", description="failing guard 2"),
                Breakpoint(line=8, condition="x = 0", description="unreachable priming"),
            ]
        )
        stats = session.run_until_done(timeout=30)
        by_line = {h.line: h.hit_count for h in stats.hits}
        assert by_line == {6: 1, 7: 1, 8: 0}, by_line
    finally:
        session.close()


@pytest.mark.skipif(not TLX_BIN.is_file(), reason="requires built native tlx binary")
def test_run_model_check_exhaustive_depth_bound_via_constraint(tmp_path: Path) -> None:
    (tmp_path / "Unbounded.tla").write_text(
        "---- MODULE Unbounded ----\n"
        "EXTENDS Naturals\n"
        "VARIABLE x\n"
        "Init == x = 0\n"
        "Next == x' = x + 1\n"
        "Spec == Init /\\ [][Next]_x\n"
        "====\n"
    )
    (tmp_path / "Unbounded.cfg").write_text("SPECIFICATION Spec\nCHECK_DEADLOCK FALSE\n")
    log = tmp_path / "depth.log"
    res = subprocess.run(
        [
            str(REPO_ROOT / "scripts/tlc/run_model_check.sh"),
            "-s",
            str(tmp_path / "Unbounded.tla"),
            "-c",
            str(tmp_path / "Unbounded.cfg"),
            "-m",
            "256M",
            "-M",
            "64M",
            "-w",
            "1",
            "-d",
            "3",
            "-t",
            "1",
            "-o",
            str(log),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert "The depth of the complete state graph search is 3." in log.read_text()
    assert not list(tmp_path.glob("_SpecularDepth_*"))


@pytest.mark.skipif(not (REPO_ROOT / "_build/native/bin/specular-sema").is_file(), reason="requires specular-sema")
def test_specular_sema_vav_uses_real_hir_including_higher_order_and_case(tmp_path: Path) -> None:
    sema = REPO_ROOT / "_build/native/bin/specular-sema"
    spec = tmp_path / "HirVav.tla"
    spec.write_text(
        "---- MODULE HirVav ----\n"
        "EXTENDS Naturals\n"
        "VARIABLES x, y\n"
        "vars == <<x, y>>\n"
        "Init == x = 0 /\\ y = 0\n"
        "Wrap(Op(_)) == Op(1)\n"
        "SetBoth(v) == x' = v /\\ y' = v\n"
        "SetOnlyX(v) == x' = v\n"
        "GoodHigherOrder == Wrap(SetBoth)\n"
        "MissingHigherOrder == Wrap(SetOnlyX)\n"
        "CaseMissing == CASE x = 0 -> (x' = 1 /\\ y' = 1) [] OTHER -> x' = 2\n"
        "DupAssign == x' = 1 /\\ x' = 2 /\\ UNCHANGED y\n"
        "Next == GoodHigherOrder \\/ MissingHigherOrder \\/ CaseMissing \\/ DupAssign\n"
        "====\n"
    )
    res = subprocess.run([str(sema), "--vav", "--json", spec.name], cwd=tmp_path, capture_output=True, text=True, check=True)
    payload = json.loads(res.stdout)
    found = {(i["function"], i["type"]) for i in payload["issues"]}
    assert ("MissingHigherOrder", "MISSING") in found, found
    assert ("CaseMissing", "MISSING") in found, found
    assert ("DupAssign", "DUPLICATE") in found, found
    assert not any(i["function"] == "GoodHigherOrder" for i in payload["issues"]), found


@pytest.mark.skipif(not TLX_BIN.is_file(), reason="requires built native tlx binary")
def test_run_model_check_allows_cdot_flag_a(tmp_path: Path) -> None:
    (tmp_path / "Cdot.tla").write_text(
        "---- MODULE Cdot ----\n"
        "EXTENDS Naturals\n"
        "VARIABLE x\n"
        "Init == x = 0\n"
        "Step1 == x < 2 /\\ x' = x + 1\n"
        "Step2 == x' = x + 1\n"
        "Next == Step1 \\cdot Step2\n"
        "Spec == Init /\\ [][Next]_x\n"
        "====\n"
    )
    (tmp_path / "Cdot.cfg").write_text("SPECIFICATION Spec\nCHECK_DEADLOCK FALSE\n")
    log = tmp_path / "cdot.log"
    res = subprocess.run(
        [
            str(REPO_ROOT / "scripts/tlc/run_model_check.sh"),
            "-s",
            str(tmp_path / "Cdot.tla"),
            "-c",
            str(tmp_path / "Cdot.cfg"),
            "-m",
            "256M",
            "-M",
            "64M",
            "-w",
            "1",
            "-A",
            "-t",
            "1",
            "-o",
            str(log),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert "Model checking completed. No error has been found." in log.read_text()
