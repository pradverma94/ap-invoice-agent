import { fireEvent, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import { fakeApi, renderAt } from "../testing";
import { RegisterPage } from "./RegisterPage";

const COLUMNS = ["Invoice Number", "Total", "Status", "Flag Reason", "Document Link", "ID"];
const row = (id: string, changes = {}) =>
  ({ "Invoice Number": `INV-${id}`, "Total": 100.5, "Status": "Approved", "Flag Reason": null, "Document Link": `documents/${id}.pdf`, "ID": id, ...changes });

test("shows the register's columns and cells, links each row to its invoice and document, and offers the file", async () => {
  fakeApi(() => [200, { columns: COLUMNS, rows: [row("8", { Status: "Needs review", "Flag Reason": "Total does not add up" }), row("4")], total: 2 }]);
  renderAt("/register?id=8", "/register", <RegisterPage />);

  expect((await screen.findAllByRole("columnheader")).map((header) => header.textContent)).toEqual(COLUMNS);
  const flagged = screen.getByText("INV-8").closest("tr")!;
  expect(flagged.className).toBe("highlighted");  // the row the invoice page pointed at
  expect(flagged.textContent).toContain("100.5Needs reviewTotal does not add up");
  expect(screen.getByText("INV-4").closest("tr")!.className).toBe("");
  expect(screen.getByRole("link", { name: "8" }).getAttribute("href")).toBe("/invoices/8");
  expect(screen.getByRole("link", { name: "documents/8.pdf" }).getAttribute("href")).toBe("/api/invoices/8/document");
  expect(screen.getByRole("link", { name: "Download invoice_register.xlsx" }).getAttribute("href")).toBe("/api/register/download");
  expect(screen.getByText("2 of 2 rows")).toBeTruthy();
});

test("loads the next rows from where the last page ended", async () => {
  const fetch = fakeApi((path) =>
    path.endsWith("offset=0") ? [200, { columns: COLUMNS, rows: [row("9")], total: 2 }] : [200, { columns: COLUMNS, rows: [row("8")], total: 2 }]);
  renderAt("/register", "/register", <RegisterPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Load more" }));
  await screen.findByText("INV-8");
  expect(fetch.mock.calls.map(([path]) => path)).toEqual(["/api/register?page_size=200&offset=0", "/api/register?page_size=200&offset=1"]);
  expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
});

test("an empty register and a register that cannot be read both say so", async () => {
  fakeApi(() => [200, { columns: COLUMNS, rows: [], total: 0 }]);
  const empty = renderAt("/register", "/register", <RegisterPage />);
  expect(await screen.findByText("The register has no rows yet: run the agent first.")).toBeTruthy();
  empty.unmount();
  fakeApi(() => [503, { detail: "invoice_register.xlsx cannot be read: close it in Excel" }]);
  renderAt("/register", "/register", <RegisterPage />);
  expect((await screen.findByRole("alert")).textContent).toContain("cannot be read");
});
