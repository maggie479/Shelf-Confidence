"""Screen tests: Company isolation (Q-AUTH-01), roles (Q-AUTH-02), delete, uploads, lists."""
import io

import pytest
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from accounts.models import Company, Membership
from catalog.models import Item
from ledger.models import StockMovement, current_count
from ledger.services import record_restock, set_opening_balance
from planning.models import HistoricalSale, LowStockList

import secrets

TEST_PASSWORD = secrets.token_urlsafe(12)  # random each run; these test accounts are deleted after the tests


@pytest.fixture
def item(company):
    i = Item.objects.create(company=company, name="Lavender", sku="LAV", low_stock_limit=10)
    set_opening_balance(i, 5)
    return i


@pytest.fixture
def outsider(db):
    other = Company.objects.create(name="Other Co")
    user = User.objects.create_user("out", "out@example.com", TEST_PASSWORD)
    Membership.objects.create(user=user, company=other, role=Membership.OWNER)
    return user


@pytest.mark.parametrize("name", ["item_detail", "item_edit", "item_archive", "item_restock"])
def test_q_auth_01_other_companies_see_nothing(client, outsider, item, name):
    client.force_login(outsider)
    response = client.get(reverse(name, args=[item.pk]))
    assert response.status_code == 404


def test_q_auth_01_dashboard_only_shows_own_items(client, outsider, item):
    client.force_login(outsider)
    assert b"Lavender" not in client.get(reverse("dashboard")).content


OWNER_ONLY_POSTS = ["supply_rule_add", "faire_import", "faire_check", "faire_connect_sample", "low_stock_now",
                    "low_stock_schedule"]
OWNER_ONLY_PAGES = ["review", "team", "faire", "history_upload"]


@pytest.mark.parametrize("name", OWNER_ONLY_POSTS)
def test_q_auth_02_employee_cannot_post_owner_actions(client, employee, name):
    client.force_login(employee)
    assert client.post(reverse(name), {}).status_code == 403


@pytest.mark.parametrize("name", OWNER_ONLY_PAGES)
def test_q_auth_02_employee_cannot_open_owner_pages(client, employee, name):
    client.force_login(employee)
    assert client.get(reverse(name)).status_code == 403


def test_employee_cannot_delete_items(client, employee, item):
    client.force_login(employee)
    assert client.post(reverse("item_archive", args=[item.pk])).status_code == 403


def test_employee_can_add_products_and_record_restocks(client, employee, company, item):
    client.force_login(employee)
    client.post(reverse("item_add"), {"kind": "PRODUCT", "name": "Cedar", "sku": "CED", "start_quantity": 0, "low_stock_limit": 0})
    assert Item.objects.filter(company=company, sku="CED").exists()
    client.post(reverse("restock"), {"item": item.pk, "quantity": 12, "note": ""})
    assert current_count(item) == 17


def test_delete_asks_first_then_archives_and_keeps_history(client, owner, item):
    client.force_login(owner)
    assert b"Delete Lavender?" in client.get(reverse("item_archive", args=[item.pk])).content
    client.post(reverse("item_archive", args=[item.pk]))
    item.refresh_from_db()
    assert item.is_archived and StockMovement.objects.filter(item=item).exists()


def test_duplicate_sku_is_refused(client, owner, item):
    client.force_login(owner)
    client.post(reverse("item_add"), {"kind": "PRODUCT", "name": "Copy", "sku": "LAV", "start_quantity": 0, "low_stock_limit": 0})
    assert Item.objects.filter(sku="LAV").count() == 1


def test_signup_creates_company_and_owner(client, db):
    client.post(reverse("signup"), {"company_name": "New Co", "your_name": "Pat", "email": "pat@example.com",
                                    "username": "pat", "password": "a-long-pass-123"})
    membership = Membership.objects.get(user__username="pat")
    assert membership.is_owner and membership.company.name == "New Co"


def test_history_upload_stores_without_changing_counts(client, owner, company, item):
    client.force_login(owner)
    csv = "Order Date,SKU,Qty\n2026-01-05,LAV,12\n01/06/2026,UNKNOWN,3\n"
    client.post(reverse("history_upload"), {"file": SimpleUploadedFile("past.csv", csv.encode())})
    assert HistoricalSale.objects.filter(company=company).count() == 2
    assert HistoricalSale.objects.get(sku="LAV").item == item
    assert current_count(item) == 5


