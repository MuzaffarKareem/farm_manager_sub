import { WriteButton } from "../lib/gates";
import { ChangeEvent, useEffect, useState } from "react";
import { ApiError, api, get } from "../api";

interface Problem { row: number; field: string; message: string }
interface Result { kind: string; rows: number; new: number; skipped_existing: string[]; problems: Problem[]; ok: boolean; saved: boolean }
const KINDS: [string, string][] = [["customers", "Customers"], ["vendors", "Vendors"], ["purchase_items", "Purchase items"]];

/** CSV import (FR-O3): check first (nothing saved), then import all rows or none. */
export default function ImportLists() {
  const [kind, setKind] = useState("customers");
  const [csv, setCsv] = useState("");
  const [fileName, setFileName] = useState("");
  const [result, setResult] = useState<Result | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [samples, setSamples] = useState<Record<string, string>>({});
  useEffect(() => { get<Record<string, string>>("/api/onboarding/import/samples/").then(setSamples).catch(() => undefined); }, []);

  async function pick(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    if (file.size > 1_000_000) { setError("The file is larger than 1 MB."); return; }
    setCsv(await file.text()); setFileName(file.name); setResult(null); setError(null);
  }
  async function send(path: string) {
    try { setResult(await api<Result>("POST", path, { kind, csv })); setError(null); }
    catch (e) { setError(e instanceof ApiError ? e.message : "Could not read the file."); setResult(null); }
  }
  const sample = samples[kind]?.trim();
  return (
    <section>
      <h1>Import from a spreadsheet</h1>
      <p>Save your sheet as CSV (UTF-8) with a header row. Up to 2,000 rows and 1 MB. Check first: nothing is saved until you import, and if any row has a problem, no row is imported.</p>
      <div className="card">
        <label>What to import
          <select value={kind} onChange={(e) => { setKind(e.target.value); setResult(null); }}>
            {KINDS.map(([k, label]) => <option key={k} value={k}>{label}</option>)}
          </select>
        </label>
        {sample && <p>First line of your file: <code>{sample}</code>{kind !== "purchase_items" && " (opening_balance is optional; the Owner approves it like any entry)"}</p>}
        <label>CSV file<input type="file" accept=".csv,text/csv" onChange={pick} /></label>
        {fileName && <p role="status">Loaded {fileName}.</p>}
        <WriteButton disabled={!csv} onClick={() => send("/api/onboarding/import/check/")}>Check the file</WriteButton>{" "}
        <WriteButton disabled={!csv || !result || !result.ok || result.saved} onClick={() => send("/api/onboarding/import/")}>Import</WriteButton>
      </div>
      {error && <p role="alert" className="error">{error}</p>}
      {result && (
        <div className="card" aria-label="Result">
          {result.saved
            ? <p role="status"><strong>Imported {result.new} row(s).</strong></p>
            : result.ok
              ? <p role="status">The file is fine: {result.new} new row(s) would be added out of {result.rows}.</p>
              : <p role="alert" className="error">Nothing was imported. Fix these rows and check again:</p>}
          {result.skipped_existing.length > 0 && <p>Already in your list, left as they are: {result.skipped_existing.join(", ")}.</p>}
          {result.problems.length > 0 && (
            <table>
              <thead><tr><th>Row</th><th>Problem</th></tr></thead>
              <tbody>{result.problems.map((p, n) => <tr key={n}><td>{p.row}</td><td>{p.message}</td></tr>)}</tbody>
            </table>
          )}
        </div>
      )}
    </section>
  );
}
