// 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"use client";

import { useCallback, useEffect, useState } from "react";
import {
  ApiError,
  api,
  type Analysis,
  type AuditEntry,
  type ControlState,
  type SystemStatus,
  type TradingMode,
  type User,
} from "@/lib/api";
import AnalysisPanels from "@/components/AnalysisPanels";
import MarketPanel from "@/components/MarketPanel";
import { NewsSummaryPanel, NotificationsBanner } from "@/components/news";
import Link from "next/link";
import WebhookPanels from "@/components/WebhookPanels";

const POLL_MS = 5000;

const COMPONENT_LABELS: Record<string, string> = {
  database: "Database",
  market_data: "Market Data",
  economic_calendar: "Economic Calendar",
  tradingview: "TradingView",
  ai: "AI Engine",
  news: "News Feed",
  broker: "Broker",
};

const MODES: { mode: TradingMode; title: string; hint: string }[] = [
  { mode: "BACKTEST", title: "BACKTEST", hint: "Historical data only" },
  { mode: "PAPER", title: "PAPER", hint: "Simulated, no money" },
  { mode: "LIVE", title: "LIVE", hint: "Real money" },
];

function fmtTime(iso: string | null | undefined) {
  if (!iso) return "—";
  return new Date(iso).toLocaleString(undefined, {
    month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit",
  });
}

function label(status: string) {
  return status.replace("_", " ");
}

