# Shared ImbalancePrice fetch and a wait notice

## Goal

Two additions for a consumer that downloads many price series under the service's rate limit
(`ev_frequency_support`, whose `ensure_prices` makes one request at a time and waits out
`Retry-After` hold-offs silently, and today downloads *ImbalancePrice* four times, once per
series built from it):

1. `get_imbalance_market_prices(start, end=None, bidding_zones=BIDDING_ZONES, *, client=None)`
   in `energidataservice/balancing.py`: one request per `max_span` window to *ImbalancePrice*,
   returning a small frozen dataclass with four frames, `imbalance`, `afrr_energy`,
   `direction` and `mfrr_marginal`. Each frame is identical to what `get_imbalance_prices`,
   `get_afrr_energy_prices`, `get_imbalance_direction` and `get_mfrr_marginal_prices` return
   for the same arguments. Those four functions stay as they are.
2. An optional `on_wait` callback on the clients (`ApiClient` and its three subclasses,
   `EnergiDataServiceClient`, `MinStroemClient`, `EloverblikClient`), called just before each
   retry sleep with the seconds and whether the server asked for the wait (a hold-off) or it
   is the client's own backoff. Silent by default (`None`).

## Out of scope

- Any change to concurrency or to the retry budget (`RetryPolicy` values, `max_concurrency`).
- Any change to the four existing balancing functions' signatures or results.
- Printing anything from this package: the callback is the only output; the consumer decides
  what to print.
- `_MFRR_ENERGY` (*MfrrEnergyActivationMarket*), which is another dataset.

## Bump

`minor` (2.1.0 to 2.2.0): a new endpoint and new optional parameters; existing callers keep
working unchanged.

## Acceptance criteria

- F1. Each of the four frames of `get_imbalance_market_prices` equals
  (`assert_frame_equal`) what the matching existing function returns for the same period and
  zones, including a zone subset, the clock-change days and the aFRR zero-volume slots.
- F2. A period inside one `max_span` window makes exactly one request to *ImbalancePrice*.
- F3. The four existing functions return what they return today (their existing tests pass
  unchanged).
- F4. `on_wait` is called once per retry wait with the right seconds and kind (server hold-off
  or backoff), never on a first-try success, and nothing changes when it is left out.
- F5. A callback that raises does not fail or change the request.
- F6. Existing calls such as `EnergiDataServiceClient(policy=..., max_concurrency=1)` keep
  working unchanged, and `async_request_with_retry` keeps its keyword-only `sleep` with its
  default (a downstream test suite patches `__kwdefaults__["sleep"]`).

## Rounds

1. **Wait callback** (`wait-callback`). `utils/retry.py`, `utils/api_client.py`, the three
   client constructors and their tests. Depends on nothing.
2. **Shared ImbalancePrice fetch** (`shared-imbalance-fetch`). `energidataservice/_markets.py`
   (split `_get` into fetch and shape, reused by the existing getters),
   `energidataservice/balancing.py`, the `__init__.py` re-export, `tests/test_balancing.py`.
   Depends on nothing in round 1; ordered second only so the two never run in parallel.

## Decisions

- The user said on 2026-12-08, in chat: "you can merge when everything is green". The pull
  request may be merged by Claude once CI is green, nothing is in conflict and no extra is
  critical.
- Which waits are shown: the user chose "rate-limit hold-offs only for now". The callback
  still reports every wait with its kind, so the consumer filters and can widen later.
- Callback shape: a plain sync callable `on_wait(seconds: float, holdoff: bool) -> None`,
  keyword-only constructor argument with default `None` on `ApiClient` and passed through by
  all three subclasses; a new keyword-only `on_wait=None` on both retry wrappers, called just
  before `sleep(delay)`. `sleep` is not touched and `ApiClient` does not pass `sleep=`.
- The callback runs on the client's loop thread, must not block, and may be called for several
  requests at once when `max_concurrency > 1`; both are documented in its docstring.
