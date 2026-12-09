"""Private demo workspaces: in demo mode every browser gets its own cases.

A random token in an HttpOnly cookie identifies the workspace; only its
SHA-256 hash is stored. Every route looks records up through the helpers
below, so a case ID from another workspace behaves as if it does not exist.
Outside demo mode there is no workspace (None) and nothing changes.
"""
import hashlib
import re
import secrets

from flask import current_app, g, jsonify, request

from app import db
from app.models.payment_safety import DemoWorkspace, SimulatedOrder
from app.models.procurement import PaymentTransaction, ProcurementRequest

COOKIE = "paypilot_demo"
MAX_WORKSPACES = 5000
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{43}$")


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def current_workspace_id():
    return getattr(g, "workspace_id", None)


def procurement_in_scope(procurement_id):
    procurement = db.session.get(ProcurementRequest, procurement_id)
    if procurement is None or procurement.workspace_id != current_workspace_id():
        return None
    return procurement


def transaction_in_scope(transaction_id):
    transaction = db.session.get(PaymentTransaction, transaction_id)
    if transaction is None or procurement_in_scope(transaction.procurement_id) is None:
        return None
    return transaction


def simulated_order_in_scope(order_id):
    order = db.session.get(SimulatedOrder, order_id)
    if order is None or order.transaction_id is None:
        return None
    if transaction_in_scope(order.transaction_id) is None:
        return None
    return order


def procurements_query():
    return ProcurementRequest.query.filter(
        ProcurementRequest.workspace_id.is_(None)
        if current_workspace_id() is None
        else ProcurementRequest.workspace_id == current_workspace_id()
    )


def register(app):
    """Attach the workspace to each API request (demo mode only)."""

    @app.before_request
    def attach_workspace():
        if not current_app.config.get("DEMO_MODE"):
            return None
        if not request.path.startswith("/api/") or request.path == "/api/health":
            return None
        if request.method == "OPTIONS":
            return None

        token = request.cookies.get(COOKIE, "")
        if _TOKEN.match(token):
            workspace = DemoWorkspace.query.filter_by(token_hash=_hash(token)).first()
            if workspace:
                g.workspace_id = workspace.id
                return None

        # A new visitor starts by loading the case list.
        if request.method == "GET" and request.path == "/api/cases":
            if DemoWorkspace.query.count() >= MAX_WORKSPACES:
                return jsonify(success=False,
                               error="The demo is busy. Please try again later."), 503
            token = secrets.token_urlsafe(32)
            workspace = DemoWorkspace(token_hash=_hash(token))
            db.session.add(workspace)
            db.session.commit()
            g.workspace_id = workspace.id
            g.new_workspace_token = token

            from app.services.demo_seed import seed_workspace
            seed_workspace(workspace.id)
            return None

        return jsonify(success=False,
                       error="Your demo session has expired. Reload the page to start a "
                             "private demo."), 409

    @app.after_request
    def set_workspace_cookie(response):
        token = getattr(g, "new_workspace_token", None)
        if token:
            secure = request.headers.get("X-Forwarded-Proto", request.scheme) == "https"
            response.set_cookie(COOKIE, token, httponly=True, samesite="Lax",
                                secure=secure, max_age=7 * 24 * 3600)
        return response
