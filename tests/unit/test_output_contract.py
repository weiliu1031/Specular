"""The single-session main session's output contract: required set, validity checks, strict switch."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

from specular import output_contract as oc
from specular.prompts import render


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(oc.STRICT_ENV, raising=False)
    monkeypatch.delenv("SPECULAR_ROOT", raising=False)
    monkeypatch.delenv("SPECULAR_NATIVE_BIN", raising=False)


@pytest.fixture
def sany(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fake native specular-sema in this tree's _build/native/bin; returns its call log."""
    root = tmp_path / "specular-root"
    native_bin = root / "_build/native/bin"
    native_bin.mkdir(parents=True)
    log = tmp_path / "sany-calls.jsonl"
    sema = native_bin / "specular-sema"
    sema.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        "module = sys.argv[1]\n"
        "log = pathlib.Path(os.environ['FIXTURE_SANY_LOG'])\n"
        "with log.open('a') as f:\n"
        "    f.write(json.dumps({'cwd': os.getcwd(), 'module': module, 'args': sys.argv[1:]}) + '\\n')\n"
        "text = pathlib.Path(module).read_text(errors='replace')\n"
        "if 'SANY-ERROR' in text:\n"
        "    print('***Parse Error***\\nFatal errors while parsing', file=sys.stderr)\n"
        "    sys.exit(2)\n"
        "if 'SANY-SEMANTIC' in text:\n"
        "    print(f'{module}:2:1: Unknown operator: bad.', file=sys.stderr)\n"
        "    sys.exit(2)\n"
        "sys.exit(0)\n"
    )
    sema.chmod(0o755)
    monkeypatch.setattr(oc, "_ROOT", root)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setenv("FIXTURE_SANY_LOG", str(log))
    return log


def write_required(work: Path) -> None:
    for relative in oc.REQUIRED_FILES:
        path = work / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"fixture {relative}\n")
    (work / "spec/findings.json").write_text(json.dumps({"findings": []}))
    (work / "traces/run-1").mkdir(parents=True)
    (work / "traces/run-1/t.ndjson").write_text('{"event":"x"}\n')


def calls(log: Path) -> list[str]:
    return [json.loads(line)["module"] for line in log.read_text().splitlines()] if log.exists() else []


@pytest.mark.parametrize("value", ["on", "ON", " 1 ", "true", "yes"])
def test_strict_accepts_the_on_spellings(value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(oc.STRICT_ENV, value)
    assert oc.strict()


@pytest.mark.parametrize("value", ["", "off", "OFF", "0", "false", "no"])
def test_strict_is_off_by_default_and_for_the_off_spellings(value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(oc.STRICT_ENV, value)
    assert not oc.strict()


def test_strict_requires_every_advisory_file_too() -> None:
    assert set(oc.required_files(strict=False)) == set(oc.REQUIRED_FILES)
    assert set(oc.required_files(strict=True)) == set(oc.REQUIRED_FILES) | set(oc.ADVISORY_FILES)
    assert not set(oc.REQUIRED_FILES) & set(oc.ADVISORY_FILES)


def test_required_set_alone_is_a_valid_handoff(tmp_path: Path, sany: Path) -> None:
    work = tmp_path / "work"
    write_required(work)
    assert oc.handoff_problems(work, strict=False) == []
    assert calls(sany) == ["base.tla", "MC.tla", "Trace.tla"]
    first = json.loads(sany.read_text().splitlines()[0])
    assert first["cwd"] == str(work / "spec")
    for relative in oc.ADVISORY_FILES:
        assert not (work / relative).exists()


def test_each_missing_or_empty_required_file_is_named_with_what_to_write(tmp_path: Path, sany: Path) -> None:
    work = tmp_path / "work"
    write_required(work)
    (work / "spec/MC.cfg").unlink()
    (work / "harness/run.sh").write_text("  \n")
    (work / "modeling-brief.md").unlink()
    problems = oc.handoff_problems(work, strict=False)
    assert problems == [
        "`modeling-brief.md` is missing: write the code-analysis skill's modeling brief; "
        "confirmation reads its code-review Scenarios.",
        "`spec/MC.cfg` is missing: write the model-checking configuration.",
        "`harness/run.sh` is empty.",
    ]


def test_a_module_sema_rejects_is_reported_with_its_errors_and_rerun_command(tmp_path: Path, sany: Path) -> None:
    work = tmp_path / "work"
    write_required(work)
    (work / "spec/Trace.tla").write_text("---- MODULE Trace ----\nSANY-ERROR\n====\n")
    (problem,) = oc.handoff_problems(work, strict=False)
    assert problem.startswith("`spec/Trace.tla` does not parse with SANY (exit 2).")
    assert "specular-sema Trace.tla" in problem and f"cd {work / 'spec'}" in problem
    assert "***Parse Error***" in problem


def test_semantic_errors_fail(tmp_path: Path, sany: Path) -> None:
    work = tmp_path / "work"
    write_required(work)
    (work / "spec/MC.tla").write_text("---- MODULE MC ----\nSANY-SEMANTIC\n====\n")
    (problem,) = oc.handoff_problems(work, strict=False)
    assert problem.startswith("`spec/MC.tla` does not parse with SANY (exit 2).")
    assert "Unknown operator" in problem


def test_findings_use_the_dispatcher_validation(tmp_path: Path, sany: Path) -> None:
    work = tmp_path / "work"
    write_required(work)
    finding = {
        "id": "MC-1",
        "source": "model-checking",
        "invariant": "Inv",
        "config": "MC_hunt.cfg",
        "counterexample": "spec/output/missing.out",
    }
    (work / "spec/findings.json").write_text(json.dumps({"findings": [finding]}))
    assert oc.handoff_problems(work, strict=False) == [
        "`spec/findings.json`: MC-1 counterexample is missing or empty (see the validation skill's findings format)"
    ]
    (work / "spec/findings.json").write_text("{not json")
    (problem,) = oc.handoff_problems(work, strict=False)
    assert problem.startswith("`spec/findings.json`: Expecting property name")


def test_missing_traces_are_a_validation_limit_not_a_rejection(tmp_path: Path, sany: Path) -> None:
    work = tmp_path / "work"
    write_required(work)
    assert oc.traces_collected(work) and oc.handoff_limits(work) == []
    (work / "traces/run-1/t.ndjson").write_text("")
    for strict in (False, True):
        problems = oc.handoff_problems(work, strict=strict)
        assert not any("traces" in problem for problem in problems)
    assert oc.handoff_limits(work) == [oc.TRACES_LIMIT]
    shutil.rmtree(work / "traces")
    assert oc.handoff_problems(work, strict=False) == [] and oc.handoff_limits(work) == [oc.TRACES_LIMIT]
    (work / "harness/run.sh").unlink()
    assert oc.handoff_problems(work, strict=False) == [
        "`harness/run.sh` is missing: write the one-command script that builds the instrumented code, "
        "runs it, and collects traces."
    ]


def test_strict_requires_the_advisory_files_and_harness_sources(tmp_path: Path, sany: Path) -> None:
    work = tmp_path / "work"
    write_required(work)
    problems = oc.handoff_problems(work, strict=True)
    assert len(problems) == len(oc.ADVISORY_FILES) + 1
    assert "`spec/instrumentation-spec.md` is missing: write the instrumentation mapping." in problems
    assert "`harness/src/` is missing or empty: write the harness sources it holds." in problems
    for relative in oc.ADVISORY_FILES:
        (work / relative).write_text("present\n")
    (work / "harness/src").mkdir()
    (work / "harness/src/trace.go").write_text("package trace\n")
    assert oc.handoff_problems(work, strict=True) == []


def test_sema_unavailable_is_an_error_not_a_pass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    work = tmp_path / "work"
    write_required(work)
    monkeypatch.setattr(oc, "_ROOT", tmp_path / "no-root")
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))
    with pytest.raises(oc.SanyUnavailable, match=r"specular-sema not found"):
        oc.handoff_problems(work, strict=False)
    assert oc.handoff_problems(work, strict=False, sany_optional=True) == []
    # $SPECULAR_ROOT supplies _build/native/bin/specular-sema when this tree has none.
    sema = tmp_path / "other/_build/native/bin/specular-sema"
    sema.parent.mkdir(parents=True)
    sema.write_text("#!/bin/sh\nexit 0\n")
    sema.chmod(0o755)
    monkeypatch.setenv("SPECULAR_ROOT", str(tmp_path / "other"))
    tool, jars = oc.sany_tools()
    assert tool == str(sema) and jars == []


