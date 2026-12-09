"""Regression tests for issues found by an independent code review.
PayPal is MOCKED (FakePayPal). Races are reproduced deterministically by
acting on a stale object, or with threads and a slowed-down fake."""
import threading

import pytest

from conftest import versioned_post

from app import db
from app.models.procurement import ProcurementRequest, PaymentTransaction
from app.models.payment_safety import Invoice
from app.services.payment_workflow import (
    WorkflowError, approve_quote, approve_revision, receive_invoice,
)

pytestmark = pytest.mark.mocked_paypal

MATCHING = {"invoice_number": "INV-1", "quote_reference": "Q-2041",
            "currency": "USD", "amount": "480.00", "payee": "billing@campusprint.example"}
CHANGED = {**MATCHING, "invoice_number": "INV-2", "amount": "540.00"}


def _concurrently(sql, **params):
    """Change the database from another connection, the way a second request
    would, leaving this session's already-loaded objects stale."""
    with db.engine.begin() as connection:
        connection.execute(db.text(sql), params)


def _set_status(transaction_id, status):
    _concurrently("UPDATE payment_transactions SET status = :s WHERE id = :i",
                  s=status, i=transaction_id)


# 1. Timeout, then a 4xx on the retry, must not lead to a second order.
def test_timeout_then_refused_retry_keeps_request_id(app, make_case, checkout,
                                                     review, fake_paypal):
    case = make_case(MATCHING)
    fake_paypal.create_behaviour = ["timeout_after", "refuse_422"]
    app.config["CHECKOUT_PENDING_SECONDS"] = 0

    assert checkout(case).status_code == 503        # order created, reply lost
    refused = checkout(case)                        # PayPal says 4xx this time
    assert refused.status_code == 502 and refused.get_json()["pending"] is True
    assert review(case)["transaction"]["status"] == "ORDER_PENDING"
    assert checkout(case).status_code == 201

    ids = {c["request_id"] for c in fake_paypal.create_calls}
    assert len(ids) == 1                            # never a new request ID
    assert fake_paypal.distinct_orders == 1


# 2. A revision decided on stale data cannot change the amount after checkout.
def test_revision_cannot_change_amount_after_checkout_started(app, make_case):
    case = make_case(CHANGED)
    with app.app_context():
        stale = db.session.get(PaymentTransaction, case["transaction_id"])
        assert stale.status == "APPROVED"
        _set_status(case["transaction_id"], "ORDER_PENDING")   # checkout claimed
        assert stale.status == "APPROVED"       # this request still sees APPROVED
        with pytest.raises(WorkflowError) as error:
            approve_revision(stale, case["invoice"]["invoice"]["id"], "Sam",
                             "Confirmed by phone: lamination", "540.00")
        assert error.value.status == 409
        fresh = db.session.get(PaymentTransaction, case["transaction_id"])
        db.session.refresh(fresh)
        assert str(fresh.amount) == "480.00"


def test_capture_amount_mismatch_is_recorded_not_lost(make_case, client, checkout,
                                                      review, fake_paypal):
    case = make_case(MATCHING)
    order = checkout(case).get_json()
    fake_paypal.orders[order["paypal_order_id"]]["amount"] = "540.00"

    response = client.post(f"/api/payments/{case['transaction_id']}/capture",
                           json={"order_id": order["paypal_order_id"]})

    assert response.status_code == 502 and response.get_json()["needs_review"] is True
    view = review(case)
    assert view["transaction"]["status"] == "NEEDS_REVIEW"
    assert view["transaction"]["paypal_capture_id"] == f"CAP-{order['paypal_order_id']}"
    assert view["events"][-1]["event_type"] == "CAPTURE_MISMATCH"
    assert checkout(case).status_code == 409


# 3. An invoice cannot attach once checkout is claimed, and checkout re-checks
#    the invoice after claiming.
def test_invoice_refused_once_checkout_claimed(app, make_case):
    case = make_case(MATCHING)
    with app.app_context():
        stale = db.session.get(PaymentTransaction, case["transaction_id"])
        _set_status(case["transaction_id"], "ORDER_PENDING")
        assert stale.status == "APPROVED"       # this request still sees APPROVED
        with pytest.raises(WorkflowError) as error:
            receive_invoice(stale, {**MATCHING, "amount": "590.00"})
        assert error.value.status == 409
        assert Invoice.query.filter_by(amount=590).count() == 0


def test_checkout_rechecks_invoice_after_claim(app, make_case, checkout, review,
                                               fake_paypal, monkeypatch):
    case = make_case(MATCHING)
    import app.routes.payments as routes
    real = routes.evaluate_checkout
    calls = {"n": 0}

    def racing_evaluate(transaction):
        result = real(transaction)
        calls["n"] += 1
        if calls["n"] == 1:   # a held invoice lands just after the first check
            db.session.add(Invoice(procurement_id=case["procurement_id"],
                                   transaction_id=case["transaction_id"],
                                   invoice_number="INV-LATE", quote_reference="Q-2041",
                                   amount=590, currency="USD"))
            db.session.commit()
        return result

    monkeypatch.setattr(routes, "evaluate_checkout", racing_evaluate)
    response = checkout(case)

    assert response.status_code == 409 and response.get_json()["hold"] is True
    assert fake_paypal.create_calls == []
    assert review(case)["transaction"]["status"] == "APPROVED"


