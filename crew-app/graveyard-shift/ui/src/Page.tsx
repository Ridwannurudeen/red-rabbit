import { useEffect, useState } from "react";
import { useShiftTools, type Night } from "./api";

export default function GraveyardShiftPage() {
  const tools = useShiftTools();
  const [report, setReport] = useState("Loading the latest report...");
  const [nights, setNights] = useState<Night[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    tools.latestReport().then(setReport).catch((e: Error) => setError(e.message));
    tools.listNights().then(setNights).catch((e: Error) => setError(e.message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const open = (night: string) => {
    setSelected(night);
    tools.getNight(night).then(setReport).catch((e: Error) => setError(e.message));
  };

  return (
    <div style={{ display: "grid", gridTemplateColumns: "16rem 1fr", gap: "1rem", padding: "1rem" }}>
      <nav aria-label="Nights">
        <h2>Nights</h2>
        {nights.length === 0 && <p>No night has run yet.</p>}
        <ul style={{ listStyle: "none", padding: 0 }}>
          {nights.map((n) => (
            <li key={n.night}>
              <button
                onClick={() => open(n.night)}
                aria-current={selected === n.night}
                style={{ width: "100%", textAlign: "left" }}
              >
                {n.night}: {n.status}
                {n.status === "ok" && ` (${n.fell_asleep ?? 0} fell asleep, ${n.got_through ?? 0} got through)`}
                {n.credits_used ? " [credits used]" : ""}
              </button>
            </li>
          ))}
        </ul>
      </nav>
      <main>
        <h1>Graveyard Shift</h1>
        {error && <p role="alert">Could not read the report: {error}</p>}
        <pre style={{ whiteSpace: "pre-wrap" }}>{report}</pre>
      </main>
    </div>
  );
}
