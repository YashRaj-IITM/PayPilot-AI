"""Private demo workspaces, stale-tab protection and the changed-recipient
case. Demo mode with simulated checkout; no PayPal calls."""
from urllib.parse import parse_qs, urlsplit

import pytest

from conftest import versioned_post

from app import db
from app.models.payment_safety import DecisionEvent, SimulatedOrder

DEMO = {"DEMO_MODE": True, "PAYMENT_MODE": "simulated"}
ORIGIN = {"Origin": "http://localhost:5173"}
demo_app = pytest.mark.parametrize("app", [DEMO], indirect=True)


def open_demo(client):
    response = client.get("/api/cases")
    assert response.status_code == 200, response.get_json()
    return {c["title"].split("(")[1].rstrip(")"): c for c in response.get_json()["cases"]}


def view(client, case_id):
    response = client.get(f"/api/procurements/{case_id}/review")
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def pay(client, v, **extra):
    return client.post(f"/api/procurements/{v['procurement']['id']}/payment/create",
                       json={"transaction_id": v["transaction"]["id"], **extra},
                       headers=ORIGIN)


@demo_app
def test_each_visitor_gets_private_cases(app):
    alice, bob = app.test_client(), app.test_client()
    a_cases, b_cases = open_demo(alice), open_demo(bob)

    assert set(a_cases) == set(b_cases) == {
        "amount changed", "recipient changed", "matching invoice", "total missing"}
    assert not {c["id"] for c in a_cases.values()} & {c["id"] for c in b_cases.values()}

    # Alice pays her matching case and then resets her demo.
    a_match = view(alice, a_cases["matching invoice"]["id"])
    order = pay(alice, a_match).get_json()
    order_id = parse_qs(urlsplit(order["approval_url"]).query)["order"][0]
    assert alice.post(f"/api/simulated-checkout/{order_id}/approve").status_code == 200
    assert alice.post("/api/demo/reset").status_code == 200

    # Bob's cases are untouched, and Alice's IDs are invisible to him.
    b_match = view(bob, b_cases["matching invoice"]["id"])
    assert b_match["transaction"]["status"] == "APPROVED"
    assert b_match["checkout"]["orders_created"] == 0
    a_id = a_cases["amount changed"]["id"]
    tx_a = view(alice, open_demo(alice)["amount changed"]["id"])["transaction"]["id"]
    assert bob.get(f"/api/procurements/{a_id}/review").status_code == 404
    assert bob.post(f"/api/payments/{tx_a}/invoices", json={"amount": "1"}).status_code == 404
    assert bob.post(f"/api/payments/{tx_a}/revisions", json={"invoice_id": 1}).status_code == 404
    assert bob.post(f"/api/procurements/{a_id}/payment/create",
                    json={"transaction_id": tx_a}).status_code == 404
    assert bob.post(f"/api/payments/{tx_a}/capture", json={"order_id": "x"}).status_code == 404
    assert bob.get(f"/api/simulated-checkout/{order_id}").status_code == 404
    assert bob.post(f"/api/simulated-checkout/{order_id}/approve").status_code == 404


@demo_app
def test_reset_only_rebuilds_your_own_cases(app):
    alice, bob = app.test_client(), app.test_client()
    open_demo(alice)
    b_ids = {c["id"] for c in open_demo(bob).values()}

    alice.post("/api/demo/reset")

    assert {c["id"] for c in open_demo(bob).values()} == b_ids
    assert len(open_demo(alice)) == 4


@demo_app
def test_api_without_a_demo_session_is_refused(app, client):
    response = client.post("/api/demo/reset")
    assert response.status_code == 409
    assert "Reload the page" in response.get_json()["error"]
    assert client.get("/api/health").status_code == 200


@demo_app
def test_session_cookie_is_private(app, client):
    response = client.get("/api/cases")
    cookie = response.headers["Set-Cookie"]
    assert "paypilot_demo=" in cookie and "HttpOnly" in cookie and "SameSite=Lax" in cookie


