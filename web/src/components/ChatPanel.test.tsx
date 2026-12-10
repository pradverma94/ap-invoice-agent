import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, test } from "vitest";

import { fakeApi, renderAt } from "../testing";
import { ChatPanel } from "./ChatPanel";

// Newer browsers return a promise from scrollIntoView; the panel must not hand that to React as a cleanup.
beforeEach(() => { Element.prototype.scrollIntoView = () => Promise.resolve() as unknown as void; });

const sentBodies = (fetch: ReturnType<typeof fakeApi>) => fetch.mock.calls.map(([, init]) => JSON.parse(String(init?.body)));

function ask(question: string) {
  fireEvent.change(screen.getByLabelText("Your question"), { target: { value: question } });
  fireEvent.click(screen.getByRole("button", { name: "Ask" }));
}

test("shows the answer with what was looked up, and continues the same conversation", async () => {
  const answers = [
    { answer: "Two invoices: **ID 1** and ID 2.", lookups: ['list_invoices {"status":"Needs review"}', 'approval_trail {"invoice_id":4}'], conversation_id: "c1" },
    { answer: "The second is ID 2.", lookups: [], conversation_id: "c1" },
  ];
  const fetch = fakeApi(() => [200, answers.shift() ?? { answer: "Hello.", lookups: [], conversation_id: "c2" }]);
  renderAt("/", "/", <ChatPanel />);

  ask("how many?");
  const answer = await screen.findByText(/Two invoices/);
  expect(answer.textContent).toContain("Two invoices: ID 1 and ID 2.");  // the ** marks are gone
  expect(screen.getByRole("link", { name: "ID 1" }).getAttribute("href")).toBe("/invoices/1");
  expect(screen.getByRole("link", { name: "ID 2" }).getAttribute("href")).toBe("/invoices/2");
  expect(screen.getByText("Source: invoices with status Needs review; the approval trail of invoice 4")).toBeTruthy();
  expect(answer.textContent).toContain('list_invoices {"status":"Needs review"}');  // the exact call, under the source line
  ask("and the second?");
  await screen.findByText(/The second is/);

  expect(sentBodies(fetch)).toEqual([
    { question: "how many?", conversation_id: null },
    { question: "and the second?", conversation_id: "c1" },
  ]);
  expect((screen.getByLabelText("Your question") as HTMLInputElement).value).toBe("");

  fireEvent.click(screen.getByRole("button", { name: "New conversation" }));
  expect(screen.queryByText(/The second is/)).toBeNull();
  ask("fresh start");
  await waitFor(() => expect(sentBodies(fetch)[2]).toEqual({ question: "fresh start", conversation_id: null }));
});

test("an example question can be asked with one click", async () => {
  const fetch = fakeApi(() => [200, { answer: "Eight.", lookups: [], conversation_id: "c1" }]);
  renderAt("/", "/", <ChatPanel />);
  fireEvent.click(screen.getByRole("button", { name: "Which invoices need review and why?" }));
  await screen.findByText("Eight.");
  expect(sentBodies(fetch)[0].question).toBe("Which invoices need review and why?");
});

test("shows the API's reason when the assistant cannot be reached", async () => {
  fakeApi(() => [503, { detail: "The assistant could not be reached: no network" }]);
  renderAt("/", "/", <ChatPanel />);
  ask("hello");
  expect(await screen.findByText("The assistant could not be reached: no network")).toBeTruthy();
});
