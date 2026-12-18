"""The screens. Every query is filtered by request.company (FR-01)."""
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.models import User
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import Company, Membership
from accounts.permissions import company_required, owner_required, permission_required
from catalog.models import BundleComponent, Item, SupplyConsumptionRule
from channels.models import ChannelOrder, SalesChannel
from channels.paypal import import_invoices
from channels.services import ignore_order, link_item
from ledger import services as ledger
from ledger.models import StockMovement
from notifications.models import Job, Reminder
from planning import forecast as fc
from planning.models import HistoricalSale, LowStockList, LowStockSchedule
from planning.services import UploadError, generate_low_stock_list, import_history_csv

from . import forms
from .stock import IN, LOW, OUT, rows_for

REVIEW_STATUSES = [ChannelOrder.NEEDS_REVIEW, ChannelOrder.PAYLOAD_MISMATCH]


# ------------------------------------------------------------------ sign-up

def signup(request):
    if request.user.is_authenticated and request.company:
        return redirect("dashboard")
    form = forms.SignupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        with transaction.atomic():
            company = Company.objects.create(name=d["company_name"])
            user = User.objects.create_user(d["username"], d["email"], d["password"], first_name=d["your_name"])
            Membership.objects.create(user=user, company=company, role=Membership.OWNER)
            LowStockSchedule.objects.create(company=company)
        login(request, user)
        messages.success(request, "Welcome! Let's get your stock in.")
        return redirect("get_started")
    return render(request, "signup.html", {"form": form})


@owner_required
def get_started(request):
    return render(request, "get_started.html", {"channel": request.company.channels.filter(kind=SalesChannel.FAIRE).first()})


# ------------------------------------------------------------------ dashboard

def _greeting():
    hour = timezone.localtime().hour
    return "Good morning" if hour < 12 else "Good afternoon" if hour < 17 else "Good evening"


@company_required
def dashboard(request):
    company = request.company
    rows = rows_for(company, Item.objects.filter(company=company, is_archived=False))
    products = [r for r in rows if r.item.kind == Item.PRODUCT]
    attention = sorted([r for r in rows if r.status in (OUT, LOW) and not r.is_bundle],
                       key=lambda r: (r.status != OUT, r.count, r.item.name))
    schedule = LowStockSchedule.objects.filter(company=company).first()
    last_list = LowStockList.objects.filter(company=company).prefetch_related("entries").first()
    context = {
        "greeting": _greeting(),
        "channel": company.channels.filter(kind=SalesChannel.FAIRE).first(),
        "total_skus": sum(1 for r in rows if r.item.kind != Item.SUPPLY),
        "bundle_count": sum(1 for r in rows if r.is_bundle),
        "units_on_hand": sum(max(r.count, 0) for r in products),
        "low_count": sum(1 for r in rows if r.status == LOW and not r.is_bundle),
        "out_count": sum(1 for r in rows if r.status == OUT and not r.is_bundle),
        "attention": attention[:6],
        "attention_more": max(len(attention) - 6, 0),
        "schedule": schedule,
        "last_list": last_list,
        "last_list_size": last_list.entries.count() if last_list else 0,
        "review_count": ChannelOrder.objects.filter(company=company, status__in=REVIEW_STATUSES).count(),
        "reminders": Reminder.objects.filter(company=company)[:4],
    }
    forecasts = fc.forecasts_for(company)
    context["forecast_now"] = sum(1 for f in forecasts if f.status == fc.ORDER_NOW)
    context["forecast_soon"] = sum(1 for f in forecasts if f.status == fc.ORDER_SOON)
    context["forecast_next"] = next((f for f in forecasts if f.needs_action), None)
    return render(request, "dashboard.html", context)


# ------------------------------------------------------------------ product and supply lists

SORTS = {
    "count": ("Inventory: low to high", lambda r: (r.count, r.item.name.lower())),
    "count_desc": ("Inventory: high to low", lambda r: (-r.count, r.item.name.lower())),
    "name": ("Name A–Z", lambda r: r.item.name.lower()),
    "sku": ("SKU", lambda r: r.item.sku.lower()),
}


