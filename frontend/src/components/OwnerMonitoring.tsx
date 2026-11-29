import { useEffect, useState } from "react";
import { requestJson } from "../api";

type Metrics = {
  count: number;
  tokens: number;
  cost_microusd: number;
  mean_latency_ms: number | null;
  outcomes: Record<string, number>;
  days: { date: string; count: number }[];
};
type MonitoringReport = {
  hermes: Metrics;
  evaluations: Metrics;
  as_of: string;
  telemetry_enabled: boolean;
  phoenix_url: string | null;
  recent: {
    id: string;
    kind: "hermes" | "evaluation";
    created_at: string;
    status: string;
    model: string | null;
    latency_ms: number | null;
    trace_id: string | null;
  }[];
};

const number = new Intl.NumberFormat();
const money = new Intl.NumberFormat(undefined, { style: "currency", currency: "USD", maximumFractionDigits: 6 });

function MetricGroup({ name, metrics }: { name: string; metrics: Metrics }) {
  const peak = Math.max(1, ...metrics.days.map((item) => item.count));
  return <section className="monitoring-group" aria-label={name}>
    <h3>{name}</h3>
    <dl className="monitoring-group__stats">
      <div><dt>Runs</dt><dd>{number.format(metrics.count)}</dd></div>
      <div><dt>Mean latency</dt><dd>{metrics.mean_latency_ms === null ? "—" : `${number.format(metrics.mean_latency_ms)} ms`}</dd></div>
      <div><dt>Tokens</dt><dd>{number.format(metrics.tokens)}</dd></div>
      <div><dt>Recorded cost</dt><dd>{money.format(metrics.cost_microusd / 1_000_000)}</dd></div>
    </dl>
    {metrics.count === 0 ? <p>No runs in this window.</p> : <>
      <p>{Object.entries(metrics.outcomes).map(([status, count]) => `${count} ${status}`).join(" · ")}</p>
      <ol className="monitoring-group__trend" aria-label={`${name} runs per UTC day`}>
        {metrics.days.map(({ date, count }) => (
          <li key={date} aria-label={`${date}: ${count} runs`} title={`${date}: ${count} runs`}>
            <span style={{ height: `${Math.max(4, count / peak * 100)}%` }} data-empty={count === 0} />
          </li>
        ))}
      </ol>
      <p className="monitoring-group__dates"><time>{metrics.days[0]?.date}</time><time>{metrics.days.at(-1)?.date}</time></p>
    </>}
  </section>;
}

export function OwnerMonitoring() {
  const [days, setDays] = useState("7");
  const [refresh, setRefresh] = useState(0);
  const [report, setReport] = useState<MonitoringReport | null>(null);
  const [error, setError] = useState(false);
  const [copy, setCopy] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    setReport(null);
    setError(false);
    void requestJson<MonitoringReport>(`/api/v1/owner-monitoring?days=${days}`, { signal: controller.signal })
      .then((data) => {
        if (controller.signal.aborted) return;
        if (!data.hermes || !data.evaluations || !Array.isArray(data.recent)) throw new Error();
        setReport(data);
      })
      .catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => controller.abort();
  }, [days, refresh]);

  const phoenix = report?.phoenix_url?.startsWith("https://") ? report.phoenix_url : null;

  return <section className="review-package" id="monitoring" aria-labelledby="owner-monitoring-title">
    <div className="section-heading">
      <h2 id="owner-monitoring-title">Monitoring</h2>
      {phoenix && <a className="button button--secondary" href={phoenix} target="_blank" rel="noreferrer">Open Phoenix</a>}
    </div>
    <div className="monitoring-controls">
      <label>Time window <select value={days} onChange={(event) => setDays(event.target.value)}>
        <option value="7">Last 7 days</option><option value="14">Last 14 days</option><option value="30">Last 30 days</option>
      </select></label>
      <button className="button button--secondary" type="button" onClick={() => setRefresh((count) => count + 1)}>Refresh monitoring</button>
    </div>
    {error ? <p role="alert">Monitoring data could not be loaded.</p> : !report ? <p role="status">Loading monitoring data…</p> : <>
      <p>From CivicLoop run records · UTC · as of {new Date(report.as_of).toLocaleString()}.</p>
      {!report.telemetry_enabled && <p>Phoenix trace export is currently disabled. CivicLoop run metrics are still available.</p>}
      <div className="monitoring-groups">
        <MetricGroup name="Hermes" metrics={report.hermes} />
        <MetricGroup name="Evaluations" metrics={report.evaluations} />
      </div>
      {report.recent.length > 0 && <>
        <h3>Recent runs</h3>
        <ul className="monitoring-recent">
          {report.recent.map((item) => <li key={`${item.kind}:${item.id}`}>
            <strong>{item.kind === "hermes" ? "Hermes" : "Evaluation"} · {item.status}</strong>
            <span>{item.model ?? "Supplied output"} · {new Date(item.created_at).toLocaleString()}</span>
            {item.trace_id ? <span>Trace <code>{item.trace_id}</code>{phoenix && navigator.clipboard && (
              <> <button className="button button--secondary" type="button" onClick={() => {
                void navigator.clipboard.writeText(item.trace_id!).then(() => setCopy("Trace ID copied.")).catch(() => setCopy("Select the trace ID to copy it."));
              }}>Copy trace ID</button></>
            )}</span> : <span>No trace ID recorded.</span>}
          </li>)}
        </ul>
        {phoenix && <p>Use the trace ID in Phoenix to inspect spans and annotations.</p>}
        <span role="status">{copy}</span>
      </>}
    </>}
  </section>;
}
