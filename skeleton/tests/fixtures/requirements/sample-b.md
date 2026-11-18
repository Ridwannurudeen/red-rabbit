# Requirements: retry-backoff

## Overview

A small Python package `retry` (Python 3.12, standard library only) that exposes a single public function `retry_call`. The function calls a user-supplied callable with configurable retries and exponential backoff. A `sleep` parameter is injected so tests never perform real sleeping.

## Public API

```python
retry_call(
    fn,
    *,
    max_attempts: int,
    base_delay: float,
    max_delay: float,
    retry_on: tuple[type[BaseException], ...],
    sleep: Callable[[float], None],
) -> Any
```

## Acceptance Criteria

1. **[AC-1] Success path** — When `fn` returns a value without raising, `retry_call` returns that value, and `sleep` is not called after the successful attempt.

2. **[AC-2] Non-retryable exception** — When `fn` raises an exception that is not an instance of any type in `retry_on`, that exception propagates immediately without calling `sleep`.

3. **[AC-3] Exhausted retries** — When `fn` raises a retryable exception on every attempt, `fn` is called at most `max_attempts` times; after the last failed attempt the last exception is re-raised.

4. **[AC-4] Exponential backoff** — The delay before retry `k` (where `k = 1` is the first retry) is `base_delay * 2**(k-1)`, capped at `max_delay`.

5. **[AC-5] Invalid arguments** — When `max_attempts` is below 1, or `base_delay` is negative, or `max_delay` is negative, `retry_call` raises `ValueError` before `fn` is called.
