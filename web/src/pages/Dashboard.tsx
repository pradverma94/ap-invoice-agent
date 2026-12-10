// The overview: one tile per status, and the invoice list. Clicking a tile filters the list by that status.
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import { InvoiceFilters, InvoiceRow, Status, Summary, useInvoicePages, useSummary } from "../api";
import { Moment } from "../components/Moment";
import { StatusChip, statusTone } from "../components/StatusChip";
import { Waiting } from "../components/Waiting";
import { day, elapsed, money } from "../format";

// These tiles are always shown, at 0 when empty, so the row keeps its shape; the others appear when used.
const ALWAYS_SHOWN: Status[] = ["Needs review", "Pending L1", "Pending L2", "Pending L3", "Approved", "Rejected", "Timed out"];
const SHOWN_WHEN_USED: Status[] = ["New", "Superseded"];

export function Dashboard() {
  const [searchParams, setSearchParams] = useSearchParams();
  const filters: InvoiceFilters = { status: searchParams.get("status") ?? undefined };
  const selectStatus = (status: string) => setSearchParams(status ? { status } : {}, { replace: true });

  const summary = useSummary();

  return (
    <div className="dashboard">
      <div className="page-head">
        <h1>Invoices</h1>
        {summary.dataUpdatedAt > 0 && (
          <span className="muted small">Updated <Moment at={new Date(summary.dataUpdatedAt).toISOString()} /></span>
        )}
      </div>
      <Waiting isPending={summary.isPending} error={summary.error} />
      <div className="dashboard-body">
        {summary.data && <StatusTiles summary={summary.data} selected={filters.status} onSelect={selectStatus} />}
        <section className="card">
          <InvoiceTable filters={filters} />
        </section>
      </div>
    </div>
  );
}

function StatusTiles({ summary, selected, onSelect }: {
  summary: Summary; selected: string | undefined; onSelect: (status: string) => void;
}) {
  const statuses = [...ALWAYS_SHOWN, ...SHOWN_WHEN_USED.filter((status) => summary.by_status[status])];
  return (
    <div className="tiles" role="group" aria-label="Invoices by status">
      <button type="button" aria-pressed={!selected} className="tile card tone-grey" onClick={() => onSelect("")}>
        <span className="tile-line">
          <span className="tile-label">All invoices</span>
          <span className="tile-count">{summary.invoices.toLocaleString("en-US")}</span>
        </span>
      </button>
      {statuses.map((status) => {
        const { count, totals } = summary.by_status[status] ?? { count: 0, totals: {} };
        return (
          <button
            key={status} type="button" aria-pressed={selected === status}
            className={`tile card tone-${statusTone(status)}`} onClick={() => onSelect(selected === status ? "" : status)}
          >
            <span className="tile-line">
              <span className="tile-label">{status}</span>
              <span className="tile-count">{count.toLocaleString("en-US")}</span>
            </span>
            {Object.keys(totals).length > 0 && (
              <span className="muted small">
                {Object.entries(totals).map(([currency, total]) => money(total, currency)).join(" · ")}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}

function InvoiceTable({ filters }: { filters: InvoiceFilters }) {
  const pages = useInvoicePages(filters);
  if (!pages.data) return <Waiting isPending={pages.isPending} error={pages.error} />;
  const invoices = pages.data.pages.flatMap((page) => page.invoices);
  const matching = pages.data.pages[0].matching ?? invoices.length;
  if (invoices.length === 0) return <p className="notice">There are no invoices with this status.</p>;
  return (
    <>
      <div className="table-scroll" tabIndex={0} role="region" aria-label="Invoice list">
        <table>
          <thead>
            <tr>
              <th>ID</th><th>Invoice</th><th>Vendor</th><th>Property</th><th className="number">Total</th>
              <th>Due</th><th>Status and reason</th><th>Waiting on</th>
            </tr>
          </thead>
          <tbody>
            {invoices.map((invoice) => <InvoiceTableRow key={invoice.id} invoice={invoice} />)}
          </tbody>
        </table>
      </div>
      <div className="table-foot">
        <span className="muted">
          {invoices.length.toLocaleString("en-US")} of {matching.toLocaleString("en-US")} invoices · newest first
        </span>
        {pages.hasNextPage && (
          <button type="button" className="button" disabled={pages.isFetchingNextPage} onClick={() => pages.fetchNextPage()}>
            {pages.isFetchingNextPage ? "Loading…" : "Load more"}
          </button>
        )}
      </div>
    </>
  );
}

/** The whole row opens the invoice; the invoice number stays a real link for the keyboard and for "open in new tab". */
function InvoiceTableRow({ invoice }: { invoice: InvoiceRow }) {
  const navigate = useNavigate();
  const invoicePath = `/invoices/${invoice.id}`;
  return (
    <tr className="row-link" onClick={() => navigate(invoicePath)}>
      <td>{invoice.id}</td>
      <td className="nowrap">
        <Link to={invoicePath} className="strong" onClick={(event) => event.stopPropagation()}>
          {invoice.invoice_number ?? "No invoice number"}
        </Link>
      </td>
      <td>{invoice.vendor_name}<span className="muted code">{invoice.vendor_code}</span></td>
      <td>{invoice.property_name}<span className="muted code">{invoice.property_code}</span></td>
      <td className="number">{money(invoice.total_amount, invoice.currency)}</td>
      <td className="nowrap">{day(invoice.due_date)}</td>
      <td>
        <StatusChip status={invoice.status} />
        <span className="reason flag small" title={invoice.flag_reason ?? undefined}>{invoice.flag_reason}</span>
      </td>
      <td>
        {invoice.waiting_on && (
          <>
            <span className="wrap">{invoice.waiting_on}</span>
            {invoice.waiting_since && <span className="muted small block">for {elapsed(invoice.waiting_since)}</span>}
          </>
        )}
      </td>
    </tr>
  );
}
