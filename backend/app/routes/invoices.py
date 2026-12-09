from flask import Blueprint, current_app, jsonify, request

from app import db
from app.models.procurement import ProcurementRequest, PaymentTransaction
from app.services.payment_workflow import (
    WorkflowError,
    approve_revision,
    case_is_full,
    case_summary,
    case_view,
    ensure_current,
    receive_invoice,
)
from app.services.workspace import (
    current_workspace_id, procurement_in_scope, procurements_query,
    simulated_order_in_scope, transaction_in_scope,
)

invoices_bp = Blueprint("invoices", __name__)


def _error(message, status, **extra):
    return jsonify({"success": False, "error": message, **extra}), status


def _guard_case(procurement_id):
    if case_is_full(procurement_id):
        raise WorkflowError("This case has reached its history limit. Reset the demo "
                            "to start again.", status=429)


@invoices_bp.route("/cases", methods=["GET"])
def list_cases():
    records = procurements_query().order_by(ProcurementRequest.id.asc()).all()
    return jsonify({
        "success": True,
        "demo_mode": bool(current_app.config.get("DEMO_MODE")),
        "payment_mode": current_app.config.get("PAYMENT_MODE"),
        "cases": [case_summary(item) for item in records],
    }), 200


@invoices_bp.route("/procurements/<int:procurement_id>/review", methods=["GET"])
def review(procurement_id):
    procurement = procurement_in_scope(procurement_id)
    if procurement is None:
        return _error("Procurement request not found.", 404)
    return jsonify({"success": True, **case_view(procurement)}), 200


@invoices_bp.route("/payments/<int:transaction_id>/invoices", methods=["POST"])
def add_invoice(transaction_id):
    transaction = transaction_in_scope(transaction_id)
    if transaction is None:
        return _error("Payment transaction not found.", 404)

    data = request.get_json(silent=True)
    try:
        _guard_case(transaction.procurement_id)
        ensure_current(transaction.procurement_id,
                       data.get("expected_version") if isinstance(data, dict) else None,
                       required=True)
        invoice, check = receive_invoice(
            transaction, data if data is not None else {},
            entered_by=(data or {}).get("entered_by") if isinstance(data, dict) else None,
        )
    except WorkflowError as error:
        db.session.rollback()
        return _error(str(error), error.status, **error.extra)

    return jsonify({
        "success": True,
        "invoice": invoice.to_dict(),
        "check": check,
    }), 201


@invoices_bp.route("/payments/<int:transaction_id>/revisions", methods=["POST"])
def add_revision(transaction_id):
    transaction = transaction_in_scope(transaction_id)
    if transaction is None:
        return _error("Payment transaction not found.", 404)

    data = request.get_json(silent=True) or {}
    invoice_id = data.get("invoice_id")
    if isinstance(invoice_id, bool) or not isinstance(invoice_id, int):
        return _error("A valid invoice_id is required.", 400)

    try:
        _guard_case(transaction.procurement_id)
        ensure_current(transaction.procurement_id, data.get("expected_version"),
                       required=True)
        revision = approve_revision(
            transaction,
            invoice_id,
            data.get("approved_by"),
            data.get("reason"),
            data.get("amount"),
        )
    except WorkflowError as error:
        db.session.rollback()
        return _error(str(error), error.status, **error.extra)

    return jsonify({"success": True, "approval": revision.to_dict()}), 201


@invoices_bp.route("/demo/reset", methods=["POST"])
def reset_demo():
    if not current_app.config.get("DEMO_MODE"):
        return _error("Demo mode is off.", 404)

    from app.services.demo_seed import reset_workspace
    case_ids = reset_workspace(current_workspace_id())
    return jsonify({"success": True, "case_ids": case_ids}), 200


def _simulated_only():
    if current_app.config.get("PAYMENT_MODE") != "simulated":
        return _error("Simulated checkout is off.", 404)
    return None


@invoices_bp.route("/simulated-checkout/<order_id>", methods=["GET"])
def simulated_order(order_id):
    refusal = _simulated_only()
    if refusal:
        return refusal
    from app.models.payment_safety import SimulatedOrder
    order = simulated_order_in_scope(order_id)
    if order is None:
        return _error("Simulated order not found.", 404)
    return jsonify({"success": True, "order": order.to_dict()}), 200


@invoices_bp.route("/simulated-checkout/<order_id>/<decision>", methods=["POST"])
def simulated_decision(order_id, decision):
    refusal = _simulated_only()
    if refusal:
        return refusal
    if decision not in {"approve", "cancel"}:
        return _error("Unknown decision.", 404)
    from app.services.paypal_service import PayPalError
    from app.services.simulated_checkout import payer_decision
    if simulated_order_in_scope(order_id) is None:
        return _error("Simulated order not found.", 404)
    try:
        redirect_url = payer_decision(order_id, approve=decision == "approve")
    except PayPalError as error:
        return _error(str(error), error.status or 400)
    return jsonify({"success": True, "redirect": redirect_url}), 200