- An exception raised by the callback is swallowed (F5): a notice must never fail a download.
- Result container: a frozen dataclass with four named frame fields, re-exported from
  `energidataservice/__init__.py` with the function. No public function returned several
  frames before; frozen dataclasses are the package's convention for small records.
- One `bidding_zones` argument serves all four frames.
- Accepted difference: a malformed field, or a 400 for an unknown column, fails all four
  frames of the shared fetch, where today it fails only the function that reads the field.
- `_get` is split into a fetch step and a shape step so the shared function and the four
  getters share the shaping code; the shaping is never copied.
- Follow-up outside this repo: `ev_frequency_support` feature `feat/faster-price-download`
  pins this feature's merged commit and uses both additions.

## Building blocks and risks (from the scouts)

### building-blocks

- The four *ImbalancePrice* markets: `src/energydata/energidataservice/balancing.py:16-51`
  (`_IMBALANCE`, `_AFRR_ENERGY` with `activation_fields` aFRRUpMW/aFRRDownMW, `_DIRECTION`,
  `_MFRR_MARGINAL`). Same dataset, `TimeUTC`, quarter resolution, zoned, no extra filters.
  `_MFRR_ENERGY` (31-37) is another dataset and not part of this.
- `_get` (`_markets.py:60-153`) fuses fetch and shape: zones and period 81-86, requested
  columns 88-100, fetch 102-117 (creates and closes a client when none is passed), zoned
  shaping 119-137 (aFRR mask `price.where(volume != 0)` at 133-136). Split into a fetch step
  and a shape step; the shared function fetches the union of columns once (time, PriceArea,
  ImbalancePriceEUR, aFRRVWAUpEUR, aFRRVWADownEUR, aFRRUpMW, aFRRDownMW, DominatingDirection,
  mFRRMarginalPriceUpEUR, mFRRMarginalPriceDownEUR) and shapes four times; shaping pivots only
  the fields a market names. One index from `_period` (156-169) serves all four.
- Signature convention: `start, end=None, bidding_zones=BIDDING_ZONES, *, client=None`
  (`balancing.py:54-60`).
- `_retry_delay` (`retry.py:238-271`) decides every delay for sync and async: the server
  hold-off at 270 (`_holdoff`, 229-235: `holdoff_reader`, then `Retry-After`), else
  `backoff_delay` at 271. It returns a bare float, so the kind is lost at the sleeps
  (`retry.py:343` sync, `419` async); telling them apart needs it to return the kind too.
- `ApiClient.request_response` (`api_client.py:158-169`) is the client's only caller of
  `async_request_with_retry`; a callback is stored in `ApiClient.__init__` (28-65) and
  forwarded there, with a matching keyword on `EnergiDataServiceClient.__init__`.
- The callback runs on the client's loop thread, so it must not block.

### fit

- The new function belongs in `balancing.py`, beside the four getters (`:54`, `:103`, `:206`,
  `:258`), reusing their `_Market` specs; every public fetcher is named `get_*`.
- No public function returns several frames today. Frozen dataclasses exist (`Dso` in
  `dsos.py`), so a frozen dataclass with four named fields is the closest to convention.
- Re-export in `src/energydata/energidataservice/__init__.py:3-9` (no `__all__` there), the
  result type too. Docs for `/finish`: `.claude/rules/structure-energidataservice.md` (`:18`
  "twelve market functions", balancing table `:63-70`), `STRUCTURE.md`, the README endpoint
  list. `MarketsService.requests` / `datasets()` in `tests/conftest.py` can assert one request.
