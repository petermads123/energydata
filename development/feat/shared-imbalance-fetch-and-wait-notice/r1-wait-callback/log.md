# Round 1: Wait callback

An optional on_wait callback on the clients, called with the seconds and kind before each retry sleep.

## 1. Conceptualize

### Goal

Let a caller see every retry wait: an optional, keyword-only `on_wait(seconds: float, holdoff: bool) -> None`
callback on the two retry wrappers and on the four clients (`ApiClient`, `EnergiDataServiceClient`,
`MinStroemClient`, `EloverblikClient`), called just before each retry sleep with the delay and whether the
server asked for it (`holdoff=True`: `holdoff_reader` or `Retry-After`) or it is the client's own backoff
(`holdoff=False`). Silent and unchanged when left out.

### In scope

- `utils/retry.py`: `request_with_retry` and `async_request_with_retry` gain a keyword-only
  `on_wait: Callable[[float, bool], None] | None = None`, called once just before each `sleep(delay)`;
  the private `_retry_delay` (or a helper beside it) also yields the kind, so the wrappers know whether
  the delay came from `_holdoff` or `backoff_delay`. An exception the callback raises is swallowed
  and the sleep and retry go ahead as if it had returned. `sleep` stays keyword-only with its default
  (`time.sleep` / `asyncio.sleep`); its position and default are untouched.
- `utils/api_client.py`: `ApiClient.__init__` gains keyword-only `on_wait=None`, stored and forwarded
  by `request_response` to `async_request_with_retry` (never `sleep=`). Docstring: runs on the client's
  loop thread, must not block, may be called for several requests at once when `max_concurrency > 1`,
  must not close the client, exceptions are swallowed.
- `EnergiDataServiceClient.__init__`, `MinStroemClient.__init__`, `EloverblikClient.__init__`: the same
  keyword-only `on_wait=None`, passed through to `ApiClient`.
- A `WaitFn` (or similar) type alias for the callback is allowed if the plan wants one.
- Tests in `tests/test_retry.py`, `tests/test_api_client.py`, and the three client test files; the
  `main()` showcases of `retry` and `api_client` may show the callback (offline, MockTransport).

### Out of scope

- Round 2: `get_imbalance_market_prices`, the `_markets.py` fetch/shape split, `balancing.py`,
  the `energidataservice/__init__.py` re-export, `tests/test_balancing.py`.
- Any change to `RetryPolicy` values or fields, `max_concurrency`, the retry budget, or which errors
  are retried; no callback on `RetryPolicy`.
- Printing anything from the package (the callback is the only output); filtering to hold-offs
  is the consumer's.
- Documents (`STRUCTURE.md`, `.claude/rules/structure-*.md`, `README.md`, `DEVLOG.md`, version):
  `/finish`. This round records its additions in its "Changes" section.

### Acceptance criteria

- AC1. `request_with_retry(..., on_wait=cb)` against a transport answering 503 with
  `Retry-After: 7` then 200 calls `cb(7.0, True)` exactly once, before the sleep (order checked
  against an injected `sleep`), and returns the 200 response.
- AC2. The same with 503 (no `Retry-After`) then 200, or a transport error then 200, calls
  `cb(d, False)` once, where `d` is the value passed to `sleep`; a `holdoff_reader` returning a
  value gives `holdoff=True` with that value.
- AC3. `async_request_with_retry` behaves as AC1 and AC2 (same calls, same kinds, same seconds as
  its awaited `sleep`).
- AC4. Two failures then success give exactly two calls, in order, each with the seconds `sleep`
  receives; a first-try success, a non-retried 4xx and `RetriesExhaustedError` after the last
  attempt make no call for a wait that does not happen (one call per actual sleep, none extra).
- AC5. `HoldoffTooLongError` is raised as today and `on_wait` is not called for the refused wait.
- AC6. A callback that raises (e.g. `RuntimeError`) does not change the outcome: the request still
  sleeps, retries and returns the same response (sync and async, and through a client).
