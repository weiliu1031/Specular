"""Pure-Python TLA+ Variable Assignment Validation (VAV) analyzer.

Replaces the Java/SANY CFA VAV pass so `spec_analyzer` runs without a JVM.
Checks each action operator (operators containing primed assignments or UNCHANGED)
for:
  - MISSING: a declared state variable is not assigned along some branch.
  - DUPLICATE: a declared state variable is assigned more than once on the same path.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_IGNORED_OPERATORS = frozenset({"Init", "Spec", "Next", "TypeOK", "Liveness", "Fairness", "Termination"})
_SKIP_KEYWORDS = frozenset(
    {
        "MODULE",
        "EXTENDS",
        "INSTANCE",
        "LOCAL",
        "VARIABLE",
        "VARIABLES",
        "CONSTANT",
        "CONSTANTS",
        "ASSUME",
        "ASSUMPTION",
        "AXIOM",
        "THEOREM",
        "PROOF",
        "QED",
        "BY",
        "OBVIOUS",
        "OMITTED",
        "USE",
        "HIDE",
        "DEFINE",
        "HAVE",
        "TAKE",
        "WITNESS",
        "PICK",
        "SUFFICES",
        "NEW",
        "PROVE",
        "RECURSIVE",
    }
)


def strip_tla_comments(text: str) -> str:
    """Remove TLA+ line comments (`\\* ...`) and nested block comments (`(* ... *)`), preserving newlines."""
    out: list[str] = []
    i = 0
    n = len(text)
    block_depth = 0
    in_string = False
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if block_depth > 0:
            if ch == "(" and nxt == "*":
                block_depth += 1
                i += 2
            elif ch == "*" and nxt == ")":
                block_depth -= 1
                i += 2
            else:
                if ch == "\n":
                    out.append("\n")
                i += 1
            continue
        if in_string:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(nxt)
                i += 2
            elif ch == '"':
                in_string = False
                i += 1
            else:
                i += 1
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
        elif ch == "(" and nxt == "*":
            block_depth = 1
            i += 2
        elif ch == "\\" and nxt == "*":
            while i < n and text[i] != "\n":
                i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _extract_module_body(text: str) -> str:
    """Return text between ---- MODULE Name ---- and ====."""
    start = re.search(r"-{4,}\s*MODULE\s+\w+\s*-{4,}", text)
    if start:
        text = text[start.end() :]
    end = re.search(r"(?m)^={4,}", text)
    if end:
        text = text[: end.start()]
    return text


def _collect_extends(body: str) -> list[str]:
    names: list[str] = []
    for match in re.finditer(r"(?m)^\s*EXTENDS\s+([^\n]+)", body):
        for item in match.group(1).split(","):
            name = item.strip()
            if name:
                names.append(name)
    return names


def _collect_variables(body: str) -> list[str]:
    """Collect declared VARIABLE / VARIABLES names in order."""
    variables: list[str] = []
    # Match VARIABLE(S) followed by comma-separated identifiers (possibly spanning multiple lines)
    pattern = re.compile(
        r"(?m)^\s*VARIABLES?\s+([A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*)",
    )
    for match in pattern.finditer(body):
        for item in match.group(1).split(","):
            name = item.strip()
            if name and name not in variables:
                variables.append(name)
    return variables


@dataclass
class OperatorDef:
    name: str
    params: list[str]
    body: str
    line: int


def _collect_operators(body: str) -> dict[str, OperatorDef]:
    """Parse top-level TLA+ operator definitions `Name == ...` or `Name(a, b) == ...`."""
    lines = body.splitlines()
    starts: list[tuple[int, str, list[str], str]] = []
    def_re = re.compile(r"^(?:LOCAL\s+)?([A-Za-z_]\w*)(?:\s*\(([^)]*)\))?\s*==(.*)$")
    decl_re = re.compile(
        r"^(?:EXTENDS|VARIABLES?|CONSTANTS?|ASSUME|ASSUMPTION|AXIOM|THEOREM|INSTANCE|LOCAL\s+INSTANCE|RECURSIVE)\b"
    )

    for idx, raw in enumerate(lines):
        if raw and not raw[0].isspace():
            stripped = raw.strip()
            m = def_re.match(stripped)
            if m and m.group(1) not in _SKIP_KEYWORDS:
                params = [p.strip() for p in (m.group(2) or "").split(",") if p.strip()]
                starts.append((idx, m.group(1), params, m.group(3)))
            elif decl_re.match(stripped):
                starts.append((idx, "__DECL__", [], ""))

    operators: dict[str, OperatorDef] = {}
    for pos, (line_idx, name, params, first_rest) in enumerate(starts):
        if name == "__DECL__":
            continue
        end_idx = starts[pos + 1][0] if pos + 1 < len(starts) else len(lines)
        chunk = [first_rest, *lines[line_idx + 1 : end_idx]]
        operators[name] = OperatorDef(name=name, params=params, body="\n".join(chunk).strip(), line=line_idx + 1)
    return operators


def _resolve_var_aliases(operators: dict[str, OperatorDef], variables: set[str]) -> dict[str, set[str]]:
    """Resolve zero-arg tuple operators like `vars == <<a, b, c>>` into sets of variables."""
    aliases: dict[str, set[str]] = {}
    for _ in range(4):
        changed = False
        for name, op in operators.items():
            if op.params:
                continue
            m = re.fullmatch(r"<<\s*([^>]+?)\s*>>", op.body, re.DOTALL)
            if not m:
                continue
            resolved: set[str] = set()
            valid = True
            for item in m.group(1).split(","):
                tok = item.strip()
                if tok in variables:
                    resolved.add(tok)
                elif tok in aliases:
                    resolved.update(aliases[tok])
                else:
                    valid = False
                    break
            if valid and resolved and aliases.get(name) != resolved:
                aliases[name] = resolved
                changed = True
        if not changed:
            break
    return aliases


def _split_top_level(expr: str, op_token: str) -> list[str]:
    """Split a TLA+ expression on top-level `/\\` or `\\/` (respecting parens, brackets, braces, IF/THEN/ELSE)."""
    parts: list[str] = []
    buf: list[str] = []
    i = 0
    n = len(expr)
    paren = 0
    bracket = 0
    brace = 0
    angle = 0
    if_depth = 0
    let_depth = 0
    in_string = False

    def word_at(pos: int) -> str:
        if pos > 0 and (expr[pos - 1].isalnum() or expr[pos - 1] == "_"):
            return ""
        j = pos
        while j < n and (expr[j].isalnum() or expr[j] == "_"):
            j += 1
        return expr[pos:j]

    while i < n:
        ch = expr[i]
        nxt = expr[i + 1] if i + 1 < n else ""
        if in_string:
            buf.append(ch)
            if ch == "\\" and i + 1 < n:
                buf.append(nxt)
                i += 2
            elif ch == '"':
                in_string = False
                i += 1
            else:
                i += 1
            continue
        if ch == '"':
            in_string = True
            buf.append(ch)
            i += 1
            continue
        if (
            paren == 0
            and bracket == 0
            and brace == 0
            and angle == 0
            and if_depth == 0
            and let_depth == 0
            and expr.startswith(op_token, i)
        ):
            piece = "".join(buf).strip()
            if piece:
                parts.append(piece)
            buf = []
            i += len(op_token)
            continue

        if ch == "<" and nxt == "<":
            angle += 1
            buf.append("<<")
            i += 2
            continue
        if ch == ">" and nxt == ">":
            angle = max(0, angle - 1)
            buf.append(">>")
            i += 2
            continue
        if ch == "(":
            paren += 1
            buf.append(ch)
            i += 1
            continue
        if ch == ")":
            paren = max(0, paren - 1)
            buf.append(ch)
            i += 1
            continue
        if ch == "[":
            bracket += 1
            buf.append(ch)
            i += 1
            continue
        if ch == "]":
            bracket = max(0, bracket - 1)
            buf.append(ch)
            i += 1
            continue
        if ch == "{":
            brace += 1
            buf.append(ch)
            i += 1
            continue
        if ch == "}":
            brace = max(0, brace - 1)
            buf.append(ch)
            i += 1
            continue

        w = word_at(i) if ch.isalpha() else ""
        if w == "IF":
            if_depth += 1
        elif w == "ELSE" and if_depth > 0:
            if_depth -= 1
        elif w == "LET":
            let_depth += 1
        elif w == "IN" and let_depth > 0:
            let_depth -= 1

        buf.append(ch)
        i += 1

    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _strip_outer_parens(expr: str) -> str:
    expr = expr.strip()
    while expr.startswith("(") and expr.endswith(")"):
        depth = 0
        balanced = True
        for idx, ch in enumerate(expr):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0 and idx < len(expr) - 1:
                    balanced = False
                    break
        if balanced and depth == 0:
            expr = expr[1:-1].strip()
        else:
            break
    return expr


def _split_if_then_else(expr: str) -> tuple[str, str, str] | None:
    """If expr is `IF cond THEN a ELSE b` at top level, return (cond, a, b)."""
    expr = _strip_outer_parens(expr)
    if not re.match(r"^IF\b", expr):
        return None
    paren = bracket = brace = angle = 0
    if_depth = 0
    then_pos = -1
    else_pos = -1
    i = 0
    n = len(expr)
    in_string = False

    def word_at(pos: int) -> str:
        if pos > 0 and (expr[pos - 1].isalnum() or expr[pos - 1] == "_"):
            return ""
        j = pos
        while j < n and (expr[j].isalnum() or expr[j] == "_"):
            j += 1
        return expr[pos:j]

    while i < n:
        ch = expr[i]
        nxt = expr[i + 1] if i + 1 < n else ""
        if in_string:
            if ch == "\\" and i + 1 < n:
                i += 2
            elif ch == '"':
                in_string = False
                i += 1
            else:
                i += 1
            continue
        if ch == '"':
            in_string = True
            i += 1
            continue
        if ch == "<" and nxt == "<":
            angle += 1
            i += 2
            continue
        if ch == ">" and nxt == ">":
            angle = max(0, angle - 1)
            i += 2
            continue
        if ch == "(":
            paren += 1
        elif ch == ")":
            paren = max(0, paren - 1)
        elif ch == "[":
            bracket += 1
        elif ch == "]":
            bracket = max(0, bracket - 1)
        elif ch == "{":
            brace += 1
        elif ch == "}":
            brace = max(0, brace - 1)
        elif paren == 0 and bracket == 0 and brace == 0 and angle == 0 and ch.isalpha():
            w = word_at(i)
            if w == "IF":
                if_depth += 1
                i += 2
                continue
            if w == "THEN" and if_depth == 1 and then_pos == -1:
                then_pos = i
                i += 4
                continue
            if w == "ELSE":
                if if_depth == 1 and then_pos != -1 and else_pos == -1:
                    else_pos = i
                    break
                if if_depth > 1:
                    if_depth -= 1
                i += 4
                continue
        i += 1

    if then_pos != -1 and else_pos != -1:
        return expr[2:then_pos].strip(), expr[then_pos + 4 : else_pos].strip(), expr[else_pos + 4 :].strip()
    return None


def _split_case_branches(expr: str) -> list[tuple[str, str]] | None:
    """If expr is `CASE p1 -> e1 [] p2 -> e2 ...`, return list of (guard, body)."""
    expr = _strip_outer_parens(expr)
    if not re.match(r"^CASE\b", expr):
        return None
    rest = expr[4:].strip()
    arms = _split_top_level(rest, "[]")
    if not arms:
        return None
    parsed: list[tuple[str, str]] = []
    for arm in arms:
        parts = _split_top_level(arm, "->")
        if len(parts) < 2:
            return None
        parsed.append((parts[0].strip(), "->".join(parts[1:]).strip()))
    return parsed


@dataclass
class BranchState:
    assigned: dict[str, list[str]]
    path: list[str]

    def copy(self) -> BranchState:
        return BranchState(assigned={k: list(v) for k, v in self.assigned.items()}, path=list(self.path))

    def record(self, var: str, loc: str) -> None:
        self.assigned.setdefault(var, []).append(loc)


def _extract_leaf_assignments(
    expr: str,
    variables: set[str],
    var_aliases: dict[str, set[str]],
    operators: dict[str, OperatorDef],
    visited_ops: frozenset[str],
) -> list[BranchState]:
    """Compute possible assignment branches for an expression."""
    expr = _strip_outer_parens(expr)
    if not expr:
        return [BranchState(assigned={}, path=[])]

    # Unwrap leading quantifier (\E x \in S : body  or  \A x \in S : body)
    q_match = re.match(r"^\\[EA]\s+[^:]+:\s*(.+)$", expr, re.DOTALL)
    if q_match:
        return _extract_leaf_assignments(q_match.group(1), variables, var_aliases, operators, visited_ops)

    # Unwrap LET ... IN body
    let_match = re.match(r"^LET\b.*?\bIN\b\s*(.+)$", expr, re.DOTALL)
    if let_match:
        return _extract_leaf_assignments(let_match.group(1), variables, var_aliases, operators, visited_ops)

    # Top-level disjunction (branches)
    disj = _split_top_level(expr, "\\/")
    if len(disj) > 1:
        branches: list[BranchState] = []
        for idx, branch_expr in enumerate(disj, 1):
            for st in _extract_leaf_assignments(branch_expr, variables, var_aliases, operators, visited_ops):
                st.path.insert(0, f"disj#{idx}")
                branches.append(st)
        return branches

    # Top-level conjunction (combine sequentially)
    conj = _split_top_level(expr, "/\\")
    if len(conj) > 1:
        states = [BranchState(assigned={}, path=[])]
        for part in conj:
            part_states = _extract_leaf_assignments(part, variables, var_aliases, operators, visited_ops)
            combined: list[BranchState] = []
            for base in states:
                for ps in part_states:
                    merged = base.copy()
                    for var, locs in ps.assigned.items():
                        for loc in locs:
                            merged.record(var, loc)
                    merged.path.extend(ps.path)
                    combined.append(merged)
                    if len(combined) >= 64:
                        break
                if len(combined) >= 64:
                    break
            states = combined
        return states

    # IF cond THEN a ELSE b
    ite = _split_if_then_else(expr)
    if ite is not None:
        cond, then_expr, else_expr = ite
        branches = []
        for st in _extract_leaf_assignments(then_expr, variables, var_aliases, operators, visited_ops):
            st.path.insert(0, f"IF ({cond[:40]}) THEN")
            branches.append(st)
        for st in _extract_leaf_assignments(else_expr, variables, var_aliases, operators, visited_ops):
            st.path.insert(0, f"IF ({cond[:40]}) ELSE")
            branches.append(st)
        return branches

    # CASE p1 -> e1 [] p2 -> e2 [] OTHER -> e3
    case_arms = _split_case_branches(expr)
    if case_arms is not None:
        branches = []
        for guard, body_expr in case_arms:
            for st in _extract_leaf_assignments(body_expr, variables, var_aliases, operators, visited_ops):
                st.path.insert(0, f"CASE ({guard[:40]})")
                branches.append(st)
        return branches

    # Direct UNCHANGED <<a, b>> or UNCHANGED x or UNCHANGED vars
    st = BranchState(assigned={}, path=[])
    unch_tuple = re.match(r"^UNCHANGED\s*<<\s*([^>]+?)\s*>>$", expr, re.DOTALL)
    if unch_tuple:
        for item in unch_tuple.group(1).split(","):
            tok = item.strip()
            if tok in variables:
                st.record(tok, f"UNCHANGED {tok}")
            elif tok in var_aliases:
                for v in sorted(var_aliases[tok]):
                    st.record(v, f"UNCHANGED {tok}")
        return [st]
    unch_single = re.match(r"^UNCHANGED\s+([A-Za-z_]\w*)$", expr)
    if unch_single:
        tok = unch_single.group(1)
        if tok in variables:
            st.record(tok, f"UNCHANGED {tok}")
        elif tok in var_aliases:
            for v in sorted(var_aliases[tok]):
                st.record(v, f"UNCHANGED {tok}")
        return [st]

    # Direct primed assignment: `var' = ...` or `var' \in ...`
    primed = re.match(r"^([A-Za-z_]\w*)\s*'\s*(?:=|\\in\b)", expr)
    if primed and primed.group(1) in variables:
        var = primed.group(1)
        snippet = expr.splitlines()[0].strip()[:80]
        st.record(var, snippet)
        return [st]

    # Helper operator invocation: `Helper` or `Helper(args...)`
    call = re.match(r"^([A-Za-z_]\w*)(?:\s*\([^)]*\))?$", expr)
    if call:
        callee = call.group(1)
        if callee in operators and callee not in visited_ops:
            return _extract_leaf_assignments(
                operators[callee].body,
                variables,
                var_aliases,
                operators,
                visited_ops | {callee},
            )

    # Fallback: scan any remaining inline primed assignments or UNCHANGED inside complex expressions
    for m in re.finditer(r"\b([A-Za-z_]\w*)\s*'\s*(?:=|\\in\b)", expr):
        if m.group(1) in variables:
            st.record(m.group(1), m.group(0).strip())
    for m in re.finditer(r"\bUNCHANGED\s*<<\s*([^>]+?)\s*>>", expr):
        for item in m.group(1).split(","):
            tok = item.strip()
            if tok in variables:
                st.record(tok, f"UNCHANGED {tok}")
            elif tok in var_aliases:
                for v in sorted(var_aliases[tok]):
                    st.record(v, f"UNCHANGED {tok}")
    for m in re.finditer(r"\bUNCHANGED\s+([A-Za-z_]\w*)", expr):
        tok = m.group(1)
        if tok in variables:
            st.record(tok, f"UNCHANGED {tok}")
        elif tok in var_aliases:
            for v in sorted(var_aliases[tok]):
                st.record(v, f"UNCHANGED {tok}")
    return [st]


def _load_module_closure(spec_path: Path) -> tuple[list[str], dict[str, OperatorDef], dict[str, OperatorDef]]:
    """Load variables and operators from spec_path and any local EXTENDS modules."""
    all_vars: list[str] = []
    all_ops: dict[str, OperatorDef] = {}
    local_ops: dict[str, OperatorDef] = {}
    seen: set[Path] = set()

    def load(path: Path, is_root: bool) -> None:
        resolved = path.resolve()
        if resolved in seen or not resolved.is_file():
            return
        seen.add(resolved)
        cleaned = _extract_module_body(strip_tla_comments(resolved.read_text(errors="replace")))
        for ext in _collect_extends(cleaned):
            ext_path = resolved.parent / f"{ext}.tla"
            if ext_path.is_file():
                load(ext_path, is_root=False)
        for v in _collect_variables(cleaned):
            if v not in all_vars:
                all_vars.append(v)
        ops = _collect_operators(cleaned)
        all_ops.update(ops)
        if is_root:
            local_ops.update(ops)

    load(spec_path, is_root=True)
    return all_vars, all_ops, local_ops


def analyze_spec_vav(spec_file: str, *, debug: bool = False) -> tuple[list[dict[str, Any]], str]:
    """Run pure-Python VAV analysis on a TLA+ spec.

    Returns ``(issues, raw_output)`` matching ``VAVHandler``'s schema.
    """
    spec_path = Path(spec_file).resolve()
    variables_list, all_ops, local_ops = _load_module_closure(spec_path)
    variables = set(variables_list)
    var_aliases = _resolve_var_aliases(all_ops, variables)

    issues: list[dict[str, Any]] = []
    raw_lines: list[str] = []

    if debug:
        raw_lines.append(f"[DEBUG] Variables ({len(variables_list)}): {variables_list}")
        raw_lines.append(f"[DEBUG] Var aliases: { {k: sorted(v) for k, v in var_aliases.items()} }")

    if not variables:
        raw_lines.append("No state variables declared; nothing to validate.")
        return issues, "\n".join(raw_lines)

    for name, op in local_ops.items():
        if name in _IGNORED_OPERATORS:
            continue
        # Only validate operators that look like state transitions (mention `'` or `UNCHANGED`)
        if "'" not in op.body and "UNCHANGED" not in op.body:
            continue
        # Skip pure dispatchers like `Next == Action1 \/ Action2` where every disjunct is a single operator call
        top_disj = _split_top_level(op.body, "\\/")
        if len(top_disj) > 1 and all(
            re.fullmatch(r"(?:\\[EA]\s+[^:]+:\s*)?[A-Za-z_]\w*(?:\s*\([^)]*\))?", part.strip())
            for part in top_disj
        ):
            continue

        branches = _extract_leaf_assignments(op.body, variables, var_aliases, all_ops, frozenset({name}))
        if not branches:
            continue

        seen_duplicates: set[tuple[str, str, str]] = set()
        for branch_idx, branch in enumerate(branches, 1):
            # Check DUPLICATE assignments on this branch
            for var, locs in sorted(branch.assigned.items()):
                if len(locs) > 1:
                    key = (var, locs[0], locs[1])
                    if key in seen_duplicates:
                        continue
                    seen_duplicates.add(key)
                    issues.append(
                        {
                            "type": "DUPLICATE",
                            "function": name,
                            "variable": var,
                            "message": f"Variable '{var}' assigned multiple times in {name}",
                            "first_assignment": locs[0],
                            "second_assignment": locs[1],
                        }
                    )
                    raw_lines.append(
                        f"[DUPLICATE] {name}: Variable '{var}' assigned multiple times\n"
                        f"  First: {locs[0]}\n"
                        f"  Second: {locs[1]}"
                    )

            # Check MISSING assignments on this branch
            missing = [v for v in variables_list if v not in branch.assigned]
            if missing:
                path_str = " -> ".join(branch.path) if branch.path else f"{name} (line {op.line})"
                issue: dict[str, Any] = {
                    "type": "MISSING",
                    "function": name,
                    "branch": branch_idx,
                    "variables": missing,
                    "message": f"Variables {missing} not assigned in {name} branch {branch_idx}",
                    "path": path_str,
                }
                issues.append(issue)
                raw_lines.append(
                    f"[MISSING] {name} branch {branch_idx}: Variables not assigned: [{', '.join(missing)}]\n"
                    f"  Path: {path_str}"
                )

    if not raw_lines:
        raw_lines.append("VAV analysis completed: no issues found.")
    return issues, "\n".join(raw_lines)
