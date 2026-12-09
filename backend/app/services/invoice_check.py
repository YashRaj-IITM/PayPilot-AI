"""Deterministic comparison of an incoming invoice with what was approved.

No AI and no guessing: every field is either an exact match, different, or
missing, and every result carries a one-sentence explanation a treasurer can
check against the documents on screen.
"""
from decimal import Decimal

MATCH = "MATCH"
HOLD = "HOLD"


def format_money(amount, currency="USD"):
    if amount is None:
        return "no total"
    value = Decimal(str(amount)).quantize(Decimal("0.01"))
    if currency == "USD":
        return f"${value:,.2f}"
    return f"{currency} {value:,.2f}"


def _clean_text(value):
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def compare_invoice(approved, invoice, budget_amount):
    """Compare invoice terms with approved terms.

    approved: dict with amount (Decimal), currency (str), quote_reference (str)
    invoice:  dict with amount (Decimal or None), currency, quote_reference
    budget_amount: Decimal
    """
    approved_amount = Decimal(str(approved["amount"]))
    approved_currency = approved["currency"]
    approved_reference = approved["quote_reference"]

    invoice_amount = invoice.get("amount")
    invoice_amount = Decimal(str(invoice_amount)) if invoice_amount is not None else None
    invoice_currency = _clean_text(invoice.get("currency"))
    invoice_currency = invoice_currency.upper() if invoice_currency else None
    invoice_reference = _clean_text(invoice.get("quote_reference"))

    fields = []
    difference = None

    # Total
    if invoice_amount is None:
        fields.append({
            "field": "amount", "label": "Total",
            "approved": str(approved_amount), "invoiced": None, "status": "missing",
            "explanation": "This invoice does not state a total, so PayPilot cannot "
                           "confirm what you would be paying.",
        })
    elif invoice_amount != approved_amount:
        difference = invoice_amount - approved_amount
        direction = "more" if difference > 0 else "less"
        fields.append({
            "field": "amount", "label": "Total",
            "approved": str(approved_amount), "invoiced": str(invoice_amount),
            "status": "different",
            "difference": str(difference),
            "explanation": (
                f"You approved {format_money(approved_amount, approved_currency)}. "
                f"This invoice asks for {format_money(invoice_amount, approved_currency)}, "
                f"{format_money(abs(difference), approved_currency)} {direction} than approved."
            ),
        })
    else:
        fields.append({
            "field": "amount", "label": "Total",
            "approved": str(approved_amount), "invoiced": str(invoice_amount),
            "status": "match", "explanation": "Same total as your approval.",
        })

    # Currency
    if invoice_currency is None:
        fields.append({
            "field": "currency", "label": "Currency",
            "approved": approved_currency, "invoiced": None, "status": "missing",
            "explanation": "This invoice does not state a currency.",
        })
    elif invoice_currency != approved_currency:
        fields.append({
            "field": "currency", "label": "Currency",
            "approved": approved_currency, "invoiced": invoice_currency,
            "status": "different",
            "explanation": f"You approved a payment in {approved_currency}; "
                           f"this invoice is in {invoice_currency}.",
        })
    else:
        fields.append({
            "field": "currency", "label": "Currency",
            "approved": approved_currency, "invoiced": invoice_currency,
            "status": "match", "explanation": "Same currency as your approval.",
        })

    # Quote reference
    if invoice_reference is None:
        fields.append({
            "field": "quote_reference", "label": "Quote reference",
            "approved": approved_reference, "invoiced": None, "status": "missing",
            "explanation": "This invoice does not say which quote it is for.",
        })
    elif invoice_reference.casefold() != approved_reference.casefold():
        fields.append({
            "field": "quote_reference", "label": "Quote reference",
            "approved": approved_reference, "invoiced": invoice_reference,
            "status": "different",
            "explanation": f"This invoice refers to {invoice_reference}, "
                           f"but you approved quote {approved_reference}.",
        })
    else:
        fields.append({
            "field": "quote_reference", "label": "Quote reference",
            "approved": approved_reference, "invoiced": invoice_reference,
            "status": "match", "explanation": "Refers to the quote you approved.",
        })

    # Pay-to account. Fails closed: without an approved recipient PayPilot
    # cannot confirm who would be paid, so the invoice is held.
    approved_payee = _clean_text(approved.get("payee"))
    if not approved_payee:
        fields.append({
            "field": "payee", "label": "Pay to",
            "approved": None, "invoiced": _clean_text(invoice.get("payee")),
            "status": "unverifiable",
            "explanation": (
                "Your approval has no recorded pay-to account, so PayPilot cannot "
                "confirm who would be paid. Approve a quote that includes the "
                "vendor's pay-to account."
            ),
        })
    else:
        invoice_payee = _clean_text(invoice.get("payee"))
        if invoice_payee is None:
            fields.append({
                "field": "payee", "label": "Pay to",
                "approved": approved_payee, "invoiced": None, "status": "missing",
                "explanation": "This invoice does not say who should be paid.",
            })
        elif invoice_payee.casefold() != approved_payee.casefold():
            fields.append({
                "field": "payee", "label": "Pay to",
                "approved": approved_payee, "invoiced": invoice_payee,
                "status": "different",
                "explanation": (
                    f"This invoice asks you to pay {invoice_payee}, but the quote you "
                    f"approved pays {approved_payee}. Changed payment details are a "
                    "common invoice-fraud pattern."
                ),
            })
        else:
            fields.append({
                "field": "payee", "label": "Pay to",
                "approved": approved_payee, "invoiced": invoice_payee,
                "status": "match", "explanation": "Same recipient as your approval.",
            })

    problems = [f for f in fields if f["status"] != "match"]
    status = MATCH if not problems else HOLD

    budget = Decimal(str(budget_amount))
    within_budget = None if invoice_amount is None else invoice_amount <= budget
    budget_check = {
        "budget": str(budget),
        "invoiced": str(invoice_amount) if invoice_amount is not None else None,
        "within_budget": within_budget,
    }
    if within_budget and status == HOLD and difference is not None:
        budget_check["note"] = (
            f"This invoice is within your {format_money(budget, approved_currency)} "
            "budget, so a budget check alone would let it through. PayPilot compares "
            "it with what you approved instead."
        )
    elif within_budget is False:
        budget_check["note"] = (
            f"This invoice is over your {format_money(budget, approved_currency)} budget."
        )

    return {
        "status": status,
        "fields": fields,
        "problem_fields": [f["field"] for f in problems],
        "difference": str(difference) if difference is not None else None,
        "headline": _headline(status, problems, difference, approved_currency),
        "next_action": _next_action(problems, difference, approved_currency),
        "budget_check": budget_check,
        "revision_allowed": (
            [f["field"] for f in problems] == ["amount"] and difference is not None
        ),
    }


