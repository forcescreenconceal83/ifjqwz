// 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import CandleChart, { fmtPrice, type ChartOverlays } from "@/components/CandleChart";
import {
  ApiError,
  api,
  type Analysis,
  type CandleSeries,
  type MarketConfig,
  type PriceQuote,
} from "@/lib/api";

type Layer = "structure" | "liquidity" | "fvg" | "blocks";
const LAYERS: { key: Layer; label: string }[] = [
  { key: "structure", label: "Structure" },
  { key: "liquidity", label: "Liquidity" },
  { key: "fvg", label: "FVG / IFVG" },
  { key: "blocks", label: "Order blocks" },
];

function buildOverlays(a: Analysis, on: Record<Layer, boolean>, windowStart: string | null): ChartOverlays {
  const out: Required<ChartOverlays> = { zones: [], levels: [], markers: [] };
  const ict = a.ict;
  const start = windowStart ? Date.parse(windowStart) : -Infinity;
  const visible = (iso: string) => Date.parse(iso) >= start;
  if (on.fvg) {
    for (const f of ict.imbalance.fvgs.filter((x) => visible(x.time)).slice(0, 4)) {
      out.zones.push({ from: f.time, bottom: f.bottom, top: f.top,
        cls: f.direction === "bullish" ? "fvg-bull" : "fvg-bear", label: "FVG" });
    }
    for (const f of ict.imbalance.ifvgs.filter((x) => visible(x.inverted_time)).slice(0, 2)) {
      out.zones.push({ from: f.inverted_time, bottom: f.bottom, top: f.top,
        cls: f.direction === "bullish" ? "fvg-bull" : "fvg-bear", label: "IFVG" });
    }
  }
  if (on.blocks) {
    const tag = { order_block: "OB", breaker_block: "BRK", mitigation_block: "MB" } as const;
    for (const kind of ["order_block", "breaker_block", "mitigation_block"] as const) {
      // Blocks formed inside the visible window, plus the single nearest older one
      // (lists arrive sorted nearest-to-price first).
      const inView = ict.blocks[kind].filter((b) => visible(b.candle_time)).slice(0, 2);
      const older = ict.blocks[kind].find((b) => !visible(b.candle_time));
      for (const b of older ? [...inView, older] : inView) {
        out.zones.push({ from: b.candle_time, bottom: b.bottom, top: b.top,
          cls: b.direction === "bullish" ? "ob-bull" : "ob-bear", label: `${tag[kind]}${b.status === "mitigated" ? " (m)" : ""}` });
      }
    }
  }
  if (on.liquidity) {
    ict.liquidity.buy_side.slice(0, 2).forEach((l) =>
      out.levels.push({ price: l.price, cls: "bsl", label: "BSL", from: l.time }));
    ict.liquidity.sell_side.slice(0, 2).forEach((l) =>
      out.levels.push({ price: l.price, cls: "ssl", label: "SSL", from: l.time }));
    ict.liquidity.equal_highs.filter((e) => !e.taken).forEach((e) =>
      out.levels.push({ price: e.price, cls: "eq", label: `EQH ×${e.count}`, from: e.times[0] }));
    ict.liquidity.equal_lows.filter((e) => !e.taken).forEach((e) =>
      out.levels.push({ price: e.price, cls: "eq", label: `EQL ×${e.count}`, from: e.times[0] }));
    const pd = ict.liquidity.previous_day;
    if (pd) {
      out.levels.push({ price: pd.high, cls: "period", label: "PDH" });
      out.levels.push({ price: pd.low, cls: "period", label: "PDL" });
    }
    const pw = ict.liquidity.previous_week;
    if (pw) {
      out.levels.push({ price: pw.high, cls: "period", label: "PWH" });
      out.levels.push({ price: pw.low, cls: "period", label: "PWL" });
    }
  }
  if (on.structure) {
    for (const e of ict.structure.events) {
      out.markers.push({ time: e.time, price: e.level, cls: e.direction === "bullish" ? "bull" : "bear",
        label: e.kind, below: e.direction === "bearish" });
    }
  }
  return out;
}

const PRICE_POLL_MS = 5000;
const CANDLE_POLL_MS = 15000;
const STORE_KEY = "atp.market.selection";