# 4. Two clicks after an order is voided start exactly one new order.
def test_concurrent_retries_after_voided_order_create_one_new_order(
        app, make_case, checkout, fake_paypal):
    case = make_case(MATCHING)
    first = checkout(case).get_json()
    fake_paypal.orders[first["paypal_order_id"]]["status"] = "VOIDED"
    # One click looks the order up quickly; the other is slow and acts later,
    # after the first has already started a new order.
    fake_paypal.get_behaviour = [None, "slow"]
    results = []

    def click():
        with app.test_client() as c:
            r = c.post(f"/api/procurements/{case['procurement_id']}/payment/create",
                       json={"transaction_id": case["transaction_id"]})
            results.append(r.status_code)

    threads = [threading.Thread(target=click) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # Either the slow click is refused (409) or, if it arrives after the new
    # order exists, it reuses that order (200). Never a second new order.
    assert results.count(201) == 1 and set(results) <= {200, 201, 409}
    assert fake_paypal.distinct_orders == 2          # the voided one + one new


# 5. A late failure from an old attempt cannot undo a newer success.
def test_late_failure_cannot_undo_newer_order(app, make_case, review, fake_paypal):
    case = make_case(MATCHING)
    app.config["CHECKOUT_PENDING_SECONDS"] = 0
    fake_paypal.create_behaviour = ["slow_refuse", None]
    original = fake_paypal.create_order

    def create(*args, **kwargs):
        with fake_paypal._lock:
            behaviour = fake_paypal.create_behaviour[0] if fake_paypal.create_behaviour else None
            if behaviour == "slow_refuse":
                fake_paypal.create_behaviour.pop(0)
        if behaviour == "slow_refuse":
            import time
            time.sleep(0.8)
            from app.services.paypal_service import PayPalError
            raise PayPalError("HTTP 429 too many requests", status=429)
        return original(*args, **kwargs)

    import app.routes.payments as routes
    routes_create = routes.create_order
    routes.create_order = create
    try:
        results = {}

        def attempt(name, delay):
            import time
            time.sleep(delay)
            with app.test_client() as c:
                r = c.post(f"/api/procurements/{case['procurement_id']}/payment/create",
                           json={"transaction_id": case["transaction_id"]})
                results[name] = r.status_code

        # A claims first and is slow; B claims after A's window (0 s) and wins.
        a = threading.Thread(target=attempt, args=("A", 0))
        b = threading.Thread(target=attempt, args=("B", 0.3))
        a.start(); b.start(); a.join(); b.join()
    finally:
        routes.create_order = routes_create

    view = review(case)
    assert view["transaction"]["status"] == "ORDER_CREATED"
    assert view["transaction"]["paypal_order_id"] is not None
    assert fake_paypal.distinct_orders == 1


# 6. Two simultaneous approvals create one payment.
def test_stale_second_approval_is_refused(app, make_case):
    case = make_case(approve=False)
    with app.app_context():
        stale = db.session.get(ProcurementRequest, case["procurement_id"])
        _concurrently("UPDATE procurement_requests SET status = 'APPROVED' WHERE id = :i",
                      i=case["procurement_id"])
        assert stale.status == "DRAFT"          # this request still sees DRAFT
        with pytest.raises(WorkflowError) as error:
            approve_quote(stale, case["quote_id"], "Priya")
        assert error.value.status == 409
        assert PaymentTransaction.query.count() == 0


# 7. Amounts are parsed strictly.
@pytest.mark.parametrize("bad", ["0.001", "1e-9", "4,80", "4_80", "480.004",
                                 "٤٨٠", "-480", "480.", "$", "NaN", "Infinity"])
def test_odd_amounts_are_rejected(client, make_case, bad):
    case = make_case(approve=True)
    r = versioned_post(client, f"/api/payments/{case['transaction_id']}/invoices", {**MATCHING, "amount": bad})
    assert r.status_code == 400, (bad, r.get_json())


@pytest.mark.parametrize("good, expected", [("480", "480.00"), ("480.0", "480.00"),
                                            ("$480.00", "480.00"),
                                            ("1,480.00", "1480.00"), (480, "480.00"),
                                            (480.0, "480.00")])
def test_plain_amounts_are_accepted(client, make_case, good, expected):
    case = make_case(approve=True)
    r = versioned_post(client, f"/api/payments/{case['transaction_id']}/invoices", {**MATCHING, "amount": good})
    assert r.status_code == 201 and r.get_json()["invoice"]["amount"] == expected


def test_quote_price_that_rounds_to_zero_is_rejected(client):
    r = client.post("/api/procurements", json={
        "title": "t", "description": "d", "budget_amount": 100,
        "quotes": [{"supplier_name": "S", "item_description": "x",
                    "unit_price": "0.001", "quantity": 1}]})
    assert r.status_code == 400


# 8. A payment approved by the November version gives a clear message, not 500.
def test_legacy_approval_without_record_gives_clear_error(app, client, make_case, review):
    case = make_case(approve=False)
    with app.app_context():
        db.session.add(PaymentTransaction(procurement_id=case["procurement_id"],
                                          quote_id=case["quote_id"], amount=480,
                                          currency="USD", status="APPROVED",
                                          approval_confirmed=True))
        db.session.commit()
        tx_id = PaymentTransaction.query.one().id

    r = versioned_post(client, f"/api/payments/{tx_id}/invoices", MATCHING)

    assert r.status_code == 409 and "before invoice checks existed" in r.get_json()["error"]
    view = review(case)
    assert view["checkout"]["allowed"] is False


def test_unknown_order_status_creates_no_new_order(make_case, checkout, fake_paypal):
    case = make_case(MATCHING)
    first = checkout(case).get_json()
    fake_paypal.orders[first["paypal_order_id"]]["status"] = "SOMETHING_NEW"

    response = checkout(case)

    assert response.status_code == 503 and response.get_json()["pending"] is True
    assert fake_paypal.distinct_orders == 1