- AC7. `ApiClient(base_url, policy=FAST, on_wait=cb, transport=...)`: a request answered 503 then
  200 calls `cb` once with `holdoff=False`; with `Retry-After` it calls it with `holdoff=True`;
  `ApiClient` never passes `sleep=` to `async_request_with_retry`.
- AC8. `EnergiDataServiceClient`, `MinStroemClient` and `EloverblikClient` each accept
  `on_wait=` (keyword-only, default `None`) and their requests reach the callback on a retried
  response.
- AC9. Without `on_wait`, every existing test in `tests/test_retry.py`, `tests/test_api_client.py`
  and the three client test files passes unchanged; `EnergiDataServiceClient(policy=..., max_concurrency=1)`
  constructs and works; positional use of `on_wait` is a `TypeError`.
- AC10. `inspect.signature(async_request_with_retry).parameters["sleep"]` is keyword-only with
  default `asyncio.sleep`, `async_request_with_retry.__kwdefaults__["sleep"]` exists and patching it
  still controls the sleep of a client request; `on_wait` defaults to `None` in `__kwdefaults__`.
- AC11. `ruff check .`, `ruff format --check .` and `mypy` pass.

### Risks

- `_retry_delay` returns a bare float; adding the kind must not change any delay value or the
  `HoldoffTooLongError` path. Prefer a private helper returning `(delay, holdoff)` and keep the
  existing callers' behaviour identical.
- Swallowing must not hide `BaseException` such as `KeyboardInterrupt`/`CancelledError`: catch
  `Exception` only. Do not let a callback error escape into `gather_ordered` (it would cancel sibling
  windows).
- The callback runs on the `api-client-loop` thread; tests through a client must collect calls in a
  thread-safe way (a list append is fine) and read them after the call returns.
- Downstream patches `async_request_with_retry.__kwdefaults__["sleep"]`: adding `on_wait` to the
  keyword-only parameters is fine, but do not rename, reorder into positional, or wrap the function
  (a decorator would hide `__kwdefaults__`).
- `EloverblikClient` substitutes `DEFAULT_POLICY` for `None`; `on_wait` is separate from the policy,
  so it must still be forwarded there.

## 2. Plan

### Modules

| File | Change |
|---|---|
| `src/energydata/utils/retry.py` | New public type alias `WaitFn`; private `_retry_wait` returning `(delay, holdoff)`; `_retry_delay` kept as a thin wrapper over it (same values, same raises); private `_notify_wait` that calls the callback and swallows `Exception`; both wrappers gain keyword-only `on_wait`, called just before the sleep; `main()` shows the callback. |
| `src/energydata/utils/__init__.py` | Re-export `WaitFn` beside `HoldoffFn`. |
| `src/energydata/utils/api_client.py` | `ApiClient.__init__` gains keyword-only `on_wait`, stored as `self._on_wait`; `request_response` forwards `on_wait=self._on_wait` (never `sleep=`); `main()` shows the callback offline. |
| `src/energydata/energidataservice/client.py` | `EnergiDataServiceClient.__init__` gains keyword-only `on_wait`, passed to `super().__init__`. |
| `src/energydata/minstroem/client.py` | `MinStroemClient.__init__` likewise. |
| `src/energydata/eloverblik/client.py` | `EloverblikClient.__init__` likewise (separate from the `DEFAULT_POLICY` substitution). |
| `tests/test_retry.py`, `tests/test_api_client.py`, `tests/test_energidataservice_client.py`, `tests/test_minstroem_client.py`, `tests/test_eloverblik_client.py` | New tests only; no existing test is edited. |

### Signatures (binding)

