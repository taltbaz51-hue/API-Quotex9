// Waker Block AI — open source scoring + adaptive learning
// Entry: wick first, candle-open fallback. No guaranteed-win claims.
// Required dependency: ./indicators.js exporting atr, clamp, momentum, rsi, swingLevels.

import { atr, clamp, momentum, rsi, swingLevels } from "./indicators.js";

export const WAKER_CONFIG = Object.freeze({
  entryMode: "both",          // both | wick | open
  filterMode: "open",         // open scoring; acceptance gate is 69% only
  engineMode: "adaptive",     // adaptive | fixed
  minCandles: 30,
  minScore: 69,
  minPassedChecks: 0,
  adaptiveMinTrades: 20,
  adaptiveLookback: 100,
});

const BASE_CHECKS = [
  { key: "orderBlock", label: "أوردر بلوك", weight: 20 },
  { key: "breakout", label: "اختراق الذيل/الافتتاح", weight: 18 },
  { key: "retest", label: "إعادة الاختبار", weight: 14 },
  { key: "momentum", label: "الزخم", weight: 12 },
  { key: "rsi", label: "RSI", weight: 8 },
  { key: "liquidity", label: "سحب السيولة", weight: 12 },
  { key: "fvg", label: "Fair Value Gap", weight: 8 },
  { key: "higherTimeframe", label: "توافق الفريم الأكبر", weight: 8 },
];

const clamp01 = (n) => Math.max(0, Math.min(1, Number.isFinite(n) ? n : 0));
const num = (v, fallback = 0) => Number.isFinite(Number(v)) ? Number(v) : fallback;

function validateCandles(candles, min = WAKER_CONFIG.minCandles) {
  if (!Array.isArray(candles) || candles.length < min) {
    throw new Error(`Waker Block يحتاج إلى ${min} شمعة على الأقل`);
  }
  for (const [i, c] of candles.entries()) {
    if (!c || !["open", "high", "low", "close"].every(k => Number.isFinite(Number(c[k])))) {
      throw new Error(`بيانات الشمعة رقم ${i} غير صحيحة`);
    }
    if (Number(c.high) < Number(c.low)) {
      throw new Error(`قمة/قاع الشمعة رقم ${i} غير منطقيين`);
    }
  }
}

function normalizeCandle(c) {
  return { open: num(c.open), high: num(c.high), low: num(c.low), close: num(c.close) };
}

export function findOrderBlock(candles, atrValue) {
  const minBody = Math.max(num(atrValue) * 1.1, 1e-9);
  const start = Math.max(2, candles.length - 30);
  for (let i = candles.length - 2; i >= start; i--) {
    const impulse = candles[i];
    const ob = candles[i - 1];
    const body = Math.abs(impulse.close - impulse.open);
    if (body < minBody) continue;
    const bullish = impulse.close > impulse.open;
    const opposite = bullish ? ob.close < ob.open : ob.close > ob.open;
    if (!opposite) continue;
    return {
      direction: bullish ? "CALL" : "PUT",
      index: i - 1,
      impulseIndex: i,
      top: Math.max(ob.open, ob.close, ob.high),
      bottom: Math.min(ob.open, ob.close, ob.low),
    };
  }
  return null;
}

function rsiStrength(value, bias) {
  if (bias === "CALL") {
    if (value >= 52 && value <= 68) return 1;
    if (value >= 48 && value <= 72) return 0.65;
    return 0.1;
  }
  if (value >= 32 && value <= 48) return 1;
  if (value >= 28 && value <= 52) return 0.65;
  return 0.1;
}

function getStructure(candles) {
  const slice = candles.slice(-24, -4);
  const source = slice.length >= 5 ? slice : candles.slice(0, -1);
  const levels = swingLevels(source, source.length);
  const high = num(levels?.high, Math.max(...source.map(c => c.high)));
  const low = num(levels?.low, Math.min(...source.map(c => c.low)));
  if (!(high > low)) throw new Error("تعذر تحديد قمة وقاع هيكل السوق");
  return { high, low };
}

function findFvg(candles, bias) {
  // Three-candle imbalance. Returns the latest zone in the trade direction.
  for (let i = candles.length - 1; i >= Math.max(2, candles.length - 20); i--) {
    const a = candles[i - 2];
    const c = candles[i];
    if (bias === "CALL" && c.low > a.high) {
      return { top: c.low, bottom: a.high, index: i };
    }
    if (bias === "PUT" && c.high < a.low) {
      return { top: a.low, bottom: c.high, index: i };
    }
  }
  return null;
}

function findLiquiditySweep(candles, structure, bias) {
  const recent = candles.slice(-4);
  return recent.some(c => bias === "CALL"
    ? c.low < structure.low && c.close > structure.low
    : c.high > structure.high && c.close < structure.high);
}

function wickRejection(candle, bias) {
  const range = Math.max(candle.high - candle.low, 1e-12);
  const lowerWick = Math.min(candle.open, candle.close) - candle.low;
  const upperWick = candle.high - Math.max(candle.open, candle.close);
  return bias === "CALL"
    ? clamp01(lowerWick / range / 0.55)
    : clamp01(upperWick / range / 0.55);
}