export default function DashboardPage() {
  const [user, setUser] = useState<User | null>(null);
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [audit, setAudit] = useState<AuditEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [backendDown, setBackendDown] = useState(false);
  const [busy, setBusy] = useState(false);
  const [modal, setModal] = useState<null | "kill" | "reset">(null);
  const [modalText, setModalText] = useState("");
  const [selection, setSelection] = useState<{ symbol: string; timeframe: string } | null>(null);
  const [analysis, setAnalysis] = useState<Analysis | null>(null);
  const onSelectionChange = useCallback((symbol: string, timeframe: string) => {
    setSelection((cur) => (cur?.symbol === symbol && cur?.timeframe === timeframe ? cur : { symbol, timeframe }));
  }, []);

  const handleAuth = useCallback((err: unknown) => {
    if (err instanceof ApiError && err.status === 401) {
      window.location.href = "/session/clear";
      return true;
    }
    return false;
  }, []);

  const refresh = useCallback(async () => {
    try {
      const s = await api.status();
      setStatus(s);
      setBackendDown(false);
    } catch (err) {
      if (handleAuth(err)) return;
      setBackendDown(true);
    }
  }, [handleAuth]);

  const refreshAudit = useCallback(async (u: User) => {
    if (u.role === "viewer") return;
    try {
      setAudit(await api.auditLogs(12));
    } catch {
      /* non-critical panel */
    }
  }, []);

  useEffect(() => {
    let alive = true;
    api.me().then((u) => {
      if (!alive) return;
      setUser(u);
      refreshAudit(u);
    }).catch(handleAuth);
    refresh();
    const t = setInterval(refresh, POLL_MS);
    return () => { alive = false; clearInterval(t); };
  }, [refresh, refreshAudit, handleAuth]);

  async function act(fn: () => Promise<ControlState>) {
    setBusy(true);
    setError(null);
    try {
      const control = await fn();
      setStatus((s) => (s ? { ...s, control } : s));
      if (user) refreshAudit(user);
    } catch (err) {
      if (!handleAuth(err)) setError(err instanceof ApiError ? err.message : "Request failed");
    } finally {
      setBusy(false);
    }
  }

  async function logout() {
    try { await api.logout(); } catch { /* clear locally regardless */ }
    window.location.href = "/session/clear";
  }

  const c = status?.control;
  const canOperate = user?.role === "admin" || user?.role === "operator";
  const halted = Boolean(c?.kill_switch_engaged);
  const state = c?.engine_state ?? "STOPPED";

  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand">
          <div className="brand-mark">AT</div>
          <div>
            <h1>AI Trading Platform</h1>
            <small>Operator console · Phase 4</small>
          </div>
        </div>
        <div className="topbar-right">
          {status && <span className="faint mono">v{status.health.version} · {status.health.environment}</span>}
          {user && <span className="muted">{user.email} <span className="faint">({user.role})</span></span>}
          <Link className="btn ghost" href="/dashboard/news">News &amp; calendar</Link>
          <button className="btn ghost" onClick={logout}>Log out</button>
        </div>
      </header>

      {halted && (
        <div className="banner danger" role="alert">
          <strong>KILL SWITCH ENGAGED.</strong>
          <span>All engine activity is halted. An admin must reset the kill switch before anything can resume.</span>
        </div>
      )}
      {backendDown && (
        <div className="banner danger" role="alert">
          <strong>Backend unreachable.</strong>
          <span>Showing last known state. Retrying every {POLL_MS / 1000}s.</span>
        </div>
      )}
      <NotificationsBanner onAuthError={handleAuth} />
      <div className="banner">
        <strong>Read-only build.</strong>
        <span>Market data, TradingView alerts, analysis and news are read-only. No strategies, broker connection or order execution exist yet. LIVE mode is locked — nothing trades.</span>
      </div>

      <div className="grid">
        {/* System status */}
        <section className="panel col-5">
          <div className="panel-head">
            <h2>System Status</h2>
            {status && <span className={`pill s-${status.health.status}`}>{label(status.health.status)}</span>}
          </div>
          <div className="panel-body">
            <div className="hero">
              <span className={`state-dot dot-${state}`} />
              <div>
                <div className="faint" style={{ fontSize: 12 }}>Engine</div>
                <div className="state-label mono">{c ? state : "…"}</div>
              </div>
            </div>
            <dl className="kv">
              <dt>Trading mode</dt>
              <dd className="mono">{c?.trading_mode ?? "—"}</dd>
              <dt>Live trading</dt>
              <dd><span className="pill s-DOWN">OFF · LOCKED</span></dd>
              <dt>Order execution</dt>
              <dd><span className="pill s-NOT_CONFIGURED">NOT BUILT</span></dd>
              <dt>Last change</dt>
              <dd className="mono">{fmtTime(c?.updated_at)}{c?.updated_by ? ` · ${c.updated_by}` : ""}</dd>
              <dt>Last check</dt>
              <dd className="mono">{fmtTime(status?.health.timestamp)}</dd>
            </dl>
          </div>
        </section>

        {/* Components */}
        <section className="panel col-7">
          <div className="panel-head"><h2>Components</h2></div>
          <ul className="components">
            {(status?.health.components ?? []).map((comp) => (
              <li key={comp.name}>
                <span className="name">{COMPONENT_LABELS[comp.name] ?? comp.name}</span>
                <span className={`pill s-${comp.status}`}>
                  {label(comp.status)}
                  {comp.latency_ms != null && <span className="faint"> {comp.latency_ms}ms</span>}
                </span>
                {comp.detail && <span className="detail">{comp.detail}</span>}
              </li>
            ))}
            {!status && <li><span className="muted">Loading…</span></li>}
          </ul>
        </section>

        {/* Trading mode */}
        <section className="panel col-5">
          <div className="panel-head"><h2>Trading Mode</h2></div>
          <div className="panel-body">
            <div className="modes">
              {MODES.map(({ mode, title, hint }) => {
                const locked = mode === "LIVE" && !c?.live_trading_available;
                const active = c?.trading_mode === mode;
                return (
                  <button
                    key={mode}
                    className={`mode ${active ? "active" : ""}`}
                    disabled={locked || busy || !canOperate || halted || state !== "STOPPED" || active}
                    onClick={() => act(() => api.setMode(mode))}
                    title={locked ? "LIVE trading is disabled in this phase" : undefined}
                  >
                    {locked && <span className="lock">LOCKED</span>}
                    <b>{title}</b>
                    <span>{hint}</span>
                  </button>
                );
              })}
            </div>
            <p className="note">
              {canOperate ? "Mode can only change while the engine is STOPPED." : "Read-only: operator role required."}
            </p>
          </div>
        </section>

        {/* Engine controls */}
        <section className="panel col-7">
          <div className="panel-head"><h2>Engine Control</h2></div>
          <div className="panel-body">
            <div className="controls">
              <button className="btn start" disabled={busy || !canOperate || halted || state === "RUNNING"}
                onClick={() => act(api.start)}>Start</button>
              <button className="btn pause" disabled={busy || !canOperate || halted || state !== "RUNNING"}
                onClick={() => act(api.pause)}>Pause</button>
              <button className="btn" disabled={busy || !canOperate || halted || state === "STOPPED"}
                onClick={() => act(api.stop)}>Stop</button>
            </div>
            {!halted ? (
              <button className="kill" disabled={busy || !c} onClick={() => { setModal("kill"); setModalText(""); }}>
                KILL SWITCH
              </button>
            ) : (
              <button className="kill" disabled={busy || user?.role !== "admin"}
                onClick={() => { setModal("reset"); setModalText(""); }}>
                {user?.role === "admin" ? "RESET KILL SWITCH" : "HALTED — ADMIN RESET REQUIRED"}
              </button>
            )}
            <p className="note">Any signed-in user can engage the kill switch. Only an admin can reset it.</p>
            {error && <div className="error" role="alert">{error}</div>}
          </div>
        </section>

        {/* Phase 4: news filter + sentiment for the selected symbol */}
        <NewsSummaryPanel symbol={selection?.symbol ?? null} onAuthError={handleAuth} />

        {/* Phase 2: market data + TradingView */}
        <MarketPanel onAuthError={handleAuth} onSelectionChange={onSelectionChange} analysis={analysis} />
        {/* Phase 3: technical + ICT analysis (read-only) */}
        <AnalysisPanels
          symbol={selection?.symbol ?? null}
          timeframe={selection?.timeframe ?? null}
          onAuthError={handleAuth}
          onAnalysis={setAnalysis}
        />
        <WebhookPanels onAuthError={handleAuth} />

        {/* Audit log */}
        {canOperate && (
          <section className="panel col-12">
            <div className="panel-head"><h2>Recent Audit Log</h2></div>
            <table className="audit">
              <thead>
                <tr><th>Time</th><th>Action</th><th>User</th><th>Details</th></tr>
              </thead>
              <tbody>
                {(audit ?? []).map((a) => (
                  <tr key={a.id}>
                    <td className="mono faint">{fmtTime(a.created_at)}</td>
                    <td className="mono">{a.action}</td>
                    <td className="mono muted">{a.user_id ?? "—"}</td>
                    <td className="mono faint">{a.details ? JSON.stringify(a.details) : ""}</td>
                  </tr>
                ))}
                {audit && audit.length === 0 && (
                  <tr><td colSpan={4} className="muted">No entries yet.</td></tr>
                )}
              </tbody>
            </table>
          </section>
        )}
      </div>

      {modal && (
        <div className="overlay" role="dialog" aria-modal="true" onClick={() => !busy && setModal(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            {modal === "kill" ? (
              <>
                <h3>Engage kill switch?</h3>
                <p>This immediately halts the engine. It stays halted until an admin resets it.</p>
                <label className="field">
                  <span>Reason (recorded in the audit log)</span>
                  <input className="input" autoFocus value={modalText}
                    onChange={(e) => setModalText(e.target.value)} maxLength={500} />
                </label>
              </>
            ) : (
              <>
                <h3>Reset kill switch</h3>
                <p>The engine returns to STOPPED. Type <b className="mono">RESET</b> to confirm.</p>
                <input className="input mono" autoFocus value={modalText}
                  onChange={(e) => setModalText(e.target.value)} />
              </>
            )}
            <div className="modal-actions">
              <button className="btn ghost" disabled={busy} onClick={() => setModal(null)}>Cancel</button>
              <button
                className="btn"
                style={{ borderColor: "var(--down)", color: "var(--down)" }}
                disabled={busy || (modal === "kill" ? modalText.trim().length < 3 : modalText !== "RESET")}
                onClick={async () => {
                  const text = modalText.trim();
                  await act(() => (modal === "kill" ? api.killSwitch(text) : api.resetKillSwitch(text)));
                  setModal(null);
                }}
              >
                {modal === "kill" ? "Halt everything" : "Reset"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