```python
# utils/retry.py
type WaitFn = Callable[[float, bool], None]
"""Called with (seconds, holdoff) just before a retry wait; holdoff=True when the
server asked for the wait (holdoff_reader or Retry-After), False for the client's
own backoff."""

def request_with_retry(
    method: str,
    url: str,
    *,
    client: httpx.Client | None = None,
    policy: RetryPolicy | None = None,
    params: Mapping[str, str | int | float] | None = None,
    headers: Mapping[str, str] | None = None,
    content: bytes | None = None,
    json: object = None,
    timeout: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
    on_wait: WaitFn | None = None,
) -> httpx.Response
# Raises: RetriesExhaustedError, HoldoffTooLongError, httpx.HTTPStatusError (unchanged).
# on_wait: called once per wait, before sleep(delay), with (delay, holdoff); an
# Exception it raises is swallowed (BaseException is not).

async def async_request_with_retry(
    method: str,
    url: str,
    *,
    client: httpx.AsyncClient | None = None,
    policy: RetryPolicy | None = None,
    params: Mapping[str, str | int | float] | None = None,
    headers: Mapping[str, str] | None = None,
    content: bytes | None = None,
    json: object = None,
    timeout: float | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    on_wait: WaitFn | None = None,
) -> httpx.Response
# Same raises; on_wait called synchronously (not awaited) before `await sleep(delay)`.
# `sleep` stays keyword-only with default asyncio.sleep; no decorator on the function.

# private
def _retry_wait(attempt: int, policy: RetryPolicy, response: httpx.Response | None,
                exception: Exception | None) -> tuple[float, bool]
    # body of today's _retry_delay; returns (holdoff, True) on the holdoff branch,
    # (backoff_delay(attempt, policy), False) otherwise; raises exactly as today.
def _retry_delay(...same params...) -> float   # return _retry_wait(...)[0]; kept, unused by the wrappers
def _notify_wait(on_wait: WaitFn | None, delay: float, holdoff: bool) -> None
    # no-op for None; try: on_wait(delay, holdoff) except Exception: pass (with a reason comment)

# utils/api_client.py
class ApiClient:
    def __init__(
        self,
        base_url: str,
        *,
        policy: RetryPolicy | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        max_concurrency: int = 4,
        headers: Mapping[str, str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        on_wait: WaitFn | None = None,
    ) -> None
    # Raises: ValueError as today. Docstring for on_wait: called with (seconds, holdoff)
    # before every retry wait of every request; runs on the client's loop thread, so it
    # must not block and must not call run() or close(); may be called for several
    # requests at once when max_concurrency > 1, with nothing identifying the request;
    # an Exception it raises is ignored.

# energidataservice/client.py
EnergiDataServiceClient.__init__(self, *, policy: RetryPolicy | None = None,
    timeout: float = DEFAULT_TIMEOUT, max_concurrency: int = 4,
    max_span: timedelta = timedelta(days=31),
    transport: httpx.AsyncBaseTransport | None = None,
    on_wait: WaitFn | None = None) -> None          # Raises unchanged
# minstroem/client.py
MinStroemClient.__init__(self, api_key: str | None = None, *, policy: RetryPolicy | None = None,
    timeout: float = DEFAULT_TIMEOUT, max_concurrency: int = 2,
    transport: httpx.AsyncBaseTransport | None = None,
    on_wait: WaitFn | None = None) -> None          # Raises unchanged
# eloverblik/client.py
EloverblikClient.__init__(self, refresh_token: str | None = None, *, policy: RetryPolicy | None = None,
    timeout: float = DEFAULT_TIMEOUT, max_concurrency: int = 2,
    transport: httpx.AsyncBaseTransport | None = None,
    on_wait: WaitFn | None = None) -> None          # Raises unchanged
```

`on_wait` is always the last parameter and keyword-only, so no existing positional or keyword call changes
meaning. Each subclass docstring gains one `on_wait` line pointing at `ApiClient`.

### Implementation guide

1. `retry.py`: add `WaitFn` after `HoldoffFn`. Rename the body of `_retry_delay` into `_retry_wait`
   returning `(delay, holdoff)`; redefine `_retry_delay` as `return _retry_wait(...)[0]`. Check: existing
   `tests/test_retry.py` passes.
