// Typed client for the FastAPI backend. All calls go to same-origin /api/*,
// which Next.js proxies to the backend. Auth rides on the HttpOnly cookie.

export type TradingMode = "BACKTEST" | "PAPER" | "LIVE";
export type EngineState = "STOPPED" | "RUNNING" | "PAUSED" | "HALTED";
export type ComponentStatus = "OK" | "DEGRADED" | "DOWN" | "IDLE" | "NOT_CONFIGURED";

export interface User {
  id: number;
  email: string;
  full_name: string | null;
  role: "admin" | "operator" | "viewer";
  is_active: boolean;
  last_login_at: string | null;
  created_at: string;
}

export interface ComponentHealth {
  name: string;
  status: ComponentStatus;
  detail: string | null;
  latency_ms: number | null;
}

export interface ControlState {
  trading_mode: TradingMode;
  engine_state: EngineState;
  kill_switch_engaged: boolean;
  live_trading_available: boolean;
  execution_enabled: boolean;
  updated_at: string | null;
  updated_by: string | null;
}

export interface SystemStatus {
  control: ControlState;
  health: {
    status: ComponentStatus;
    version: string;
    environment: string;
    timestamp: string;
    components: ComponentHealth[];
  };
}

export interface AuditEntry {
  id: number;
  user_id: number | null;
  action: string;
  details: Record<string, unknown> | null;
  created_at: string;
}

// ---- Market data (Phase 2). Prices/volumes arrive as decimal strings. ----
export interface Candle {
  open_time: string;
  close_time: string;
  open: string;
  high: string;
  low: string;
  close: string;
  volume: string;
  trades: number | null;
  is_closed: boolean;
}

export interface CandleSeries {
  symbol: string;
  timeframe: string;
  provider: string;
  source: "live" | "cache";
  stale: boolean;
  count: number;
  gaps: { after: string; before: string; missing: number }[];
  dropped_invalid: number;
  warning: string | null;
  candles: Candle[];
}

export interface PriceQuote {
  symbol: string;
  price: string;
  as_of: string;
  source: "live" | "cache";
  stale: boolean;
  provider: string;
  warning: string | null;
}

export interface MarketConfig {
  provider: string;
  default_symbols: string[];
  timeframes: string[];
}

// ---- TradingView webhooks (Phase 2) ----
export type WebhookStatus =
  | "ACCEPTED"
  | "DUPLICATE"
  | "REJECTED_AUTH"
  | "REJECTED_INVALID"
  | "REJECTED_STALE";

export interface WebhookEvent {
  id: number;
  source: string;
  status: WebhookStatus;
  reason: string | null;
  symbol: string | null;
  exchange: string | null;
  timeframe: string | null;
  signal: string | null;
  price: string | null;
  strategy: string | null;
  alert_time: string | null;
  source_ip: string | null;
  processed: boolean;
  received_at: string;
}

export interface TradingViewStatus {
  status: ComponentStatus;
  detail: string;
  configured: boolean;
  ip_allowlist_enabled: boolean;
  max_age_seconds: number;
  last_accepted_at: string | null;
  last_event: WebhookEvent | null;
  counts_24h: Record<WebhookStatus, number>;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`/api/v1${path}`, {
      ...init,
      credentials: "same-origin",
      cache: "no-store",
      headers: { "Content-Type": "application/json", ...(init.headers ?? {}) },
    });
  } catch {
    throw new ApiError(0, "network_error", "Cannot reach the backend");
  }
  if (res.status === 204) return undefined as T;
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    const err = body?.error;
    throw new ApiError(res.status, err?.code ?? "error", err?.message ?? `HTTP ${res.status}`);
  }
  return body as T;
}

const post = <T>(path: string, data?: unknown) =>
  request<T>(path, { method: "POST", body: data === undefined ? undefined : JSON.stringify(data) });

