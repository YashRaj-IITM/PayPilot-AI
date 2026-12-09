"""Simulated checkout: an in-app stand-in for PayPal's Orders API.

Used when PAYMENT_MODE=simulated so judges can finish the whole flow without
a PayPal account. It goes through exactly the same hold, approval and retry
code as PayPal Sandbox; only the payment gateway is replaced. Everything it
produces is labelled "simulated".

It mirrors the PayPal behaviour PayPilot relies on: the same request ID
returns the same order, an order must be approved by the payer before it can
be captured, and capture reports the amount actually charged.
"""
import uuid
from urllib.parse import urlencode

from app import db
from app.models.payment_safety import SimulatedOrder
from app.services.paypal_service import PayPalError

LABEL = "simulated checkout (no PayPal account, no money)"


def _with_query(url, params):
    return f"{url}{'&' if '?' in url else '?'}{urlencode(params)}"


def _shape(order):
    return {
        "id": order.id,
        "status": order.status,
        "links": [{"rel": "approve", "href": order.approve_url}],
    }


def create_order(amount, currency, description, procurement_id,
                 transaction_id=None, request_id=None,
                 return_url=None, cancel_url=None, frontend_base=None):
    request_id = request_id or str(uuid.uuid4())
    existing = SimulatedOrder.query.filter_by(request_id=request_id).first()
    if existing:
        return _shape(existing)

    order_id = f"SIM-{uuid.uuid4().hex[:12].upper()}"
    base = (frontend_base or "").rstrip("/")
    order = SimulatedOrder(
        id=order_id,
        request_id=request_id,
        transaction_id=transaction_id,
        amount=amount,
        currency=currency,
        description=(description or "")[:200],
        status="CREATED",
        return_url=return_url,
        cancel_url=cancel_url,
        approve_url=f"{base}/simulated-checkout?{urlencode({'order': order_id})}",
    )
    db.session.add(order)
    db.session.flush()
    return _shape(order)


def get_order(order_id):
    order = db.session.get(SimulatedOrder, order_id)
    if order is None:
        raise PayPalError("Simulated order not found.", status=404)
    return _shape(order)


def capture_order(order_id):
    order = db.session.get(SimulatedOrder, order_id)
    if order is None:
        raise PayPalError("Simulated order not found.", status=404)
    if order.status == "CREATED":
        raise PayPalError(
            "The payer has not approved this simulated payment yet.", status=422
        )
    if order.status not in {"APPROVED", "COMPLETED"}:
        raise PayPalError(f"Simulated order is {order.status}.", status=422)

    order.status = "COMPLETED"
    return {
        "id": order.id,
        "status": "COMPLETED",
        "purchase_units": [{"payments": {"captures": [{
            "id": f"SIM-CAPTURE-{order.id[4:]}",
            "status": "COMPLETED",
            "amount": {"value": str(order.amount), "currency_code": order.currency},
        }]}}],
    }


def payer_decision(order_id, approve):
    """What the stand-in approval page does when the payer clicks a button."""
    order = db.session.get(SimulatedOrder, order_id)
    if order is None:
        raise PayPalError("Simulated order not found.", status=404)

    if approve:
        if order.status == "CREATED":
            order.status = "APPROVED"
        redirect = _with_query(order.return_url, {"token": order.id, "PayerID": "SIMULATED"})
    else:
        redirect = _with_query(order.cancel_url, {"token": order.id})
    db.session.commit()
    return redirect
