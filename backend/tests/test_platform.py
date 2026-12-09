"""Analysis without Gemini, old-database upgrade, and pure invoice-check rules."""
import sqlite3
from decimal import Decimal

from app import create_app, db
from app.services.invoice_check import compare_invoice

APPROVED = {"amount": Decimal("480.00"), "currency": "USD", "quote_reference": "Q-2041",
            "payee": "billing@campusprint.example"}


def _analyze(client, make_case):
    case = make_case(approve=False)
    return case, client.post(f"/api/procurements/{case['procurement_id']}/analyze",
                             json={})


def test_analysis_without_gemini_key_succeeds_and_sets_status(client, make_case):
    case, response = _analyze(client, make_case)

    body = response.get_json()
    assert response.status_code == 200
    assert body["ai_status"] == "not_configured"
    assert body["ai_insights"] is None
    assert body["status"] == "ANALYZED"


def test_analysis_survives_gemini_failure(client, make_case, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "dummy")
    import app.services.gemini_agent as gemini

    def boom(*args, **kwargs):
        raise RuntimeError("Gemini unavailable")

    monkeypatch.setattr(gemini, "generate_procurement_insights", boom)
    case, response = _analyze(client, make_case)

    assert response.status_code == 200
    assert response.get_json()["ai_status"] == "failed"
    assert response.get_json()["status"] == "ANALYZED"


def test_database_from_november_version_gets_new_columns(tmp_path):
    path = tmp_path / "old.db"
    config = {"TESTING": True, "SQLALCHEMY_DATABASE_URI": f"sqlite:///{path}"}
    first = create_app(config)
    with first.app_context():
        db.engine.dispose()
    con = sqlite3.connect(path)
    con.execute("ALTER TABLE supplier_quotes DROP COLUMN reference")
    con.execute("ALTER TABLE payment_transactions DROP COLUMN checkout_request_id")
    con.commit()
    con.close()

    second = create_app(config)

    with second.app_context():
        columns = {r[1] for r in db.session.execute(
            db.text("PRAGMA table_info(payment_transactions)"))}
        db.engine.dispose()
    assert "checkout_request_id" in columns


def test_reference_comparison_ignores_case_and_spaces():
    result = compare_invoice(APPROVED, {"amount": "480", "currency": "usd",
                                        "quote_reference": "  q-2041 ",
                                        "payee": " Billing@CampusPrint.example"}, "600")
    assert result["status"] == "MATCH"


def test_lower_amount_is_also_held():
    result = compare_invoice(APPROVED, {"amount": "450", "currency": "USD",
                                        "quote_reference": "Q-2041",
                                        "payee": "billing@campusprint.example"}, "600")
    assert result["status"] == "HOLD"
    assert result["headline"] == ("On hold: this invoice asks for $30.00 less "
                                  "than you approved.")


def test_different_currency_is_held():
    result = compare_invoice(APPROVED, {"amount": "480", "currency": "EUR",
                                        "quote_reference": "Q-2041",
                                        "payee": "billing@campusprint.example"}, "600")
    assert result["problem_fields"] == ["currency"]
    assert result["revision_allowed"] is False