export const api = {
  login: (email: string, password: string) =>
    post<{ user: User }>("/auth/login", { email, password }),
  logout: () => post<void>("/auth/logout"),
  me: () => request<User>("/auth/me"),
  status: () => request<SystemStatus>("/system/status"),
  setMode: (mode: TradingMode) => post<ControlState>("/system/control/mode", { mode }),
  start: () => post<ControlState>("/system/control/start"),
  pause: () => post<ControlState>("/system/control/pause"),
  stop: () => post<ControlState>("/system/control/stop"),
  killSwitch: (reason: string) => post<ControlState>("/system/control/kill-switch", { reason }),
  resetKillSwitch: (confirm: string) =>
    post<ControlState>("/system/control/kill-switch/reset", { confirm }),
  auditLogs: (limit = 15) => request<AuditEntry[]>(`/system/audit-logs?limit=${limit}`),

  marketConfig: () => request<MarketConfig>("/market-data/config"),
  latestCandles: (symbol: string, timeframe: string, limit = 120) =>
    request<CandleSeries>(
      `/market-data/candles/latest?${new URLSearchParams({ symbol, timeframe, limit: String(limit) })}`,
    ),
  price: (symbol: string) =>
    request<PriceQuote>(`/market-data/price?${new URLSearchParams({ symbol })}`),

  tradingviewStatus: () => request<TradingViewStatus>("/webhooks/tradingview/status"),
  webhookEvents: (limit = 20) =>
    request<WebhookEvent[]>(`/webhooks/tradingview/events?limit=${limit}`),
};

// ---- Analysis (Phase 3). Rule-based; see ANALYSIS_RULES.md. ----
export type Dir = "bullish" | "bearish";
export interface TimedPrice { price: number; time: string }
export interface StructureEvent {
  kind: "BOS" | "CHOCH" | "MSS";
  break_type: "BOS" | "CHOCH";
  direction: Dir;
  time: string;
  level: number;
  swing_time: string;
  mss: boolean;
  displacement_time: string | null;
}
export interface Take { kind: "sweep" | "run"; time: string }
export interface EqualLevel { price: number; times: string[]; count: number; taken: Take | null }
export interface PeriodLevel { start: string; high: number; low: number; high_taken: Take | null; low_taken: Take | null }
export interface Sweep { side: "buy" | "sell"; level: number; source: string; formed: string; time: string; extreme: number; direction: Dir }
export interface FVGOut {
  direction: Dir; time: string; bottom: number; top: number;
  status: "open" | "partially_filled" | "filled" | "inverted";
  fill_ratio: number; middle_displacement: boolean;
}
export interface IFVGOut { direction: Dir; source_time: string; inverted_time: string; bottom: number; top: number }
export interface BlockOut {
  kind: "order_block" | "breaker_block" | "mitigation_block";
  direction: Dir; candle_time: string; formed_time: string; bottom: number; top: number;
  status: "fresh" | "mitigated" | "failed"; displacement: boolean;
}
export interface DealingRange { high: number; low: number; equilibrium: number; position: number | null; zone: string | null }

export interface Technical {
  insufficient_data?: boolean;
  ema: { ema20: number | null; ema50: number | null; ema200: number | null; alignment: string | null;
         price_vs_ema20: string | null; price_vs_ema50: string | null; price_vs_ema200: string | null };
  rsi: { value: number | null; state: string | null };
  macd: { macd: number | null; signal: number | null; histogram: number | null; recent_cross: string | null };
  atr: { value: number | null; percent: number | null };
  vwap: { anchor: string | null; value: number | null; price_vs: string | null };
  volume: { last: number | null; sma20: number | null; relative: number | null; spike: boolean | null;
            trend: string | null; up_down_ratio: number | null };
  bollinger: { middle: number | null; upper: number | null; lower: number | null; percent_b: number | null;
               bandwidth: number | null; squeeze: boolean | null };
  fibonacci: { leg: { direction: string; start: TimedPrice; end: TimedPrice };
               retracements: Record<string, number>; extensions: Record<string, number> } | null;
  support_resistance: { kind: "support" | "resistance"; price: number; touches: number; last_touch: string }[];
  patterns: { name: string; direction: string; time: string }[];
}

