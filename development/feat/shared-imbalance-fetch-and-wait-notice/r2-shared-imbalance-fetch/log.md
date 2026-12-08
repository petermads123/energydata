# Round 2: Shared ImbalancePrice fetch

get_imbalance_market_prices: one request, four frames identical to the existing getters'.

## 1. Conceptualize

### Goal

Add `get_imbalance_market_prices(start, end=None, bidding_zones=BIDDING_ZONES, *, client=None)`
to `energidataservice/balancing.py`: one request per `max_span` window to *ImbalancePrice*,
returning a frozen dataclass with four frames (`imbalance`, `afrr_energy`, `direction`,
`mfrr_marginal`), each identical to what the matching existing getter returns. The shaping is
shared with those getters by splitting `_markets._get` into a fetch step and a shape step.

### In scope

- `energidataservice/_markets.py`: split `_get` into a private fetch step (zones, period,
  requested columns, filters, client ownership, `fetch_dataset`) and a private shape step
  (pivot, aFRR activation mask, `combine_levels` / unzoned `conform`), with `_get` composed of
  the two so every existing caller (balancing and reserves) is unchanged. A way to fetch the
  union of several markets' columns once (they share dataset, time field, resolution, zoning
  and filters) and shape each market from the same records.
- `energidataservice/balancing.py`: the new public result type, a frozen dataclass named
  `ImbalanceMarketPrices` with fields `imbalance`, `afrr_energy`, `direction`, `mfrr_marginal`
  (each `pd.DataFrame`, in that order), and `get_imbalance_market_prices` with the existing
  getters' signature convention and a full Google docstring (Args, Returns, Raises, the
  accepted difference that a bad field or a 400 fails all four frames). `direction` carries the
  same `.droplevel(1, axis=1)` as `get_imbalance_direction`. The `main()` showcase gains a call.
- `energidataservice/__init__.py`: re-export `get_imbalance_market_prices` and
  `ImbalanceMarketPrices`.
- `tests/test_balancing.py`: a new `# --- get_imbalance_market_prices ---` section.

### Out of scope

- The `on_wait` callback (round 1, merged); nothing here touches `utils/retry.py`,
  `utils/api_client.py` or the client constructors.
- `_MFRR_ENERGY` (*MfrrEnergyActivationMarket*): another dataset, not part of the shared fetch.
- Any change to the four existing balancing getters' signatures or results, or to the reserves
  functions' results; any change to concurrency or the retry budget.
- `include_volumes` on the new function (the four *ImbalancePrice* markets have no volume
  fields).
- `STRUCTURE.md`, `.claude/rules/structure-energidataservice.md`, `README.md`, `DEVLOG.md` and
  the version: `/finish` writes them from the Changes section below.

### Acceptance criteria

- AC1. On the markets fixture (`MarketsService`), for a period across several days, each field
  of `get_imbalance_market_prices(start, end, client=c)` equals (`assert_frame_equal`, dtypes and
  column order included) the matching getter's result for the same arguments:
  `imbalance` = `get_imbalance_prices`, `afrr_energy` = `get_afrr_energy_prices`,
  `direction` = `get_imbalance_direction`, `mfrr_marginal` = `get_mfrr_marginal_prices`.
- AC2. The same equality holds for a zone subset (`"DK2"`, and `["DK2", "DK1"]` in that order),
  for the spring and autumn clock-change days (92 and 100 rows), for a period before 2025-03-04
  (all NaN), and for a period holding an aFRR slot with zero activated volume (that slot NaN in
  `afrr_energy`, the other frames unmasked).
- AC3. A period inside one `max_span` window makes exactly one request, to *ImbalancePrice*
  (`MarketsService.datasets() == ["ImbalancePrice"]`), whose `columns` include `TimeUTC`,
  `PriceArea`, `ImbalancePriceEUR`, `aFRRVWAUpEUR`, `aFRRVWADownEUR`, `aFRRUpMW`, `aFRRDownMW`,
  `DominatingDirection`, `mFRRMarginalPriceUpEUR` and `mFRRMarginalPriceDownEUR`, and whose
  `PriceArea` filter is the requested zones. A period spanning k windows makes k requests, not
  4k.
- AC4. The result is an `ImbalanceMarketPrices`: frozen (assigning a field raises
  `dataclasses.FrozenInstanceError`), fields in the order above; both names are importable from
  `energydata.energidataservice`.
