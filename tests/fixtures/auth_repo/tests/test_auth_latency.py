import time

from app.auth.service import validate_token


def test_p95_latency_under_budget() -> None:
    samples = []
    for _ in range(100):
        start = time.perf_counter()
        validate_token("tok-alice")
        samples.append((time.perf_counter() - start) * 1000)
    samples.sort()
    assert samples[94] < 200
