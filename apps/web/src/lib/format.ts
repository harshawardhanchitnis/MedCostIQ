import type { Market } from "./api/types";

/**
 * Locale-native money formatting. There is deliberately NO FX conversion anywhere in MedCostIQ:
 * US figures are always USD from US models/plans, India figures are always INR from India models/plans.
 */
export const MARKET_LOCALE: Record<Market, { locale: string; currency: "USD" | "INR"; symbol: string }> = {
  US: { locale: "en-US", currency: "USD", symbol: "$" },
  IN: { locale: "en-IN", currency: "INR", symbol: "₹" },
};

const cache = new Map<string, Intl.NumberFormat>();
function nf(locale: string, opts: Intl.NumberFormatOptions): Intl.NumberFormat {
  const key = `${locale}|${JSON.stringify(opts)}`;
  let f = cache.get(key);
  if (!f) {
    f = new Intl.NumberFormat(locale, opts);
    cache.set(key, f);
  }
  return f;
}

export interface MoneyOptions {
  /** Use compact notation: `$14.3K` (US) or `₹4.85 L` / `₹1.2 Cr` (India). */
  compact?: boolean;
  /** Fraction digits for the full (non-compact) format. Defaults to 0. */
  decimals?: number;
  /** Render a leading + for positive values (deltas). */
  signed?: boolean;
}

function isFiniteNumber(v: unknown): v is number {
  return typeof v === "number" && Number.isFinite(v);
}

/** Trim trailing zeros from a fixed-decimal string: "4.80" -> "4.8", "12.00" -> "12". */
function trimZeros(s: string): string {
  return s.includes(".") ? s.replace(/\.?0+$/, "") : s;
}

/**
 * Round half away from zero on the shortest decimal form of `value` (what `String(value)` prints), e.g.
 * roundHalfUp(1.005, 2) === 1.01 where `(1.005).toFixed(2)` gives "1.00". This is the rule Intl.NumberFormat uses and
 * the API's core/money.py `round_half_up`, so compact figures match the server's PDFs, exports and copilot text.
 */
export function roundHalfUp(value: number, decimals: number): number {
  if (!isFiniteNumber(value)) return value;
  const [mantissa, exp = "0"] = String(Math.abs(value)).split("e");
  const shifted = Number(`${mantissa}e${Number(exp) + decimals}`);
  const rounded = Number(`${Math.round(shifted)}e${-decimals}`);
  return value < 0 ? -rounded : rounded;
}

/** Fixed-decimal string of `value` rounded half-up, with trailing zeros trimmed. */
function fixed(value: number, decimals: number): string {
  return trimZeros(roundHalfUp(value, decimals).toFixed(decimals));
}

/**
 * Indian compact notation using lakh (1,00,000) and crore (1,00,00,000).
 * 485000 -> "₹4.85 L", 12000000 -> "₹1.2 Cr", 45000 -> "₹45K".
 */
export function formatINRCompact(value: number): string {
  if (!isFiniteNumber(value)) return "—";
  const sign = value < 0 ? "-" : "";
  const abs = Math.abs(value);
  // the unit is chosen after rounding: 99,99,999.6 is "₹1 Cr", not "₹100 L"
  if (abs >= 1e7 || roundHalfUp(abs / 1e5, 2) >= 100) return `${sign}₹${fixed(abs / 1e7, 2)} Cr`;
  if (abs >= 1e5 || roundHalfUp(abs / 1e3, 1) >= 100) return `${sign}₹${fixed(abs / 1e5, 2)} L`;
  if (roundHalfUp(abs, 0) >= 1e3) return `${sign}₹${fixed(abs / 1e3, 1)}K`;
  return `${sign}₹${roundHalfUp(abs, 0)}`;
}

/**
 * US compact notation computed by hand (not Intl `notation: "compact"`) so server and browser ICU builds
 * render identical strings and hydration never mismatches: 14250 -> "$14.3K", 2500000 -> "$2.5M".
 */
export function formatUSDCompact(value: number): string {
  if (!isFiniteNumber(value)) return "—";
  const sign = value < 0 ? "-" : "";
  const abs = Math.abs(value);
  if (abs >= 1e9 || roundHalfUp(abs / 1e6, 1) >= 1000) return `${sign}$${fixed(abs / 1e9, 1)}B`;
  if (abs >= 1e6 || roundHalfUp(abs / 1e3, 1) >= 1000) return `${sign}$${fixed(abs / 1e6, 1)}M`;
  if (roundHalfUp(abs, 0) >= 1e3) return `${sign}$${fixed(abs / 1e3, 1)}K`;
  return `${sign}$${roundHalfUp(abs, 0)}`;
}

export function formatCurrency(value: number | null | undefined, market: Market, opts: MoneyOptions = {}): string {
  if (!isFiniteNumber(value)) return "—";
  const { locale, currency } = MARKET_LOCALE[market];
  let out: string;
  if (opts.compact) {
    out = market === "IN" ? formatINRCompact(value) : formatUSDCompact(value);
  } else {
    const d = opts.decimals ?? 0;
    out = nf(locale, { style: "currency", currency, minimumFractionDigits: d, maximumFractionDigits: d }).format(value);
  }
  if (opts.signed && value > 0) out = `+${out}`;
  return out;
}

/** Plain grouped number in the market's locale (no currency symbol): 485000 -> "4,85,000" (IN). */
export function formatNumber(value: number | null | undefined, market: Market = "US", decimals = 0): string {
  if (!isFiniteNumber(value)) return "—";
  return nf(MARKET_LOCALE[market].locale, { minimumFractionDigits: decimals, maximumFractionDigits: decimals }).format(
    value,
  );
}

export function formatPercent(value: number | null | undefined, decimals = 1): string {
  if (!isFiniteNumber(value)) return "—";
  return `${(value * 100).toFixed(decimals)}%`;
}

export function formatRatio(value: number | null | undefined, decimals = 3): string {
  if (!isFiniteNumber(value)) return "—";
  return value.toFixed(decimals);
}

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
}

/** Parse a user-typed money string ("4,85,000", "₹5L", "$12.5k") into a number. */
export function parseMoney(input: string): number | null {
  const s = input.trim().toLowerCase().replace(/[₹$,\s]/g, "");
  if (!s) return null;
  const m = /^(-?\d+(?:\.\d+)?)(k|l|lakh|cr|crore|m)?$/.exec(s);
  if (!m || m[1] === undefined) return null;
  const n = Number.parseFloat(m[1]);
  const mult: Record<string, number> = { k: 1e3, l: 1e5, lakh: 1e5, cr: 1e7, crore: 1e7, m: 1e6 };
  return m[2] ? n * (mult[m[2]] ?? 1) : n;
}