2. `retry.py`: add `_notify_wait`. Catch `Exception` only; the `except` body needs a comment and a
   `pass`/`return` acceptable to Ruff (if Ruff flags `S110`/`BLE001`, use the specific `noqa` with a reason,
   e.g. `# noqa: BLE001 - a notice must never fail a request`). Check: `ruff check`.
3. `request_with_retry`: add `on_wait` last; replace both `_retry_delay` calls with
   `delay, holdoff = _retry_wait(...)`; before `sleep(delay)` call `_notify_wait(on_wait, delay, holdoff)`.
   Docstring `Args:` gains `on_wait`. Same for `async_request_with_retry` (call before `await sleep(delay)`).
   Check: `inspect.signature(...).parameters["sleep"]` still keyword-only with its default.
4. `retry.main()`: add a short case with a list-appending callback (`waits = []`,
   `on_wait=lambda s, h: waits.append((s, h))` bound to a named function per the showcase form), printing
   `waits` for the Retry-After case (holdoff True) and for a 503 without the header (holdoff False).
5. `utils/__init__.py`: import and re-export `WaitFn` (and in `__all__` if present).
6. `api_client.py`: import `WaitFn`; add `on_wait`, store `self._on_wait`, pass `on_wait=self._on_wait`
   in `request_response`. Docstring as above. `main()`: one extra case, a transport answering 503 with
   `Retry-After: 0` once then 200, with a client built with `on_wait=` a named function appending to a list;
   print the recorded waits.
7. The three subclasses: add `on_wait` to the signature, the docstring and the `super().__init__` call.
8. Run `ruff check .`, `ruff format --check .`, `mypy`, then `pytest tests/test_retry.py
   tests/test_api_client.py tests/test_energidataservice_client.py tests/test_minstroem_client.py
   tests/test_eloverblik_client.py`; run `python -m energydata.utils.retry` and
   `python -m energydata.utils.api_client`.

### Test intents

Through clients, use `Retry-After: 0` (or `FAST`/`INSTANT` policies) so nothing sleeps for real; record
calls in a list (append is thread-safe) and read it after `run` returns.

`request_with_retry` (tests/test_retry.py)
- T1 (AC1): 503 `Retry-After: 7` then 200; one event log shared by `on_wait` and `sleep` shows
  `[("wait", 7.0, True), ("sleep", 7.0)]`; returns the 200.
- T2 (AC2): 503 without header then 200 -> one call `(d, False)` with `d` equal to the slept value; a
  `ConnectTimeout`/`ConnectError` then 200 -> same with `False`; a `holdoff_reader` returning 2.5 ->
  `(2.5, True)`; a reader returning `None` with `Retry-After: 3` -> `(3.0, True)`; `Retry-After` that is a
  past HTTP date -> `(0.0, True)`.
- T3 (AC4): two failures (one hold-off, one backoff) then 200 -> two calls in order, values equal to the two
  sleeps; parametrise first-try 200, a 404 (raises `HTTPStatusError`), and `max_attempts=1`/exhaustion
  (`max_attempts=3`, three 503s -> exactly two calls, as many as sleeps) -> no call beyond the sleeps.
- T4 (AC5): `Retry-After: 1000` over `max_holdoff=300` -> `HoldoffTooLongError`, no call, no sleep; and
  after one accepted wait, a refused second one -> exactly one call.
- T5 (AC6): callback raising `RuntimeError` (also `ValueError`) -> same response and same sleeps as
  without the callback; a callback raising `KeyboardInterrupt` propagates (only `Exception` swallowed).
- T6 (AC9): `on_wait=None` explicit equals omitted; `request_with_retry` without it keeps every existing
  test green (no edit to them).

`async_request_with_retry` (tests/test_retry.py)
- T7 (AC3): the T1, T2, T3, T4, T5 cases parametrised over the async wrapper with an async `sleep` that logs;
  sync/async parity: the same scripted transport gives the same `(seconds, holdoff)` lists.
