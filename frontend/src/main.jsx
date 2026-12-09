import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import './App.css'
import App from './App.jsx'
import SimulatedCheckout from './SimulatedCheckout.jsx'
import { applyTheme, storage } from './api'

applyTheme(storage.local('paypilot.theme') || 'system')
window.matchMedia?.('(prefers-color-scheme: dark)').addEventListener?.('change', () =>
  applyTheme(storage.local('paypilot.theme') || 'system'))

const Page = window.location.pathname.startsWith('/simulated-checkout')
  ? SimulatedCheckout
  : App

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <Page />
  </StrictMode>,
)
