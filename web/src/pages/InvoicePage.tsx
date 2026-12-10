// One invoice: what was read from it, why it was flagged, what was sent and answered, and the original file.
import type { ReactNode } from "react";
import { Link, useParams } from "react-router-dom";

import { InvoiceDetail, TrailEvent, documentPath, useInvoice } from "../api";
import { Moment } from "../components/Moment";
import { StatusChip } from "../components/StatusChip";
import { Waiting } from "../components/Waiting";
import { day, money } from "../format";

export function InvoicePage() {
  const invoiceId = Number(useParams().id);
  const invoice = useInvoice(invoiceId);
  return (
    <>
      <Link to="/" className="back">← All invoices</Link>
      {invoice.data ? <Invoice invoice={invoice.data} /> : <Waiting isPending={invoice.isPending} error={invoice.error} />}
    </>
  );
}

function Invoice({ invoice }: { invoice: InvoiceDetail }) {
  const fields = invoice.fields ?? {};
  const text = (name: string) => (fields[name] === null || fields[name] === undefined ? "" : String(fields[name]));
  const currency = text("currency");
  // A credit note or a payment reminder is recorded as it is; there is nothing in its row to correct.
  const canBeCorrected = invoice.status === "Needs review" && !["credit_note", "reminder"].includes(text("document_type"));
  const facts: [label: string, value: ReactNode, fieldName?: string][] = [
    ["Vendor", [text("vendor_name"), invoice.vendor_code && `(${invoice.vendor_code})`].filter(Boolean).join(" "), "vendor_name"],
    ["Property", [text("property_name") || text("delivery_address"), invoice.property_code && `(${invoice.property_code})`].filter(Boolean).join(" "), "property_name"],
    ["Document type", text("document_type"), "document_type"],
    ["Invoice date", day(text("invoice_date")), "invoice_date"],
    ["Due date", day(invoice.due_date), "due_date"],
    ["Net", money(text("net_amount"), currency), "net_amount"],
    ["Tax", money(text("tax_amount"), currency), "tax_amount"],
    ["Total", money(text("total_amount"), currency), "total_amount"],
    ["Bank account", text("iban"), "iban"],
    ["Received", <Moment at={invoice.email.received_at} />],
    ["From", invoice.email.sender],
    ["Email subject", invoice.email.subject],
  ];
  return (
    <>
      <div className="page-head">
        <h1>{text("invoice_number") || `Invoice ${invoice.id}`}</h1>
        <StatusChip status={invoice.status} />
      </div>
      {invoice.flag_reason && (
        <div className="flag card pad" role="status">
          <p>{invoice.flag_reason}</p>
          {canBeCorrected && (
            <p className="small">
              To fix: edit <Link to={`/register?id=${invoice.id}`}>row ID {invoice.id}</Link> in invoice_register.xlsx, then save
              and close it. The agent checks it again on its next pass.
            </p>
          )}
        </div>
      )}
      <div className="beside">
      <div className="beside-main">
      <section className="card pad">
        <h2>Details</h2>
        <dl className="facts">
          {facts.map(([label, value, fieldName]) => (
            <div key={label}>
              <dt className="muted">{label}</dt>
              <dd>
                {value || <span className="blank">No value</span>}
                {fieldName && invoice.corrected_by_a_person.includes(fieldName) && <span className="chip chip-blue corrected">corrected by a person</span>}
              </dd>
            </div>
          ))}
        </dl>
      </section>
      <section className="card pad">
        <h2>Approval trail</h2>
        {invoice.trail.length === 0
          ? <p className="muted">Nothing has been sent for this invoice.</p>
          : <ol className="trail">{invoice.trail.map((event, index) => <TrailItem key={index} event={event} />)}</ol>}
      </section>
      </div>
      <section className="card pad beside-document">
        <div className="page-head">
          <h2>Original document</h2>
          <a href={documentPath(invoice.id)} target="_blank" rel="noreferrer">{invoice.file}</a>
        </div>
        {invoice.document_inline
          ? <iframe className="document" title={`Original document ${invoice.file}`} src={documentPath(invoice.id)} />
          : <p className="muted">This type of file is not shown here. Use the link above to download it.</p>}
      </section>
      </div>
    </>
  );
}

// Emails about a request that were not taken as the approver's answer, and why.
const IGNORED: Record<string, string> = {
  not_approver: "not the approver of this level",
  other: "not a reply to the approval request",
};

function TrailItem({ event }: { event: TrailEvent }) {
  if (event.event === "sent") {
    return (
      <li className="trail-item">
        <span className="muted small"><Moment at={event.when} /></span>
        <span><span className="strong">Sent</span> to {event.to} <span className="muted code">{event.reference}</span></span>
        <span className="muted small wrap">{event.subject}</span>
      </li>
    );
  }
  const ignored = event.answer in IGNORED;
  return (
    <li className={`trail-item trail-${event.answer}`}>
      <span className="muted small"><Moment at={event.when} /></span>
      <span>
        <span className="strong">{ignored ? "Email ignored" : `Reply at L${event.level}: ${event.answer}`}</span>
        {" "}from {ignored ? event.sent_from : event.approver ?? event.sent_from}
        {ignored && ` (${IGNORED[event.answer]})`}
      </span>
      {event.reason && <span className="small">{event.reason}</span>}
      <q className="muted small wrap">{event.text}</q>
    </li>
  );
}
