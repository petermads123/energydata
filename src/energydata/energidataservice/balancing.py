"""Imbalance prices, the imbalance direction and balancing-energy prices per bidding zone."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta

import pandas as pd

from energydata.utils.periods import TimeLike
from energydata.utils.zones import BIDDING_ZONES, BiddingZone

from ._markets import _get, _get_many, _Market
from .client import EnergiDataServiceClient

_QUARTER = timedelta(minutes=15)

_IMBALANCE = _Market(
    dataset="ImbalancePrice",
    time_field="TimeUTC",
    fields={"up": "ImbalancePriceEUR", "down": "ImbalancePriceEUR"},
    resolution=_QUARTER,
    zoned=True,
)
_AFRR_ENERGY = _Market(
    dataset="ImbalancePrice",
    time_field="TimeUTC",
    fields={"up": "aFRRVWAUpEUR", "down": "aFRRVWADownEUR"},
    resolution=_QUARTER,
    zoned=True,
    activation_fields={"up": "aFRRUpMW", "down": "aFRRDownMW"},
)
_MFRR_ENERGY = _Market(
    dataset="MfrrEnergyActivationMarket",
    time_field="TimeUTC",
    fields={"up": "mFRRSAUpEUR", "down": "mFRRSADownEUR"},
    resolution=_QUARTER,
    zoned=True,
)
_DIRECTION = _Market(
    dataset="ImbalancePrice",
    time_field="TimeUTC",
    fields={"direction": "DominatingDirection"},
    resolution=_QUARTER,
    zoned=True,
)
_MFRR_MARGINAL = _Market(
    dataset="ImbalancePrice",
    time_field="TimeUTC",
    fields={"up": "mFRRMarginalPriceUpEUR", "down": "mFRRMarginalPriceDownEUR"},
    resolution=_QUARTER,
    zoned=True,
)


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


def get_imbalance_prices(
    start: TimeLike,
    end: TimeLike | None = None,
    bidding_zones: BiddingZone | Sequence[BiddingZone] = BIDDING_ZONES,
    *,
    client: EnergiDataServiceClient | None = None,
) -> pd.DataFrame:
    """Get imbalance prices per bidding zone.

    | Property | Value |
    |---|---|
    | Currency and unit | EUR/MWh |
    | Resolution | 15 minutes |
    | Format | wide: MultiIndex columns `(zone, "up" | "down")`, float |
    | Zones | `DK1`, `DK2` |
    | Source dataset | *ImbalancePrice* (`TimeUTC`, `PriceArea`, `ImbalancePriceEUR`) |
    | Data from | 2025-03-04 (first record 12:15 UTC) (earlier slots are NaN) |

    The index is tz-aware `Europe/Copenhagen` and covers exactly `[start, end)`.
    Denmark has a single imbalance price, so `up` and `down` hold the same value
    (`ImbalancePriceEUR`).
    A slot with no published value is NaN, never filled from a neighbour.

    Args:
        start: First moment of the period. A date means local midnight; a
            naive value is read as Danish local time.
        end: First moment after the period (exclusive). `None` means the whole
            local day when `start` is a date, or one 15-minute slot when it is
            a timestamp.
        bidding_zones: One zone or a sequence of them. Both by default; the
            columns follow the order given.
        client: A client to fetch with. `None` creates one and closes it before
            returning; a passed client is left open.

    Returns:
        A frame indexed by every quarter-hour of the period, with columns
        `(zone, "up")` and `(zone, "down")` for each zone.

    Raises:
        ValueError: If `start >= end`, a timestamp is not on a 15-minute
            boundary, a time is nonexistent or ambiguous, a string does not
            parse, or a zone is unknown, repeated or missing.
        EnergiDataServiceError: If the service returns an unexpected payload.
        httpx.HTTPStatusError: If the service refuses a request.
        RuntimeError: If a passed `client` is closed.
    """
    return _get(_IMBALANCE, start, end, bidding_zones, False, client)


def get_afrr_energy_prices(
    start: TimeLike,
    end: TimeLike | None = None,
    bidding_zones: BiddingZone | Sequence[BiddingZone] = BIDDING_ZONES,
    *,
    client: EnergiDataServiceClient | None = None,
) -> pd.DataFrame:
    """Get aFRR activation-energy prices per bidding zone.

    | Property | Value |
    |---|---|
    | Currency and unit | EUR/MWh |
    | Resolution | 15 minutes |
    | Format | wide: MultiIndex columns `(zone, "up" | "down")`, float |
    | Zones | `DK1`, `DK2` |
    | Source dataset | *ImbalancePrice* (`TimeUTC`, `PriceArea`, `aFRRVWAUpEUR`, `aFRRVWADownEUR`, `aFRRUpMW`, `aFRRDownMW`) |
    | Data from | 2025-03-04 (first record 12:15 UTC) (earlier slots are NaN) |

    The index is tz-aware `Europe/Copenhagen` and covers exactly `[start, end)`.
    `up` is the volume-weighted average price of upward aFRR activation
    (`aFRRVWAUpEUR`) and `down` that of downward activation
    (`aFRRVWADownEUR`). The service publishes 0.0 for a direction with no
    activation; that is returned as NaN, where the direction's activated volume
    (`aFRRUpMW`, `aFRRDownMW`) is 0.
    A slot with no published value is NaN, never filled from a neighbour.

    Args:
        start: First moment of the period. A date means local midnight; a
            naive value is read as Danish local time.
        end: First moment after the period (exclusive). `None` means the whole
            local day when `start` is a date, or one 15-minute slot when it is
            a timestamp.
        bidding_zones: One zone or a sequence of them. Both by default; the
            columns follow the order given.
        client: A client to fetch with. `None` creates one and closes it before
            returning; a passed client is left open.

    Returns:
        A frame indexed by every quarter-hour of the period, with columns
        `(zone, "up")` and `(zone, "down")` for each zone.

    Raises:
        ValueError: If `start >= end`, a timestamp is not on a 15-minute
            boundary, a time is nonexistent or ambiguous, a string does not
            parse, or a zone is unknown, repeated or missing.
        EnergiDataServiceError: If the service returns an unexpected payload.
        httpx.HTTPStatusError: If the service refuses a request.
        RuntimeError: If a passed `client` is closed.
    """
    return _get(_AFRR_ENERGY, start, end, bidding_zones, False, client)


def get_mfrr_energy_prices(
    start: TimeLike,
    end: TimeLike | None = None,
    bidding_zones: BiddingZone | Sequence[BiddingZone] = BIDDING_ZONES,
    *,
    client: EnergiDataServiceClient | None = None,
) -> pd.DataFrame:
    """Get mFRR scheduled-activation energy prices per bidding zone.

    | Property | Value |
    |---|---|
    | Currency and unit | EUR/MWh |
    | Resolution | 15 minutes |
    | Format | wide: MultiIndex columns `(zone, "up" | "down")`, float |
    | Zones | `DK1`, `DK2` |
    | Source dataset | *MfrrEnergyActivationMarket* (`TimeUTC`, `PriceArea`, `mFRRSAUpEUR`, `mFRRSADownEUR`) |
    | Data from | 2025-03-04 (earlier slots are NaN) |

    The index is tz-aware `Europe/Copenhagen` and covers exactly `[start, end)`.
    `up` is the scheduled-activation marginal price upward (`mFRRSAUpEUR`) and
    `down` the one downward (`mFRRSADownEUR`), both as published: the service
    publishes the marginal price whether or not anything was activated.
    Direct-activation prices are not included.
    A slot with no published value is NaN, never filled from a neighbour.

    Args:
        start: First moment of the period. A date means local midnight; a
            naive value is read as Danish local time.
        end: First moment after the period (exclusive). `None` means the whole
            local day when `start` is a date, or one 15-minute slot when it is
            a timestamp.
        bidding_zones: One zone or a sequence of them. Both by default; the
            columns follow the order given.
        client: A client to fetch with. `None` creates one and closes it before
            returning; a passed client is left open.

    Returns:
        A frame indexed by every quarter-hour of the period, with columns
        `(zone, "up")` and `(zone, "down")` for each zone.

    Raises:
        ValueError: If `start >= end`, a timestamp is not on a 15-minute
            boundary, a time is nonexistent or ambiguous, a string does not
            parse, or a zone is unknown, repeated or missing.
        EnergiDataServiceError: If the service returns an unexpected payload.
        httpx.HTTPStatusError: If the service refuses a request.
        RuntimeError: If a passed `client` is closed.
    """
    return _get(_MFRR_ENERGY, start, end, bidding_zones, False, client)


def get_imbalance_direction(
    start: TimeLike,
    end: TimeLike | None = None,
    bidding_zones: BiddingZone | Sequence[BiddingZone] = BIDDING_ZONES,
    *,
    client: EnergiDataServiceClient | None = None,
) -> pd.DataFrame:
    """Get the dominating direction of the imbalance per bidding zone.

    | Property | Value |
    |---|---|
    | Values | `1.0` up-regulation, `-1.0` down-regulation, `0.0` no direction |
    | Resolution | 15 minutes |
    | Format | wide: one float column per zone |
    | Zones | `DK1`, `DK2` |
    | Source dataset | *ImbalancePrice* (`TimeUTC`, `PriceArea`, `DominatingDirection`) |
    | Data from | 2025-03-04 (first record 12:15 UTC) (earlier slots are NaN) |

    The index is tz-aware `Europe/Copenhagen` and covers exactly `[start, end)`.
    The direction is the one the imbalance price is settled in: with `1.0` the
    imbalance price follows the upward balancing prices, with `-1.0` the
    downward ones, and with `0.0` it is the day-ahead price. The values are as
    published.
    A slot with no published value is NaN, never filled from a neighbour.

    Args:
        start: First moment of the period. A date means local midnight; a
            naive value is read as Danish local time.
        end: First moment after the period (exclusive). `None` means the whole
            local day when `start` is a date, or one 15-minute slot when it is
            a timestamp.
        bidding_zones: One zone or a sequence of them. Both by default; the
            columns follow the order given.
        client: A client to fetch with. `None` creates one and closes it before
            returning; a passed client is left open.

    Returns:
        A frame indexed by every quarter-hour of the period, with one float
        column per zone.

    Raises:
        ValueError: If `start >= end`, a timestamp is not on a 15-minute
            boundary, a time is nonexistent or ambiguous, a string does not
            parse, or a zone is unknown, repeated or missing.
        EnergiDataServiceError: If the service returns an unexpected payload.
        httpx.HTTPStatusError: If the service refuses a request.
        RuntimeError: If a passed `client` is closed.
    """
    frame = _get(_DIRECTION, start, end, bidding_zones, False, client)
    return frame.droplevel(1, axis=1)


def get_mfrr_marginal_prices(
    start: TimeLike,
    end: TimeLike | None = None,
    bidding_zones: BiddingZone | Sequence[BiddingZone] = BIDDING_ZONES,
    *,
    client: EnergiDataServiceClient | None = None,
) -> pd.DataFrame:
    """Get the mFRR marginal prices behind the imbalance price per bidding zone.

    | Property | Value |
    |---|---|
    | Currency and unit | EUR/MWh |
    | Resolution | 15 minutes |
    | Format | wide: MultiIndex columns `(zone, "up" | "down")`, float |
    | Zones | `DK1`, `DK2` |
    | Source dataset | *ImbalancePrice* (`TimeUTC`, `PriceArea`, `mFRRMarginalPriceUpEUR`, `mFRRMarginalPriceDownEUR`) |
    | Data from | 2025-03-04 (first record 12:15 UTC) (earlier slots are NaN) |

    The index is tz-aware `Europe/Copenhagen` and covers exactly `[start, end)`.
    `up` is the marginal price of upward mFRR activation
    (`mFRRMarginalPriceUpEUR`) and `down` that of downward activation
    (`mFRRMarginalPriceDownEUR`), the mFRR prices the imbalance price is
    settled from. Both are as published: the service publishes a price in both
    directions whether or not anything was activated. They differ from
    `get_mfrr_energy_prices`, which holds the scheduled-activation price alone.
    A slot with no published value is NaN, never filled from a neighbour.

    Args:
        start: First moment of the period. A date means local midnight; a
            naive value is read as Danish local time.
        end: First moment after the period (exclusive). `None` means the whole
            local day when `start` is a date, or one 15-minute slot when it is
            a timestamp.
        bidding_zones: One zone or a sequence of them. Both by default; the
            columns follow the order given.
        client: A client to fetch with. `None` creates one and closes it before
            returning; a passed client is left open.

    Returns:
        A frame indexed by every quarter-hour of the period, with columns
        `(zone, "up")` and `(zone, "down")` for each zone.

    Raises:
        ValueError: If `start >= end`, a timestamp is not on a 15-minute
            boundary, a time is nonexistent or ambiguous, a string does not
            parse, or a zone is unknown, repeated or missing.
        EnergiDataServiceError: If the service returns an unexpected payload.
        httpx.HTTPStatusError: If the service refuses a request.
        RuntimeError: If a passed `client` is closed.
    """
    return _get(_MFRR_MARGINAL, start, end, bidding_zones, False, client)


def get_imbalance_market_prices(
    start: TimeLike,
    end: TimeLike | None = None,
    bidding_zones: BiddingZone | Sequence[BiddingZone] = BIDDING_ZONES,
    *,
    client: EnergiDataServiceClient | None = None,
) -> ImbalanceMarketPrices:
    """Get the four *ImbalancePrice* frames per bidding zone from one fetch.

    | Property | Value |
    |---|---|
    | Currency and unit | EUR/MWh (direction: `1.0` up, `-1.0` down, `0.0` none) |
    | Resolution | 15 minutes |
    | Format | wide frames per zone, as the matching getters |
    | Zones | `DK1`, `DK2` |
    | Source dataset | *ImbalancePrice* (`TimeUTC`, `PriceArea`, `ImbalancePriceEUR`, `aFRRVWAUpEUR`, `aFRRVWADownEUR`, `aFRRUpMW`, `aFRRDownMW`, `DominatingDirection`, `mFRRMarginalPriceUpEUR`, `mFRRMarginalPriceDownEUR`) |
    | Data from | 2025-03-04 (first record 12:15 UTC) (earlier slots are NaN) |

    Each frame equals what the matching getter returns for the same arguments:
    `imbalance` is `get_imbalance_prices`, `afrr_energy` is
    `get_afrr_energy_prices`, `direction` is `get_imbalance_direction` and
    `mfrr_marginal` is `get_mfrr_marginal_prices`. One request is made per
    `max_span` window instead of four. The accepted difference: a malformed
    field or a refused request fails all four frames at once.

    Args:
        start: First moment of the period. A date means local midnight; a
            naive value is read as Danish local time.
        end: First moment after the period (exclusive). `None` means the whole
            local day when `start` is a date, or one 15-minute slot when it is
            a timestamp.
        bidding_zones: One zone or a sequence of them. Both by default; the
            columns follow the order given. Serves all four frames.
        client: A client to fetch with. `None` creates one and closes it before
            returning; a passed client is left open.

    Returns:
        An `ImbalanceMarketPrices` holding the four frames.

    Raises:
        ValueError: If `start >= end`, a timestamp is not on a 15-minute
            boundary, a time is nonexistent or ambiguous, a string does not
            parse, or a zone is unknown, repeated or missing.
        EnergiDataServiceError: If the service returns an unexpected payload.
        httpx.HTTPStatusError: If the service refuses a request, for any of
            the four frames' fields.
        RuntimeError: If a passed `client` is closed.
    """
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


def main() -> None:
    """Showcase this module's functionality (calls the live API)."""
    start: TimeLike = "2026-09-15"  # a date, a datetime or an ISO 8601 string
    end: TimeLike | None = None  # exclusive; None means the whole day for a date
    bidding_zones: Sequence[BiddingZone] = ["DK1", "DK2"]  # "DK1", "DK2", or both

    prices = get_imbalance_prices(start, end, bidding_zones)

    print(f"{len(prices)} quarter-hours of imbalance prices, EUR/MWh")
    print(prices.tail(4))

    # Up and down activation prices differ; a direction with no activation is NaN.
    bidding_zones = ["DK1"]

    prices = get_afrr_energy_prices(start, end, bidding_zones)

    print("aFRR energy, DK1")
    print(prices.tail(4))

    # A single slot of scheduled-activation mFRR energy prices.
    start = "2026-09-15T23:45"
    bidding_zones = ["DK2", "DK1"]  # the columns follow this order

    prices = get_mfrr_energy_prices(start, end, bidding_zones)

    print("mFRR energy, one slot")
    print(prices)

    # The direction the imbalance price is settled in: 1 up, -1 down, 0 none.
    start = "2026-09-15"
    bidding_zones = ["DK2"]

    direction = get_imbalance_direction(start, end, bidding_zones)

    print("imbalance direction, DK2")
    print(direction.tail(4))

    # The mFRR marginal prices the imbalance price is settled from.
    prices = get_mfrr_marginal_prices(start, end, bidding_zones)

    print("mFRR marginal prices, DK2")
    print(prices.tail(4))

    # All four ImbalancePrice frames from one request.
    frames = get_imbalance_market_prices(start, end, bidding_zones)

    print("imbalance, aFRR, direction and mFRR marginal from one fetch, DK2")
    print(frames.imbalance.tail(2))
    print(frames.afrr_energy.tail(2))
    print(frames.direction.tail(2))
    print(frames.mfrr_marginal.tail(2))


if __name__ == "__main__":
    main()
