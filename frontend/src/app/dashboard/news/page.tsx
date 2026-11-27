// 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { ACTION_CLASS, ACTION_LABEL, FilterCard, NotificationsBanner, SentimentGauge, ago, countdown } from "@/components/news";
import {
  ApiError,
  api,
  newsApi,
  type EconEvent,
  type FilterResult,
  type Impact,
  type NewsItem,
  type NewsSource,
  type Policy,
  type PolicyAction,
  type SentimentSummary,
  type User,
} from "@/lib/api";

const ACTIONS: PolicyAction[] = ["IGNORE", "REDUCE_RISK", "ALLOW_WITH_CONFIRMATION", "BLOCK_NEW_TRADES"];
const IMPACTS: Impact[] = ["HIGH", "MEDIUM", "LOW"];
const CATEGORIES = ["crypto", "forex", "financial", "macro", "central_bank", "regulatory"];
const pretty = (s: string) => s.replaceAll("_", " ").toLowerCase();

function ruleFor(policy: Policy | null, ev: EconEvent) {
  if (!policy) return null;
  return policy.events_by_category[ev.category] ?? policy.events_by_impact[ev.impact];
}

function loadSymbol(): string {
  try {
    return JSON.parse(localStorage.getItem("atp.market.selection") ?? "{}").symbol ?? "BTCUSDT";
  } catch {
    return "BTCUSDT";
  }
}

