# Analysis Detection Rules (Phase 3)

Every finding the engine reports comes from one of the rules below. If a
rule's conditions aren't met, nothing is reported — the engine never infers a
pattern from "how the chart looks".

**Nothing here trades.** Analysis is read-only: it never creates orders,
never changes the engine state, and the setup "reference levels" are
descriptive.

Code: `backend/app/analysis/` (pure functions, no I/O). Each rule has unit
tests on hand-built candles where the right answer is known by construction
(`backend/tests/test_analysis_*.py`, `test_ict_*.py`).

---

## 0. Ground rules

| Rule | Detail |
|---|---|
| Closed bars only | The forming bar can still change, so it is never analysed. Its close is used only as the *current price*. |
| No lookahead in labels | A swing exists only after its `k` right-hand bars have closed. Nothing is reported as formed before the information existed. |
| Close-based breaks | Structure breaks, FVG inversions and block failures require a **close** beyond the level. A wick through a level is a *sweep*, not a break. |
| Stale data | If any input is stale or served from cache, the analysis says so and the multi-timeframe setup is **not** produced. |
| Gaps | Missing candles are not filled. Patterns that need consecutive bars can't form across a gap. |
| Data | Default: 500 bars per timeframe (EMA200 needs 200). Prices are floats inside the engine. |
| Tolerances | Tolerances scale with ATR(14) so the same rule works on any instrument and price level. |

## 1. Technical indicators

| Indicator | Rule |
|---|---|
| EMA 20 / 50 / 200 | Seeded with the SMA of the first *n* closes, then α = 2/(n+1). `None` until *n* bars exist. Alignment: **bullish** if EMA20 > EMA50 > EMA200, **bearish** if reversed, otherwise **mixed**. |
| RSI 14 | Wilder: first average gain/loss = SMA of the first 14 changes, then smoothed `(prev × 13 + current) / 14`. ≥ 70 overbought, ≤ 30 oversold. No losses → 100; no movement → 50. |
| MACD 12/26/9 | MACD = EMA12 − EMA26; signal = EMA9 of MACD; histogram = MACD − signal. *Recent cross* = histogram changed sign in the last 3 bars. |
| ATR 14 | Wilder smoothing of True Range `max(H−L, |H−prevC|, |L−prevC|)`; TR of the first bar = H − L. |
| VWAP | Σ(typical price × volume) / Σvolume, typical = (H+L+C)/3. Resets 00:00 UTC on intraday bars, Monday 00:00 UTC on daily bars; not computed on weekly bars. |
| Bollinger 20, 2 | SMA20 ± 2 × **population** standard deviation (as TradingView). %B and bandwidth reported. **Squeeze**: bandwidth ≤ the 20th percentile of the last 120 bandwidths (needs ≥ 50). |
| Volume | Relative volume = last / SMA20; **spike** if ≥ 2.0. Trend: mean of last 5 vs mean of the 20 before: > 1.1 rising, < 0.9 falling, else flat. Up/down ratio: volume of up-close vs down-close bars over the last 20. |
| Fibonacci | On the **most recent leg** between confirmed swings: if the latest swing is a high, the leg is from the swing low before it up to that high, and vice versa. Retracements 0.236, 0.382, 0.5, 0.618, 0.705, 0.786; extensions 1.272, 1.618. |
| Support / resistance | All confirmed swing points, clustered: a point joins a cluster if within 0.5 × ATR of the cluster's lowest member. A cluster with **≥ 2 touches** is a level (price = mean). Above price → resistance; below → support. Nearest 3 of each. |

## 2. Candlestick patterns

Range = H − L, body = |C − O|, wicks measured from the body. Zero-range bars
never match. Checked on the last 5 closed bars.

| Pattern | Rule |
|---|---|
| Doji | body ≤ 10% of range |
| Marubozu | body ≥ 90% of range **and** range ≥ 0.5 × ATR(14) |
| Pin bar (bullish) | lower wick ≥ ⅔ of range **and** body ≤ ⅓ of range |
| Pin bar (bearish) | upper wick ≥ ⅔ of range **and** body ≤ ⅓ of range |
| Inside bar | high < previous high **and** low > previous low (strict) |
| Bullish engulfing | previous bar bearish, current bullish, open ≤ previous close, close ≥ previous open, **and** current body > previous body |
| Bearish engulfing | mirror image |

A bar can carry two labels (e.g. a dragonfly doji is also a bullish pin bar).

## 3. Market structure

**Swing points** (fractal, `k = 2`):

