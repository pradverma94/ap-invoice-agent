import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { expect, test } from "vitest";

import { fakeApi, invoiceRow, renderAt } from "../testing";
import { Dashboard } from "./Dashboard";

const SUMMARY = {
  invoices: 4,
  by_status: {
    "Approved": { count: 3, totals: { EUR: "19444.60" } },
    "Needs review": { count: 1, totals: {} },
  },
};

const page = (invoices: unknown[], next_before_id: number | null = null, matching: number | null = invoices.length) =>
  ({ invoices, matching, next_before_id });

function api(pages: Record<string, unknown>) {
  return fakeApi((path) => {
    if (path === "/api/summary") return [200, SUMMARY];
    return path in pages ? [200, pages[path]] : undefined;
  });
}

test("shows a tile per status that has invoices, and the invoice rows", async () => {
  api({ "/api/invoices?page_size=50": page([invoiceRow()]) });
  renderAt("/", "/", <Dashboard />);

  const approved = await screen.findByRole("button", { name: /Approved/ });
  expect(approved.textContent).toContain("3");
  expect(approved.textContent).toContain("EUR 19,444.60");
  expect(screen.getByRole("button", { name: /All invoices/, pressed: true }).textContent).toContain("4");
  expect(screen.getByRole("button", { name: /Pending L2/ }).textContent).toBe("Pending L20"); // shown even when empty
  expect(screen.queryByRole("button", { name: /Superseded/ })).toBeNull();
  expect(screen.getByText(/^Updated/)).toBeTruthy();

  const row = (await screen.findByRole("link", { name: "KS-88214" })).closest("tr")!;
  expect(row.textContent).toContain("Kessel & Sohn Heizungstechnik KG");
  expect(row.textContent).toContain("EUR 13,685.00");
  expect(row.textContent).toContain("15 Dec 2026");
  expect(screen.getByRole("link", { name: "KS-88214" }).getAttribute("href")).toBe("/invoices/4");
  expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
});

test("load more asks for the page after the last invoice shown", async () => {
  const fetch = api({
    "/api/invoices?page_size=50": page([invoiceRow({ id: 9, invoice_number: "A-9" })], 9, 2),
    "/api/invoices?page_size=50&before_id=9": page([invoiceRow({ id: 8, invoice_number: "A-8" })], null, null),
  });
  renderAt("/", "/", <Dashboard />);

  expect(await screen.findByText("1 of 2 invoices · newest first")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Load more" }));
  await screen.findByRole("link", { name: "A-8" });
  expect(screen.getByRole("link", { name: "A-9" })).toBeTruthy();
  expect(screen.getByText("2 of 2 invoices · newest first")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  expect(fetch.mock.calls.map(([path]) => path)).toContain("/api/invoices?page_size=50&before_id=9");
});

test("clicking a status tile filters the list; a flagged row shows its reason", async () => {
  const flagged = invoiceRow({ id: 8, status: "Needs review", invoice_number: null, flag_reason: "Invoice Number could not be read" });
  api({
    "/api/invoices?page_size=50": page([invoiceRow(), flagged]),
    "/api/invoices?page_size=50&status=Needs+review": page([flagged]),
  });
  renderAt("/", "/", <Dashboard />);

  fireEvent.click(await screen.findByRole("button", { name: /Needs review/ }));
  await waitFor(() => expect(screen.queryByRole("link", { name: "KS-88214" })).toBeNull());
  const table = within(screen.getByRole("table"));
  expect(table.getByText("No invoice number")).toBeTruthy();
  expect(table.getByText("Invoice Number could not be read").getAttribute("title")).toBe("Invoice Number could not be read");
  expect(screen.getByRole("button", { name: /Needs review/, pressed: true })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: /All invoices/ }));
  await screen.findByRole("link", { name: "KS-88214" });
  expect(screen.queryByRole("searchbox")).toBeNull();
  expect(screen.getByRole("button", { name: /All invoices/, pressed: true })).toBeTruthy();
});

test("says so when the API is down", async () => {
  fakeApi(() => undefined);
  renderAt("/", "/", <Dashboard />);
  expect((await screen.findAllByRole("alert"))[0].textContent).toContain("The API cannot be reached");
});

test("a pending invoice shows who it is waiting on and for how long; a row click opens the invoice", async () => {
  const asked = new Date(Date.now() - 3 * 24 * 60 * 60 * 1000 - 60_000).toISOString();
  api({ "/api/invoices?page_size=50": page([invoiceRow({ status: "Pending L2", waiting_on: "regional.head@example.test", waiting_since: asked })]) });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <Routes>
          <Route path="/" element={<Dashboard />} />
          <Route path="/invoices/:id" element={<p>the invoice page</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );

  const row = (await screen.findByRole("link", { name: "KS-88214" })).closest("tr")!;
  expect(row.textContent).toContain("regional.head@example.testfor 3 days");
  fireEvent.click(within(row).getByText("Lindenhof Residences"));
  expect(await screen.findByText("the invoice page")).toBeTruthy();
});
