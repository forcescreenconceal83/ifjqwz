// free signals: https://194-242-56-10.sslip.io/m/gh
"use client";

import { useCallback, useEffect, useState } from "react";
import { fmtPrice } from "@/components/CandleChart";
import { api, type TradingViewStatus, type WebhookEvent } from "@/lib/api";

const POLL_MS = 10000;

const STATUS_CLASS: Record<string, string> = {
  ACCEPTED: "s-OK",
  DUPLICATE: "s-NOT_CONFIGURED",
  REJECTED_AUTH: "s-DOWN",
  REJECTED_INVALID: "s-DEGRADED",
  REJECTED_STALE: "s-DEGRADED",
};

function fmt(iso: string | null) {
  if (!iso) return "—";
  return new Date(iso).toLocaleString(undefined, {
    month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit",
  });
}

function signalClass(sig: string | null) {
  if (!sig) return "";
  return ["BUY", "LONG"].includes(sig) ? "pos" : ["SELL", "SHORT"].includes(sig) ? "neg" : "muted";
}

export default function WebhookPanels({ onAuthError }: { onAuthError: (e: unknown) => boolean }) {
  const [status, setStatus] = useState<TradingViewStatus | null>(null);
  const [events, setEvents] = useState<WebhookEvent[] | null>(null);
  const [origin, setOrigin] = useState("");

  const refresh = useCallback(async () => {
    try {
      const [s, e] = await Promise.all([api.tradingviewStatus(), api.webhookEvents(20)]);
      setStatus(s);
      setEvents(e);
    } catch (err) {
      onAuthError(err);
    }
  }, [onAuthError]);

  useEffect(() => {
    setOrigin(window.location.origin);
    refresh();
    const t = setInterval(refresh, POLL_MS);
    return () => clearInterval(t);
  }, [refresh]);

  const latest = status?.last_event ?? null;

  return (
    <>
      <section className="panel col-5">
        <div className="panel-head">
          <h2>TradingView</h2>
          {status && <span className={`pill s-${status.status}`}>{status.status.replace("_", " ")}</span>}
        </div>
        <div className="panel-body">
          <p className="muted" style={{ margin: 0 }}>{status?.detail ?? "Loading…"}</p>
          <dl className="kv">
            <dt>Endpoint</dt>
            <dd className="mono" style={{ wordBreak: "break-all" }}>{origin}/api/v1/webhooks/tradingview</dd>
            <dt>Secret</dt>
            <dd>{status ? (status.configured ? "configured" : "not set") : "—"}</dd>
            <dt>IP allowlist</dt>
            <dd>{status ? (status.ip_allowlist_enabled ? "on" : "off") : "—"}</dd>
            <dt>Max alert age</dt>
            <dd className="mono">{status ? `${status.max_age_seconds}s` : "—"}</dd>
            <dt>Last accepted</dt>
            <dd className="mono">{fmt(status?.last_accepted_at ?? null)}</dd>
            <dt>Last 24h</dt>
            <dd className="mono">
              {status
                ? `${status.counts_24h.ACCEPTED} ok · ${status.counts_24h.DUPLICATE} dup · ${
                    status.counts_24h.REJECTED_AUTH + status.counts_24h.REJECTED_INVALID + status.counts_24h.REJECTED_STALE
                  } rejected`
                : "—"}
            </dd>
          </dl>
        </div>
      </section>

      <section className="panel col-7">
        <div className="panel-head">
          <h2>Latest Webhook</h2>
          {latest && <span className={`pill ${STATUS_CLASS[latest.status]}`}>{latest.status.replace("_", " ")}</span>}
        </div>
        <div className="panel-body">
          {!latest ? (
            <p className="muted" style={{ margin: 0 }}>No webhooks received yet. See TRADINGVIEW_SETUP.md to connect an alert.</p>
          ) : (
            <>
              <div className="signal-line">
                <span className={`signal mono ${signalClass(latest.signal)}`}>{latest.signal ?? "—"}</span>
                <span className="mono" style={{ fontSize: 18 }}>{latest.symbol ?? "—"}</span>
                {latest.timeframe && <span className="pill s-NOT_CONFIGURED">{latest.timeframe}</span>}
                {latest.price && <span className="mono muted">@ {fmtPrice(Number(latest.price))}</span>}
              </div>
              <dl className="kv">
                <dt>Strategy</dt><dd>{latest.strategy ?? "—"}</dd>
                <dt>Alert time</dt><dd className="mono">{fmt(latest.alert_time)}</dd>
                <dt>Received</dt><dd className="mono">{fmt(latest.received_at)}</dd>
                {latest.reason && (<><dt>Reason</dt><dd>{latest.reason}</dd></>)}
                <dt>Action taken</dt><dd className="muted">Recorded only — no order placed</dd>
              </dl>
            </>
          )}
        </div>
      </section>

      <section className="panel col-12">
        <div className="panel-head"><h2>Webhook History</h2></div>
        <div className="table-scroll">
          <table className="audit">
            <thead>
              <tr><th>Received</th><th>Status</th><th>Symbol</th><th>TF</th><th>Signal</th><th>Price</th><th>Strategy</th><th>Reason</th></tr>
            </thead>
            <tbody>
              {(events ?? []).map((e) => (
                <tr key={e.id}>
                  <td className="mono faint">{fmt(e.received_at)}</td>
                  <td><span className={`pill ${STATUS_CLASS[e.status]}`}>{e.status.replace("_", " ")}</span></td>
                  <td className="mono">{e.symbol ?? "—"}</td>
                  <td className="mono muted">{e.timeframe ?? ""}</td>
                  <td className={`mono ${signalClass(e.signal)}`}>{e.signal ?? ""}</td>
                  <td className="mono">{e.price ? fmtPrice(Number(e.price)) : ""}</td>
                  <td>{e.strategy ?? ""}</td>
                  <td className="faint">{e.reason ?? ""}</td>
                </tr>
              ))}
              {events && events.length === 0 && (
                <tr><td colSpan={8} className="muted">No webhook events yet.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </section>
    </>
  );
}
