import asyncio
import copy
import dataclasses
import re
from collections.abc import Callable, Sequence
from datetime import timedelta
from typing import Any

import httpx
import numpy as np
import pandas as pd
import pytest
from conftest import MarketsService
from pandas.testing import assert_frame_equal

from energydata.energidataservice import (
    EnergiDataServiceClient,
    EnergiDataServiceError,
    ImbalanceMarketPrices,
    _markets,
    balancing,
    get_afrr_energy_prices,
    get_imbalance_direction,
    get_imbalance_market_prices,
    get_imbalance_prices,
    get_mfrr_capacity_prices,
    get_mfrr_energy_prices,
    get_mfrr_marginal_prices,
)
from energydata.utils import BIDDING_ZONES, BiddingZone, TimeLike

CPH = "Europe/Copenhagen"
DAY = "2026-09-15"
LAST = f"{DAY}T23:45"  # the fixture's last quarter, UTC 21:45
type Getter = Callable[..., pd.DataFrame]
ALL_GETTERS = [get_imbalance_prices, get_afrr_energy_prices, get_mfrr_energy_prices]
COLUMNS = [("DK1", "up"), ("DK1", "down"), ("DK2", "up"), ("DK2", "down")]


def _row(frame: pd.DataFrame, local: str) -> list[float]:
    values = frame.loc[pd.Timestamp(local, tz=CPH)].to_numpy(dtype=float)
    return [float(v) for v in values]


def _tz(frame: pd.DataFrame) -> str:
    assert isinstance(frame.index, pd.DatetimeIndex)
    return str(frame.index.tz)


def _quarter(utc: str, zone: str, **fields: float | None) -> dict[str, Any]:
    """An ImbalancePrice record with every aFRR field the market asks for."""
    base: dict[str, Any] = {
        "TimeUTC": utc,
        "PriceArea": zone,
        "ImbalancePriceEUR": 1.0,
        "aFRRUpMW": 1.0,
        "aFRRVWAUpEUR": 10.0,
        "aFRRDownMW": -1.0,
        "aFRRVWADownEUR": 5.0,
    }
    return {**base, **fields}


# --- values on the fixture day ------------------------------------------------


@pytest.mark.parametrize(
    ("getter", "expected"),
    [
        (get_imbalance_prices, [171.04, 171.04, 254.17, 254.17]),
        (get_afrr_energy_prices, [179.52, 86.09, np.nan, 74.79]),
        (get_mfrr_energy_prices, [254.17, 171.04, 254.17, 171.0]),
    ],
)
def test_prices_on_the_fixture_day_equal_the_records(
    markets_service: MarketsService, getter: Getter, expected: list[float]
) -> None:
    with markets_service.client() as client:
        prices = getter(DAY, client=client)

    assert prices.shape == (96, 4)
    assert prices.columns.tolist() == COLUMNS
    assert prices.index[0] == pd.Timestamp(DAY, tz=CPH)
    assert _tz(prices) == CPH
    assert prices.loc[pd.Timestamp(LAST, tz=CPH)].to_numpy() == pytest.approx(
        expected, nan_ok=True
    )
    assert set(prices.dtypes) == {np.dtype("float64")}


def test_imbalance_repeats_its_single_price_in_both_directions(
    markets_service: MarketsService,
) -> None:
    with markets_service.client() as client:
        prices = get_imbalance_prices(DAY, client=client)

    for zone in ("DK1", "DK2"):
        assert prices[(zone, "up")].equals(prices[(zone, "down")])


def test_mfrr_energy_price_is_published_even_without_a_requested_volume(
    markets_service: MarketsService,
) -> None:
    # DK1 23:45 has mFRRSAUpReqMW null (nothing requested) and still a price.
    with markets_service.client() as client:
        prices = get_mfrr_energy_prices(LAST, bidding_zones="DK1", client=client)

    assert _row(prices, LAST) == [254.17, 171.04]


def test_mfrr_energy_keeps_a_zero_price_as_published() -> None:
    records = [
        {
            "TimeUTC": "2026-09-15T21:45:00",
            "PriceArea": "DK1",
            "mFRRSAUpEUR": 0.0,
            "mFRRSADownEUR": 3.0,
        }
    ]
    service = MarketsService({"MfrrEnergyActivationMarket": records})

    with service.client() as client:
        prices = get_mfrr_energy_prices(LAST, bidding_zones="DK1", client=client)

    assert _row(prices, LAST) == [0.0, 3.0]


# --- aFRR: no activation is NaN -----------------------------------------------


def test_afrr_energy_is_nan_for_a_direction_with_zero_activated_volume(
    markets_service: MarketsService,
) -> None:
    # DK2 23:45: aFRRUpMW 0.0 with price 0.0, aFRRDownMW -15.54 with price 74.79.
    with markets_service.client() as client:
        prices = get_afrr_energy_prices(LAST, bidding_zones="DK2", client=client)

    up, down = _row(prices, LAST)
    assert np.isnan(up)
    assert down == 74.79


def test_afrr_energy_masks_each_direction_and_zone_on_its_own_volume() -> None:
    records = [
        _quarter("2026-09-15T21:45:00", "DK1", aFRRDownMW=0.0, aFRRVWADownEUR=0.0),
        _quarter("2026-09-15T21:45:00", "DK2", aFRRUpMW=0.0, aFRRVWAUpEUR=0.0),
    ]
    service = MarketsService({"ImbalancePrice": records})

    with service.client() as client:
        prices = get_afrr_energy_prices(LAST, client=client)

    dk1_up, dk1_down, dk2_up, dk2_down = _row(prices, LAST)
    assert dk1_up == 10.0
    assert np.isnan(dk1_down)
    assert np.isnan(dk2_up)
    assert dk2_down == 5.0


def test_afrr_energy_keeps_the_price_when_the_activated_volume_is_missing() -> None:
    records = [_quarter("2026-09-15T21:45:00", "DK1", aFRRUpMW=None)]
    service = MarketsService({"ImbalancePrice": records})

    with service.client() as client:
        prices = get_afrr_energy_prices(LAST, bidding_zones="DK1", client=client)

    assert _row(prices, LAST) == [10.0, 5.0]


