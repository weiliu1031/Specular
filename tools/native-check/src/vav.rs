use std::collections::{BTreeMap, HashMap, HashSet};

use serde_json::{json, Value};
use tlx_front::ast::FileId;
use tlx_sema::builtins::Builtin;
use tlx_sema::hir::{DefId, DefKind, Expr, ExprKind, LocalId, OpRef, VarId};
use tlx_sema::Program;

const IGNORED_OPS: &[&str] = &[
    "Init",
    "Spec",
    "Next",
    "TypeOK",
    "Liveness",
    "Fairness",
    "Termination",
];

const MAX_BRANCHES: usize = 64;

#[derive(Clone, Default)]
struct BranchState {
    assigned: BTreeMap<VarId, Vec<String>>,
    path: Vec<String>,
}

impl BranchState {
    fn record(&mut self, var: VarId, loc: String) {
        self.assigned.entry(var).or_default().push(loc);
    }
}

fn contains_priming(prog: &Program, expr: &Expr, visited: &mut HashSet<DefId>) -> bool {
    match expr.kind.as_ref() {
        ExprKind::Builtin {
            op: Builtin::Prime | Builtin::Unchanged,
            ..
        } => true,
        ExprKind::Builtin { args, .. } => args.iter().any(|a| contains_priming(prog, a, visited)),
        ExprKind::And(xs) | ExprKind::Or(xs) | ExprKind::SetEnum(xs) | ExprKind::Tuple(xs) => {
            xs.iter().any(|x| contains_priming(prog, x, visited))
        }
        ExprKind::If { cond, then, els } => {
            contains_priming(prog, cond, visited)
                || contains_priming(prog, then, visited)
                || contains_priming(prog, els, visited)
        }
        ExprKind::Case { arms, other } => {
            arms.iter()
                .any(|(g, b)| contains_priming(prog, g, visited) || contains_priming(prog, b, visited))
                || other
                    .as_ref()
                    .is_some_and(|o| contains_priming(prog, o, visited))
        }
        ExprKind::Quant { body, .. }
        | ExprKind::QuantUnbounded { body, .. }
        | ExprKind::TemporalQuant { body, .. }
        | ExprKind::Choose { body, .. }
        | ExprKind::Let { body, .. }
        | ExprKind::Lambda { body, .. } => contains_priming(prog, body, visited),
        ExprKind::OpArg(OpRef::Def(d)) => {
            if visited.insert(*d) {
                if let DefKind::Op(ref body) = prog.defs[d.idx()].kind {
                    return contains_priming(prog, body, visited);
                }
            }
            false
        }
        ExprKind::Apply { op, args } => {
            if args.iter().any(|a| contains_priming(prog, a, visited)) {
                return true;
            }
            if let OpRef::Def(d) = op {
                if visited.insert(*d) {
                    if let DefKind::Op(ref body) = prog.defs[d.idx()].kind {
                        if contains_priming(prog, body, visited) {
                            return true;
                        }
                    }
                }
            }
            false
        }
        _ => false,
    }
}

fn is_pure_dispatcher(expr: &Expr) -> bool {
    fn is_call_arm(e: &Expr) -> bool {
        match e.kind.as_ref() {
            ExprKind::Apply { .. } => true,
            ExprKind::Quant { body, .. } | ExprKind::QuantUnbounded { body, .. } => is_call_arm(body),
            _ => false,
        }
    }
    match expr.kind.as_ref() {
        ExprKind::Or(arms) if arms.len() > 1 => arms.iter().all(is_call_arm),
        _ => false,
    }
}

fn collect_unchanged_vars(
    prog: &Program,
    expr: &Expr,
    out: &mut Vec<VarId>,
    visited: &mut HashSet<DefId>,
) {
    match expr.kind.as_ref() {
        ExprKind::Var(v) => out.push(*v),
        ExprKind::Tuple(items) => {
            for item in items {
                collect_unchanged_vars(prog, item, out, visited);
            }
        }
        ExprKind::Apply {
            op: OpRef::Def(d),
            args,
        } if args.is_empty() => {
            if visited.insert(*d) {
                if let DefKind::Op(ref body) = prog.defs[d.idx()].kind {
                    collect_unchanged_vars(prog, body, out, visited);
                }
            }
        }
        _ => {}
    }
}

