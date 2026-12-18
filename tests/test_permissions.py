"""Owner-controlled Employee permissions (add products, edit products, record restocks)."""
import pytest
from django.contrib.auth.models import User
from django.urls import reverse

from accounts.models import Company, Membership
from catalog.models import Item
from ledger.models import current_count
from ledger.services import set_opening_balance

import secrets

TEST_PASSWORD = secrets.token_urlsafe(12)  # random each run; these test accounts are deleted after the tests


@pytest.fixture
def item(company):
    i = Item.objects.create(company=company, name="Lavender", sku="LAV", low_stock_limit=10)
    set_opening_balance(i, 5)
    return i


def _turn_off(user, *perms):
    m = user.membership
    for p in perms:
        setattr(m, p, False)
    m.save()


def test_new_employees_start_with_everything_on(employee):
    m = employee.membership
    assert m.may_add and m.may_edit and m.may_restock


def test_owner_is_always_allowed_even_if_switches_are_off(owner):
    _turn_off(owner, *Membership.PERMISSIONS)
    m = Membership.objects.get(user=owner)
    assert m.may_add and m.may_edit and m.may_restock


def test_unknown_permission_is_rejected(employee):
    with pytest.raises(ValueError):
        employee.membership.allows("can_delete_everything")


def test_employee_blocked_from_adding_when_turned_off(client, employee, company):
    _turn_off(employee, "can_add_items")
    client.force_login(employee)
    assert client.get(reverse("item_add")).status_code == 403
    r = client.post(reverse("item_add"), {"kind": Item.PRODUCT, "name": "Sneaky", "sku": "SNK", "start_quantity": 1})
    assert r.status_code == 403
    assert not Item.objects.filter(sku="SNK").exists()


def test_employee_blocked_from_editing_when_turned_off(client, employee, item):
    _turn_off(employee, "can_edit_items")
    client.force_login(employee)
    r = client.post(reverse("item_edit", args=[item.pk]), {"name": "Changed", "sku": "LAV"})
    assert r.status_code == 403
    item.refresh_from_db()
    assert item.name == "Lavender"


def test_employee_blocked_from_restock_when_turned_off(client, employee, item):
    _turn_off(employee, "can_restock")
    client.force_login(employee)
    assert client.get(reverse("restock")).status_code == 403
    r = client.post(reverse("item_restock", args=[item.pk]), {"item": item.pk, "quantity": 10})
    assert r.status_code == 403
    assert current_count(item) == 5


def test_turning_one_off_leaves_the_others_on(client, employee, item):
    _turn_off(employee, "can_add_items")
    client.force_login(employee)
    assert client.get(reverse("item_edit", args=[item.pk])).status_code == 200
    assert client.get(reverse("restock")).status_code == 200


def test_hidden_buttons_when_turned_off(client, employee, item):
    _turn_off(employee, *Membership.PERMISSIONS)
    client.force_login(employee)
    page = client.get(reverse("item_list")).content.decode()
    assert reverse("item_add") not in page
    assert reverse("item_edit", args=[item.pk]) not in page
    detail = client.get(reverse("item_detail", args=[item.pk])).content.decode()
    assert reverse("item_restock", args=[item.pk]) not in detail


def test_owner_can_change_permissions_on_team_page(client, owner, employee):
    client.force_login(owner)
    m = employee.membership
    r = client.post(reverse("team_permissions", args=[m.pk]), {"can_restock": "on"})
    assert r.status_code == 302
    m.refresh_from_db()
    assert (m.can_add_items, m.can_edit_items, m.can_restock) == (False, False, True)
    assert "Add products" in client.get(reverse("team")).content.decode()


def test_employee_cannot_change_permissions(client, employee):
    client.force_login(employee)
    m = employee.membership
    assert client.post(reverse("team_permissions", args=[m.pk]), {}).status_code == 403
    m.refresh_from_db()
    assert m.can_add_items


def test_owner_cannot_change_another_companys_employee(client, owner):
    other = Company.objects.create(name="Other Co")
    user = User.objects.create_user("x", "x@example.com", TEST_PASSWORD)
    m = Membership.objects.create(user=user, company=other, role=Membership.EMPLOYEE)
    client.force_login(owner)
    assert client.post(reverse("team_permissions", args=[m.pk]), {}).status_code == 404
    m.refresh_from_db()
    assert m.can_add_items
