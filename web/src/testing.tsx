// Shared by the tests: a fake API in place of fetch, a page rendered at an address, and sample data.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { vi } from "vitest";

import type { InvoiceDetail, InvoiceRow } from "./api";

/** Answer each request with [status, body], or `undefined` for a server that is down. */
export function fakeApi(answer: (path: string, init?: RequestInit) => [number, unknown] | undefined) {
  const fetch = vi.fn(async (path: string, init?: RequestInit) => {
    const answered = answer(path, init);
    if (!answered) throw new TypeError("Failed to fetch");
    return new Response(JSON.stringify(answered[1]), { status: answered[0] });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

export function renderAt(address: string, routePath: string, page: ReactElement) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[address]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <Routes>
          <Route path={routePath} element={page} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

export const invoiceRow = (changes: Partial<InvoiceRow> = {}): InvoiceRow => ({
  id: 4, status: "Approved", flag_reason: null, vendor_name: "Kessel & Sohn Heizungstechnik KG", vendor_code: "V002",
  invoice_number: "KS-88214", invoice_date: "2026-12-01", due_date: "2026-12-15", currency: "EUR",
  total_amount: "13685.00", property_name: "Lindenhof Residences", property_code: "P001",
  received_at: "2026-12-01T09:02:00+00:00", updated_at: "2026-12-10T10:30:12+00:00", waiting_on: null, waiting_since: null,
  ...changes,
});

export const invoiceDetail = (changes: Partial<InvoiceDetail> = {}): InvoiceDetail => ({
  id: 4, status: "Approved", flag_reason: null, vendor_code: "V002", property_code: "P001", due_date: "2026-12-15",
  fields: {
    vendor_name: "Kessel & Sohn Heizungstechnik KG", invoice_number: "KS-88214", invoice_date: "2026-12-01",
    currency: "EUR", net_amount: "11500.00", tax_amount: "2185.00", total_amount: "13685.00",
    iban: "DE89370400440532013000", property_name: "Lindenhof Residences", document_type: "invoice",
  },
  file: "KS-88214.pdf",
  document_inline: true,
  email: { sender: "buchhaltung@kessel-sohn.test", subject: "Invoices KS-88213 and KS-88214", received_at: "2026-12-01T09:02:00+00:00" },
  corrected_by_a_person: [], last_updated: "2026-12-10T10:30:12+00:00", trail: [], ...changes,
});