def _headline(status, problems, difference, currency):
    if status == MATCH:
        return "This invoice matches what you approved. Checkout is available."
    if len(problems) == 1 and problems[0]["field"] == "amount" and difference is not None:
        direction = "more" if difference > 0 else "less"
        return (f"On hold: this invoice asks for "
                f"{format_money(abs(difference), currency)} {direction} than you approved.")
    if len(problems) == 1 and problems[0]["field"] == "payee" \
            and problems[0]["status"] == "different":
        return ("On hold: this invoice asks you to pay a different account than "
                "the one you approved.")
    if len(problems) == 1 and problems[0]["status"] == "unverifiable":
        return "On hold: this approval has no recorded recipient to check against."
    if len(problems) == 1 and problems[0]["status"] == "missing":
        label = "recipient" if problems[0]["field"] == "payee" else problems[0]["label"].lower()
        return f"On hold: the invoice is missing its {label}."
    labels = ", ".join(p["label"].lower() for p in problems)
    return f"On hold: the invoice does not match your approval ({labels})."


def _next_action(problems, difference, currency):
    if not problems:
        return None
    first = problems[0]
    if len(problems) == 1 and first["field"] == "amount" and difference is not None:
        extra = format_money(abs(difference), currency)
        word = "extra" if difference > 0 else "lower"
        return (
            f"Ask the vendor to confirm the {word} {extra} using the contact details "
            "on your approved quote, not the ones on this invoice. Then enter their "
            "corrected invoice, or approve the new amount if the change is legitimate."
        )
    if any(p["field"] == "payee" and p["status"] == "unverifiable" for p in problems):
        return (
            "This approval was recorded without a pay-to account, so payment stays "
            "on hold. Add the vendor's pay-to account to a quote and approve it again."
        )
    if any(p["field"] == "payee" and p["status"] == "different" for p in problems):
        return (
            "Do not pay the new account. Contact the vendor using the phone number "
            "or email on your approved quote, not the ones on this invoice, and ask "
            "them to confirm where to pay. Then enter their corrected invoice. "
            "Approving a new amount cannot clear a changed recipient."
        )
    if all(p["status"] == "missing" for p in problems):
        missing = ", ".join(p["label"].lower() for p in problems)
        return (f"Ask the vendor for an invoice that states the {missing}. "
                "Checkout stays on hold until it does.")
    return ("Ask the vendor which order this invoice is for, using the contact "
            "details on your approved quote, and enter a corrected invoice.")
