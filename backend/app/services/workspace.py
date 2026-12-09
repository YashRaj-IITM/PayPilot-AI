"""Private demo workspaces: in demo mode every browser gets its own cases.

A random token in an HttpOnly cookie identifies the workspace; only its
SHA-256 hash is stored. Every route looks records up through the helpers
below, so a case ID from another workspace behaves as if it does not exist.
Outside demo mode there is no workspace (None) and nothing changes.
"""
import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone

from flask import current_app, g, jsonify, request
from sqlalchemy import and_, or_

from app import db
from app.models.payment_safety import DemoWorkspace, SimulatedOrder
from app.models.procurement import PaymentTransaction, ProcurementRequest

COOKIE = "paypilot_demo"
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


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _client_hash():
    # remote_addr is the socket peer, or (when TRUSTED_PROXY_COUNT > 0) the
    # address ProxyFix took from the entries our own proxies appended.
    # Forwarding headers are never parsed here.
    address = request.remote_addr or ""
    key = str(current_app.config.get("SECRET_KEY", "")).encode()
    return hmac.new(key, address.encode(), hashlib.sha256).hexdigest()


def _expired_before():
    return _now() - timedelta(hours=current_app.config.get("DEMO_WORKSPACE_TTL_HOURS", 24))


def purge_expired(limit=50):
    """Delete expired workspaces and only their own records."""
    from app.services.demo_seed import clear_workspace

    cutoff = _expired_before()
    expired = (DemoWorkspace.query
               .filter(or_(DemoWorkspace.last_seen_at < cutoff,
                           and_(DemoWorkspace.last_seen_at.is_(None),
                                DemoWorkspace.created_on < cutoff)))
               .limit(limit).all())
    for workspace in expired:
        clear_workspace(workspace.id)          # never touches workspace None
        db.session.delete(workspace)
    db.session.commit()
    return len(expired)


def _refuse(status, message):
    return jsonify(success=False, error=message), status


def _create_workspace():
    """Create a workspace within the global and per-address limits.

    The limits are checked again after the insert, so simultaneous requests
    can fail closed but cannot push past them.
    """
    purge_expired()
    cutoff = _expired_before()
    hour_ago = _now() - timedelta(hours=1)
    creator = _client_hash()
    max_total = current_app.config.get("DEMO_MAX_WORKSPACES", 500)
    per_ip = current_app.config.get("DEMO_WORKSPACES_PER_IP_PER_HOUR", 30)

    def active_count():
        return DemoWorkspace.query.filter(DemoWorkspace.last_seen_at >= cutoff).count()

    def recent_from_creator():
        return DemoWorkspace.query.filter(DemoWorkspace.creator_hash == creator,
                                          DemoWorkspace.created_on >= hour_ago).count()

    if recent_from_creator() >= per_ip:
        return None, _refuse(429, "Too many demo sessions were started from this network. "
                                  "Please wait a few minutes and reload.")
    if active_count() >= max_total:
        return None, _refuse(503, "The demo is busy. Please try again in a few minutes.")

    token = secrets.token_urlsafe(32)
    now = _now()
    workspace = DemoWorkspace(token_hash=_hash(token), creator_hash=creator,
                              created_on=now, last_seen_at=now)
    db.session.add(workspace)
    db.session.commit()

    if recent_from_creator() > per_ip or active_count() > max_total:
        db.session.delete(workspace)
        db.session.commit()
        return None, _refuse(503, "The demo is busy. Please try again in a few minutes.")
    return (workspace, token), None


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
            cutoff = _expired_before()
            if workspace and (workspace.last_seen_at or workspace.created_on or _now()) >= cutoff:
                g.workspace_id = workspace.id
                # Refresh "last seen" at most every few minutes.
                if workspace.last_seen_at is None or \
                        workspace.last_seen_at < _now() - timedelta(minutes=5):
                    workspace.last_seen_at = _now()
                    db.session.commit()
                return None

        # A new (or returning, expired) visitor starts by loading the case list.
        if request.method == "GET" and request.path == "/api/cases":
            created, refusal = _create_workspace()
            if refusal:
                return refusal
            workspace, token = created
            g.workspace_id = workspace.id
            g.new_workspace_token = token

            from app.services.demo_seed import seed_workspace
            seed_workspace(workspace.id)
            return None

        return _refuse(409, "Your demo session has expired. Reload the page to start a "
                            "private demo.")

    @app.after_request
    def set_workspace_cookie(response):
        token = getattr(g, "new_workspace_token", None)
        if token:
            secure = request.headers.get("X-Forwarded-Proto", request.scheme) == "https"
            response.set_cookie(COOKIE, token, httponly=True, samesite="Lax",
                                secure=secure, max_age=7 * 24 * 3600)
        return response
