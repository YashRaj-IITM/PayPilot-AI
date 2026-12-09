import { Fragment, useCallback, useEffect, useState } from 'react'
import { api, applyTheme, money, storage } from './api'
import { describePayeeChange } from './payeeDiff'
import markLight from './assets/paypilot-mark-light.svg'
import markDark from './assets/paypilot-mark-dark.svg'

const CASE_KEY = 'paypilot.case'
const EMPTY_INVOICE = { invoice_number: '', quote_reference: '', currency: 'USD', amount: '', payee: '' }
const GATEWAY = {
  simulated: {
    label: 'Simulated checkout',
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

const caseStatus = (item, paidWord = 'Paid') => {
  if (item.transaction_status === 'COMPLETED') return [paidWord, 'ok']
  if (item.transaction_status === 'NEEDS_REVIEW') return ['Needs review', 'hold']
  if (item.transaction_status === 'ORDER_CREATED' || item.transaction_status === 'ORDER_PENDING')
    return ['Payment started', 'neutral']
  if (item.unreviewed) return ['New invoice', 'neutral']
  if (item.check_status === 'HOLD') return ['On hold', 'hold']
  if (item.check_status === 'MATCH') return ['Ready to pay', 'ok']
  return ['Awaiting invoice', 'neutral']
}

const sentence = text => text ? text.charAt(0).toUpperCase() + text.slice(1) : text

const initialCaseId = () => {
  const fromUrl = Number(new URLSearchParams(window.location.search).get('case'))
  if (fromUrl) return fromUrl
  const saved = Number(storage.get(CASE_KEY))
  return saved || null
}

function FieldResult({ field, currency }) {
  if (field.status === 'match') return <span className="result match">Matches</span>
  if (field.status === 'missing') return <span className="result missing">Missing</span>
  if (field.status === 'unverifiable') return <span className="result missing">Can't check</span>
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
    // Let long addresses wrap after the first @ instead of mid-word. Every
    // character is kept, even when a value contains more than one @.
    const at = value.indexOf('@')
    return <>{value.slice(0, at + 1)}<wbr />{value.slice(at + 1)}</>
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
  const [caution, setCaution] = useState('')
  const [invoiceForm, setInvoiceForm] = useState(EMPTY_INVOICE)
  const [revealed, setRevealed] = useState({})
  const [resolveMode, setResolveMode] = useState(null)
  const [theme, setTheme] = useState(() => storage.local('paypilot.theme') || 'system')
  const [revisionForm, setRevisionForm] = useState({ amount: '', approved_by: '', reason: '' })

  useEffect(() => {
    applyTheme(theme)
    storage.setLocal('paypilot.theme', theme)
  }, [theme])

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
    setCaution('')
    try {
      const result = await action()
      const message = typeof success === 'function' ? success(result) : success
      if (message?.caution) setCaution(message.caution)
      else if (message) setNotice(message)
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
    setResolveMode(null)
    setCaution('')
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
  const mode = !check ? 'invoice' : resolveMode
  const canRevise = Boolean(check?.revision_allowed && check?.budget_check?.within_budget !== false)
  const quote = view?.approved_quote
  const gateway = GATEWAY[paymentMode] || GATEWAY.simulated
  const version = view?.version
  const caseId = view?.procurement?.id

  // On the changed-recipient case, show the invoice as the treasurer would see
  // it first. "Try simulated payment" really calls checkout; the server holds it.
  const recipientOnly = check?.problem_fields?.length === 1 && check.problem_fields[0] === 'payee'
  const attempted = (view?.events || []).some(e => e.event_type === 'CHECKOUT_HELD')
  const intro = recipientOnly && !attempted && !revealed[caseId] && tx?.status === 'APPROVED'
    && (view?.invoices || []).length === 1

  function submitInvoice(event) {
    event.preventDefault()
    run('invoice', () => api(`/payments/${tx.id}/invoices`, {
      method: 'POST',
      body: { ...invoiceForm, entered_by: 'Treasurer (from vendor email)', expected_version: version }
    }), result => {
      setRevealed(r => ({ ...r, [caseId]: true }))
      return result.check.status === 'MATCH'
        ? 'Invoice checked: it matches your approval. Checkout is available.'
        : { caution: `Invoice checked: it still does not match your approval, so payment stays on hold. ${result.check.headline}` }
    }).then(result => {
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
    setCaution('')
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
        setCaution('PayPilot held this payment before it started. No payment order was created. The comparison below shows why.')
      } else {
        setError(err.message)
      }
    }
    await load(selectedId).catch(err => setError(err.message))
    setBusy('')
  }

  // Moves focus to the existing recovery section; no payment or approval action.
  function goToResolve(event) {
    event.preventDefault()
    const heading = document.getElementById('resolve-title')
    if (!heading) return
    const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    heading.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' })
    heading.focus({ preventScroll: true })
  }

  function resetDemo() {
    setRevealed({})
    run('reset', () => api('/demo/reset', { method: 'POST' }),
      'Your demo cases were reset. Other visitors are not affected.', result => result.case_ids[0])
  }


  const amountField = check?.fields?.find(f => f.field === 'amount')
  const payeeField = check?.fields?.find(f => f.field === 'payee')
  // Display only: the server has already decided the recipients differ.
  const payeeChange = payeeField?.status === 'different' && payeeField.approved && payeeField.invoiced
    ? describePayeeChange(payeeField.approved, payeeField.invoiced) : null
  const approvedAmount = Number(current?.amount ?? tx?.amount ?? 0)
  const invoicedAmount = invoice?.amount != null ? Number(invoice.amount) : null
  const budget = Number(view?.procurement?.budget_amount ?? 0)
  const difference = invoicedAmount != null ? invoicedAmount - approvedAmount : null
  // Budget bar, computed from the case: covered = invoiced and approved,
  // extra = invoiced but not approved, unbilled = approved but not invoiced,
  // unused = budget left after the larger of the two.
  const bar = (() => {
    if (!(budget > 0) || !approvedAmount) return null
    const inv = invoicedAmount
    const scale = Math.max(budget, approvedAmount, inv ?? 0)
    const covered = inv == null ? approvedAmount : Math.min(approvedAmount, inv)
    const extra = inv == null ? 0 : Math.max(0, inv - approvedAmount)
    const unbilled = inv == null ? 0 : Math.max(0, approvedAmount - inv)
    const unused = Math.max(0, budget - Math.max(approvedAmount, inv ?? 0))
    const pct = v => `${(v / scale) * 100}%`
    return { scale, covered, extra, unbilled, unused, pct, overBudget: (inv ?? 0) > budget,
             budgetAt: pct(budget), missing: inv == null }
  })()
  const withinButUnapproved = difference != null && difference > 0 && invoicedAmount <= budget
  const simulated = paymentMode !== 'paypal_sandbox'
  const payLabel = amount => `Pay ${money(amount, currency)}${simulated ? ' (simulated)' : ' with PayPal Sandbox'}`

  const status = paid
    ? { tone: 'ok', word: simulated ? 'Paid (simulated)' : 'Paid (Sandbox)', mark: '✓',
        line: simulated ? 'Simulated payment complete. No real money moved.'
          : 'PayPal Sandbox payment complete. Test money only; no real money moved.' }
    : view?.checkout?.allowed
      ? { tone: 'ok', word: 'Ready to pay', mark: '✓', line: 'The invoice matches what you approved.' }
      : { tone: 'hold', word: 'On hold', mark: '‖', line: check?.status === 'HOLD'
          ? 'Payment stays blocked until the invoice matches your approval.'
          : (view?.checkout?.reasons || [])[0] }

  const eventLabel = type => ({
    APPROVED: 'Approved', INVOICE_HELD: 'Held', INVOICE_MATCHED: 'Matched',
    CHECKOUT_HELD: 'Payment blocked', REVISION_APPROVED: 'Change approved',
    ORDER_CREATED: 'Checkout started', ORDER_REUSED: 'Checkout resumed',
    ORDER_ABANDONED: 'Order expired', CHECKOUT_PENDING: 'Pending',
    PAYMENT_CAPTURED: simulated ? 'Paid (simulated)' : 'Paid (Sandbox)', CAPTURE_MISMATCH: 'Needs review',
  }[type] || 'Update')

  const timeOf = iso => new Date(iso).toLocaleString([], {
    day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit'
  })

  return (
    <div className="page">
      <header className="masthead">
        <a className="brand" href="/" aria-label="PayPilot home">
          <img className="brand-mark on-light" src={markLight} alt="" width="28" height="28" />
          <img className="brand-mark on-dark" src={markDark} alt="" width="28" height="28" />
          <span className="wordmark">PayPilot</span>
        </a>
        <p className="tagline">Checks every invoice against what you approved, before any money moves.</p>
        <div className="masthead-meta">
          <span>Fictional demo{simulated ? ', simulated payments' : ', PayPal Sandbox'}</span>
          <label className="theme-select">
            <span className="sr-only">Colour theme</span>
            <select value={theme} onChange={e => setTheme(e.target.value)}>
              <option value="system">System theme</option>
              <option value="light">Light</option>
              <option value="dark">Dark</option>
            </select>
          </label>
          {demoMode && <button className="link-button" onClick={resetDemo} disabled={!!busy}>Reset my demo</button>}
        </div>
      </header>

      {cases.length > 0 && (
        <nav className="cases" aria-label="Try a case">
          {cases.map(item => {
            const [label, tone] = caseStatus(item, simulated ? 'Paid (simulated)' : 'Paid (Sandbox)')
            const active = item.id === caseId
            return (
              <button key={item.id} className={`case-tab ${active ? 'active' : ''}`}
                aria-current={active ? 'true' : undefined}
                onClick={() => chooseCase(item.id)} disabled={!!busy}>
                <span className="case-name">{caseLabel(item.title)}</span>
                <span className={`case-status ${tone}`}>{label}</span>
              </button>
            )
          })}
        </nav>
      )}

      <main className="content">
        <div aria-live="polite">
          {error && <p className="alert error"><span>{error}</span>
            <button className="link-button" onClick={() => setError('')}>Dismiss</button></p>}
          {caution && <p className="alert caution"><span>{caution}</span>
            <button className="link-button" onClick={() => setCaution('')}>Dismiss</button></p>}
          {notice && <p className="alert success"><span>{notice}</span>
            <button className="link-button" onClick={() => setNotice('')}>Dismiss</button></p>}
        </div>

        {!view && busy && <p className="empty">Loading your demo…</p>}
        {!view && !busy && <p className="empty">No purchases yet. Start the backend with PAYPILOT_DEMO_MODE=true to load the demo cases.</p>}

        {view && intro && (
          <section className="intro panel">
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
            <section className="summary panel" aria-labelledby="case-title">
              <h1 className="case-kicker" id="case-title">{caseLabel(view.procurement.title)}: {quote?.supplier_name}, invoice {invoice?.invoice_number || 'not received'}</h1>

              <dl className="figures">
                <div><dt>Approved</dt><dd>{money(approvedAmount, currency)}</dd></div>
                <div className={amountField && amountField.status !== 'match' ? 'flag' : ''}>
                  <dt>Invoiced</dt>
                  {invoicedAmount != null
                    ? <dd>{money(invoicedAmount, currency)}</dd>
                    : <dd className="text-value">Not stated</dd>}
                </div>
                <div className={difference ? 'flag' : ''}>
                  <dt>{difference > 0 ? 'Not approved' : 'Difference'}</dt>
                  <dd>{difference == null ? '—' : `${difference > 0 ? '+' : difference < 0 ? '−' : ''}${money(Math.abs(difference), currency)}`}</dd>
                </div>
                <div><dt>Budget</dt><dd>{money(budget, currency)}</dd></div>
              </dl>

              {bar && (
                <figure className="budget-bar">
                  <div className="bar" role="img" aria-label={[
                    `Budget ${money(budget, currency)}.`,
                    `${money(bar.covered, currency)} ${bar.missing ? 'approved' : 'approved and invoiced'}.`,
                    bar.extra ? `${money(bar.extra, currency)} invoiced but not approved.` : '',
                    bar.unbilled ? `${money(bar.unbilled, currency)} approved but not invoiced.` : '',
                    bar.missing ? 'Invoice total not stated.' : '',
                    bar.overBudget ? 'The invoice is over budget.' : `${money(bar.unused, currency)} unused.`,
                  ].filter(Boolean).join(' ')}>
                    <span className="seg covered" style={{ width: bar.pct(bar.covered) }} />
                    {bar.unbilled > 0 && <span className="seg unbilled" style={{ width: bar.pct(bar.unbilled) }} />}
                    {bar.extra > 0 && <span className="seg extra" style={{ width: bar.pct(bar.extra) }} />}
                    {bar.unused > 0 && <span className="seg spare" style={{ width: bar.pct(bar.unused) }} />}
                    {bar.overBudget && <span className="budget-line" style={{ left: bar.budgetAt }} />}
                  </div>
                  <figcaption className="bar-legend" aria-hidden="true">
                    <span><i className="key covered" />{money(bar.covered, currency)} approved</span>
                    {bar.extra > 0 && <span><i className="key extra" />{money(bar.extra, currency)} not approved</span>}
                    {bar.unbilled > 0 && <span><i className="key unbilled" />{money(bar.unbilled, currency)} approved, not invoiced</span>}
                    {bar.missing && <span className="legend-missing"><i className="key unknown" />Invoice total not stated</span>}
                    {bar.unused > 0 && <span><i className="key spare" />{money(bar.unused, currency)} unused</span>}
                    {bar.overBudget && <span><i className="key line" />Over the {money(budget, currency)} budget</span>}
                  </figcaption>
                </figure>
              )}

              {payeeField && payeeField.status !== 'match' && (
                <div className="payee-compare">
                  <p><span className="payee-label">Approved pay-to</span><span>{shown(payeeField, payeeField.approved, currency)}</span></p>
                  <p className="flag"><span className="payee-label">Invoice pay-to</span>
                    {payeeChange
                      ? <span className={payeeChange.note ? 'payee-value diff' : 'payee-value'}>
                          {payeeChange.parts.map((part, i) => part.changed
                            ? <mark key={i}>{part.text}</mark>
                            : <Fragment key={i}>{part.text}{part.at && <wbr />}</Fragment>)}
                        </span>
                      : <span>{shown(payeeField, payeeField.invoiced, currency)}</span>}
                  </p>
                  {payeeChange?.note && <p className="payee-note">{payeeChange.note}</p>}
                </div>
              )}

              {check && !paid && (
                <div className={`verdict ${check.status === 'MATCH' ? 'ok' : 'hold'}`} role="status">
                  <p className="insight">
                    {withinButUnapproved ? 'Within budget does not mean approved.' : check.headline}
                  </p>
                  {withinButUnapproved && <p className="insight-sub">{sentence(check.headline.replace(/^On hold: /, ''))}</p>}
                  {check.next_action && <p className="verdict-next">{check.next_action}</p>}
                </div>
              )}
              {paid && (
                <div className="verdict ok" role="status">
                  <p className="insight">{simulated ? 'Simulated payment complete.' : 'PayPal Sandbox payment complete.'} No real money moved.</p>
                  <p className="verdict-next">The amount confirmed at checkout matched your approval.</p>
                </div>
              )}
              {!check && <div className="verdict hold" role="status"><p className="insight">No invoice has arrived yet, so payment stays on hold.</p></div>}
            </section>

            {check && (
              <section className="fields-panel panel" aria-label="Every checked field">
                <table className="compare">
                  <caption className="sr-only">Every checked field, approved compared with invoice</caption>
                  <thead>
                    <tr><th scope="col">Checked field</th><th scope="col">You approved</th><th scope="col">Invoice says</th><th scope="col">Result</th></tr>
                  </thead>
                  <tbody>
                    {check.fields.map(field => (
                      <tr key={field.field} className={field.status !== 'match' ? 'flagged' : ''}>
                        <th scope="row">{field.label}</th>
                        <td data-label="You approved">{shown(field, field.approved, currency)}</td>
                        <td data-label="Invoice says" className="invoiced">{shown(field, field.invoiced, currency)}</td>
                        <td className="result-cell"><FieldResult field={field} currency={currency} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>
            )}

            {tx && (
              <section className={`decision panel ${paid ? 'paid' : view.checkout.allowed ? 'ready' : 'hold'}`} aria-labelledby="decision-title">
                <p className="decision-label">Checkout</p>
                <h2 id="decision-title"><span className="state-mark" aria-hidden="true">{status.mark}</span>{status.word}</h2>
                {status.line && <p className="decision-line">{status.line}</p>}
                {paid ? (
                  <p className="decision-meta">Capture {tx.paypal_capture_id}</p>
                ) : (
                  <button className="button primary" onClick={pay} disabled={!!busy || !view.checkout.allowed}>
                    {busy === 'pay' ? 'Starting payment…'
                      : view.checkout.allowed
                        ? (tx.status === 'ORDER_CREATED' ? `Continue: ${payLabel(tx.amount)}` : payLabel(tx.amount))
                        : 'Payment blocked'}
                  </button>
                )}
                <p className={`orders-evidence ${view.checkout.orders_created === 0 ? 'zero' : ''}`}>
                  <strong data-testid="orders-created">{view.checkout.orders_created}</strong>
                  <span>payment order{view.checkout.orders_created === 1 ? '' : 's'} created for this purchase</span>
                </p>
                {!paid && canResolve && (
                  <a className="resolve-link" href="#resolve-title" onClick={goToResolve}>
                    <span>Resolve this hold</span><span aria-hidden="true" className="arrow">↓</span>
                  </a>
                )}
                <p className="decision-meta">{gateway.sentence}</p>
              </section>
            )}

            <div className="detail">
              {canResolve && (
                <section className="resolve panel" aria-labelledby="resolve-title">
                  <h2 id="resolve-title" tabIndex={-1}>{check ? 'Resolve the hold' : "Enter the vendor's invoice"}</h2>
                  {check && (
                    <div className="choice" role="group" aria-label="How do you want to resolve it?">
                      <button type="button" className={`choice-option ${mode === 'invoice' ? 'selected' : ''}`}
                        aria-pressed={mode === 'invoice'} onClick={() => setResolveMode(mode === 'invoice' ? null : 'invoice')}>
                        <strong>Enter a corrected invoice</strong>
                        <span>The vendor sent a new invoice. PayPilot checks it again.</span>
                      </button>
                      {canRevise ? (
                        <button type="button" className={`choice-option ${mode === 'revision' ? 'selected' : ''}`}
                          aria-pressed={mode === 'revision'} onClick={() => setResolveMode(mode === 'revision' ? null : 'revision')}>
                          <strong>Approve the new amount</strong>
                          <span>Only if you confirmed the change with the vendor.</span>
                        </button>
                      ) : (
                        <p className="choice-option unavailable">
                          <strong>Approve the new amount</strong>
                          <span>{check.problem_fields?.includes('payee')
                            ? 'Not available: a changed recipient can only be fixed by a corrected invoice.'
                            : check.revision_allowed && check.budget_check?.within_budget === false
                              ? `Not available: ${money(invoice?.amount, currency)} is over the ${money(budget, currency)} budget.`
                              : 'Not available: only a changed total can be approved.'}</span>
                        </p>
                      )}
                    </div>
                  )}
                  {mode === 'invoice' && (
                    <form onSubmit={submitInvoice}>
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
                      <button className="button primary" disabled={!!busy}>Check invoice</button>
                    </form>
                  )}
                  {mode === 'revision' && canRevise && (
                    <form onSubmit={submitRevision}>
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
            </div>

            <aside className="record">
              {quote && (
                <section>
                  <h2>Approval record</h2>
                  <ol className="approvals">
                    {approvals.map(a => (
                      <li key={a.id} className={a.kind.toLowerCase()}>
                        <span className="approval-head">
                          <span>{a.kind === 'ORIGINAL' ? 'Original approval' : 'Approved change'}</span>
                          <span className="num">{money(a.amount, a.currency)}</span>
                        </span>
                        <span className="quiet-text">{a.approved_by}, self-reported{a.previous_amount ? `, was ${money(a.previous_amount, a.currency)}` : ''}</span>
                        {a.reason && <span className="quiet-text">“{a.reason}”</span>}
                      </li>
                    ))}
                  </ol>
                  <p className="quiet-text small">Quote {current?.quote_reference}: {quote.item_description}</p>
                </section>
              )}

              <section>
                <h2>History</h2>
                <ol className="timeline">
                  {[...view.events].reverse().map(event => (
                    <li key={event.id} className={`ev-${event.event_type.toLowerCase()}`}>
                      <p className="ev-head"><strong>{eventLabel(event.event_type)}</strong>
                        <time dateTime={event.created_at}>{timeOf(event.created_at)}</time></p>
                      <p>{event.message}</p>
                    </li>
                  ))}
                </ol>
              </section>
            </aside>
          </div>
        )}

        <footer className="limits">
          <p><strong>What PayPilot can't do.</strong> It compares an invoice with what you approved; it can't tell
            whether a vendor is honest, and a matching invoice can still be fraudulent. Approver names are
            self-reported because there is no login. {gateway.sentence} Each visitor gets a private copy of
            the fictional cases.</p>
        </footer>
      </main>
    </div>
  )
}
