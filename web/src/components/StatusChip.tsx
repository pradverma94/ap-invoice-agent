import type { Status } from "../api";

const TONE: Record<Status, string> = {
  "New": "grey", "Needs review": "amber", "Pending L1": "blue", "Pending L2": "blue", "Pending L3": "blue",
  "Approved": "green", "Rejected": "red", "Timed out": "grey", "Superseded": "grey",
};

export const statusTone = (status: Status) => TONE[status] ?? "grey";

export const StatusChip = ({ status }: { status: Status }) => (
  <span className={`chip chip-${statusTone(status)}`}>{status}</span>
);
