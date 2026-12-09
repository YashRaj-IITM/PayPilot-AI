import { useCallback, useEffect, useState } from 'react'
import {
  CheckCircle2, CircleAlert, CircleHelp, CreditCard, FileText, History,
  Loader2, Lock, RotateCcw, ShieldCheck, TriangleAlert, X
} from 'lucide-react'
import { api, money, storage } from './api'

const CASE_KEY = 'paypilot.case'
const EMPTY_INVOICE = { invoice_number: '', quote_reference: '', currency: 'USD', amount: '', payee: '' }
const GATEWAY = {
  simulated: {
    pill: 'Simulated checkout · no PayPal account needed',
    sentence: 'Simulated vendor payment: a built-in stand-in for PayPal, so no account or money is involved.',
  },
  paypal_sandbox: {
    pill: 'PayPal Sandbox',
    sentence: "Simulated vendor payment through PayPal Sandbox: test money goes to PayPilot's Sandbox account, not the vendor.",
  },
}
// Handled once per page load and shared by every effect run, so React's
// development double-mount cannot capture twice or lose the result message.
let paypalReturn = null

function handlePaypalReturn() {
  if (paypalReturn) return paypalReturn
  const params = new URLSearchParams(window.location.search)
  const path = window.location.pathname
  const token = params.get('token')
  const transactionId = params.get('transaction_id')

  if (path.endsWith('/payment/success') && token && transactionId) {
    paypalReturn = api(`/payments/${transactionId}/capture`, {
      method: 'POST', body: { order_id: token }
    }).then(
      result => ({ notice: `${result.message} Simulated vendor payment: no real money moved.` }),
      err => ({ error: `Back from PayPal, but the payment needs attention: ${err.message}` })
    ).finally(() => window.history.replaceState({}, '', '/'))
  } else if (path.endsWith('/payment/cancel')) {
    window.history.replaceState({}, '', '/')
    paypalReturn = Promise.resolve({
      notice: 'You cancelled the payment, so no money moved. Pay again whenever you are ready: PayPilot reuses the same order rather than creating a second one.'
    })
  } else {
    paypalReturn = Promise.resolve(null)
  }
  return paypalReturn
}

const caseLabel = title => {
  const match = /\(([^)]+)\)\s*$/.exec(title || '')
  const label = match ? match[1] : title
  return label ? label.charAt(0).toUpperCase() + label.slice(1) : 'Case'
}

const caseChip = item => {
  if (item.transaction_status === 'COMPLETED') return ['Paid', 'paid']
  if (item.transaction_status === 'NEEDS_REVIEW') return ['Needs review', 'hold']
  if (item.transaction_status === 'ORDER_CREATED' || item.transaction_status === 'ORDER_PENDING')
    return ['Payment started', 'started']
  if (item.unreviewed) return ['New invoice', 'waiting']
  if (item.check_status === 'HOLD') return ['On hold', 'hold']
  if (item.check_status === 'MATCH') return ['Ready to pay', 'ready']
  return ['Awaiting invoice', 'waiting']
}

const initialCaseId = () => {
  const fromUrl = Number(new URLSearchParams(window.location.search).get('case'))
  if (fromUrl) return fromUrl
  const saved = Number(storage.get(CASE_KEY))
  return saved || null
}

function FieldResult({ field, currency }) {
  if (field.status === 'match') {
    return <span className="result match"><CheckCircle2 size={15} aria-hidden /> Matches</span>
  }
  if (field.status === 'missing') {
    return <span className="result missing"><CircleHelp size={15} aria-hidden /> Missing</span>
  }
  if (field.field === 'amount' && field.difference) {
    const diff = Number(field.difference)
    return (
      <span className="result different">
        <CircleAlert size={15} aria-hidden />
        {diff > 0 ? '+' : '−'}{money(Math.abs(diff), currency)} {diff > 0 ? 'more' : 'less'}
      </span>
    )
  }
  return <span className="result different"><CircleAlert size={15} aria-hidden /> Different</span>
}

const shown = (field, value, currency) => {
  if (value === null || value === undefined) return <em className="absent">not stated</em>
  return field.field === 'amount' ? money(value, currency) : value
}

