// The frame around every page: the header, the page, and the assistant beside it.
import { Link, NavLink, Outlet } from "react-router-dom";

import { ChatPanel } from "./components/ChatPanel";

export function Shell() {
  return (
    <div className="shell">
      <header className="top">
        <Link to="/" className="brand">
          <span className="brand-mark" aria-hidden="true">AP</span>
          <span className="brand-name">Invoice Agents</span>
        </Link>
        <nav className="top-nav" aria-label="Main">
          <NavLink to="/" end>Invoices</NavLink>
          <NavLink to="/register">Register</NavLink>
          <NavLink to="/masters">Master data</NavLink>
        </nav>
        <p className="muted">View only. To correct a flagged invoice, edit its row in invoice_register.xlsx. Approvers answer by email.</p>
      </header>
      <div className="columns">
        <main className="content">
          <Outlet />
        </main>
        <ChatPanel />
      </div>
    </div>
  );
}
