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
