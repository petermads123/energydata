# Development notes

Development-side open questions and things to fix later: what the code does not do yet, a
question nobody can answer yet, an idea that fell short of a critical extra. Not a design
document and not a changelog.

**Adding an entry:** when `/finish` lists a non-critical extra the user wants kept, or a
round defers something, add a heading with the date and the branch it came from, the item
itself and its next step. **Resolving an entry:** the change that resolves it deletes it, so
this file only ever shows what is still open. A feature's `/feature` concept stage reads it
for items the feature could take with it.

Entries below dated before November 2026 come from the previous pipeline; "step 5", "step 7"
and "step 9" refer to its ten steps and the numbered plan files under `development/`.

## `feat/shared-imbalance-fetch-and-wait-notice` (2026-12-08)

- **A failing `on_wait` is silent.** The retry wrappers swallow any `Exception` the callback
  raises, so a consumer's broken notice code is never noticed. Consider a debug log or a
  one-time warning.
- **The four single imbalance getters still fetch separately.** `get_imbalance_prices`,
  `get_imbalance_direction`, `get_afrr_energy_prices` and `get_mfrr_marginal_prices` each make
  their own *ImbalancePrice* request. Point their docstrings at `get_imbalance_market_prices`
  for callers who need several.

## `feat/shared-http-utils` round 1 (2026-10-06)

- **Date windows are elapsed-time, not local-midnight.** `date_windows` steps in UTC, so a
  Copenhagen-midnight start with a whole-day span lands boundaries at 23:00 local after the
  October change. Eloverblik takes dates, so its subpackage must normalise boundaries to
  dates itself (or pick a span with margin).
- **Pass the CSV delimiter explicitly for Danish data.** `read_csv`'s sniffer can pick `,`
  on a one-column file with decimal commas (`41,5`) and then reports ragged rows. The Energi
  Data Service client reads JSON, so this applies to any source or dataset read as CSV:
  pass `delimiter=";"` rather than rely on sniffing.
- **Flat `tests/` will collide.** One `test_<module>.py` per module in a flat `tests/` breaks
  once two subpackages have a module of the same name (e.g. two `client.py`); decide on
  `tests/<subpackage>/` with `__init__.py` files before the second source subpackage lands.
  The first (`energidataservice`) sidestepped it with `test_energidataservice_client.py`, and
  the second (`minstroem`) with the `test_minstroem_*.py` prefix, and the third (`eloverblik`) with `test_eloverblik_*.py`; still open.
- **`read_json` accepts `NaN` and `Infinity`.** Stdlib leniency, pinned by a test; revisit
  if a source ever returns them and a caller needs them refused.

## `feat/energidataservice-client` round 1 (2026-10-06)

- **`gather_ordered` re-raises `from group_error`**, so on windowed paths the exception's
  `__cause__` is the `ExceptionGroup`, not the httpx error (status, code, reason and request
  id survive on the mapped error).

## `feat/energidataservice-markets` round 1 (2026-10-06)

- **Hourly capacity functions drop off-grid rows.** mFRR/aFRR capacity, FCR-N/D and FFR are
  hourly; a `:15`/`:30`/`:45` record is silently dropped (pinned by a test). If Energinet
  moves a capacity dataset to a 15-minute MTU, the function would return a quarter of the
  data without error — revisit the resolution then.
- **FCR DK1 on an autumn DST day is unverified live.** Synthetic records prove the
  00/04/…/20 block grid; the live check of 2025-10-26 hit the rate limit.
- **README and docstring wording has no test.** Plan intent T8 was skipped at step 5; step 6
  read all ten docstrings and README rows instead. A test like `test_day_ahead`'s
  docstring/README check would pin them.

## `feat/energidataservice-tariffs` round 1 (2026-10-06)

- **Pre-2025 DSO codes are unmapped.** `DSOS` was built from 2025-2027 price-list rows. A DSO
  that used a different tariff or subscription code before 2025 returns NaN for those years
  (Radius `DT_C_01` reaches back to 2017 and is unaffected). Likewise a DSO that changes a
  code in future goes NaN visibly until `dsos.py` is updated; refreshing the fixture's
  catalogue and the completeness test catches it.

## `feat/minstroem-consumer-api` round 1 (2026-10-26)

- **`attrs["address_id"]` is lower-case, `get_addresses` upper-case.** The first live run
  (2026-10-27) showed the API issues upper-case ids and accepts the lower-case form the
  package sends for an explicit id; joining a frame's `attrs` back onto `get_addresses()`
  needs a case-insensitive compare.
- **A failing `/me/addresses` floods the live output.** A bad, expired or no-Plus key gives 17
  identical `ERROR at setup` tracebacks; the first lines carry the facts, the paste is long.

## `feat/eloverblik-customer-api` round 1 (2026-11-02)

- **Calendar helpers are duplicated across `minstroem/_series.py` and `eloverblik/meterdata.py`.**
  Period alignment, the Copenhagen-calendar interval index and the calendar window split exist
  twice (private, near-identical). Promote them to `utils` and migrate `minstroem` in a
  refactor round once a third caller or a defect makes it worth touching a shipped subpackage.
- **The real 400's code and text are confirmed offline only (2026-11-04).** The second live run
  showed the bare string body `"#30001: ..."`; `_api_error` now reads it, tested against the mock.
  The next real-token run's `test_error_body_of_an_invalid_request` line should read `code=30001`.
- **One unidentified full-suite failure at step 7 (2026-11-04).** A single `pytest` failure was lost
  in the `tests/test_readers.py` error output and did not recur in two further runs. Those errors
  are fixed (step 9), so a recurrence will now be readable; identify it if it comes back.
