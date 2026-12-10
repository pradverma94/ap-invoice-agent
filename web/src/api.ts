// The web API, typed. Every call is a read, except the chat question (which changes nothing either).
import { keepPreviousData, useInfiniteQuery, useQuery } from "@tanstack/react-query";

export const STATUSES = [
  "Needs review", "Pending L1", "Pending L2", "Pending L3", "Approved", "Rejected", "Timed out", "New", "Superseded",
] as const;
export type Status = (typeof STATUSES)[number];

export interface StatusTotals {
  count: number;
  totals: Record<string, string>; // currency -> summed total, e.g. { EUR: "19444.60" }
}

export interface Summary {
  invoices: number;
  by_status: Partial<Record<Status, StatusTotals>>;
}

export interface InvoiceRow {
  id: number;
  status: Status;
  flag_reason: string | null;
  vendor_name: string | null;
  vendor_code: string | null;
  invoice_number: string | null;
  invoice_date: string | null;
  due_date: string | null;
  currency: string | null;
  total_amount: string | null;
  property_name: string | null;
  property_code: string | null;
  received_at: string;
  updated_at: string;
  waiting_on: string | null;    // the approver a pending invoice is waiting for
  waiting_since: string | null; // when that approver was asked
}

export interface InvoicePage {
  invoices: InvoiceRow[];
  matching: number | null; // how many invoices match the filters; on the first page only
  next_before_id: number | null;
}

export interface InvoiceFilters {
  status?: string;
}

export interface SentEvent {
  event: "sent";
  when: string;
  reference: string;
  to: string;
  subject: string;
}

export interface ReplyEvent {
  event: "reply";
  when: string;
  level: number;
  approver: string | null;
  sent_from: string;
  answer: string;
  reason: string | null;
  text: string;
}

export type TrailEvent = SentEvent | ReplyEvent;

export interface InvoiceDetail {
  id: number;
  status: Status;
  flag_reason: string | null;
  vendor_code: string | null;
  property_code: string | null;
  due_date: string | null;
  fields: Record<string, string | number | null> | null;
  file: string;
  document_inline: boolean; // false: a type that is only offered as a download
  email: { sender: string; subject: string; received_at: string };
  corrected_by_a_person: string[];
  last_updated: string;
  trail: TrailEvent[];
}

export interface ChatAnswer {
  answer: string;
  lookups: string[];
  conversation_id: string;
}

export class ApiError extends Error {
  constructor(message: string, public readonly status: number) {
    super(message);
  }
}

async function request<Body>(path: string, init?: RequestInit): Promise<Body> {
  let response: Response;
  try {
    response = await fetch(path, init);
  } catch {
    throw new ApiError("The API cannot be reached. Is `python -m invoice_agent serve` running?", 0);
  }
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = typeof body?.detail === "string" ? body.detail : `The API answered ${response.status}`;
    throw new ApiError(detail, response.status);
  }
  return body as Body;
}

const REFRESH_EVERY_MS = 15_000; // the agent runs on its own; the page follows it

export const useSummary = () =>
  useQuery({ queryKey: ["summary"], queryFn: () => request<Summary>("/api/summary"), refetchInterval: REFRESH_EVERY_MS });

export function invoicesPath(filters: InvoiceFilters, beforeId: number | null, pageSize: number): string {
  const query = new URLSearchParams({ page_size: String(pageSize) });
  for (const [name, value] of Object.entries(filters)) if (value) query.set(name, value);
  if (beforeId !== null) query.set("before_id", String(beforeId));
  return `/api/invoices?${query}`;
}

export const PAGE_SIZE = 50;

/** The invoice list, one page at a time; `fetchNextPage` asks for the page after the last one loaded. */
export const useInvoicePages = (filters: InvoiceFilters) =>
  useInfiniteQuery({
    queryKey: ["invoices", filters],
    queryFn: ({ pageParam }) => request<InvoicePage>(invoicesPath(filters, pageParam, PAGE_SIZE)),
    initialPageParam: null as number | null,
    getNextPageParam: (lastPage) => lastPage.next_before_id,
    placeholderData: keepPreviousData, // the old rows stay on screen until the new filter's rows arrive
    refetchInterval: REFRESH_EVERY_MS,
  });

export const useInvoice = (invoiceId: number) =>
  useQuery({
    queryKey: ["invoice", invoiceId],
    queryFn: () => request<InvoiceDetail>(`/api/invoices/${invoiceId}`),
    refetchInterval: REFRESH_EVERY_MS,
    retry: (failures, error) => !(error instanceof ApiError && error.status === 404) && failures < 2,
  });

/** Rows of a file a person keeps: the register, or a master file. */
export interface Sheet {
  columns: string[];
  rows: Record<string, string | number | null>[];
  total: number;
  // Properties only, one entry per row: where approval mail really goes for each approver column.
  // Null when the agent's mailbox is not known.
  sent_to?: Record<string, string | null>[] | null;
}

export const REGISTER_PAGE_SIZE = 200;
export const registerDownloadPath = "/api/register/download";

/** invoice_register.xlsx as the file holds it now, newest row first, one page at a time. */
export const useRegisterPages = () =>
  useInfiniteQuery({
    queryKey: ["register"],
    queryFn: ({ pageParam }) => request<Sheet>(`/api/register?page_size=${REGISTER_PAGE_SIZE}&offset=${pageParam}`),
    initialPageParam: 0,
    getNextPageParam: (lastPage, pages) => {
      const loaded = pages.reduce((count, page) => count + page.rows.length, 0);
      return loaded < lastPage.total ? loaded : undefined;
    },
    refetchInterval: REFRESH_EVERY_MS,
  });

export type MasterName = "vendors" | "properties";
export const masterDownloadPath = (name: MasterName) => `/api/masters/${name}/download`;

export const useMaster = (name: MasterName) =>
  useQuery({ queryKey: ["master", name], queryFn: () => request<Sheet>(`/api/masters/${name}`) });

export const documentPath = (invoiceId: number) => `/api/invoices/${invoiceId}/document`;

export const askAssistant = (question: string, conversationId: string | null) =>
  request<ChatAnswer>("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question, conversation_id: conversationId }),
  });
