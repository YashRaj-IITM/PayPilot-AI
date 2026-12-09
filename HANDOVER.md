# PayPilot: handover for independent verification

Design frozen on 9 December 2026; audit remediation applied the same day. Reviewers verify; they do not change code.
Setup, environment variables, deployment and credits are in `README.md`.

## Architecture

- **Backend:** Flask + SQLAlchemy (SQLite), in `backend/`.
  - `app/services/invoice_check.py` compares an invoice with the latest approval: total, currency, quote reference, pay-to. It is deterministic; there is no AI in this path.
  - `app/services/payment_workflow.py` handles approvals, invoices, revisions, the checkout gate and case views.
  - `app/routes/payments.py` handles checkout: a server-side hold, compare-and-set state changes and stable PayPal request IDs.
  - `app/services/workspace.py` gives each visitor a private demo workspace (an HttpOnly cookie; only its hash is stored).
  - `app/services/simulated_checkout.py` is the in-app stand-in for PayPal (`PAYMENT_MODE=simulated`); `paypal_service.py` handles real Sandbox.
- **Frontend:** React + Vite in `frontend/`. In production Flask serves the build (one service, one origin). In development Vite proxies `/api`.
- **Deployment:** `Dockerfile` (one service, gunicorn with one worker).

## Completed features

- Four fictional demo cases per visitor: amount changed, recipient changed, matching invoice, total missing.
- A server-side hold: a held invoice makes zero order-creation calls.
- Ways to resolve a hold:
  - a corrected invoice
  - an approved new amount: total only, within budget, exact amount typed, self-reported name and reason, original approval kept
  - a changed recipient cannot be approved past
- Recipient check that fails closed: a quote needs a pay-to email to be approved, and an approval without a recorded recipient holds every invoice.
- Stale-tab protection (a case version is required for invoice edits and revisions), a decision history, safe retries, and one completion event per capture even under concurrent returns.
- Public demo limits: workspace expiry and cleanup, a global cap and a per-address creation limit (client address via ProxyFix and a validated `TRUSTED_PROXY_COUNT`, default 0; forwarding headers are never parsed directly), 16 KB requests, per-case limits, legacy creation endpoints off in demo mode.
- Simulated checkout; responsive layout; light, dark and system themes.

## Tests

`pip install -r backend/requirements-dev.txt`, then `cd backend && python -m pytest -v`: 99 pass, 2 skipped (the real-Sandbox tests, which are opt-in). Every test uses its own temporary database. `test_audit_remediation.py` covers the Claude Code CLI audit findings.

## Known limitations

- There is no login, so approver names are self-reported.
- PayPilot checks the pay-to account but does not make PayPal pay that account. Sandbox money goes to PayPilot's merchant account.
- A matching invoice can still come from a dishonest vendor.
- USD only; SQLite.

## Not verified

- The correct `TRUSTED_PROXY_COUNT` for Render. Local tests simulate proxies only; run the check in README.md after deploying.
- Real PayPal Sandbox checkout, and whether PayPal returns the same order for a repeated request ID (run `tests/test_paypal_sandbox_live.py` with keys).
- The Docker image build; no Docker daemon was available.
- The Gemini explanation, which is optional and off the payment path.
- Rendering if Google Fonts cannot load.

## History

The first git commit is the November version, originally built for the PayPal AI Hackathon. Later commits are the SafeSpace work, dated 9 and 10 December. RC3 and the RC4 brand and safety integration are frontend-only; the backend is unchanged from RC2. `SafeSpace-changes.patch` contains only those commits.
