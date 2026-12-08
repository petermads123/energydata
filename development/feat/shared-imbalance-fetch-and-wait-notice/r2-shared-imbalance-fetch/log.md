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