- T8 (AC10): `inspect.signature` — `sleep` and `on_wait` are `KEYWORD_ONLY`, defaults `asyncio.sleep` and
  `None`; `__kwdefaults__["sleep"] is asyncio.sleep` and `__kwdefaults__["on_wait"] is None`; the same for
  `request_with_retry` with `time.sleep`; the function is not wrapped (`not hasattr(..., "__wrapped__")`).

`ApiClient` (tests/test_api_client.py)
- T9 (AC7): `on_wait=cb`, 503 then 200 with `FAST` -> one call `(0.0, False)` and the parsed 200; 503 with
  `Retry-After: 0` -> `(0.0, True)`; no call for a first-try 200 or a 400.
- T10 (AC7, AC10): spy on `async_request_with_retry` as imported in `api_client` (monkeypatch the name) to
  show the call carries `on_wait` and no `sleep` key; with `monkeypatch.setitem(async_request_with_retry.__kwdefaults__, "sleep", fake)`
  a client request with `Retry-After: 5` records `fake(5.0)` and `cb(5.0, True)` without sleeping.
- T11 (AC6): a raising callback through the client: the request returns the 200, the client stays open and
  usable for a second request; with `max_concurrency=2` and two concurrent `request`s via `run`, each
  retried once, a raising callback fails neither and the other still returns (no sibling cancellation).
- T12 (AC9): `ApiClient("u", None)`-style positional `on_wait` is a `TypeError`
  (`ApiClient("https://x", FAST)` raises); omitted equals `None`.