function adaptiveWeights(history, engineMode) {
  const weights = Object.fromEntries(BASE_CHECKS.map(c => [c.key, c.weight]));
  const rows = Array.isArray(history) ? history.slice(-WAKER_CONFIG.adaptiveLookback) : [];
  const valid = rows.filter(row =>
    row && ["win", "loss"].includes(row.outcome) && row.checks && typeof row.checks === "object"
  );
  if (engineMode !== "adaptive" || valid.length < WAKER_CONFIG.adaptiveMinTrades) {
    return { weights, samples: valid.length, adapted: false };
  }

  for (const check of BASE_CHECKS) {
    let wins = 0, losses = 0, winCount = 0, lossCount = 0;
    for (const row of valid) {
      const item = row.checks[check.key];
      const passed = typeof item === "boolean" ? item : Boolean(item?.passed);
      if (row.outcome === "win") { winCount++; if (passed) wins++; }
      else { lossCount++; if (passed) losses++; }
    }
    if (winCount >= 5 && lossCount >= 5) {
      const winRateWhenPassed = wins / winCount;
      const lossRateWhenPassed = losses / lossCount;
      const adjustment = Math.max(-0.25, Math.min(0.25, (winRateWhenPassed - lossRateWhenPassed) * 0.25));
      weights[check.key] = check.weight * (1 + adjustment);
    }
  }

  const total = Object.values(weights).reduce((a, b) => a + b, 0);
  for (const key of Object.keys(weights)) weights[key] = weights[key] * 100 / total;
  return { weights, samples: valid.length, adapted: true };
}

function scoreQuality(score) {
  if (score >= 90) return "قوية جداً";
  if (score >= 80) return "قوية";
  if (score >= 69) return "متوسطة";
  return "تحت حد القبول";
}

/**
 * history format for adaptive learning:
 * [{ outcome: "win"|"loss", checks: { orderBlock:{passed:true}, ... } }]
 * Persist this history in your backend/database and pass it back on each call.
 */
