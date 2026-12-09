import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import './App.css'
import App from './App.jsx'
import SimulatedCheckout from './SimulatedCheckout.jsx'

const Page = window.location.pathname.startsWith('/simulated-checkout')
  ? SimulatedCheckout
  : App

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <Page />
  </StrictMode>,
)