def test_afrr_energy_keeps_a_zero_price_when_volume_was_activated() -> None:
    records = [_quarter("2026-09-15T21:45:00", "DK1", aFRRVWAUpEUR=0.0)]
    service = MarketsService({"ImbalancePrice": records})

    with service.client() as client:
        prices = get_afrr_energy_prices(LAST, bidding_zones="DK1", client=client)

    assert _row(prices, LAST) == [0.0, 5.0]


def test_afrr_energy_null_price_is_nan_whatever_the_volume() -> None:
    records = [_quarter("2026-09-15T21:45:00", "DK1", aFRRVWAUpEUR=None)]
    service = MarketsService({"ImbalancePrice": records})

    with service.client() as client:
        prices = get_afrr_energy_prices(LAST, bidding_zones="DK1", client=client)

    up, down = _row(prices, LAST)
    assert np.isnan(up)
    assert down == 5.0


def test_imbalance_price_is_never_masked_by_the_afrr_volumes(
    markets_service: MarketsService,
) -> None:
    with markets_service.client() as client:
        prices = get_imbalance_prices(LAST, bidding_zones="DK2", client=client)

    assert _row(prices, LAST) == [254.17, 254.17]


# --- nulls --------------------------------------------------------------------


def test_a_null_imbalance_price_is_nan_while_afrr_of_the_same_record_is_not(
    markets_service: MarketsService,
) -> None:
    latest = "2026-10-06T12:00"  # the probe's latest record: price null, DK1 only

    with markets_service.client() as client:
        imbalance = get_imbalance_prices(latest, client=client)
        afrr = get_afrr_energy_prices(latest, client=client)

    assert imbalance.shape == (1, 4)
    assert imbalance.isna().all().all()
    assert _row(afrr, latest)[:2] == [193.6, 73.47]
    assert afrr[[("DK2", "up"), ("DK2", "down")]].isna().all().all()


def test_a_null_mfrr_price_is_nan(markets_service: MarketsService) -> None:
    with markets_service.client() as client:
        prices = get_mfrr_energy_prices("2026-10-06T12:30", client=client)

    assert prices.shape == (1, 4)
    assert prices.isna().all().all()


@pytest.mark.parametrize("getter", ALL_GETTERS)
def test_a_zone_without_records_is_an_all_nan_column_pair(
    markets_service: MarketsService, getter: Getter
) -> None:
    for name, records in markets_service.data.items():
        markets_service.data[name] = [
            r for r in records if r.get("PriceArea", "DK1") == "DK1"
        ]

    with markets_service.client() as client:
        prices = getter(DAY, client=client)

    assert prices.shape == (96, 4)
    assert prices[("DK2", "up")].isna().all()
    assert prices[("DK2", "down")].isna().all()
    assert prices[("DK1", "up")].notna().any()


@pytest.mark.parametrize("getter", ALL_GETTERS)
def test_a_period_before_the_dataset_is_all_nan_and_still_requested(
    markets_service: MarketsService, getter: Getter
) -> None:
    with markets_service.client() as client:
        prices = getter("2025-03-03", client=client)

    assert prices.shape == (96, 4)
    assert prices.isna().all().all()
    assert len(markets_service.requests) == 1


@pytest.mark.parametrize("getter", ALL_GETTERS)
def test_nothing_is_filled_from_a_neighbour(
    markets_service: MarketsService, getter: Getter
) -> None:
    gap = "2026-09-15T21:30:00"
    for name, records in markets_service.data.items():
        markets_service.data[name] = [r for r in records if r.get("TimeUTC") != gap]

    with markets_service.client() as client:
        prices = getter(DAY, client=client)

    assert prices.loc[pd.Timestamp("2026-09-15T23:30", tz=CPH)].isna().all()


# --- request shape ------------------------------------------------------------


def test_imbalance_asks_once_for_its_one_price_field(
    markets_service: MarketsService,
) -> None:
    with markets_service.client() as client:
        get_imbalance_prices(DAY, client=client)

    params = markets_service.params("ImbalancePrice")
    assert params["columns"] == "TimeUTC,PriceArea,ImbalancePriceEUR"
    assert markets_service.filters() == {"PriceArea": ["DK1", "DK2"]}
    assert params["sort"] == "TimeUTC asc"
    assert params["start"] == "2026-09-14T22:00"
    assert params["end"] == "2026-09-15T22:00"


def test_afrr_energy_asks_for_prices_and_the_volumes_that_gate_them(
    markets_service: MarketsService,
) -> None:
    with markets_service.client() as client:
        get_afrr_energy_prices(DAY, client=client)

    params = markets_service.params("ImbalancePrice")
    assert params["columns"] == (
        "TimeUTC,PriceArea,aFRRVWAUpEUR,aFRRVWADownEUR,aFRRUpMW,aFRRDownMW"
    )


def test_mfrr_energy_asks_for_its_dataset_and_two_price_fields(
    markets_service: MarketsService,
) -> None:
    with markets_service.client() as client:
        get_mfrr_energy_prices(DAY, client=client)

    assert markets_service.datasets() == ["MfrrEnergyActivationMarket"]
    params = markets_service.params()
    assert params["columns"] == "TimeUTC,PriceArea,mFRRSAUpEUR,mFRRSADownEUR"
    assert params["sort"] == "TimeUTC asc"


@pytest.mark.parametrize(
    ("zones", "columns"),
    [
        ("DK2", [("DK2", "up"), ("DK2", "down")]),
        (
            ["DK2", "DK1"],
            [("DK2", "up"), ("DK2", "down"), ("DK1", "up"), ("DK1", "down")],
        ),
        (("DK1",), [("DK1", "up"), ("DK1", "down")]),
    ],
)
@pytest.mark.parametrize("getter", ALL_GETTERS)
def test_a_zone_subset_and_its_order_are_kept(
    markets_service: MarketsService,
    getter: Getter,
    zones: BiddingZone | Sequence[BiddingZone],
    columns: list[tuple[str, str]],
) -> None:
    with markets_service.client() as client:
        prices = getter(DAY, bidding_zones=zones, client=client)

    assert prices.columns.tolist() == columns
    assert markets_service.filters()["PriceArea"] == [z for z, _ in columns[::2]]


