import { useCallback, useEffect, useState } from 'react'
import { api, money, storage } from './api'

const CASE_KEY = 'paypilot.case'
const EMPTY_INVOICE = { invoice_number: '', quote_reference: '', currency: 'USD', amount: '', payee: '' }
const GATEWAY = {
  simulated: {
    label: 'Simulated checkout, no PayPal account needed',
    sentence: 'Payment is simulated by a stand-in for PayPal. No account or money is involved.',
  },
  paypal_sandbox: {
    label: 'PayPal Sandbox checkout',
    sentence: "Payment runs in PayPal Sandbox. Test money goes to PayPilot's Sandbox account, not the vendor.",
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

const caseStatus = item => {
  if (item.transaction_status === 'COMPLETED') return ['Paid', 'ok']
  if (item.transaction_status === 'NEEDS_REVIEW') return ['Needs review', 'hold']
  if (item.transaction_status === 'ORDER_CREATED' || item.transaction_status === 'ORDER_PENDING')
    return ['Payment started', 'neutral']
  if (item.unreviewed) return ['New invoice', 'neutral']
  if (item.check_status === 'HOLD') return ['On hold', 'hold']
  if (item.check_status === 'MATCH') return ['Ready to pay', 'ok']
  return ['Awaiting invoice', 'neutral']
}

const initialCaseId = () => {
  const fromUrl = Number(new URLSearchParams(window.location.search).get('case'))
  if (fromUrl) return fromUrl
  const saved = Number(storage.get(CASE_KEY))
  return saved || null
}

function FieldResult({ field, currency }) {
  if (field.status === 'match') return <span className="result match">Matches</span>
  if (field.status === 'missing') return <span className="result missing">Missing</span>
  if (field.field === 'amount' && field.difference) {
    const diff = Number(field.difference)
    return (
      <span className="result different">
        {money(Math.abs(diff), currency)} {diff > 0 ? 'more' : 'less'}
      </span>
    )
  }
  return <span className="result different">Different</span>
}

const shown = (field, value, currency) => {
  if (value === null || value === undefined) return <em className="absent">Not stated</em>
  if (field.field === 'amount') return money(value, currency)
  if (field.field === 'payee' && value.includes('@')) {
    // Let long addresses wrap after the @ instead of mid-word.
    const [local, domain] = value.split('@')
    return <>{local}@<wbr />{domain}</>
  }
  return value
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
        setNotice('PayPilot held this payment before it started. No payment order was created. The comparison below shows why.')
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

  const decision = paid ? 'paid' : view?.checkout?.allowed ? 'ready' : 'hold'

  const decisionTitle = {
    paid: `Simulated payment of ${money(tx?.amount, currency)} complete`,
    ready: 'Ready to pay',
    hold: 'Payment on hold',
  }[decision]

  return (
    <div className="page">
      <header className="masthead">
        <div className="wordmark">PayPilot</div>
        <p className="tagline">See what changed since you approved, before you pay.</p>
        <div className="masthead-meta">
          <span>Demo with fictional data. {gateway.label}.</span>
          {demoMode && (
            <button className="link-button" onClick={resetDemo} disabled={!!busy}>Reset my demo</button>
          )}
        </div>
      </header>

      {cases.length > 0 && (
        <nav className="cases" aria-label="Try a case">
          {cases.map(item => {
            const [status, tone] = caseStatus(item)
            const active = item.id === caseId
            return (
              <button key={item.id} className={`case-tab ${active ? 'active' : ''}`}
                aria-current={active ? 'true' : undefined}
                onClick={() => chooseCase(item.id)} disabled={!!busy}>
                <span className="case-name">{caseLabel(item.title)}</span>
                <span className={`case-status ${tone}`}>{status}</span>
              </button>
            )
          })}
        </nav>
      )}

      <main className="content">
        <div aria-live="polite">
          {error && <p className="alert error"><span>{error}</span>
            <button className="link-button" onClick={() => setError('')}>Dismiss</button></p>}
          {notice && <p className="alert success"><span>{notice}</span>
            <button className="link-button" onClick={() => setNotice('')}>Dismiss</button></p>}
        </div>

        {!view && busy && <p className="empty">Loading your demo…</p>}
        {!view && !busy && <p className="empty">No purchases yet. Start the backend with PAYPILOT_DEMO_MODE=true to load the demo cases.</p>}

        {view && intro && (
          <section className="intro">
            <h1>Would you pay this invoice?</h1>
            <p className="lede">The printer emailed this invoice for the posters your club approved.</p>
            <dl className="invoice-sheet">
              <div><dt>From</dt><dd>{quote?.supplier_name}</dd></div>
              <div><dt>Invoice</dt><dd>{invoice?.invoice_number}</dd></div>
              <div><dt>For quote</dt><dd>{invoice?.quote_reference}</dd></div>
              <div><dt>Pay to</dt><dd>{invoice?.payee}</dd></div>
              <div className="sheet-total"><dt>Total due</dt><dd>{money(invoice?.amount, invoice?.currency || currency)}</dd></div>
            </dl>
            <div className="actions">
              <button className="button primary" onClick={pay} disabled={!!busy}>
                Try simulated payment of {money(invoice?.amount, currency)}
              </button>
              <button className="button quiet" onClick={() => setRevealed({ ...revealed, [caseId]: true })}>
                Show comparison
              </button>
            </div>
            <p className="note">Trying it is safe. PayPilot checks the invoice on the server before any payment starts.</p>
          </section>
        )}

        {view && !intro && (
          <div className="layout">
            <section className="main-col">
              <h1>Would you pay this invoice?</h1>
              <p className="lede">{quote?.supplier_name} sent invoice {invoice?.invoice_number || 'for this purchase'}. Here it is next to what you approved.</p>

              {!check && <p className="verdict hold">No invoice has arrived for this approval yet, so payment stays on hold.</p>}

              {check && (
                <>
                  <div className={`verdict ${paid || check.status === 'MATCH' ? 'ok' : 'hold'}`} role="status">
                    <p className="verdict-line">
                      {paid ? `Paid. The amount confirmed at checkout matched your approval.` : check.headline}
                    </p>
                    {!paid && check.next_action && <p className="verdict-next">{check.next_action}</p>}
                  </div>

                  <table className="compare">
                    <caption className="sr-only">Approved quote compared with the invoice</caption>
                    <thead>
                      <tr><th scope="col"><span className="sr-only">Field</span></th><th scope="col">You approved</th><th scope="col">Invoice says</th><th scope="col"><span className="sr-only">Result</span></th></tr>
                    </thead>
                    <tbody>
                      {check.fields.map(field => (
                        <tr key={field.field} className={field.status !== 'match' ? 'flagged' : ''}>
                          <th scope="row">{field.label}</th>
                          <td>{shown(field, field.approved, currency)}</td>
                          <td className="invoiced">{shown(field, field.invoiced, currency)}</td>
                          <td><FieldResult field={field} currency={currency} /></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>

                  {!paid && (
                    <ul className="explanations">
                      {check.fields.filter(f => f.status !== 'match').map(field => (
                        <li key={field.field}>{field.explanation}</li>
                      ))}
                      {check.budget_check?.note && <li>{check.budget_check.note}</li>}
                    </ul>
                  )}
                </>
              )}

              {tx && (
                <section className={`decision ${decision}`} aria-labelledby="decision-title">
                  <h2 id="decision-title">{decisionTitle}</h2>
                  {decision === 'hold' && view.checkout.reasons.filter(r => r !== check?.headline).length > 0 && (
                    <p className="decision-reason">{view.checkout.reasons.filter(r => r !== check?.headline).join(' ')}</p>
                  )}
                  {decision === 'hold' && check?.status === 'HOLD' && (
                    <p className="decision-reason">Resolve the difference above to continue.</p>
                  )}
                  {paid ? (
                    <p className="decision-reason">Capture {tx.paypal_capture_id}. No real money moved.</p>
                  ) : (
                    <button className="button primary" onClick={pay} disabled={!!busy || !view.checkout.allowed}>
                      {busy === 'pay' ? 'Starting payment…'
                        : view.checkout.allowed
                          ? `${tx.status === 'ORDER_CREATED' ? 'Continue paying' : 'Pay vendor'} ${money(tx.amount, currency)}`
                          : 'Pay vendor'}
                    </button>
                  )}
                  <p className="note">
                    {gateway.sentence} Payment orders created for this purchase: <strong data-testid="orders-created">{view.checkout.orders_created}</strong>.
                  </p>
                </section>
              )}

              {canResolve && (
                <section className="resolve">
                  <form onSubmit={submitInvoice}>
                    <h2>{check ? 'The vendor sent a corrected invoice' : "Enter the vendor's invoice"}</h2>
                    <p className="note">Type it exactly as written. PayPilot checks it against your approval again. Leave a field empty if the invoice doesn't state it.</p>
                    <div className="fields">
                      <label>Invoice number
                        <input value={invoiceForm.invoice_number} placeholder="INV-3302-B"
                          onChange={e => setInvoiceForm({ ...invoiceForm, invoice_number: e.target.value })} />
                      </label>
                      <label>Quote reference
                        <input value={invoiceForm.quote_reference} placeholder={current?.quote_reference || ''}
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
                        <input inputMode="decimal" value={invoiceForm.amount} placeholder="480.00"
                          onChange={e => setInvoiceForm({ ...invoiceForm, amount: e.target.value })} />
                      </label>
                      {current?.payee && (
                        <label className="wide">Pay to
                          <input value={invoiceForm.payee} placeholder={current.payee}
                            onChange={e => setInvoiceForm({ ...invoiceForm, payee: e.target.value })} />
                        </label>
                      )}
                    </div>
                    <button className="button secondary" disabled={!!busy}>Check invoice</button>
                  </form>

                  {check?.revision_allowed && (
                    <form onSubmit={submitRevision}>
                      <h2>The new amount is legitimate</h2>
                      <p className="note">
                        Only after confirming the change with the vendor. The original
                        {original && <> {money(original.amount, currency)} approval by {original.approved_by}</>} stays on record.
                        Names are self-reported because this demo has no login.
                      </p>
                      <div className="fields single">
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
                            placeholder="Confirmed by phone: we added lamination"
                            onChange={e => setRevisionForm({ ...revisionForm, reason: e.target.value })} />
                        </label>
                      </div>
                      <button className="button secondary" disabled={!!busy}>Approve the new amount</button>
                    </form>
                  )}
                </section>
              )}
            </section>

            <aside className="side-col">
              {quote && (
                <section>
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
                        <span className="approval-amount">{money(a.amount, a.currency)}</span>
                        <span>{a.kind === 'ORIGINAL' ? 'Original approval' : `Approved change from ${money(a.previous_amount, a.currency)}`} by {a.approved_by}, self-reported</span>
                        {a.reason && <span className="quiet-text">“{a.reason}”</span>}
                      </li>
                    ))}
                  </ol>
                </section>
              )}

              <section>
                <h2>History</h2>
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
              </section>
            </aside>
          </div>
        )}

        <footer className="limits">
          <h2>What PayPilot can't do</h2>
          <p>
            It compares an invoice with what you approved. It can't tell whether a vendor is honest,
            and a matching invoice can still be fraudulent. There is no login, so approver names are
            self-reported. {gateway.sentence} Each visitor gets a private copy of the fictional cases.
          </p>
        </footer>
      </main>
    </div>
  )
}