export default function NewsPage() {
  const [user, setUser] = useState<User | null>(null);
  const [symbol, setSymbol] = useState("BTCUSDT");
  const [draft, setDraft] = useState("BTCUSDT");
  const [filter, setFilter] = useState<FilterResult | null>(null);
  const [sent, setSent] = useState<SentimentSummary | null>(null);
  const [events, setEvents] = useState<EconEvent[] | null>(null);
  const [calStatus, setCalStatus] = useState<{ available: boolean; detail: string; provider: string; last_success_at?: string } | null>(null);
  const [calImpact, setCalImpact] = useState<Impact | "">("MEDIUM");
  const [news, setNews] = useState<NewsItem[] | null>(null);
  const [nf, setNf] = useState<{ scope: "symbol" | "all"; impact: Impact | ""; sentiment: string; category: string }>({
    scope: "symbol", impact: "", sentiment: "", category: "",
  });
  const [sources, setSources] = useState<NewsSource[] | null>(null);
  const [policy, setPolicy] = useState<Policy | null>(null);
  const [draftPolicy, setDraftPolicy] = useState<Policy | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const handleAuth = useCallback((err: unknown) => {
    if (err instanceof ApiError && err.status === 401) {
      window.location.href = "/session/clear";
      return true;
    }
    return false;
  }, []);

  useEffect(() => {
    const s = loadSymbol();
    setSymbol(s);
    setDraft(s);
    api.me().then(setUser).catch(handleAuth);
    newsApi.policy().then((p) => { setPolicy(p); setDraftPolicy(p); }).catch(handleAuth);
    newsApi.sources().then(setSources).catch(handleAuth);
  }, [handleAuth]);

  const loadSymbolData = useCallback(async () => {
    try {
      const [f, s] = await Promise.all([newsApi.filter(symbol), newsApi.sentiment(symbol)]);
      setFilter(f);
      setSent(s);
    } catch (e) { handleAuth(e); }
  }, [symbol, handleAuth]);

  const loadCalendar = useCallback(async () => {
    try {
      const c = await newsApi.calendar({ impact: calImpact, days_ahead: 7, days_back: 1 });
      setEvents(c.events);
      setCalStatus(c.status);
    } catch (e) { handleAuth(e); }
  }, [calImpact, handleAuth]);

  const loadNews = useCallback(async () => {
    try {
      setNews(await newsApi.list({
        symbol: nf.scope === "symbol" ? symbol : undefined, impact: nf.impact,
        sentiment: nf.sentiment, category: nf.category, hours: 72, limit: 100,
      }));
    } catch (e) { handleAuth(e); }
  }, [nf, symbol, handleAuth]);

  useEffect(() => { loadSymbolData(); const t = setInterval(loadSymbolData, 60000); return () => clearInterval(t); }, [loadSymbolData]);
  useEffect(() => { loadCalendar(); const t = setInterval(loadCalendar, 120000); return () => clearInterval(t); }, [loadCalendar]);
  useEffect(() => { loadNews(); const t = setInterval(loadNews, 60000); return () => clearInterval(t); }, [loadNews]);

  const canOperate = user?.role === "admin" || user?.role === "operator";
  const isAdmin = user?.role === "admin";

  async function run(label: string, fn: () => Promise<unknown>) {
    setBusy(true);
    setMsg(null);
    try {
      await fn();
      setMsg(`${label}: done`);
      await Promise.all([loadNews(), loadCalendar(), loadSymbolData(), newsApi.sources().then(setSources)]);
    } catch (e) {
      if (!handleAuth(e)) setMsg(`${label}: ${e instanceof ApiError ? e.message : "failed"}`);
    } finally {
      setBusy(false);
    }
  }

  const byDay = useMemo(() => {
    const groups: Record<string, EconEvent[]> = {};
    for (const e of events ?? []) {
      const d = new Date(e.event_time).toLocaleDateString(undefined, { weekday: "short", month: "short", day: "2-digit" });
      (groups[d] ??= []).push(e);
    }
    return Object.entries(groups);
  }, [events]);

  const nextHigh = filter?.upcoming_events.find((e) => e.impact === "HIGH");

  function onSymbol(e: FormEvent) {
    e.preventDefault();
    const s = draft.trim().toUpperCase();
    if (s) setSymbol(s);
  }

  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand">
          <div className="brand-mark">AT</div>
          <div>
            <h1>News &amp; Economic Calendar</h1>
            <small>Read-only awareness · nothing here places or blocks orders</small>
          </div>
        </div>
        <div className="topbar-right">
          <Link className="btn ghost" href="/dashboard">← Dashboard</Link>
        </div>
      </header>

      <NotificationsBanner onAuthError={handleAuth} />
      {nextHigh && nextHigh.minutes_until <= 120 && (
        <div className="banner warn" role="alert">
          <strong>HIGH-IMPACT EVENT</strong>
          <span>{nextHigh.currency} {nextHigh.title} {countdown(nextHigh.minutes_until)}
            {nextHigh.policy ? ` · policy: ${ACTION_LABEL[nextHigh.policy.action]} ${nextHigh.policy.minutes_before}m before / ${nextHigh.policy.minutes_after}m after` : ""}</span>
        </div>
      )}
      {calStatus && !calStatus.available && (
        <div className="banner danger" role="alert">
          <strong>CALENDAR UNAVAILABLE.</strong>
          <span>{calStatus.detail}. The news filter fails closed ({policy ? ACTION_LABEL[policy.on_calendar_unavailable] : "…"}) until it loads.</span>
        </div>
      )}

      <div className="grid">
        <section className="panel col-7">
          <div className="panel-head">
            <h2>Trade filter</h2>
            <form onSubmit={onSymbol} className="symbol-form">
              <input className="input mono" value={draft} onChange={(e) => setDraft(e.target.value)} aria-label="Symbol" maxLength={20} style={{ width: 130, padding: "5px 10px" }} />
              <button className="btn ghost">Check</button>
            </form>
          </div>
          <div className="panel-body"><FilterCard f={filter} /></div>
        </section>
        <section className="panel col-5">
          <div className="panel-head"><h2>Sentiment · {symbol} · 24h</h2></div>
          <div className="panel-body"><SentimentGauge s={sent} /></div>
        </section>

        {/* ---- calendar ---- */}
        <section className="panel col-12">
          <div className="panel-head">
            <h2>Economic calendar · next 7 days</h2>
            <div className="row-gap">
              <div className="segmented" role="group" aria-label="Minimum impact">
                {(["HIGH", "MEDIUM", ""] as const).map((v) => (
                  <button key={v || "all"} className={calImpact === v ? "active" : ""} onClick={() => setCalImpact(v)}>
                    {v === "" ? "All" : v === "HIGH" ? "High" : "Medium+"}
                  </button>
                ))}
              </div>
              {canOperate && <button className="btn ghost" disabled={busy} onClick={() => run("Calendar refresh", newsApi.refreshCalendar)}>Refresh</button>}
            </div>
          </div>
          <div className="table-scroll">
            <table className="audit">
              <thead><tr><th>Time</th><th>Cur</th><th>Event</th><th>Impact</th><th>Forecast</th><th>Previous</th><th>Actual</th><th>Policy</th></tr></thead>
              <tbody>
                {byDay.map(([day, evs]) => (
                  <FragmentRows key={day} day={day} evs={evs} policy={policy} />
                ))}
                {events && events.length === 0 && <tr><td colSpan={8} className="muted">No events in range.</td></tr>}
              </tbody>
            </table>
          </div>
          <div className="panel-body" style={{ paddingTop: 8 }}>
            <p className="note" style={{ margin: 0 }}>
              Source: {calStatus?.provider ?? "…"}{calStatus?.last_success_at ? ` · refreshed ${ago(calStatus.last_success_at)}` : ""} · times shown in your local time zone.
            </p>
          </div>
        </section>

        {/* ---- news ---- */}
        <section className="panel col-12">
          <div className="panel-head">
            <h2>News · last 72h</h2>
            <div className="row-gap" style={{ flexWrap: "wrap" }}>
              <select className="input sel" value={nf.scope} onChange={(e) => setNf({ ...nf, scope: e.target.value as "symbol" | "all" })}>
                <option value="symbol">Relevant to {symbol}</option><option value="all">All assets</option>
              </select>
              <select className="input sel" value={nf.impact} onChange={(e) => setNf({ ...nf, impact: e.target.value as Impact | "" })}>
                <option value="">Any impact</option><option value="MEDIUM">Medium+</option><option value="HIGH">High</option>
              </select>
              <select className="input sel" value={nf.sentiment} onChange={(e) => setNf({ ...nf, sentiment: e.target.value })}>
                <option value="">Any sentiment</option><option value="POSITIVE">Positive</option><option value="NEUTRAL">Neutral</option><option value="NEGATIVE">Negative</option>
              </select>
              <select className="input sel" value={nf.category} onChange={(e) => setNf({ ...nf, category: e.target.value })}>
                <option value="">All categories</option>
                {CATEGORIES.map((c) => <option key={c} value={c}>{pretty(c)}</option>)}
              </select>
              {canOperate && <button className="btn ghost" disabled={busy} onClick={() => run("News refresh", newsApi.refreshNews)}>Refresh</button>}
            </div>
          </div>
          <div className="panel-body">
            {msg && <p className="note" style={{ marginTop: 0 }}>{msg}</p>}
            {!news ? <p className="empty">Loading…</p> : news.length === 0 ? <p className="empty">No news matches these filters.</p> : (
              <ul className="news-list">
                {news.map((n) => (
                  <li key={n.id} className={n.impact === "HIGH" ? "hi" : ""}>
                    <div className="news-meta">
                      <span className={`pill ${n.impact === "HIGH" ? "s-DOWN" : n.impact === "MEDIUM" ? "s-DEGRADED" : "s-NOT_CONFIGURED"}`}>{n.impact}</span>
                      <span className={`pill ${n.sentiment === "POSITIVE" ? "s-OK" : n.sentiment === "NEGATIVE" ? "s-DOWN" : "s-NOT_CONFIGURED"}`}>
                        {n.sentiment}{n.sentiment_method === "ai" ? " · AI" : ""}
                      </span>
                      <span className="faint">{n.source} · {pretty(n.category)} · {ago(n.published_at)}</span>
                    </div>
                    <a className="news-title" href={n.url} target="_blank" rel="noopener noreferrer">{n.title}</a>
                    {n.summary && <p className="news-sum">{n.summary}</p>}
                    <div className="news-meta">
                      {n.assets.map((a) => <span key={a} className="chip mono">{a}</span>)}
                      {n.impact_reasons.length > 0 && <span className="faint">why: {n.impact_reasons.map(pretty).join(", ")}</span>}
                      {n.also_reported_by.length > 0 && <span className="faint">also: {n.also_reported_by.map((x) => x.source).join(", ")}</span>}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>

        {/* ---- policy ---- */}
        <section className="panel col-7">
          <div className="panel-head">
            <h2>Event &amp; news policy</h2>
            {isAdmin && draftPolicy && (
              <button className="btn ghost" disabled={busy || JSON.stringify(draftPolicy) === JSON.stringify(policy)}
                onClick={() => run("Policy saved", async () => { const p = await newsApi.savePolicy(draftPolicy); setPolicy(p); setDraftPolicy(p); })}>
                Save
              </button>
            )}
          </div>
          <div className="panel-body">
            {!draftPolicy ? <p className="empty">Loading…</p> : (
              <PolicyEditor p={draftPolicy} onChange={setDraftPolicy} readOnly={!isAdmin} />
            )}
          </div>
        </section>

        {/* ---- sources ---- */}
        <section className="panel col-5">
          <div className="panel-head"><h2>Sources</h2></div>
          <div className="panel-body">
            {!sources ? <p className="empty">Loading…</p> : (
              <table className="mini"><tbody>
                {sources.map((s) => (
                  <tr key={s.id}>
                    <td>{s.name}<div className="faint" style={{ fontSize: 11 }}>{pretty(s.category)}{s.enabled ? "" : " · disabled"}</div></td>
                    <td className="r" style={{ fontSize: 12 }}>
                      {s.last_error ? <span className="neg" title={s.last_error}>failing ×{s.consecutive_failures}</span>
                        : s.last_success_at ? <span className="pos">ok · {ago(s.last_success_at)}</span>
                        : <span className="faint">not fetched</span>}
                    </td>
                  </tr>
                ))}
              </tbody></table>
            )}
            <p className="note">Feeds are fetched every few minutes. Admins can add/disable feeds via the API (see NEWS_ENGINE.md).</p>
          </div>
        </section>
      </div>
    </div>
  );
}

function FragmentRows({ day, evs, policy }: { day: string; evs: EconEvent[]; policy: Policy | null }) {
  return (
    <>
      <tr className="day-row"><td colSpan={8}>{day}</td></tr>
      {evs.map((e) => {
        const r = ruleFor(policy, e);
        const mins = Math.floor((Date.parse(e.event_time) - Date.now()) / 60000);
        return (
          <tr key={e.id} className={mins < 0 ? "past" : ""}>
            <td className="mono">{e.all_day ? "all day" : new Date(e.event_time).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}
              <div className="faint" style={{ fontSize: 11 }}>{countdown(mins)}</div></td>
            <td className="mono">{e.currency}</td>
            <td>{e.title}<div className="faint" style={{ fontSize: 11 }}>{pretty(e.category)}{e.provider === "manual" ? " · manual" : ""}</div></td>
            <td><span className={`pill ${e.impact === "HIGH" ? "s-DOWN" : e.impact === "MEDIUM" ? "s-DEGRADED" : "s-NOT_CONFIGURED"}`}>{e.impact}</span></td>
            <td className="mono">{e.forecast ?? ""}</td>
            <td className="mono muted">{e.previous ?? ""}</td>
            <td className="mono">{e.actual ?? ""}</td>
            <td>{r && r.action !== "IGNORE" ? <span className={`pill ${ACTION_CLASS[r.action]}`}>{ACTION_LABEL[r.action]} −{r.minutes_before}/+{r.minutes_after}m</span> : <span className="faint">—</span>}</td>
          </tr>
        );
      })}
    </>
  );
}

function ActionSelect({ value, onChange, disabled }: { value: PolicyAction; onChange: (a: PolicyAction) => void; disabled: boolean }) {
  return (
    <select className="input sel" value={value} disabled={disabled} onChange={(e) => onChange(e.target.value as PolicyAction)}>
      {ACTIONS.map((a) => <option key={a} value={a}>{ACTION_LABEL[a]}</option>)}
    </select>
  );
}

function Num({ value, onChange, disabled }: { value: number; onChange: (n: number) => void; disabled: boolean }) {
  return <input className="input num mono" type="number" min={0} max={1440} value={value} disabled={disabled}
    onChange={(e) => onChange(Math.max(0, Math.min(1440, Number(e.target.value) || 0)))} />;
}

function PolicyEditor({ p, onChange, readOnly }: { p: Policy; onChange: (p: Policy) => void; readOnly: boolean }) {
  const setCat = (k: string, field: string, v: unknown) =>
    onChange({ ...p, events_by_category: { ...p.events_by_category, [k]: { ...p.events_by_category[k], [field]: v } } });
  const setImp = (k: Impact, field: string, v: unknown) =>
    onChange({ ...p, events_by_impact: { ...p.events_by_impact, [k]: { ...p.events_by_impact[k], [field]: v } } });
  const setNews = (k: Impact, field: string, v: unknown) =>
    onChange({ ...p, news_by_impact: { ...p.news_by_impact, [k]: { ...p.news_by_impact[k], [field]: v } } });
  return (
    <>
      {readOnly && <p className="note" style={{ marginTop: 0 }}>Read-only: an admin can change the policy.</p>}
      <div className="sub">Events by category (minutes before / after)</div>
      <table className="mini policy"><tbody>
        {Object.entries(p.events_by_category).map(([k, r]) => (
          <tr key={k}><td className="mono">{k}</td>
            <td className="r"><ActionSelect value={r.action} disabled={readOnly} onChange={(a) => setCat(k, "action", a)} /></td>
            <td className="r"><Num value={r.minutes_before} disabled={readOnly} onChange={(n) => setCat(k, "minutes_before", n)} /></td>
            <td className="r"><Num value={r.minutes_after} disabled={readOnly} onChange={(n) => setCat(k, "minutes_after", n)} /></td></tr>
        ))}
      </tbody></table>
      <div className="sub">Other events by impact</div>
      <table className="mini policy"><tbody>
        {IMPACTS.map((k) => (
          <tr key={k}><td className="mono">{k}</td>
            <td className="r"><ActionSelect value={p.events_by_impact[k].action} disabled={readOnly} onChange={(a) => setImp(k, "action", a)} /></td>
            <td className="r"><Num value={p.events_by_impact[k].minutes_before} disabled={readOnly} onChange={(n) => setImp(k, "minutes_before", n)} /></td>
            <td className="r"><Num value={p.events_by_impact[k].minutes_after} disabled={readOnly} onChange={(n) => setImp(k, "minutes_after", n)} /></td></tr>
        ))}
      </tbody></table>
      <div className="sub">Relevant news by impact (look-back minutes)</div>
      <table className="mini policy"><tbody>
        {IMPACTS.map((k) => (
          <tr key={k}><td className="mono">{k}</td>
            <td className="r"><ActionSelect value={p.news_by_impact[k].action} disabled={readOnly} onChange={(a) => setNews(k, "action", a)} /></td>
            <td className="r" colSpan={2}><Num value={p.news_by_impact[k].lookback_minutes} disabled={readOnly} onChange={(n) => setNews(k, "lookback_minutes", Math.max(1, n))} /></td></tr>
        ))}
      </tbody></table>
      <div className="sub">Other</div>
      <table className="mini policy"><tbody>
        <tr><td className="muted">Calendar unavailable</td><td className="r"><ActionSelect value={p.on_calendar_unavailable} disabled={readOnly} onChange={(a) => onChange({ ...p, on_calendar_unavailable: a })} /></td></tr>
        <tr><td className="muted">Reduce-risk multiplier</td><td className="r">
          <input className="input num mono" type="number" step={0.05} min={0.05} max={1} value={p.reduce_risk_multiplier} disabled={readOnly}
            onChange={(e) => onChange({ ...p, reduce_risk_multiplier: Math.max(0.05, Math.min(1, Number(e.target.value) || 0.05)) })} /></td></tr>
        <tr><td className="muted">Crypto follows USD events</td><td className="r">
          <input type="checkbox" checked={p.crypto_follows_usd_events} disabled={readOnly}
            onChange={(e) => onChange({ ...p, crypto_follows_usd_events: e.target.checked })} /></td></tr>
      </tbody></table>
    </>
  );
}