@pytest.mark.parametrize("zones", ["dk1", "SE3", "DK3", [], ["DK1", "DK1"]])
@pytest.mark.parametrize("getter", ALL_GETTERS)
def test_a_bad_zone_raises_before_any_request(
    markets_service: MarketsService, getter: Getter, zones: str | list[str]
) -> None:
    with markets_service.client() as client, pytest.raises(ValueError):
        getter(DAY, bidding_zones=zones, client=client)

    assert markets_service.requests == []


def test_a_bad_zone_error_names_it(markets_service: MarketsService) -> None:
    with markets_service.client() as client, pytest.raises(ValueError, match="SE3"):
        get_imbalance_prices(
            DAY,
            bidding_zones="SE3",  # type: ignore[arg-type]  # deliberately invalid
            client=client,
        )


# --- period rules -------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "end", "rows"),
    [
        ("2026-03-29", None, 92),
        (DAY, None, 96),
        ("2026-10-25", None, 100),
        (LAST, None, 1),
        (f"{DAY}T23:00", "2026-09-16T00:00", 4),
        (f"{DAY}T23:45", "2026-09-16T00:00", 1),
    ],
)
@pytest.mark.parametrize("getter", ALL_GETTERS)
def test_the_period_gives_every_quarter_hour_and_end_is_exclusive(
    markets_service: MarketsService,
    getter: Getter,
    start: TimeLike,
    end: TimeLike | None,
    rows: int,
) -> None:
    with markets_service.client() as client:
        prices = getter(start, end, client=client)

    assert len(prices) == rows
    assert _tz(prices) == CPH


def test_a_naive_time_is_danish_time(markets_service: MarketsService) -> None:
    with markets_service.client() as client:
        prices = get_imbalance_prices(LAST, client=client)

    assert markets_service.params()["start"] == "2026-09-15T21:45"
    assert prices.index[0].isoformat() == "2026-09-15T23:45:00+02:00"


@pytest.mark.parametrize(
    ("start", "end", "message"),
    [
        (f"{DAY}T00:10", None, "00:10"),
        (f"{DAY}T00:15", f"{DAY}T00:15", "start"),
        ("2026-09-16", DAY, "start"),
        ("2026-03-29T02:15", None, "02:15"),
        ("2026-10-25T02:15", None, "02:15"),
        ("not a date", None, "not a date"),
    ],
)
@pytest.mark.parametrize("getter", ALL_GETTERS)
def test_a_bad_period_raises_naming_the_value_with_no_request(
    markets_service: MarketsService,
    getter: Getter,
    start: str,
    end: str | None,
    message: str,
) -> None:
    with markets_service.client() as client, pytest.raises(ValueError, match=message):
        getter(start, end, client=client)

    assert markets_service.requests == []


def test_an_aware_time_in_the_repeated_hour_picks_one_quarter() -> None:
    service = MarketsService({"ImbalancePrice": []})

    with service.client() as client:
        prices = get_imbalance_prices("2026-10-25T02:15+01:00", client=client)

    assert len(prices) == 1
    assert prices.index[0].isoformat() == "2026-10-25T02:15:00+01:00"


@pytest.mark.parametrize("day", ["2026-03-29", "2026-10-25"])
def test_a_dst_day_has_a_full_nan_shape(day: str) -> None:
    service = MarketsService({"ImbalancePrice": []})

    with service.client() as client:
        prices = get_imbalance_prices(day, client=client)

    assert prices.shape == (92 if day.startswith("2026-03") else 100, 4)
    assert prices.isna().all().all()


def test_a_period_is_split_into_windows_that_give_the_same_frame(
    markets_service: MarketsService,
) -> None:
    with markets_service.client() as whole:
        expected = get_imbalance_prices(DAY, client=whole)
    markets_service.requests.clear()

    with markets_service.client(max_span=timedelta(hours=6)) as split:
        prices = get_imbalance_prices(DAY, client=split)

    assert len(markets_service.requests) == 4
    assert_frame_equal(prices, expected)


def test_records_outside_the_period_are_ignored(
    markets_service: MarketsService,
) -> None:
    extra = {
        "TimeUTC": "2026-09-14T21:45:00",
        "PriceArea": "DK1",
        "ImbalancePriceEUR": 999.0,
    }
    markets_service.respond = lambda _request: httpx.Response(
        200, json={"total": 1, "records": [extra]}
    )

    with markets_service.client() as client:
        prices = get_imbalance_prices(DAY, client=client)

    assert prices.shape == (96, 4)
    assert prices.isna().all().all()


def test_a_duplicate_record_raises_naming_it(markets_service: MarketsService) -> None:
    records = markets_service.data["ImbalancePrice"]
    markets_service.data["ImbalancePrice"] = [*records, records[0]]

    with markets_service.client() as client, pytest.raises(ValueError, match="DK1"):
        get_imbalance_prices(DAY, client=client)


# --- purity and the shared fetch path ------------------------------------------


def test_a_call_is_idempotent(markets_service: MarketsService) -> None:
    with markets_service.client() as client:
        first = get_afrr_energy_prices(DAY, client=client)
        second = get_afrr_energy_prices(DAY, client=client)

    assert_frame_equal(first, second)


def test_the_zone_default_is_not_changed_by_a_call(
    markets_service: MarketsService,
) -> None:
    zones: list[BiddingZone] = ["DK2", "DK1"]
    with markets_service.client() as client:
        get_imbalance_prices(DAY, bidding_zones=zones, client=client)

    assert zones == ["DK2", "DK1"]


def test_a_passed_client_is_left_open_and_reusable(
    markets_service: MarketsService,
) -> None:
    client = markets_service.client()

    get_imbalance_prices(DAY, client=client)

    assert not client.closed
    assert len(get_mfrr_energy_prices(DAY, client=client)) == 96
    client.close()


