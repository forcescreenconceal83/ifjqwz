// 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import {
  newsApi,
  type AppNotification,
  type FilterResult,
  type PolicyAction,
  type SentimentSummary,
} from "@/lib/api";

export const ACTION_LABEL: Record<PolicyAction, string> = {
  IGNORE: "Allowed",
  REDUCE_RISK: "Reduce risk",
  ALLOW_WITH_CONFIRMATION: "Needs confirmation",
  BLOCK_NEW_TRADES: "Block new trades",
};
export const ACTION_CLASS: Record<PolicyAction, string> = {
  IGNORE: "s-OK",
  REDUCE_RISK: "s-DEGRADED",
  ALLOW_WITH_CONFIRMATION: "s-forming",
  BLOCK_NEW_TRADES: "s-DOWN",
};

export const ago = (iso: string) => {
  const s = Math.round((Date.now() - Date.parse(iso)) / 1000);
  if (s < 0) return "just now";
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
};

export const countdown = (mins: number) => {
  if (mins < 0) return `${-mins} min ago`;
  if (mins < 60) return `in ${mins} min`;
  const h = Math.floor(mins / 60);
  return h < 48 ? `in ${h}h ${mins % 60}m` : `in ${Math.round(h / 24)}d`;
};

/** Unacknowledged notifications as a warning strip with acknowledge buttons. */
export function NotificationsBanner({ onAuthError }: { onAuthError: (e: unknown) => boolean }) {
  const [items, setItems] = useState<AppNotification[]>([]);
  const load = useCallback(async () => {
    try {
      setItems(await newsApi.notifications(true));
    } catch (e) {
      onAuthError(e);
    }
  }, [onAuthError]);
  useEffect(() => {
    load();
    const t = setInterval(load, 30000);
    return () => clearInterval(t);
  }, [load]);
  if (items.length === 0) return null;
  return (
    <div className="notif-stack">
      {items.slice(0, 4).map((n) => (
        <div key={n.id} className={`banner ${n.severity === "CRITICAL" ? "danger" : "warn"}`} role="alert">
          <strong>{n.kind === "BREAKING_NEWS" ? "BREAKING" : "UPCOMING EVENT"}</strong>
          <span style={{ flex: 1 }}>{n.title}<span className="faint"> · {ago(n.created_at)}</span></span>
          <button className="btn ghost" onClick={async () => {
            try { await newsApi.acknowledge(n.id); } catch (e) { onAuthError(e); }
            load();
          }}>Acknowledge</button>
        </div>
      ))}
      {items.length > 4 && <p className="note">+{items.length - 4} more on the News page.</p>}
    </div>
  );
}

export function SentimentGauge({ s }: { s: SentimentSummary | null }) {
  if (!s) return <p className="empty">Loading…</p>;
  const pct = s.score == null ? 50 : Math.round(((s.score + 1) / 2) * 100);
  const cls = s.label === "POSITIVE" ? "pos" : s.label === "NEGATIVE" ? "neg" : "muted";
  return (
    <div>
      <div className="row-gap" style={{ alignItems: "baseline" }}>
        <span className={`bias-big ${cls}`}>{s.label}</span>
        <span className="faint mono">{s.score == null ? "no data" : `score ${s.score > 0 ? "+" : ""}${s.score.toFixed(2)}`}</span>
      </div>
      <div className="gauge" aria-label={`Sentiment score ${s.score ?? "n/a"}`}>
        <div className="gauge-mid" />
        {s.score != null && <div className="gauge-dot" style={{ left: `${pct}%` }} />}
      </div>
      <div className="gauge-scale faint mono"><span>−1 negative</span><span>0</span><span>positive +1</span></div>
      <p className="note">
        {s.items} item(s) in {s.window_hours}h · {s.counts.POSITIVE} positive · {s.counts.NEUTRAL} neutral ·{" "}
        {s.counts.NEGATIVE} negative · {s.high_impact} high-impact. Weighted by impact, 6h half-life.
      </p>
    </div>
  );
}

export function FilterCard({ f }: { f: FilterResult | null }) {
  if (!f) return <p className="empty">Loading…</p>;
  return (
    <div>
      <div className="row-gap" style={{ alignItems: "center", flexWrap: "wrap" }}>
        <span className={`pill ${ACTION_CLASS[f.decision]}`} style={{ fontSize: 13, padding: "4px 12px" }}>
          {ACTION_LABEL[f.decision].toUpperCase()}
        </span>
        <span className="muted" style={{ fontSize: 13 }}>
          {f.automatic_entry_allowed ? "automatic entries allowed" : "no automatic entries"}
          {f.risk_multiplier < 1 && f.risk_multiplier > 0 ? ` · risk × ${f.risk_multiplier}` : ""}
        </span>
      </div>
      {f.triggers.length === 0 ? (
        <p className="note">Nothing relevant to {f.relevant_assets.join(", ")} right now.</p>
      ) : (
        <ul className="checklist" style={{ marginTop: 8 }}>
          {f.triggers.map((t, i) => (
            <li key={i}>
              <span className={`mark ${t.action === "BLOCK_NEW_TRADES" ? "no" : "ok"}`} style={{ color: t.action === "BLOCK_NEW_TRADES" ? "var(--down)" : "var(--warn)" }}>!</span>
              <span className="cname">{ACTION_LABEL[t.action]}</span>
              <span className="cdetail">{t.reason}</span>
            </li>
          ))}
        </ul>
      )}
      <p className="note">Relevant assets: {f.relevant_assets.join(", ")}. {f.note}</p>
    </div>
  );
}

/** Compact panel for the main dashboard. */
export function NewsSummaryPanel({ symbol, onAuthError }: { symbol: string | null; onAuthError: (e: unknown) => boolean }) {
  const [f, setF] = useState<FilterResult | null>(null);
  const [s, setS] = useState<SentimentSummary | null>(null);
  useEffect(() => {
    if (!symbol) return;
    let alive = true;
    const load = async () => {
      try {
        const [a, b] = await Promise.all([newsApi.filter(symbol), newsApi.sentiment(symbol)]);
        if (alive) { setF(a); setS(b); }
      } catch (e) { onAuthError(e); }
    };
    load();
    const t = setInterval(load, 60000);
    return () => { alive = false; clearInterval(t); };
  }, [symbol, onAuthError]);
  const nextHigh = f?.upcoming_events.find((e) => e.impact === "HIGH");
  return (
    <>
      <section className="panel col-7">
        <div className="panel-head">
          <h2>News Filter · {symbol ?? "—"}</h2>
          <Link href="/dashboard/news" className="btn ghost">News &amp; calendar →</Link>
        </div>
        <div className="panel-body">
          {nextHigh && nextHigh.minutes_until <= 120 && (
            <div className="banner warn" style={{ marginBottom: 12 }}>
              <strong>HIGH-IMPACT EVENT</strong>
              <span>{nextHigh.currency} {nextHigh.title} {countdown(nextHigh.minutes_until)}</span>
            </div>
          )}
          <FilterCard f={f} />
        </div>
      </section>
      <section className="panel col-5">
        <div className="panel-head"><h2>News Sentiment · 24h</h2></div>
        <div className="panel-body"><SentimentGauge s={s} /></div>
      </section>
    </>
  );
}
