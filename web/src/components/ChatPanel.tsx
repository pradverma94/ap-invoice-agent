// The chat assistant from step 13, in the page. It can only read the record.
import { useMutation } from "@tanstack/react-query";
import { FormEvent, ReactNode, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { askAssistant } from "../api";

interface ChatMessage {
  author: "you" | "assistant" | "error";
  text: string;
  lookups?: string[];
}

const EXAMPLE_QUESTIONS = ["Which invoices need review and why?", "Give me an overview of all invoices."];

/** The assistant's text with each "ID 15" turned into a link to that invoice, and **bold** shown as bold. */
export function answerWithLinks(text: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*|\bIDs? \d+)/g).map((part, index) => {
    const invoiceId = /^IDs? (\d+)$/.exec(part)?.[1];
    if (invoiceId) return <Link key={index} to={`/invoices/${invoiceId}`}>{part}</Link>;
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return <strong key={index}>{answerWithLinks(part.slice(2, -2))}</strong>;
    }
    return part;
  });
}

/** A tool call as the API reports it ('list_invoices {"status":"Needs review"}'), in plain words. */
export function describeLookup(lookup: string): string {
  const [toolName, ...rest] = lookup.split(" ");
  let given: Record<string, unknown> = {};
  try {
    given = JSON.parse(rest.join(" ") || "{}");
  } catch {
    return lookup;
  }
  const filters = Object.entries(given).map(([name, value]) => `${name.replace(/_/g, " ")} ${value}`).join(", ");
  switch (toolName) {
    case "summary": return "the totals per status";
    case "list_invoices": return filters ? `invoices with ${filters}` : "all invoices";
    case "get_invoice": return `invoice ${given.invoice_id}`;
    case "approval_trail": return `the approval trail of invoice ${given.invoice_id}`;
    default: return lookup;
  }
}

export function ChatPanel() {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [draft, setDraft] = useState("");
  const [conversationId, setConversationId] = useState<string | null>(null);
  const lastMessage = useRef<HTMLLIElement>(null);

  const ask = useMutation({
    mutationFn: (question: string) => askAssistant(question, conversationId),
    onSuccess: (reply) => {
      setConversationId(reply.conversation_id);
      setMessages((earlier) => [...earlier, { author: "assistant", text: reply.answer, lookups: reply.lookups }]);
    },
    onError: (error: Error) => setMessages((earlier) => [...earlier, { author: "error", text: error.message }]),
  });

  useEffect(() => {
    // No return value: some browsers return a promise from scrollIntoView, and React would call it as a cleanup.
    lastMessage.current?.scrollIntoView?.({ block: "nearest" });
  }, [messages, ask.isPending]);

  function send(question: string) {
    const asked = question.trim();
    if (!asked || ask.isPending) return;
    setMessages((earlier) => [...earlier, { author: "you", text: asked }]);
    setDraft("");
    ask.mutate(asked);
  }

  function startNewConversation() {
    setMessages([]);
    setConversationId(null);
    ask.reset();
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    send(draft);
  }

  return (
    <aside className="chat card" aria-label="Assistant">
      <div className="chat-head">
        <div className="page-head">
          <h2>Ask about the invoices</h2>
          {messages.length > 0 && !ask.isPending && (
            <button type="button" className="link-button" onClick={startNewConversation}>New conversation</button>
          )}
        </div>
        <p className="muted">Answers come from the invoice record. It cannot change anything.</p>
      </div>
      <ol className="chat-messages" aria-live="polite">
        {messages.length === 0 &&
          EXAMPLE_QUESTIONS.map((question) => (
            <li key={question}>
              <button type="button" className="chat-example" onClick={() => send(question)}>{question}</button>
            </li>
          ))}
        {messages.map((message, index) => (
          <li key={index} className={`chat-message chat-${message.author}`} ref={index === messages.length - 1 ? lastMessage : null}>
            {message.author === "assistant" ? answerWithLinks(message.text) : message.text}
            {message.lookups && message.lookups.length > 0 && <Sources lookups={message.lookups} />}
          </li>
        ))}
        {ask.isPending && <li className="chat-message chat-assistant muted">Checking the record…</li>}
      </ol>
      <form className="chat-form" onSubmit={onSubmit}>
        <input
          aria-label="Your question" placeholder="Why was GW-1081 flagged?" maxLength={2000}
          value={draft} onChange={(event) => setDraft(event.target.value)}
        />
        <button type="submit" className="button" disabled={ask.isPending || !draft.trim()}>Ask</button>
      </form>
    </aside>
  );
}

/** Where an answer came from, in plain words; the exact tool calls are one click away. */
function Sources({ lookups }: { lookups: string[] }) {
  return (
    <details className="chat-sources">
      <summary>Source: {lookups.map(describeLookup).join("; ")}</summary>
      {lookups.map((lookup, index) => <code key={index}>{lookup}</code>)}
    </details>
  );
}
