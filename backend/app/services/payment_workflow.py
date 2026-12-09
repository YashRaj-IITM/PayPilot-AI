"""Approval -> invoice check -> hold or checkout.

Routes and the demo seed both go through these functions, so the decision
history for the demo cases is produced by the same code a judge exercises.
"""
import re
from decimal import Decimal, InvalidOperation

from sqlalchemy import update

from app import db
from app.models.procurement import ProcurementRequest, SupplierQuote, PaymentTransaction
from app.models.payment_safety import ApprovalRecord, Invoice, DecisionEvent
from app.services.invoice_check import compare_invoice, format_money, MATCH

MAX_INVOICES_PER_APPROVAL = 30
MAX_EVENTS_PER_CASE = 300

ACTIVE_TRANSACTION_STATUSES = ["APPROVED", "ORDER_PENDING", "ORDER_CREATED", "COMPLETED"]
APPROVABLE_PROCUREMENT_STATUSES = {"DRAFT", "ANALYZED"}


class WorkflowError(Exception):
    def __init__(self, message, status=400, **extra):
        super().__init__(message)
        self.status = status
        self.extra = extra


def _clean(value, field, max_len, required=False, min_len=1):
    text = str(value).strip() if value is not None else ""
    if not text:
        if required:
            raise WorkflowError(f"{field} is required.")
        return None
    if len(text) < min_len:
        raise WorkflowError(f"{field} must be at least {min_len} characters.")
    if len(text) > max_len:
        raise WorkflowError(f"{field} is too long (max {max_len} characters).")
    return text


# Plain amounts only: 480, 480.5, 480.00, 1,480.00 or $480. No exponents,
# underscores, non-ASCII digits, odd commas or more than two decimals, so
# "exact" comparison really is exact.
_AMOUNT = re.compile(r"^\$?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]{1,2})?$")


def _money_or_none(value, field):
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise WorkflowError(f"{field} must be a number.")
    text = value.strip() if isinstance(value, str) else str(value)
    if not _AMOUNT.match(text):
        raise WorkflowError(
            f"{field} must be a plain amount with at most two decimals, like 480 or 480.00."
        )
    try:
        amount = Decimal(text.lstrip("$").replace(",", ""))
    except (InvalidOperation, ValueError):
        raise WorkflowError(f"{field} must be a number.")
    if amount <= 0:
        raise WorkflowError(f"{field} must be greater than zero.")
    if amount > Decimal("10000000"):
        raise WorkflowError(f"{field} is too large.")
    return amount.quantize(Decimal("0.01"))


def case_is_full(procurement_id):
    return (DecisionEvent.query.filter_by(procurement_id=procurement_id).count()
            >= MAX_EVENTS_PER_CASE)


def record_event(procurement_id, event_type, message, transaction_id=None,
                 actor=None, data=None):
    event = DecisionEvent(
        procurement_id=procurement_id,
        transaction_id=transaction_id,
        event_type=event_type,
        message=message,
        actor=actor,
        data=data,
    )
    db.session.add(event)
    return event


def quote_reference_for(quote):
    return quote.reference or f"Q-{quote.id:04d}"


# ----------------------------------------------------------------- lookups

def approvals_for(transaction):
    return (ApprovalRecord.query
            .filter_by(transaction_id=transaction.id)
            .order_by(ApprovalRecord.id.asc())
            .all())


def original_approval(transaction):
    return (ApprovalRecord.query
            .filter_by(transaction_id=transaction.id, kind="ORIGINAL")
            .order_by(ApprovalRecord.id.asc())
            .first())


def current_approval(transaction):
    return (ApprovalRecord.query
            .filter_by(transaction_id=transaction.id)
            .order_by(ApprovalRecord.id.desc())
            .first())


def latest_invoice(transaction):
    return (Invoice.query
            .filter_by(transaction_id=transaction.id)
            .order_by(Invoice.id.desc())
            .first())


