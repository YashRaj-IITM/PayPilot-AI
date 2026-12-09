"""Shared fixtures. Every test gets its own temporary SQLite file, set before
the app binds its database, so tests can never touch instance/paypilot.db."""
import copy
import itertools
import threading
import time

import pytest

from app import create_app, db
from app.services.paypal_service import PayPalError, PayPalUnknownOutcome


@pytest.fixture
def app(tmp_path, monkeypatch, request):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    db_path = tmp_path / "test.db"
    app = create_app({
        "TESTING": True,
        "DEMO_MODE": False,
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_path}",
        "CHECKOUT_PENDING_SECONDS": 45,
        "PAYMENT_MODE": "paypal_sandbox",   # PayPal functions are faked below
        "FRONTEND_DIST": "",
        **getattr(request, "param", {}),
    })
    with app.app_context():
        # Guard: prove the engine points at the temporary file.
        assert db.engine.url.database == str(db_path)
    yield app
    with app.app_context():
        db.session.remove()
        db.engine.dispose()


@pytest.fixture
def client(app):
    return app.test_client()


class FakePayPal:
    """Stand-in for PayPal's Orders API (MOCK, not PayPal Sandbox).

    Mirrors PayPal-Request-Id idempotency: the same request ID returns the
    same order. Behaviours can be queued to simulate timeouts and refusals.
    """

    def __init__(self):
        self.create_calls = []
        self.get_calls = []
        self.capture_calls = []
        self.orders = {}
        self.by_request_id = {}
        self.create_behaviour = []
        self.get_behaviour = []
        self._ids = itertools.count(1)
        self._lock = threading.Lock()

    @property
    def distinct_orders(self):
        return len(self.orders)

    def create_order(self, amount, currency, description, procurement_id,
                     transaction_id=None, request_id=None, return_url=None,
                     cancel_url=None, frontend_base=None):
        with self._lock:
            self.create_calls.append({"request_id": request_id, "amount": str(amount),
                                      "currency": currency, "return_url": return_url,
                                      "cancel_url": cancel_url})
            behaviour = self.create_behaviour.pop(0) if self.create_behaviour else None
        if behaviour == "slow":
            time.sleep(0.6)
        if behaviour == "timeout_before":
            raise PayPalUnknownOutcome("Timed out before PayPal created anything")
        if behaviour == "refuse_422":
            raise PayPalError("PayPal API returned HTTP 422", status=422)
        with self._lock:
            if request_id in self.by_request_id:
                order = self.orders[self.by_request_id[request_id]]
            else:
                order_id = f"FAKE-ORDER-{next(self._ids):03d}"
                order = {
                    "id": order_id, "status": "CREATED",
                    "amount": str(amount), "currency": currency,
                    "links": [{"rel": "approve",
                               "href": f"https://sandbox.example/approve/{order_id}"}],
                }
                self.orders[order_id] = order
                self.by_request_id[request_id] = order_id
        if behaviour == "timeout_after":
            raise PayPalUnknownOutcome("Order created but the response was lost")
        return copy.deepcopy(order)

    def get_order(self, order_id):
        with self._lock:
            self.get_calls.append(order_id)
        with self._lock:
            behaviour = self.get_behaviour.pop(0) if self.get_behaviour else None
        if behaviour == "slow":
            time.sleep(0.6)
        if behaviour == "unknown":
            raise PayPalUnknownOutcome("Timed out")
        if order_id not in self.orders:
            raise PayPalError("Not found", status=404)
        return copy.deepcopy(self.orders[order_id])

    def capture_order(self, order_id):
        self.capture_calls.append(order_id)
        order = self.orders[order_id]
        order["status"] = "COMPLETED"
        return {
            "id": order_id, "status": "COMPLETED",
            "purchase_units": [{"payments": {"captures": [{
                "id": f"CAP-{order_id}", "status": "COMPLETED",
                "amount": {"value": order["amount"], "currency_code": order["currency"]},
            }]}}],
        }


@pytest.fixture
def fake_paypal(monkeypatch):
    fake = FakePayPal()
    import app.routes.payments as payments_routes
    monkeypatch.setattr(payments_routes, "create_order", fake.create_order)
    monkeypatch.setattr(payments_routes, "get_order", fake.get_order)
    monkeypatch.setattr(payments_routes, "capture_order", fake.capture_order)
    return fake


@pytest.fixture
def make_case(client):
    """Create the poster purchase: $600 budget, $480 quote Q-2041, approved."""

    def _make(invoice=None, approve=True):
        created = client.post("/api/procurements", json={
            "title": "Spring Fest posters",
            "description": "200 A3 posters for a fictional student club.",
            "budget_amount": 600,
            "quotes": [{
                "supplier_name": "Campus Print Co.", "reference": "Q-2041",
                "payee": "billing@campusprint.example",
                "item_description": "200 A3 posters", "unit_price": "2.40",
                "quantity": 200, "delivery_days": 4,
            }],
        })
        assert created.status_code == 201, created.get_json()
        procurement = created.get_json()["procurement"]
        case = {"procurement_id": procurement["id"],
                "quote_id": procurement["quotes"][0]["id"]}
        if not approve:
            return case
        approved = client.post(f"/api/procurements/{case['procurement_id']}/approve",
                               json={"quote_id": case["quote_id"],
                                     "approved_by": "Priya (treasurer)"})
        assert approved.status_code == 201, approved.get_json()
        case["transaction_id"] = approved.get_json()["transaction_id"]
        if invoice is not None:
            response = versioned_post(client, f"/api/payments/{case['transaction_id']}/invoices",
                                      invoice)
            assert response.status_code == 201, response.get_json()
            case["invoice"] = response.get_json()
        return case

    return _make


@pytest.fixture
def checkout(client):
    def _checkout(case):
        return client.post(
            f"/api/procurements/{case['procurement_id']}/payment/create",
            json={"transaction_id": case["transaction_id"]},
        )
    return _checkout


@pytest.fixture
def review(client):
    def _review(case):
        response = client.get(f"/api/procurements/{case['procurement_id']}/review")
        assert response.status_code == 200
        return response.get_json()
    return _review


def versioned_post(client, url, body):
    """POST an invoice or revision the way the app does: with the case's
    current version (required for user edits)."""
    transaction_id = int(url.split("/")[3])
    for case in client.get("/api/cases").get_json()["cases"]:
        view = client.get(f"/api/procurements/{case['id']}/review").get_json()
        if view.get("transaction") and view["transaction"]["id"] == transaction_id:
            return client.post(url, json={**body, "expected_version": view["version"]})
    return client.post(url, json=body)