function loadSelection(): { symbol?: string; timeframe?: string } {
  try {
    return JSON.parse(localStorage.getItem(STORE_KEY) ?? "{}");
  } catch {
    return {};
  }
}

function saveSelection(symbol: string, timeframe: string) {
  try {
    localStorage.setItem(STORE_KEY, JSON.stringify({ symbol, timeframe }));
  } catch {
    /* storage unavailable: selection just won't persist */
  }
}

function ago(iso: string) {
  const s = Math.max(0, Math.round((Date.now() - Date.parse(iso)) / 1000));
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  return `${Math.round(s / 3600)}h ago`;
}

export default function MarketPanel({
  onAuthError,
  onSelectionChange,
  analysis,
}: {
  onAuthError: (e: unknown) => boolean;
  onSelectionChange?: (symbol: string, timeframe: string) => void;
  analysis?: Analysis | null;
}) {
  const [layers, setLayers] = useState<Record<Layer, boolean>>({
    structure: true, liquidity: true, fvg: true, blocks: true,
  });
  const [config, setConfig] = useState<MarketConfig | null>(null);
  const [symbol, setSymbol] = useState("");
  const [draft, setDraft] = useState("");
  const [timeframe, setTimeframe] = useState("1h");
  const [quote, setQuote] = useState<PriceQuote | null>(null);
  const [series, setSeries] = useState<CandleSeries | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    api.marketConfig().then((c) => {
      setConfig(c);
      const saved = loadSelection();
      const sym = saved.symbol ?? c.default_symbols[0] ?? "BTCUSDT";
      setSymbol(sym);
      setDraft(sym);
      if (saved.timeframe && c.timeframes.includes(saved.timeframe)) setTimeframe(saved.timeframe);
    }).catch((e) => {
      if (!onAuthError(e)) setError(e instanceof ApiError ? e.message : "Market data unavailable");
    });
  }, [onAuthError]);

  const loadCandles = useCallback(async () => {
    if (!symbol) return;
    try {
      const s = await api.latestCandles(symbol, timeframe, 120);
      setSeries(s);
      setError(null);
    } catch (e) {
      if (onAuthError(e)) return;
      setError(e instanceof ApiError ? e.message : "Could not load candles");
      if (e instanceof ApiError && (e.status === 404 || e.status === 422)) setSeries(null);
    } finally {
      setLoading(false);
    }
  }, [symbol, timeframe, onAuthError]);

  const loadPrice = useCallback(async () => {
    if (!symbol) return;
    try {
      setQuote(await api.price(symbol));
    } catch (e) {
      if (onAuthError(e)) return;
      if (e instanceof ApiError && (e.status === 404 || e.status === 422)) setQuote(null);
    }
  }, [symbol, onAuthError]);

  useEffect(() => {
    if (!symbol) return;
    setLoading(true);
    saveSelection(symbol, timeframe);
    onSelectionChange?.(symbol, timeframe);
    loadCandles();
    const t = setInterval(loadCandles, CANDLE_POLL_MS);
    return () => clearInterval(t);
  }, [symbol, timeframe, loadCandles, onSelectionChange]);

  useEffect(() => {
    if (!symbol) return;
    setQuote(null);
    loadPrice();
    const t = setInterval(loadPrice, PRICE_POLL_MS);
    return () => clearInterval(t);
  }, [symbol, loadPrice]);

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    const next = draft.trim().toUpperCase();
    if (next && next !== symbol) {
      setSeries(null);
      setSymbol(next);
    }
  }

  const candles = series?.candles ?? [];
  const first = candles[0];
  const price = quote ? Number(quote.price) : null;
  const change = price != null && first ? ((price - Number(first.open)) / Number(first.open)) * 100 : null;
  const recent = [...candles].reverse().slice(0, 8);
  // Only overlay analysis that belongs to what's on screen.
  const matching = analysis && analysis.symbol === symbol && analysis.timeframe === timeframe
    ? analysis : null;
  const overlays = matching ? buildOverlays(matching, layers, candles[0]?.open_time ?? null) : undefined;

  return (
    <section className="panel col-12">
      <div className="panel-head">
        <h2>Market</h2>
        <div className="row-gap">
          {series && (
            <span className={`pill ${series.source === "live" ? "s-OK" : "s-DEGRADED"}`}>
              {series.source === "live" ? "LIVE DATA" : "CACHED DATA"}
            </span>
          )}
          {series?.stale && <span className="pill s-DEGRADED">STALE</span>}
          {config && <span className="faint mono">{config.provider}</span>}
        </div>
      </div>
      <div className="panel-body">
        <div className="market-toolbar">
          <form onSubmit={onSubmit} className="symbol-form">
            <input
              className="input mono"
              list="symbol-options"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              aria-label="Symbol"
              spellCheck={false}
              maxLength={20}
            />
            <datalist id="symbol-options">
              {config?.default_symbols.map((s) => <option key={s} value={s} />)}
            </datalist>
            <button className="btn" disabled={!draft.trim()}>Load</button>
          </form>
          <div className="segmented" role="group" aria-label="Timeframe">
            {(config?.timeframes ?? []).map((tf) => (
              <button
                key={tf}
                className={tf === timeframe ? "active" : ""}
                onClick={() => setTimeframe(tf)}
                aria-pressed={tf === timeframe}
              >
                {tf}
              </button>
            ))}
          </div>
        </div>

        <div className="quote">
          <div>
            <div className="faint" style={{ fontSize: 12 }}>{symbol || "—"} · current price</div>
            <div className="quote-price mono">{price != null ? fmtPrice(price) : "—"}</div>
          </div>
          {change != null && (
            <div className={`mono ${change >= 0 ? "pos" : "neg"}`}>
              {change >= 0 ? "+" : ""}{change.toFixed(2)}%
              <span className="faint"> over {candles.length} × {timeframe}</span>
            </div>
          )}
          {quote && (
            <div className="faint mono" style={{ fontSize: 12 }}>
              {quote.source === "live" ? "live" : "last cached close"} · {ago(quote.as_of)}
            </div>
          )}
        </div>

        {error && <div className="error" role="alert">{error}</div>}
        {series?.warning && <div className="banner" style={{ marginTop: 12 }}>{series.warning}</div>}
        {series && series.gaps.length > 0 && (
          <p className="note">
            {series.gaps.reduce((n, g) => n + g.missing, 0)} missing candle(s) in this range — shown as gaps, not filled.
          </p>
        )}

        <div style={{ marginTop: 12 }}>
          {loading && !series ? <div className="chart-empty">Loading…</div> : <CandleChart candles={candles} timeframe={timeframe} overlays={overlays} />}
        </div>
        <div className="toggles">
          {LAYERS.map((l) => (
            <label key={l.key} className={`toggle ${layers[l.key] ? "on" : ""}`}>
              <input type="checkbox" checked={layers[l.key]}
                onChange={(e) => setLayers((s) => ({ ...s, [l.key]: e.target.checked }))} />
              {l.label}
            </label>
          ))}
          {!matching && <span className="faint" style={{ fontSize: 12, alignSelf: "center" }}>analysis loading…</span>}
        </div>

        {recent.length > 0 && (
          <table className="audit" style={{ marginTop: 8 }}>
            <thead>
              <tr><th>Open time</th><th>Open</th><th>High</th><th>Low</th><th>Close</th><th>Volume</th><th></th></tr>
            </thead>
            <tbody>
              {recent.map((c) => (
                <tr key={c.open_time}>
                  <td className="mono faint">{new Date(c.open_time).toLocaleString(undefined, { month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit" })}</td>
                  <td className="mono">{fmtPrice(Number(c.open))}</td>
                  <td className="mono">{fmtPrice(Number(c.high))}</td>
                  <td className="mono">{fmtPrice(Number(c.low))}</td>
                  <td className={`mono ${Number(c.close) >= Number(c.open) ? "pos" : "neg"}`}>{fmtPrice(Number(c.close))}</td>
                  <td className="mono muted">{Number(c.volume).toLocaleString(undefined, { maximumFractionDigits: 2 })}</td>
                  <td className="faint">{c.is_closed ? "" : "forming"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </section>
  );
}
