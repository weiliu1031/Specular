"""Trace replay module (native tlx no-JVM default, with TLC fallback).

Replays a JSON counterexample trace and optionally evaluates an ALIAS
configuration operator using native `tlx` without requiring a JVM.
Produces both a TLC-style text output file and a JSON trace file compatible
with inv_checking_tool's TLCOutputReader.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import tempfile
from enum import Enum
from pathlib import Path
from typing import Any


class TraceFormat(Enum):
    """Supported trace input formats."""

    TLC = "tlc"  # Binary .bin format
    JSON = "json"  # JSON format


def _find_native_tlx() -> str:
    native_bin = os.environ.get("SPECULAR_NATIVE_BIN")
    if native_bin:
        candidate = Path(native_bin) / "tlx"
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
        raise RuntimeError(f"Expected executable tlx in SPECULAR_NATIVE_BIN: {candidate}")
    roots: list[Path] = []
    env_root = os.environ.get("SPECULAR_ROOT")
    if env_root:
        roots.append(Path(env_root))
    roots.append(Path(__file__).resolve().parents[3])
    for root in roots:
        candidate = root / "_build" / "native" / "bin" / "tlx"
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    found = shutil.which("tlx")
    if found:
        return found
    raise RuntimeError("Native tlx binary not found; set SPECULAR_NATIVE_BIN or install tlx onto PATH")


def _to_tla_literal(value: Any) -> str:
    """Convert a JSON value from a TLC/tlx JSON trace dump into a TLA+ literal."""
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
        # Record if all keys are valid TLA+ identifiers
        if all(isinstance(k, str) and re.fullmatch(r"[A-Za-z_]\w*", k) for k in value):
            items = ", ".join(f"{k} |-> {_to_tla_literal(v)}" for k, v in value.items())
            return f"[{items}]"
        # General function over finite domain
        domain = "{" + ", ".join(_to_tla_literal(k) for k in value) + "}"
        entries = list(value.items())
        body = _to_tla_literal(entries[-1][1])
        for k, v in reversed(entries[:-1]):
            body = f"IF _k = {_to_tla_literal(k)} THEN {_to_tla_literal(v)} ELSE {body}"
        return f"[_k \\in {domain} |-> {body}]"
    return f'"{value}"'


def _parse_cfg_alias_and_constants(cfg_path: Path | None) -> tuple[str | None, list[str]]:
    """Extract ALIAS operator name and CONSTANT/CONSTANTS lines from a TLC .cfg file."""
    if cfg_path is None or not cfg_path.is_file():
        return None, []
    alias: str | None = None
    constants: list[str] = []
    lines = cfg_path.read_text(errors="replace").splitlines()
    in_constants = False
    expect_alias = False
    for raw in lines:
        line = re.sub(r"\\\*.*$", "", raw).strip()
        if not line:
            continue
        if expect_alias:
            alias = line.split()[0]
            expect_alias = False
            continue
        upper = line.split()[0].upper()
        if upper == "ALIAS":
            rest = line[len("ALIAS") :].strip()
            if rest:
                alias = rest.split()[0]
            else:
                expect_alias = True
            in_constants = False
            continue
        if upper in {"CONSTANT", "CONSTANTS"}:
            in_constants = True
            constants.append(line)
            continue
        if upper in {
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
        }:
            in_constants = False
            continue
        if in_constants:
            constants.append(line)
    return alias, constants


def _parse_tla_value_text(raw: str) -> Any:
    """Best-effort parse of a TLA+ printed value from TLC/tlx stdout into JSON-compatible data."""
    text = raw.strip()
    if text == "TRUE":
        return True
    if text == "FALSE":
        return False
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    if text.startswith('"') and text.endswith('"'):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text[1:-1]
    return text


def _parse_states_from_tlx_stdout(output: str) -> list[tuple[int, dict[str, Any]]]:
    """Parse State N: ... blocks from tlx stdout (including ALIAS fields)."""
    states: list[tuple[int, dict[str, Any]]] = []
    blocks = re.split(r"(?m)^State (\d+):[^\n]*\n", output)
    for idx in range(1, len(blocks) - 1, 2):
        num = int(blocks[idx])
        body = blocks[idx + 1]
        # Stop at blank line or summary line
        lines: list[str] = []
        for line in body.splitlines():
            if not line.strip() or re.match(r"^\d+ states generated|^The coverage|^Finished in", line):
                break
            lines.append(line)
        state_vars: dict[str, Any] = {}
        current_key: str | None = None
        current_val: list[str] = []
        for line in lines:
            m = re.match(r"^(?:/\\\s+)?([A-Za-z_]\w*)\s*=\s*(.*)$", line.strip())
            if m:
                if current_key is not None:
                    state_vars[current_key] = _parse_tla_value_text("\n".join(current_val))
                current_key = m.group(1)
                current_val = [m.group(2)]
            elif current_key is not None:
                current_val.append(line.strip())
        if current_key is not None:
            state_vars[current_key] = _parse_tla_value_text("\n".join(current_val))
        states.append((num, state_vars))
    return states


def _extract_input_states(trace_data: dict[str, Any]) -> tuple[list[tuple[int, dict[str, Any]]], list[Any]]:
    ce = trace_data.get("counterexample", trace_data)
    raw_states = ce.get("state", [])
    states: list[tuple[int, dict[str, Any]]] = []
    for idx, entry in enumerate(raw_states, 1):
        if isinstance(entry, list) and len(entry) == 2 and isinstance(entry[1], dict):
            states.append((int(entry[0]), entry[1]))
        elif isinstance(entry, dict):
            states.append((idx, entry))
    return states, ce.get("action", [])


class TraceReplayer:
    """Native no-JVM trace replay wrapper powered by `tlx`."""

    def __init__(self, tla_jar: str | None = None, community_jar: str | None = None):
        del tla_jar, community_jar

    async def replay(
        self,
        spec_file: str,
        trace_file: str,
        work_dir: str,
        output_file: str,
        config_file: str | None = None,
        trace_format: TraceFormat = TraceFormat.JSON,
        java_opts: list[str] | None = None,
        timeout: int = 300,
        tlc_output_file: str | None = None,
    ) -> tuple[str, str]:
        """Replay a JSON trace file and evaluate ALIAS via native `tlx`."""
        del java_opts
        if trace_format != TraceFormat.JSON:
            raise RuntimeError(f"Unsupported trace format {trace_format.value}; native replay supports JSON traces")
        tlx_bin = _find_native_tlx()
        return await self._replay_native(
            tlx_bin=tlx_bin,
            spec_file=spec_file,
            trace_file=trace_file,
            work_dir=work_dir,
            output_file=output_file,
            config_file=config_file,
            timeout=timeout,
            tlc_output_file=tlc_output_file,
        )

    async def _replay_native(
        self,
        tlx_bin: str,
        spec_file: str,
        trace_file: str,
        work_dir: str,
        output_file: str,
        config_file: str | None,
        timeout: int,
        tlc_output_file: str | None,
    ) -> tuple[str, str]:
        """Replay a JSON trace using native `tlx` (supporting ALIAS evaluation)."""
        work = Path(work_dir).resolve()
        trace_path = Path(trace_file)
        if not trace_path.is_absolute():
            trace_path = work / trace_path
        trace_data = json.loads(trace_path.read_text(errors="replace"))
        states, actions = _extract_input_states(trace_data)
        if not states:
            raise RuntimeError(f"No states found in trace file: {trace_path}")

        cfg_path = (work / config_file) if config_file else None
        alias_op, const_lines = _parse_cfg_alias_and_constants(cfg_path)
        out_path = Path(output_file)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if not tlc_output_file:
            tlc_output_file = output_file.rsplit(".", 1)[0] + "_tlc_output.txt"

        if not alias_op:
            out_path.write_text(json.dumps(trace_data, indent=2) + "\n")
            lines = ["Error: Replay trace loaded.", "Error: The behavior up to this point is:"]
            for num, state_vars in states:
                lines.append(f"State {num}: <Replay>")
                for k, v in state_vars.items():
                    lines.append(f"/\\ {k} = {_to_tla_literal(v)}")
                lines.append("")
            lines.append(f'CounterExample written: {out_path}')
            Path(tlc_output_file).write_text("\n".join(lines) + "\n")
            return tlc_output_file, output_file

        # Build a temporary TLA+ module that steps through the exact trace states
        # and lets `tlx` evaluate ALIAS on every state.
        spec_module = Path(spec_file).stem
        all_vars = sorted({k for _, s in states for k in s})
        mod_name = f"_SpecularReplay_{os.getpid()}"
        tmp_tla = work / f"{mod_name}.tla"
        tmp_cfg = work / f"{mod_name}.cfg"
        metadir = tempfile.mkdtemp(prefix="tlx-replay-")

        def state_conj(state_vars: dict[str, Any], primed: bool) -> str:
            suffix = "'" if primed else ""
            return " /\\ ".join(f"{v}{suffix} = {_to_tla_literal(state_vars[v])}" for v in all_vars if v in state_vars)

        next_arms = []
        for idx in range(len(states) - 1):
            cur_step = idx + 1
            nxt_state = states[idx + 1][1]
            next_arms.append(f"  \\/ (_replay_idx = {cur_step} /\\ _replay_idx' = {cur_step + 1} /\\ {state_conj(nxt_state, True)})")
        if not next_arms:
            next_arms.append("  \\/ FALSE")

        tla_text = "\n".join(
            [
                f"---- MODULE {mod_name} ----",
                f"EXTENDS {spec_module}, Naturals",
                "VARIABLE _replay_idx",
                f"_ReplayInit == _replay_idx = 1 /\\ {state_conj(states[0][1], False)}",
                "_ReplayNext ==",
                *next_arms,
                f"_ReplayInv == _replay_idx < {len(states)}",
                "====",
                "",
            ]
        )
        cfg_lines = [*const_lines, "INIT _ReplayInit", "NEXT _ReplayNext", "INVARIANT _ReplayInv", f"ALIAS {alias_op}"]

        try:
            tmp_tla.write_text(tla_text)
            tmp_cfg.write_text("\n".join(cfg_lines) + "\n")
            cmd = [
                tlx_bin,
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
            ]
            process = await asyncio.create_subprocess_exec(
                *cmd, cwd=work_dir, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
            )
            try:
                stdout, _ = await asyncio.wait_for(process.communicate(), timeout=timeout)
            except asyncio.TimeoutError as e:
                process.kill()
                raise RuntimeError(f"Trace replay timed out after {timeout}s") from e

            output = stdout.decode("utf-8", errors="replace")
            aliased_states = _parse_states_from_tlx_stdout(output)
            if not aliased_states:
                raise RuntimeError(f"Native tlx trace replay failed (exit {process.returncode}):\n{output}")

            out_vars = sorted({k for _, s in aliased_states for k in s})
            out_payload = {
                "counterexample": {
                    "state": [[num, s] for num, s in aliased_states],
                    "action": actions,
                },
                "vars": out_vars,
            }
            out_path.write_text(json.dumps(out_payload, indent=2) + "\n")
            Path(tlc_output_file).write_text(output + f"\nCounterExample written: {out_path}\n")
            return tlc_output_file, output_file
        finally:
            tmp_tla.unlink(missing_ok=True)
            tmp_cfg.unlink(missing_ok=True)
            shutil.rmtree(metadir, ignore_errors=True)

    def replay_sync(self, **kwargs) -> tuple[str, str]:
        """Synchronous version of replay."""
        return asyncio.run(self.replay(**kwargs))
