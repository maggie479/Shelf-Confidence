"""The Faire Connector's way of talking to Faire.

Two "clients" share the same shape:

- SampleFaireClient reads made-up orders and products from the sample_faire/
  folder, so the app can be tried before Faire gives Shelf Confidence its
  app credentials.
- LiveFaireClient will call Faire's real API. It already sends the two
  headers Faire's documentation describes (app credentials + the Company's
  OAuth token), but the order and product field names have NOT been checked
  against Faire's documentation yet, so it refuses to run until that's done.
  See README.md, "Connecting real Faire".

V1 is read-only: nothing here writes to Faire.
"""
import base64
import json
from dataclasses import dataclass, field
from datetime import datetime

import httpx
from django.conf import settings

# Faire order states, normalised. ASSUMPTION to verify against Faire's docs:
# the real state names may differ.
COUNTED_STATES = {"ACCEPTED", "PROCESSING", "PRE_TRANSIT", "IN_TRANSIT", "SHIPPED", "DELIVERED"}
CANCELLED_STATES = {"CANCELED", "CANCELLED"}


class FaireUnavailable(Exception):
    """Faire could not be reached or answered with an error. Safe to retry later."""


@dataclass
class FaireLine:
    external_item_id: str
    quantity: int
    sku: str = ""
    name: str = ""


@dataclass
class FaireOrder:
    external_order_id: str
    state: str
    placed_at: datetime
    updated_at: str  # used as the sync bookmark (ISO date-time text)
    lines: list = field(default_factory=list)


@dataclass
class FaireProduct:
    external_item_id: str
    sku: str
    name: str
    inventory: int | None = None


def client_for(channel):
    if channel.mode == channel.SAMPLE:
        return SampleFaireClient()
    return LiveFaireClient(channel)


class SampleFaireClient:
    def __init__(self, folder=None):
        self.folder = folder or settings.FAIRE_SAMPLE_DIR

    def _load(self, name):
        path = self.folder / name
        if not path.exists():
            return []
        return json.loads(path.read_text())

    def list_orders_since(self, cursor):
        orders = []
        for raw in self._load("orders.json"):
            if cursor and raw["updated_at"] <= cursor:
                continue
            orders.append(FaireOrder(
                external_order_id=raw["id"],
                state=raw["state"].upper(),
                placed_at=datetime.fromisoformat(raw["placed_at"]),
                updated_at=raw["updated_at"],
                lines=[FaireLine(l["item_id"], int(l["quantity"]), l.get("sku", ""), l.get("name", ""))
                       for l in raw["items"]],
            ))
        return sorted(orders, key=lambda o: o.updated_at)

    def list_products(self):
        return [FaireProduct(p["item_id"], p["sku"], p["name"], p.get("inventory"))
                for p in self._load("products.json")]


class LiveFaireClient:
    """Real Faire API calls. Headers follow the Faire excerpt the project owner supplied."""

    def __init__(self, channel, timeout=10.0):
        self.channel = channel
        self.timeout = timeout

    def _headers(self):
        app_id, secret = settings.FAIRE_APPLICATION_ID, settings.FAIRE_APPLICATION_SECRET
        if not (app_id and secret and self.channel.oauth_access_token):
            raise FaireUnavailable("Faire app credentials or this Company's Faire token are missing.")
        creds = base64.b64encode(f"{app_id}:{secret}".encode()).decode()
        return {
            "X-FAIRE-APP-CREDENTIALS": creds,
            "X-FAIRE-OAUTH-ACCESS-TOKEN": self.channel.oauth_access_token,
        }

    def _get(self, path, params=None):
        try:
            response = httpx.get(
                f"{settings.FAIRE_API_BASE_URL}{path}", headers=self._headers(), params=params, timeout=self.timeout
            )
            response.raise_for_status()
            return response.json()
        except httpx.HTTPError as exc:
            raise FaireUnavailable(str(exc)) from exc

    def list_orders_since(self, cursor):
        raise NotImplementedError(
            "Live Faire orders are not wired up yet: check Faire's order endpoint and field names, "
            "then map them to FaireOrder here. See README.md, 'Connecting real Faire'."
        )

    def list_products(self):
        raise NotImplementedError(
            "Live Faire products are not wired up yet. See README.md, 'Connecting real Faire'."
        )
