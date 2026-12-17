"""Automated 100-point grader scoped strictly to Felix Mwiya's owned I-STEM modules."""

from __future__ import annotations

import argparse
import ast
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]

FELIX_PYTHON_MODULES = (
    "app/core/exceptions.py",
    "app/core/models.py",
    "app/core/orchestrator.py",
    "app/core/resilience.py",
    "app/core/state_machine.py",
    "app/istem_client/client.py",
    "app/istem_client/mapper.py",
    "app/adapters/grant_ledger.py",
)

FELIX_FINANCIAL_MODULES = (
    "app/core/models.py",
    "app/core/orchestrator.py",
    "app/core/state_machine.py",
    "app/istem_client/mapper.py",
    "app/adapters/grant_ledger.py",
)

FELIX_TEST_FILES = (
    "tests/test_state_machine.py",
    "tests/test_istem_client.py",
    "tests/test_security_and_grant.py",
    "tests/test_exceptions_and_tracing.py",
    "tests/test_resilience_circuit_breaker.py",
    "tests/test_architecture_models_and_registry.py",
)

FELIX_DOCS = (
    "docs/architecture.md",
    "docs/institutional_sop.md",
)

_SECRET_PATTERN = re.compile(
    r"((?:rzp_live_|sk_live_|pk_live_|rk_live_|cfsk_ma_prod_)[A-Za-z0-9]{6,}|BEGIN PRIVATE KEY)",
    re.IGNORECASE,
)


@dataclass
class CategoryScore:
    name: str
    earned: float
    maximum: float
    findings: list[str]


def _run_pytest_with_coverage() -> tuple[bool, int, int, dict[str, dict[str, float]]]:
    with tempfile.TemporaryDirectory() as tmpdir:
        cov_json = Path(tmpdir) / "coverage.json"
        cov_data = Path(tmpdir) / ".coverage"
        env_patch = {"COVERAGE_FILE": str(cov_data)}
        import os

        run_env = {**os.environ, **env_patch}
        cmd = [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            *FELIX_TEST_FILES,
            "--cov=app",
            f"--cov-report=json:{cov_json}",
        ]
        proc = subprocess.run(cmd, cwd=ROOT, env=run_env, capture_output=True, text=True)
        passed = 0
        failed = 0
        for token in proc.stdout.split():
            if token.isdigit():
                continue
        m_pass = re.search(r"(\d+)\s+passed", proc.stdout)
        m_fail = re.search(r"(\d+)\s+failed", proc.stdout)
        if m_pass:
            passed = int(m_pass.group(1))
        if m_fail:
            failed = int(m_fail.group(1))

        module_cov: dict[str, dict[str, float]] = {}
        if cov_json.exists():
            raw = json.loads(cov_json.read_text(encoding="utf-8"))
            files = raw.get("files", {})
            for rel_path in FELIX_PYTHON_MODULES:
                norm = rel_path.replace("/", "\\")
                entry = files.get(rel_path) or files.get(norm)
                if entry:
                    summary = entry["summary"]
                    module_cov[rel_path] = {
                        "stmts": float(summary["num_statements"]),
                        "covered": float(summary["covered_lines"]),
                        "percent": float(summary["percent_covered"]),
                    }
        return proc.returncode == 0, passed, failed, module_cov


