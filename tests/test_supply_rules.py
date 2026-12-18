"""Unit test plan: SupplyConsumptionRule.amount_for() (how many supplies an order uses)."""
import pytest

from catalog.models import SupplyConsumptionRule
from dashboard.forms import SupplyRuleForm


def per_item(units_per_supply):
    return SupplyConsumptionRule(basis="PER_ITEM", quantity=1, units_per_supply=units_per_supply)


@pytest.mark.parametrize("units, size, expected", [
    (45, 20, 3),    # normal input
    (20, 20, 1),    # boundary: exactly one full baggy
    (21, 20, 2),    # boundary: just over one baggy
    (200, 20, 10),  # Q-COR-04
    (4, 1, 4),      # "1 per item" rule
])
def test_baggies_needed(units, size, expected):
    assert per_item(size).amount_for({1: units}) == expected


def test_negative_units_are_refused():
    with pytest.raises(ValueError, match="units must be at least 1"):
        per_item(20).amount_for({1: -5})


def test_zero_units_per_supply_is_refused():
    with pytest.raises(ValueError, match="units per supply must be at least 1"):
        per_item(0).amount_for({1: 10})


def test_supply_rule_form_refuses_zero_units_per_supply(company):
    form = SupplyRuleForm(data={"basis": "PER_ITEM", "quantity": 1, "units_per_supply": 0}, company=company)
    assert not form.is_valid()
    assert "units_per_supply" in form.errors
