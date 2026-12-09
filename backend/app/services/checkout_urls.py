"""Where the payer is sent back after checkout.

Order of preference:
1. PAYPAL_RETURN_URL / PAYPAL_CANCEL_URL, if set;
2. FRONTEND_URL, if set;
3. the Origin of the browser request, when it is an allowed origin or the
   same host as this server (a single-service deployment);
4. this server's own address.
"""
import os
from urllib.parse import urlencode, urlsplit

from flask import current_app, has_request_context, request


def frontend_base():
    configured = current_app.config.get("FRONTEND_URL")
    if configured:
        return configured.rstrip("/")

    if has_request_context():
        origin = (request.headers.get("Origin") or "").rstrip("/")
        if origin:
            allowed = {o.rstrip("/") for o in current_app.config.get("CORS_ORIGINS", [])}
            if origin in allowed or urlsplit(origin).netloc == request.host:
                return origin
        return request.url_root.rstrip("/")

    return "http://localhost:5173"


def _with_query(url, params):
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}{urlencode(params)}"


def checkout_urls(transaction_id=None):
    base = frontend_base()
    success = os.getenv("PAYPAL_RETURN_URL") or f"{base}/payment/success"
    cancel = os.getenv("PAYPAL_CANCEL_URL") or f"{base}/payment/cancel"
    if transaction_id is not None:
        success = _with_query(success, {"transaction_id": transaction_id})
    return {"return_url": success, "cancel_url": cancel, "frontend_base": base}
