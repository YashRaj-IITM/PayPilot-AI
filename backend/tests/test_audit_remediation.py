"""Regression tests for the independent technical audit (Claude Code CLI).
PayPal is mocked (FakePayPal) or simulated; no real PayPal calls."""
import threading
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from app import db
from app.models.payment_safety import ApprovalRecord, DecisionEvent, DemoWorkspace
from app.models.procurement import PaymentTransaction, ProcurementRequest
from conftest import versioned_post

PAYEE = "billing@campusprint.example"
OTHER = "payments@campusprint-billing.example"
MATCHING = {"invoice_number": "INV-1", "quote_reference": "Q-2041",
            "currency": "USD", "amount": "480.00", "payee": PAYEE}
DEMO = {"DEMO_MODE": True, "PAYMENT_MODE": "simulated"}


def _request(client, payee=PAYEE, **quote):
    body = {"title": "Posters", "description": "d", "budget_amount": 600, "quotes": [{
        "supplier_name": "Print", "item_description": "posters", "unit_price": "480",
        "quantity": 1, "reference": "Q-2041", **({"payee": payee} if payee else {}), **quote}]}
    return client.post("/api/procurements", json=body)


# ------------------------------------------------------------ recipient (P0)

def test_api_created_quotes_keep_the_payee(client):
    created = _request(client).get_json()["procurement"]
    assert created["quotes"][0]["payee"] == PAYEE
    added = client.post(f"/api/procurements/{created['id']}/quotes", json={
        "supplier_name": "B", "item_description": "x", "unit_price": "1", "quantity": 1,
        "payee": "accounts@b.example"})
    assert added.get_json()["quote"]["payee"] == "accounts@b.example"


def test_invalid_payee_is_rejected(client):
    assert _request(client, payee="not an email").status_code == 400


def test_matching_recipient_allows_checkout(make_case, checkout, fake_paypal):
    case = make_case(MATCHING)
    payee = next(f for f in case["invoice"]["check"]["fields"] if f["field"] == "payee")
    assert payee["status"] == "match"
    assert checkout(case).status_code == 201


def test_changed_recipient_holds_with_zero_order_calls(make_case, checkout, fake_paypal):
    case = make_case({**MATCHING, "payee": OTHER})
    assert case["invoice"]["check"]["problem_fields"] == ["payee"]
    assert checkout(case).status_code == 409
    assert fake_paypal.create_calls == []


def test_quote_without_payee_cannot_be_approved(client):
    created = _request(client, payee=None).get_json()["procurement"]
    response = client.post(f"/api/procurements/{created['id']}/approve", json={
        "quote_id": created["quotes"][0]["id"], "approved_by": "Priya"})
    assert response.status_code == 400
    assert "no pay-to account" in response.get_json()["error"]


def test_legacy_approval_without_recipient_fails_closed(app, client, make_case,
                                                        checkout, fake_paypal):
    case = make_case(invoice=None)
    with app.app_context():   # an approval recorded before recipient checks existed
        db.session.execute(db.update(ApprovalRecord)
                           .where(ApprovalRecord.transaction_id == case["transaction_id"])
                           .values(payee=None))
        db.session.commit()
    response = versioned_post(client, f"/api/payments/{case['transaction_id']}/invoices",
                              MATCHING)
    check = response.get_json()["check"]
    payee = next(f for f in check["fields"] if f["field"] == "payee")
    assert check["status"] == "HOLD" and payee["status"] == "unverifiable"
    assert "no recorded pay-to account" in payee["explanation"]
    assert checkout(case).status_code == 409 and fake_paypal.create_calls == []


def test_missing_invoice_recipient_is_held(make_case, checkout, fake_paypal):
    case = make_case({k: v for k, v in MATCHING.items() if k != "payee"})
    payee = next(f for f in case["invoice"]["check"]["fields"] if f["field"] == "payee")
    assert payee["status"] == "missing"
    assert checkout(case).status_code == 409 and fake_paypal.create_calls == []


@pytest.mark.parametrize("payee", [OTHER, None])
def test_amount_revision_never_bypasses_recipient_problems(client, make_case, payee):
    invoice = {**MATCHING, "amount": "540.00"}
    invoice.pop("payee")
    if payee:
        invoice["payee"] = payee
    case = make_case(invoice)
    response = versioned_post(client, f"/api/payments/{case['transaction_id']}/revisions", {
        "invoice_id": case["invoice"]["invoice"]["id"], "approved_by": "Sam",
        "reason": "Trying to approve past a recipient problem", "amount": "540.00"})
    assert response.status_code == 409


# ------------------------------------------------------- stale edits (P1)

def test_invoice_and_revision_require_a_version(client, make_case):
    case = make_case({**MATCHING, "amount": "540.00"})
    tx = case["transaction_id"]
    no_version = client.post(f"/api/payments/{tx}/invoices", json=MATCHING)
    assert no_version.status_code == 428 and no_version.get_json()["stale"] is True
    revision = client.post(f"/api/payments/{tx}/revisions", json={
        "invoice_id": case["invoice"]["invoice"]["id"], "approved_by": "Sam",
        "reason": "No version supplied here", "amount": "540.00"})
    assert revision.status_code == 428
    stale = client.post(f"/api/payments/{tx}/invoices", json={**MATCHING, "expected_version": 1})
    assert stale.status_code == 409 and stale.get_json()["stale"] is True


# ------------------------------------------------- capture history (P1)