def _real_sany() -> tuple[str, list[Path]] | None:
    try:
        return oc.sany_tools()
    except oc.SanyUnavailable:
        return None


REAL_SANY = _real_sany()


@pytest.mark.skipif(REAL_SANY is None, reason="no native specular-sema in this environment")
def test_real_sany_accepts_a_module_and_rejects_parse_and_semantic_errors(tmp_path: Path) -> None:
    assert REAL_SANY is not None
    (tmp_path / "Good.tla").write_text("---- MODULE Good ----\nEXTENDS Naturals\nVARIABLE x\nInit == x = 0\n====\n")
    (tmp_path / "Bad.tla").write_text("fixture Bad.tla\n")
    (tmp_path / "Undefined.tla").write_text("---- MODULE Undefined ----\nVARIABLE x\nInit == y = 0\n====\n")
    assert oc.sany_problem(tmp_path, "Good.tla", *REAL_SANY) is None
    bad = oc.sany_problem(tmp_path, "Bad.tla", *REAL_SANY)
    assert bad is not None and "does not parse with SANY" in bad and "syntax error" in bad
    undefined = oc.sany_problem(tmp_path, "Undefined.tla", *REAL_SANY)
    assert undefined is not None and "Unknown operator" in undefined


def _sections(strict: bool) -> tuple[str, str]:
    text = render(
        "single-session/outputs-strict" if strict else "single-session/outputs", work_dir="/W", spec_dir="/W/spec"
    )
    required, _, recommended = text.partition("### Recommended")
    return required, recommended


def test_default_prompt_splits_required_and_recommended_like_the_check() -> None:
    required, recommended = _sections(strict=False)
    for relative in oc.REQUIRED_FILES:
        assert f"`/W/{relative}`" in required and f"`/W/{relative}`" not in recommended
    assert "`/W/traces/*.ndjson`" in required
    for relative in oc.ADVISORY_FILES:
        assert f"`/W/{relative}`" in recommended and f"`/W/{relative}`" not in required
    assert "`/W/harness/src/`" in recommended
    assert "Only the set of files is relaxed; the skills' steps and depth are not." in required


def test_strict_prompt_lists_every_output_as_required() -> None:
    required, recommended = _sections(strict=True)
    assert recommended == ""
    for relative in (*oc.REQUIRED_FILES, *oc.ADVISORY_FILES):
        assert f"`/W/{relative}`" in required
    assert "Every output below is required" in required and "relaxed" not in required