fn analyze_expr(
    prog: &Program,
    expr: &Expr,
    param_env: &HashMap<LocalId, Expr>,
    visited: &mut HashSet<DefId>,
) -> Vec<BranchState> {
    match expr.kind.as_ref() {
        ExprKind::Or(arms) => {
            let mut out = Vec::new();
            for (idx, arm) in arms.iter().enumerate() {
                for mut st in analyze_expr(prog, arm, param_env, visited) {
                    st.path.insert(0, format!("disj#{} (line {})", idx + 1, arm.span.line));
                    out.push(st);
                    if out.len() >= MAX_BRANCHES {
                        return out;
                    }
                }
            }
            if out.is_empty() {
                vec![BranchState::default()]
            } else {
                out
            }
        }
        ExprKind::And(parts) => {
            let mut states = vec![BranchState::default()];
            for part in parts {
                let part_states = analyze_expr(prog, part, param_env, visited);
                let mut combined = Vec::new();
                'outer: for base in &states {
                    for ps in &part_states {
                        let mut merged = base.clone();
                        for (v, locs) in &ps.assigned {
                            for loc in locs {
                                merged.record(*v, loc.clone());
                            }
                        }
                        merged.path.extend(ps.path.iter().cloned());
                        combined.push(merged);
                        if combined.len() >= MAX_BRANCHES {
                            break 'outer;
                        }
                    }
                }
                states = combined;
            }
            states
        }
        ExprKind::If { then, els, .. } => {
            let mut out = Vec::new();
            for mut st in analyze_expr(prog, then, param_env, visited) {
                st.path.insert(0, format!("IF THEN (line {})", then.span.line));
                out.push(st);
            }
            for mut st in analyze_expr(prog, els, param_env, visited) {
                st.path.insert(0, format!("IF ELSE (line {})", els.span.line));
                out.push(st);
            }
            out
        }
        ExprKind::Case { arms, other } => {
            let mut out = Vec::new();
            for (idx, (_guard, body)) in arms.iter().enumerate() {
                for mut st in analyze_expr(prog, body, param_env, visited) {
                    st.path.insert(0, format!("CASE arm#{} (line {})", idx + 1, body.span.line));
                    out.push(st);
                    if out.len() >= MAX_BRANCHES {
                        return out;
                    }
                }
            }
            if let Some(other_expr) = other {
                for mut st in analyze_expr(prog, other_expr, param_env, visited) {
                    st.path
                        .insert(0, format!("CASE OTHER (line {})", other_expr.span.line));
                    out.push(st);
                }
            }
            if out.is_empty() {
                vec![BranchState::default()]
            } else {
                out
            }
        }
        ExprKind::Quant { body, .. }
        | ExprKind::QuantUnbounded { body, .. }
        | ExprKind::Let { body, .. } => analyze_expr(prog, body, param_env, visited),
        ExprKind::Builtin {
            op: Builtin::Unchanged,
            args,
        } => {
            let mut st = BranchState::default();
            if let Some(arg) = args.first() {
                let mut vars = Vec::new();
                collect_unchanged_vars(prog, arg, &mut vars, &mut HashSet::new());
                for v in vars {
                    let vname = &prog.vars[v.idx()].name;
                    st.record(v, format!("UNCHANGED {vname} (line {})", expr.span.line));
                }
            }
            vec![st]
        }
        ExprKind::Builtin {
            op: Builtin::Eq | Builtin::In,
            args,
        } if args.len() == 2 => {
            let mut st = BranchState::default();
            if let ExprKind::Builtin {
                op: Builtin::Prime,
                args: prime_args,
            } = args[0].kind.as_ref()
            {
                if let Some(first) = prime_args.first() {
                    if let ExprKind::Var(v) = first.kind.as_ref() {
                        let vname = &prog.vars[v.idx()].name;
                        st.record(*v, format!("{vname}' assignment (line {})", expr.span.line));
                        return vec![st];
                    }
                }
            }
            vec![st]
        }
        ExprKind::Apply { op, args } => match op {
            OpRef::Def(callee) => {
                if !visited.insert(*callee) {
                    return vec![BranchState::default()];
                }
                let def = &prog.defs[callee.idx()];
                let mut next_env = param_env.clone();
                for (param, arg) in def.params.iter().zip(args.iter()) {
                    next_env.insert(*param, arg.clone());
                }
                let res = match &def.kind {
                    DefKind::Op(body) => analyze_expr(prog, body, &next_env, visited),
                    _ => vec![BranchState::default()],
                };
                visited.remove(callee);
                res
            }
            OpRef::Param(local_id) => {
                if let Some(bound_arg) = param_env.get(local_id).cloned() {
                    match bound_arg.kind.as_ref() {
                        ExprKind::OpArg(OpRef::Def(callee)) => {
                            let synthetic = Expr::new(
                                ExprKind::Apply {
                                    op: OpRef::Def(*callee),
                                    args: args.clone(),
                                },
                                expr.span,
                            );
                            analyze_expr(prog, &synthetic, param_env, visited)
                        }
                        ExprKind::Lambda { params, body } => {
                            let mut next_env = param_env.clone();
                            for (p, a) in params.iter().zip(args.iter()) {
                                next_env.insert(*p, a.clone());
                            }
                            analyze_expr(prog, body, &next_env, visited)
                        }
                        _ => analyze_expr(prog, &bound_arg, param_env, visited),
                    }
                } else {
                    vec![BranchState::default()]
                }
            }
            _ => vec![BranchState::default()],
        },
        _ => vec![BranchState::default()],
    }
}

