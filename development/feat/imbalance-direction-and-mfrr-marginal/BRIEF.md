# Imbalance direction and mFRR marginal prices

## Goal

Give callers the two *ImbalancePrice* fields that the imbalance price rule is built on:
the dominating direction and the mFRR marginal prices. `ev_frequency_support` needs both to
allow balancing-energy activation only in the dominating direction.

## Out of scope

No change to any existing endpoint. `SatisfiedDemand` and the DKK fields are not exposed.

## Acceptance criteria

- F1. `get_imbalance_direction` returns one float column per zone with the published
  `DominatingDirection` (1, -1, 0), NaN where not published, on the usual quarter index.
- F2. `get_mfrr_marginal_prices` returns `(zone, "up" | "down")` columns with
  `mFRRMarginalPriceUpEUR` / `mFRRMarginalPriceDownEUR`, as published, never masked.
- F3. Both request only their own fields, take the arguments of the other balancing
  functions and refuse what those refuse.
- F4. `get_mfrr_energy_prices` and every other endpoint are unchanged.

## Rounds

1. Endpoints: both functions, their tests and the documents. One round.

## Decisions

- The user asked for the feature on 2026-12-08, with the mFRR marginal price as the price
  the model in `ev_frequency_support` uses.
- The marginal prices are not masked by a volume: over DK2, October 2025 to October 2026,
  the service publishes a value in every quarter and in both directions.
- This session ran from the `ev_frequency_support` checkout, where this repository's round
  workflow cannot be started, so the single round was done by hand in the main session:
  implementation, tests, then the full gate (ruff, mypy, the whole suite, `check_sync.py`).
