import type { ReactNode } from "react";

import type { Sheet } from "../api";

type Cell = Sheet["rows"][number][string];

/** A file's rows as a table that scrolls under its header row. `highlight` marks the row a link pointed at. */
export function SheetTable({ columns, rows, label, heading, highlight, renderCell }: {
  columns: string[];
  rows: Sheet["rows"];
  label: string;
  heading?: (column: string) => string;
  highlight?: (row: Sheet["rows"][number]) => boolean;
  renderCell?: (column: string, value: Cell, row: Sheet["rows"][number], rowIndex: number) => ReactNode | undefined;
}) {
  return (
    <div className="table-scroll" tabIndex={0} role="region" aria-label={label}>
      <table>
        <thead>
          <tr>{columns.map((column) => <th key={column}>{heading?.(column) ?? column}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((row, index) => {
            const isHighlighted = highlight?.(row) ?? false;
            return (
              <tr
                key={index} className={isHighlighted ? "highlighted" : undefined}
                ref={isHighlighted ? (element) => element?.scrollIntoView?.({ block: "center" }) : undefined}
              >
                {columns.map((column) => {
                  const value = row[column];
                  const shown = renderCell?.(column, value, row, index) ?? (value === null || value === undefined ? "" : String(value));
                  return <td key={column} title={typeof shown === "string" ? shown : undefined}>{shown}</td>;
                })}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
