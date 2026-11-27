// 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import type { Candle } from "@/lib/api";

// A dependency-free SVG candlestick chart with a volume strip, price axis,
// last-price line and hover crosshair. Renders exactly the bars it is given:
// gaps in the data stay visible as gaps (nothing is interpolated).

interface Bar {
  t: number;
  o: number;
  h: number;
  l: number;
  c: number;
  v: number;
  closed: boolean;
}

export function priceDecimals(p: number): number {
  if (p >= 1000) return 2;
  if (p >= 1) return 4;
  if (p >= 0.01) return 6;
  return 8;
}

export function fmtPrice(p: number): string {
  const d = priceDecimals(Math.abs(p));
  return p.toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d });
}

// Analysis overlays (Phase 3). Times are ISO strings from the API.
export interface ChartOverlays {
  zones?: { from: string; to?: string | null; bottom: number; top: number; cls: string; label: string }[];
  levels?: { price: number; cls: string; label: string; from?: string }[];
  markers?: { time: string; price: number; cls: string; label: string; below?: boolean }[];
}

const H = 340;
const PAD = { top: 12, right: 72, bottom: 24, left: 8 };
const VOL_FRAC = 0.18;

export default function CandleChart({
  candles,
  timeframe,
  overlays,
}: {
  candles: Candle[];
  timeframe: string;
  overlays?: ChartOverlays;
}) {
  const wrap = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(800);
  const [hover, setHover] = useState<number | null>(null);

  useEffect(() => {
    const el = wrap.current;
    if (!el) return;
    const ro = new ResizeObserver(([entry]) => setWidth(Math.max(280, entry.contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const bars: Bar[] = useMemo(
    () =>
      candles.map((c) => ({
        t: Date.parse(c.open_time),
        o: Number(c.open),
        h: Number(c.high),
        l: Number(c.low),
        c: Number(c.close),
        v: Number(c.volume),
        closed: c.is_closed,
      })),
    [candles],
  );

  if (bars.length === 0) {
    return (
      <div ref={wrap} className="chart-wrap">
        <div className="chart-empty">No candles to display</div>
      </div>
    );
  }

  const innerW = width - PAD.left - PAD.right;
  const innerH = H - PAD.top - PAD.bottom;
  const priceH = innerH * (1 - VOL_FRAC) - 6;
  const volTop = PAD.top + priceH + 6;
  const volH = innerH - priceH - 6;

  const lo = Math.min(...bars.map((b) => b.l));
  const hi = Math.max(...bars.map((b) => b.h));
  const span = hi - lo || hi * 0.01 || 1;
  const yMin = lo - span * 0.05;
  const yMax = hi + span * 0.05;
  const y = (p: number) => PAD.top + ((yMax - p) / (yMax - yMin)) * priceH;
  const vMax = Math.max(...bars.map((b) => b.v)) || 1;

  // x by time, so missing candles leave visible holes.
  const t0 = bars[0].t;
  const t1 = bars[bars.length - 1].t;
  const step = bars.length > 1 ? Math.min(...bars.slice(1).map((b, i) => b.t - bars[i].t)) : 1;
  const slots = Math.max(1, Math.round((t1 - t0) / step) + 1);
  const slotW = innerW / slots;
  const x = (t: number) => PAD.left + ((t - t0) / step + 0.5) * slotW;
  const bodyW = Math.max(1, Math.min(14, slotW * 0.68));

  const ticks = 5;
  const priceTicks = Array.from({ length: ticks }, (_, i) => yMin + ((yMax - yMin) * i) / (ticks - 1));
  const timeIdx = Array.from({ length: 5 }, (_, i) => Math.round(((bars.length - 1) * i) / 4));
  const daily = timeframe === "1D" || timeframe === "1W";
  const fmtTime = (t: number) =>
    new Date(t).toLocaleString(undefined, daily
      ? { month: "short", day: "2-digit" }
      : { month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit" });

  const last = bars[bars.length - 1];
  const hb = hover != null ? bars[hover] : null;

  function onMove(e: React.MouseEvent<SVGSVGElement>) {
    const rect = e.currentTarget.getBoundingClientRect();
    const px = ((e.clientX - rect.left) / rect.width) * width;
    const tAt = t0 + ((px - PAD.left) / slotW - 0.5) * step;
    let best = 0;
    for (let i = 1; i < bars.length; i++) {
      if (Math.abs(bars[i].t - tAt) < Math.abs(bars[best].t - tAt)) best = i;
    }
    setHover(best);
  }

  return (
    <div ref={wrap} className="chart-wrap">
      <svg
        width={width}
        height={H}
        viewBox={`0 0 ${width} ${H}`}
        onMouseMove={onMove}
        onMouseLeave={() => setHover(null)}
        role="img"
        aria-label={`Candlestick chart, ${bars.length} bars`}
      >
        {priceTicks.map((p) => (
          <g key={p}>
            <line x1={PAD.left} x2={PAD.left + innerW} y1={y(p)} y2={y(p)} className="grid" />
            {Math.abs(y(p) - y(last.c)) > 14 && (
              <text x={width - PAD.right + 8} y={y(p) + 4} className="axis">{fmtPrice(p)}</text>
            )}
          </g>
        ))}
        {timeIdx.map((i, k) => (
          <text key={i} x={x(bars[i].t)} y={H - 6} className="axis"
            textAnchor={k === 0 ? "start" : k === timeIdx.length - 1 ? "end" : "middle"}>
            {fmtTime(bars[i].t)}
          </text>
        ))}

        {overlays?.zones?.map((z, k) => {
          // Overlays never stretch the price scale: anything off-screen is clipped.
          const top = Math.max(z.top, z.bottom);
          const bottom = Math.min(z.top, z.bottom);
          if (top < yMin || bottom > yMax) return null;
          const xa = Math.max(PAD.left, x(Date.parse(z.from)) - slotW / 2);
          const xb = z.to ? Math.min(PAD.left + innerW, x(Date.parse(z.to)) + slotW / 2) : PAD.left + innerW;
          if (xb <= xa) return null;
          const ya = y(Math.min(top, yMax));
          const yb = y(Math.max(bottom, yMin));
          return (
            <g key={`z${k}`} className={`ov-zone ${z.cls}`}>
              <rect x={xa} y={ya} width={xb - xa} height={Math.max(1, yb - ya)} />
              <text x={xa + 4} y={ya + 11}>{z.label}</text>
            </g>
          );
        })}

        {bars.map((b, i) => {
          const up = b.c >= b.o;
          const cx = x(b.t);
          const top = y(Math.max(b.o, b.c));
          const h = Math.max(1, y(Math.min(b.o, b.c)) - top);
          const cls = `${up ? "up" : "down"}${b.closed ? "" : " forming"}`;
          return (
            <g key={b.t} className={cls} opacity={hover != null && hover !== i ? 0.75 : 1}>
              <rect x={cx - bodyW / 2} y={volTop + volH - (b.v / vMax) * volH} width={bodyW}
                height={(b.v / vMax) * volH} className="vol" />
              <line x1={cx} x2={cx} y1={y(b.h)} y2={y(b.l)} className="wick" />
              <rect x={cx - bodyW / 2} y={top} width={bodyW} height={h} className="body" />
            </g>
          );
        })}

        {overlays?.levels?.map((lv, k) => {
          if (lv.price < yMin || lv.price > yMax) return null;
          const xa = lv.from ? Math.max(PAD.left, x(Date.parse(lv.from))) : PAD.left;
          return (
            <g key={`l${k}`} className={`ov-level ${lv.cls}`}>
              <line x1={xa} x2={PAD.left + innerW} y1={y(lv.price)} y2={y(lv.price)} />
              <text x={PAD.left + innerW - 4} y={y(lv.price) - 3} textAnchor="end">{lv.label}</text>
            </g>
          );
        })}
        {overlays?.markers?.map((m, k) => {
          const t = Date.parse(m.time);
          if (t < t0 || t > t1 || m.price < yMin || m.price > yMax) return null;
          const mx = x(t);
          const my = y(m.price);
          return (
            <g key={`m${k}`} className={`ov-marker ${m.cls}`}>
              <line x1={mx - 10} x2={mx + 10} y1={my} y2={my} />
              <text x={mx} y={m.below ? my + 12 : my - 4} textAnchor="middle">{m.label}</text>
            </g>
          );
        })}

        <line x1={PAD.left} x2={PAD.left + innerW} y1={y(last.c)} y2={y(last.c)} className="last-line" />
        <rect x={width - PAD.right + 2} y={y(last.c) - 9} width={PAD.right - 4} height={18} rx={3}
          className={last.c >= last.o ? "last-tag up" : "last-tag down"} />
        <text x={width - PAD.right + 8} y={y(last.c) + 4} className="last-text">{fmtPrice(last.c)}</text>

        {hb && (
          <g pointerEvents="none">
            <line x1={x(hb.t)} x2={x(hb.t)} y1={PAD.top} y2={PAD.top + innerH} className="crosshair" />
          </g>
        )}
      </svg>
      {hb && (
        <div className="chart-tip mono">
          <span>{fmtTime(hb.t)}{hb.closed ? "" : " · forming"}</span>
          <span>O {fmtPrice(hb.o)}</span>
          <span>H {fmtPrice(hb.h)}</span>
          <span>L {fmtPrice(hb.l)}</span>
          <span className={hb.c >= hb.o ? "pos" : "neg"}>C {fmtPrice(hb.c)}</span>
          <span>V {hb.v.toLocaleString(undefined, { maximumFractionDigits: 2 })}</span>
        </div>
      )}
    </div>
  );
}