Subclasses (each client's test file)
- T13 (AC8, AC9): `EnergiDataServiceClient(policy=FAST, max_concurrency=1, on_wait=cb, transport=...)`
  with a 503-then-200 answer through `get_dataset`/`fetch_dataset` -> one callback call; 
  `EnergiDataServiceClient(policy=..., max_concurrency=1)` still constructs and works; `on_wait`
  keyword-only and defaulting to `None` (`inspect.signature`).
- T14 (AC8): `MinStroemClient("k", policy=..., on_wait=cb, transport=...)` with a retried endpoint call
  (503 then 200) -> one call; signature check as T13.
- T15 (AC8): `EloverblikClient(token, policy=INSTANT, on_wait=cb, transport=...)`: a 503 then 200 on a
  data request -> one call; with `policy=None` (DEFAULT_POLICY) and `Retry-After: 0` -> `(0.0, True)`, so
  the callback is forwarded even when the policy is substituted; a 401 refresh (not a sleep) makes no call.
  Signature check as T13.
- T16 (AC9): the existing tests in the five files run unmodified.

Showcases
- T17: `main()` of `retry` and `api_client` run offline and print the recorded waits (existing "main runs"
  tests stay green; one new assertion that the printed output names the waits is optional, not required).

### Criteria map

| AC | Steps | Tests |
|---|---|---|
| AC1 | 1, 3 | T1 |
| AC2 | 1, 3 | T2 |
| AC3 | 1, 3 | T7 |
| AC4 | 3 | T3, T7, T9 |
| AC5 | 1 (raise before any notify), 3 | T4, T7 |
| AC6 | 2, 3 | T5, T7, T11 |
| AC7 | 6 | T9, T10 |
| AC8 | 7 | T13, T14, T15 |
| AC9 | 3, 6, 7 (keyword-only, last, default `None`) | T6, T12, T13-T16 |
| AC10 | 3 (no decorator, `sleep` untouched), 6 (no `sleep=`) | T8, T10 |
| AC11 | 2, 8 | the gate in step 8 / step 7 of the round |

### Changes (for /finish)

- `utils.retry`: new `WaitFn`; `request_with_retry` and `async_request_with_retry` take keyword-only
  `on_wait: WaitFn | None = None`.
- `utils`: re-exports `WaitFn`.
- `ApiClient`, `EnergiDataServiceClient`, `MinStroemClient`, `EloverblikClient`: keyword-only
  `on_wait: WaitFn | None = None` constructor argument.

## 3. Implement

Implemented per plan, no deviations. ruff, ruff format, mypy clean; the five existing suites pass unchanged (642); `main()` of `retry` and `api_client` run and print the recorded waits.

### Changes

- `utils.retry`: new `type WaitFn = Callable[[float, bool], None]`; `request_with_retry(..., sleep=time.sleep, on_wait: WaitFn | None = None) -> httpx.Response` and `async_request_with_retry(..., sleep=asyncio.sleep, on_wait: WaitFn | None = None) -> httpx.Response` call `on_wait(seconds, holdoff)` once before each sleep (an `Exception` from it is swallowed). Private: `_retry_wait(...) -> tuple[float, bool]`, `_retry_delay` kept as a wrapper, `_notify_wait(on_wait, delay, holdoff) -> None`.
- `utils`: re-exports `WaitFn`.
- `ApiClient.__init__(..., transport=None, on_wait: WaitFn | None = None) -> None`: stored and forwarded by `request_response` (never `sleep=`).
- `EnergiDataServiceClient.__init__`, `MinStroemClient.__init__`, `EloverblikClient.__init__`: keyword-only `on_wait: WaitFn | None = None`, passed to `ApiClient`.

## 4. Verify

`ruff format`, `ruff check --fix`, `ruff format --check`, `ruff check` and `mypy` were run from the repo root. All were clean on the first run and no fixes were needed.

Review units:
1. Retry wrappers: `WaitFn`, `request_with_retry` and `async_request_with_retry` (`on_wait`) in `utils.retry`.
2. `ApiClient` and the `utils` re-export.
3. The three source clients.

Review finding (minor, `retry.py`: `_retry_delay` unused): accepted. No test imports it, so the thin wrapper is removed; the wrappers call `_retry_wait` directly. ruff, ruff format, mypy clean; `retry.main()` runs; retry and api_client suites pass. (The earlier plan line "keep `_retry_delay`" is superseded.)

## 5. Test design

Cases (deduplicated across the four lenses): Retry-After boundaries (0, 0.5, cap, just over), holdoff_reader edge values, malformed and past-date Retry-After, call count equals sleep count at attempt boundaries, exceptions swallowed and BaseException/CancelledError propagating, HoldoffTooLongError without notification, sync/async parity and ordering, signatures and `__kwdefaults__`, `WaitFn` re-export, `ApiClient` forwarding (spy, patched sleep default, concurrency with a raising callback, loop thread), the three subclass clients (keyword-only, forwarded, Eloverblik `policy=None`, 401 refresh not a wait, 503 on the token endpoint one wait), chunked fetch with a raising callback, and both showcases. Dropped as duplicates: repeated signature, positional-argument and swallow cases listed by several lenses.

## 6. Write tests

Added tests to `tests/test_retry.py`, `tests/test_api_client.py`, `tests/test_energidataservice_client.py`, `tests/test_minstroem_client.py` and `tests/test_eloverblik_client.py`. No production code changed. Full suite: 3589 passed; ruff and mypy clean. No failing tests. Notes: `energydata.utils` has no `__all__`, so the re-export test checks identity only; an async `on_wait` is never awaited (pinned); `ApiClient` default-policy test uses Retry-After 0 to avoid real waiting.

## 7. Run tests

2026-12-08: full suite: src/energydata/utils/__init__.py re-exports names. 3589 passed, 38 deselected; ruff check, ruff format --check and mypy clean. (No .venv in checkout; tools run from PATH.)

## 8. Concept check

- checker 1: pass. Retry wrappers notify once before each sleep, refused or exhausted waits make no callback, callback exceptions swallowed (Exception only), ApiClient and the three clients forward `on_wait`, existing behaviour unchanged. 735 tests run and pass.
- checker 2: pass. Scope matches; `sleep` stays keyword-only; `WaitFn` re-exported; 437 tests run and pass; no out-of-scope work.
- checker 3: pass. Concept and criteria met; hold-off errors fire before any notification; client criteria rest on passing tests; ruff and mypy clean.

## 9. Close

Round 1 closed and merged into feat/shared-imbalance-fetch-and-wait-notice.
