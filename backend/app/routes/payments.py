import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from flask import Blueprint, current_app, jsonify, request
from sqlalchemy import update

from app import db
from app.models.procurement import (
    ProcurementRequest,
    SupplierQuote,
    PaymentTransaction,
)
from app.services.checkout_urls import checkout_urls
from app.services.invoice_check import format_money
from app.services.payment_workflow import (
    WorkflowError,
    approve_quote,
    evaluate_checkout,
    record_event,
)
from app.services.paypal_service import (
    create_order,
    capture_order,
    get_order,
    PayPalError,
    PayPalUnknownOutcome,
)

payments_bp = Blueprint("payments", __name__)


def _simulated():
    return current_app.config.get("PAYMENT_MODE") == "simulated"


def _gateway():
    """PayPal Sandbox, or the in-app simulated checkout. Names are looked up
    at call time so tests can replace the PayPal functions."""
    if _simulated():
        from app.services import simulated_checkout as sim
        return sim.create_order, sim.get_order, sim.capture_order
    return create_order, get_order, capture_order


def _gateway_label():
    return "simulated checkout" if _simulated() else "PayPal Sandbox"

REUSABLE_ORDER_STATUSES = {"CREATED", "PAYER_ACTION_REQUIRED", "SAVED"}


def _utc_naive_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _error(message, status, **extra):
    return jsonify({"success": False, "error": message, **extra}), status


@payments_bp.route(
    "/procurements/<int:procurement_id>/approve",
    methods=["POST"],
)
def approve_procurement(procurement_id):
    data = request.get_json(silent=True) or {}
    procurement = db.session.get(ProcurementRequest, procurement_id)

    if procurement is None:
        return _error("Procurement not found.", 404)

    try:
        transaction, approval = approve_quote(
            procurement,
            data.get("quote_id"),
            data.get("approved_by"),
            data.get("reason"),
        )
    except WorkflowError as error:
        db.session.rollback()
        return _error(str(error), error.status)

    quote = db.session.get(SupplierQuote, transaction.quote_id)
    return jsonify({
        "success": True,
        "message": "Supplier quotation approved by the user.",
        "transaction_id": transaction.id,
        "approval": approval.to_dict(),
        "supplier": quote.supplier_name,
        "amount": str(transaction.amount),
        "currency": transaction.currency,
        "status": transaction.status,
    }), 201


def _order_response(transaction, status_code, message, reused=False):
    return jsonify({
        "success": True,
        "message": message,
        "transaction_id": transaction.id,
        "paypal_order_id": transaction.paypal_order_id,
        "approval_url": transaction.paypal_approval_url,
        "amount": str(transaction.amount),
        "currency": transaction.currency,
        "status": transaction.status,
        "reused_existing_order": reused,
        "payment_mode": current_app.config.get("PAYMENT_MODE"),
        "payment_label": f"Simulated vendor payment ({_gateway_label()})",
    }), status_code


def _reset_attempt(transaction):
    transaction.status = "APPROVED"
    transaction.checkout_request_id = None
    transaction.checkout_started_at = None


