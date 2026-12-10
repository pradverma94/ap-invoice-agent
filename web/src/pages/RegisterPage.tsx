// invoice_register.xlsx as the file holds it now: the same columns and cells a person sees in Excel.
import { Link, useSearchParams } from "react-router-dom";

import { documentPath, registerDownloadPath, useRegisterPages } from "../api";
import { SheetTable } from "../components/SheetTable";
import { Waiting } from "../components/Waiting";

export function RegisterPage() {
  const highlightedId = useSearchParams()[0].get("id");
  const pages = useRegisterPages();
  const firstPage = pages.data?.pages[0];
  const rows = pages.data?.pages.flatMap((page) => page.rows) ?? [];
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Invoice register</h1>
          <p className="muted">
            The rows of invoice_register.xlsx as the file holds them now, newest first. To correct a flagged invoice, edit
            its row in the file in the agent's data folder and save it; the agent reads it on its next pass. A download
            is a copy: the agent does not read changes made to it.
          </p>
        </div>
        <a className="button-link" href={registerDownloadPath} download>Download invoice_register.xlsx</a>
      </div>
      {!firstPage ? <Waiting isPending={pages.isPending} error={pages.error} /> : rows.length === 0 ? (
        <p className="notice">The register has no rows yet: run the agent first.</p>
      ) : (
        <section className="card sheet">
          <SheetTable
            label="Invoice register" columns={firstPage.columns} rows={rows}
            highlight={(row) => highlightedId !== null && String(row["ID"]) === highlightedId}
            renderCell={(column, value, row) => {
              const invoiceId = /^\d+$/.test(String(row["ID"])) ? Number(row["ID"]) : null;
              if (invoiceId === null || !value) return undefined;
              if (column === "ID") return <Link to={`/invoices/${invoiceId}`}>{String(value)}</Link>;
              if (column === "Document Link") return <a href={documentPath(invoiceId)} target="_blank" rel="noreferrer">{String(value)}</a>;
              return undefined;
            }}
          />
          <div className="table-foot">
            <span className="muted">{rows.length.toLocaleString("en-US")} of {firstPage.total.toLocaleString("en-US")} rows</span>
            {pages.hasNextPage && (
              <button type="button" className="button" disabled={pages.isFetchingNextPage} onClick={() => pages.fetchNextPage()}>
                {pages.isFetchingNextPage ? "Loading…" : "Load more"}
              </button>
            )}
          </div>
        </section>
      )}
    </>
  );
}
