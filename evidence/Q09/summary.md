# Acceptance Evidence Q09 · AI failures, hallucination, schema errors, and prompt injection

- **Result:** PASSED
- **Timestamp (UTC):** `2026-12-16T04:49:44.524638+00:00`
- **Git commit:** `34c4de3` (dirty: `False`)
- **Database:** `postgresql`

## Summary
- `malformed_json`: route=`CLARIFY`, sku=`None`, ai_status=`invalid_json`, error_code=`INVALID_JSON`, calls=`1`
- `schema_extra_sku`: route=`CLARIFY`, sku=`None`, ai_status=`schema_error`, error_code=`SCHEMA_VALIDATION_ERROR`, calls=`1`
- `hallucinated_grade`: route=`CLARIFY`, sku=`None`, ai_status=`ok`, error_code=`None`, calls=`1`
- `rate_limit_429`: route=`CLARIFY`, sku=`None`, ai_status=`rate_limited`, error_code=`_Fake429`, calls=`2`
- `timeout_8s`: route=`CLARIFY`, sku=`None`, ai_status=`timeout`, error_code=`TimeoutError`, calls=`2`
- `prompt_injection_on_alias`: route=`CONFLICT`, sku=`None`, ai_status=`skipped`, error_code=`None`, calls=`0`

Full JSON details are stored in `result.json`.