def _item_list(request, kinds, template, nav):
    items = Item.objects.filter(company=request.company, is_archived=False, kind__in=kinds)
    q = request.GET.get("q", "").strip()
    if q:
        items = items.filter(Q(name__icontains=q) | Q(sku__icontains=q))
    rows = rows_for(request.company, items)
    tallies = {"all": len(rows), IN: 0, LOW: 0, OUT: 0}
    for r in rows:
        tallies[r.status] += 1
    status = request.GET.get("status", "all")
    if status in (IN, LOW, OUT):
        rows = [r for r in rows if r.status == status]
    sort = request.GET.get("sort", "count")
    rows.sort(key=SORTS.get(sort, SORTS["count"])[1])
    page = Paginator(rows, 25).get_page(request.GET.get("page"))
    return render(request, template, {
        "page": page, "tallies": tallies, "status": status, "sort": sort, "q": q,
        "sorts": [(key, label) for key, (label, _) in SORTS.items()], "nav_active": nav,
    })


@company_required
def item_list(request):
    return _item_list(request, [Item.PRODUCT, Item.BUNDLE], "items/products.html", "products")


@company_required
def supply_list(request):
    return _item_list(request, [Item.SUPPLY], "items/supplies.html", "supplies")


@company_required
def live_inventory(request):
    return render(request, "live.html", {"rows": _live_rows(request.company)})


@company_required
def stock_table(request):
    """The table HTMX refreshes every few seconds on the Live Inventory screen."""
    return render(request, "partials/live_table.html", {"rows": _live_rows(request.company)})


def _live_rows(company):
    order = {Item.PRODUCT: 0, Item.BUNDLE: 1, Item.SUPPLY: 2}
    rows = rows_for(company, Item.objects.filter(company=company, is_archived=False))
    return sorted(rows, key=lambda r: (order[r.item.kind], r.item.name.lower()))


# ------------------------------------------------------------------ one item

def _nav_for(item):
    return "supplies" if item.kind == Item.SUPPLY else "products"


@permission_required("can_add_items")
def item_add(request):
    kind = request.GET.get("kind", Item.PRODUCT)
    form = forms.ProductForm(
        request.POST or None, company=request.company, can_edit_bundles=request.membership.is_owner,
        initial={"kind": kind if kind in dict(Item.KIND_CHOICES) else Item.PRODUCT, "start_quantity": 0},
    )
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            item = form.save(commit=False)
            item.company = request.company
            item.save()
            start = form.cleaned_data.get("start_quantity") or 0
            if item.has_stock and start > 0:
                ledger.set_opening_balance(item, start, request.user, "Starting quantity")
            bundle = form.cleaned_data.get("add_to_bundle")
            if bundle and item.kind == Item.PRODUCT:
                BundleComponent.objects.create(bundle=bundle, component=item, quantity=1)
        messages.success(request, f"Saved {item.name}.")
        return redirect("item_detail", pk=item.pk)
    return render(request, "items/product_form.html", {
        "form": form, "adding": True, "nav_active": "supplies" if kind == Item.SUPPLY else "products",
    })


@permission_required("can_edit_items")
def item_edit(request, pk):
    item = get_object_or_404(Item, pk=pk, company=request.company)
    form = forms.ItemEditForm(request.POST or None, instance=item, company=request.company)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Saved.")
        return redirect("item_detail", pk=item.pk)
    return render(request, "items/product_form.html", {"form": form, "item": item, "nav_active": _nav_for(item)})


@company_required
def item_detail(request, pk):
    item = get_object_or_404(Item, pk=pk, company=request.company)
    row = rows_for(request.company, Item.objects.filter(pk=item.pk))[0]
    context = {
        "item": item, "row": row, "nav_active": _nav_for(item),
        "movements": StockMovement.objects.filter(item=item)
                     .select_related("channel_order__channel", "sold_in_bundle", "recorded_by")[:100],
        "opening_form": forms.OpeningBalanceForm() if item.has_stock and not ledger.has_opening_balance(item) else None,
        "components": item.components.select_related("component") if item.kind == Item.BUNDLE else None,
        "component_form": forms.ComponentForm(company=request.company, bundle=item) if item.kind == Item.BUNDLE else None,
        "in_bundles": BundleComponent.objects.filter(component=item).select_related("bundle"),
    }
    return render(request, "items/detail.html", context)