def active_transaction(procurement):
    return (PaymentTransaction.query
            .filter_by(procurement_id=procurement.id)
            .filter(PaymentTransaction.status.in_(ACTIVE_TRANSACTION_STATUSES))
            .order_by(PaymentTransaction.id.desc())
            .first())


def orders_created_count(transaction):
    events = (DecisionEvent.query
              .filter_by(transaction_id=transaction.id, event_type="ORDER_CREATED")
              .all())
    return len({(e.data or {}).get("paypal_order_id") or e.id for e in events})


LEGACY_APPROVAL = (
    "This payment was approved before invoice checks existed, so there is no "
    "approval record to compare against. Create a new request for it."
)


def check_invoice(transaction, invoice):
    approval = current_approval(transaction)
    if approval is None:
        raise WorkflowError(LEGACY_APPROVAL, status=409)
    procurement = db.session.get(ProcurementRequest, transaction.procurement_id)
    return compare_invoice(
        approved={
            "amount": approval.amount,
            "currency": approval.currency,
            "quote_reference": approval.quote_reference,
            "payee": approval.payee,
        },
        invoice={
            "amount": invoice.amount,
            "currency": invoice.currency,
            "quote_reference": invoice.quote_reference,
            "payee": invoice.payee,
        },
        budget_amount=procurement.budget_amount,
    )


# --------------------------------------------------------------- approvals

def approve_quote(procurement, quote_id, approved_by, reason=None):
    if isinstance(quote_id, bool) or not isinstance(quote_id, int):
        raise WorkflowError("A valid integer quote_id is required.")

    approved_by = _clean(approved_by, "Your name", 100, required=True, min_len=2)
    reason = _clean(reason, "Reason", 500)

    if procurement.status not in APPROVABLE_PROCUREMENT_STATUSES:
        raise WorkflowError(
            f"This request is already {procurement.status.lower()}.", status=409
        )

    quote = db.session.get(SupplierQuote, quote_id)
    if quote is None or quote.procurement_id != procurement.id:
        raise WorkflowError("The selected quotation does not belong to this procurement.")

    if not (quote.payee or "").strip():
        raise WorkflowError(
            "This quote has no pay-to account, so PayPilot could not check where the "
            "money goes. Add the quote again with the vendor's pay-to email, then approve it."
        )

    amount = Decimal(str(quote.total_price))
    budget = Decimal(str(procurement.budget_amount))
    if amount <= 0 or amount > budget:
        raise WorkflowError("Quotation amount must be positive and within budget.")
    if procurement.currency != "USD":
        raise WorkflowError("Only USD payments are supported in this prototype.")

    if active_transaction(procurement):
        raise WorkflowError("An approved or active payment already exists.", status=409)

    # Claim the request atomically so two simultaneous approvals cannot both
    # create a payment.
    claimed = db.session.execute(
        update(ProcurementRequest)
        .where(ProcurementRequest.id == procurement.id,
               ProcurementRequest.status.in_(APPROVABLE_PROCUREMENT_STATUSES))
        .values(status="APPROVED")
    ).rowcount
    if claimed != 1:
        db.session.rollback()
        raise WorkflowError("This request has just been approved by someone else.",
                            status=409)

    transaction = PaymentTransaction(
        procurement_id=procurement.id,
        quote_id=quote.id,
        amount=amount,
        currency=procurement.currency,
        status="APPROVED",
        approval_confirmed=True,
    )
    db.session.add(transaction)
    db.session.flush()

    reference = quote_reference_for(quote)
    approval = ApprovalRecord(
        procurement_id=procurement.id,
        transaction_id=transaction.id,
        quote_id=quote.id,
        kind="ORIGINAL",
        amount=amount,
        currency=procurement.currency,
        quote_reference=reference,
        payee=quote.payee,
        approved_by=approved_by,
        reason=reason,
    )
    db.session.add(approval)
    procurement.status = "APPROVED"

    record_event(
        procurement.id, "APPROVED",
        f"{approved_by} approved {quote.supplier_name}'s quote {reference} for "
        f"{format_money(amount, procurement.currency)} "
        f"(budget {format_money(budget, procurement.currency)}). "
        "Payment waits for a matching invoice.",
        transaction_id=transaction.id, actor=approved_by,
        data={"amount": str(amount), "quote_reference": reference},
    )
    db.session.commit()
    return transaction, approval


