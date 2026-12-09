"""Three synthetic demo cases for judges.

All names, references and amounts are fictional. The cases are created
through the same workflow functions the API uses, so their decision history
is real output of the app, not hand-written rows.
"""
from decimal import Decimal

import click

from app import db
from app.models.procurement import ProcurementRequest, SupplierQuote
from app.services.payment_workflow import approve_quote, receive_invoice

TREASURER = "Priya (club treasurer, demo)"

CASES = [
    # (title suffix, invoice number, invoice total or None)
    ("amount changed", "INV-3302", "540.00"),
    ("matching invoice", "INV-3301", "480.00"),
    ("total missing", "INV-3303", None),
]


def _make_case(suffix, invoice_number, invoice_total):
    procurement = ProcurementRequest(
        title=f"Spring Fest posters ({suffix})",
        description=(
            "Riverside Student Club (fictional) needs 200 A3 posters for its "
            "spring cultural fest. Event budget: $600."
        ),
        budget_amount=Decimal("600.00"),
        currency="USD",
        status="DRAFT",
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
    )
    db.session.add(quote)
    db.session.commit()

    transaction, _ = approve_quote(
        procurement, quote.id, TREASURER,
        reason="Cheapest complete quote; delivers before the fest.",
    )

    invoice = {"invoice_number": invoice_number, "quote_reference": "Q-2041",
               "currency": "USD"}
    if invoice_total is not None:
        invoice["amount"] = invoice_total
    receive_invoice(transaction, invoice, entered_by="Vendor invoice (demo)")
    return procurement.id


def reset_and_seed():
    db.session.remove()
    db.drop_all()
    db.create_all()
    return [_make_case(*case) for case in CASES]


def seed_if_empty():
    if ProcurementRequest.query.count() == 0:
        for case in CASES:
            _make_case(*case)


def register_cli(app):
    @app.cli.command("seed-demo")
    def seed_demo_command():
        """Erase this database and load the three synthetic demo cases."""
        ids = reset_and_seed()
        click.echo(f"Seeded demo cases: {ids}")
