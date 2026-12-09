"""REAL PayPal Sandbox checks (not mocked). Skipped unless you opt in:

    RUN_PAYPAL_SANDBOX_TESTS=1 PAYPAL_MODE=sandbox \\
    PAYPAL_CLIENT_ID=... PAYPAL_CLIENT_SECRET=... python -m pytest -m sandbox_live

These create Sandbox orders only. They never capture, and they refuse to run
against live PayPal. They verify the assumption the retry logic depends on:
the same PayPal-Request-Id returns the same order.
"""
import os
import uuid

import pytest

pytestmark = [
    pytest.mark.sandbox_live,
    pytest.mark.skipif(
        os.getenv("RUN_PAYPAL_SANDBOX_TESTS") != "1"
        or not os.getenv("PAYPAL_CLIENT_ID")
        or not os.getenv("PAYPAL_CLIENT_SECRET"),
        reason="Real PayPal Sandbox test: set RUN_PAYPAL_SANDBOX_TESTS=1 and "
               "Sandbox credentials to run.",
    ),
]


@pytest.fixture(autouse=True)
def sandbox_only():
    assert os.getenv("PAYPAL_MODE", "sandbox").lower() == "sandbox", \
        "Refusing to run against live PayPal."


def test_same_request_id_returns_same_sandbox_order():
    from app.services.paypal_service import create_order, get_order

    request_id = f"paypilot-test-{uuid.uuid4()}"
    first = create_order("1.00", "USD", "PayPilot Sandbox idempotency test", 0,
                         transaction_id=None, request_id=request_id)
    second = create_order("1.00", "USD", "PayPilot Sandbox idempotency test", 0,
                          transaction_id=None, request_id=request_id)

    assert first["id"] == second["id"]
    assert get_order(first["id"])["status"] in {"CREATED", "PAYER_ACTION_REQUIRED"}


def test_different_request_ids_create_different_sandbox_orders():
    from app.services.paypal_service import create_order

    a = create_order("1.00", "USD", "PayPilot Sandbox test", 0,
                     request_id=f"paypilot-test-{uuid.uuid4()}")
    b = create_order("1.00", "USD", "PayPilot Sandbox test", 0,
                     request_id=f"paypilot-test-{uuid.uuid4()}")
    assert a["id"] != b["id"]
