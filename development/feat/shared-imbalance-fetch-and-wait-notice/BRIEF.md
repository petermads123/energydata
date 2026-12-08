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
