# Shared ImbalancePrice fetch and a wait notice

## Goal (concept so far)

Two additions for a consumer that downloads many price series under the service's rate limit
(`ev_frequency_support`, whose `ensure_prices` makes one request at a time and waits out
`Retry-After` hold-offs silently):

1. A new public function that fetches the *ImbalancePrice* dataset once and returns the four
   frames built from it: imbalance prices, aFRR energy prices, imbalance direction and mFRR
   marginal prices. Each frame is identical to what `get_imbalance_prices`,
   `get_afrr_energy_prices`, `get_imbalance_direction` and `get_mfrr_marginal_prices` return
   today. Those four functions stay as they are.
2. An optional wait callback on the client, called with the seconds before each retry sleep,
   so a caller can show a rate-limit hold-off. Silent by default.

## Out of scope

- Any change to concurrency or to the retry budget.
- Any change to the four existing balancing functions' signatures or results.

## Bump

`minor` (2.1.0 to 2.2.0): a new endpoint and a new optional parameter; existing callers keep
working unchanged.

## Decisions

- The user said on 2026-12-08, in chat: "you can merge when everything is green". The pull request may be merged by Claude once CI is green, nothing is in conflict and no extra is critical.

## Scout findings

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