@owner_required
def item_archive(request, pk):
    """FR-09: delete after a confirmation message. The item is archived; history stays."""
    item = get_object_or_404(Item, pk=pk, company=request.company)
    if request.method == "POST":
        item.is_archived = True
        item.save(update_fields=["is_archived"])
        messages.success(request, f"Deleted {item.name}. Its history is kept.")
        return redirect("supply_list" if item.kind == Item.SUPPLY else "item_list")
    return render(request, "items/confirm_delete.html", {"item": item, "nav_active": _nav_for(item)})


@owner_required
@require_POST
def component_add(request, pk):
    bundle = get_object_or_404(Item, pk=pk, company=request.company, kind=Item.BUNDLE)
    form = forms.ComponentForm(request.POST, company=request.company, bundle=bundle)
    if form.is_valid():
        part = form.save(commit=False)
        part.bundle = bundle
        part.save()
        messages.success(request, f"Added {part.component.name} to the bundle.")
    else:
        messages.error(request, " ".join(e for errs in form.errors.values() for e in errs))
    return redirect("item_detail", pk=bundle.pk)


@owner_required
@require_POST
def component_remove(request, pk, component_pk):
    part = get_object_or_404(BundleComponent, pk=component_pk, bundle__pk=pk, bundle__company=request.company)
    part.delete()
    messages.success(request, "Removed from the bundle.")
    return redirect("item_detail", pk=pk)


# ------------------------------------------------------------------ stock entries

@permission_required("can_restock")
def restock(request, pk=None):
    """FR-13: new stock arrived. Owners and Employees can do this."""
    initial = None
    if pk is not None:
        initial = {"item": get_object_or_404(Item, pk=pk, company=request.company, is_archived=False).pk}
    form = forms.RestockForm(request.POST or None, company=request.company, initial=initial)
    if request.method == "POST" and form.is_valid():
        item = form.cleaned_data["item"]
        try:
            ledger.record_restock(item, form.cleaned_data["quantity"], request.user, form.cleaned_data["note"])
        except ledger.LedgerError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f"Added {form.cleaned_data['quantity']} to {item.name}. "
                                      "Remember to update your stock on Faire too.")
            return redirect("item_detail", pk=item.pk)
    return render(request, "form.html", {
        "form": form, "title": "Record a restock", "button": "Add stock", "crumb": "Live Inventory",
        "crumb_url": "live_inventory",
        "intro": "Use this when new stock arrives. It updates Shelf Confidence only, so update Faire too.",
    })


@owner_required
@require_POST
def opening_balance(request, pk):
    item = get_object_or_404(Item, pk=pk, company=request.company)
    form = forms.OpeningBalanceForm(request.POST)
    if form.is_valid():
        try:
            ledger.set_opening_balance(item, form.cleaned_data["quantity"], request.user)
            messages.success(request, "Starting count saved.")
        except ledger.LedgerError as exc:
            messages.error(request, str(exc))
    return redirect("item_detail", pk=item.pk)


# ------------------------------------------------------------------ settings

@company_required
def settings_page(request):
    return render(request, "settings.html", {
        "channel": request.company.channels.filter(kind=SalesChannel.FAIRE).first(),
        "rule_count": SupplyConsumptionRule.objects.filter(company=request.company).count(),
        "member_count": request.company.memberships.count(),
        "history_count": HistoricalSale.objects.filter(company=request.company).count(),
    })


@company_required
def supply_rules(request):
    rules = SupplyConsumptionRule.objects.filter(company=request.company).select_related("supply")
    return render(request, "supply_rules.html", {"rules": rules, "form": forms.SupplyRuleForm(company=request.company)})


@owner_required
@require_POST
def supply_rule_add(request):
    form = forms.SupplyRuleForm(request.POST, company=request.company)
    if form.is_valid():
        rule = form.save(commit=False)
        rule.company = request.company
        rule.save()
        messages.success(request, f"Rule added: {rule}.")
    else:
        messages.error(request, "Please check the rule and try again.")
    return redirect("supply_rules")


