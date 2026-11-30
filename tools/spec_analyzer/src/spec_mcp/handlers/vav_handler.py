"""Handler for Variable Assignment Validation (VAV) tool (native specular-sema HIR, Python fallback)."""

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from ..utils.errors import ExecutionError
from ..utils.logger import logger
from ..vav_analyzer import analyze_spec_vav
from .base import BaseHandler


class VAVHandler(BaseHandler):
    """Handler for run_vav_analysis tool.

    Validates TLA+ specs for variable assignment issues without a JVM:
    - MISSING: A variable is not assigned in some branch
    - DUPLICATE: A variable is assigned multiple times in the same path

    Uses native `specular-sema --vav --json` (backed by tlx-sema's resolved HIR)
    when available, falling back to the pure-Python analyzer otherwise.
    """

    @property
    def tool_name(self) -> str:
        return "run_vav_analysis"

    @property
    def argument_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "spec_file": {"type": "string", "description": "Path to TLA+ spec file (absolute path)"},
                "timeout": {"type": "integer", "description": "Timeout in seconds (default: 60)", "default": 60},
                "debug": {"type": "boolean", "description": "Enable debug output (default: false)", "default": False},
            },
            "required": ["spec_file"],
        }

    def _find_native_sema(self) -> str | None:
        native_bin = os.environ.get("SPECULAR_NATIVE_BIN")
        if native_bin:
            candidate = Path(native_bin) / "specular-sema"
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
        roots: list[Path] = []
        env_root = os.environ.get("SPECULAR_ROOT")
        if env_root:
            roots.append(Path(env_root))
        roots.append(Path(__file__).resolve().parents[5])
        for root in roots:
            candidate = root / "_build" / "native" / "bin" / "specular-sema"
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
        return shutil.which("specular-sema")

    async def execute(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Run VAV analysis on a TLA+ spec."""
        spec_file = arguments["spec_file"]
        timeout = arguments.get("timeout", 60)
        debug = arguments.get("debug", False)

        if not os.path.exists(spec_file):
            raise ExecutionError(f"Spec file not found: {spec_file}", details={"spec_file": spec_file, "exists": False})

        sema_bin = self._find_native_sema()
        if sema_bin:
            logger.info(f"Running native HIR VAV analysis via {sema_bin} on {spec_file}")
            try:
                spec_path = Path(spec_file).resolve()
                res = subprocess.run(
                    [sema_bin, "--vav", "--json", spec_path.name],
                    cwd=str(spec_path.parent),
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                )
                if res.returncode == 0 and res.stdout.strip():
                    payload = json.loads(res.stdout)
                    issues = payload["issues"]
                    output = payload["raw_output"]
                    return {
                        "issues": issues,
                        "issue_count": len(issues),
                        "summary": self._generate_summary(issues),
                        "raw_output": output,
                        "spec_file": spec_file,
                    }
                logger.warning("specular-sema --vav exited %s; falling back to Python VAV: %s", res.returncode, res.stderr)
            except subprocess.TimeoutExpired as e:
                raise ExecutionError(
                    f"VAV analysis timed out after {timeout} seconds",
                    details={"spec_file": spec_file, "timeout": timeout},
                ) from e
            except Exception as e:
                logger.warning("specular-sema --vav failed (%s); falling back to Python VAV", e)

        logger.info(f"Running pure-Python VAV analysis on {spec_file}")
        try:
            issues, output = analyze_spec_vav(spec_file, debug=debug)
            return {
                "issues": issues,
                "issue_count": len(issues),
                "summary": self._generate_summary(issues),
                "raw_output": output,
                "spec_file": spec_file,
            }
        except Exception as e:
            raise ExecutionError(f"Failed to run VAV analysis: {e}", details={"error": str(e)}) from e

    def _generate_summary(self, issues: list[dict[str, Any]]) -> str:
        """Generate a human-readable summary of issues."""
        if not issues:
            return "No variable assignment issues found. All variables are assigned exactly once in each branch."

        missing_count = sum(1 for i in issues if i["type"] == "MISSING")
        duplicate_count = sum(1 for i in issues if i["type"] == "DUPLICATE")

        parts = []
        if missing_count > 0:
            parts.append(f"{missing_count} MISSING variable(s)")
        if duplicate_count > 0:
            parts.append(f"{duplicate_count} DUPLICATE assignment(s)")

        summary = f"Found {len(issues)} issue(s): " + ", ".join(parts)
        affected_funcs = {i["function"] for i in issues}
        summary += f"\nAffected functions: {', '.join(sorted(affected_funcs))}"
        return summary
