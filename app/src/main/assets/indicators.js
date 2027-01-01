// ─────────────────────────────────────────────────────────────
// indicators.js — المؤشرات الفنية الأساسية لاستراتيجية Waker Block
// ─────────────────────────────────────────────────────────────

export function clamp(value, min, max) {
  if (!Number.isFinite(value)) return min;
  return Math.min(Math.max(value, min), max);
}

export function atr(candles, period = 14) {
  if (!Array.isArray(candles) || candles.length < 2) return 0;

  const trs = [];
  for (let i = 1; i < candles.length; i += 1) {
    const curr = candles[i];
    const prev = candles[i - 1];
    if (!curr || !prev) continue;

    const highLow = curr.high - curr.low;
    const highClose = Math.abs(curr.high - prev.close);
    const lowClose = Math.abs(curr.low - prev.close);
    const tr = Math.max(highLow, highClose, lowClose);

    if (Number.isFinite(tr)) trs.push(tr);
  }

  if (trs.length === 0) return 0;
  if (trs.length <= period) {
    return trs.reduce((sum, val) => sum + val, 0) / trs.length;
  }

  let value = trs.slice(0, period).reduce((sum, val) => sum + val, 0) / period;
  for (let i = period; i < trs.length; i += 1) {
    value = (value * (period - 1) + trs[i]) / period;
  }

  return Number.isFinite(value) ? value : 0;
}

export function rsi(closes, period = 14) {
  if (!Array.isArray(closes) || closes.length < 2) return 50;

  const gains = [];
  const losses = [];

  for (let i = 1; i < closes.length; i += 1) {
    const diff = closes[i] - closes[i - 1];
    if (!Number.isFinite(diff)) continue;
    gains.push(diff > 0 ? diff : 0);
    losses.push(diff < 0 ? Math.abs(diff) : 0);
  }

  if (gains.length === 0) return 50;

  let avgGain;
  let avgLoss;

  if (gains.length <= period) {
    avgGain = gains.reduce((a, b) => a + b, 0) / gains.length;
    avgLoss = losses.reduce((a, b) => a + b, 0) / losses.length;
  } else {
    avgGain = gains.slice(0, period).reduce((a, b) => a + b, 0) / period;
    avgLoss = losses.slice(0, period).reduce((a, b) => a + b, 0) / period;

    for (let i = period; i < gains.length; i += 1) {
      avgGain = (avgGain * (period - 1) + gains[i]) / period;
      avgLoss = (avgLoss * (period - 1) + losses[i]) / period;
    }
  }

  if (avgLoss === 0) return avgGain === 0 ? 50 : 100;
  const rs = avgGain / avgLoss;
  const result = 100 - 100 / (1 + rs);

  return Number.isFinite(result) ? result : 50;
}

export function momentum(closes, period = 10) {
  if (!Array.isArray(closes) || closes.length < 2) return 0;

  const idx = Math.max(0, closes.length - 1 - period);
  const prev = closes[idx];
  const curr = closes[closes.length - 1];

  if (!Number.isFinite(prev) || !Number.isFinite(curr) || prev === 0) return 0;
  return ((curr - prev) / prev) * 100;
}

export function swingLevels(candles, lookback = 14) {
  if (!Array.isArray(candles) || candles.length === 0) {
    return { high: 0, low: 0 };
  }

  const count = Math.max(1, Math.min(candles.length, lookback));
  const slice = candles.slice(-count);

  let high = -Infinity;
  let low = Infinity;

  for (let i = 0; i < slice.length; i += 1) {
    const c = slice[i];
    if (!c) continue;
    if (Number.isFinite(c.high) && c.high > high) high = c.high;
    if (Number.isFinite(c.low) && c.low < low) low = c.low;
  }

  if (high === -Infinity || low === Infinity) {
    return { high: 0, low: 0 };
  }

  return { high, low };
}