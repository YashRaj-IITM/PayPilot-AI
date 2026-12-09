// Display-only explanation of a recipient mismatch the server has already
// reported. It never decides whether two recipients match, never normalises
// the stored values, and returns every original character in order.

const EMAIL_LIKE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/
const SEPARATOR = /([.\-_+])/

const tokens = value => value.split(SEPARATOR).filter(token => token !== '')
const same = (a, b) => a.toLowerCase() === b.toLowerCase()

// Marks the run of segments that differs from the approved part, using whole
// segments (words between . - _ +) rather than single characters.
function changedRun(approvedPart, invoicedPart) {
  const a = tokens(approvedPart)
  const b = tokens(invoicedPart)
  let start = 0
  while (start < a.length && start < b.length && same(a[start], b[start])) start++
  let end = 0
  while (end < a.length - start && end < b.length - start
    && same(a[a.length - 1 - end], b[b.length - 1 - end])) end++
  const changed = b.slice(start, b.length - end).join('')
  // Something was removed rather than added: emphasise the whole part.
  if (!changed) return [{ text: invoicedPart, changed: true }]
  return [
    { text: b.slice(0, start).join(''), changed: false },
    { text: changed, changed: true },
    { text: b.slice(b.length - end).join(''), changed: false },
  ].filter(part => part.text)
}

// Returns { parts, note } for the invoice's recipient. parts joined in order
// always equal `invoiced` exactly. When the values are not both plain email
// addresses, or the display cannot explain the server's result, the whole
// invoice value is emphasised and there is no note.
export function describePayeeChange(approved, invoiced) {
  const whole = { parts: [{ text: invoiced, changed: true }], note: null }
  if (!EMAIL_LIKE.test(approved) || !EMAIL_LIKE.test(invoiced)) return whole
  const split = value => {
    const at = value.indexOf('@')
    return [value.slice(0, at), value.slice(at + 1)]
  }
  const [approvedBox, approvedDomain] = split(approved)
  const [invoicedBox, invoicedDomain] = split(invoiced)
  const boxDiffers = !same(approvedBox, invoicedBox)
  const domainDiffers = !same(approvedDomain, invoicedDomain)
  if (!boxDiffers && !domainDiffers) return whole

  const parts = [
    ...(boxDiffers ? changedRun(approvedBox, invoicedBox) : [{ text: invoicedBox, changed: false }]),
    { text: '@', changed: false, at: true },
    ...(domainDiffers ? changedRun(approvedDomain, invoicedDomain) : [{ text: invoicedDomain, changed: false }]),
  ]
  const note = boxDiffers && domainDiffers ? 'Both the mailbox and domain differ.'
    : boxDiffers ? 'The mailbox differs; the domain is the same.'
      : 'The domain differs; the mailbox is the same.'
  return { parts, note }
}
