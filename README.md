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

With demo mode on, the app opens on three fictional cases:

| Case | What you see |
|---|---|
| Amount changed | $540 invoice for a $480 approval: held, with the $60 difference highlighted. Fix it with a corrected invoice or by approving the new amount. |
| Matching invoice | Checkout is available. |
| Total missing | Held until the vendor sends an invoice that states its total. |

**Reset demo** restores all three cases.

**Checkout modes.** With no PayPal keys, the app uses **simulated checkout**: a
clearly labelled stand-in for PayPal's approval page, so anyone can finish the
whole flow without a PayPal account. It goes through the same hold, approval
and retry code as PayPal. With Sandbox keys set, checkout goes to **PayPal
Sandbox** instead. Set `PAYMENT_MODE` to choose explicitly.

## What it checks, and what it can't

PayPilot checks three fields exactly, with no AI and no scoring:

- the **total**
- the **currency**
- the **quote reference**

Any difference or missing field holds checkout. There are two ways to resolve a hold:

- **Corrected invoice:** enter the vendor's new invoice. It is checked again from scratch.
- **Approve the new amount:** this only works when the total is the only difference, and the new total is within budget. You type the new total exactly, plus your name and a reason. The original approval stays on record next to the change.

Checkout is also safe to retry. A double click, a timeout, or cancelling on PayPal and paying again never creates a second payment order:

- Each checkout attempt has one PayPal request ID, saved before PayPal is called.
- An existing order is looked up and reused.
- If PayPal's answer is unknown, checkout stays pending instead of starting over.

**Limitations**

- A matching invoice can still come from a dishonest vendor. PayPilot catches discrepancies; it does not detect fraud.
- There is no login, so approver names are typed, not verified.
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
cd backend && python -m pytest -v
```

Every test uses its own temporary database. Test files are labelled by what they exercise:

- `test_review_regressions_mocked_paypal.py` reproduces the issues an
  independent code review found (race conditions, a timeout followed by a
  refusal, odd amounts, a mismatched capture) and checks they stay fixed.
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

- `SECRET_KEY`: any long random string
- `PAYPILOT_DEMO_MODE=true`
- Sandbox keys and `PAYMENT_MODE=paypal_sandbox`, only if judges should go
  through PayPal Sandbox. Without them, checkout is simulated.

SQLite on free hosting is reset when the service restarts, which is fine for
the demo. Only enable `PAYPILOT_DEMO_MODE` where the database holds demo data,
because **Reset demo** erases it.

If the frontend and API are hosted separately, build the frontend with
`VITE_API_URL=https://<api>/api` and set `FRONTEND_ORIGINS=https://<site>`.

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
- one-service deployment
- tests that use an isolated database (the old test erased the development database)
- analysis that works without Gemini (the old analysis route never enabled approval)

The later commits contain these changes.

## Credits

- Flask, Flask-SQLAlchemy, Flask-CORS, SQLAlchemy
- React, Vite, lucide-react
- PayPal REST API (Sandbox)
- Google Gemini (optional)
- pytest and Playwright (testing)
- AI assistance: Claude (Anthropic) helped audit the November code and design,
  write and test the SafeSpace changes.

All names, quotes and invoices in the demo are fictional.