export interface Analysis {
  symbol: string;
  timeframe: string;
  as_of: string;
  bars_analyzed: number;
  last_closed_bar: string | null;
  price: number | null;
  technical: Technical;
  data: { source: string; stale: boolean; missing_candles: number; warning: string | null };
  ict: {
    structure: {
      trend: Dir | null;
      last_swing_high: TimedPrice | null;
      last_swing_low: TimedPrice | null;
      swings: { kind: "high" | "low"; price: number; time: string }[];
      events: StructureEvent[];
      displacements: { time: string; direction: Dir; body: number }[];
    };
    liquidity: {
      buy_side: TimedPrice[]; sell_side: TimedPrice[];
      equal_highs: EqualLevel[]; equal_lows: EqualLevel[];
      sweeps: Sweep[];
      previous_day: PeriodLevel | null; previous_week: PeriodLevel | null;
    };
    imbalance: { fvgs: FVGOut[]; ifvgs: IFVGOut[] };
    blocks: { order_block: BlockOut[]; breaker_block: BlockOut[]; mitigation_block: BlockOut[] };
    dealing_range: DealingRange | null;
    ote: { direction: Dir; zone_low: number; zone_high: number; sweet_spot: number; price_inside: boolean | null } | null;
    inducement: { direction: Dir; price: number; time: string; poi_kind: string; poi_bottom: number;
                  poi_top: number; status: string } | null;
    sessions: {
      applicable: boolean; reason?: string;
      active_now: { sessions: string[]; kill_zones: string[] };
      ranges?: { name: string; start: string; high: number; low: number; complete: boolean }[];
      day?: { trading_day: string; midnight_open: number | null; asian_high: number | null; asian_low: number | null;
              amd_phase: string; manipulation_side: string | null; manipulation_time: string | null;
              distribution_direction: string | null; distribution_time: string | null;
              judas_swing: string | null; judas_time: string | null } | null;
    };
  };
}

export interface SetupCheck { name: string; passed: boolean; detail: string }
export interface MTF {
  symbol: string;
  as_of: string;
  price: number | null;
  htf_bias: { bias: Dir | "neutral"; score: number; components: { factor: string; value: string | null; score: number }[];
              daily_zone: string | null };
  intermediate: { timeframe: string; trend: Dir | null; last_event: StructureEvent | null;
                  dealing_range: DealingRange | null; aligned_pois: { order_blocks: BlockOut[]; fvgs: FVGOut[] } };
  ltf_setup: {
    status: "valid" | "forming" | "none" | "unavailable";
    direction: Dir | null;
    reason?: string;
    checks: SetupCheck[];
    reference_levels: { entry_zone: { bottom: number; top: number }; invalidation: number; target: number | null;
                        target_source: string } | null;
    context: { mss_in_kill_zone?: string | null; price_in_1h_ote?: boolean };
    note: string;
  };
  timeframes: { timeframe: string; trend: Dir | null; last_event: StructureEvent | null; zone: string | null;
                ema_alignment: string | null; rsi: number | null; last_closed_bar: string | null;
                data: { source: string; stale: boolean; gaps: number } }[];
  data_warning: string | null;
}

export const analysisApi = {
  single: (symbol: string, timeframe: string) =>
    request<Analysis>(`/analysis/${encodeURIComponent(symbol)}?${new URLSearchParams({ timeframe })}`),
  mtf: (symbol: string) => request<MTF>(`/analysis/${encodeURIComponent(symbol)}/mtf`),
};

// ---- News, calendar, filter, notifications (Phase 4) ----
export type Impact = "LOW" | "MEDIUM" | "HIGH";
export type SentimentLabel = "POSITIVE" | "NEGATIVE" | "NEUTRAL";
export type PolicyAction = "IGNORE" | "REDUCE_RISK" | "ALLOW_WITH_CONFIRMATION" | "BLOCK_NEW_TRADES";

export interface NewsItem {
  id: number;
  title: string;
  source: string;
  url: string;
  published_at: string;
  category: string;
  asset: string | null;
  assets: string[];
  sentiment: SentimentLabel;
  sentiment_score: number;
  sentiment_method: "lexicon" | "ai";
  impact: Impact;
  impact_reasons: string[];
  summary: string | null;
  ai_model: string | null;
  ai_confidence: number | null;
  also_reported_by: { source: string; url: string; published_at: string }[];
}