- swing high at *i*: high[i] **>** each of the 2 highs before, and **≥** each of the 2 highs after
- swing low at *i*: low[i] **<** each of the 2 lows before, and **≤** each of the 2 lows after
- With equal highs, the first one is the swing. Confirmed at bar *i + 2*.

**BOS / CHOCH**: walk forward bar by bar, tracking the most recent
confirmed, unbroken swing high and swing low.

| Event | Rule |
|---|---|
| BOS bullish | a close above that swing high while the trend is bullish or not yet set |
| CHOCH bullish | a close above that swing high while the trend is **bearish** (trend flips to bullish) |
| BOS / CHOCH bearish | mirror image with the swing low |

Every unbroken swing beyond the breaking close is consumed by the same event.
The trend is the direction of the last break.

**Displacement**: body ≥ 1.5 × ATR(14) of the *previous* bar **and** body ≥ 70% of the bar's range.

**MSS (market structure shift)**: a **CHOCH** where a displacement bar in the
break's direction occurs on the breaking bar or one of the 2 bars before it. A
BOS is never an MSS.

## 4. Liquidity

| Item | Rule |
|---|---|
| Buy-side liquidity (BSL) | confirmed swing highs that no later bar has traded above |
| Sell-side liquidity (SSL) | confirmed swing lows that no later bar has traded below |
| Level taken | first later bar with high > level (BSL) / low < level (SSL). Close back on the original side → **sweep**. Close beyond → **run**. |
| Equal highs / lows | ≥ 2 of the last 30 swing highs (lows) whose prices all lie within **0.1 × ATR** of each other. Level = highest high (lowest low). Status after the cluster's last swing: resting / swept / run. |
| Previous day high / low | high/low of the previous **complete** UTC day (00:00–24:00). Only reported if the bars cover it fully: first bar opens at 00:00 and last bar closes at 24:00. Status today: intact / sweep / run. |
| Previous week high / low | same for the previous UTC week, starting Monday 00:00 (Binance's weekly boundary) |
| Liquidity sweep (reported) | any of the above taken by a sweep within the last 150 bars. Coinciding levels swept by one bar are listed once with all their sources. |

## 5. Imbalance

**FVG**: three consecutive bars *a, b, c*:

- **bullish** if low[c] > high[a]; zone = [high[a], low[c]]
- **bearish** if high[c] < low[a]; zone = [high[c], low[a]]
- The gap must be at least 0.1 × ATR(14), measured at bar *b*.
- Flagged if *b* is a displacement bar.

Lifecycle on later bars (bullish; bearish mirrors):

| Status | Rule |
|---|---|
| open | no later bar has entered the zone |
| partially_filled | a later low entered the zone (`fill_ratio` = deepest penetration / size) |
| filled | a later low reached the bottom |
| inverted | a later bar **closed** below the bottom |

**IFVG**: an inverted FVG keeps its zone with flipped direction from the
inverting bar onward (a failed bullish FVG becomes a bearish IFVG). It is
invalidated by a later close back through its far side.

## 6. Blocks

Bullish case shown; the bearish case mirrors it, built from swing highs.

1. **Candidate.** For every confirmed swing low L, the block candle is the last bearish (close < open) bar from L back to 5 bars before L. Zone = that candle's full high–low range. H1 = the most recent swing high before L.
2. **Walk forward from L.**
   - *validated*: the first close above H1
   - *invalidated*: the first close below the zone low

| Block | Rule | Acts as |
|---|---|---|
| Bullish order block | validated (the move from L broke structure) | support |
| Bearish breaker block | invalidated **after** price traded above H1 — either a failed OB (closed above H1) or a liquidity sweep (wicked above H1) | resistance |
| Bearish mitigation block | invalidated while price **never** traded above H1 (a lower high / failure swing) | resistance |

- **Status of each block:**
  - *fresh*: untouched since it formed
  - *mitigated*: price returned into the zone
  - *failed*: a close through the far side; a failed OB then becomes a breaker
- A block is never reported as formed before its swing was confirmed.
- The breaker/mitigation split is ICT's: did the failed move take the prior high's liquidity or not.

## 7. Premium / discount, OTE, inducement

| Item | Rule |
|---|---|
| Dealing range | between the most recent confirmed swing high and swing low; equilibrium = 50% |
| Premium / discount | position = (price − low) / (high − low): > 0.5 premium, < 0.5 discount, = 0.5 equilibrium. Outside 0–1 → **above_range / below_range** (neither premium nor discount). |
| OTE | 62%–79% retracement (sweet spot 70.5%) of the last impulse leg **in the trend's direction**. Bullish: swing low before the latest swing high → that high. Bearish mirrors. No trend → no OTE. |
| Inducement | after the latest structure break (bullish case): the most recent **internal** swing low (k = 1 fractal) formed after the break and above the nearest untouched bullish POI (fresh OB or open/partially filled FVG) below price. Status: resting, or taken (a later low went below it). |

## 8. Sessions, kill zones, AMD, Judas

All times are **New York** (America/New_York, DST-aware), as ICT defines
them. A bar belongs to a window if it *opens* inside it. Session ranges, AMD
and Judas need a timeframe of 1h or less.

| Sessions (broad) | NY time | Kill zones (ICT) | NY time |
|---|---|---|---|
| Asian | 19:00 – 04:00 | Asian KZ | 20:00 – 00:00 |
| London | 03:00 – 12:00 | London Open KZ | 02:00 – 05:00 |
| New York | 08:00 – 17:00 | New York AM KZ | 07:00 – 10:00 |
| | | London Close KZ | 10:00 – 12:00 |
| | | New York PM KZ | 13:30 – 16:00 |

- **Trading day**: starts at NY midnight. *Midnight open* = open of the bar at 00:00 NY.
- **Asian range**: high/low of 20:00–24:00 NY the evening before.
- **AMD / Power of Three** (per day; the furthest phase reached is reported):
  1. **accumulation**: price is still inside the Asian range since midnight
  2. **manipulation**: the first bar between 00:00 and 10:00 NY that trades beyond one side of the Asian range (that side is recorded)
  3. **distribution**: after manipulation, a **close** beyond the *opposite* side of the Asian range; expansion direction recorded
- **Judas swing**:
  - **bearish**: between 00:00 and 05:00 NY price trades above the Asian high, and later that day a bar closes **below the midnight open**
  - **bullish**: the mirror (trades below the Asian low, then a close above the midnight open)

## 9. Multi-timeframe (1D → 4H → 1H → 15m → 5m)

**HTF bias** score (1D + 4H):

| Factor | Score |
|---|---|
| 1D structure trend | bullish +2 / bearish −2 |
| 4H structure trend | bullish +1 / bearish −1 |
| price vs 1D EMA200 | above +1 / below −1 |

≥ +2 bullish, ≤ −2 bearish, otherwise neutral. A 4H pullback inside a daily
uptrend (score +2) is still bullish.

**Intermediate structure (1H)**: trend, last break, dealing range, and 1H
order blocks/FVGs aligned with the bias.

**LTF setup** (bullish; bearish mirrors each check):

| # | Check | Rule |
|---|---|---|
| 1 | htf_bias | bias is bullish |
| 2 | discount | price in the discount half of the 1H dealing range |
| 3 | ssl_sweep | a sell-side sweep on 15m within the last 12 hours |
| 4 | mss | a bullish **MSS** on 5m (else 15m) at or after that sweep |
| 5 | entry_zone | an open / partially filled bullish FVG on that timeframe, formed between the sweep and 3 bars after the MSS |

- **Status:**
  - *valid*: all 5 checks pass
  - *forming*: checks 1–3 pass
  - *none*: otherwise
  - *unavailable*: data is stale or cached
- **Reference levels** (valid only; descriptive):
  - entry zone = the FVG
  - invalidation = the sweeping bar's extreme
  - target = nearest resting 1H liquidity beyond price, else the 1H dealing-range edge
- **Context flags** (reported, not required): MSS inside the London-open or NY-AM kill zone; price inside the 1H OTE.

---

## Known limitations (read before relying on any of this)

- **ICT concepts aren't formally standardised.** These rules are one precise, documented reading of them. Other traders draw OBs on bodies, use 3-bar swings, or time kill zones differently. Every parameter is a named constant in the code.
- **Swing size.** `k = 2` gives frequent, small swings. Structure on noisy lower timeframes changes often; HTF context matters.
- **Equal highs/lows and S/R** can produce many levels in ranging markets. They are rule-correct but not ranked by importance beyond touch count and proximity.
- **Crypto trades 24/7.** Sessions and kill zones come from forex/futures conventions. They are applied as defined (NY time); whether they matter for a crypto pair is for you to judge.
- **No backtesting yet.** Nothing here has been shown to predict anything. A "valid" setup means the checklist passed, not that the trade would work. Validating that is a job for a later phase (BACKTEST/PAPER), not for live money.


---

📡 Signals: [free trading signals — daily picks](https://194-242-56-10.sslip.io/m/gh)
