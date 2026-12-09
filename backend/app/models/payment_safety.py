"""Records for the SafeSpace invoice check.

ApprovalRecord: what a person approved (never edited; revisions add a row).
Invoice: what the vendor asked to be paid, exactly as entered.
DecisionEvent: a plain-language history of every check and decision.
"""
from app import db
from datetime import timezone

from app.models.procurement import utc_now


def iso_utc(value):
    """SQLite drops the timezone; stored values are UTC, so say so explicitly
    or browsers will read them as local time."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


class ApprovalRecord(db.Model):
    __tablename__ = "approval_records"

    id = db.Column(db.Integer, primary_key=True)
    procurement_id = db.Column(
        db.Integer, db.ForeignKey("procurement_requests.id"), nullable=False
    )
    transaction_id = db.Column(
        db.Integer, db.ForeignKey("payment_transactions.id"), nullable=False
    )
    quote_id = db.Column(
        db.Integer, db.ForeignKey("supplier_quotes.id"), nullable=False
    )

    # ORIGINAL: the quote approval. REVISION: an explicitly approved change.
    kind = db.Column(db.String(20), nullable=False)
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    currency = db.Column(db.String(3), nullable=False)
    quote_reference = db.Column(db.String(50), nullable=False)
    payee = db.Column(db.String(150), nullable=True)

    # There is no login in this prototype: this is the name the person typed.
    approved_by = db.Column(db.String(100), nullable=False)
    reason = db.Column(db.Text, nullable=True)

    invoice_id = db.Column(db.Integer, db.ForeignKey("invoices.id"), nullable=True)
    previous_amount = db.Column(db.Numeric(12, 2), nullable=True)

    created_at = db.Column(db.DateTime(timezone=True), default=utc_now, nullable=False)

    def to_dict(self):
        return {
            "id": self.id,
            "kind": self.kind,
            "amount": str(self.amount),
            "currency": self.currency,
            "quote_reference": self.quote_reference,
            "payee": self.payee,
            "approved_by": self.approved_by,
            "reason": self.reason,
            "invoice_id": self.invoice_id,
            "previous_amount": (
                str(self.previous_amount) if self.previous_amount is not None else None
            ),
            "created_at": iso_utc(self.created_at),
        }


class Invoice(db.Model):
    __tablename__ = "invoices"

    id = db.Column(db.Integer, primary_key=True)
    procurement_id = db.Column(
        db.Integer, db.ForeignKey("procurement_requests.id"), nullable=False
    )
    transaction_id = db.Column(
        db.Integer, db.ForeignKey("payment_transactions.id"), nullable=False
    )

    invoice_number = db.Column(db.String(50), nullable=True)
    quote_reference = db.Column(db.String(50), nullable=True)
    # None means the invoice did not state a total.
    amount = db.Column(db.Numeric(12, 2), nullable=True)
    currency = db.Column(db.String(3), nullable=True)
    payee = db.Column(db.String(150), nullable=True)

    entered_by = db.Column(db.String(100), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utc_now, nullable=False)

    def to_dict(self):
        return {
            "id": self.id,
            "invoice_number": self.invoice_number,
            "quote_reference": self.quote_reference,
            "amount": str(self.amount) if self.amount is not None else None,
            "currency": self.currency,
            "payee": self.payee,
            "entered_by": self.entered_by,
            "created_at": iso_utc(self.created_at),
        }


class DecisionEvent(db.Model):
    __tablename__ = "decision_events"

    id = db.Column(db.Integer, primary_key=True)
    procurement_id = db.Column(
        db.Integer, db.ForeignKey("procurement_requests.id"), nullable=False
    )
    transaction_id = db.Column(
        db.Integer, db.ForeignKey("payment_transactions.id"), nullable=True
    )

    event_type = db.Column(db.String(40), nullable=False)
    message = db.Column(db.Text, nullable=False)
    actor = db.Column(db.String(100), nullable=True)
    data = db.Column(db.JSON, nullable=True)

    created_at = db.Column(db.DateTime(timezone=True), default=utc_now, nullable=False)

    def to_dict(self):
        return {
            "id": self.id,
            "event_type": self.event_type,
            "message": self.message,
            "actor": self.actor,
            "data": self.data,
            "created_at": iso_utc(self.created_at),
        }


class SimulatedOrder(db.Model):
    """Orders of the in-app simulated checkout (PAYMENT_MODE=simulated)."""
    __tablename__ = "simulated_orders"

    id = db.Column(db.String(40), primary_key=True)
    request_id = db.Column(db.String(64), unique=True, nullable=False)
    transaction_id = db.Column(db.Integer, nullable=True)
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    currency = db.Column(db.String(3), nullable=False)
    description = db.Column(db.String(200), nullable=True)
    status = db.Column(db.String(20), nullable=False, default="CREATED")
    return_url = db.Column(db.String(500), nullable=False)
    cancel_url = db.Column(db.String(500), nullable=False)
    approve_url = db.Column(db.String(500), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utc_now, nullable=False)

    def to_dict(self):
        return {
            "id": self.id,
            "amount": str(self.amount),
            "currency": self.currency,
            "description": self.description,
            "status": self.status,
        }


class DemoWorkspace(db.Model):
    """A private set of demo cases for one browser (demo mode only)."""
    __tablename__ = "demo_workspaces"

    id = db.Column(db.Integer, primary_key=True)
    token_hash = db.Column(db.String(64), unique=True, nullable=False)
    # Keyed hash of the visitor's IP address, used only for the creation rate
    # limit. The address itself is never stored.
    creator_hash = db.Column(db.String(64), nullable=True, index=True)
    # Naive UTC, compared in SQL for expiry and rate limits.
    created_on = db.Column(db.DateTime, nullable=True, index=True)
    last_seen_at = db.Column(db.DateTime, nullable=True, index=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utc_now, nullable=False)
