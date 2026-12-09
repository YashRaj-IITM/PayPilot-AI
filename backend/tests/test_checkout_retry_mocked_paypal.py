"""Retries, duplicate clicks and timeouts. PayPal is MOCKED (FakePayPal), which
imitates PayPal-Request-Id idempotency. Whether real PayPal Sandbox behaves the
same way is checked separately in test_paypal_sandbox_live.py."""
import threading

import pytest


pytestmark = pytest.mark.mocked_paypal

MATCHING = {"invoice_number": "INV-1", "quote_reference": "Q-2041",
            "currency": "USD", "amount": "480.00", "payee": "billing@campusprint.example"}


def test_ordinary_retry_reuses_the_existing_order(make_case, checkout, review,
                                                  fake_paypal):
    case = make_case(MATCHING)
    first = checkout(case).get_json()

    # e.g. the treasurer cancelled on PayPal and clicked Pay again
    second = checkout(case)

    assert second.status_code == 200
    body = second.get_json()
    assert body["reused_existing_order"] is True
    assert body["paypal_order_id"] == first["paypal_order_id"]
    assert body["approval_url"] == first["approval_url"]
    assert len(fake_paypal.create_calls) == 1
    assert fake_paypal.get_calls == [first["paypal_order_id"]]
    assert fake_paypal.distinct_orders == 1
    assert review(case)["checkout"]["orders_created"] == 1


def test_duplicate_clicks_create_one_order(app, make_case, fake_paypal):
    case = make_case(MATCHING)
    fake_paypal.create_behaviour = ["slow", "slow"]
    results = []

    def click():
        with app.test_client() as c:
            r = c.post(f"/api/procurements/{case['procurement_id']}/payment/create",
                       json={"transaction_id": case["transaction_id"]})
            results.append((r.status_code, r.get_json()))

    threads = [threading.Thread(target=click) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    codes = [code for code, _ in results]
    assert codes.count(201) == 1 and set(codes) <= {200, 201, 409}, results
    assert all(b.get("pending") for c, b in results if c == 409)
    assert len(fake_paypal.create_calls) == 1
    assert fake_paypal.distinct_orders == 1


def test_timeout_keeps_checkout_pending_and_retry_reuses_request_id(
        app, make_case, checkout, review, fake_paypal):
    case = make_case(MATCHING)
    # PayPal creates the order but the response never arrives.
    fake_paypal.create_behaviour = ["timeout_after"]

    first = checkout(case)
    assert first.status_code == 503 and first.get_json()["pending"] is True
    assert review(case)["transaction"]["status"] == "ORDER_PENDING"

    # Retrying straight away is refused: the first attempt may still be running.
    too_soon = checkout(case)
    assert too_soon.status_code == 409 and too_soon.get_json()["pending"] is True
    assert len(fake_paypal.create_calls) == 1

    app.config["CHECKOUT_PENDING_SECONDS"] = 0   # the attempt has now timed out
    retry = checkout(case)

    assert retry.status_code == 201
    ids = [c["request_id"] for c in fake_paypal.create_calls]
    assert len(ids) == 2 and ids[0] == ids[1]     # same PayPal-Request-Id
    assert fake_paypal.distinct_orders == 1        # so PayPal returned one order


def test_timeout_before_creation_then_retry_creates_one_order(
        app, make_case, checkout, fake_paypal):
    case = make_case(MATCHING)
    fake_paypal.create_behaviour = ["timeout_before"]
    assert checkout(case).status_code == 503

    app.config["CHECKOUT_PENDING_SECONDS"] = 0
    assert checkout(case).status_code == 201
    ids = [c["request_id"] for c in fake_paypal.create_calls]
    assert ids[0] == ids[1]
    assert fake_paypal.distinct_orders == 1


def test_definite_refusal_resets_so_a_fresh_attempt_is_possible(
        make_case, checkout, review, fake_paypal):
    case = make_case(MATCHING)
    fake_paypal.create_behaviour = ["refuse_422"]

    assert checkout(case).status_code == 502
    assert review(case)["transaction"]["status"] == "APPROVED"

    assert checkout(case).status_code == 201
    ids = [c["request_id"] for c in fake_paypal.create_calls]
    assert ids[0] != ids[1]
    assert fake_paypal.distinct_orders == 1


def test_unknown_existing_order_status_keeps_checkout_pending(
        make_case, checkout, fake_paypal):
    case = make_case(MATCHING)
    assert checkout(case).status_code == 201
    fake_paypal.get_behaviour = ["unknown"]

    response = checkout(case)

    assert response.status_code == 503 and response.get_json()["pending"] is True
    assert len(fake_paypal.create_calls) == 1


def test_voided_order_allows_exactly_one_new_order(make_case, checkout, review,
                                                   fake_paypal):
    case = make_case(MATCHING)
    first = checkout(case).get_json()
    fake_paypal.orders[first["paypal_order_id"]]["status"] = "VOIDED"

    second = checkout(case)

    assert second.status_code == 201
    assert second.get_json()["paypal_order_id"] != first["paypal_order_id"]
    assert fake_paypal.distinct_orders == 2
    types = [e["event_type"] for e in review(case)["events"]]
    assert "ORDER_ABANDONED" in types


def test_capture_verifies_amount_and_blocks_further_checkout(
        make_case, client, checkout, review, fake_paypal):
    case = make_case(MATCHING)
    order = checkout(case).get_json()
    url = f"/api/payments/{case['transaction_id']}/capture"

    captured = client.post(url, json={"order_id": order["paypal_order_id"]})
    again = client.post(url, json={"order_id": order["paypal_order_id"]})

    assert captured.status_code == 200 and captured.get_json()["status"] == "COMPLETED"
    assert again.get_json()["message"] == "Payment was already completed."
    assert len(fake_paypal.capture_calls) == 1
    assert checkout(case).status_code == 409
    assert len(fake_paypal.create_calls) == 1
    assert review(case)["procurement"]["status"] == "PAID"