@demo_app
def test_edit_from_a_stale_tab_is_rejected(app, client):
    cases = open_demo(client)
    old = view(client, cases["amount changed"]["id"])           # tab 1 loads
    tx = old["transaction"]["id"]
    fresh = client.post(f"/api/payments/{tx}/invoices",          # tab 2 corrects
                        json={"invoice_number": "INV-B", "quote_reference": "Q-2041",
                              "currency": "USD", "amount": "480.00",
                              "payee": "billing@campusprint.example",
                              "expected_version": old["version"]})
    assert fresh.status_code == 201

    stale = client.post(f"/api/payments/{tx}/revisions", json={  # tab 1 acts late
        "invoice_id": old["latest_invoice"]["id"], "approved_by": "Sam",
        "reason": "Approving from an old tab", "amount": "540.00",
        "expected_version": old["version"]})

    assert stale.status_code == 409 and stale.get_json()["stale"] is True
    assert [a["kind"] for a in view(client, old["procurement"]["id"])["approvals"]] == ["ORIGINAL"]
    stale_pay = pay(client, old, expected_version=old["version"])
    assert stale_pay.status_code == 409 and stale_pay.get_json()["stale"] is True


@demo_app
def test_changed_recipient_is_held_with_zero_orders(app, client):
    case = view(client, open_demo(client)["recipient changed"]["id"])
    check = case["check"]

    assert check["status"] == "HOLD" and check["problem_fields"] == ["payee"]
    payee = next(f for f in check["fields"] if f["field"] == "payee")
    assert (payee["approved"], payee["invoiced"]) == (
        "billing@campusprint.example", "payments@campusprint-billing.example")
    assert [f["status"] for f in check["fields"] if f["field"] != "payee"] == ["match"] * 3
    assert check["revision_allowed"] is False

    attempt = pay(client, case, expected_version=case["version"])   # "Try simulated payment"

    assert attempt.status_code == 409 and attempt.get_json()["hold"] is True
    with app.app_context():
        assert SimulatedOrder.query.count() == 0
        held = DecisionEvent.query.filter_by(
            procurement_id=case["procurement"]["id"], event_type="CHECKOUT_HELD").all()
        assert len(held) == 1 and "No payment order created" in held[0].message
    assert view(client, case["procurement"]["id"])["checkout"]["orders_created"] == 0


@demo_app
def test_amount_revision_never_clears_a_recipient_mismatch(app, client):
    case = view(client, open_demo(client)["amount changed"]["id"])
    tx = case["transaction"]["id"]
    both = versioned_post(client, f"/api/payments/{tx}/invoices", {
        "invoice_number": "INV-X", "quote_reference": "Q-2041", "currency": "USD",
        "amount": "540.00", "payee": "payments@campusprint-billing.example"})
    assert both.get_json()["check"]["problem_fields"] == ["amount", "payee"]

    revision = versioned_post(client, f"/api/payments/{tx}/revisions", {
        "invoice_id": both.get_json()["invoice"]["id"], "approved_by": "Sam",
        "reason": "Trying to approve past a changed recipient", "amount": "540.00"})

    assert revision.status_code == 409
    assert pay(client, view(client, case["procurement"]["id"])).status_code == 409


@demo_app
def test_corrected_recipient_unblocks_checkout(app, client):
    case = view(client, open_demo(client)["recipient changed"]["id"])
    corrected = versioned_post(client, f"/api/payments/{case['transaction']['id']}/invoices", {
        "invoice_number": "INV-3304-B", "quote_reference": "Q-2041", "currency": "USD",
        "amount": "480.00", "payee": "Billing@CampusPrint.example "})

    assert corrected.get_json()["check"]["status"] == "MATCH"
    assert pay(client, view(client, case["procurement"]["id"])).status_code == 201