export interface SentimentSummary {
  label: SentimentLabel;
  score: number | null;
  items: number;
  counts: Record<SentimentLabel, number>;
  assets: string[] | null;
  window_hours: number;
  high_impact: number;
}

export interface EconEvent {
  id: number;
  provider: string;
  title: string;
  currency: string;
  category: string;
  impact: Impact;
  event_time: string;
  all_day: boolean;
  forecast: string | null;
  previous: string | null;
  actual: string | null;
}

export interface WindowRule { action: PolicyAction; minutes_before: number; minutes_after: number }
export interface NewsRule { action: PolicyAction; lookback_minutes: number }
export interface Policy {
  events_by_category: Record<string, WindowRule>;
  events_by_impact: Record<Impact, WindowRule>;
  news_by_impact: Record<Impact, NewsRule>;
  on_calendar_unavailable: PolicyAction;
  reduce_risk_multiplier: number;
  crypto_follows_usd_events: boolean;
}

export interface FilterTrigger {
  type: "economic_event" | "news" | "calendar_unavailable";
  action: PolicyAction;
  reason: string;
  event?: EconEvent & { minutes_until: number };
  news?: { id: number; title: string; source: string; url: string; published_at: string; impact: Impact };
}

export interface FilterResult {
  symbol: string;
  evaluated_at: string;
  relevant_assets: string[];
  decision: PolicyAction;
  automatic_entry_allowed: boolean;
  requires_confirmation: boolean;
  risk_multiplier: number;
  triggers: FilterTrigger[];
  upcoming_events: (EconEvent & { minutes_until: number; policy?: WindowRule })[];
  calendar: { available: boolean; detail: string };
  note: string;
}

export interface NewsSource {
  id: number; name: string; url: string; category: string; default_assets: string[]; enabled: boolean;
  last_fetched_at: string | null; last_success_at: string | null; last_error: string | null;
  consecutive_failures: number; items_total: number;
}

export interface AppNotification {
  id: number; kind: "BREAKING_NEWS" | "UPCOMING_EVENT"; severity: "INFO" | "WARNING" | "CRITICAL";
  title: string; body: string | null; payload: Record<string, unknown> | null;
  created_at: string; acknowledged_at: string | null;
}

const qs = (o: Record<string, string | number | undefined | null>) =>
  new URLSearchParams(Object.entries(o).filter(([, v]) => v !== undefined && v !== null && v !== "")
    .map(([k, v]) => [k, String(v)])).toString();

export const newsApi = {
  list: (o: { symbol?: string; asset?: string; impact?: Impact | ""; sentiment?: string; category?: string; hours?: number; limit?: number }) =>
    request<NewsItem[]>(`/news?${qs(o)}`),
  sentiment: (symbol: string) => request<SentimentSummary>(`/news/sentiment?${qs({ symbol })}`),
  filter: (symbol: string) => request<FilterResult>(`/news/filter?${qs({ symbol })}`),
  calendar: (o: { impact?: Impact | ""; days_ahead?: number; days_back?: number }) =>
    request<{ events: EconEvent[]; status: { available: boolean; detail: string; provider: string; last_success_at?: string; last_error?: string | null } }>(`/calendar?${qs(o)}`),
  sources: () => request<NewsSource[]>("/news/sources"),
  policy: () => request<Policy>("/news/policy"),
  savePolicy: (p: Policy) => request<Policy>("/news/policy", { method: "PUT", body: JSON.stringify(p) }),
  refreshNews: () => request<{ sources: { source: string; new: number; error: string | null }[] }>("/news/refresh", { method: "POST" }),
  refreshCalendar: () => request<{ stored: number; error: string | null }>("/calendar/refresh", { method: "POST" }),
  notifications: (unacknowledged = true) => request<AppNotification[]>(`/notifications?${qs({ unacknowledged: String(unacknowledged) })}`),
  acknowledge: (id: number) => request<AppNotification>(`/notifications/${id}/acknowledge`, { method: "POST" }),
};