def _check_ast_financial_float_free() -> tuple[bool, list[str]]:
    violations: list[str] = []
    for rel in FELIX_FINANCIAL_MODULES:
        src = (ROOT / rel).read_text(encoding="utf-8")
        tree = ast.parse(src, filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "float":
                violations.append(f"{rel}:{node.lineno} calls float()")
            elif isinstance(node, ast.Constant) and isinstance(node.value, float):
                violations.append(f"{rel}:{node.lineno} uses float literal {node.value!r}")
    return len(violations) == 0, violations


def _check_orchestrator_no_inline_sql() -> tuple[bool, list[str]]:
    rel = "app/core/orchestrator.py"
    src = (ROOT / rel).read_text(encoding="utf-8")
    tree = ast.parse(src, filename=rel)
    inline_calls: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if isinstance(node.func.value, ast.Name) and node.func.value.id == "conn":
                if node.func.attr in {"execute", "fetch", "fetchrow", "fetchval"}:
                    inline_calls.append(f"{rel}:{node.lineno} calls conn.{node.func.attr}()")
    return len(inline_calls) == 0, inline_calls


def _check_no_secrets_and_compiles() -> tuple[bool, list[str]]:
    issues: list[str] = []
    for rel in (*FELIX_PYTHON_MODULES, "db/schema.sql", *FELIX_DOCS):
        text = (ROOT / rel).read_text(encoding="utf-8")
        m = _SECRET_PATTERN.search(text)
        if m:
            issues.append(f"{rel} matched restricted token pattern: {m.group(1)}")
        if rel.endswith(".py"):
            try:
                ast.parse(text, filename=rel)
            except SyntaxError as exc:
                issues.append(f"{rel} syntax error: {exc}")
    return len(issues) == 0, issues


def _check_schema_constraints() -> tuple[int, int, list[str]]:
    schema = (ROOT / "db/schema.sql").read_text(encoding="utf-8")
    checks = {
        "NUMERIC(12, 2) precision": "NUMERIC(12, 2)" in schema,
        "chk_offline_method_required": "chk_offline_method_required" in schema,
        "chk_maker_checker_distinct": "chk_maker_checker_distinct" in schema,
        "available_balance >= 0": "available_balance >= 0" in schema,
        "audit_logs table": "CREATE TABLE audit_logs" in schema,
    }
    passed = sum(1 for ok in checks.values() if ok)
    notes = [f"{name}: {'PASS' if ok else 'FAIL'}" for name, ok in checks.items()]
    return passed, len(checks), notes


def _check_istem_contract_parity() -> tuple[int, int, list[str]]:
    spec = json.loads((ROOT / "specs/istem_fbr_schema.json").read_text(encoding="utf-8-sig"))
    mapper_src = (ROOT / "app/istem_client/mapper.py").read_text(encoding="utf-8")
    client_src = (ROOT / "app/istem_client/client.py").read_text(encoding="utf-8")
    orch_src = (ROOT / "app/core/orchestrator.py").read_text(encoding="utf-8")
    sm_src = (ROOT / "app/core/state_machine.py").read_text(encoding="utf-8")

    checks = {
        "Token auth header": f'"{spec["auth_header"]}"' in client_src,
        "401 JWT refresh": "resp.status_code == 401" in client_src,
        "save-payment-details endpoint": "/api/payments/save-payment-details" in client_src,
        "callback form-encoded endpoint": "/api/payments/callback" in client_src and "form_data=" in client_src,
        "Timestamp format %Y-%m-%d %H:%M:%S": spec["timestamp_format"] in mapper_src,
        "All fbr_stage enums": all(e in mapper_src for e in spec["enums"]["fbr_stage"]),
        "All stat_pmt enums": all(e in sm_src for e in spec["enums"]["stat_pmt"]),
        "invoice_info & gst_type validation": "check_invoice_info" in mapper_src and "check_gst_type" in mapper_src,
        "Circuit breakers on save & callback": (
            "istem_save_payment" in orch_src and "istem_callback" in orch_src
        ),
        "SSRF URL guard on IStemSandboxClient": "validate_safe_http_url" in client_src,
    }
    passed = sum(1 for ok in checks.values() if ok)
    notes = [f"{name}: {'PASS' if ok else 'FAIL'}" for name, ok in checks.items()]
    return passed, len(checks), notes


def _check_docs_quality() -> tuple[float, list[str]]:
    arch = (ROOT / "docs/architecture.md").read_text(encoding="utf-8")
    sop = (ROOT / "docs/institutional_sop.md").read_text(encoding="utf-8")
    checks = {
        "architecture.md Mermaid diagrams (>=2)": arch.count("```mermaid") >= 2,
        "architecture.md documents idempotency & selective breakers": (
            "Idempotency" in arch and "circuit" in arch.lower()
        ),
        "architecture.md documents Grant Ledger compensation": "GrantLedger" in arch or "grant_ledger" in arch,
        "institutional_sop.md comprehensive (>=35 lines)": len(sop.splitlines()) >= 35,
        "institutional_sop.md documents Maker-Checker & Grant reversal": (
            "chk_maker_checker_distinct" in sop and "Rejection Compensation" in sop
        ),
        "institutional_sop.md documents circuit-breaker & retry escalation": (
            "MAX_ISTEM_SYNC_ATTEMPTS" in sop and "istem_save_payment" in sop
        ),
    }
    passed = sum(1 for ok in checks.values() if ok)
    score = round(15.0 * passed / len(checks), 2)
    notes = [f"{name}: {'PASS' if ok else 'FAIL'}" for name, ok in checks.items()]
    return score, notes


def _git_felix_attribution() -> dict[str, object]:
    proc = subprocess.run(
        ["git", "log", "--author=felix", "--oneline"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    commits = [line for line in proc.stdout.splitlines() if line.strip()]
    line_counts = {
        rel: len((ROOT / rel).read_text(encoding="utf-8").splitlines())
        for rel in (*FELIX_PYTHON_MODULES, "db/schema.sql", *FELIX_DOCS)
    }
    return {
        "felix_commits_count": len(commits),
        "latest_commit": commits[0] if commits else "unknown",
        "owned_files_total_lines": sum(line_counts.values()),
        "owned_file_lines": line_counts,
    }


def evaluate_felix_scope() -> dict[str, object]:
    tests_ok, passed, failed, module_cov = _run_pytest_with_coverage()
    float_free, float_notes = _check_ast_financial_float_free()
    no_inline_sql, sql_notes = _check_orchestrator_no_inline_sql()
    hygiene_ok, hygiene_notes = _check_no_secrets_and_compiles()
    schema_ok_cnt, schema_total, schema_notes = _check_schema_constraints()
    parity_cnt, parity_total, parity_notes = _check_istem_contract_parity()
    docs_score, doc_notes = _check_docs_quality()

    orch_src = (ROOT / "app/core/orchestrator.py").read_text(encoding="utf-8")
    res_src = (ROOT / "app/core/resilience.py").read_text(encoding="utf-8")
    has_idem_check = "different payment parameters" in orch_src
    has_selective_cb = "non_tripping_exceptions" in res_src
    has_dto = "CallbackSyncRequest" in orch_src

    # 1. Functional Completeness & Accuracy (25 pts)
    func_pts = 0.0
    if tests_ok and failed == 0 and passed > 0:
        func_pts += 20.0
    if has_idem_check:
        func_pts += 3.0
    if has_selective_cb:
        func_pts += 2.0
    cat1 = CategoryScore(
        "1. Functional Completeness & Accuracy",
        round(func_pts, 2),
        25.0,
        [
            f"Scoped pytest run: {passed} passed, {failed} failed",
            f"Idempotency parameter-mismatch guard: {'PASS' if has_idem_check else 'FAIL'}",
            f"Selective circuit-breaker tripping: {'PASS' if has_selective_cb else 'FAIL'}",
        ],
    )

    # 2. API Integration Quality & Reliability (20 pts)
    api_pts = round(20.0 * parity_cnt / parity_total, 2)
    cat2 = CategoryScore(
        "2. API Integration Quality & Reliability",
        api_pts,
        20.0,
        parity_notes,
    )

    # 3. Security & Transaction Precision (15 pts)
    sec_pts = 0.0
    if float_free:
        sec_pts += 5.0
    if hygiene_ok:
        sec_pts += 5.0
    sec_pts += round(5.0 * schema_ok_cnt / schema_total, 2)
    cat3 = CategoryScore(
        "3. Security & Transaction Precision",
        round(sec_pts, 2),
        15.0,
        [
            f"AST float-free financial paths: {'PASS' if float_free else ', '.join(float_notes)}",
            f"Zero live-secret / compile errors: {'PASS' if hygiene_ok else ', '.join(hygiene_notes)}",
            *schema_notes,
        ],
    )

    # 4. Maintainability & Clean Boundaries (15 pts)
    maint_pts = 0.0
    if no_inline_sql:
        maint_pts += 10.0
    if has_dto:
        maint_pts += 3.0
    if hygiene_ok:
        maint_pts += 2.0
    cat4 = CategoryScore(
        "4. Maintainability & Clean Boundaries",
        round(maint_pts, 2),
        15.0,
        [
            f"Orchestrator delegated to TransactionRepository: {'PASS' if no_inline_sql else ', '.join(sql_notes)}",
            f"Typed CallbackSyncRequest DTO usage: {'PASS' if has_dto else 'FAIL'}",
        ],
    )

    # 5. Architecture & SOP Documentation (15 pts)
    cat5 = CategoryScore(
        "5. Architecture & SOP Documentation",
        docs_score,
        15.0,
        doc_notes,
    )

    # 6. Automated Coverage on Owned Code (10 pts)
    total_stmts = sum(m["stmts"] for m in module_cov.values())
    total_cov = sum(m["covered"] for m in module_cov.values())
    agg_pct = (100.0 * total_cov / total_stmts) if total_stmts else 0.0
    cov_pts = round(min(10.0, 10.0 * (agg_pct / 90.0)), 2)
    cov_notes = [f"Aggregate owned statement coverage: {agg_pct:.2f}% ({int(total_cov)}/{int(total_stmts)})"]
    for rel in FELIX_PYTHON_MODULES:
        pct = module_cov.get(rel, {}).get("percent", 0.0)
        cov_notes.append(f"{rel}: {pct:.1f}%")
    cat6 = CategoryScore(
        "6. Automated Coverage on Owned Code",
        cov_pts,
        10.0,
        cov_notes,
    )

    categories = [cat1, cat2, cat3, cat4, cat5, cat6]
    total_score = round(sum(c.earned for c in categories), 2)
    max_score = round(sum(c.maximum for c in categories), 2)

    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "total_score": total_score,
        "max_score": max_score,
        "categories": [
            {
                "name": c.name,
                "earned": c.earned,
                "maximum": c.maximum,
                "findings": c.findings,
            }
            for c in categories
        ],
        "module_coverage": module_cov,
        "aggregate_coverage_percent": round(agg_pct, 2),
        "git_attribution": _git_felix_attribution(),
    }


def render_markdown_report(result: dict[str, object]) -> str:
    git_info = result["git_attribution"]
    assert isinstance(git_info, dict)
    lines = [
        "# Felix Scope Assessment Report (I-STEM Payment Integration Module)",
        "",
        f"- **Generated (UTC):** {result['generated_at_utc']}",
        f"- **Overall Score:** **{result['total_score']} / {result['max_score']}**",
        f"- **Aggregate Owned Python Coverage:** **{result['aggregate_coverage_percent']}%**",
        f"- **Author Attribution (`felix`):** {git_info['felix_commits_count']} commits (`{git_info['latest_commit']}`)",
        f"- **Owned Files Total Lines:** {git_info['owned_files_total_lines']} lines across Python, SQL, and documentation",
        "",
        "## Rubric Breakdown",
        "",
        "| Category | Score | Max |",
        "| :--- | :---: | :---: |",
    ]
    for cat in result["categories"]:  # type: ignore[index]
        lines.append(f"| {cat['name']} | {cat['earned']} | {cat['maximum']} |")

    lines.extend(["", "## Detailed Findings", ""])
    for cat in result["categories"]:  # type: ignore[index]
        lines.append(f"### {cat['name']} ({cat['earned']} / {cat['maximum']})")
        for item in cat["findings"]:
            lines.append(f"- {item}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Grade Felix's owned I-STEM module scope.")
    parser.add_argument(
        "--output",
        default="docs/evidence/felix_grade_report.md",
        help="Markdown report path relative to repo root",
    )
    parser.add_argument("--json", action="store_true", help="Print JSON summary to stdout")
    args = parser.parse_args()

    result = evaluate_felix_scope()
    md = render_markdown_report(result)
    out_path = ROOT / args.output
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(md, encoding="utf-8")

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
