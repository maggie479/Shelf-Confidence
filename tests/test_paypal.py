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


def test_invoices_count_as_soon_as_they_come_in(shop, company):
    summary = import_invoices(company, upload(REPORT))
    assert summary["recorded"] == 2 and summary["review"] == 1   # paid AND unpaid (pending) invoices count
    assert summary["skipped_rows"] == 1                     # the fee row has no item
    assert current_count(shop.A) == 100 - 2 - 1             # 2 sold alone + 1 inside the Bundle
    assert current_count(shop.B) == 99 and current_count(shop.C) == 99
    assert current_count(shop.D) == 95                      # unpaid invoice still lowers stock
    assert current_count(shop.box) == 98                    # 1 box per counted invoice


def test_same_file_twice_counts_once(shop, company):
    import_invoices(company, upload(REPORT))
    again = import_invoices(company, upload(REPORT))
    assert again["recorded"] == 0 and again["already"] == 2
    assert current_count(shop.A) == 97


def test_unknown_item_waits_for_review_then_counts(shop, company):
    import_invoices(company, upload(REPORT))
    order = ChannelOrder.objects.get(external_order_id="INV-3")
    assert order.status == ChannelOrder.NEEDS_REVIEW
    link_item(order, "ZZZ", shop.D)
    assert current_count(shop.D) == 100 - 5 - 1            # 5 on the unpaid invoice + the linked mug


def test_cancelled_invoice_gives_stock_back_once(shop, company):
    import_invoices(company, upload("Invoice Number,Date,SKU,Quantity,Status\nINV-7,2026-10-25,C,3,Sent\n"))
    assert current_count(shop.C) == 97
    cancel = "Invoice Number,Date,SKU,Quantity,Status\nINV-7,2026-10-26,C,3,Cancelled\n"
    assert import_invoices(company, upload(cancel))["cancelled"] == 1
    assert current_count(shop.C) == 100
    import_invoices(company, upload(cancel))                # the same cancellation again changes nothing
    assert current_count(shop.C) == 100


def test_drafts_and_invoices_cancelled_before_counting_never_count(shop, company):
    text = ("Invoice Number,Date,SKU,Quantity,Status\n"
            "INV-8,2026-10-25,C,3,Draft\n"
            "INV-9,2026-10-25,D,4,Voided\n")
    summary = import_invoices(company, upload(text))
    assert summary["recorded"] == 0
    assert current_count(shop.C) == 100 and current_count(shop.D) == 100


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
    assert b"Counted 2 invoices" in response.content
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
