"""Information every screen needs: which menu item is active, and the review count."""
from channels.models import ChannelOrder

NAV = {
    "dashboard": "dashboard",
    "item_list": "products", "item_add": "products", "item_detail": "products", "item_edit": "products",
    "item_archive": "products",
    "supply_list": "supplies",
    "live_inventory": "live", "restock": "live", "item_restock": "live",
    "orders": "orders", "review": "orders", "invoice_upload": "orders",
    "low_stock": "low_stock",
    "forecast": "forecast",
    "settings": "settings", "supply_rules": "settings", "faire": "settings", "history_upload": "settings",
    "team": "settings", "team_permissions": "settings", "get_started": "settings",
}


def nav(request):
    company = getattr(request, "company", None)
    if company is None:
        return {}
    match = request.resolver_match
    review = 0
    if request.membership.is_owner:
        review = ChannelOrder.objects.filter(
            company=company, status__in=[ChannelOrder.NEEDS_REVIEW, ChannelOrder.PAYLOAD_MISMATCH]
        ).count()
    return {"nav_active": NAV.get(match.url_name if match else "", ""), "nav_review_count": review}