- AC5. `end=None` behaves as the getters' (a date gives the local day, a timestamp one slot);
  invalid input (`start >= end`, off-boundary timestamp, unknown, repeated or empty zones) raises
  the same `ValueError` as the getters, before any request.
- AC6. Without `client` one client is created and closed once; a passed client is used for the
  one request and left open; a closed passed client raises `RuntimeError`.
- AC7. A 400 for the request (e.g. a column the records lack) raises `httpx.HTTPStatusError`
  from the new function (the accepted difference), and a malformed payload raises
  `EnergiDataServiceError`.
- AC8. Every existing test in `tests/test_balancing.py`, `tests/test_reserves.py` and
  `tests/test_day_ahead.py` passes unchanged (F3); the getters keep their signatures.
- AC9. `ruff check .`, `ruff format --check .` and `mypy` pass, and
  `python -m energydata.energidataservice._markets` runs (offline showcase unchanged).

### Risks

- The aFRR gate columns (`aFRRUpMW`, `aFRRDownMW`) must be in the shared request and fed to the
  aFRR shaping only, or aFRR silently loses its mask; the other three frames must not be masked.
- `_IMBALANCE` maps both `up` and `down` to `ImbalancePriceEUR`; the union of sources must be
  deduplicated (`dict.fromkeys`) without dropping the duplicate output column in the shape step.
- Column order in the request: the union must still put `PriceArea` right after the time field
  as `_get` does, though order does not change the result; requested-column order is not part
  of any equality.
- Records must not be mutated by one shape step and seen by the next (the unzoned path builds new
  dicts; keep the zoned path non-mutating).
- The shared fetch asserts the markets share dataset, time field, resolution, zoning and filters;
  a programming error there should fail loudly rather than fetch wrong data.
- Fixture coverage: `_quarter` records lack `DominatingDirection` and the mFRR marginal fields,
  and `MarketsService` answers 400 for a missing column, so equality tests must use the markets
  fixture (`_fixture_quarter`) or records extended with every field.
- `get_dataset`/`fetch_dataset` gathers windows concurrently; the one-request count applies only
  inside one `max_span` window.

## 2. Plan

### Modules