def receive_invoice(transaction, data, entered_by=None):
    if transaction.status != "APPROVED":
        raise WorkflowError(
            "Checkout has already started for this approval, so a new invoice "
            "cannot be attached to it.", status=409,
        )
    if not isinstance(data, dict):
        raise WorkflowError("Invoice details must be an object.")
    if Invoice.query.filter_by(transaction_id=transaction.id).count() >= MAX_INVOICES_PER_APPROVAL:
        raise WorkflowError(
            f"This approval already has {MAX_INVOICES_PER_APPROVAL} invoices. "
            "Reset the demo or start a new request.", status=429,
        )

    currency = _clean(data.get("currency"), "Currency", 3)
    if currency is not None and (len(currency) != 3 or not currency.isalpha()):
        raise WorkflowError("Currency must be a three-letter code such as USD.")

    if current_approval(transaction) is None:
        raise WorkflowError(LEGACY_APPROVAL, status=409)

    invoice = Invoice(
        procurement_id=transaction.procurement_id,
        transaction_id=transaction.id,
        invoice_number=_clean(data.get("invoice_number"), "Invoice number", 50),
        quote_reference=_clean(data.get("quote_reference"), "Quote reference", 50),
        amount=_money_or_none(data.get("amount"), "Invoice total"),
        currency=currency.upper() if currency else None,
        payee=_clean(data.get("payee"), "Pay to", 150),
        entered_by=_clean(entered_by, "Entered by", 100),
    )
    db.session.add(invoice)
    db.session.flush()

    # Re-check inside this write: if checkout was claimed meanwhile, refuse.
    still_open = db.session.execute(
        update(PaymentTransaction)
        .where(PaymentTransaction.id == transaction.id,
               PaymentTransaction.status == "APPROVED")
        .values(status="APPROVED")
    ).rowcount
    if still_open != 1:
        db.session.rollback()
        raise WorkflowError(
            "Checkout started while this invoice was being entered, so it was not "
            "attached. Refresh the page.", status=409,
        )

    previous = (Invoice.query
                .filter(Invoice.transaction_id == transaction.id, Invoice.id != invoice.id)
                .count())
    check = check_invoice(transaction, invoice)
    label = invoice.invoice_number or f"#{invoice.id}"
    stated = (format_money(invoice.amount, invoice.currency or "USD")
              if invoice.amount is not None else "no total")
    kind = "Corrected invoice" if previous else "Invoice"

    if check["status"] == MATCH:
        message = (f"{kind} {label} received ({stated}). It matches the approved "
                   "terms, so checkout is available.")
        event_type = "INVOICE_MATCHED"
    else:
        message = (f"{kind} {label} received ({stated}). {check['headline']} "
                   "Checkout held. No payment order created.")
        event_type = "INVOICE_HELD"

    record_event(
        transaction.procurement_id, event_type, message,
        transaction_id=transaction.id, actor=invoice.entered_by,
        data={"invoice_id": invoice.id, "status": check["status"],
              "problem_fields": check["problem_fields"]},
    )
    db.session.commit()
    return invoice, check


