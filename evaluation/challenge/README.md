# Private 12-Line Challenge Set (S13)

This dataset contains 12 synthetic requests (`CH-001`..`CH-012`), 3 per category across 4 groups, **labeled prior to running any experiment** and kept strictly separate from both `dev` (`DM-001`..`DM-040`) and `test` (`DM-041`..`DM-060`).

- **Purpose:** Surface extraction errors, build regression tests, evaluate RapidFuzz ranking, and test AI grounding verification plus prompt-injection defenses.
- **Not used for model selection:** A/B/C selection still uses only the 40-line `dev` split per Section 6.2 of the implementation plan.

## Minimal Pairs (Differing by Exactly One Factor)
- `CH-001` vs `CH-003`: typo `cylindriqe` -> `CLARIFY` vs properly spelled reordered phrase `tête six pans creux cylindrique` -> `DRAFT` (when verified via AI).
- `CH-004` vs `CH-005`: length `20 mm` (`DRAFT`) vs `21 mm` (`NO_MATCH`).
- `CH-004` vs `CH-007`: quantity `200` (`DRAFT`, 2 boxes) vs `201` (`PACK_REVIEW`, 3 boxes, +99 pcs).
- `CH-010` vs `CH-011`: symmetric customer/grade conflict (`Nord` `V-17` + `A4` vs `Sud` `V-17` + `A2`, both `CONFLICT`).