def test_low_stock_list_includes_items_below_limit(client, owner, company, item):
    client.force_login(owner)
    client.post(reverse("low_stock_now"))
    entries = LowStockList.objects.get(company=company).entries.all()
    assert [e.item for e in entries] == [item]


def test_dashboard_marks_negative_counts(client, owner, company):
    from channels.models import SalesChannel
    from ledger.services import SaleLine, record_sale
    from tests.conftest import PLACED

    i = Item.objects.create(company=company, name="Thin", sku="THIN")
    channel = SalesChannel.objects.create(company=company)
    record_sale(channel, "N-1", PLACED, [SaleLine("f", 2, "THIN", product_id=i.id)])
    client.force_login(owner)
    html = client.get(reverse("stock_table")).content.decode()
    assert 'c-out">-2<' in html


def test_add_product_sets_starting_quantity_and_bundle(client, owner, company):
    from catalog.models import BundleComponent

    bundle = Item.objects.create(company=company, kind=Item.BUNDLE, name="Gift set", sku="GIFT")
    client.force_login(owner)
    response = client.post(reverse("item_add"), {"kind": "PRODUCT", "name": "Cedar", "sku": "CED",
                                                 "start_quantity": 40, "low_stock_limit": 10, "add_to_bundle": bundle.pk})
    cedar = Item.objects.get(company=company, sku="CED")
    assert response.status_code == 302
    assert current_count(cedar) == 40
    assert BundleComponent.objects.filter(bundle=bundle, component=cedar, quantity=1).exists()


def test_add_product_shows_sku_error_and_keeps_entries(client, owner, item):
    client.force_login(owner)
    html = client.post(reverse("item_add"), {"kind": "PRODUCT", "name": "Copy", "sku": "LAV",
                                             "start_quantity": 3, "low_stock_limit": 0}).content.decode()
    assert "This SKU already exists" in html and 'value="Copy"' in html


def test_employee_does_not_see_bundle_choice(client, employee):
    client.force_login(employee)
    assert b"Bundle associations" not in client.get(reverse("item_add")).content


def test_product_list_filters_by_status_and_search(client, owner, company, item):
    plenty = Item.objects.create(company=company, name="Cedar", sku="CED", low_stock_limit=5)
    set_opening_balance(plenty, 50)
    client.force_login(owner)
    low = client.get(reverse("item_list") + "?status=low").content.decode()
    assert "Lavender" in low and "Cedar" not in low
    found = client.get(reverse("item_list") + "?q=ced").content.decode()
    assert "Cedar" in found and "Lavender" not in found
    assert "In stock · 1" in client.get(reverse("item_list")).content.decode()


def test_supplies_have_their_own_list(client, owner, company, item):
    Item.objects.create(company=company, kind=Item.SUPPLY, name="Shipping box", sku="BOX")
    client.force_login(owner)
    supplies = client.get(reverse("supply_list")).content.decode()
    products = client.get(reverse("item_list")).content.decode()
    assert "Shipping box" in supplies and "Lavender" not in supplies
    assert "Shipping box" not in products


def test_check_faire_now_queues_a_sync_the_worker_runs(client, owner, company):
    from channels.models import SalesChannel
    from notifications.models import Job
    from notifications.services import claim_next_job, run_job

    SalesChannel.objects.create(company=company)
    client.force_login(owner)
    client.post(reverse("faire_check"))
    job = run_job(claim_next_job())
    assert job.kind == Job.SYNC_FAIRE and job.status == Job.DONE


def test_every_screen_opens(client, owner, company, item):
    client.force_login(owner)
    for name in ["dashboard", "item_list", "supply_list", "live_inventory", "stock_table", "item_add", "restock",
                 "orders", "review", "low_stock", "settings", "supply_rules", "faire", "history_upload", "team",
                 "get_started"]:
        assert client.get(reverse(name)).status_code == 200, name
    for name in ["item_detail", "item_edit", "item_archive"]:
        assert client.get(reverse(name, args=[item.pk])).status_code == 200, name
