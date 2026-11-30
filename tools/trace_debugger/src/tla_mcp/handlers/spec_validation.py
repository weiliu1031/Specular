"""Handler for validate_spec_syntax tool (native specular-sema, no JVM)."""

import os
import shutil
import subprocess
from typing import Any

from ..utils.errors import ExecutionError
from .base import BaseHandler


class SpecValidationHandler(BaseHandler):
    """Handler for validate_spec_syntax tool using native specular-sema."""

    @property
    def tool_name(self) -> str:
        return "validate_spec_syntax"

    @property
    def argument_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "spec_file": {"type": "string", "description": "TLA+ spec file name"},
                "config_file": {"type": "string", "description": "TLC config file name"},
                "work_dir": {"type": "string", "description": "Working directory (absolute path)"},
                "tla_jar": {"type": "string", "description": "Deprecated; ignored in native no-JVM mode"},
            },
            "required": ["spec_file", "config_file", "work_dir"],
        }

    def _find_native_sema(self) -> str:
        native_bin = os.environ.get("SPECULAR_NATIVE_BIN")
        if native_bin:
            candidate = os.path.join(native_bin, "specular-sema")
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
            raise ExecutionError(f"specular-sema not found in SPECULAR_NATIVE_BIN: {native_bin}")

        specular_root = os.environ.get("SPECULAR_ROOT")
        if not specular_root:
            this_file = os.path.abspath(__file__)
            specular_root = os.path.dirname(
                os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(this_file)))))
            )
        candidate = os.path.join(specular_root, "_build", "native", "bin", "specular-sema")
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
        found = shutil.which("specular-sema")
        if found:
            return found
        raise ExecutionError(
            "Native specular-sema binary not found; set SPECULAR_NATIVE_BIN or install specular-sema onto PATH"
        )

    async def execute(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Validate TLA+ spec syntax and semantics using native specular-sema."""
        spec_file = arguments["spec_file"]
        config_file = arguments["config_file"]
        work_dir = arguments["work_dir"]

        if not os.path.isdir(work_dir):
            raise ExecutionError(
                f"Working directory not found: {work_dir}", details={"work_dir": work_dir, "exists": False}
            )

        cmd = [self._find_native_sema(), spec_file]

        try:
            result = subprocess.run(cmd, cwd=work_dir, capture_output=True, text=True, timeout=10)
            output = result.stdout + result.stderr
            syntax_valid = result.returncode == 0
            errors = [line.strip() for line in output.splitlines() if line.strip()] if not syntax_valid else []
            return {
                "syntax_valid": syntax_valid,
                "output": output,
                "errors": errors,
                "spec_file": spec_file,
                "config_file": config_file,
                "work_dir": work_dir,
            }
        except subprocess.TimeoutExpired as e:
            raise ExecutionError(
                "Syntax validation timed out after 10 seconds", details={"spec_file": spec_file, "timeout": 10}
            ) from e
        except Exception as e:
            raise ExecutionError(f"Failed to run syntax validation: {e}", details={"error": str(e)}) from e
