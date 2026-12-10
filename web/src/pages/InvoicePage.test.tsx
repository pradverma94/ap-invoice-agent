import { screen } from "@testing-library/react";
import { expect, test } from "vitest";

import { fakeApi, invoiceDetail, renderAt } from "../testing";
import { InvoicePage } from "./InvoicePage";

test("shows the fields, the approval trail in order and the original document", async () => {
  fakeApi(() => [200, invoiceDetail({
    trail: [
      { event: "sent", when: "2026-12-10T10:20:00+00:00", reference: "AP-4-L1", to: "manager@example.test", subject: "Approval needed [AP-4-L1]" },
      { event: "reply", when: "2026-12-10T10:28:17+00:00", level: 1, approver: "manager@example.test", sent_from: "someone@example.test", answer: "approve", reason: "Says approve", text: "APPROVE" },
    ],
  })]);
  renderAt("/invoices/4", "/invoices/:id", <InvoicePage />);

  expect((await screen.findByRole("heading", { level: 1 })).textContent).toBe("KS-88214");
  expect(screen.getByText("Kessel & Sohn Heizungstechnik KG (V002)")).toBeTruthy();
  expect(screen.getByText("EUR 13,685.00")).toBeTruthy();
  const trail = screen.getAllByRole("listitem").map((item) => item.textContent);
  expect(trail[0]).toContain("Sent to manager@example.test AP-4-L1");
  expect(trail[1]).toContain("Reply at L1: approve from manager@example.test");
  expect(screen.getByTitle("Original document KS-88214.pdf").getAttribute("src")).toBe("/api/invoices/4/document");
});

test("a flagged invoice shows its reason, blank fields and what a person corrected", async () => {
  fakeApi(() => [200, invoiceDetail({
    status: "Needs review", flag_reason: "Bank Account failed the IBAN checksum and was left blank",
    fields: { vendor_name: "Gruenwerk Gartenpflege", invoice_number: "GW-1081", total_amount: "416.50", currency: "EUR", iban: null },
    corrected_by_a_person: ["total_amount"],
  })]);
  renderAt("/invoices/11", "/invoices/:id", <InvoicePage />);

  const flag = await screen.findByRole("status");
  expect(flag.textContent).toContain("failed the IBAN checksum");
  expect(flag.textContent).toContain("To fix: edit row ID 4 in invoice_register.xlsx, then save and close it.");
  expect(screen.getByText("Bank account").nextElementSibling!.textContent).toBe("No value");
  expect(screen.getByText("Total").nextElementSibling!.textContent).toBe("EUR 416.50corrected by a person");
  expect(screen.getByText("Nothing has been sent for this invoice.")).toBeTruthy();
});

test("an unknown invoice says so", async () => {
  fakeApi(() => [404, { detail: "No invoice with ID 99" }]);
  renderAt("/invoices/99", "/invoices/:id", <InvoicePage />);
  expect((await screen.findByRole("alert")).textContent).toBe("No invoice with ID 99");
});

test("a credit note or a rejected invoice shows its reason without a way to fix it", async () => {
  fakeApi(() => [200, invoiceDetail({
    status: "Needs review", flag_reason: "Credit note: recorded, not sent for approval",
    fields: { invoice_number: "NL-CN-0031", document_type: "credit_note" },
  })]);
  renderAt("/invoices/9", "/invoices/:id", <InvoicePage />);
  const flag = await screen.findByRole("status");
  expect(flag.textContent).toBe("Credit note: recorded, not sent for approval");
});

test("an email that was not taken as the approver's answer shows who really wrote it", async () => {
  fakeApi(() => [200, invoiceDetail({
    trail: [
      { event: "reply", when: "2026-12-10T10:28:17+00:00", level: 1, approver: "manager@example.test", sent_from: "stranger@elsewhere.test", answer: "not_approver", reason: null, text: "APPROVE" },
    ],
  })]);
  renderAt("/invoices/4", "/invoices/:id", <InvoicePage />);

  const [ignored] = (await screen.findAllByRole("listitem")).map((item) => item.textContent);
  expect(ignored).toContain("Email ignored from stranger@elsewhere.test (not the approver of this level)");
  expect(ignored).not.toContain("manager@example.test");
});

test("a file a browser could run is not shown in the page, only linked", async () => {
  fakeApi(() => [200, invoiceDetail({ file: "rechnung.html", document_inline: false })]);
  renderAt("/invoices/4", "/invoices/:id", <InvoicePage />);

  expect(await screen.findByText("This type of file is not shown here. Use the link above to download it.")).toBeTruthy();
  expect(screen.queryByTitle("Original document rechnung.html")).toBeNull();
});