| File | Change | Purpose |
|---|---|---|
| `src/energydata/energidataservice/_markets.py` | change | Split `_get` into `_fetch` (validation, period, request columns and filters, client ownership, one `fetch_dataset`) and `_shape` (pivot, aFRR mask, `combine_levels` / unzoned `conform`). `_get` becomes `_fetch` + `_shape` for one market; new `_get_many` fetches once for several compatible markets and shapes each. All private. `main()` unchanged. |
| `src/energydata/energidataservice/balancing.py` | change | New public `ImbalanceMarketPrices` (frozen dataclass) and `get_imbalance_market_prices`; `main()` gains one more case. The four getters and the five `_Market` specs unchanged. |
| `src/energydata/energidataservice/__init__.py` | change | Re-export `ImbalanceMarketPrices` and `get_imbalance_market_prices` (added to the `from .balancing import (...)` block, sorted as Ruff's isort wants). |
| `tests/test_balancing.py` | change | New section `# --- get_imbalance_market_prices ---` at the end; nothing above it edited. |

No other file changes. `reserves.py` and `day_ahead.py` keep calling `_get` with its present signature.

### Signatures (binding)

Public, in `balancing.py`:

```python
@dataclass(frozen=True, eq=False)
class ImbalanceMarketPrices:
    """The four frames built from one *ImbalancePrice* fetch.

    Attributes:
        imbalance: As `get_imbalance_prices` returns it.
        afrr_energy: As `get_afrr_energy_prices` returns it.
        direction: As `get_imbalance_direction` returns it.
        mfrr_marginal: As `get_mfrr_marginal_prices` returns it.
    """

    imbalance: pd.DataFrame
    afrr_energy: pd.DataFrame
    direction: pd.DataFrame
    mfrr_marginal: pd.DataFrame
```

`eq=False` (compared by identity): a generated `__eq__` would compare frames element-wise and
raise on truth testing. Field order is binding (AC4).

```python
def get_imbalance_market_prices(
    start: TimeLike,
    end: TimeLike | None = None,
    bidding_zones: BiddingZone | Sequence[BiddingZone] = BIDDING_ZONES,
    *,
    client: EnergiDataServiceClient | None = None,
) -> ImbalanceMarketPrices:
```

Google docstring in the getters' form: a property table (EUR/MWh and direction values,
15 minutes, wide frames per zone, *ImbalancePrice* with the ten requested fields, data from
2025-03-04), one paragraph saying each frame equals the matching getter's result for the same
arguments and that one request is made per `max_span` window instead of four, and the accepted
difference: a malformed field or a refused request fails all four frames. Args identical to the
getters' (`bidding_zones` serves all four frames). Returns: an `ImbalanceMarketPrices`. Raises:
the getters' list verbatim — `ValueError` (`start >= end`, off-boundary, nonexistent or
ambiguous time, unparseable string, unknown, repeated or missing zone),
`EnergiDataServiceError` (unexpected payload), `httpx.HTTPStatusError` (refused request,
for any of the four frames' fields), `RuntimeError` (closed passed client).

Body:

```python
imbalance, afrr_energy, direction, mfrr_marginal = _get_many(
    (_IMBALANCE, _AFRR_ENERGY, _DIRECTION, _MFRR_MARGINAL),
    start,
    end,
    bidding_zones,
    False,
    client,
)
return ImbalanceMarketPrices(
    imbalance=imbalance,
    afrr_energy=afrr_energy,
    direction=direction.droplevel(1, axis=1),
    mfrr_marginal=mfrr_marginal,
)
```

Private, in `_markets.py` (not in `STRUCTURE.md`; binding for the implementer):

```python
def _fetch(
    markets: Sequence[_Market],
    start: TimeLike,
    end: TimeLike | None,
    bidding_zones: BiddingZone | Sequence[BiddingZone] | None,
    include_volumes: bool,
    client: EnergiDataServiceClient | None,
) -> tuple[list[Record], pd.DatetimeIndex, tuple[BiddingZone, ...]]:
    """Fetch the records several compatible markets need, in one fetch_dataset call."""
```
- Raises `ValueError` if `markets` is empty, or if the markets differ in any of `dataset`,
  `time_field`, `resolution`, `zoned`, `area`, `extra_filters`, `block_hours` (message names
  the differing fact and both values; a programming error, checked first, before zones or
  period and before any client is made).
- Then, in today's order: zones (`normalize_bidding_zones`, zoned only), `_period(markets[0], ...)`,
  request columns, filters, client ownership, the one `active.run(lambda: active.fetch_dataset(...))`,
  closing an owned client in `finally`.
- Requested columns: `[time_field, AREA (if zoned or area), *sources, *gates]` where
  `sources = dict.fromkeys(...)` over every market's `fields` values (plus `volume_fields`
  values when `include_volumes`) in market order, and `gates = dict.fromkeys(...)` over every
  market's `activation_fields` values, minus any name already in `sources`. For one market this
  is exactly today's list (gates of one market are never its sources), so the single-market
  requests are byte-identical to today's.
- `Record` imported from `.client`.

```python
def _shape(
    market: _Market,
    records: Sequence[Mapping[str, object]],
    index: pd.DatetimeIndex,
    zones: tuple[BiddingZone, ...],
    include_volumes: bool,
) -> pd.DataFrame:
    """Shape one market's frame from fetched records; never mutates `records`."""
```
- Exactly today's lines 119-153 of `_get`, with `columns`, `sources` and `gates` recomputed
  from `market` alone (so each market pivots only its own fields and only aFRR is masked).
  The zoned path only reads records; the unzoned path builds new dicts as today.

```python
def _get(market, start, end, bidding_zones, include_volumes, client) -> pd.DataFrame
```
Signature and docstring unchanged; body:
`records, index, zones = _fetch([market], ...)`; `return _shape(market, records, index, zones, include_volumes)`.

```python
def _get_many(
    markets: Sequence[_Market],
    start: TimeLike,
    end: TimeLike | None,
    bidding_zones: BiddingZone | Sequence[BiddingZone] | None,
    include_volumes: bool,
    client: EnergiDataServiceClient | None,
) -> tuple[pd.DataFrame, ...]:
    """Fetch once for several compatible markets and shape each, in the order given."""
```
Raises what `_fetch` raises.