def approve_revision(transaction, invoice_id, approved_by, reason, typed_amount):
    if transaction.status != "APPROVED":
        raise WorkflowError(
            "Checkout has already started, so the approved amount cannot change.",
            status=409,
        )

    approved_by = _clean(approved_by, "Your name", 100, required=True, min_len=2)
    reason = _clean(reason, "Reason for the new amount", 500, required=True, min_len=10)

    invoice = latest_invoice(transaction)
    if invoice is None or invoice.id != invoice_id:
        raise WorkflowError("You can only approve the most recent invoice.", status=409)

    check = check_invoice(transaction, invoice)
    if check["status"] == MATCH:
        raise WorkflowError("This invoice already matches your approval.", status=409)
    if not check["revision_allowed"]:
        raise WorkflowError(
            "Only a changed total can be approved here. A missing total, a different "
            "currency or a different quote reference needs a corrected invoice.",
            status=409,
        )

    typed = _money_or_none(typed_amount, "New amount")
    if typed is None:
        raise WorkflowError("Type the new total exactly as it appears on the invoice.")
    if typed != invoice.amount:
        raise WorkflowError(
            f"The amount you typed ({format_money(typed)}) does not match the invoice "
            f"({format_money(invoice.amount)}). Nothing was approved."
        )

    procurement = db.session.get(ProcurementRequest, transaction.procurement_id)
    budget = Decimal(str(procurement.budget_amount))
    if invoice.amount > budget:
        raise WorkflowError(
            f"{format_money(invoice.amount)} is over the "
            f"{format_money(budget)} budget, so it cannot be approved here."
        )

    previous = current_approval(transaction)

    # Change the amount only if checkout has not started and nobody else
    # changed it first.
    changed = db.session.execute(
        update(PaymentTransaction)
        .where(PaymentTransaction.id == transaction.id,
               PaymentTransaction.status == "APPROVED",
               PaymentTransaction.amount == previous.amount)
        .values(amount=invoice.amount)
    ).rowcount
    if changed != 1:
        db.session.rollback()
        raise WorkflowError(
            "Checkout started or the approval changed while you were approving. "
            "Nothing was approved. Refresh the page.", status=409,
        )

    revision = ApprovalRecord(
        procurement_id=procurement.id,
        transaction_id=transaction.id,
        quote_id=transaction.quote_id,
        kind="REVISION",
        amount=invoice.amount,
        currency=previous.currency,
        quote_reference=previous.quote_reference,
        payee=previous.payee,
        approved_by=approved_by,
        reason=reason,
        invoice_id=invoice.id,
        previous_amount=previous.amount,
    )
    db.session.add(revision)

    db.session.refresh(transaction)
    original = original_approval(transaction)
    record_event(
        procurement.id, "REVISION_APPROVED",
        f"{approved_by} approved a change from {format_money(previous.amount)} to "
        f"{format_money(invoice.amount)} for invoice "
        f"{invoice.invoice_number or '#' + str(invoice.id)}. Reason: "
        f"{reason if reason.endswith(('.', '!', '?')) else reason + '.'} "
        f"The original {format_money(original.amount)} approval by "
        f"{original.approved_by} stays on record.",
        transaction_id=transaction.id, actor=approved_by,
        data={"from": str(previous.amount), "to": str(invoice.amount),
              "invoice_id": invoice.id},
    )
    db.session.commit()
    return revision


# ---------------------------------------------------------------- checkout

def evaluate_checkout(transaction):
    """Decide on the server whether a payment order may be created."""
    reasons = []
    invoice = latest_invoice(transaction)
    check = None
    original = original_approval(transaction)
    approval = current_approval(transaction)

    if transaction.status == "NEEDS_REVIEW":
        reasons.append("A payment was captured for a different amount than approved. "
                       "It needs manual review.")
    if approval is None:
        reasons.append(LEGACY_APPROVAL)
    elif invoice is None:
        reasons.append("No invoice has been received for this approval yet.")
    else:
        check = check_invoice(transaction, invoice)
        if check["status"] != MATCH:
            reasons.append(check["headline"])

    quote = db.session.get(SupplierQuote, transaction.quote_id)
    procurement = db.session.get(ProcurementRequest, transaction.procurement_id)

    if original is not None and approval is not None:
        if quote is None or Decimal(str(quote.total_price)) != Decimal(str(original.amount)):
            reasons.append("The approved quote was changed after approval.")
        if Decimal(str(transaction.amount)) != Decimal(str(approval.amount)):
            reasons.append("The payment amount does not match the latest approval.")
        if Decimal(str(transaction.amount)) > Decimal(str(procurement.budget_amount)):
            reasons.append("The payment amount is over budget.")

    return {
        "allowed": not reasons,
        "reasons": reasons,
        "invoice": invoice,
        "check": check,
    }