export function analyzeWakerBlock(pair, frame, rawCandles, options = {}) {
  const settings = {
    ...WAKER_CONFIG,
    ...options,
  };
  const candles = Array.isArray(rawCandles) ? rawCandles.map(normalizeCandle) : rawCandles;
  validateCandles(candles, settings.minCandles);

  const closes = candles.map(c => c.close);
  const price = closes.at(-1);
  const atrValue = num(atr(candles, 14));
  if (!(atrValue > 0)) throw new Error("قيمة ATR غير صالحة");

  const rsiValue = num(rsi(closes, 14), 50);
  const momentumValue = num(momentum(closes, 10));
  const structure = getStructure(candles);
  const recent = candles.slice(-4);
  const block = findOrderBlock(candles, atrValue);

  const brokeHigh = recent.some(c => c.high > structure.high);
  const brokeLow = recent.some(c => c.low < structure.low);
  let bias;
  if (brokeHigh && !brokeLow) bias = "CALL";
  else if (brokeLow && !brokeHigh) bias = "PUT";
  else if (block) bias = block.direction;
  else bias = momentumValue >= 0 ? "CALL" : "PUT";

  const level = bias === "CALL" ? structure.high : structure.low;
  const entryMode = settings.entryMode === "wick_or_open" ? "both" : settings.entryMode;
  const wickCandle = [...recent].reverse().find(c =>
    bias === "CALL" ? c.high > level : c.low < level
  );
  const openTolerance = atrValue * Math.max(0, num(settings.openToleranceAtr, 0.08));
  const openCandle = [...recent].reverse().find(c =>
    bias === "CALL" ? c.open >= level - openTolerance : c.open <= level + openTolerance
  );

  // "both": wick is always preferred; opening price is fallback.
  let entryType = null, entryPrice = null;
  if ((entryMode === "both" || entryMode === "wick") && wickCandle) {
    entryType = "WICK";
    entryPrice = bias === "CALL" ? wickCandle.high : wickCandle.low;
  } else if ((entryMode === "both" || entryMode === "open") && openCandle) {
    entryType = "OPEN";
    entryPrice = openCandle.open;
  }

  const zone = block
    ? { top: block.top, bottom: block.bottom }
    : { top: structure.high, bottom: structure.low };
  const retest = candles.slice(block ? block.impulseIndex + 1 : candles.length - 8, -1);
  const touched = retest.some(c => c.low <= zone.top && c.high >= zone.bottom);
  const nearZone = Math.abs(price - (bias === "CALL" ? zone.top : zone.bottom)) <= atrValue * 0.6;

  const liquidity = findLiquiditySweep(candles, structure, bias);
  const fvg = findFvg(candles, bias);
  const fvgTouched = fvg && candles.slice(fvg.index + 1).some(c => c.low <= fvg.top && c.high >= fvg.bottom);

  const higherCandles = settings.higherTimeframeCandles;
  let higherTimeframeStrength = 0.5; // neutral if no higher timeframe was supplied
  let higherTimeframeBias = "NEUTRAL";
  if (Array.isArray(higherCandles) && higherCandles.length >= 20) {
    const higherCloses = higherCandles.map(c => num(c.close));
    const higherMomentum = num(momentum(higherCloses, 10));
    higherTimeframeBias = higherMomentum > 0 ? "CALL" : higherMomentum < 0 ? "PUT" : "NEUTRAL";
    higherTimeframeStrength = higherTimeframeBias === bias ? 1 : higherTimeframeBias === "NEUTRAL" ? 0.5 : 0;
  }

  const rejectionStrength = wickRejection(candles.at(-1), bias);
  const strengths = {
    orderBlock: block ? (block.direction === bias ? 1 : 0.25) : 0,
    breakout: entryType === "WICK" ? 1 : entryType === "OPEN" ? 0.75 : 0,
    retest: touched ? 1 : nearZone ? 0.5 : 0,
    momentum: clamp01((bias === "CALL" ? momentumValue : -momentumValue) / 0.3),
    rsi: rsiStrength(rsiValue, bias),
    liquidity: liquidity ? 1 : 0,
    fvg: fvgTouched ? 1 : fvg ? 0.5 : 0,
    higherTimeframe: higherTimeframeStrength,
  };

  const learning = adaptiveWeights(settings.history, settings.engineMode);
  const score = BASE_CHECKS.reduce((sum, check) =>
    sum + learning.weights[check.key] * strengths[check.key], 0
  );
  const passedCount = BASE_CHECKS.filter(c => strengths[c.key] >= 0.5).length;

  // One acceptance threshold only: 69%. The source's score stays open above it;
  // individual checks and higher-timeframe direction are scoring inputs, not vetoes.
  const minScore = 69;
  const qualified = score >= minScore;

  const checks = BASE_CHECKS.map(check => ({
    ...check,
    weight: Number(learning.weights[check.key].toFixed(2)),
    strength: Number(strengths[check.key].toFixed(3)),
    passed: strengths[check.key] >= 0.5,
    detail: ({
      orderBlock: block ? `منطقة ${block.direction === "CALL" ? "طلب" : "عرض"}` : "لا يوجد أوردر بلوك واضح",
      breakout: entryType === "WICK" ? `اختراق بالذيل عند ${entryPrice}` : entryType === "OPEN" ? `دخول من الافتتاح عند ${entryPrice}` : "بانتظار الذيل أو الافتتاح",
      retest: touched ? "تمت إعادة اختبار المنطقة" : nearZone ? "السعر قريب من المنطقة" : "لم تتم إعادة الاختبار",
      momentum: `${momentumValue.toFixed(3)}`,
      rsi: rsiValue.toFixed(1),
      liquidity: liquidity ? "سحب سيولة وعودة داخل المستوى" : "لا يوجد سحب سيولة مؤكد",
      fvg: fvgTouched ? "تم اختبار فجوة القيمة العادلة" : fvg ? "توجد فجوة غير مختبرة" : "لا توجد فجوة مناسبة",
      higherTimeframe: higherTimeframeBias === "NEUTRAL" ? "لم يحدد اتجاه الفريم الأكبر" : `اتجاه الفريم الأكبر: ${higherTimeframeBias}`,
    })[check.key],
  }));

  return {
    pair,
    frame,
    bias,
    price,
    entryType,
    entryPrice,
    entryMode,
    wickRejection: Number(rejectionStrength.toFixed(3)),
    atr: atrValue,
    rsi: rsiValue,
    momentum: momentumValue,
    structure,
    zone,
    fvg,
    liquiditySweep: liquidity,
    higherTimeframeBias,
    score: Math.round(Math.max(0, Math.min(100, score))),
    threshold: 69,
    passedChecks: passedCount,
    qualified,
    quality: scoreQuality(score),
    engine: {
      mode: settings.engineMode,
      adaptive: learning.adapted,
      historySamples: learning.samples,
      note: learning.adapted
        ? "تم تعديل أوزان الشروط من نتائج الصفقات السابقة"
        : `التعلم ينتظر ${Math.max(0, WAKER_CONFIG.adaptiveMinTrades - learning.samples)} نتيجة إضافية`,
    },
    checks,
    expiry: frame,
  };
}

/**
 * Call this only after a trade is closed and its result is known.
 * Save the returned object in your database, then pass the saved records
 * as options.history to analyzeWakerBlock().
 */
export function createWakerLearningRecord(signal, outcome) {
  if (!signal || !Array.isArray(signal.checks)) {
    throw new Error("إشارة Waker Block غير صالحة للتعلم");
  }
  if (outcome !== "win" && outcome !== "loss") {
    throw new Error('نتيجة الصفقة يجب أن تكون "win" أو "loss"');
  }
  return {
    outcome,
    checks: Object.fromEntries(
      signal.checks.map(check => [check.key, { passed: Boolean(check.passed) }])
    ),
    timestamp: Date.now(),
    pair: signal.pair ?? null,
    frame: signal.frame ?? null,
  };
}

export default analyzeWakerBlock;