@pytest.mark.parametrize("app", [{"PAYMENT_MODE": "simulated"}], indirect=True)
def test_concurrent_captures_record_one_completion(app, make_case, client, review,
                                                   monkeypatch):
    case = make_case(MATCHING)
    order = client.post(f"/api/procurements/{case['procurement_id']}/payment/create",
                        json={"transaction_id": case["transaction_id"]},
                        headers={"Origin": "http://localhost:5173"}).get_json()
    order_id = parse_qs(urlsplit(order["approval_url"]).query)["order"][0]
    client.post(f"/api/simulated-checkout/{order_id}/approve")

    import app.services.simulated_checkout as sim
    real_capture = sim.capture_order

    def slow_capture(oid):
        result = real_capture(oid)
        time.sleep(0.4)   # both requests are past the gateway before either commits
        return result

    monkeypatch.setattr(sim, "capture_order", slow_capture)
    codes = []

    def capture():
        with app.test_client() as c:
            codes.append(c.post(f"/api/payments/{case['transaction_id']}/capture",
                                json={"order_id": order_id}).status_code)

    threads = [threading.Thread(target=capture) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert codes == [200, 200, 200]
    with app.app_context():
        assert DecisionEvent.query.filter_by(
            transaction_id=case["transaction_id"], event_type="PAYMENT_CAPTURED").count() == 1
    assert review(case)["transaction"]["status"] == "COMPLETED"


# ---------------------------------------------- public demo limits (P0/P1)

def _visit(app):
    c = app.test_client()
    return c, c.get("/api/cases")


@pytest.mark.parametrize("app", [{**DEMO, "DEMO_WORKSPACES_PER_IP_PER_HOUR": 3}], indirect=True)
def test_workspace_creation_is_rate_limited_per_address(app):
    codes = [_visit(app)[1].status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]


@pytest.mark.parametrize("app", [{**DEMO, "DEMO_MAX_WORKSPACES": 2}], indirect=True)
def test_workspace_creation_has_a_global_cap(app):
    codes = [_visit(app)[1].status_code for _ in range(3)]
    assert codes == [200, 200, 503]


@pytest.mark.parametrize("app", [{**DEMO, "DEMO_MAX_WORKSPACES": 3}], indirect=True)
def test_concurrent_new_visitors_cannot_exceed_the_cap(app):
    codes = []

    def visit():
        codes.append(_visit(app)[1].status_code)

    threads = [threading.Thread(target=visit) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    with app.app_context():
        assert DemoWorkspace.query.count() <= 3
    assert codes.count(200) <= 3 and set(codes) <= {200, 503}


@pytest.mark.parametrize("app", [DEMO], indirect=True)
def test_expired_workspaces_are_cleaned_up_safely(app):
    with app.app_context():   # a record outside demo workspaces must survive
        db.session.add(ProcurementRequest(title="Keep", description="d", budget_amount=1,
                                          currency="USD", status="DRAFT"))
        db.session.commit()
    old, _ = _visit(app)
    active, _ = _visit(app)
    old_case = old.get("/api/cases").get_json()["cases"][0]["id"]
    with app.app_context():
        db.session.execute(db.text(
            "UPDATE demo_workspaces SET last_seen_at = '2000-01-01 00:00:00', "
            "created_on = '2000-01-01 00:00:00' WHERE id = 1"))
        db.session.commit()

    _visit(app)   # a new visitor triggers cleanup

    with app.app_context():
        assert db.session.get(DemoWorkspace, 1) is None
        assert ProcurementRequest.query.filter_by(workspace_id=1).count() == 0
        assert ProcurementRequest.query.filter_by(workspace_id=2).count() == 4
        assert ProcurementRequest.query.filter(
            ProcurementRequest.workspace_id.is_(None)).count() == 1
    assert old.get(f"/api/procurements/{old_case}/review").status_code == 409
    assert old.get("/api/cases").status_code == 200        # recovers with fresh cases
    assert len(active.get("/api/cases").get_json()["cases"]) == 4


@pytest.mark.parametrize("app", [DEMO], indirect=True)
def test_legacy_mutations_are_off_in_the_public_demo(app):
    c, _ = _visit(app)
    case_id = c.get("/api/cases").get_json()["cases"][0]["id"]
    assert c.post("/api/procurements", json={}).status_code == 403
    assert c.post(f"/api/procurements/{case_id}/quotes", json={}).status_code == 403
    assert c.post(f"/api/procurements/{case_id}/analyze", json={}).status_code == 403


def test_request_bodies_are_size_limited(client, make_case):
    case = make_case(MATCHING)
    response = client.post(f"/api/payments/{case['transaction_id']}/invoices",
                           data="x" * 20000, content_type="application/json")
    assert response.status_code == 413


def test_quotes_per_request_are_capped(client):
    created = _request(client).get_json()["procurement"]
    quote = {"supplier_name": "B", "item_description": "x", "unit_price": "1",
             "quantity": 1, "payee": PAYEE}
    codes = [client.post(f"/api/procurements/{created['id']}/quotes", json=quote).status_code
             for _ in range(50)]
    assert codes.count(201) == 49 and codes[-1] == 400


def test_invoices_per_approval_are_capped(client, make_case):
    case = make_case(invoice=None)
    url = f"/api/payments/{case['transaction_id']}/invoices"
    codes = [versioned_post(client, url, {**MATCHING, "amount": "500"}).status_code
             for _ in range(31)]
    assert codes[:30] == [201] * 30 and codes[30] == 429
