import os
from pathlib import Path
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env")


def _env_flag(name, default="false"):
    return os.getenv(name, default).strip().lower() in {"1", "true", "yes", "on"}


def _env_list(name, default):
    raw = os.getenv(name, default)
    return [item.strip() for item in raw.split(",") if item.strip()]


class Config:
    SECRET_KEY = os.getenv(
        "SECRET_KEY",
        "development-only-key-change-before-deployment"
    )

    # Relative SQLite paths live in backend/instance/. Override with
    # DATABASE_URL (for example a fresh file for a demo or a hosted database).
    SQLALCHEMY_DATABASE_URI = os.getenv("DATABASE_URL", "sqlite:///paypilot.db")
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Browser origins allowed to call the API (comma-separated).
    CORS_ORIGINS = _env_list(
        "FRONTEND_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173",
    )

    # Demo mode seeds three synthetic invoice cases and enables the
    # "Reset demo" endpoint. Never enable it on a database with real data.
    DEMO_MODE = _env_flag("PAYPILOT_DEMO_MODE")

    # Public demo limits: workspaces expire after this many idle hours, at most
    # DEMO_MAX_WORKSPACES exist at once, and one address may start at most
    # DEMO_WORKSPACES_PER_IP_PER_HOUR of them.
    DEMO_WORKSPACE_TTL_HOURS = int(os.getenv("DEMO_WORKSPACE_TTL_HOURS", "24"))
    DEMO_MAX_WORKSPACES = int(os.getenv("DEMO_MAX_WORKSPACES", "500"))
    DEMO_WORKSPACES_PER_IP_PER_HOUR = int(os.getenv("DEMO_WORKSPACES_PER_IP_PER_HOUR", "30"))
    # Number of reverse proxies in front of the app that append to
    # X-Forwarded-For. 0 (default) ignores forwarding headers entirely.
    # Must match the real hosting chain; validated in create_app().
    TRUSTED_PROXY_COUNT = os.getenv("TRUSTED_PROXY_COUNT", "0")

    # Request bodies are small JSON objects.
    MAX_CONTENT_LENGTH = 16 * 1024

    # How long a checkout attempt counts as "in progress" before a retry may
    # ask PayPal again with the same request ID. Longer than the worst case of
    # one attempt: a 30 s token call plus a 30 s order call.
    CHECKOUT_PENDING_SECONDS = int(os.getenv("CHECKOUT_PENDING_SECONDS", "90"))

    # "paypal_sandbox": real PayPal Sandbox checkout.
    # "simulated": an in-app stand-in so anyone can finish the flow without a
    # PayPal account. Defaults to Sandbox only when Sandbox keys are present.
    PAYMENT_MODE = os.getenv("PAYMENT_MODE") or (
        "paypal_sandbox"
        if os.getenv("PAYPAL_CLIENT_ID") and os.getenv("PAYPAL_CLIENT_SECRET")
        else "simulated"
    )

    # Public address of the web app, used for PayPal return links. Optional:
    # when unset it is taken from the browser's Origin header.
    FRONTEND_URL = os.getenv("FRONTEND_URL", "")

    # Built frontend served by Flask in a single-service deployment.
    FRONTEND_DIST = os.getenv("FRONTEND_DIST", str(PROJECT_ROOT / "frontend" / "dist"))
