# PayPilot

### Check the invoice before you pay

**Who it helps:** a student-club treasurer (or anyone in a small organisation) who
approves a vendor's quote and later receives the invoice.

**The risk:** the invoice asks for more than was approved, points to a different
quote, or leaves out the total. If the amount is still within budget, a
budget check alone lets it through.

**What PayPilot does:** it compares the invoice with what you approved, shows
exactly what changed, and holds payment on the server until the invoice matches,
or until a person explicitly approves the change. Every check and decision is
recorded in a plain-language history.

> Example: the club budgeted **$600** for posters and approved a **$480** quote.
> The printer's invoice asks for **$540**. That is within budget, but it is $60
> more than anyone approved, so PayPilot holds checkout and creates no payment
> order. The printer sends a corrected $480 invoice, and checkout opens.

## Try the demo

With demo mode on, every visitor gets a **private copy** of four fictional
cases. One judge's edits, payments or resets never change what another judge
sees, and an edit made from an out-of-date browser tab is rejected.

| Case | What you see |
|---|---|
| Amount changed | A $540 invoice for a $480 approval. It's held, with the $60 difference highlighted, even though it's within the $600 budget. Fix it with a corrected invoice, or approve the new amount. |
| Recipient changed | A $480 invoice that asks you to pay a different account. The invoice is shown first, the way a treasurer would see it. **Try simulated payment** really calls checkout; the server holds it and creates no order. An approved new amount can never clear a changed recipient. |
| Matching invoice | Checkout is available. |
| Total missing | Held until the vendor sends an invoice that states its total. |

**Reset my demo** restores your own four cases.

**Checkout modes.** With no PayPal keys, the app uses **simulated checkout**: a
clearly labelled stand-in for PayPal's approval page, so anyone can finish the
whole flow without a PayPal account. It goes through the same hold, approval
and retry code as PayPal. With Sandbox keys set, checkout goes to **PayPal
Sandbox** instead. Set `PAYMENT_MODE` to choose explicitly.

## What it checks, and what it can't

PayPilot checks four fields exactly, with no AI and no scoring:

- the **total**
- the **currency**
- the **quote reference**
- the **pay-to account**

Any difference or missing field holds checkout. There are two ways to resolve a hold:

- **Corrected invoice:** enter the vendor's new invoice. It is checked again from scratch.
- **Approve the new amount:** this only works when the total is the only difference, and the new total is within budget. You type the new total exactly, plus your name (self-reported) and a reason. The original approval stays on record next to the change. It can never clear a changed recipient.

Checkout is also safe to retry. A double click, a timeout, or cancelling on PayPal and paying again never creates a second payment order:

- Each checkout attempt has one PayPal request ID, saved before PayPal is called.
- An existing order is looked up and reused.
- If PayPal's answer is unknown, checkout stays pending instead of starting over.

**Limitations**

- A matching invoice can still come from a dishonest vendor. PayPilot catches discrepancies; it does not detect fraud.
- There is no login, so approver names are self-reported, not verified.
- PayPilot checks that the pay-to account matches the approval; it does not yet make PayPal send the money to that account.
- Payments are **simulated vendor payments** in PayPal Sandbox. The money goes to PayPilot's Sandbox merchant account, not to the vendor.
- It supports USD only.

## Run it locally

Requirements: Python 3.11+ and Node.js 20.19+ (or 22.12+).

```bash
cp .env.example .env              # demo mode is on in the example

python3 -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements.txt
cd backend && python run.py       # http://127.0.0.1:5000

# in a second terminal
cd frontend && npm ci && npm run dev   # open http://localhost:5173
```

The invoice check and the hold work without any API keys. To go through
PayPal Sandbox checkout, add your **Sandbox** client ID and secret to `.env`
and pay with a Sandbox buyer account. Gemini is optional: it only explains the
supplier ranking and plays no part in payment decisions.

## Tests

```bash
pip install -r backend/requirements-dev.txt
cd backend && python -m pytest -v
```

Every test uses its own temporary database. Test files are labelled by what they exercise:

- `test_review_regressions_mocked_paypal.py` reproduces the issues an
  independent code review found (race conditions, a timeout followed by a
  refusal, odd amounts, a mismatched capture) and checks they stay fixed.
- `test_workspaces_and_recipient.py` covers private demo workspaces (two
  visitors at once), stale-tab protection and the changed-recipient case.
- `test_simulated_checkout.py` covers the built-in simulated checkout, the
  automatic return links and serving the frontend from Flask.
- `*_mocked_paypal.py` replaces PayPal with an in-process fake. These tests cover:
  - a matching invoice
  - a mismatch, which makes zero payment-order calls
  - a missing total
  - a corrected invoice
  - an approved increase
  - a retry after cancel
  - a double click
  - timeouts
- `test_paypal_sandbox_live.py` calls the **real PayPal Sandbox**. It is opt-in:

  ```bash
  RUN_PAYPAL_SANDBOX_TESTS=1 python -m pytest -m sandbox_live -v
  ```

