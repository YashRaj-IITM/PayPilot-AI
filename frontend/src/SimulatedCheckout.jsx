import { useEffect, useState } from 'react'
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
          Simulated checkout. This is not PayPal: no account, card or money is involved.
        </p>
        <h1>Approve this payment?</h1>
        {error && <p className="alert error">{error}</p>}
        {!order && !error && <p className="muted">Loading…</p>}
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
                  Approve simulated payment
                </button>
                <button className="button quiet" disabled={busy} onClick={() => decide('cancel')}>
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