def test_a_closed_passed_client_raises_without_a_request(
    markets_service: MarketsService,
) -> None:
    client = markets_service.client()
    client.close()

    with pytest.raises(RuntimeError):
        get_imbalance_prices(DAY, client=client)

    assert markets_service.requests == []


class _Owned:
    """Replaces the client class `_markets` creates, remembering each instance."""

    def __init__(self, service: MarketsService) -> None:
        self.service = service
        self.made: list[EnergiDataServiceClient] = []

    def __call__(self) -> EnergiDataServiceClient:
        client = self.service.client()
        self.made.append(client)
        return client


@pytest.mark.parametrize("getter", ALL_GETTERS)
def test_an_owned_client_is_created_and_closed(
    markets_service: MarketsService, monkeypatch: pytest.MonkeyPatch, getter: Getter
) -> None:
    owned = _Owned(markets_service)
    monkeypatch.setattr(_markets, "EnergiDataServiceClient", owned)

    prices = getter(DAY)

    assert prices.shape == (96, 4)
    assert [c.closed for c in owned.made] == [True]


def test_an_owned_client_is_closed_when_the_service_refuses(
    markets_service: MarketsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    owned = _Owned(markets_service)
    monkeypatch.setattr(_markets, "EnergiDataServiceClient", owned)
    markets_service.respond = lambda _r: httpx.Response(400, json={"message": "no"})

    with pytest.raises(httpx.HTTPStatusError):
        get_imbalance_prices(DAY)

    assert [c.closed for c in owned.made] == [True]


def test_a_payload_without_records_raises_and_still_closes_an_owned_client(
    markets_service: MarketsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    owned = _Owned(markets_service)
    monkeypatch.setattr(_markets, "EnergiDataServiceClient", owned)
    markets_service.respond = lambda _r: httpx.Response(200, json={"total": 0})

    with pytest.raises(EnergiDataServiceError):
        get_mfrr_energy_prices(DAY)

    assert [c.closed for c in owned.made] == [True]


@pytest.mark.parametrize("getter", ALL_GETTERS)
def test_a_call_works_inside_a_running_event_loop(
    markets_service: MarketsService, getter: Getter
) -> None:
    with markets_service.client() as client:
        expected = getter(DAY, client=client)

        async def inside() -> pd.DataFrame:
            return getter(DAY, client=client)

        prices = asyncio.run(inside())

    assert_frame_equal(prices, expected)


def test_windows_of_a_long_period_run_concurrently(
    markets_service: MarketsService,
) -> None:
    in_flight = 0
    peak = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        await asyncio.sleep(0.05)
        in_flight -= 1
        return markets_service(request)

    client = EnergiDataServiceClient(
        transport=httpx.MockTransport(handler), max_span=timedelta(days=1)
    )

    with client:
        prices = get_imbalance_prices("2026-09-14", "2026-09-17", client=client)

    assert len(prices) == 288
    assert len(markets_service.requests) == 3
    assert peak > 1


# --- imbalance direction and mFRR marginal prices -------------------------------


def _fixture_quarter(markets_service: MarketsService, zone: str) -> dict[str, Any]:
    (record,) = [
        r
        for r in markets_service.data["ImbalancePrice"]
        if r["TimeUTC"] == "2026-09-15T21:45:00" and r["PriceArea"] == zone
    ]
    return record


def test_imbalance_direction_on_the_fixture_day_equals_the_records(
    markets_service: MarketsService,
) -> None:
    with markets_service.client() as client:
        direction = get_imbalance_direction(DAY, client=client)

    assert direction.shape == (96, 2)
    assert direction.columns.tolist() == ["DK1", "DK2"]
    assert direction.index[0] == pd.Timestamp(DAY, tz=CPH)
    assert _tz(direction) == CPH
    assert set(direction.dtypes) == {np.dtype("float64")}
    assert _row(direction, LAST) == [
        float(_fixture_quarter(markets_service, zone)["DominatingDirection"])
        for zone in ("DK1", "DK2")
    ]
    assert set(np.unique(direction.to_numpy())) <= {-1.0, 0.0, 1.0}


def test_mfrr_marginal_prices_on_the_fixture_day_equal_the_records(
    markets_service: MarketsService,
) -> None:
    with markets_service.client() as client:
        prices = get_mfrr_marginal_prices(DAY, client=client)

    assert prices.shape == (96, 4)
    assert prices.columns.tolist() == COLUMNS
    assert _tz(prices) == CPH
    assert set(prices.dtypes) == {np.dtype("float64")}
    expected = [
        _fixture_quarter(markets_service, zone)[field]
        for zone in ("DK1", "DK2")
        for field in ("mFRRMarginalPriceUpEUR", "mFRRMarginalPriceDownEUR")
    ]
    assert _row(prices, LAST) == expected


@pytest.mark.parametrize(
    ("published", "expected"), [(1, 1.0), (-1, -1.0), (0, 0.0), (None, None)]
)
def test_imbalance_direction_is_as_published_and_nan_when_null(
    published: int | None, expected: float | None
) -> None:
    records = [
        _quarter("2026-09-15T21:45:00", "DK2", DominatingDirection=published),
    ]
    service = MarketsService({"ImbalancePrice": records})

    with service.client() as client:
        direction = get_imbalance_direction(LAST, bidding_zones="DK2", client=client)

    (value,) = _row(direction, LAST)
    if expected is None:
        assert np.isnan(value)
    else:
        assert value == expected


def test_imbalance_direction_columns_follow_the_zones_given(
    markets_service: MarketsService,
) -> None:
    with markets_service.client() as client:
        direction = get_imbalance_direction(
            DAY, bidding_zones=["DK2", "DK1"], client=client
        )
        one = get_imbalance_direction(DAY, bidding_zones="DK2", client=client)

    assert direction.columns.tolist() == ["DK2", "DK1"]
    assert one.columns.tolist() == ["DK2"]
    assert one["DK2"].equals(direction["DK2"])


def test_mfrr_marginal_prices_are_not_masked_and_keep_zero_and_null() -> None:
    records = [
        _quarter(
            "2026-09-15T21:30:00",
            "DK2",
            aFRRUpMW=0.0,
            mFRRMarginalPriceUpEUR=0.0,
            mFRRMarginalPriceDownEUR=-12.5,
        ),
        _quarter(
            "2026-09-15T21:45:00",
            "DK2",
            mFRRMarginalPriceUpEUR=None,
            mFRRMarginalPriceDownEUR=40.0,
        ),
    ]
    service = MarketsService({"ImbalancePrice": records})

    with service.client() as client:
        prices = get_mfrr_marginal_prices(
            f"{DAY}T23:30", "2026-09-16", bidding_zones="DK2", client=client
        )

    assert _row(prices, f"{DAY}T23:30") == [0.0, -12.5]
    up, down = _row(prices, LAST)
    assert np.isnan(up)
    assert down == 40.0


def test_mfrr_marginal_prices_differ_from_the_scheduled_activation_prices() -> None:
    imbalance = [
        _quarter(
            "2026-09-15T21:45:00",
            "DK1",
            mFRRMarginalPriceUpEUR=300.0,
            mFRRMarginalPriceDownEUR=20.0,
        )
    ]
    scheduled = [
        {
            "TimeUTC": "2026-09-15T21:45:00",
            "PriceArea": "DK1",
            "mFRRSAUpEUR": 250.0,
            "mFRRSADownEUR": 30.0,
        }
    ]
    service = MarketsService(
        {"ImbalancePrice": imbalance, "MfrrEnergyActivationMarket": scheduled}
    )

    with service.client() as client:
        marginal = get_mfrr_marginal_prices(LAST, bidding_zones="DK1", client=client)
        energy = get_mfrr_energy_prices(LAST, bidding_zones="DK1", client=client)

    assert _row(marginal, LAST) == [300.0, 20.0]
    assert _row(energy, LAST) == [250.0, 30.0]


@pytest.mark.parametrize(
    ("getter", "fields"),
    [
        (get_imbalance_direction, ["DominatingDirection"]),
        (
            get_mfrr_marginal_prices,
            ["mFRRMarginalPriceUpEUR", "mFRRMarginalPriceDownEUR"],
        ),
    ],
)
def test_new_getters_request_only_their_fields_from_imbalance_price(
    markets_service: MarketsService, getter: Getter, fields: list[str]
) -> None:
    with markets_service.client() as client:
        getter(DAY, bidding_zones="DK2", client=client)

    assert markets_service.datasets() == ["ImbalancePrice"]
    params = markets_service.params()
    assert params["columns"].split(",") == ["TimeUTC", "PriceArea", *fields]
    assert markets_service.filters() == {"PriceArea": ["DK2"]}


@pytest.mark.parametrize("getter", [get_imbalance_direction, get_mfrr_marginal_prices])
def test_new_getters_are_nan_before_the_dataset_starts(getter: Getter) -> None:
    service = MarketsService({"ImbalancePrice": []})

    with service.client() as client:
        frame = getter("2024-01-01", client=client)

    assert len(frame) == 96
    assert frame.isna().all().all()
    assert set(frame.dtypes) == {np.dtype("float64")}


@pytest.mark.parametrize("getter", [get_imbalance_direction, get_mfrr_marginal_prices])
def test_new_getters_refuse_what_the_other_balancing_getters_refuse(
    getter: Getter,
) -> None:
    with pytest.raises(ValueError, match="DK3"):
        getter(DAY, bidding_zones="DK3")  # type: ignore[arg-type]  # the refusal under test
    with pytest.raises(ValueError):
        getter("2026-09-16", "2026-09-15")
    with pytest.raises(ValueError):
        getter(f"{DAY}T23:50")


# --- get_imbalance_market_prices ----------------------------------------------

type Zones = BiddingZone | Sequence[BiddingZone]
_FIELDS = {
    "TimeUTC",
    "PriceArea",
    "ImbalancePriceEUR",
    "aFRRUpMW",
    "aFRRDownMW",
    "aFRRVWAUpEUR",
    "aFRRVWADownEUR",
    "DominatingDirection",
    "mFRRMarginalPriceUpEUR",
    "mFRRMarginalPriceDownEUR",
}


def _full_quarter(utc: str, zone: str, **fields: float | None) -> dict[str, Any]:
    """An ImbalancePrice record carrying all ten fields the shared fetch asks for."""
    base: dict[str, Any] = {
        "DominatingDirection": 1,
        "mFRRMarginalPriceUpEUR": 20.0,
        "mFRRMarginalPriceDownEUR": 3.0,
    }
    return _quarter(utc, zone, **{**base, **fields})


def _assert_matches(
    service: MarketsService,
    start: TimeLike,
    end: TimeLike | None = None,
    zones: Zones = BIDDING_ZONES,
) -> ImbalanceMarketPrices:
    """Call the new function and the four getters on one client; compare each."""
    with service.client() as client:
        result = get_imbalance_market_prices(start, end, zones, client=client)
        assert_frame_equal(
            result.imbalance, get_imbalance_prices(start, end, zones, client=client)
        )
        assert_frame_equal(
            result.afrr_energy,
            get_afrr_energy_prices(start, end, zones, client=client),
        )
        assert_frame_equal(
            result.direction, get_imbalance_direction(start, end, zones, client=client)
        )
        assert_frame_equal(
            result.mfrr_marginal,
            get_mfrr_marginal_prices(start, end, zones, client=client),
        )
    return result


def _frames(result: ImbalanceMarketPrices) -> list[pd.DataFrame]:
    return [
        result.imbalance,
        result.afrr_energy,
        result.direction,
        result.mfrr_marginal,
    ]


def test_market_prices_equal_the_four_getters_on_the_fixture_day(
    markets_service: MarketsService,
) -> None:
    result = _assert_matches(markets_service, DAY)

    assert [len(f) for f in _frames(result)] == [96] * 4


def test_market_prices_equal_the_four_getters_over_several_days(
    markets_service: MarketsService,
) -> None:
    result = _assert_matches(markets_service, "2026-09-15", "2026-10-07")

    assert [len(f) for f in _frames(result)] == [22 * 96] * 4


@pytest.mark.parametrize("zones", ["DK2", ["DK2", "DK1"], ("DK1",), ["DK1", "DK2"]])
def test_market_prices_keep_the_zone_subset_and_order(
    markets_service: MarketsService, zones: Zones
) -> None:
    result = _assert_matches(markets_service, DAY, None, zones)

    expected = [zones] if isinstance(zones, str) else list(zones)
    assert result.direction.columns.tolist() == expected
    assert not isinstance(result.direction.columns, pd.MultiIndex)
    assert result.imbalance.columns.get_level_values(0).unique().tolist() == expected


def test_market_prices_end_none_gives_a_day_for_a_date_and_a_slot_for_a_time(
    markets_service: MarketsService,
) -> None:
    day = _assert_matches(markets_service, DAY)
    slot = _assert_matches(markets_service, LAST)

    assert [len(f) for f in _frames(day)] == [96] * 4
    assert [len(f) for f in _frames(slot)] == [1] * 4


@pytest.mark.parametrize(
    ("day", "next_day", "rows"),
    [("2026-03-29", "2026-03-30", 92), ("2026-10-25", "2026-10-26", 100)],
)
def test_market_prices_on_a_clock_change_day_are_all_nan_and_full_shape(
    day: str, next_day: str, rows: int
) -> None:
    service = MarketsService({"ImbalancePrice": []})

    result = _assert_matches(service, day, next_day)

    assert [len(f) for f in _frames(result)] == [rows] * 4
    assert all(f.isna().all().all() for f in _frames(result))


def test_market_prices_put_a_repeated_autumn_hour_record_where_the_getters_do() -> None:
    records = [
        _full_quarter("2026-10-24T22:15:00", "DK2", ImbalancePriceEUR=11.0),
        _full_quarter("2026-10-25T00:15:00", "DK2", ImbalancePriceEUR=22.0),
        _full_quarter("2026-10-25T01:15:00", "DK2", ImbalancePriceEUR=33.0),
    ]
    service = MarketsService({"ImbalancePrice": records})

    result = _assert_matches(service, "2026-10-25", "2026-10-26")

    assert len(result.imbalance) == 100
    assert result.imbalance[("DK2", "up")].dropna().tolist() == [11.0, 22.0, 33.0]
    assert result.imbalance[("DK1", "up")].isna().all()


def test_market_prices_before_the_dataset_are_nan_and_still_requested() -> None:
    service = MarketsService({"ImbalancePrice": []})

    result = _assert_matches(service, "2025-03-03")

    assert all(f.isna().all().all() for f in _frames(result))
    assert len(service.requests) > 0


def test_market_prices_across_the_dataset_start_are_nan_before_and_valued_after() -> (
    None
):
    records = [_full_quarter("2025-03-04T10:00:00", "DK2")]
    service = MarketsService({"ImbalancePrice": records})

    result = _assert_matches(service, "2025-03-03", "2025-03-05")

    assert len(result.imbalance) == 192
    assert result.imbalance.iloc[0].isna().all()
    assert result.imbalance[("DK2", "up")].notna().sum() == 1


def test_market_prices_afrr_gate_masks_only_the_afrr_frame_per_zone() -> None:
    slot = "2026-09-15T21:30:00"
    records = [
        _full_quarter(slot, "DK1", aFRRUpMW=0.0),
        _full_quarter(slot, "DK2", aFRRDownMW=0.0),
    ]
    service = MarketsService({"ImbalancePrice": records})

    result = _assert_matches(service, DAY)

    assert np.isnan(_row(result.afrr_energy, "2026-09-15T23:30")).tolist() == [
        True,
        False,
        False,
        True,
    ]
    assert _row(result.imbalance, "2026-09-15T23:30") == [1.0] * 4
    assert _row(result.direction, "2026-09-15T23:30") == [1.0, 1.0]
    assert _row(result.mfrr_marginal, "2026-09-15T23:30") == [20.0, 3.0, 20.0, 3.0]


def test_market_prices_afrr_gate_on_the_fixture_zero_volume_quarter(
    markets_service: MarketsService,
) -> None:
    result = _assert_matches(markets_service, DAY)

    zero = [
        z
        for z in ("DK1", "DK2")
        if _fixture_quarter(markets_service, z)["aFRRUpMW"] == 0
    ]
    for zone in zero:
        assert np.isnan(_row(result.afrr_energy, LAST)[COLUMNS.index((zone, "up"))])
        assert not np.isnan(_row(result.imbalance, LAST)[COLUMNS.index((zone, "up"))])


def test_market_prices_leave_afrr_unmasked_where_the_volume_is_null() -> None:
    records = [
        _full_quarter("2026-09-15T21:30:00", "DK1", aFRRUpMW=None),
        _full_quarter(
            "2026-09-15T21:30:00", "DK2", ImbalancePriceEUR=None, aFRRDownMW=None
        ),
    ]
    service = MarketsService({"ImbalancePrice": records})

    result = _assert_matches(service, DAY)

    assert _row(result.afrr_energy, "2026-09-15T23:30") == [10.0, 5.0, 10.0, 5.0]
    assert np.isnan(_row(result.imbalance, "2026-09-15T23:30")).tolist() == [
        False,
        False,
        True,
        True,
    ]


def test_market_prices_keep_negative_zero_and_large_values_as_the_getters_do() -> None:
    records = [
        _full_quarter("2026-09-15T21:15:00", "DK1", ImbalancePriceEUR=-50.0),
        _full_quarter("2026-09-15T21:30:00", "DK1", ImbalancePriceEUR=0.0),
        _full_quarter("2026-09-15T21:45:00", "DK1", ImbalancePriceEUR=1e9),
    ]
    service = MarketsService({"ImbalancePrice": records})

    result = _assert_matches(service, DAY, None, "DK1")

    assert result.imbalance[("DK1", "up")].dropna().tolist() == [-50.0, 0.0, 1e9]


def test_market_prices_with_records_for_one_zone_keep_both_zones_as_columns() -> None:
    service = MarketsService(
        {"ImbalancePrice": [_full_quarter("2026-09-15T21:30:00", "DK2")]}
    )

    result = _assert_matches(service, DAY)

    assert result.direction.columns.tolist() == ["DK1", "DK2"]
    assert result.direction["DK1"].isna().all()
    assert result.imbalance.columns.tolist() == COLUMNS


# --- request shape ---


@pytest.mark.parametrize("zones", [None, ["DK2"]])
def test_market_prices_make_one_request_with_the_ten_fields(
    markets_service: MarketsService, zones: Zones | None
) -> None:
    with markets_service.client() as client:
        if zones is None:
            get_imbalance_market_prices(DAY, client=client)
        else:
            get_imbalance_market_prices(DAY, bidding_zones=zones, client=client)

    assert markets_service.datasets() == ["ImbalancePrice"]
    columns = markets_service.params()["columns"].split(",")
    assert columns[:2] == ["TimeUTC", "PriceArea"]
    assert len(columns) == len(set(columns)) == len(_FIELDS)
    assert set(columns) == _FIELDS
    assert markets_service.filters() == {"PriceArea": zones or ["DK1", "DK2"]}


def test_market_prices_make_one_request_per_window_not_per_market(
    markets_service: MarketsService,
) -> None:
    with markets_service.client() as whole:
        expected = get_imbalance_market_prices(DAY, client=whole)
    markets_service.requests.clear()

    with markets_service.client(max_span=timedelta(hours=6)) as split:
        result = get_imbalance_market_prices(DAY, client=split)

    assert markets_service.datasets() == ["ImbalancePrice"] * 4
    for got, want in zip(_frames(result), _frames(expected), strict=True):
        assert_frame_equal(got, want)


def test_market_prices_for_exactly_max_span_use_one_request_and_one_slot_more_two(
    markets_service: MarketsService,
) -> None:
    with markets_service.client(max_span=timedelta(hours=6)) as client:
        get_imbalance_market_prices(f"{DAY}T00:00", f"{DAY}T06:00", client=client)
        assert len(markets_service.requests) == 1
        markets_service.requests.clear()
        get_imbalance_market_prices(f"{DAY}T00:00", f"{DAY}T06:15", client=client)
        assert len(markets_service.requests) == 2


def test_market_prices_for_one_slot_give_one_row_and_one_request(
    markets_service: MarketsService,
) -> None:
    result = _assert_matches(markets_service, LAST)

    assert [len(f) for f in _frames(result)] == [1] * 4


def test_single_market_requests_do_not_repeat_columns(
    markets_service: MarketsService,
) -> None:
    with markets_service.client() as client:
        get_mfrr_capacity_prices(DAY, include_volumes=True, client=client)
        get_imbalance_prices(DAY, client=client)

    for request in markets_service.requests:
        columns = request.url.params["columns"].split(",")
        assert len(columns) == len(set(columns))


# --- result type ---


def test_market_prices_result_is_a_frozen_dataclass_with_ordered_fields(
    markets_service: MarketsService,
) -> None:
    with markets_service.client() as client:
        result = get_imbalance_market_prices(DAY, client=client)
        other = get_imbalance_market_prices(DAY, client=client)

    assert isinstance(result, ImbalanceMarketPrices)
    assert [f.name for f in dataclasses.fields(ImbalanceMarketPrices)] == [
        "imbalance",
        "afrr_energy",
        "direction",
        "mfrr_marginal",
    ]
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.imbalance = result.direction  # type: ignore[misc]  # frozen under test
    assert result == result  # noqa: PLR0124 - identity equality must not raise
    assert result != other


def test_market_prices_names_are_the_balancing_objects() -> None:
    assert ImbalanceMarketPrices is balancing.ImbalanceMarketPrices
    assert get_imbalance_market_prices is balancing.get_imbalance_market_prices


# --- input validation ---


@pytest.mark.parametrize(
    ("kwargs"),
    [
        {"start": "2026-09-16", "end": "2026-09-15"},
        {"start": DAY, "end": DAY},
        {"start": f"{DAY}T10:07"},
        {"start": "not-a-date"},
        {"start": "2026-03-29T02:30"},
        {"start": DAY, "bidding_zones": "DK3"},
        {"start": DAY, "bidding_zones": ["DK1", "DK1"]},
        {"start": DAY, "bidding_zones": []},
    ],
)
def test_market_prices_refuse_what_the_getters_refuse_before_any_request(
    markets_service: MarketsService, kwargs: dict[str, Any]
) -> None:
    with pytest.raises(ValueError) as expected:
        get_imbalance_prices(**kwargs)
    markets_service.requests.clear()

    with pytest.raises(ValueError, match=re.escape(str(expected.value))):
        get_imbalance_market_prices(**kwargs)

    assert markets_service.requests == []


def test_market_prices_refuse_a_non_zone_like_the_getter(
    markets_service: MarketsService,
) -> None:
    zones: Any = 5
    with pytest.raises((ValueError, TypeError)) as expected:
        get_imbalance_prices(DAY, bidding_zones=zones)

    with pytest.raises(type(expected.value)):
        get_imbalance_market_prices(DAY, bidding_zones=zones)

    assert markets_service.requests == []


# --- client ownership ---


def test_market_prices_owned_client_is_made_and_closed_once(
    markets_service: MarketsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    owned = _Owned(markets_service)
    monkeypatch.setattr(_markets, "EnergiDataServiceClient", owned)

    result = get_imbalance_market_prices(DAY)

    assert len(result.imbalance) == 96
    assert [c.closed for c in owned.made] == [True]
    assert len(markets_service.requests) == 1


def test_market_prices_passed_client_is_left_open_and_reusable(
    markets_service: MarketsService,
) -> None:
    client = markets_service.client()

    get_imbalance_market_prices(DAY, client=client)

    assert not client.closed
    assert len(get_imbalance_market_prices(DAY, client=client).imbalance) == 96
    client.close()


def test_market_prices_closed_passed_client_raises_without_a_request(
    markets_service: MarketsService,
) -> None:
    client = markets_service.client()
    client.close()

    with pytest.raises(RuntimeError):
        get_imbalance_market_prices(DAY, client=client)

    assert markets_service.requests == []


# --- failures ---


def test_market_prices_fail_with_a_400_and_close_the_owned_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = MarketsService(
        {"ImbalancePrice": [_quarter("2026-09-15T21:30:00", "DK1")]}
    )
    owned = _Owned(service)
    monkeypatch.setattr(_markets, "EnergiDataServiceClient", owned)

    with pytest.raises(httpx.HTTPStatusError) as caught:
        get_imbalance_market_prices(DAY)

    assert caught.value.response.status_code == 400
    assert [c.closed for c in owned.made] == [True]


@pytest.mark.parametrize(
    "payload",
    [{}, {"total": 1, "records": [5]}, {"total": 3, "records": []}],
)
def test_market_prices_raise_on_a_malformed_payload_and_close_the_owned_client(
    markets_service: MarketsService,
    monkeypatch: pytest.MonkeyPatch,
    payload: dict[str, Any],
) -> None:
    owned = _Owned(markets_service)
    monkeypatch.setattr(_markets, "EnergiDataServiceClient", owned)
    markets_service.respond = lambda _r: httpx.Response(200, json=payload)

    with pytest.raises(EnergiDataServiceError):
        get_imbalance_market_prices(DAY)

    assert [c.closed for c in owned.made] == [True]


def test_market_prices_one_failing_window_fails_the_call_and_closes_the_client(
    markets_service: MarketsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    made: list[EnergiDataServiceClient] = []

    def make() -> EnergiDataServiceClient:
        client = markets_service.client(max_span=timedelta(hours=6))
        made.append(client)
        return client

    monkeypatch.setattr(_markets, "EnergiDataServiceClient", make)
    markets_service.respond = lambda r: (
        httpx.Response(400, json={"message": "no"})
        if r.url.params["start"] == "2026-09-15T10:00"
        else None
    )

    with pytest.raises(httpx.HTTPStatusError):
        get_imbalance_market_prices(DAY)

    assert [c.closed for c in made] == [True]


# --- purity ---


def test_market_prices_do_not_mutate_the_records_and_repeat_exactly(
    markets_service: MarketsService,
) -> None:
    before = copy.deepcopy(markets_service.data)

    with markets_service.client() as client:
        first = get_imbalance_market_prices(DAY, client=client)
        second = get_imbalance_market_prices(DAY, client=client)

    assert markets_service.data == before
    for a, b in zip(_frames(first), _frames(second), strict=True):
        assert_frame_equal(a, b)


# --- the private shared path ---


def test_get_many_refuses_markets_of_two_datasets_before_any_client_or_request(
    markets_service: MarketsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    made: list[object] = []

    def make() -> EnergiDataServiceClient:
        made.append(1)
        return markets_service.client()

    monkeypatch.setattr(_markets, "EnergiDataServiceClient", make)

    with pytest.raises(ValueError, match="dataset"):
        _markets._get_many(
            [balancing._IMBALANCE, balancing._MFRR_ENERGY], DAY, None, None, False, None
        )

    assert made == []
    assert markets_service.requests == []


def test_get_many_refuses_an_empty_list_first_even_with_bad_period_and_zones(
    markets_service: MarketsService,
) -> None:
    with pytest.raises(ValueError, match="at least one market"):
        _markets._get_many([], "bad", None, "DK9", False, None)  # type: ignore[arg-type]  # refusal under test

    assert markets_service.requests == []


def test_get_many_reports_incompatibility_before_a_zone_error(
    markets_service: MarketsService,
) -> None:
    with pytest.raises(ValueError, match="markets differ"):
        _markets._get_many(
            [balancing._IMBALANCE, balancing._MFRR_ENERGY],
            DAY,
            None,
            "DK9",  # type: ignore[arg-type]  # the refusal under test
            False,
            None,
        )

    assert markets_service.requests == []


@pytest.mark.parametrize(
    ("name", "other"),
    [
        ("dataset", "Other"),
        ("time_field", "HourUTC"),
        ("resolution", timedelta(hours=1)),
        ("zoned", False),
        ("area", "DK1"),
        ("extra_filters", {"ProductName": ["x"]}),
        ("block_hours", 4),
    ],
)
def test_check_compatible_names_each_differing_shared_fact(
    name: str, other: object
) -> None:
    differing = dataclasses.replace(balancing._IMBALANCE, **{name: other})  # type: ignore[arg-type]  # field chosen by name

    with pytest.raises(ValueError, match=f"markets differ in {name}"):
        _markets._check_compatible([balancing._IMBALANCE, differing])


@pytest.mark.parametrize("name", ["fields", "volume_fields", "activation_fields"])
def test_check_compatible_allows_differing_field_maps(name: str) -> None:
    differing = dataclasses.replace(balancing._IMBALANCE, **{name: {"up": "X"}})  # type: ignore[arg-type]  # field chosen by name

    _markets._check_compatible([balancing._IMBALANCE, differing])


def test_shaping_does_not_mutate_the_fetched_records_or_depend_on_order(
    markets_service: MarketsService,
) -> None:
    markets = [
        balancing._IMBALANCE,
        balancing._AFRR_ENERGY,
        balancing._DIRECTION,
        balancing._MFRR_MARGINAL,
    ]
    with markets_service.client() as client:
        records, index, zones = _markets._fetch(markets, DAY, None, None, False, client)
        before = copy.deepcopy(records)
        first = [_markets._shape(m, records, index, zones, False) for m in markets]
        second = [
            _markets._shape(m, records, index, zones, False) for m in reversed(markets)
        ]

    assert records == before
    for a, b in zip(first, reversed(second), strict=True):
        assert_frame_equal(a, b)
