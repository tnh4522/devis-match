# Release Acceptance Audit & `v1.0.0` Checklist (S36)

- **Audit date (UTC):** `2026-12-16`
- **Release decision:** **APPROVED FOR `v1.0.0`** — all **17/17 P0** cases and **1/1 P1** case (`Q18`, local Docker `odoo:19` Community sandbox) are `PASSED` on clean commits (`dirty: False`) against PostgreSQL 16.
- **Locked MVP configuration:** `config_b` (`3.0.0`), `AI_MODE=off`, `ERP_MODE=mock`, catalog `v1` (`120` SKUs, `12` aliases, `2` synthetic customers).
- **Mandatory data & scope note:** All data is synthetic. `Q16` measures `n = 20` blind synthetic test rows (`0` wrong drafts, `7/7` eligible drafts, `20/20` exact). `Q18` verifies a local Docker `odoo:19` Community sandbox (`draft` quotations only), not a production tenant.

---

## 1. Acceptance Matrix (`Q01`–`Q18`)

| Case | Priority | Session | Commit | Dirty | Status | Evidence |
|---|---|---|---|---|---|---|
| `Q01` | P0 | S06 | `462c2b1` | `False` | **PASSED** | [evidence/Q01/summary.md](../evidence/Q01/summary.md) |
| `Q02` | P0 | S06 | `462c2b1` | `False` | **PASSED** | [evidence/Q02/summary.md](../evidence/Q02/summary.md) |
| `Q03` | P0 | S12 | `c3d456b` | `False` | **PASSED** | [evidence/Q03/summary.md](../evidence/Q03/summary.md) |
| `Q04` | P0 | S12 | `c3d456b` | `False` | **PASSED** | [evidence/Q04/summary.md](../evidence/Q04/summary.md) |
| `Q05` | P0 | S12 | `c3d456b` | `False` | **PASSED** | [evidence/Q05/summary.md](../evidence/Q05/summary.md) |
| `Q06` | P0 | S12 | `c3d456b` | `False` | **PASSED** | [evidence/Q06/summary.md](../evidence/Q06/summary.md) |
| `Q07` | P0 | S12 | `c3d456b` | `False` | **PASSED** | [evidence/Q07/summary.md](../evidence/Q07/summary.md) |
| `Q08` | P0 | S18 | `34c4de3` | `False` | **PASSED** | [evidence/Q08/summary.md](../evidence/Q08/summary.md) |
| `Q09` | P0 | S18 | `34c4de3` | `False` | **PASSED** | [evidence/Q09/summary.md](../evidence/Q09/summary.md) |
| `Q10` | P0 | S24 | `42436d3` | `False` | **PASSED** | [evidence/Q10/summary.md](../evidence/Q10/summary.md) |
| `Q11` | P0 | S24 | `42436d3` | `False` | **PASSED** | [evidence/Q11/summary.md](../evidence/Q11/summary.md) |
| `Q12` | P0 | S24 | `42436d3` | `False` | **PASSED** | [evidence/Q12/summary.md](../evidence/Q12/summary.md) |
| `Q13` | P0 | S24 | `42436d3` | `False` | **PASSED** | [evidence/Q13/summary.md](../evidence/Q13/summary.md) · [quote_sample.xlsx](../evidence/Q13/quote_sample.xlsx) |
| `Q14` | P0 | S30 | `5668dce` | `False` | **PASSED** | [evidence/Q14/summary.md](../evidence/Q14/summary.md) |
| `Q15` | P0 | S30 | `5668dce` | `False` | **PASSED** | [evidence/Q15/summary.md](../evidence/Q15/summary.md) |
| `Q16` | P0 | S32 | `74a0ae5` | `False` | **PASSED** | [evidence/Q16/summary.md](../evidence/Q16/summary.md) · [test report](../evaluation/reports/locked-config-b-test-report.md) |
| `Q17` | P0 | S34 | `87eadea` | `False` | **PASSED** | [evidence/Q17/summary.md](../evidence/Q17/summary.md) |
| `Q18` | P1 | S31 | `8349c80` | `False` | **PASSED** | [evidence/Q18/summary.md](../evidence/Q18/summary.md) |

---

## 2. Publication & Hygiene Checks

- [x] English `README.md` with business problem, V-17 French example, screenshots, measured results with exact denominators, offline quickstart, optional Odoo 19 sandbox instructions, and limitations.
- [x] Non-secret `.env.example`; `.env` and `.env.odoo` strictly gitignored and absent from fresh `git clone` (`Q17`).
- [x] Sample French Excel quote ([demo/quote-sample-nord.xlsx](../demo/quote-sample-nord.xlsx)), 3 UI screenshots (`demo/01-pack-review.png`, `demo/02-conflict.png`, `demo/03-quote-and-erp.png`), and 90-second demo storyboard ([demo/demo-script-90s.md](../demo/demo-script-90s.md)). *(Screen-recorded video file to be recorded separately using the storyboard.)*
- [x] A/B/C comparison report ([docs/ai-decision.md](ai-decision.md)), locked config ([evaluation/config-locked.json](../evaluation/config-locked.json)), untouched primary blind test JSONL ([evaluation/runs/locked-config-b-test.jsonl](../evaluation/runs/locked-config-b-test.jsonl)), and deviation analysis ([docs/test-evaluation.md](test-evaluation.md)).
- [x] Portfolio case study ([docs/case-study.md](case-study.md)).
- [x] All `17/17` P0 and `1/1` P1 cases documented with JSON + Markdown evidence.
- [x] Backend lint (`ruff`: 0 errors), full test suite (`pytest`: `150 passed` on PostgreSQL 16 + SQLite migration round-trip across 14 tables), frontend `tsc --noEmit && vite build`, and Playwright E2E (`5 passed` against live Docker `db` + `api` + `web`).
- [x] Strictly English repository content (zero Vietnamese characters outside original input plan/tracker and `ground_truth/`; French retained strictly for domain inputs, catalog designations, buyer clarification questions, and customer-facing quote columns).
