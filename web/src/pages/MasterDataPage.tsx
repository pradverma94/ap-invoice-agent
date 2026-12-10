// The two master files the agent matches every invoice against: properties (with their approvers) and vendors.
import { MasterName, masterDownloadPath, useMaster } from "../api";
import { SheetTable } from "../components/SheetTable";
import { Waiting } from "../components/Waiting";

const MASTERS: { name: MasterName; title: string; filename: string; explanation: string }[] = [
  {
    name: "properties", title: "Properties", filename: "property_master.csv",
    explanation: "An invoice is matched to a property by name or address. Its approvers are asked in order: L1, then L2, then L3. " +
      "Each approver shows the address the approval email is really sent to.",
  },
  {
    name: "vendors", title: "Vendors", filename: "vendor_master.csv",
    explanation: "An invoice is matched to a vendor by bank account, then by name. One row per vendor bank account.",
  },
];

const heading = (column: string) => column.replace(/_/g, " ").replace(/^./, (first) => first.toUpperCase());

export function MasterDataPage() {
  return (
    <>
      <div>
        <h1>Master data</h1>
        <p className="muted">
          The files in the agent's masters folder. To change them, edit the CSV files there; the agent reads them at the start of each run.
        </p>
      </div>
      {MASTERS.map((master) => <MasterSection key={master.name} {...master} />)}
    </>
  );
}

function MasterSection({ name, title, filename, explanation }: (typeof MASTERS)[number]) {
  const master = useMaster(name);
  return (
    <section className="card sheet">
      <div className="page-head sheet-head">
        <div>
          <h2>{title}</h2>
          <p className="muted">{explanation}</p>
        </div>
        <a className="button-link" href={masterDownloadPath(name)} download>Download {filename}</a>
      </div>
      {master.data ? (
        <>
          <SheetTable
            label={title} columns={master.data.columns} rows={master.data.rows} heading={heading}
            renderCell={(column, inFile, _row, rowIndex) => {
              // An approver: the address mail really goes to, and what the file says when that is different.
              const sentTo = master.data.sent_to?.[rowIndex]?.[column];
              if (!sentTo || sentTo === inFile) return undefined;
              return <>{sentTo}<span className="muted small block">in the file: {String(inFile)}</span></>;
            }}
          />
          <div className="table-foot"><span className="muted">{master.data.total.toLocaleString("en-US")} rows</span></div>
        </>
      ) : <Waiting isPending={master.isPending} error={master.error} />}
    </section>
  );
}
