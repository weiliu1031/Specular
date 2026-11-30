"""Debug session management for TLA+ trace validation (native tlx, no JVM)."""

from __future__ import annotations

import os
import sys

# Add parent directory to path for imports
_src_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _src_dir not in sys.path:
    sys.path.insert(0, _src_dir)

from debugger.breakpoint import Breakpoint, BreakpointHit, BreakpointStatistics  # noqa: E402
from debugger.native_session import NativeDebugSession, find_native_tlx  # noqa: E402


class DebugSession:
    """Manages a TLA+ trace validation debugging session using native `tlx`."""

    def __init__(
        self,
        spec_file: str,
        config_file: str,
        trace_file: str,
        work_dir: str,
        tla_jar: str | None = None,
        community_jar: str | None = None,
        port: int = 4712,
        host: str = "127.0.0.1",
    ):
        del tla_jar, community_jar
        self.spec_file = spec_file
        self.config_file = config_file
        self.trace_file = trace_file
        self.work_dir = os.path.abspath(work_dir)
        self.port = port
        self.host = host

        tlx_bin = find_native_tlx()
        if not tlx_bin:
            raise RuntimeError("Native tlx binary not found; set SPECULAR_NATIVE_BIN or install tlx onto PATH")

        self._native = NativeDebugSession(
            tlx_bin=tlx_bin,
            spec_file=self.spec_file,
            config_file=self.config_file,
            trace_file=self.trace_file,
            work_dir=self.work_dir,
        )
        self.is_running = False
        self.breakpoints: list[Breakpoint] = []
        self.breakpoint_hits: dict[tuple, BreakpointHit] = {}

    def start(self) -> bool:
        ok = self._native.start()
        self.is_running = ok
        return ok

    def set_breakpoints(self, breakpoints: list[Breakpoint]) -> None:
        self.breakpoints = breakpoints
        self._native.set_breakpoints(breakpoints)
        self.breakpoint_hits = self._native.breakpoint_hits

    def run_until_done(self, timeout: int | None = None, on_breakpoint_hit=None) -> BreakpointStatistics:
        return self._native.run_until_done(timeout=timeout or 300, on_breakpoint_hit=on_breakpoint_hit)

    def evaluate_at_breakpoint(self, expression: str, frame_id: int = 0) -> str | None:
        return self._native.evaluate_at_breakpoint(expression, frame_id)

    def get_variables_at_breakpoint(self, var_names: list[str], frame_id: int = 0) -> dict[str, str]:
        return {
            k: str(v) if v is not None else "None"
            for k, v in self._native.get_variables_at_breakpoint(var_names, frame_id).items()
        }

    def close(self) -> None:
        self._native.close()
        self.is_running = False
