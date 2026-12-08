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
