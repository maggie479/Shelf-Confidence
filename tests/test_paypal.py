"""PayPal invoices (FR-22): channels/paypal.py and the upload screen."""
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from channels.models import ChannelOrder, SalesChannel
from channels.paypal import import_invoices, paypal_channel
from channels.services import active_channels, link_item
from ledger.models import current_count
from planning.services import UploadError

HEADER = '"Date","Time","Name","Type","Status","Gross","Transaction ID","Item Title","Item ID","Quantity","Invoice Number"\n'
REPORT = HEADER + (
    '"10/20/2026","10:00:00","Corner Shop","Invoice Payment","Completed","40.00","7AB1","Product A","A","2","INV-1"\n'
    '"10/20/2026","10:00:00","Corner Shop","Invoice Payment","Completed","30.00","7AB1","Bundle of 3","B3","1","INV-1"\n'
    '"10/21/2026","09:00:00","Gift Store","Invoice Payment","Pending","20.00","7AB2","Product D","D","5","INV-2"\n'
    '"10/22/2026","11:00:00","Gift Store","Invoice Payment","Completed","15.00","7AB3","Mystery Mug","ZZZ","1","INV-3"\n'
    '"10/22/2026","11:05:00","","General Payment","Completed","-1.20","7AB4","","","",""\n'
)


def upload(text, name="Download.CSV"):
    return SimpleUploadedFile(name, text.encode(), content_type="text/csv")


def test_paid_invoices_count_like_orders(shop, company):
    summary = import_invoices(company, upload(REPORT))
    assert summary["recorded"] == 1 and summary["review"] == 1
    assert summary["skipped_rows"] == 2                     # the pending invoice and the fee row
    assert current_count(shop.A) == 100 - 2 - 1             # 2 sold alone + 1 inside the Bundle
    assert current_count(shop.B) == 99 and current_count(shop.C) == 99
    assert current_count(shop.D) == 100                     # pending invoice not counted
    assert current_count(shop.box) == 99                    # 1 box for the one counted invoice


def test_same_file_twice_counts_once(shop, company):
    import_invoices(company, upload(REPORT))
    again = import_invoices(company, upload(REPORT))
    assert again["recorded"] == 0 and again["already"] == 1
    assert current_count(shop.A) == 97


def test_unknown_item_waits_for_review_then_counts(shop, company):
    import_invoices(company, upload(REPORT))
    order = ChannelOrder.objects.get(external_order_id="INV-3")
    assert order.status == ChannelOrder.NEEDS_REVIEW
    link_item(order, "ZZZ", shop.D)
    assert current_count(shop.D) == 99


def test_simple_csv_works(shop, company):
    simple = "Invoice Number,Date,SKU,Quantity\nINV-9,2026-10-25,C,3\n"
    assert import_invoices(company, upload(simple))["recorded"] == 1
    assert current_count(shop.C) == 97


def test_missing_columns_are_explained(company):
    with pytest.raises(UploadError, match="invoice number"):
        import_invoices(company, upload("Date,SKU,Quantity\n2026-10-25,C,3\n"))


def test_faire_sync_skips_paypal(company, channel):
    paypal_channel(company)
    assert [c.kind for c in active_channels()] == [SalesChannel.FAIRE]


def test_owner_can_upload_on_screen(client, owner, shop):
    client.force_login(owner)
    response = client.post(reverse("invoice_upload"), {"file": upload(REPORT)}, follow=True)
    assert response.status_code == 200
    assert b"Counted 1 invoice" in response.content
    orders = client.get(reverse("orders")).content
    assert b"PayPal invoice" in orders and b"INV-1" in orders


def test_employee_cannot_upload_invoices(client, employee):
    client.force_login(employee)
    assert client.get(reverse("invoice_upload")).status_code == 403


def test_faire_screens_still_use_the_faire_channel(client, owner, company, channel):
    paypal_channel(company)
    client.force_login(owner)
    assert client.get(reverse("dashboard")).status_code == 200
    assert client.get(reverse("faire")).status_code == 200
