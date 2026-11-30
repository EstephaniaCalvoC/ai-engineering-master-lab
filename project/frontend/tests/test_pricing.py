from decimal import Decimal

import pytest

from pricing import format_usd, min_weeks_by_capacity, price_estimate


def member(role="dev", hours=100.0, rate=40.0, count=1, part_time=False):
    return {
        "role": role,
        "hours": hours,
        "rate": rate,
        "count": count,
        "part_time": part_time,
    }


def test_contingency_uses_the_rate_weighted_by_hours():
    team = [member(hours=190, rate=40), member("architect", hours=10, rate=120)]

    price = price_estimate(team, 10, [])

    assert price["labor"] == Decimal("8800.00")
    # 20 hours at 44, not at the simple average of 80
    assert price["contingency"] == Decimal("880.00")
    assert price["total"] == Decimal("9680.00")


def test_contingency_does_not_apply_to_other_costs():
    price = price_estimate([member()], 50, [{"amount": 1000}])

    assert price["contingency"] == Decimal("2000.00")
    assert price["total"] == Decimal("7000.00")


def test_lines_are_rounded_to_cents_and_the_total_adds_them():
    team = [member(hours=0.5, rate=0.01), member("qa", hours=0.5, rate=0.01)]

    price = price_estimate(team, 50, [{"amount": 0.1}, {"amount": 0.2}])

    # Each role: 0.005 rounds up to 0.01
    assert price["labor"] == Decimal("0.02")
    assert price["contingency"] == Decimal("0.01")
    assert price["other"] == Decimal("0.30")
    assert price["total"] == Decimal("0.33")


def test_missing_rate_is_never_counted_as_zero():
    price = price_estimate([member(), member("qa", rate=None)], 10, [{"amount": 5}])

    assert price["missing_rates"] == ["qa"]
    assert (price["labor"], price["contingency"], price["total"]) == (None, None, None)
    assert price["other"] == Decimal("5.00")


def test_a_rate_of_zero_is_a_set_rate():
    price = price_estimate([member(rate=0)], 10, [])

    assert price["missing_rates"] == []
    assert price["total"] == Decimal("0.00")


@pytest.mark.parametrize(
    ("hours", "count", "part_time", "percent", "weeks"),
    [
        (480, 1, False, 15, 14),  # 552 hours: 13.8 weeks
        (480, 2, False, 15, 7),
        (480, 1, True, 15, 28),
        (40, 1, False, 0, 1),  # an exact fit adds no week
        (400, 1, False, 10, 11),  # exactly 440 hours, with no float error
    ],
)
def test_min_weeks_by_capacity(hours, count, part_time, percent, weeks):
    team = [member(hours=hours, count=count, part_time=part_time)]

    assert min_weeks_by_capacity(team, percent) == (weeks, "dev")


def test_capacity_is_set_by_the_busiest_role():
    team = [member(hours=80), member("qa", hours=60, part_time=True)]

    assert min_weeks_by_capacity(team, 0) == (3, "qa")


def test_no_hours_have_no_capacity_limit():
    assert min_weeks_by_capacity([member(hours=0)], 10) is None


def test_format_usd():
    assert format_usd(Decimal("1234567.5")) == "USD 1,234,567.50"