@owner_required
@require_POST
def supply_rule_delete(request, pk):
    get_object_or_404(SupplyConsumptionRule, pk=pk, company=request.company).delete()
    messages.success(request, "Rule removed.")
    return redirect("supply_rules")


# ------------------------------------------------------------------ Faire

@owner_required
def faire(request):
    channel = request.company.channels.filter(kind=SalesChannel.FAIRE).first()
    jobs = Job.objects.filter(company=request.company).order_by("-created_at")[:5]
    return render(request, "faire.html", {"channel": channel, "jobs": jobs})


@owner_required
@require_POST
def faire_connect_sample(request):
    channel, created = SalesChannel.objects.get_or_create(company=request.company, kind=SalesChannel.FAIRE, defaults={"mode": SalesChannel.SAMPLE})
    messages.success(request, "Connected to sample Faire data." if created else "Already connected.")
    return redirect("faire")


@owner_required
@require_POST
def faire_import(request):
    """FR-24: the worker does the import, so the screen never waits on Faire."""
    channel = get_object_or_404(SalesChannel, company=request.company)
    Job.objects.create(company=request.company, kind=Job.IMPORT_FAIRE_CATALOG, payload={"channel_id": channel.id})
    messages.success(request, "Import queued. It runs within a few seconds while the worker is running.")
    return redirect("faire")


@owner_required
@require_POST
def faire_check(request):
    """'Check Faire now': asks the worker to look for new orders straight away."""
    channel = get_object_or_404(SalesChannel, company=request.company)
    Job.objects.create(company=request.company, kind=Job.SYNC_FAIRE, payload={"channel_id": channel.id})
    messages.success(request, "Checking Faire now. Counts update in a few seconds while the worker is running.")
    return redirect(request.POST.get("next") or "dashboard")


@company_required
def orders(request):
    show = request.GET.get("show", "all")
    qs = ChannelOrder.objects.filter(company=request.company).select_related("channel").prefetch_related("lines")
    if show == "review":
        qs = qs.filter(status__in=REVIEW_STATUSES)
    return render(request, "orders.html", {
        "orders": qs[:200], "show": show,
        "review_count": ChannelOrder.objects.filter(company=request.company, status__in=REVIEW_STATUSES).count(),
    })


@owner_required
def review(request):
    waiting = ChannelOrder.objects.filter(company=request.company, status__in=REVIEW_STATUSES).prefetch_related("lines")
    linked = set()
    for order in waiting:
        linked |= set(order.channel.links.values_list("external_item_id", flat=True))
    return render(request, "review.html", {
        "orders": waiting, "linked": linked, "link_form": forms.LinkItemForm(company=request.company),
    })


@owner_required
@require_POST
def review_link(request, pk):
    order = get_object_or_404(ChannelOrder, pk=pk, company=request.company)
    form = forms.LinkItemForm(request.POST, company=request.company)
    external_item_id = request.POST.get("external_item_id", "")
    if form.is_valid() and order.lines.filter(external_item_id=external_item_id).exists():
        try:
            results = link_item(order, external_item_id, form.cleaned_data["product"])
        except ledger.LedgerError as exc:
            messages.error(request, str(exc))
        else:
            counted = sum(1 for r in results if r.outcome == ledger.RECORDED)
            messages.success(request, f"Linked. {counted} waiting order(s) are now counted.")
    else:
        messages.error(request, "Pick a product to link.")
    return redirect("review")


@owner_required
@require_POST
def review_ignore(request, pk):
    order = get_object_or_404(ChannelOrder, pk=pk, company=request.company)
    if ignore_order(order):
        messages.success(request, f"Order {order.external_order_id} set aside.")
    return redirect("review")


# ------------------------------------------------------------------ planning

@company_required
def low_stock(request):
    schedule, _ = LowStockSchedule.objects.get_or_create(company=request.company)
    lists = LowStockList.objects.filter(company=request.company).prefetch_related("entries__item")[:10]
    return render(request, "low_stock.html", {
        "form": forms.ScheduleForm(instance=schedule), "lists": lists, "schedule": schedule,
    })


