"""Simulated checkout (PAYMENT_MODE=simulated): the in-app stand-in for PayPal
that lets judges finish the flow without a PayPal account. No PayPal calls."""
from urllib.parse import parse_qs, urlsplit

import pytest

from app import create_app
from app.models.payment_safety import SimulatedOrder

SIMULATED = {"PAYMENT_MODE": "simulated"}
MATCHING = {"invoice_number": "INV-1", "quote_reference": "Q-2041",
            "currency": "USD", "amount": "480.00", "payee": "billing@campusprint.example"}
CHANGED = {**MATCHING, "amount": "540.00"}
ORIGIN = {"Origin": "http://localhost:5173"}


def _pay(client, case):
    return client.post(f"/api/procurements/{case['procurement_id']}/payment/create",
                       json={"transaction_id": case["transaction_id"]}, headers=ORIGIN)


def _decide(client, approval_url, decision):
    order_id = parse_qs(urlsplit(approval_url).query)["order"][0]
    response = client.post(f"/api/simulated-checkout/{order_id}/{decision}")
    assert response.status_code == 200, response.get_json()
    return order_id, response.get_json()["redirect"]


@pytest.mark.parametrize("app", [SIMULATED], indirect=True)
def test_full_simulated_payment(app, client, make_case, review):
    case = make_case(MATCHING)
    order = _pay(client, case).get_json()

    assert order["approval_url"].startswith("http://localhost:5173/simulated-checkout?order=SIM-")
    order_id, redirect = _decide(client, order["approval_url"], "approve")
    assert redirect.startswith(
        f"http://localhost:5173/payment/success?transaction_id={case['transaction_id']}&token={order_id}")

    captured = client.post(f"/api/payments/{case['transaction_id']}/capture",
                           json={"order_id": order_id})

    assert captured.status_code == 200 and captured.get_json()["status"] == "COMPLETED"
    view = review(case)
    assert view["procurement"]["status"] == "PAID"
    assert "Simulated checkout confirmed the payment: $480.00" in view["events"][-1]["message"]


@pytest.mark.parametrize("app", [SIMULATED], indirect=True)
def test_held_invoice_creates_no_simulated_order(app, client, make_case):
    case = make_case(CHANGED)

    assert _pay(client, case).status_code == 409
    with app.app_context():
        assert SimulatedOrder.query.count() == 0


@pytest.mark.parametrize("app", [SIMULATED], indirect=True)
def test_cancel_then_retry_reuses_the_simulated_order(app, client, make_case, review):
    case = make_case(MATCHING)
    first = _pay(client, case).get_json()
    _, redirect = _decide(client, first["approval_url"], "cancel")
    assert redirect.startswith("http://localhost:5173/payment/cancel?token=SIM-")

    second = _pay(client, case).get_json()

    assert second["reused_existing_order"] is True
    assert second["paypal_order_id"] == first["paypal_order_id"]
    with app.app_context():
        assert SimulatedOrder.query.count() == 1
    assert review(case)["checkout"]["orders_created"] == 1


@pytest.mark.parametrize("app", [SIMULATED], indirect=True)
def test_capture_before_payer_approval_is_refused(app, client, make_case, review):
    case = make_case(MATCHING)
    order = _pay(client, case).get_json()

    response = client.post(f"/api/payments/{case['transaction_id']}/capture",
                           json={"order_id": order["paypal_order_id"]})

    assert response.status_code == 502
    assert review(case)["transaction"]["status"] == "ORDER_CREATED"


def test_simulated_endpoints_are_off_in_sandbox_mode(client):
    assert client.get("/api/simulated-checkout/SIM-X").status_code == 404
    assert client.post("/api/simulated-checkout/SIM-X/approve").status_code == 404


def test_return_urls_follow_the_browser_origin(client, make_case, fake_paypal):
    case = make_case(MATCHING)
    client.post(f"/api/procurements/{case['procurement_id']}/payment/create",
                json={"transaction_id": case["transaction_id"]},
                headers={"Origin": "http://127.0.0.1:5173"})

    call = fake_paypal.create_calls[0]
    assert call["return_url"] == (
        f"http://127.0.0.1:5173/payment/success?transaction_id={case['transaction_id']}")
    assert call["cancel_url"] == "http://127.0.0.1:5173/payment/cancel"


def test_unknown_origin_is_not_used_for_return_urls(client, make_case, fake_paypal):
    case = make_case(MATCHING)
    client.post(f"/api/procurements/{case['procurement_id']}/payment/create",
                json={"transaction_id": case["transaction_id"]},
                headers={"Origin": "https://evil.example"})

    assert fake_paypal.create_calls[0]["return_url"].startswith("http://localhost/payment/success")


def test_flask_serves_the_built_frontend(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>PayPilot</title>")
    (dist / "assets" / "app.js").write_text("console.log('ok')")
    app = create_app({"TESTING": True, "FRONTEND_DIST": str(dist),
                      "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'x.db'}"})
    client = app.test_client()

    assert b"PayPilot" in client.get("/").data
    assert b"PayPilot" in client.get("/payment/success?token=X").data
    assert b"console.log" in client.get("/assets/app.js").data
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/does-not-exist").status_code == 404
    assert client.get("/../config.py").status_code in (404, 200)
    assert b"SECRET_KEY" not in client.get("/../config.py").data