# ------------------------------------------------------------------- views

def case_version(procurement_id):
    """Changes whenever anything happens to the case; used to reject edits
    made from an out-of-date browser tab."""
    latest = (DecisionEvent.query.filter_by(procurement_id=procurement_id)
              .order_by(DecisionEvent.id.desc()).first())
    return latest.id if latest else 0


def ensure_current(procurement_id, expected_version, required=False):
    if expected_version is None:
        if required:
            raise WorkflowError(
                "This page is out of date. Refresh to see the latest version of the "
                "case before changing it.", status=428, stale=True,
            )
        return
    if isinstance(expected_version, bool) or not isinstance(expected_version, int) \
            or expected_version != case_version(procurement_id):
        raise WorkflowError(
            "This case changed in another tab or window. Nothing was saved; "
            "the latest version is shown now.", status=409, stale=True,
        )


def case_view(procurement):
    transaction = active_transaction(procurement) or (
        PaymentTransaction.query.filter_by(procurement_id=procurement.id)
        .order_by(PaymentTransaction.id.desc()).first()
    )
    events = (DecisionEvent.query.filter_by(procurement_id=procurement.id)
              .order_by(DecisionEvent.id.asc()).all())

    view = {
        "procurement": procurement.to_dict(),
        "transaction": None,
        "approved_quote": None,
        "approvals": [],
        "invoices": [],
        "latest_invoice": None,
        "check": None,
        "checkout": {
            "allowed": False,
            "reasons": ["No quote has been approved yet."],
            "orders_created": 0,
        },
        "events": [event.to_dict() for event in events],
        "version": events[-1].id if events else 0,
    }
    if transaction is None:
        return view

    quote = db.session.get(SupplierQuote, transaction.quote_id)
    invoices = (Invoice.query.filter_by(transaction_id=transaction.id)
                .order_by(Invoice.id.asc()).all())
    gate = evaluate_checkout(transaction)

    view.update({
        "transaction": {
            "id": transaction.id,
            "status": transaction.status,
            "amount": str(transaction.amount),
            "currency": transaction.currency,
            "paypal_order_id": transaction.paypal_order_id,
            "paypal_capture_id": transaction.paypal_capture_id,
        },
        "approved_quote": quote.to_dict() if quote else None,
        "approvals": [a.to_dict() for a in approvals_for(transaction)],
        "invoices": [i.to_dict() for i in invoices],
        "latest_invoice": gate["invoice"].to_dict() if gate["invoice"] else None,
        "check": gate["check"],
        "checkout": {
            "allowed": gate["allowed"] and transaction.status in {
                "APPROVED", "ORDER_PENDING", "ORDER_CREATED"},
            "reasons": gate["reasons"],
            "orders_created": orders_created_count(transaction),
            "status": transaction.status,
        },
    })
    return view


def case_summary(procurement):
    view = case_view(procurement)
    return {
        "id": procurement.id,
        "title": procurement.title,
        "status": procurement.status,
        "budget_amount": str(procurement.budget_amount),
        "check_status": view["check"]["status"] if view["check"] else None,
        # The changed-recipient case is shown invoice-first; its tab should not
        # give the answer away before the first payment attempt.
        "unreviewed": bool(
            view["check"] and view["check"]["problem_fields"] == ["payee"]
            and not any(e["event_type"] == "CHECKOUT_HELD" for e in view["events"])
        ),
        "transaction_status": (view["transaction"] or {}).get("status"),
    }
