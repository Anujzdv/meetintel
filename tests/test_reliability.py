import httpx
import pytest

from meetintel.providers import CircuitBreaker
from meetintel.worker import permanent_error, retry_delay


def status_error(status, headers=None):
    request = httpx.Request("POST", "https://example.org")
    response = httpx.Response(status, request=request, headers=headers)
    return httpx.HTTPStatusError("provider error", request=request, response=response)


def test_circuit_opens_and_recovers_with_one_probe():
    clock = [0.0]
    breaker = CircuitBreaker(threshold=2, cooldown=30, clock=lambda: clock[0])

    def fail():
        raise status_error(503)

    for _ in range(2):
        with pytest.raises(httpx.HTTPStatusError):
            breaker.call(fail)
    with pytest.raises(RuntimeError, match="circuit"):
        breaker.call(lambda: "unexpected")
    clock[0] = 31
    assert breaker.call(lambda: "recovered") == "recovered"
    assert breaker.call(lambda: "closed") == "closed"


def test_invalid_credentials_do_not_trip_circuit():
    breaker = CircuitBreaker(threshold=1)
    with pytest.raises(httpx.HTTPStatusError):
        breaker.call(lambda: (_ for _ in ()).throw(status_error(401)))
    assert breaker.call(lambda: "ok") == "ok"
    assert permanent_error(status_error(401))
    assert not permanent_error(status_error(429))


def test_retry_after_is_bounded():
    assert retry_delay(status_error(429, {"Retry-After": "120"}), 1) == 120
    assert retry_delay(status_error(429, {"Retry-After": "99999"}), 1) == 300
    assert 2 <= retry_delay(status_error(429, {"Retry-After": "invalid"}), 1) <= 4


def test_metrics_do_not_accept_workspace_credentials(env):
    _, headers, _ = env.register("owner")
    assert env.client.get("/metrics", headers=headers).status_code == 401
    operator = {"Authorization": "Bearer " + env.settings.metrics_token}
    metrics = env.client.get("/metrics", headers=operator).text
    assert "meetintel_jobs" in metrics
    assert "meetintel_verification_failures_total" in metrics
