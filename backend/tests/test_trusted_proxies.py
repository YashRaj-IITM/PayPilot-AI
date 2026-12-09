"""Client addresses for the demo rate limit come from Werkzeug's ProxyFix with a
validated TRUSTED_PROXY_COUNT, never from raw forwarding headers.

These tests simulate proxies locally. They do not establish the correct
count for Render or any other host."""
import pytest

from app import create_app

DEMO = {"DEMO_MODE": True, "PAYMENT_MODE": "simulated", "DEMO_WORKSPACES_PER_IP_PER_HOUR": 2}
PROXY = "10.0.0.7"      # the socket peer: our (simulated) proxy


def visit(app, forwarded=None, peer=PROXY):
    client = app.test_client()
    headers = {"X-Forwarded-For": forwarded} if forwarded else {}
    return client.get("/api/cases", headers=headers,
                      environ_base={"REMOTE_ADDR": peer}).status_code


@pytest.mark.parametrize("app", [DEMO], indirect=True)
def test_without_trusted_proxies_forwarding_headers_are_ignored(app):
    codes = [visit(app, forwarded=f"198.51.100.{n}") for n in range(3)]
    assert codes == [200, 200, 429]          # all counted as the socket peer


@pytest.mark.parametrize("app", [{**DEMO, "TRUSTED_PROXY_COUNT": "1"}], indirect=True)
def test_spoofed_entries_cannot_bypass_the_limit_behind_one_proxy(app):
    # The client controls everything left of the entry our proxy appended.
    codes = [visit(app, forwarded=f"198.51.100.{n}, 203.0.113.5") for n in range(3)]
    assert codes == [200, 200, 429]


@pytest.mark.parametrize("app", [{**DEMO, "TRUSTED_PROXY_COUNT": "1"}], indirect=True)
def test_different_trusted_clients_are_limited_separately(app):
    first = [visit(app, forwarded="203.0.113.5") for _ in range(3)]
    second = [visit(app, forwarded="203.0.113.6") for _ in range(2)]
    assert first == [200, 200, 429] and second == [200, 200]


@pytest.mark.parametrize("app", [{**DEMO, "TRUSTED_PROXY_COUNT": "2"}], indirect=True)
def test_too_few_forwarded_entries_fall_back_to_the_socket_peer(app):
    # Two proxies configured but only one entry present: ProxyFix keeps the
    # socket address, so these requests share one limit.
    codes = [visit(app, forwarded=f"198.51.100.{n}") for n in range(3)]
    assert codes == [200, 200, 429]


@pytest.mark.parametrize("bad", ["-1", "abc", "1.5", "", "6", True])
def test_invalid_proxy_count_is_rejected(tmp_path, bad):
    with pytest.raises(ValueError):
        create_app({"TESTING": True, "TRUSTED_PROXY_COUNT": bad,
                    "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'x.db'}"})


def test_default_is_zero_and_no_proxy_middleware(app):
    assert app.config["TRUSTED_PROXY_COUNT"] == 0
    assert type(app.wsgi_app).__name__ != "ProxyFix"
