import re
from decimal import Decimal, InvalidOperation
from flask import Blueprint, request, jsonify

from app import db
from app.models.procurement import ProcurementRequest, SupplierQuote, AIAnalysis
from app.services.workspace import (
    current_workspace_id, procurement_in_scope, procurements_query,
)

procurement_bp = Blueprint("procurement", __name__)

PAYEE_PATTERN = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
MAX_QUOTES_PER_REQUEST = 50


@procurement_bp.before_request
def legacy_mutations_off_in_demo():
    """The public demo only uses its seeded cases; creating requests, adding
    quotes and running the analysis are switched off there."""
    from flask import current_app
    if current_app.config.get("DEMO_MODE") and request.method == "POST":
        return jsonify({
            "success": False,
            "error": "This action is switched off in the public demo.",
        }), 403


def parse_money(value):
    try:
        amount = Decimal(str(value))
        if not amount.is_finite():
            raise ValueError("Amount must be a number.")
        amount = amount.quantize(Decimal("0.01"))
        if amount <= 0:
            raise ValueError("Amount must be positive.")
        return amount
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("Enter a valid positive monetary amount.")


def build_quote(data):
    if not isinstance(data, dict):
        raise ValueError("Each quote must be an object.")

    supplier = str(data.get("supplier_name", "")).strip()
    description = str(data.get("item_description", "")).strip()

    if not supplier or not description:
        raise ValueError("Supplier name and item description are required.")

    if len(supplier) > 150:
        raise ValueError("Supplier name is too long.")

    if len(description) > 5000:
        raise ValueError("Item description is too long.")

    unit_price = parse_money(data.get("unit_price"))

    quantity = data.get("quantity")
    if isinstance(quantity, bool) or not isinstance(quantity, int):
        raise ValueError("Quantity must be a positive integer.")

    if quantity < 1 or quantity > 100000:
        raise ValueError("Quantity is outside the allowed range.")

    delivery_days = data.get("delivery_days")
    if delivery_days is not None:
        if (
            isinstance(delivery_days, bool)
            or not isinstance(delivery_days, int)
            or not 0 <= delivery_days <= 3650
        ):
            raise ValueError("Delivery days must be between 0 and 3650.")

    payee = data.get("payee")
    if payee is not None:
        payee = str(payee).strip() or None
    if payee is not None and not PAYEE_PATTERN.match(payee):
        raise ValueError(
            "Pay-to must be the vendor's payment email, for example billing@vendor.example."
        )

    reference = data.get("reference")
    if reference is not None:
        reference = str(reference).strip() or None
        if reference and len(reference) > 50:
            raise ValueError("Quote reference is too long.")

    return SupplierQuote(
        reference=reference,
        payee=payee,
        supplier_name=supplier,
        item_description=description,
        unit_price=unit_price,
        quantity=quantity,
        total_price=unit_price * quantity,
        delivery_days=delivery_days,
        source_url=data.get("source_url")
    )


@procurement_bp.route("/procurements", methods=["POST"])
def create_procurement():
    data = request.get_json(silent=True) or {}

    try:
        title = str(data.get("title", "")).strip()
        description = str(data.get("description", "")).strip()
        currency = str(data.get("currency", "USD")).upper()

        if not title or not description:
            raise ValueError("Title and description are required.")

        if len(title) > 150 or len(description) > 5000:
            raise ValueError("Title or description is too long.")

        # USD is our initial PayPal checkout currency.
        if currency != "USD":
            raise ValueError("The MVP currently supports USD only.")

        budget = parse_money(data.get("budget_amount"))

        quotes_data = data.get("quotes", [])
        if not isinstance(quotes_data, list) or len(quotes_data) > 50:
            raise ValueError("Quotes must be a list of at most 50 items.")

        procurement = ProcurementRequest(
            title=title,
            description=description,
            budget_amount=budget,
            currency=currency,
            status="DRAFT",
            workspace_id=current_workspace_id()
        )

        db.session.add(procurement)
        db.session.flush()

        for quote_data in quotes_data:
            quote = build_quote(quote_data)
            quote.procurement_id = procurement.id
            db.session.add(quote)

        db.session.commit()

        return jsonify({
            "success": True,
            "message": "Procurement request created.",
            "procurement": procurement.to_dict()
        }), 201

    except ValueError as error:
        db.session.rollback()
        return jsonify({
            "success": False,
            "error": str(error)
        }), 400

    except Exception:
        db.session.rollback()
        return jsonify({
            "success": False,
            "error": "Unable to create procurement request."
        }), 500


