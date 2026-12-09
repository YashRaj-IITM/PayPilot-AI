"""Invoice check and server-side hold. PayPal is MOCKED (FakePayPal); these
tests prove PayPilot's own logic, not PayPal Sandbox behaviour."""
import pytest

from conftest import versioned_post

pytestmark = pytest.mark.mocked_paypal

MATCHING = {"invoice_number": "INV-1", "quote_reference": "Q-2041",
            "currency": "USD", "amount": "480.00", "payee": "billing@campusprint.example"}
CHANGED = {**MATCHING, "invoice_number": "INV-2", "amount": "540.00"}
NO_TOTAL = {"invoice_number": "INV-3", "quote_reference": "Q-2041", "currency": "USD",
            "payee": "billing@campusprint.example"}


def test_matching_invoice_allows_checkout(make_case, checkout, review, fake_paypal):
    case = make_case(MATCHING)
    assert case["invoice"]["check"]["status"] == "MATCH"

    response = checkout(case)

    assert response.status_code == 201, response.get_json()
    assert [c["amount"] for c in fake_paypal.create_calls] == ["480.00"]
    assert review(case)["checkout"]["orders_created"] == 1


def test_changed_amount_within_budget_is_held_with_zero_order_calls(
        make_case, checkout, review, fake_paypal):
    case = make_case(CHANGED)
    check = case["invoice"]["check"]

    assert check["status"] == "HOLD"
    assert check["problem_fields"] == ["amount"]
    assert check["difference"] == "60.00"
    assert check["budget_check"]["within_budget"] is True
    assert "budget check alone would let it through" in check["budget_check"]["note"]
    assert check["headline"] == ("On hold: this invoice asks for $60.00 more "
                                 "than you approved.")

    response = checkout(case)

    assert response.status_code == 409
    assert response.get_json()["hold"] is True
    assert fake_paypal.create_calls == []          # PayPal never asked
    view = review(case)
    assert view["checkout"]["allowed"] is False
    assert view["checkout"]["orders_created"] == 0
    assert "No payment order created" in view["events"][-1]["message"]


def test_missing_total_is_held_and_cannot_be_approved_as_revision(
        make_case, checkout, client, fake_paypal):
    case = make_case(NO_TOTAL)
    check = case["invoice"]["check"]

    assert check["status"] == "HOLD"
    assert check["fields"][0] == {
        **check["fields"][0], "field": "amount", "status": "missing"}
    assert check["headline"] == "On hold: the invoice is missing its total."

    assert checkout(case).status_code == 409
    revision = versioned_post(client, f"/api/payments/{case['transaction_id']}/revisions", {
        "invoice_id": case["invoice"]["invoice"]["id"], "approved_by": "Priya",
        "reason": "Trying to approve an invoice with no total", "amount": "480.00"})
    assert revision.status_code == 409
    assert fake_paypal.create_calls == []


def test_corrected_invoice_unblocks_checkout(make_case, client, checkout, review,
                                             fake_paypal):
    case = make_case(CHANGED)
    assert checkout(case).status_code == 409

    corrected = versioned_post(client, f"/api/payments/{case['transaction_id']}/invoices", {**MATCHING, "invoice_number": "INV-2-CORRECTED"})
    assert corrected.get_json()["check"]["status"] == "MATCH"

    response = checkout(case)

    assert response.status_code == 201
    assert [c["amount"] for c in fake_paypal.create_calls] == ["480.00"]
    view = review(case)
    assert [a["kind"] for a in view["approvals"]] == ["ORIGINAL"]
    assert [i["amount"] for i in view["invoices"]] == ["540.00", "480.00"]
    types = [e["event_type"] for e in view["events"]]
    assert types == ["APPROVED", "INVOICE_HELD", "CHECKOUT_HELD",
                     "INVOICE_MATCHED", "ORDER_CREATED"]


def test_explicitly_approved_increase_keeps_original_approval(
        make_case, client, checkout, review, fake_paypal):
    case = make_case(CHANGED)
    url = f"/api/payments/{case['transaction_id']}/revisions"
    invoice_id = case["invoice"]["invoice"]["id"]

    wrong_amount = versioned_post(client, url, {
        "invoice_id": invoice_id, "approved_by": "Sam (club president)",
        "reason": "Printer added lamination we asked for", "amount": "500"})
    assert wrong_amount.status_code == 400
    no_reason = versioned_post(client, url, {
        "invoice_id": invoice_id, "approved_by": "Sam", "amount": "540"})
    assert no_reason.status_code == 400
    assert checkout(case).status_code == 409      # still held

    approved = versioned_post(client, url, {
        "invoice_id": invoice_id, "approved_by": "Sam (club president)",
        "reason": "Printer added lamination we asked for", "amount": "540.00"})
    assert approved.status_code == 201, approved.get_json()

    response = checkout(case)

    assert response.status_code == 201
    assert [c["amount"] for c in fake_paypal.create_calls] == ["540.00"]
    approvals = review(case)["approvals"]
    assert [(a["kind"], a["amount"], a["approved_by"]) for a in approvals] == [
        ("ORIGINAL", "480.00", "Priya (treasurer)"),
        ("REVISION", "540.00", "Sam (club president)"),
    ]
    assert approvals[1]["previous_amount"] == "480.00"


def test_increase_over_budget_cannot_be_approved(make_case, client, fake_paypal):
    case = make_case({**MATCHING, "amount": "650.00"})
    assert case["invoice"]["check"]["budget_check"]["within_budget"] is False

    response = versioned_post(client, f"/api/payments/{case['transaction_id']}/revisions", {
        "invoice_id": case["invoice"]["invoice"]["id"], "approved_by": "Sam",
        "reason": "Trying to go over budget", "amount": "650.00"})

    assert response.status_code == 400
    assert "over the $600.00 budget" in response.get_json()["error"]


def test_different_quote_reference_is_held(make_case, client, checkout, fake_paypal):
    case = make_case({**MATCHING, "quote_reference": "Q-9999"})
    check = case["invoice"]["check"]

    assert check["status"] == "HOLD"
    assert check["problem_fields"] == ["quote_reference"]
    assert check["revision_allowed"] is False
    assert checkout(case).status_code == 409
    assert fake_paypal.create_calls == []


def test_checkout_without_any_invoice_is_held(make_case, checkout, fake_paypal):
    case = make_case(invoice=None)

    response = checkout(case)

    assert response.status_code == 409
    assert response.get_json()["reasons"] == [
        "No invoice has been received for this approval yet."]
    assert fake_paypal.create_calls == []


def test_approval_works_without_running_analysis(make_case):
    case = make_case(approve=True)
    assert case["transaction_id"]
