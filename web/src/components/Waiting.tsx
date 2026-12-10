/** Loading and error states shared by the pages. Renders nothing once the data is there. */
export function Waiting({ isPending, error }: { isPending: boolean; error: Error | null }) {
  if (error) return <p className="notice notice-error" role="alert">{error.message}</p>;
  if (isPending) return <p className="notice">Loading…</p>;
  return null;
}