@payments_bp.route(
    "/procurements/<int:procurement_id>/payment/create",
    methods=["POST"],
)
def create_payment_order(procurement_id):
    data = request.get_json(silent=True) or {}
    transaction_id = data.get("transaction_id")

    if isinstance(transaction_id, bool) or not isinstance(transaction_id, int):
        return _error("A valid transaction_id is required.", 400)

    transaction = db.session.get(PaymentTransaction, transaction_id)

    if transaction is None or transaction.procurement_id != procurement_id:
        return _error("Approved payment transaction not found.", 404)

    if transaction.status == "COMPLETED":
        return _error("This purchase has already been paid.", 409)

    if not transaction.approval_confirmed or transaction.status not in {
        "APPROVED", "ORDER_PENDING", "ORDER_CREATED"
    }:
        return _error("Human approval is required before checkout.", 409)

    # 1. Server-side hold: nothing below this point runs unless the latest
    #    invoice matches the latest approval exactly.
    gate = evaluate_checkout(transaction)
    if not gate["allowed"]:
        record_event(
            procurement_id, "CHECKOUT_HELD",
            "Checkout attempt held. No payment order created. "
            + " ".join(gate["reasons"]),
            transaction_id=transaction.id,
            data={"reasons": gate["reasons"]},
        )
        db.session.commit()
        return _error(
            "Checkout is on hold. No payment order was created.", 409,
            hold=True, reasons=gate["reasons"],
        )

    quote = db.session.get(SupplierQuote, transaction.quote_id)
    gateway_create, gateway_get, _ = _gateway()

    # 2. An order already exists: reuse it if PayPal says it is still usable.
    if transaction.status == "ORDER_CREATED" and transaction.paypal_order_id:
        try:
            order = gateway_get(transaction.paypal_order_id)
        except PayPalUnknownOutcome:
            return _error(
                "PayPal could not confirm the existing order. No new order was "
                "created. Please try again in a moment.", 503, pending=True,
            )
        except PayPalError as error:
            if error.status != 404:
                return _error(str(error), 502)
            order = {"status": "NOT_FOUND"}

        order_status = order.get("status")
        if order_status in REUSABLE_ORDER_STATUSES:
            record_event(
                procurement_id, "ORDER_REUSED",
                f"Checkout retried. Reused existing payment order "
                f"{transaction.paypal_order_id}; no second order created.",
                transaction_id=transaction.id,
            )
            db.session.commit()
            return _order_response(
                transaction, 200, f"Reusing your existing {_gateway_label()} order.",
                reused=True,
            )
        if order_status in {"APPROVED", "COMPLETED"}:
            return _error(
                "PayPal shows this order was already approved. Return to PayPilot "
                "from PayPal to finish, or refresh this page.", 409,
                next="capture", paypal_order_id=transaction.paypal_order_id,
            )

        # VOIDED / expired / not found: this order can never be paid.
        record_event(
            procurement_id, "ORDER_ABANDONED",
            f"PayPal reports order {transaction.paypal_order_id} as "
            f"{order_status or 'unknown'}; it can no longer be paid. "
            "A new checkout attempt is allowed.",
            transaction_id=transaction.id,
        )
        transaction.paypal_order_id = None
        transaction.paypal_approval_url = None
        _reset_attempt(transaction)
        db.session.commit()

    # 3. Claim this checkout attempt atomically, so a double click or two tabs
    #    cannot each start their own order.
    now = _utc_naive_now()
    pending_seconds = current_app.config.get("CHECKOUT_PENDING_SECONDS", 45)

    if transaction.status == "APPROVED":
        claimed = db.session.execute(
            update(PaymentTransaction)
            .where(PaymentTransaction.id == transaction.id,
                   PaymentTransaction.status == "APPROVED")
            .values(status="ORDER_PENDING",
                    checkout_request_id=str(uuid.uuid4()),
                    checkout_started_at=now)
        ).rowcount
    else:  # ORDER_PENDING: only retry once the previous attempt has timed out
        claimed = db.session.execute(
            update(PaymentTransaction)
            .where(PaymentTransaction.id == transaction.id,
                   PaymentTransaction.status == "ORDER_PENDING",
                   PaymentTransaction.checkout_started_at
                   <= now - timedelta(seconds=pending_seconds))
            .values(checkout_started_at=now)
        ).rowcount
    db.session.commit()
    db.session.refresh(transaction)

    if not claimed:
        if transaction.status == "ORDER_CREATED":
            return _order_response(
                transaction, 200, f"Your {_gateway_label()} order is ready.", reused=True
            )
        return _error(
            "Checkout is already in progress. No second order was created.",
            409, pending=True,
        )

    # 4. Ask PayPal, always with this attempt's stable request ID.
    try:
        urls = checkout_urls(transaction.id)
        result = gateway_create(
            amount=transaction.amount,
            currency=transaction.currency,
            description=quote.item_description,
            procurement_id=procurement_id,
            transaction_id=transaction.id,
            request_id=transaction.checkout_request_id,
            return_url=urls["return_url"],
            cancel_url=urls["cancel_url"],
            frontend_base=urls["frontend_base"],
        )
    except PayPalUnknownOutcome:
        record_event(
            procurement_id, "CHECKOUT_PENDING",
            "PayPal did not answer in time, so it is unknown whether an order was "
            "created. Checkout stays pending; a retry reuses the same request ID "
            "and cannot create a second order.",
            transaction_id=transaction.id,
            data={"request_id": transaction.checkout_request_id},
        )
        db.session.commit()
        return _error(
            "PayPal did not respond. Checkout is pending; try again in a minute. "
            "Retrying cannot create a second order.", 503, pending=True,
        )
    except PayPalError as error:
        # A definite refusal: no order exists for this request ID.
        _reset_attempt(transaction)
        db.session.commit()
        return _error(str(error), 502)

    approval_url = next(
        (link["href"] for link in result.get("links", [])
         if link.get("rel") in {"approve", "payer-action"}),
        None,
    )
    if result.get("status") not in REUSABLE_ORDER_STATUSES or not result.get("id") \
            or not approval_url:
        return _error(
            "PayPal returned an unexpected response. Checkout stays pending; "
            "a retry reuses the same request ID.", 502, pending=True,
        )

    transaction.paypal_order_id = result["id"]
    transaction.paypal_approval_url = approval_url
    transaction.status = "ORDER_CREATED"
    transaction.raw_response = result
    record_event(
        procurement_id, "ORDER_CREATED",
        f"Invoice matched the approval, so a payment order was created for "
        f"{format_money(transaction.amount, transaction.currency)} "
        f"(simulated vendor payment, {_gateway_label()} order {result['id']}).",
        transaction_id=transaction.id,
        data={"paypal_order_id": result["id"],
              "request_id": transaction.checkout_request_id},
    )
    db.session.commit()

    return _order_response(transaction, 201, f"{_gateway_label()} order created.")


