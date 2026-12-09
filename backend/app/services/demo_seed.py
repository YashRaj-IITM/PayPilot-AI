"""Four synthetic demo cases, created per visitor workspace in demo mode.

All names, references, accounts and amounts are fictional. The cases are
created through the same workflow functions the API uses, so their decision
history is real output of the app, not hand-written rows.
"""
from decimal import Decimal

import click

from app import db
from app.models.payment_safety import (
    ApprovalRecord, DecisionEvent, Invoice, SimulatedOrder,
)
from app.models.procurement import (
    AIAnalysis, PaymentTransaction, ProcurementRequest, SupplierQuote,
)
from app.services.payment_workflow import approve_quote, receive_invoice

TREASURER = "Priya (club treasurer, demo)"
APPROVED_PAYEE = "billing@campusprint.example"
CHANGED_PAYEE = "payments@campusprint-billing.example"

CASES = [
    # (title suffix, invoice number, invoice total or None, invoice payee)
    ("amount changed", "INV-3302", "540.00", APPROVED_PAYEE),
    ("recipient changed", "INV-3304", "480.00", CHANGED_PAYEE),
    ("matching invoice", "INV-3301", "480.00", APPROVED_PAYEE),
    ("total missing", "INV-3303", None, APPROVED_PAYEE),
]


def _make_case(workspace_id, suffix, invoice_number, invoice_total, invoice_payee):
    procurement = ProcurementRequest(
        title=f"Spring Fest posters ({suffix})",
        description=(
            "Riverside Student Club (fictional) needs 200 A3 posters for its "
            "spring cultural fest. Event budget: $600."
        ),
        budget_amount=Decimal("600.00"),
        currency="USD",
        status="DRAFT",
        workspace_id=workspace_id,
    )
    db.session.add(procurement)
    db.session.flush()

    quote = SupplierQuote(
        procurement_id=procurement.id,
        supplier_name="Campus Print Co. (fictional)",
        item_description="200 A3 colour posters, 170gsm gloss, delivered to campus",
        unit_price=Decimal("2.40"),
        quantity=200,
        total_price=Decimal("480.00"),
        delivery_days=4,
        reference="Q-2041",
        payee=APPROVED_PAYEE,
    )
    db.session.add(quote)
    db.session.commit()

    transaction, _ = approve_quote(
        procurement, quote.id, TREASURER,
        reason="Cheapest complete quote; delivers before the fest.",
    )

    invoice = {"invoice_number": invoice_number, "quote_reference": "Q-2041",
               "currency": "USD", "payee": invoice_payee}
    if invoice_total is not None:
        invoice["amount"] = invoice_total
    receive_invoice(transaction, invoice, entered_by="Vendor invoice (demo)")
    return procurement.id


def seed_workspace(workspace_id):
    return [_make_case(workspace_id, *case) for case in CASES]


def clear_workspace(workspace_id):
    """Delete every record that belongs to one workspace."""
    procurement_ids = [p.id for p in ProcurementRequest.query.filter(
        ProcurementRequest.workspace_id.is_(None) if workspace_id is None
        else ProcurementRequest.workspace_id == workspace_id).all()]
    if not procurement_ids:
        return
    transaction_ids = [t.id for t in PaymentTransaction.query.filter(
        PaymentTransaction.procurement_id.in_(procurement_ids)).all()]
    for model, column in (
        (DecisionEvent, DecisionEvent.procurement_id),
        (ApprovalRecord, ApprovalRecord.procurement_id),
        (Invoice, Invoice.procurement_id),
        (AIAnalysis, AIAnalysis.procurement_id),
    ):
        model.query.filter(column.in_(procurement_ids)).delete(synchronize_session=False)
    if transaction_ids:
        SimulatedOrder.query.filter(SimulatedOrder.transaction_id.in_(transaction_ids)) \
            .delete(synchronize_session=False)
    PaymentTransaction.query.filter(PaymentTransaction.procurement_id.in_(procurement_ids)) \
        .delete(synchronize_session=False)
    SupplierQuote.query.filter(SupplierQuote.procurement_id.in_(procurement_ids)) \
        .delete(synchronize_session=False)
    ProcurementRequest.query.filter(ProcurementRequest.id.in_(procurement_ids)) \
        .delete(synchronize_session=False)
    db.session.commit()


def reset_workspace(workspace_id):
    clear_workspace(workspace_id)
    return seed_workspace(workspace_id)


def register_cli(app):
    @app.cli.command("seed-demo")
    def seed_demo_command():
        """Replace the shared (non-demo-mode) cases with the four demo cases."""
        ids = reset_workspace(None)
        click.echo(f"Seeded demo cases: {ids}")