pub fn run_vav(prog: &mut Program) -> (Vec<Value>, String) {
    prog.resolve_all_root();

    let mut issues: Vec<Value> = Vec::new();
    let mut raw_lines: Vec<String> = Vec::new();

    if prog.vars.is_empty() {
        return (issues, "No state variables declared; nothing to validate.".to_string());
    }

    let root_file = FileId(0);
    let def_count = prog.defs.len();
    for idx in 0..def_count {
        let def_id = DefId(idx as u32);
        let def = &prog.defs[idx];
        if def.span.file != root_file || def.builtin.is_some() || prog.def_is_let(def_id) {
            continue;
        }
        let name = def.name.to_string();
        if IGNORED_OPS.contains(&name.as_str()) {
            continue;
        }
        let body = match &def.kind {
            DefKind::Op(e) => e.clone(),
            _ => continue,
        };
        if !contains_priming(prog, &body, &mut HashSet::from([def_id])) {
            continue;
        }
        if is_pure_dispatcher(&body) {
            continue;
        }

        let mut visited = HashSet::from([def_id]);
        let branches = analyze_expr(prog, &body, &HashMap::new(), &mut visited);

        let mut seen_dups: HashSet<(VarId, String, String)> = HashSet::new();
        for (b_idx, branch) in branches.iter().enumerate() {
            let branch_num = b_idx + 1;
            for (var, locs) in &branch.assigned {
                if locs.len() > 1 {
                    let key = (*var, locs[0].clone(), locs[1].clone());
                    if seen_dups.insert(key) {
                        let vname = prog.vars[var.idx()].name.to_string();
                        issues.push(json!({
                            "type": "DUPLICATE",
                            "function": name,
                            "variable": vname,
                            "message": format!("Variable '{}' assigned multiple times in {}", vname, name),
                            "first_assignment": locs[0],
                            "second_assignment": locs[1],
                        }));
                        raw_lines.push(format!(
                            "[DUPLICATE] {}: Variable '{}' assigned multiple times\n  First: {}\n  Second: {}",
                            name, vname, locs[0], locs[1]
                        ));
                    }
                }
            }

            let missing: Vec<String> = prog
                .vars
                .iter()
                .enumerate()
                .filter(|(i, _)| !branch.assigned.contains_key(&VarId(*i as u32)))
                .map(|(_, v)| v.name.to_string())
                .collect();

            if !missing.is_empty() {
                let path_str = if branch.path.is_empty() {
                    format!("{} (line {})", name, def.span.line)
                } else {
                    branch.path.join(" -> ")
                };
                issues.push(json!({
                    "type": "MISSING",
                    "function": name,
                    "branch": branch_num,
                    "variables": missing,
                    "message": format!("Variables {:?} not assigned in {} branch {}", missing, name, branch_num),
                    "path": path_str,
                }));
                raw_lines.push(format!(
                    "[MISSING] {} branch {}: Variables not assigned: [{}]\n  Path: {}",
                    name,
                    branch_num,
                    missing.join(", "),
                    path_str
                ));
            }
        }
    }

    if raw_lines.is_empty() {
        raw_lines.push("VAV analysis completed: no issues found.".to_string());
    }
    (issues, raw_lines.join("\n"))
}
