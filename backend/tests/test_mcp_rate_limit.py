from app.mcp.auth import SlidingWindowRateLimiter


def test_rate_limiter_blocks_over_limit_and_recovers_after_window():
    now = [1000.0]
    limiter = SlidingWindowRateLimiter(3, window_seconds=60, clock=lambda: now[0])
    assert limiter.allow(4)
    assert limiter.allow(4)
    assert limiter.allow(4)
    assert not limiter.allow(4)

    # Other users have independent budgets.
    assert limiter.allow(5)

    now[0] += 59.9
    assert not limiter.allow(4)
    now[0] += 0.1
    assert limiter.allow(4)


def test_rate_limiter_rejects_non_positive_limit():
    try:
        SlidingWindowRateLimiter(0)
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError")
