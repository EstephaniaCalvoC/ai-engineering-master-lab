"""Price and capacity calculations of an estimate, in US dollars. No Streamlit code.

Money is calculated with Decimal. Prices are set by the user and never leave the
frontend.
"""

import math
from decimal import ROUND_HALF_UP, Decimal

# Hours a person works in a week, used for the lowest number of weeks a team needs
FULL_TIME_WEEKLY_HOURS = 40
PART_TIME_WEEKLY_HOURS = 20

CENT = Decimal("0.01")


def to_decimal(value: float) -> Decimal:
    # Through str, so 0.1 stays 0.1 instead of its binary approximation
    return Decimal(str(value))


def to_money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def format_usd(value: Decimal) -> str:
    # "USD" rather than "$": Streamlit reads a pair of dollar signs as a formula
    return f"USD {value:,.2f}"


def price_estimate(team: list[dict], percent: float, other_costs: list[dict]) -> dict:
    """The price lines and the total.

    `team` entries need role, hours and rate. A rate of None is a rate not set yet: it is
    never counted as 0, so labor, contingency and total are None until every role with
    hours has a rate. Each line is rounded to cents, and the total adds the rounded
    lines. Contingency applies to labor only, which prices its hours at the average
    rate weighted by hours.
    """
    role_costs = {
        member["role"]: None
        if member["rate"] is None
        else to_money(to_decimal(member["hours"]) * to_decimal(member["rate"]))
        for member in team
    }
    missing = [
        member["role"]
        for member in team
        if member["rate"] is None and member["hours"] > 0
    ]
    other = sum(
        (to_money(to_decimal(cost["amount"])) for cost in other_costs), Decimal("0.00")
    )
    labor = contingency = total = None
    if not missing:
        labor = sum(
            (cost for cost in role_costs.values() if cost is not None), Decimal("0.00")
        )
        contingency = to_money(labor * to_decimal(percent) / 100)
        total = labor + contingency + other
    return {
        "role_costs": role_costs,
        "labor": labor,
        "contingency": contingency,
        "other": other,
        "total": total,
        "missing_rates": missing,
    }


def min_weeks_by_capacity(team: list[dict], percent: float) -> tuple[int, str] | None:
    """The fewest weeks in which the busiest role can do its hours plus contingency.

    Returns (weeks, that role), or None when there are no hours. It is a lower limit:
    it ignores dependencies between tasks, meetings and holidays.
    """
    busiest = None
    for member in team:
        weekly = member["count"] * (
            PART_TIME_WEEKLY_HOURS if member["part_time"] else FULL_TIME_WEEKLY_HOURS
        )
        hours = to_decimal(member["hours"]) * (100 + to_decimal(percent)) / 100
        weeks = math.ceil(hours / weekly)
        if weeks and (busiest is None or weeks > busiest[0]):
            busiest = (weeks, member["role"])
    return busiest
