from django import forms
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password

from catalog.models import BundleComponent, Item, SupplyConsumptionRule
from planning.models import LowStockSchedule


def _placeholder(field, text):
    field.widget.attrs["placeholder"] = text


class SignupForm(forms.Form):
    company_name = forms.CharField(label="Company name", max_length=200)
    your_name = forms.CharField(label="Your name", max_length=150)
    email = forms.EmailField(help_text="Reminder emails go here.")
    username = forms.CharField(max_length=150)
    password = forms.CharField(widget=forms.PasswordInput, help_text="At least 8 characters.")

    def clean_username(self):
        name = self.cleaned_data["username"]
        if User.objects.filter(username=name).exists():
            raise forms.ValidationError("That username is taken.")
        return name

    def clean_password(self):
        validate_password(self.cleaned_data["password"])
        return self.cleaned_data["password"]


class EmployeeForm(SignupForm):
    """An Owner adds an Employee (until the login service is chosen)."""

    company_name = None
    email = forms.EmailField(required=False)


class _SkuMixin:
    def clean_sku(self):
        sku = self.cleaned_data["sku"].strip()
        qs = Item.objects.filter(company=self.company, sku=sku)
        if self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError("This SKU already exists. Enter a unique SKU.")
        return sku


class ProductForm(_SkuMixin, forms.ModelForm):
    """'Add a product': the item, its starting quantity and (optionally) a Bundle it belongs to."""

    start_quantity = forms.IntegerField(
        label="Starting quantity", min_value=0, required=False, initial=0,
        help_text="How many you have on the shelf right now.",
    )
    add_to_bundle = forms.ModelChoiceField(
        label="Bundle associations", queryset=Item.objects.none(), required=False,
        empty_label="Not part of a bundle",
        help_text="Selling this inside a bundle also draws down its own stock.",
    )

    class Meta:
        model = Item
        fields = ["kind", "name", "sku", "low_stock_limit"]
        widgets = {"kind": forms.RadioSelect}
        labels = {"kind": "Type", "name": "Name", "sku": "SKU", "low_stock_limit": "Low-stock threshold"}
        help_texts = {
            "name": "Shown on the dashboard and Low-Stock Lists.",
            "low_stock_limit": "Flagged as running low when the count drops below this number.",
        }

    def __init__(self, *args, company=None, can_edit_bundles=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.company = company
        _placeholder(self.fields["name"], "e.g. Lavender Soy Candle 8oz")
        _placeholder(self.fields["sku"], "e.g. CND-LV-08")
        self.fields["start_quantity"].shows_required = True  # required unless it's a Bundle (checked in clean)
        self.fields["low_stock_limit"].required = False
        if can_edit_bundles:
            self.fields["add_to_bundle"].queryset = Item.objects.filter(
                company=company, kind=Item.BUNDLE, is_archived=False
            )
        else:
            del self.fields["add_to_bundle"]

    def clean_low_stock_limit(self):
        return self.cleaned_data.get("low_stock_limit") or 0

    def clean(self):
        data = super().clean()
        if data.get("kind") != Item.BUNDLE and data.get("start_quantity") is None:
            self.add_error("start_quantity", "Enter how many you have now (0 is fine).")
        return data


class ItemEditForm(_SkuMixin, forms.ModelForm):
    class Meta:
        model = Item
        fields = ["name", "sku", "low_stock_limit", "lead_time_days"]
        labels = {"name": "Name", "sku": "SKU", "low_stock_limit": "Low-stock threshold",
                  "lead_time_days": "Lead time (days)"}
        help_texts = {"low_stock_limit": "Flagged as running low when the count drops below this number.",
                      "lead_time_days": "How long it takes to make or receive more. The Forecast uses it."}

    def __init__(self, *args, company=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.company = company
        self.fields["low_stock_limit"].required = False
        self.fields["lead_time_days"].required = False

    def clean_low_stock_limit(self):
        return self.cleaned_data.get("low_stock_limit") or 0

    def clean_lead_time_days(self):
        return self.cleaned_data.get("lead_time_days") or self.instance.lead_time_days or 7


class ComponentForm(forms.ModelForm):
    class Meta:
        model = BundleComponent
        fields = ["component", "quantity"]
        labels = {"component": "Product", "quantity": "How many in the bundle"}

    def __init__(self, *args, company=None, bundle=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.bundle = bundle
        self.fields["component"].queryset = Item.objects.filter(company=company, kind=Item.PRODUCT, is_archived=False)

    def clean_component(self):
        component = self.cleaned_data["component"]
        if BundleComponent.objects.filter(bundle=self.bundle, component=component).exists():
            raise forms.ValidationError("Already in this bundle. Remove it first to change the amount.")
        return component


class SupplyRuleForm(forms.ModelForm):
    class Meta:
        model = SupplyConsumptionRule
        fields = ["supply", "basis", "quantity", "units_per_supply"]
        labels = {"basis": "Used", "quantity": "How many", "units_per_supply": "Units that fit in one"}
        help_texts = {"units_per_supply": "Per item only. 20 means one baggy holds up to 20 units of a Product."}

    def __init__(self, *args, company=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["supply"].queryset = Item.objects.filter(company=company, kind=Item.SUPPLY, is_archived=False)


class QuantityForm(forms.Form):
    quantity = forms.IntegerField(min_value=1)
    note = forms.CharField(required=False, max_length=300)


class RestockForm(QuantityForm):
    item = forms.ModelChoiceField(queryset=Item.objects.none(), label="What arrived")

    def __init__(self, *args, company=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["item"].queryset = Item.objects.filter(company=company, is_archived=False).exclude(kind=Item.BUNDLE)
        self.fields["quantity"].label = "How many arrived"
        self.fields["note"].label = "Note"
        _placeholder(self.fields["note"], "Optional, e.g. supplier or delivery number")
        self.order_fields(["item", "quantity", "note"])


class OpeningBalanceForm(forms.Form):
    quantity = forms.IntegerField(min_value=0, label="Starting count")


class LinkItemForm(forms.Form):
    product = forms.ModelChoiceField(queryset=Item.objects.none(), label="This Faire item is",
                                     empty_label="Choose a product…")

    def __init__(self, *args, company=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["product"].queryset = Item.objects.filter(
            company=company, kind__in=[Item.PRODUCT, Item.BUNDLE], is_archived=False
        )


class ScheduleForm(forms.ModelForm):
    class Meta:
        model = LowStockSchedule
        fields = ["every_days", "is_active"]
        labels = {"every_days": "Make a Low-Stock List every (days)", "is_active": "Turned on"}


class HistoryUploadForm(forms.Form):
    file = forms.FileField(label="Sales file (CSV)", help_text="Columns for date, SKU and quantity.")


class InvoiceUploadForm(forms.Form):
    file = forms.FileField(label="PayPal invoice report (CSV)",
                           help_text="The CSV file you downloaded from PayPal.")
