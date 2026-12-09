import { useEffect, useState } from 'react'
import { CircleAlert, CreditCard, Loader2 } from 'lucide-react'
import { api, money } from './api'

// Stand-in for PayPal's approval page when PAYMENT_MODE=simulated.
// Clearly labelled: no PayPal account and no money are involved.
export default function SimulatedCheckout() {
  const orderId = new URLSearchParams(window.location.search).get('order')
  const [order, setOrder] = useState(null)
  const [error, setError] = useState(orderId ? '' : 'No order was given.')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (!orderId) return
    api(`/simulated-checkout/${encodeURIComponent(orderId)}`)
      .then(data => setOrder(data.order))
      .catch(err => setError(err.message))
  }, [orderId])

  async function decide(decision) {
    setBusy(true)
    try {
      const data = await api(`/simulated-checkout/${encodeURIComponent(orderId)}/${decision}`, {
        method: 'POST', body: {}
      })
      window.location.href = data.redirect
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }

  return (
    <div className="sim-page">
      <div className="sim-card" role="main">
        <p className="sim-banner">
          <CircleAlert size={18} aria-hidden />
          Simulated checkout: this is not PayPal. No account, no card and no money are involved.
        </p>
        <h1>Approve this payment?</h1>
        {error && <p className="alert error">{error}</p>}
        {!order && !error && <p className="muted"><Loader2 className="spin" size={16} /> Loading…</p>}
        {order && (
          <>
            <p className="sim-amount">{money(order.amount, order.currency)}</p>
            <p className="muted">{order.description}</p>
            <p className="muted">
              On a real deployment with PayPal Sandbox keys, this step happens on PayPal's own
              page. PayPilot then checks that the amount PayPal confirms matches what you approved.
            </p>
            {order.status === 'CREATED' || order.status === 'APPROVED' ? (
              <div className="sim-actions">
                <button className="button primary" disabled={busy} onClick={() => decide('approve')}>
                  <CreditCard size={16} aria-hidden /> Approve simulated payment
                </button>
                <button className="button ghost" disabled={busy} onClick={() => decide('cancel')}>
                  Cancel and return
                </button>
              </div>
            ) : (
              <p className="muted">This simulated order is {order.status.toLowerCase()}.</p>
            )}
          </>
        )}
      </div>
    </div>
  )
}
