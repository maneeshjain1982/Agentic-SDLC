# CHG-2026-0001: Fix authentication timeout

## Business intent

Restore reliable sign-in for users affected by authentication timeouts.

## Implementation plan

1. Bound the user-store lookup in the Authentication Service with a 50 ms timeout.
2. Cache successful token validations for the token lifetime.

## Verification plan

1. tests/test_auth.py::test_valid_token_authenticates still passes.
2. tests/test_auth_latency.py::test_p95_latency_under_budget records P95 < 200 ms (NFR-PERF-001).

## Risks and rollback

Timeout too aggressive could reject valid users; revert the commit to roll back.
