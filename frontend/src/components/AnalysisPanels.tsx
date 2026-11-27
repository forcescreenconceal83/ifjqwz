"use client";

import { useEffect, useState } from "react";
import { fmtPrice } from "@/components/CandleChart";
import { ApiError, analysisApi, type Analysis, type MTF, type Take } from "@/lib/api";

const SINGLE_POLL_MS = 30000;
const MTF_POLL_MS = 60000;

const p = (x: number | null | undefined) => (x == null ? "—" : fmtPrice(x));
const t = (iso: string | null | undefined) =>
  iso
    ? new Date(iso).toLocaleString(undefined, { month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit" })
    : "—";
const pretty = (s: string | null | undefined) => (s ? s.replaceAll("_", " ") : "—");
const dirCls = (d: string | null | undefined) =>
  d === "bullish" ? "pos" : d === "bearish" ? "neg" : "muted";

function TakeTag({ take }: { take: Take | null }) {
  if (!take) return <span className="faint">intact</span>;
  return <span className={take.kind === "sweep" ? "pos" : "muted"}>{take.kind} {t(take.time)}</span>;
}

export default function AnalysisPanels({
  symbol,
  timeframe,
  onAuthError,
  onAnalysis,
}: {
  symbol: string | null;
  timeframe: string | null;
  onAuthError: (e: unknown) => boolean;
  onAnalysis: (a: Analysis | null) => void;
}) {
  const [a, setA] = useState<Analysis | null>(null);
  const [mtf, setMtf] = useState<MTF | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [mtfError, setMtfError] = useState<string | null>(null);

  useEffect(() => {
    if (!symbol || !timeframe) return;
    let alive = true;
    const load = async () => {
      try {
        const res = await analysisApi.single(symbol, timeframe);
        if (!alive) return;
        setA(res);
        onAnalysis(res);
        setError(null);
      } catch (e) {
        if (!alive || onAuthError(e)) return;
        setError(e instanceof ApiError ? e.message : "Analysis unavailable");
        setA(null);
        onAnalysis(null);
      }
    };
    setA(null);
    load();
    const id = setInterval(load, SINGLE_POLL_MS);
    return () => { alive = false; clearInterval(id); };
  }, [symbol, timeframe, onAuthError, onAnalysis]);

  useEffect(() => {
    if (!symbol) return;
    let alive = true;
    const load = async () => {
      try {
        const res = await analysisApi.mtf(symbol);
        if (!alive) return;
        setMtf(res);
        setMtfError(null);
      } catch (e) {
        if (!alive || onAuthError(e)) return;
        setMtfError(e instanceof ApiError ? e.message : "Multi-timeframe analysis unavailable");
        setMtf(null);
      }
    };
    setMtf(null);
    load();
    const id = setInterval(load, MTF_POLL_MS);
    return () => { alive = false; clearInterval(id); };
  }, [symbol, onAuthError]);

  const setup = mtf?.ltf_setup;
  const ict = a?.ict;
  const tech = a?.technical;

  return (
    <>
      {/* ---- HTF bias + timeframe ladder ---- */}
      <section className="panel col-5">
        <div className="panel-head">
          <h2>HTF Bias · {symbol ?? "—"}</h2>
          {mtf && <span className={`pill s-${mtf.htf_bias.bias}`}>{mtf.htf_bias.bias.toUpperCase()}</span>}
        </div>
        <div className="panel-body">
          {mtfError && <div className="error">{mtfError}</div>}
          {!mtf && !mtfError && <p className="empty">Analysing 1D → 5m…</p>}
          {mtf && (
            <>
              <div className="row-gap" style={{ alignItems: "baseline" }}>
                <span className={`bias-big ${dirCls(mtf.htf_bias.bias)}`}>{mtf.htf_bias.bias.toUpperCase()}</span>
                <span className="faint mono">score {mtf.htf_bias.score > 0 ? "+" : ""}{mtf.htf_bias.score} (±2 needed)</span>
              </div>
              <table className="mini" style={{ marginTop: 10 }}>
                <tbody>
                  {mtf.htf_bias.components.map((c) => (
                    <tr key={c.factor}>
                      <td className="muted">{c.factor}</td>
                      <td className={dirCls(c.value === "above" ? "bullish" : c.value === "below" ? "bearish" : c.value)}>{pretty(c.value)}</td>
                      <td className="r mono">{c.score > 0 ? "+" : ""}{c.score}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="sub">Timeframe ladder</div>
              <table className="mini">
                <thead><tr><th>TF</th><th>Trend</th><th>Last break</th><th>Zone</th><th className="r">RSI</th></tr></thead>
                <tbody>
                  {mtf.timeframes.map((tf) => (
                    <tr key={tf.timeframe}>
                      <td className="mono">{tf.timeframe}{tf.data.stale ? " ⚠" : ""}</td>
                      <td className={dirCls(tf.trend)}>{pretty(tf.trend)}</td>
                      <td className="mono">{tf.last_event ? <span className={dirCls(tf.last_event.direction)}>{tf.last_event.kind}</span> : "—"}
                        <span className="faint"> {tf.last_event ? t(tf.last_event.time) : ""}</span></td>
                      <td>{pretty(tf.zone)}</td>
                      <td className="r mono">{tf.rsi ?? "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {mtf.data_warning && <div className="banner" style={{ marginTop: 10 }}>{mtf.data_warning}</div>}
            </>
          )}
        </div>
      </section>

      {/* ---- ICT setup checklist ---- */}
      <section className="panel col-7">
        <div className="panel-head">
          <h2>ICT Setup · 1D → 4H → 1H → 15m → 5m</h2>
          {setup && <span className={`pill s-${setup.status}`}>{setup.status.toUpperCase()}{setup.direction ? ` · ${setup.direction}` : ""}</span>}
        </div>
        <div className="panel-body">
          {!setup && <p className="empty">Waiting for multi-timeframe analysis…</p>}
          {setup?.status === "unavailable" && <p className="muted">{setup.reason}</p>}
          {setup && setup.checks.length > 0 && (
            <ul className="checklist">
              {setup.checks.map((c) => (
                <li key={c.name}>
                  <span className={`mark ${c.passed ? "ok" : "no"}`}>{c.passed ? "✓" : "✗"}</span>
                  <span className="cname">{c.name}</span>
                  <span className="cdetail">{c.detail}</span>
                </li>
              ))}
            </ul>
          )}
          {setup?.reference_levels && (
            <>
              <div className="sub">Reference levels (descriptive only)</div>
              <table className="mini"><tbody>
                <tr><td className="muted">Entry zone</td><td className="r mono">{p(setup.reference_levels.entry_zone.bottom)} – {p(setup.reference_levels.entry_zone.top)}</td></tr>
                <tr><td className="muted">Invalidation</td><td className="r mono">{p(setup.reference_levels.invalidation)}</td></tr>
                <tr><td className="muted">Target ({setup.reference_levels.target_source})</td><td className="r mono">{p(setup.reference_levels.target)}</td></tr>
              </tbody></table>
            </>
          )}
          {setup && (
            <p className="note">
              {setup.context.mss_in_kill_zone !== undefined && <>MSS in kill zone: {pretty(setup.context.mss_in_kill_zone) || "no"} · </>}
              {setup.context.price_in_1h_ote !== undefined && <>Price in 1H OTE: {setup.context.price_in_1h_ote ? "yes" : "no"} · </>}
              {setup.note}
            </p>
          )}
        </div>
      </section>

      {error && (
        <section className="panel col-12"><div className="panel-body"><div className="error">{error}</div></div></section>
      )}

      {/* ---- Market structure ---- */}
      <section className="panel col-4">
        <div className="panel-head">
          <h2>Market Structure · {a?.timeframe ?? timeframe ?? ""}</h2>
          {ict && <span className={`pill s-${ict.structure.trend ?? "neutral"}`}>{(ict.structure.trend ?? "no trend").toUpperCase()}</span>}
        </div>
        <div className="panel-body">
          {!ict ? <p className="empty">Loading…</p> : (
            <>
              <table className="mini"><tbody>
                <tr><td className="muted">Last swing high</td><td className="r mono">{p(ict.structure.last_swing_high?.price)}</td></tr>
                <tr><td className="muted">Last swing low</td><td className="r mono">{p(ict.structure.last_swing_low?.price)}</td></tr>
                <tr><td className="muted">Dealing range</td><td className="r mono">{ict.dealing_range ? `${p(ict.dealing_range.low)} – ${p(ict.dealing_range.high)}` : "—"}</td></tr>
                <tr><td className="muted">Premium / discount</td><td className="r">{ict.dealing_range ? `${pretty(ict.dealing_range.zone)} (${Math.round((ict.dealing_range.position ?? 0) * 100)}%)` : "—"}</td></tr>
                <tr><td className="muted">OTE {ict.ote ? `(${ict.ote.direction})` : ""}</td><td className="r mono">{ict.ote ? `${p(ict.ote.zone_low)} – ${p(ict.ote.zone_high)}${ict.ote.price_inside ? " · in" : ""}` : "no trend"}</td></tr>
                <tr><td className="muted">Inducement</td><td className="r mono">{ict.inducement ? `${p(ict.inducement.price)} · ${ict.inducement.status}` : "—"}</td></tr>
              </tbody></table>
              <div className="sub">Recent breaks</div>
              {ict.structure.events.length === 0 ? <p className="empty">None in the last 150 bars.</p> : (
                <table className="mini"><tbody>
                  {[...ict.structure.events].reverse().slice(0, 5).map((e) => (
                    <tr key={e.time + e.kind}>
                      <td className={`mono ${dirCls(e.direction)}`}>{e.kind}</td>
                      <td className="mono">{p(e.level)}</td>
                      <td className="r faint">{t(e.time)}</td>
                    </tr>
                  ))}
                </tbody></table>
              )}
              <p className="note">{ict.structure.displacements.length} displacement candle(s) recently.</p>
            </>
          )}
        </div>
      </section>

      {/* ---- Liquidity ---- */}
      <section className="panel col-4">
        <div className="panel-head"><h2>Liquidity</h2></div>
        <div className="panel-body">
          {!ict ? <p className="empty">Loading…</p> : (
            <>
              <table className="mini"><tbody>
                <tr><td className="muted">Buy-side (resting)</td><td className="r mono">{ict.liquidity.buy_side.slice(0, 3).map((l) => p(l.price)).join(" · ") || "—"}</td></tr>
                <tr><td className="muted">Sell-side (resting)</td><td className="r mono">{ict.liquidity.sell_side.slice(0, 3).map((l) => p(l.price)).join(" · ") || "—"}</td></tr>
                <tr><td className="muted">Equal highs (resting)</td><td className="r mono">{ict.liquidity.equal_highs.filter((e) => !e.taken).map((e) => `${p(e.price)}×${e.count}`).join(" · ") || "—"}</td></tr>
                <tr><td className="muted">Equal lows (resting)</td><td className="r mono">{ict.liquidity.equal_lows.filter((e) => !e.taken).map((e) => `${p(e.price)}×${e.count}`).join(" · ") || "—"}</td></tr>
              </tbody></table>
              <div className="sub">Previous day / week</div>
              <table className="mini"><tbody>
                {([["PDH", ict.liquidity.previous_day?.high, ict.liquidity.previous_day?.high_taken],
                   ["PDL", ict.liquidity.previous_day?.low, ict.liquidity.previous_day?.low_taken],
                   ["PWH", ict.liquidity.previous_week?.high, ict.liquidity.previous_week?.high_taken],
                   ["PWL", ict.liquidity.previous_week?.low, ict.liquidity.previous_week?.low_taken]] as const).map(([k, v, tk]) => (
                  <tr key={k}><td className="mono muted">{k}</td><td className="mono">{p(v)}</td>
                    <td className="r">{v == null ? <span className="faint">n/a on this TF</span> : <TakeTag take={tk ?? null} />}</td></tr>
                ))}
              </tbody></table>
              <div className="sub">Recent sweeps</div>
              {ict.liquidity.sweeps.length === 0 ? <p className="empty">None recently.</p> : (
                <table className="mini"><tbody>
                  {[...ict.liquidity.sweeps].reverse().slice(0, 4).map((s) => (
                    <tr key={s.time + s.source + s.level}>
                      <td className={dirCls(s.direction)}>{s.side === "buy" ? "BSL" : "SSL"} swept</td>
                      <td className="mono">{p(s.level)} <span className="faint">{pretty(s.source)}</span></td>
                      <td className="r faint">{t(s.time)}</td>
                    </tr>
                  ))}
                </tbody></table>
              )}
            </>
          )}
        </div>
      </section>

      {/* ---- FVG & blocks ---- */}
      <section className="panel col-4">
        <div className="panel-head"><h2>FVG & Order Blocks</h2></div>
        <div className="panel-body">
          {!ict ? <p className="empty">Loading…</p> : (
            <>
              <div className="sub">Fair value gaps (active, nearest)</div>
              {ict.imbalance.fvgs.length === 0 ? <p className="empty">None active.</p> : (
                <table className="mini"><tbody>
                  {ict.imbalance.fvgs.slice(0, 4).map((f) => (
                    <tr key={f.time + f.direction}>
                      <td className={dirCls(f.direction)}>{f.direction === "bullish" ? "Bull" : "Bear"}</td>
                      <td className="mono">{p(f.bottom)} – {p(f.top)}</td>
                      <td className="r faint">{f.status === "open" ? "open" : `${Math.round(f.fill_ratio * 100)}% filled`}</td>
                    </tr>
                  ))}
                </tbody></table>
              )}
              {ict.imbalance.ifvgs.length > 0 && (
                <>
                  <div className="sub">Inverse FVGs</div>
                  <table className="mini"><tbody>
                    {ict.imbalance.ifvgs.slice(0, 3).map((f) => (
                      <tr key={f.inverted_time}><td className={dirCls(f.direction)}>{f.direction === "bullish" ? "Bull" : "Bear"} IFVG</td>
                        <td className="mono">{p(f.bottom)} – {p(f.top)}</td><td className="r faint">{t(f.inverted_time)}</td></tr>
                    ))}
                  </tbody></table>
                </>
              )}
              {(["order_block", "breaker_block", "mitigation_block"] as const).map((k) => (
                <div key={k}>
                  <div className="sub">{pretty(k)}s</div>
                  {ict.blocks[k].length === 0 ? <p className="empty">None active.</p> : (
                    <table className="mini"><tbody>
                      {ict.blocks[k].slice(0, 3).map((b) => (
                        <tr key={b.candle_time + b.kind}>
                          <td className={dirCls(b.direction)}>{b.direction === "bullish" ? "Bull" : "Bear"}</td>
                          <td className="mono">{p(b.bottom)} – {p(b.top)}</td>
                          <td className="r faint">{b.status}</td>
                        </tr>
                      ))}
                    </tbody></table>
                  )}
                </div>
              ))}
            </>
          )}
        </div>
      </section>

      {/* ---- Sessions ---- */}
      <section className="panel col-5">
        <div className="panel-head"><h2>Sessions · Kill Zones · AMD</h2></div>
        <div className="panel-body">
          {!ict ? <p className="empty">Loading…</p> : (
            <>
              <table className="mini"><tbody>
                <tr><td className="muted">Active session</td><td className="r">{ict.sessions.active_now.sessions.map(pretty).join(", ") || "none"}</td></tr>
                <tr><td className="muted">Active kill zone</td><td className="r">{ict.sessions.active_now.kill_zones.map(pretty).join(", ") || "none"}</td></tr>
              </tbody></table>
              {!ict.sessions.applicable ? (
                <p className="note">Session ranges, AMD and Judas swing {ict.sessions.reason}. Pick 1h or lower.</p>
              ) : ict.sessions.day && (
                <>
                  <div className="sub">Trading day {ict.sessions.day.trading_day} (NY)</div>
                  <table className="mini"><tbody>
                    <tr><td className="muted">Midnight open</td><td className="r mono">{p(ict.sessions.day.midnight_open)}</td></tr>
                    <tr><td className="muted">Asian range</td><td className="r mono">{p(ict.sessions.day.asian_low)} – {p(ict.sessions.day.asian_high)}</td></tr>
                    <tr><td className="muted">AMD phase</td><td className="r">{pretty(ict.sessions.day.amd_phase)}
                      {ict.sessions.day.manipulation_side ? ` · raided ${ict.sessions.day.manipulation_side}` : ""}
                      {ict.sessions.day.distribution_direction ? ` · ${ict.sessions.day.distribution_direction}` : ""}</td></tr>
                    <tr><td className="muted">Judas swing</td><td className={`r ${dirCls(ict.sessions.day.judas_swing)}`}>{ict.sessions.day.judas_swing ? `${ict.sessions.day.judas_swing} · ${t(ict.sessions.day.judas_time)}` : "none"}</td></tr>
                  </tbody></table>
                </>
              )}
              {ict.sessions.ranges && ict.sessions.ranges.length > 0 && (
                <>
                  <div className="sub">Latest session ranges</div>
                  <table className="mini"><tbody>
                    {ict.sessions.ranges.map((r) => (
                      <tr key={r.name}><td className="muted">{pretty(r.name)}</td>
                        <td className="mono">{p(r.low)} – {p(r.high)}</td>
                        <td className="r faint">{r.complete ? t(r.start) : "in progress"}</td></tr>
                    ))}
                  </tbody></table>
                </>
              )}
            </>
          )}
        </div>
      </section>

      {/* ---- Technical indicators ---- */}
      <section className="panel col-7">
        <div className="panel-head">
          <h2>Technical Indicators · {a?.timeframe ?? ""}</h2>
          {a?.data.stale && <span className="pill s-DEGRADED">STALE DATA</span>}
        </div>
        <div className="panel-body">
          {!tech ? <p className="empty">Loading…</p> : tech.insufficient_data ? <p className="empty">Not enough closed bars yet.</p> : (
            <div className="grid" style={{ gap: 16 }}>
              <div className="col-6">
                <table className="mini"><tbody>
                  <tr><td className="muted">EMA 20 / 50 / 200</td><td className="r mono">{p(tech.ema.ema20)} / {p(tech.ema.ema50)} / {p(tech.ema.ema200)}</td></tr>
                  <tr><td className="muted">EMA alignment</td><td className={`r ${dirCls(tech.ema.alignment)}`}>{pretty(tech.ema.alignment)}</td></tr>
                  <tr><td className="muted">RSI 14</td><td className="r mono">{tech.rsi.value ?? "—"} <span className="faint">{tech.rsi.state}</span></td></tr>
                  <tr><td className="muted">MACD / signal</td><td className="r mono">{p(tech.macd.macd)} / {p(tech.macd.signal)}{tech.macd.recent_cross ? ` · ${tech.macd.recent_cross} cross` : ""}</td></tr>
                  <tr><td className="muted">ATR 14</td><td className="r mono">{p(tech.atr.value)} <span className="faint">{tech.atr.percent}%</span></td></tr>
                  <tr><td className="muted">VWAP ({tech.vwap.anchor ?? "n/a"})</td><td className="r mono">{p(tech.vwap.value)} <span className="faint">{tech.vwap.price_vs ? `price ${tech.vwap.price_vs}` : ""}</span></td></tr>
                  <tr><td className="muted">Bollinger 20,2</td><td className="r mono">{p(tech.bollinger.lower)} – {p(tech.bollinger.upper)}{tech.bollinger.squeeze ? " · squeeze" : ""}</td></tr>
                  <tr><td className="muted">Volume</td><td className="r mono">{tech.volume.relative != null ? `${tech.volume.relative.toFixed(2)}× avg` : "—"}{tech.volume.spike ? " · spike" : ""} <span className="faint">{tech.volume.trend}</span></td></tr>
                </tbody></table>
              </div>
              <div className="col-6">
                {tech.fibonacci && (
                  <>
                    <div className="sub">Fibonacci ({tech.fibonacci.leg.direction} leg {p(tech.fibonacci.leg.start.price)} → {p(tech.fibonacci.leg.end.price)})</div>
                    <table className="mini"><tbody>
                      {Object.entries(tech.fibonacci.retracements).map(([k, v]) => (
                        <tr key={k}><td className="muted mono">{k}</td><td className="r mono">{p(v)}</td></tr>
                      ))}
                    </tbody></table>
                  </>
                )}
                <div className="sub">Support / resistance (≥2 touches)</div>
                {tech.support_resistance.length === 0 ? <p className="empty">None qualifying.</p> : (
                  <table className="mini"><tbody>
                    {tech.support_resistance.map((s) => (
                      <tr key={s.kind + s.price}><td className={s.kind === "support" ? "pos" : "neg"}>{s.kind}</td>
                        <td className="mono">{p(s.price)}</td><td className="r faint">{s.touches} touches</td></tr>
                    ))}
                  </tbody></table>
                )}
                <div className="sub">Candlestick patterns (last 5 bars)</div>
                {tech.patterns.length === 0 ? <p className="empty">None.</p> : (
                  <table className="mini"><tbody>
                    {[...tech.patterns].reverse().map((pt) => (
                      <tr key={pt.time + pt.name}><td className={dirCls(pt.direction)}>{pretty(pt.name)}</td>
                        <td className="r faint">{t(pt.time)}</td></tr>
                    ))}
                  </tbody></table>
                )}
              </div>
            </div>
          )}
          <p className="note">Rule-based analysis of closed bars only. Detection rules: ANALYSIS_RULES.md. No orders are generated.</p>
        </div>
      </section>
    </>
  );
}