export default function App() {
  const [cases, setCases] = useState([])
  const [demoMode, setDemoMode] = useState(false)
  const [paymentMode, setPaymentMode] = useState('simulated')
  const [selectedId, setSelectedId] = useState(initialCaseId)
  const [view, setView] = useState(null)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [invoiceForm, setInvoiceForm] = useState(EMPTY_INVOICE)
  const [revealed, setRevealed] = useState({})
  const [revisionForm, setRevisionForm] = useState({ amount: '', approved_by: '', reason: '' })

  const load = useCallback(async (id) => {
    const list = await api('/cases')
    setCases(list.cases)
    setDemoMode(list.demo_mode)
    if (list.payment_mode) setPaymentMode(list.payment_mode)
    const target = list.cases.some(c => c.id === id) ? id : list.cases[0]?.id
    if (!target) { setView(null); return }
    if (target !== id) setSelectedId(target)
    const review = await api(`/procurements/${target}/review`)
    setView(review)
    storage.set(CASE_KEY, String(target))
    const url = new URL(window.location.href)
    url.searchParams.set('case', target)
    window.history.replaceState({}, '', `${url.pathname}?${url.searchParams}`)
  }, [])

  useEffect(() => {
    let active = true
    async function start() {
      setBusy('load')
      try {
        const outcome = await handlePaypalReturn()
        if (!active) return
        if (outcome?.notice) setNotice(outcome.notice)
        if (outcome?.error) setError(outcome.error)
        await load(selectedId)
      } catch (err) {
        if (active) setError(err.message)
      } finally {
        if (active) setBusy('')
      }
    }
    start()
    return () => { active = false }
    // Runs once on page load; later loads are triggered by user actions.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  async function run(label, action, success, nextCaseId) {
    setBusy(label)
    setError('')
    setNotice('')
    try {
      const result = await action()
      if (success) setNotice(typeof success === 'function' ? success(result) : success)
      const target = typeof nextCaseId === 'function' ? nextCaseId(result) : selectedId
      if (target !== selectedId) setSelectedId(target)
      await load(target)
      return result
    } catch (err) {
      setError(err.message)
      await load(selectedId).catch(() => {})
      return null
    } finally {
      setBusy('')
    }
  }

  function chooseCase(id) {
    setSelectedId(id)
    setError('')
    setNotice('')
    setBusy('load')
    load(id).catch(err => setError(err.message)).finally(() => setBusy(''))
  }

  const tx = view?.transaction
  const check = view?.check
  const currency = view?.procurement?.currency || 'USD'
  const approvals = view?.approvals || []
  const original = approvals.find(a => a.kind === 'ORIGINAL')
  const current = approvals[approvals.length - 1]
  const invoice = view?.latest_invoice
  const paid = tx?.status === 'COMPLETED'
  const canResolve = tx?.status === 'APPROVED' && check?.status !== 'MATCH'
  const quote = view?.approved_quote
  const gateway = GATEWAY[paymentMode] || GATEWAY.simulated
  const version = view?.version
  const caseId = view?.procurement?.id

  // On the changed-recipient case, show the invoice as the treasurer would see
  // it first. "Try simulated payment" really calls checkout; the server holds it.
  const recipientOnly = check?.problem_fields?.length === 1 && check.problem_fields[0] === 'payee'
  const attempted = (view?.events || []).some(e => e.event_type === 'CHECKOUT_HELD')
  const intro = recipientOnly && !attempted && !revealed[caseId] && tx?.status === 'APPROVED'

  function submitInvoice(event) {
    event.preventDefault()
    run('invoice', () => api(`/payments/${tx.id}/invoices`, {
      method: 'POST',
      body: { ...invoiceForm, entered_by: 'Treasurer (from vendor email)', expected_version: version }
    }), result => result.check.status === 'MATCH'
      ? 'Invoice checked: it matches your approval. Checkout is available.'
      : 'Invoice checked: it does not match your approval, so checkout stays on hold.'
    ).then(result => {
      if (result) setInvoiceForm(EMPTY_INVOICE)
    })
  }

  function submitRevision(event) {
    event.preventDefault()
    run('revision', () => api(`/payments/${tx.id}/revisions`, {
      method: 'POST', body: { ...revisionForm, invoice_id: invoice.id, expected_version: version }
    }), result => `New amount ${money(result.approval.amount, currency)} approved by ${result.approval.approved_by} (self-reported name). The original approval stays on record.`
    ).then(result => {
      if (result) setRevisionForm({ amount: '', approved_by: '', reason: '' })
    })
  }

  async function pay() {
    setBusy('pay')
    setError('')
    setNotice('')
    try {
      const result = await api(`/procurements/${caseId}/payment/create`, {
        method: 'POST', body: { transaction_id: tx.id, expected_version: version }
      })
      if (result.approval_url) {
        storage.set(CASE_KEY, String(caseId))
        window.location.href = result.approval_url
        return
      }
    } catch (err) {
      if (err.data?.next === 'capture') {
        // Approved on PayPal but the return never reached us: finish it now.
        try {
          const captured = await api(`/payments/${tx.id}/capture`, {
            method: 'POST', body: { order_id: err.data.paypal_order_id }
          })
          setNotice(`${captured.message} Simulated vendor payment: no real money moved.`)
        } catch (captureErr) {
          setError(captureErr.message)
        }
      } else if (err.data?.hold) {
        setError(`Payment held by PayPilot. No payment order was created. ${err.data.reasons.join(' ')}`)
      } else {
        setError(err.message)
      }
    }
    await load(selectedId).catch(err => setError(err.message))
    setBusy('')
  }

  function resetDemo() {
    setRevealed({})
    run('reset', () => api('/demo/reset', { method: 'POST' }),
      'Your demo cases were reset. Other visitors are not affected.', result => result.case_ids[0])
  }

  const decision = paid
    ? { tone: 'ok', title: `Simulated payment complete · ${money(tx.amount, currency)}`, icon: CheckCircle2 }
    : view?.checkout?.allowed
      ? { tone: 'ok', title: 'Ready for checkout', icon: CheckCircle2 }
      : { tone: 'hold', title: 'Payment on hold', icon: Lock }

  return (
    <div className="page">
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark"><ShieldCheck size={20} aria-hidden /></span>
          <span>PayPilot<small>Check the invoice before you pay</small></span>
        </div>
        <div className="top-actions">
          <span className="pill">Demo · fictional data · {gateway.pill}</span>
          {demoMode && (
            <button className="button ghost" onClick={resetDemo} disabled={!!busy}>
              <RotateCcw size={15} aria-hidden /> Reset my demo
            </button>
          )}
        </div>
      </header>

      <main className="content">
        <p className="promise">
          Before you pay, see exactly what changed since you approved the purchase.
        </p>

        {cases.length > 0 && (
          <nav className="case-tabs" aria-label="Try a case">
            <span className="tabs-label">Try a case</span>
            {cases.map(item => {
              const [chip, tone] = caseChip(item)
              return (
                <button key={item.id}
                  className={`case-tab ${item.id === caseId ? 'active' : ''}`}
                  aria-current={item.id === caseId ? 'true' : undefined}
                  onClick={() => chooseCase(item.id)} disabled={!!busy}>
                  <span>{caseLabel(item.title)}</span>
                  <span className={`chip ${tone}`}>{chip}</span>
                </button>
              )
            })}
          </nav>
        )}

        <div aria-live="polite">
          {error && <div className="alert error"><TriangleAlert size={17} aria-hidden /><span>{error}</span>
            <button aria-label="Dismiss" onClick={() => setError('')}><X size={15} /></button></div>}
          {notice && <div className="alert success"><CheckCircle2 size={17} aria-hidden /><span>{notice}</span>
            <button aria-label="Dismiss" onClick={() => setNotice('')}><X size={15} /></button></div>}
        </div>

        {!view && busy && <div className="empty"><Loader2 className="spin" /> Loading…</div>}
        {!view && !busy && <div className="empty">No purchases yet. Start the backend with PAYPILOT_DEMO_MODE=true to load the demo cases.</div>}

        {view && intro && (
          <div className="layout">
            <section className="main-col">
              <div className="card intro">
                <p className="eyebrow">{view.procurement.title}</p>
                <h1>Would you pay this invoice?</h1>
                <p className="muted">The printer emailed this invoice for the posters you approved.</p>
                <dl className="invoice-sheet">
                  <div><dt>From</dt><dd>{quote?.supplier_name}</dd></div>
                  <div><dt>Invoice</dt><dd>{invoice?.invoice_number}</dd></div>
                  <div><dt>For quote</dt><dd>{invoice?.quote_reference}</dd></div>
                  <div><dt>Pay to</dt><dd>{invoice?.payee}</dd></div>
                  <div className="sheet-total"><dt>Total due</dt><dd>{money(invoice?.amount, invoice?.currency || currency)}</dd></div>
                </dl>
                <div className="intro-actions">
                  <button className="button primary" onClick={pay} disabled={!!busy}>
                    {busy === 'pay' ? <Loader2 className="spin" size={16} /> : <CreditCard size={16} aria-hidden />}
                    Try simulated payment · {money(invoice?.amount, currency)}
                  </button>
                  <button className="button ghost" onClick={() => setRevealed({ ...revealed, [caseId]: true })}>
                    Show comparison
                  </button>
                </div>
                <p className="hint">Trying the payment is safe: PayPilot checks the invoice on the server first.</p>
              </div>
            </section>
          </div>
        )}

        {view && !intro && (
          <div className="layout">
            <section className="main-col">
              <div className="card">
                <div className="card-head">
                  <div>
                    <p className="eyebrow">{view.procurement.title}</p>
                    <h1>Would you pay this invoice?</h1>
                  </div>
                  {invoice && <span className="invoice-tag"><FileText size={15} aria-hidden /> {invoice.invoice_number || `Invoice #${invoice.id}`}</span>}
                </div>

                {!check && <p className="muted">No invoice has been received for this approval yet. Checkout stays on hold.</p>}

                {check && (
                  <>
                    <div className={`verdict ${paid || check.status === 'MATCH' ? 'ok' : 'hold'}`} role="status">
                      {paid || check.status === 'MATCH'
                        ? <CheckCircle2 size={22} aria-hidden />
                        : <Lock size={22} aria-hidden />}
                      <div>
                        <strong>{paid ? `Simulated payment complete · ${money(tx.amount, currency)}` : check.headline}</strong>
                        {!paid && check.next_action && <p>{check.next_action}</p>}
                        {paid && <p>The amount confirmed at checkout matched your approval. No real money moved.</p>}
                      </div>
                    </div>

                    <table className="compare">
                      <caption className="sr-only">Approved quote compared with the invoice</caption>
                      <thead>
                        <tr><th scope="col">Field</th><th scope="col">You approved</th><th scope="col">Invoice says</th><th scope="col">Result</th></tr>
                      </thead>
                      <tbody>
                        {check.fields.map(field => (
                          <tr key={field.field} className={field.status !== 'match' ? 'flagged' : ''}>
                            <th scope="row">{field.label}</th>
                            <td>{shown(field, field.approved, currency)}</td>
                            <td>{shown(field, field.invoiced, currency)}</td>
                            <td><FieldResult field={field} currency={currency} /></td>
                          </tr>
                        ))}
                      </tbody>
                    </table>

                    {!paid && check.fields.filter(f => f.status !== 'match').map(field => (
                      <p className="explain" key={field.field}><CircleAlert size={15} aria-hidden /> {field.explanation}</p>
                    ))}

                    {!paid && check.budget_check?.note && (
                      <p className="budget-note">
                        <strong>Budget {money(check.budget_check.budget, currency)}.</strong> {check.budget_check.note}
                      </p>
                    )}
                  </>
                )}
              </div>

              {canResolve && (
                <div className={`resolve ${check?.revision_allowed ? 'two' : ''}`}>
                  <form className="card" onSubmit={submitInvoice}>
                    <h2>{check ? 'The vendor sent a corrected invoice' : "Enter the vendor's invoice"}</h2>
                    <p className="muted">Enter it exactly as written. PayPilot checks it against your approval again.</p>
                    <div className="grid2">
                      <label>Invoice number
                        <input value={invoiceForm.invoice_number} placeholder="e.g. INV-3302-B"
                          onChange={e => setInvoiceForm({ ...invoiceForm, invoice_number: e.target.value })} />
                      </label>
                      <label>Quote reference
                        <input value={invoiceForm.quote_reference} placeholder={current?.quote_reference ? `e.g. ${current.quote_reference}` : ''}
                          onChange={e => setInvoiceForm({ ...invoiceForm, quote_reference: e.target.value })} />
                      </label>
                      <label>Currency
                        <select value={invoiceForm.currency}
                          onChange={e => setInvoiceForm({ ...invoiceForm, currency: e.target.value })}>
                          <option value="USD">USD</option>
                          <option value="EUR">EUR</option>
                          <option value="GBP">GBP</option>
                          <option value="INR">INR</option>
                          <option value="">Not stated</option>
                        </select>
                      </label>
                      <label>Total
                        <input inputMode="decimal" value={invoiceForm.amount} placeholder="e.g. 480.00"
                          onChange={e => setInvoiceForm({ ...invoiceForm, amount: e.target.value })} />
                      </label>
                      {current?.payee && (
                        <label className="span2">Pay to
                          <input value={invoiceForm.payee} placeholder={`e.g. ${current.payee}`}
                            onChange={e => setInvoiceForm({ ...invoiceForm, payee: e.target.value })} />
                        </label>
                      )}
                    </div>
                    <p className="hint">Leave a field empty if the invoice doesn't state it.</p>
                    <button className="button secondary" disabled={!!busy}>
                      {busy === 'invoice' ? <Loader2 className="spin" size={15} /> : <FileText size={15} aria-hidden />}
                      Check invoice
                    </button>
                  </form>

                  {check?.revision_allowed && (
                    <form className="card" onSubmit={submitRevision}>
                      <h2>The new amount is legitimate</h2>
                      <p className="muted">
                        Only do this after confirming the change with the vendor. Your original
                        {original && <> {money(original.amount, currency)} approval by {original.approved_by}</>} stays on record.
                        Names are self-reported: this demo has no login.
                      </p>
                      <label>Type the new total exactly
                        <input required inputMode="decimal" value={revisionForm.amount}
                          onChange={e => setRevisionForm({ ...revisionForm, amount: e.target.value })} />
                      </label>
                      <label>Your name (self-reported)
                        <input required minLength={2} value={revisionForm.approved_by}
                          onChange={e => setRevisionForm({ ...revisionForm, approved_by: e.target.value })} />
                      </label>
                      <label>Why is the change legitimate?
                        <textarea required minLength={10} rows={2} value={revisionForm.reason}
                          placeholder="e.g. Confirmed by phone: we added lamination"
                          onChange={e => setRevisionForm({ ...revisionForm, reason: e.target.value })} />
                      </label>
                      <button className="button warn" disabled={!!busy}>
                        Approve the new amount
                      </button>
                    </form>
                  )}
                </div>
              )}
            </section>

            <aside className="side-col">
              {tx && (
                <div className={`card decision ${decision.tone}`}>
                  <p className="eyebrow">Checkout decision</p>
                  <h2><decision.icon size={18} aria-hidden /> {decision.title}</h2>
                  {!paid && !view.checkout.allowed && (
                    <ul className="reasons">
                      {view.checkout.reasons.map(reason => <li key={reason}>{reason}</li>)}
                    </ul>
                  )}
                  {paid ? (
                    <p className="paid-note"><CheckCircle2 size={16} aria-hidden /> Capture {tx.paypal_capture_id}</p>
                  ) : (
                    <button className="button primary" onClick={pay} disabled={!!busy || !view.checkout.allowed}>
                      {busy === 'pay' ? <Loader2 className="spin" size={16} /> : <CreditCard size={16} aria-hidden />}
                      {view.checkout.allowed
                        ? `${tx.status === 'ORDER_CREATED' ? 'Continue' : 'Pay vendor'} ${money(tx.amount, currency)}`
                        : 'Checkout on hold'}
                    </button>
                  )}
                  <p className="muted small">
                    {gateway.sentence} Payment orders created: <strong data-testid="orders-created">{view.checkout.orders_created}</strong>
                  </p>
                </div>
              )}

              {quote && (
                <div className="card">
                  <h2>What you approved</h2>
                  <dl className="facts">
                    <div><dt>Vendor</dt><dd>{quote.supplier_name}</dd></div>
                    <div><dt>Item</dt><dd>{quote.item_description}</dd></div>
                    <div><dt>Quote</dt><dd>{current?.quote_reference}</dd></div>
                    {current?.payee && <div><dt>Pay to</dt><dd>{current.payee}</dd></div>}
                    <div><dt>Budget</dt><dd>{money(view.procurement.budget_amount, currency)}</dd></div>
                  </dl>
                  <ol className="approvals">
                    {approvals.map(a => (
                      <li key={a.id} className={a.kind.toLowerCase()}>
                        <strong>{a.kind === 'ORIGINAL' ? 'Original approval' : 'Approved change'}: {money(a.amount, a.currency)}</strong>
                        <span>{a.approved_by} (self-reported){a.previous_amount ? ` · was ${money(a.previous_amount, a.currency)}` : ''}</span>
                        {a.reason && <span className="muted">“{a.reason}”</span>}
                      </li>
                    ))}
                  </ol>
                </div>
              )}

              <div className="card">
                <h2><History size={17} aria-hidden /> Decision history</h2>
                <ol className="timeline">
                  {[...view.events].reverse().map(event => (
                    <li key={event.id} className={`ev-${event.event_type.toLowerCase()}`}>
                      <time dateTime={event.created_at}>
                        {new Date(event.created_at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}
                      </time>
                      <p>{event.message}</p>
                    </li>
                  ))}
                </ol>
              </div>
            </aside>
          </div>
        )}

        <footer className="limits">
          <strong>What PayPilot can't do.</strong> It compares an invoice with what you approved;
          it cannot tell whether a vendor is honest, and a matching invoice can still be fraudulent.
          There is no login, so approver names are self-reported, not verified. Payments are simulated:
          {paymentMode === 'paypal_sandbox'
            ? " PayPal Sandbox sends them to PayPilot's test merchant account, not to the vendor."
            : ' this demo uses a built-in stand-in for PayPal, so no account or money is involved.'}
          {' '}Each visitor gets a private copy of the fictional demo cases.
        </footer>
      </main>
    </div>
  )
}