@payments_bp.route(
    "/payments/<int:transaction_id>/capture",
    methods=["POST"],
)
def capture_payment(transaction_id):
    transaction = db.session.get(PaymentTransaction, transaction_id)

    if transaction is None:
        return _error("Payment transaction not found.", 404)

    data = request.get_json(silent=True) or {}
    returned_order_id = data.get("order_id")

    if not returned_order_id or returned_order_id != transaction.paypal_order_id:
        return _error(
            "PayPal return order ID does not match the approved transaction.", 400
        )

    if transaction.status == "COMPLETED":
        return jsonify({
            "success": True,
            "message": "Payment was already completed.",
            "transaction_id": transaction.id,
            "capture_id": transaction.paypal_capture_id,
            "status": transaction.status,
        }), 200

    if (
        not transaction.approval_confirmed
        or transaction.status != "ORDER_CREATED"
        or not transaction.paypal_order_id
    ):
        return _error("An approved PayPal order is required before capture.", 409)

    try:
        _, _, gateway_capture = _gateway()
        result = gateway_capture(transaction.paypal_order_id)

        if result.get("status") != "COMPLETED":
            raise PayPalError("PayPal has not confirmed completed payment.")

        if result.get("id") != transaction.paypal_order_id:
            raise PayPalError("PayPal order ID verification failed.")

        capture = None

        for unit in result.get("purchase_units", []):
            for item in unit.get("payments", {}).get("captures", []):
                if item.get("status") == "COMPLETED":
                    capture = item
                    break

        if capture is None:
            raise PayPalError("No completed capture was returned by PayPal.")

        captured_amount = Decimal(
            str(capture.get("amount", {}).get("value", "0"))
        )
        captured_currency = capture.get("amount", {}).get("currency_code")

        if (
            captured_amount != Decimal(str(transaction.amount))
            or captured_currency != transaction.currency
        ):
            raise PayPalError(
                "Captured amount or currency does not match the approved transaction."
            )

        transaction.paypal_capture_id = capture.get("id")
        transaction.status = "COMPLETED"
        transaction.raw_response = result

        procurement = db.session.get(
            ProcurementRequest,
            transaction.procurement_id,
        )
        if procurement:
            procurement.status = "PAID"

        record_event(
            transaction.procurement_id, "PAYMENT_CAPTURED",
            (
                f"PayPal Sandbox confirmed the payment: "
                f"{format_money(captured_amount, captured_currency)}, matching the "
                f"approved amount (capture {capture.get('id')}). Simulated vendor "
                "payment: the money goes to PayPilot's Sandbox merchant account, "
                "not the vendor."
            ) if not _simulated() else (
                f"Simulated checkout confirmed the payment: "
                f"{format_money(captured_amount, captured_currency)}, matching the "
                f"approved amount (capture {capture.get('id')}). No PayPal account "
                "or money was involved."
            ),
            transaction_id=transaction.id,
        )
        db.session.commit()

        return jsonify({
            "success": True,
            "message": "Payment captured and verified: the confirmed amount matches your approval.",
            "transaction_id": transaction.id,
            "paypal_order_id": transaction.paypal_order_id,
            "capture_id": transaction.paypal_capture_id,
            "amount": str(transaction.amount),
            "currency": transaction.currency,
            "status": transaction.status,
        }), 200

    except PayPalError as error:
        db.session.rollback()
        return _error(str(error), 502)

    except Exception:
        db.session.rollback()
        return _error("Unable to capture payment.", 500)


@payments_bp.route(
    "/procurements/<int:procurement_id>/payments",
    methods=["GET"],
)
def payment_history(procurement_id):
    procurement = db.session.get(ProcurementRequest, procurement_id)

    if procurement is None:
        return _error("Procurement not found.", 404)

    transactions = PaymentTransaction.query.filter_by(
        procurement_id=procurement_id
    ).order_by(PaymentTransaction.created_at.desc()).all()

    return jsonify({
        "success": True,
        "payments": [
            {
                "id": item.id,
                "quote_id": item.quote_id,
                "paypal_order_id": item.paypal_order_id,
                "paypal_capture_id": item.paypal_capture_id,
                "amount": str(item.amount),
                "currency": item.currency,
                "status": item.status,
                "approval_confirmed": item.approval_confirmed,
                "created_at": item.created_at.isoformat(),
            }
            for item in transactions
        ],
    }), 200