- Callback home, two options. A `RetryPolicy` field (`retry.py:28-45`, frozen, already holds
  the callable `holdoff_reader`): no constructor changes, the wrappers read it from `policy`;
  but `EloverblikClient` substitutes `DEFAULT_POLICY` (`eloverblik/client.py:129`). Or an
  `ApiClient` constructor argument (`api_client.py:29-38`, forwarded at `:161-169`), passed
  through by `EnergiDataServiceClient.__init__` (`energidataservice/client.py:36`, super
  `:59-65`), `MinStroemClient.__init__` (`minstroem/client.py:81`, `:114-121`) and
  `EloverblikClient.__init__` (`eloverblik/client.py:89`, `:127-134`), plus a keyword on both
  wrappers (`retry.py:274`, `:350`).
- `async_request_with_retry` has one production call site (`api_client.py:161`);
  `request_with_retry` has none in the library.

### risks

- Identical frames need: the aFRR gate columns (aFRRUpMW/DownMW) in the shared request, or
  aFRR silently loses its masking (`_markets.py:126-136`); no masking for the other three; the
  direction frame's `.droplevel(1, axis=1)` (`balancing.py:254-255`); one `bidding_zones` for
  all four (the zone filter goes into the request, `_markets.py:96`, and sets column order).
  Data before 2025-03-04 is NaN by reindexing, no special case.
- Accepted difference: one malformed field, or a 400 for an unknown column, fails all four
  frames, where today it fails only the function that reads the field.
- The callback runs on the client's loop thread (`api-client-loop`, `api_client.py:255`), not
  the caller's: a blocking callback stalls every in-flight request; one that raises would
  surface as a request failure and, under `gather_ordered`, cancel sibling windows. With
  `max_concurrency > 1` calls interleave with no request identity. It must never close the
  client (`api_client.py:211-214`).
- Downstream compatibility (`ev_frequency_support` patches
  `async_request_with_retry.__kwdefaults__` for `sleep` in its tests): keep `sleep`
  keyword-only with its default and do not have `ApiClient` pass `sleep=`; add the callback as
  a new keyword-only parameter with default `None`. New constructor parameters keyword-only
  with a default, so `EnergiDataServiceClient(policy=..., max_concurrency=1)` still works.
- No test pins signatures, `__all__` or `__kwdefaults__` here. `tests/test_retry.py` injects
  `sleep=` and must pass unchanged. `DEVELOPMENT.md` has no entry this touches.

### conventions

- `tests/test_balancing.py`: sections under `# --- name ---` banners; the previous feature's
  section starts at `:612`. Helpers `_quarter` (`:43`, a hand-built record that lacks
  DominatingDirection and the mFRR marginal fields) and `_fixture_quarter` (`:615`). A new
  section there holds the shared fetch; equality by `assert_frame_equal` against each existing
  getter on the same service (zone subset, DST days, the aFRR zero-volume slot `:127-154`).
- `MarketsService` (`tests/conftest.py:69`): `.requests` (`:107`), `.datasets()` (`:86`) prove
  one request for a period inside `max_span`; `.params()` / `.filters()` (`:90`, `:99`) raise
  when more than one request matches; a requested column the records lack answers 400
  (`:139-142`), so tests use the fixture or extended records.
- Client and retry tests: `FAST = RetryPolicy(base_delay=0.0, max_delay=0.0)`
  (`tests/test_api_client.py:15`), `httpx.MockTransport`, 503 then 200
  (`tests/test_api_client.py:166`); `tests/test_retry.py` uses `sleep=slept.append`.
- Each public getter: long Google docstring with Args, Returns, Raises (`balancing.py:54-100`).
  Every module has a `main()` showcase (`.claude/rules/python.md:30-136`): `balancing.main`
  at `:311` (live API), a callback showcase in `api_client.main` (offline, MockTransport).
- README (`README.md:38-52`) has one table row per endpoint; the new function needs a row or a
  short paragraph under the table, and the callback a short note. `/finish` writes these, the
  rules files, `STRUCTURE.md`, `DEVLOG.md` and the version.
- The previous feature (`development/feat/imbalance-direction-and-mfrr-marginal/`) has no
  round folders; it was one round.
