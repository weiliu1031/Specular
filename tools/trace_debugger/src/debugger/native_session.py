"""Native no-JVM trace debugging backend powered by `tlx`.

Provides the same `DebugSession` interface as the legacy TLC DAP backend:
  - Breakpoint hit statistics via `tlx -coverage 0`
  - State/variable collection at breakpoints via `tlx -dumpTrace json`
  - Expression evaluation at breakpoints (direct lookup + one-shot `tlx` ALIAS eval)
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from debugger.breakpoint import Breakpoint, BreakpointHit, BreakpointStatistics

logger = logging.getLogger(__name__)

_COVERAGE_RE = re.compile(r"line (\d+), col (\d+) to line (\d+), col (\d+) of module (\w+)>?:\s*(\d+)")
_LEVEL_COND_RE = re.compile(r'TLCGet\s*\(\s*"level"\s*\)\s*=\s*(\d+)')
_L_COND_RE = re.compile(r"\bl\s*=\s*(\d+)")
_PROBE_RE = re.compile(r'<<"_SPECULAR_BP_",\s*"([^"]+)",\s*(\d+),\s*(\d+)>>')
_NON_INSTRUMENTABLE_HEAD = re.compile(
    r"^(?:$|\\\*|\(\*|-{4,}|={4,}|MODULE\b|EXTENDS\b|VARIABLES?\b|CONSTANTS?\b|LOCAL\b|INSTANCE\b|ASSUME\b|THEOREM\b|IF\b|THEN\b|ELSE\b|LET\b|IN\b|CASE\b|\[\])"
)


def find_native_tlx() -> str | None:
    native_bin = os.environ.get("SPECULAR_NATIVE_BIN")
    if native_bin:
        candidate = Path(native_bin) / "tlx"
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    roots: list[Path] = []
    env_root = os.environ.get("SPECULAR_ROOT")
    if env_root:
        roots.append(Path(env_root))
    roots.append(Path(__file__).resolve().parents[4])
    for root in roots:
        candidate = root / "_build" / "native" / "bin" / "tlx"
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return shutil.which("tlx")


def _module_name(filename: str) -> str:
    return Path(filename).stem


def _to_tla_literal(value: Any) -> str:
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    if isinstance(value, list):
        return "<<" + ", ".join(_to_tla_literal(v) for v in value) + ">>"
    if isinstance(value, dict):
        if not value:
            return "[x \\in {} |-> x]"
        if all(isinstance(k, str) and re.fullmatch(r"[A-Za-z_]\w*", k) for k in value):
            return "[" + ", ".join(f"{k} |-> {_to_tla_literal(v)}" for k, v in value.items()) + "]"
        domain = "{" + ", ".join(_to_tla_literal(k) for k in value) + "}"
        entries = list(value.items())
        body = _to_tla_literal(entries[-1][1])
        for k, v in reversed(entries[:-1]):
            body = f"IF _k = {_to_tla_literal(k)} THEN {_to_tla_literal(v)} ELSE {body}"
        return f"[_k \\in {domain} |-> {body}]"
    return f'"{value}"'


class NativeDebugSession:
    """No-JVM trace debugging session using `tlx`."""

    def __init__(
        self,
        tlx_bin: str,
        spec_file: str,
        config_file: str,
        trace_file: str,
        work_dir: str,
    ) -> None:
        self.tlx_bin = tlx_bin
        self.spec_file = spec_file
        self.config_file = config_file
        self.trace_file = trace_file
        self.work_dir = os.path.abspath(work_dir)
        self.is_running = False
        self.breakpoints: list[Breakpoint] = []
        self.breakpoint_hits: dict[tuple[str, int], BreakpointHit] = {}
        self._states: dict[int, dict[str, Any]] = {}
        self._tmp_dir: str | None = None

    def start(self) -> bool:
        if not (os.path.isfile(self.tlx_bin) and os.access(self.tlx_bin, os.X_OK)):
            return False
        self._tmp_dir = tempfile.mkdtemp(prefix="tlx-debug-")
        self.is_running = True
        return True

    def set_breakpoints(self, breakpoints: list[Breakpoint]) -> None:
        self.breakpoints = list(breakpoints)
        self.breakpoint_hits = {}
        for bp in self.breakpoints:
            file_name = bp.file if bp.file else self.spec_file
            self.breakpoint_hits[(file_name, bp.line)] = BreakpointHit(
                file=file_name, line=bp.line, description=bp.description, hit_count=0
            )

    def _parse_coverage(self, output: str) -> list[tuple[str, int, int, int]]:
        """Return list of (module, begin_line, end_line, hit_count)."""
        spans: list[tuple[str, int, int, int]] = []
        for line in output.splitlines():
            m = _COVERAGE_RE.search(line)
            if m:
                spans.append((m.group(5), int(m.group(1)), int(m.group(3)), int(m.group(6))))
        return spans

    def _load_states(self, trace_dump: Path) -> dict[int, dict[str, Any]]:
        if not trace_dump.is_file():
            return {}
        try:
            data = json.loads(trace_dump.read_text(errors="replace"))
        except (OSError, json.JSONDecodeError):
            return {}
        ce = data.get("counterexample", data)
        states: dict[int, dict[str, Any]] = {}
        for idx, entry in enumerate(ce.get("state", []), 1):
            if isinstance(entry, list) and len(entry) == 2 and isinstance(entry[1], dict):
                states[int(entry[0])] = entry[1]
            elif isinstance(entry, dict):
                states[idx] = entry
        return states

    def _matching_levels(self, bp: Breakpoint) -> list[int]:
        if not self._states:
            return []
        cond = (bp.condition or "").strip()
        if not cond:
            return sorted(self._states.keys())
        m = _LEVEL_COND_RE.search(cond)
        if m:
            level = int(m.group(1))
            return [level] if level in self._states else []
        m_l = _L_COND_RE.search(cond)
        if m_l:
            target_l = int(m_l.group(1))
            return [lvl for lvl, st in sorted(self._states.items()) if st.get("l") == target_l]
        return sorted(self._states.keys())

    def _ensure_extends_tlc(self, text: str) -> str:
        """Ensure `TLC` is included in the module's EXTENDS clause."""
        m = re.search(r"(?m)^(\s*EXTENDS\s+)([^\n]+)", text)
        if m:
            mods = [item.strip() for item in m.group(2).split(",") if item.strip()]
            if "TLC" in mods:
                return text
            return text[: m.start()] + m.group(1) + m.group(2).rstrip() + ", TLC" + text[m.end() :]
        mod_hdr = re.search(r"(?m)^(-{4,}\s*MODULE\s+\w+\s*-{4,}\s*\n)", text)
        if mod_hdr:
            return text[: mod_hdr.end()] + "EXTENDS TLC\n" + text[mod_hdr.end() :]
        return text

    def _instrument_workspace(self, work_copy: Path) -> set[tuple[str, int]]:
        """Copy .tla/.cfg files into work_copy and inject PrintT probes at breakpoint lines."""
        src_dir = Path(self.work_dir)
        for item in src_dir.iterdir():
            if item.is_file() and item.suffix in {".tla", ".cfg"}:
                shutil.copy2(item, work_copy / item.name)

        bps_by_file: dict[str, list[Breakpoint]] = {}
        for bp in self.breakpoints:
            fname = bp.file if bp.file else self.spec_file
            bps_by_file.setdefault(fname, []).append(bp)

        instrumented: set[tuple[str, int]] = set()
        for fname, bps in bps_by_file.items():
            target = work_copy / fname
            if not target.is_file():
                continue
            lines = target.read_text(errors="replace").splitlines(keepends=True)
            changed = False
            for bp in bps:
                idx = bp.line - 1
                if not (0 <= idx < len(lines)):
                    continue
                raw = lines[idx]
                stripped = raw.strip()
                if _NON_INSTRUMENTABLE_HEAD.match(stripped):
                    continue
                cond = (bp.condition or "").strip()
                probe_call = f'PrintT(<<"_SPECULAR_BP_", "{fname}", {bp.line}, TLCGet("level")>>)'
                probe = f"(IF ({cond}) THEN {probe_call} ELSE TRUE)" if cond else probe_call
                m_conj = re.match(r"^(\s*(?:/\\|\\/)?\s*)(.+?)(\r?\n?)$", raw)
                m_def = re.match(r"^(\s*[A-Za-z_]\w*(?:\([^)]*\))?\s*==\s*)(.+?)(\r?\n?)$", raw)
                if m_def and m_def.group(2).strip():
                    lines[idx] = f"{m_def.group(1)}{probe} /\\ {m_def.group(2)}{m_def.group(3)}"
                    instrumented.add((fname, bp.line))
                    changed = True
                elif m_conj and raw.lstrip().startswith(("/\\", "\\/")):
                    lines[idx] = f"{m_conj.group(1)}{probe} /\\ {m_conj.group(2)}{m_conj.group(3)}"
                    instrumented.add((fname, bp.line))
                    changed = True
            if changed:
                target.write_text(self._ensure_extends_tlc("".join(lines)))
        return instrumented

    def _parse_probe_hits(self, output: str) -> dict[tuple[str, int], list[int]]:
        """Parse `<<\"_SPECULAR_BP_\", file, line, level>>` probe hits."""
        hits: dict[tuple[str, int], list[int]] = {}
        for m in _PROBE_RE.finditer(output):
            key = (m.group(1), int(m.group(2)))
            hits.setdefault(key, []).append(int(m.group(3)))
        return hits

    def run_until_done(
        self,
        timeout: float = 300,
        on_breakpoint_hit: Callable[[str, int, int], None] | None = None,
    ) -> BreakpointStatistics:
        if not self._tmp_dir:
            self._tmp_dir = tempfile.mkdtemp(prefix="tlx-debug-")
        trace_dump = Path(self._tmp_dir) / "trace.json"
        metadir = Path(self._tmp_dir) / "meta"
        metadir.mkdir(exist_ok=True)

        env = os.environ.copy()
        trace_path = Path(self.trace_file)
        if not trace_path.is_absolute():
            trace_path = Path(self.work_dir) / trace_path
        env["JSON"] = str(trace_path)

        # Try instrumented copy first (captures failing conjuncts & arbitrary conditions)
        work_copy = Path(self._tmp_dir) / "instrumented"
        work_copy.mkdir(exist_ok=True)
        instrumented = self._instrument_workspace(work_copy) if self.breakpoints else set()

        def run_tlx_in(cwd: str) -> tuple[int, str]:
            cmd = [
                self.tlx_bin,
                "check",
                "-tlc",
                "-workers",
                "1",
                "-coverage",
                "0",
                "-dumpTrace",
                "json",
                str(trace_dump),
                "-config",
                self.config_file,
                "-metadir",
                str(metadir),
                self.spec_file,
            ]
            res = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
            return res.returncode, res.stdout + res.stderr

        output = ""
        probe_hits: dict[tuple[str, int], list[int]] = {}
        if instrumented:
            rc, inst_out = run_tlx_in(str(work_copy))
            if "syntax error" in inst_out or "Parse Error" in inst_out or rc == 150:
                logger.debug("Instrumented spec did not parse (rc=%s); falling back to uninstrumented run", rc)
                instrumented = set()
                trace_dump.unlink(missing_ok=True)
            else:
                output = inst_out
                probe_hits = self._parse_probe_hits(output)

        if not output:
            _, output = run_tlx_in(self.work_dir)

        spans = self._parse_coverage(output)
        self._states = self._load_states(trace_dump)

        total_hits = 0
        for bp in self.breakpoints:
            file_name = bp.file if bp.file else self.spec_file
            key = (file_name, bp.line)
            if key in instrumented:
                hit_levels = probe_hits.get(key, [])
                hit_count = len(hit_levels)
                levels = list(dict.fromkeys(lvl for lvl in hit_levels if lvl in self._states))
            else:
                mod = _module_name(file_name)
                matching_hits = [
                    count for m, start, end, count in spans if m == mod and start <= bp.line <= end
                ]
                hit_count = max(matching_hits) if matching_hits else 0
                if hit_count == 0 and spans:
                    preceding = [(start, count) for m, start, _end, count in spans if m == mod and start <= bp.line]
                    if preceding:
                        hit_count = max(preceding, key=lambda item: item[0])[1]

                levels = self._matching_levels(bp)
                if bp.condition and not levels and self._states:
                    hit_count = 0
                elif levels and hit_count == 0:
                    hit_count = len(levels)

            self.breakpoint_hits[key].hit_count = hit_count
            total_hits += hit_count

            if on_breakpoint_hit and hit_count > 0:
                for lvl in levels:
                    on_breakpoint_hit(file_name, bp.line, lvl)

        return BreakpointStatistics(hits=list(self.breakpoint_hits.values()), total_hits=total_hits)

    def get_variables_at_breakpoint(self, var_names: list[str], frame_id: int) -> dict[str, Any]:
        state = self._states.get(frame_id, {})
        result: dict[str, Any] = {}
        for name in var_names:
            if name in state:
                result[name] = state[name]
            else:
                result[name] = None
        return result

    def evaluate_at_breakpoint(self, expression: str, frame_id: int) -> Any:
        state = self._states.get(frame_id, {})
        expr = expression.strip()
        if expr in state:
            return state[expr]
        if _LEVEL_COND_RE.fullmatch(expr):
            return str(frame_id == int(_LEVEL_COND_RE.fullmatch(expr).group(1)))
        if expr == 'TLCGet("level")':
            return frame_id
        # Evaluate arbitrary TLA+ expression via one-shot tlx ALIAS on the captured state
        return self._eval_expression_via_tlx(expr, state)

    def _extract_cfg_constants(self) -> list[str]:
        """Extract CONSTANT / CONSTANTS sections from self.config_file."""
        cfg_path = Path(self.config_file)
        if not cfg_path.is_absolute():
            cfg_path = Path(self.work_dir) / cfg_path
        if not cfg_path.is_file():
            return []
        constants: list[str] = []
        in_constants = False
        section_keywords = {
            "SPECIFICATION",
            "INIT",
            "NEXT",
            "INVARIANT",
            "INVARIANTS",
            "PROPERTY",
            "PROPERTIES",
            "CONSTRAINT",
            "CONSTRAINTS",
            "ACTION_CONSTRAINT",
            "SYMMETRY",
            "VIEW",
            "CHECK_DEADLOCK",
            "POSTCONDITION",
            "ALIAS",
        }
        for raw in cfg_path.read_text(errors="replace").splitlines():
            line = re.sub(r"\\\*.*$", "", raw).strip()
            if not line:
                continue
            head = line.split()[0].upper()
            if head in {"CONSTANT", "CONSTANTS"}:
                in_constants = True
                constants.append(line)
            elif head in section_keywords:
                in_constants = False
            elif in_constants:
                constants.append(line)
        return constants

    def _eval_expression_via_tlx(self, expr: str, state: dict[str, Any]) -> Any:
        if not state:
            return None
        spec_module = _module_name(self.spec_file)
        mod_name = f"_SpecularEval_{os.getpid()}"
        tmp_tla = Path(self.work_dir) / f"{mod_name}.tla"
        tmp_cfg = Path(self.work_dir) / f"{mod_name}.cfg"
        metadir = tempfile.mkdtemp(prefix="tlx-eval-")
        init_conj = " /\\ ".join(f"{k} = {_to_tla_literal(v)}" for k, v in sorted(state.items()))
        keep_conj = " /\\ ".join(f"{k}' = {k}" for k in sorted(state.keys()))
        tla_text = "\n".join(
            [
                f"---- MODULE {mod_name} ----",
                f"EXTENDS {spec_module}, Naturals, Sequences, FiniteSets, TLC",
                "VARIABLE _eval_done",
                f"_EvalInit == _eval_done = FALSE /\\ {init_conj}",
                f"_EvalNext == _eval_done = FALSE /\\ _eval_done' = TRUE /\\ {keep_conj}",
                "_EvalInv == ~_eval_done",
                f"_EvalAlias == [_result |-> ({expr})]",
                "====",
                "",
            ]
        )
        cfg_lines = [*self._extract_cfg_constants(), "INIT _EvalInit", "NEXT _EvalNext", "INVARIANT _EvalInv", "ALIAS _EvalAlias"]
        cfg_text = "\n".join(cfg_lines) + "\n"
        try:
            tmp_tla.write_text(tla_text)
            tmp_cfg.write_text(cfg_text)
            res = subprocess.run(
                [
                    self.tlx_bin,
                    "check",
                    "-tlc",
                    "-workers",
                    "1",
                    "-deadlock",
                    "-config",
                    tmp_cfg.name,
                    "-metadir",
                    metadir,
                    tmp_tla.name,
                ],
                cwd=self.work_dir,
                capture_output=True,
                text=True,
                timeout=30,
            )
            out = res.stdout + res.stderr
            m = re.search(r"(?m)^(?:/\\\s+)?_result\s*=\s*(.+)$", out)
            return m.group(1).strip() if m else None
        except Exception as exc:
            logger.warning("Native expression eval failed for %r: %s", expr, exc)
            return None
        finally:
            tmp_tla.unlink(missing_ok=True)
            tmp_cfg.unlink(missing_ok=True)
            shutil.rmtree(metadir, ignore_errors=True)

    def close(self) -> None:
        self.is_running = False
        if self._tmp_dir:
            shutil.rmtree(self._tmp_dir, ignore_errors=True)
            self._tmp_dir = None