### Implementation guide

1. `_markets.py`: import `Record` from `.client`; add `_check_compatible(markets)` (private
   helper, or inline in `_fetch`) raising `ValueError` as above. Verify: `mypy`.
2. Move lines 81-117 of `_get` into `_fetch`, generalised to several markets (union of
   sources and gates as specified). Verify: request for one market unchanged (`pytest
   tests/test_balancing.py -k "request_shape or asks"`).
3. Move lines 119-153 into `_shape`; rewrite `_get` as the two calls. Verify:
   `pytest tests/test_balancing.py tests/test_reserves.py tests/test_day_ahead.py` all green,
   unchanged (AC8).
4. Add `_get_many`. Verify: `mypy`.
5. `balancing.py`: `from dataclasses import dataclass`; import `_get_many`; add
   `ImbalanceMarketPrices` after the `_Market` specs and `get_imbalance_market_prices` after
   `get_mfrr_marginal_prices`. Verify: `mypy`, `ruff check .`.
6. `balancing.main()`: append a case in the showcase form (inputs `start = "2026-09-15"`,
   `bidding_zones = ["DK2"]`; call; print each field's `tail(2)` labelled). Live API, as the
   existing showcase; not run by the gate.
7. `__init__.py`: add both names to the balancing import block. Verify:
   `python -c "from energydata.energidataservice import ImbalanceMarketPrices, get_imbalance_market_prices"`.
8. `ruff check .`, `ruff format --check .`, `mypy`,
   `python -m energydata.energidataservice._markets` (AC9).
9. Tests (steps 5-6 of the round write them) in the new section.

### Test intents

All in `tests/test_balancing.py`, section `# --- get_imbalance_market_prices ---`, using
`MarketsService` (`markets_service` fixture for the fixture day; an empty `ImbalancePrice`
list or a `_full_quarter` helper — records carrying every one of the ten fields, built on
`_quarter` plus `DominatingDirection`, `mFRRMarginalPriceUpEUR`, `mFRRMarginalPriceDownEUR` —
for hand-built cases, since a missing column answers 400). Each equality test calls the new
function and the four getters on the same service and client and compares with
`assert_frame_equal` (dtypes, columns, index, freq included); a helper `_assert_matches(result,
service, start, end, zones)` keeps them short.

`get_imbalance_market_prices`:
- T1 (AC1): `DAY` and a multi-day fixture period (`2026-09-15` to `2026-10-07`), default
  zones: four fields equal the four getters.
- T2 (AC2): parametrised zones `"DK2"`, `["DK2", "DK1"]`, `("DK1",)`: equal, columns in the
  order given (`direction.columns == ["DK2", "DK1"]` for the second).
- T3 (AC2): `2026-03-29` and `2026-10-25` with an empty `ImbalancePrice`: 92 and 100 rows
  in every frame, all NaN, equal to the getters; also one hand-built `_full_quarter` record in
  the repeated autumn hour lands in the same slot of every frame as the getters put it.
- T4 (AC2): a period before 2025-03-04 (`2025-03-03`): all NaN, equal to the getters, and a
  request was still made.
- T5 (AC2): hand-built records, one slot with `aFRRUpMW=0` in DK1 and `aFRRDownMW=0` in DK2:
  `afrr_energy` NaN exactly there, and `imbalance`, `direction`, `mfrr_marginal` hold the
  record's values in that slot (unmasked); plus the fixture's zero-volume last quarter
  (DK2 up NaN in `afrr_energy`) with `imbalance` there not NaN. Equal to the getters.
- T6 (AC3): fixture `DAY`: `markets_service.datasets() == ["ImbalancePrice"]`; the request's
  `columns` parameter, split on `,`, holds exactly the ten fields as a set, `TimeUTC` first
  and `PriceArea` second; `filters()["PriceArea"]` equals the requested zones (both default
  and `["DK2"]`).
- T7 (AC3): `max_span=timedelta(hours=6)` over `DAY`: 4 requests, all to *ImbalancePrice*
  (not 16), and the result equals the one-window result.
- T8 (AC4): `isinstance(result, ImbalanceMarketPrices)`;
  `[f.name for f in dataclasses.fields(ImbalanceMarketPrices)] == ["imbalance", "afrr_energy",
  "direction", "mfrr_marginal"]`; assigning `result.imbalance = ...` raises
  `dataclasses.FrozenInstanceError`; both names imported from `energydata.energidataservice`
  (the test's own import proves it) and are the `balancing` objects.
- T9 (AC5): `end=None` with a date gives 96 rows, with a timestamp (`LAST`) one row, in
  every frame; parametrised bad inputs (`start >= end`, `"2026-09-15T10:07"`, zone `"DK3"`,
  `["DK1", "DK1"]`, `[]`): `ValueError` with the same message as `get_imbalance_prices`
  (`pytest.raises(..., match=re.escape(str(getter_error)))`) and `markets_service.requests == []`.
- T10 (AC6): no client: monkeypatch `_markets.EnergiDataServiceClient` with `_Owned`; exactly
  one client made, closed, one request; passed client: left open (`not client.closed`) and
  reusable; closed passed client: `RuntimeError` and no request.
- T11 (AC7): records lacking `DominatingDirection` (plain `_quarter`): `httpx.HTTPStatusError`
  (400), owned client still closed; `markets_service.respond` returning a payload without
  `records`: `EnergiDataServiceError`.
- T12 (purity): the records in `markets_service.data` are unchanged after a call (deep copy
  compared), and a second call equals the first.

`_markets` private split (covered through the public functions; one direct test allowed):
- T13 (AC8): the whole existing `tests/test_balancing.py`, `tests/test_reserves.py`,
  `tests/test_day_ahead.py` pass unedited (including the request-shape tests that pin each
  getter's requested columns, proving single-market requests are unchanged).
- T14 (risk): `_markets._get_many` with two markets of different datasets
  (`_IMBALANCE`, `_MFRR_ENERGY`) raises `ValueError` naming `dataset`, with no request made.

### Criteria map

| AC | Steps | Tests |
|---|---|---|
| AC1 | 2-5 | T1 |
| AC2 | 3, 5 (`_shape` per market; `droplevel` on direction) | T2, T3, T4, T5 |
| AC3 | 2 (union of columns, one `fetch_dataset`) | T6, T7 |
| AC4 | 5, 7 | T8 |
| AC5 | 2 (validation before the client, unchanged order) | T9 |
| AC6 | 2 (client ownership in `_fetch`) | T10 |
| AC7 | 2, 5 (docstring Raises) | T11 |
| AC8 | 3 (`_get` = `_fetch` + `_shape`, requests byte-identical) | T13 |
| AC9 | 8 | the gate's ruff, mypy; `python -m energydata.energidataservice._markets` |

Risks covered: aFRR gate columns only masking aFRR (T5), duplicate `ImbalancePriceEUR`
source (T1, T6), `PriceArea` after the time field (T6), no mutation (T12), incompatible
markets fail loudly (T14), fixture coverage (`_full_quarter`, T3/T5/T11).

### Changes (for /finish)

- `energidataservice/balancing.py`: new `class ImbalanceMarketPrices` (frozen dataclass,
  `eq=False`: `imbalance`, `afrr_energy`, `direction`, `mfrr_marginal`, each `pd.DataFrame`)
  and `get_imbalance_market_prices(start: TimeLike, end: TimeLike | None = None,
  bidding_zones: BiddingZone | Sequence[BiddingZone] = BIDDING_ZONES, *, client:
  EnergiDataServiceClient | None = None) -> ImbalanceMarketPrices` (one *ImbalancePrice* request
  per `max_span` window, each frame equal to its getter's; raises as the getters, a bad field or
  refused request failing all four); `main()` shows it.
- `energidataservice/__init__.py`: re-exports both.
- `energidataservice/_markets.py`: `_get` split into private `_fetch` and `_shape`, plus
  private `_get_many`; no public change. Docs: `.claude/rules/structure-energidataservice.md`
  (market function count, balancing table), `STRUCTURE.md` subpackage line, README endpoint
  table.

## 3. Implement

Implemented as planned, no deviations.

### Changes

- `energidataservice/_markets.py` (private only): `_get` split into `_fetch(markets: Sequence[_Market], start, end, bidding_zones, include_volumes, client) -> tuple[list[Record], pd.DatetimeIndex, tuple[BiddingZone, ...]]` (validates compatibility via `_check_compatible`, one `fetch_dataset`) and `_shape(market, records, index, zones, include_volumes) -> pd.DataFrame`; `_get` unchanged in signature, now `_fetch` + `_shape`; new `_get_many(markets, start, end, bidding_zones, include_volumes, client) -> tuple[pd.DataFrame, ...]`.
- `energidataservice/balancing.py`: new `class ImbalanceMarketPrices` (frozen dataclass, `eq=False`: `imbalance`, `afrr_energy`, `direction`, `mfrr_marginal`, each `pd.DataFrame`) and `get_imbalance_market_prices(start: TimeLike, end: TimeLike | None = None, bidding_zones: BiddingZone | Sequence[BiddingZone] = BIDDING_ZONES, *, client: EnergiDataServiceClient | None = None) -> ImbalanceMarketPrices` (one *ImbalancePrice* request per window); `main()` gains a case.
- `energidataservice/__init__.py`: re-exports both.

Checks: ruff, mypy clean; existing balancing/reserves/day_ahead tests (375) pass unchanged.

## 4. Verify

`ruff format .`, `ruff check --fix .`, `mypy`: all clean, no changes needed.

Review units:
1. Shared fetch/shape core: `_fetch`, `_shape`, `_get_many`, `_get` (`_markets.py`).
2. Combined result: `ImbalanceMarketPrices`, `get_imbalance_market_prices` (`balancing.py`).
3. Re-exports in `energidataservice/__init__.py`.

Re-run on resume: ruff format/check and mypy clean again; no reviewer findings to apply or rebut.
Review units: (1) `_markets._check_compatible`, `_fetch`; (2) `_markets._shape`, `_get`, `_get_many`; (3) `balancing.ImbalanceMarketPrices`, `get_imbalance_market_prices`.

## 5. Test design

Cases (deduplicated across the four lenses), all in `tests/test_balancing.py` section `# --- get_imbalance_market_prices ---`:
- equality of all four fields with the getters: fixture day, multi-day, zone shapes (str, reversed list, tuple), end=None forms (date 96 rows, timestamp 1 row)
- DST days (92/100 rows, repeated-hour full record), pre-2025-03-04 period, straddle of 2025-03-04
- aFRR zero-volume gate masks only afrr_energy, per zone; null gate volume leaves price
- one request, ten fields, time first, PriceArea second, zone filter; k windows give k requests
- frozen dataclass, field order, re-export, identity equality
- invalid zones/periods raise the getters' ValueError before any request
- client ownership (owned closed once, passed left open, closed passed raises)
- 400 and malformed payloads, mid-period failure, owned client closed
- purity and idempotency, non-finite/odd values, empty and one-zone records
- `_get_many`: incompatible markets, empty list, error precedence, no client made
- `_check_compatible` per-fact parametrised; `_shape` does not mutate records
- on_wait callback (low) dropped: round 1's callback is out of this round's scope and duplicates round 1's tests.

## 6. Write tests

Added to `tests/test_balancing.py` (new section `# --- get_imbalance_market_prices ---`, helpers `_full_quarter`, `_assert_matches`): equality with the four getters (fixture day, multi-day, four zone shapes, end=None forms, DST days, repeated autumn hour, pre-2025-03-04 and straddle, aFRR gate per zone and null gate, odd values, one-zone records), request shape (ten fields, one request, k windows, max_span edges), frozen result type and re-exports, validation parity before any request, client ownership, 400/malformed/mid-period failures, purity, and private `_get_many`/`_check_compatible`/`_fetch`+`_shape` tests. Dropped: on_wait case (round 1 scope); `bidding_zones=None` refusal (the getter does not refuse None either, so it is no parity case). Full suite: 3646 passed; ruff and mypy clean. No failing tests.

## 7. Run tests

- 2026-12-08: full suite: src/energydata/energidataservice/__init__.py re-exports names. pytest 3646 passed, 38 deselected; ruff check, ruff format --check, mypy clean.

## 8. Concept check

- checker 1: pass. Implemented as agreed; shared fetch via `_get_many`; full suite, ruff, mypy clean.
- checker 2: pass. Concept and all nine ACs met; balancing, reserves, day_ahead tests pass.
- checker 3: pass. Code matches concept and ACs; `tests/test_balancing.py` passes.

## 9. Close

Merged into feat/shared-imbalance-fetch-and-wait-notice.