@procurement_bp.route("/procurements", methods=["GET"])
def list_procurements():
    records = procurements_query().order_by(
        ProcurementRequest.created_at.desc()
    ).all()

    return jsonify({
        "success": True,
        "count": len(records),
        "procurements": [item.to_dict() for item in records]
    }), 200


@procurement_bp.route("/procurements/<int:procurement_id>", methods=["GET"])
def get_procurement(procurement_id):
    procurement = procurement_in_scope(procurement_id)

    if procurement is None:
        return jsonify({
            "success": False,
            "error": "Procurement request not found."
        }), 404

    return jsonify({
        "success": True,
        "procurement": procurement.to_dict()
    }), 200


@procurement_bp.route(
    "/procurements/<int:procurement_id>/quotes",
    methods=["POST"]
)
def add_supplier_quote(procurement_id):
    procurement = procurement_in_scope(procurement_id)

    if procurement is None:
        return jsonify({
            "success": False,
            "error": "Procurement request not found."
        }), 404

    if len(procurement.quotes) >= MAX_QUOTES_PER_REQUEST:
        return jsonify({
            "success": False,
            "error": f"A request can have at most {MAX_QUOTES_PER_REQUEST} quotes.",
        }), 400

    try:
        quote = build_quote(request.get_json(silent=True) or {})
        quote.procurement_id = procurement.id

        db.session.add(quote)
        db.session.commit()

        return jsonify({
            "success": True,
            "message": "Supplier quote added.",
            "quote": quote.to_dict()
        }), 201

    except ValueError as error:
        db.session.rollback()
        return jsonify({
            "success": False,
            "error": str(error)
        }), 400

    except Exception:
        db.session.rollback()
        return jsonify({
            "success": False,
            "error": "Unable to save supplier quote."
        }), 500



@procurement_bp.route(
    "/procurements/<int:procurement_id>/analyze",
    methods=["POST"]
)
def analyze_procurement_request(procurement_id):
    """Rank quotes with the rule-based engine; add a Gemini explanation if
    one is configured. The analysis succeeds without Gemini."""
    import logging
    import os

    from app.services.procurement_intelligence import analyze_procurement

    procurement = procurement_in_scope(procurement_id)

    if procurement is None:
        return jsonify({
            "success": False,
            "error": "Procurement request not found."
        }), 404

    try:
        analysis = analyze_procurement(procurement)
    except ValueError as error:
        return jsonify({
            "success": False,
            "error": str(error)
        }), 400

    insights = None
    ai_status = "not_configured"

    if os.getenv("GEMINI_API_KEY"):
        try:
            from app.services.gemini_agent import generate_procurement_insights
            insights = generate_procurement_insights(procurement, analysis)
            ai_status = "ok"
        except Exception:
            logging.exception("Gemini explanation failed; using rule-based result only")
            ai_status = "failed"

    try:
        record = AIAnalysis(
            procurement_id=procurement.id,
            provider=insights["provider"] if insights else "paypilot_rules_engine",
            model=insights["model"] if insights else "procurement-scoring-v1",
            summary=(
                insights["report"] if insights
                else "Rule-based supplier ranking from the submitted quotations."
            ),
            analysis_json={
                "deterministic_analysis": analysis,
                "ai_report": insights["report"] if insights else None,
                "ai_status": ai_status,
            }
        )

        if procurement.status in ("DRAFT", "ANALYZED"):
            procurement.status = "ANALYZED"

        db.session.add(record)
        db.session.commit()

        return jsonify({
            "success": True,
            "message": "Procurement analysis completed.",
            "analysis_id": record.id,
            "status": procurement.status,
            "deterministic_analysis": analysis,
            "ai_status": ai_status,
            "ai_insights": {
                "provider": insights["provider"],
                "model": insights["model"],
                "report": insights["report"],
                "finish_reason": insights.get("finish_reason"),
                "token_usage": insights.get("token_usage")
            } if insights else None
        }), 200

    except Exception:
        db.session.rollback()
        return jsonify({
            "success": False,
            "error": "Unable to save analysis."
        }), 500