## Deploying (optional)

The `Dockerfile` builds the React app and serves it from Flask, so the site
and the API are one service on one address. PayPal return links follow that
address automatically.

On Render: **New → Web Service →** connect the repo **→ Runtime: Docker**.
Then set these environment variables:

- `SECRET_KEY`: any long random string. The app uses it to key the hash of
  visitors' network addresses for the demo rate limit (addresses are never
  stored); there are no Flask login sessions.
- `PAYPILOT_DEMO_MODE=true`
- `TRUSTED_PROXY_COUNT`: how many reverse proxies in front of the app append
  to `X-Forwarded-For` (default `0`, which ignores forwarding headers). Above
  zero, Werkzeug's ProxyFix takes the client address from only the entries
  those proxies appended; protocol, host, port and prefix headers stay
  untrusted. The value must match the real hosting chain. **Render's chain has
  not been confirmed**, so don't treat any value as secure until you've run
  the check below.
- Leave `GEMINI_API_KEY` unset. The analysis endpoint is switched off in demo
  mode anyway.
- Sandbox keys and `PAYMENT_MODE=paypal_sandbox`, only if judges should go
  through PayPal Sandbox. Without them, checkout is simulated.

**Public demo limits** (all adjustable by environment variable):

- Each workspace expires after `DEMO_WORKSPACE_TTL_HOURS` idle hours (default
  24). Expired workspaces and only their own records are deleted when new
  visitors arrive; an expired visitor just reloads and gets fresh cases.
- At most `DEMO_MAX_WORKSPACES` active workspaces (default 500), and at most
  `DEMO_WORKSPACES_PER_IP_PER_HOUR` new ones per network address (default 30).
- Requests are limited to 16 KB, 30 invoices per approval and 300 history
  entries per case. Creating requests, adding quotes and the analysis are
  switched off in demo mode.

**Checking the proxy count after deploying** (free tier; no logs, no
diagnostics, no addresses shown). It uses the rate limit itself:

1. Temporarily set `DEMO_WORKSPACES_PER_IP_PER_HOUR=3` and redeploy.
2. **Spoofing check:** from one computer, run this four times:
   `curl -s -o /dev/null -w "%{http_code}\n" -H "X-Forwarded-For: 192.0.2.$RANDOM" https://<your-app>/api/cases`.
   The fourth must print `429`. If all four print `200`, the count is too high
   (it trusts entries a visitor can forge). Lower it.
3. **Separation check:** open the demo in four private windows on a phone using
   mobile data; the fourth should say too many sessions. Then open it on a
   laptop on a different network: it must load. If the laptop is refused, every
   visitor is sharing the proxy's address and the count is too low.
4. Set `DEMO_WORKSPACES_PER_IP_PER_HOUR` back to `30` and redeploy.

SQLite on free hosting is reset when the service restarts, which is fine for
the demo: each visitor simply gets fresh cases. In demo mode, visitors only
ever see their own fictional cases, and **Reset my demo** only rebuilds those.

Keep the frontend and API on one service (as the Dockerfile does): the private
demo session uses a same-site cookie.

## What was built when

**Before SafeSpace Hacks: November 2026, for the PayPal AI Hackathon.**
This version had:

- procurement requests and supplier quotes
- rule-based supplier ranking with an optional Gemini report
- human approval with a budget check
- PayPal Sandbox order creation and capture, with order-ID and amount verification

The first commit in this repository is that version, exactly as it was.

**For SafeSpace Hacks: 9 December 2026.**
This round added:

- the invoice-versus-approval check and the server-side payment hold
- corrected invoices and explicitly approved revisions
- the decision history
- safe checkout retries
- the invoice review screen, which replaces the dashboard
- the demo cases and simulated checkout
- private demo workspaces per visitor and stale-tab protection
- the pay-to (recipient) check, which fails closed when no approved recipient
  was recorded
- public demo limits (workspace expiry, creation and size limits)
- one-service deployment
- tests that use an isolated database (the old test erased the development database)
- analysis that works without Gemini (the old analysis route never enabled approval)

The later commits contain these changes.

## Credits

- Flask, Flask-SQLAlchemy, Flask-CORS, SQLAlchemy
- React, Vite
- Public Sans typeface (Google Fonts)
- PayPal REST API (Sandbox)
- Google Gemini (optional, not used in the demo)
- Development and testing only, not runtime dependencies: pytest
  (`backend/requirements-dev.txt`), oxlint, and Playwright with axe-core for
  browser and accessibility checks.
- AI assistance:
  - Claude (Anthropic) audited the November code and wrote and tested the
    SafeSpace changes.
  - ChatGPT (OpenAI) co-led product and design decisions and built a
    prototype whose per-visitor isolation and layout ideas were adopted.
  - Gemini Pro (Google) gave an independent design consultation that shaped
    the final visual direction.
  - Claude Code CLI ran an independent technical audit; its findings were
    fixed and covered by tests. Antigravity is independently reviewing the
    browser experience.

All names, quotes and invoices in the demo are fictional.
