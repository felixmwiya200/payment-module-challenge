---
name: istem-portal-ui-and-pg-verification
description: >-
  Use when adapting the I-STEM Payment Module UI or verifying SQL/accounting changes against
  PostgreSQL 16 CI, Spec v1.0, and institutional CRF/SAIF booking conventions.
---

# I-STEM Portal UI Alignment & PostgreSQL 16 Verification

## 1. Current vs. Outdated Portal Reference Rules
Apply verified Spec v1.0 behavior and avoid reproducing outdated steps from legacy guides (`SOP_For_I-STEM_USER.pdf`, pre-v1.0 screenshots):
- **Use Spec v1.0 GST-Inclusive Totals:** Display `usage_units * rate_per_unit`, `additional_amount`, `discount_amount`, `base_amount`, `CGST`/`SGST`/`IGST`, `TDS`, and `total_payable` (`base_amount + gst_amount`). Never show legacy `"Excluding GST %"` totals.
- **Include Current Billing & Requisition Context:** Surface `User Billing State` (drives `INTRASTATE` vs `INTERSTATE`), `user_gstin`, `Billing For`, `Title of Job/Project`, `Nature of Samples`, `Analysis Type`, and `Number of Samples` in `metadata`.
- **Enforce Institutional Guardrails:** Warn that `user_cat` mismatches trigger rejection, display a mandatory acknowledgement checkbox before checkout, show synthetic host payee bank details plus parcel-envelope instructions for `OFFLINE`, and print Indian `Amount in Words` plus custody sign-offs on HTML receipts.

## 2. Verification Sequence Before Pushing
1. Run `python -m ruff check` across all edited Python files (`0` errors required).
2. Run `pytest -v --color=no --cov=app --cov-report=term-missing` and save output to `docs/evidence/pytest_output.txt`.
3. Run `python scripts/grade_felix_scope.py --output docs/evidence/felix_grade_report.md` (`100.0 / 100.0` target).
4. Run `python scripts/sandbox_demo.py` and verify any edited UI routes on `http://127.0.0.1:8000/ui`.
5. Push only to `origin/feat/team-payment-module` (after checking `git status` excludes real institutional files) and verify the GitHub Actions PostgreSQL 16 run finishes with `conclusion == "success"`.