@owner_required
@require_POST
def low_stock_schedule(request):
    schedule, _ = LowStockSchedule.objects.get_or_create(company=request.company)
    form = forms.ScheduleForm(request.POST, instance=schedule)
    if form.is_valid():
        form.save()
        messages.success(request, "Schedule saved.")
    return redirect("low_stock")


@owner_required
@require_POST
def low_stock_now(request):
    generate_low_stock_list(request.company)
    messages.success(request, "New Low-Stock List made. Owners will get an email.")
    return redirect("low_stock")


@owner_required
def history_upload(request):
    form = forms.HistoryUploadForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            count, unmatched = import_history_csv(request.company, form.cleaned_data["file"])
        except UploadError as exc:
            messages.error(request, str(exc))
        else:
            note = f" These SKUs didn't match a product: {', '.join(unmatched[:10])}." if unmatched else ""
            messages.success(request, f"Saved {count} past sales.{note}")
            return redirect("history_upload")
    total = HistoricalSale.objects.filter(company=request.company).count()
    return render(request, "history.html", {"form": form, "total": total})


# ------------------------------------------------------------------ team

@owner_required
def team(request):
    form = forms.EmployeeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        user = User.objects.create_user(d["username"], d.get("email", ""), d["password"], first_name=d["your_name"])
        Membership.objects.create(user=user, company=request.company, role=Membership.EMPLOYEE)
        messages.success(request, f"Added {d['your_name']}. Share their username and password with them.")
        return redirect("team")
    members = request.company.memberships.select_related("user").order_by("role", "user__username")
    return render(request, "team.html", {"form": form, "members": members})


@owner_required
@require_POST
def team_permissions(request, pk):
    """Owner turns an Employee's abilities on or off (ticked boxes are on)."""
    member = get_object_or_404(Membership, pk=pk, company=request.company, role=Membership.EMPLOYEE)
    for permission in Membership.PERMISSIONS:
        setattr(member, permission, request.POST.get(permission) == "on")
    member.save(update_fields=Membership.PERMISSIONS)
    name = member.user.first_name or member.user.username
    messages.success(request, f"Updated what {name} can do.")
    return redirect("team")


# ------------------------------------------------------------------ forecast (FR-20)

@company_required
def forecast(request):
    """When to order or make more, from the last 8 weeks of sales."""
    rows = fc.forecasts_for(request.company)
    return render(request, "forecast.html", {
        "rows": rows,
        "order_now": sum(1 for r in rows if r.status == fc.ORDER_NOW),
        "order_soon": sum(1 for r in rows if r.status == fc.ORDER_SOON),
        "window_weeks": fc.WINDOW_DAYS // 7, "cover_days": fc.COVER_DAYS,
    })


# ------------------------------------------------------------------ PayPal invoices (FR-22)

@owner_required
def invoice_upload(request):
    """Owner uploads PayPal's invoice report; each paid invoice counts like a Faire order."""
    form = forms.InvoiceUploadForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            s = import_invoices(request.company, form.cleaned_data["file"])
        except UploadError as exc:
            messages.error(request, str(exc))
        else:
            parts = [f"Counted {s['recorded']} invoice{'s' if s['recorded'] != 1 else ''}."]
            if s["already"]:
                parts.append(f"{s['already']} were already counted, so they were skipped.")
            if s["review"]:
                parts.append(f"{s['review']} need review (an item didn't match a product).")
            if s["changed"]:
                parts.append(f"{s['changed']} changed since last time and need review.")
            if s["cancelled"]:
                parts.append(f"{s['cancelled']} cancelled invoice{'s' if s['cancelled'] != 1 else ''} gave stock back.")
            if s["skipped_rows"]:
                parts.append(f"{s['skipped_rows']} rows weren't orders (drafts, fees or cancelled before counting) and were left out.")
            messages.success(request, " ".join(parts))
            return redirect("invoice_upload")
    counted = ChannelOrder.objects.filter(company=request.company, channel__kind=SalesChannel.PAYPAL,
                                          status=ChannelOrder.RECORDED).count()
    return render(request, "invoices.html", {"form": form, "counted": counted})
