"""Python Waker scoring engine: open scoring with a single 69% acceptance gate."""
from __future__ import annotations
import math

WAKER_CONFIG = {
    "entryMode": "both", "filterMode": "open", "engineMode": "adaptive",
    "minCandles": 30, "minScore": 69, "minPassedChecks": 0,
    "adaptiveMinTrades": 20, "adaptiveLookback": 100,
}
BASE_CHECKS = [
    ("orderBlock", "أوردر بلوك", 20), ("breakout", "اختراق الذيل/الافتتاح", 18),
    ("retest", "إعادة الاختبار", 14), ("momentum", "الزخم", 12),
    ("rsi", "RSI", 8), ("liquidity", "سحب السيولة", 12),
    ("fvg", "Fair Value Gap", 8), ("higherTimeframe", "توافق الفريم الأكبر", 8),
]

def _clamp01(x): return max(0.0, min(1.0, x if math.isfinite(x) else 0.0))
def _num(x, fallback=0.0):
    try:
        n=float(x); return n if math.isfinite(n) else fallback
    except (TypeError, ValueError): return fallback

def _atr(cs, p=14):
    trs=[]
    for i in range(1,len(cs)):
        c,prev=cs[i],cs[i-1]
        trs.append(max(c['high']-c['low'],abs(c['high']-prev['close']),abs(c['low']-prev['close'])))
    if not trs:return 0.0
    if len(trs)<=p:return sum(trs)/len(trs)
    v=sum(trs[:p])/p
    for x in trs[p:]:v=(v*(p-1)+x)/p
    return v

def _rsi(closes,p=14):
    diffs=[closes[i]-closes[i-1] for i in range(1,len(closes))]
    if not diffs:return 50.0
    gains=[max(x,0) for x in diffs]; losses=[abs(min(x,0)) for x in diffs]
    if len(gains)<=p: ag=sum(gains)/len(gains); al=sum(losses)/len(losses)
    else:
        ag=sum(gains[:p])/p; al=sum(losses[:p])/p
        for g,l in zip(gains[p:],losses[p:]): ag=(ag*(p-1)+g)/p; al=(al*(p-1)+l)/p
    if al==0:return 50.0 if ag==0 else 100.0
    return 100-100/(1+ag/al)

def _momentum(closes,p=10):
    if len(closes)<2:return 0.0
    prev=closes[max(0,len(closes)-1-p)]; curr=closes[-1]
    return ((curr-prev)/prev)*100 if prev else 0.0

def _find_ob(cs,av):
    min_body=max(av*1.1,1e-9); start=max(2,len(cs)-30)
    for i in range(len(cs)-2,start-1,-1):
        impulse,ob=cs[i],cs[i-1]
        if abs(impulse['close']-impulse['open'])<min_body:continue
        bull=impulse['close']>impulse['open']
        if not ((ob['close']<ob['open']) if bull else (ob['close']>ob['open'])):continue
        return {'direction':'CALL' if bull else 'PUT','index':i-1,'impulseIndex':i,
                'top':max(ob['open'],ob['close'],ob['high']),'bottom':min(ob['open'],ob['close'],ob['low'])}
    return None

def _rsi_strength(v,bias):
    if bias=='CALL':return 1 if 52<=v<=68 else .65 if 48<=v<=72 else .1
    return 1 if 32<=v<=48 else .65 if 28<=v<=52 else .1

def _weights(history):
    weights={k:w for k,_,w in BASE_CHECKS}; rows=[r for r in (history or [])[-100:] if r and r.get('outcome') in ('win','loss') and isinstance(r.get('checks'),dict)]
    if len(rows)<20:return weights,len(rows),False
    for key,_,base in BASE_CHECKS:
        wins=losses=wc=lc=0
        for row in rows:
            passed=row['checks'].get(key,{}); passed=passed if isinstance(passed,bool) else bool(passed.get('passed')) if isinstance(passed,dict) else False
            if row['outcome']=='win':wc+=1; wins+=int(passed)
            else:lc+=1; losses+=int(passed)
        if wc>=5 and lc>=5:
            adj=max(-.25,min(.25,(wins/wc-losses/lc)*.25)); weights[key]=base*(1+adj)
    total=sum(weights.values()); return {k:v*100/total for k,v in weights.items()},len(rows),True

def analyze_waker_block(pair, frame, raw_candles, history=None, higher_timeframe_candles=None):
    if not isinstance(raw_candles,list) or len(raw_candles)<30:raise ValueError('Waker Block يحتاج إلى 30 شمعة على الأقل')
    cs=[]
    for i,c in enumerate(raw_candles):
        try:o,h,l,cl=[float(c[k]) for k in ('open','high','low','close')]
        except Exception:raise ValueError(f'بيانات الشمعة رقم {i} غير صحيحة')
        if not all(map(math.isfinite,(o,h,l,cl))) or h<l:raise ValueError(f'بيانات الشمعة رقم {i} غير صحيحة')
        cs.append({'open':o,'high':h,'low':l,'close':cl})
    closes=[c['close'] for c in cs]; price=closes[-1]; av=_atr(cs)
    if not av>0:raise ValueError('قيمة ATR غير صالحة')
    rv=_rsi(closes); mv=_momentum(closes); src=cs[-24:-4]; src=src if len(src)>=5 else cs[:-1]
    sh=max(c['high'] for c in src); sl=min(c['low'] for c in src)
    if not sh>sl:raise ValueError('تعذر تحديد قمة وقاع هيكل السوق')
    recent=cs[-4:]; block=_find_ob(cs,av)
    bh=any(c['high']>sh for c in recent); bl=any(c['low']<sl for c in recent)
    bias='CALL' if bh and not bl else 'PUT' if bl and not bh else block['direction'] if block else 'CALL' if mv>=0 else 'PUT'
    level=sh if bias=='CALL' else sl
    wick=next((c for c in reversed(recent) if (c['high']>level if bias=='CALL' else c['low']<level)),None)
    tol=av*.08; openc=next((c for c in reversed(recent) if (c['open']>=level-tol if bias=='CALL' else c['open']<=level+tol)),None)
    et=None; ep=None
    if wick:et='WICK'; ep=wick['high'] if bias=='CALL' else wick['low']
    elif openc:et='OPEN'; ep=openc['open']
    zone={'top':block['top'],'bottom':block['bottom']} if block else {'top':sh,'bottom':sl}
    retest=cs[(block['impulseIndex']+1 if block else max(0,len(cs)-8)):-1]
    touched=any(c['low']<=zone['top'] and c['high']>=zone['bottom'] for c in retest)
    near=abs(price-(zone['top'] if bias=='CALL' else zone['bottom']))<=av*.6
    liquidity=any((c['low']<sl and c['close']>sl) if bias=='CALL' else (c['high']>sh and c['close']<sh) for c in recent)
    fvg=None
    for i in range(len(cs)-1,max(1,len(cs)-20)-1,-1):
        a,c=cs[i-2],cs[i]
        if bias=='CALL' and c['low']>a['high']:fvg={'top':c['low'],'bottom':a['high'],'index':i};break
        if bias=='PUT' and c['high']<a['low']:fvg={'top':a['low'],'bottom':c['high'],'index':i};break
    fvg_touched=bool(fvg and any(c['low']<=fvg['top'] and c['high']>=fvg['bottom'] for c in cs[fvg['index']+1:]))
    htb='NEUTRAL'; hts=.5
    if isinstance(higher_timeframe_candles,list) and len(higher_timeframe_candles)>=20:
        hm=_momentum([_num(c.get('close')) for c in higher_timeframe_candles]); htb='CALL' if hm>0 else 'PUT' if hm<0 else 'NEUTRAL'; hts=1 if htb==bias else .5 if htb=='NEUTRAL' else 0
    last=cs[-1]; ran=max(last['high']-last['low'],1e-12); wickrej=_clamp01(((min(last['open'],last['close'])-last['low']) if bias=='CALL' else (last['high']-max(last['open'],last['close'])))/ran/.55)
    strengths={'orderBlock':(1 if block['direction']==bias else .25) if block else 0,'breakout':1 if et=='WICK' else .75 if et=='OPEN' else 0,
      'retest':1 if touched else .5 if near else 0,'momentum':_clamp01((mv if bias=='CALL' else -mv)/.3),'rsi':_rsi_strength(rv,bias),
      'liquidity':1 if liquidity else 0,'fvg':1 if fvg_touched else .5 if fvg else 0,'higherTimeframe':hts}
    weights,samples,adapted=_weights(history); score=sum(weights[k]*strengths[k] for k,_,_ in BASE_CHECKS); passed=sum(v>=.5 for v in strengths.values())
    # The only score gate is 69%. The eight checks contribute to the score;
    # none of them is an extra pass/fail gate, and HTF disagreement is not a veto.
    qualified=score>=69; userEligible=score>=69
    checks=[{'key':k,'label':label,'weight':round(weights[k],2),'strength':round(strengths[k],3),'passed':strengths[k]>=.5} for k,label,_ in BASE_CHECKS]
    return {'pair':pair,'frame':frame,'bias':bias,'price':price,'entryType':et,'entryPrice':ep,'entryMode':'both','wickRejection':round(wickrej,3),'atr':av,'rsi':rv,'momentum':mv,'structure':{'high':sh,'low':sl},'zone':zone,'fvg':fvg,'liquiditySweep':liquidity,'higherTimeframeBias':htb,'score':round(max(0,min(100,score))),'threshold':69,'userThreshold':69,'passedChecks':passed,'qualified':qualified,'userEligible':userEligible,'quality':'قوية جداً' if score>=90 else 'قوية' if score>=80 else 'متوسطة' if score>=69 else 'تحت حد القبول','engine':{'mode':'adaptive','adaptive':adapted,'historySamples':samples,'note':f'التعلم ينتظر {max(0,20-samples)} نتيجة إضافية' if not adapted else 'تم تعديل الأوزان من نتائج مغلقة'},'checks':checks,'expiry':frame}

def create_learning_record(signal,outcome):
    if outcome not in ('win','loss') or not isinstance(signal.get('checks'),list):raise ValueError('Invalid Waker learning record')
    return {'outcome':outcome,'checks':{c['key']:{'passed':bool(c['passed'])} for c in signal['checks']},'timestamp':int(__import__('time').time()*1000),'pair':signal.get('pair'),'frame':signal.get('frame')}

# ---- v56 strategies: well-known indicators confirm the Waker signal ----
_waker_only = analyze_waker_block
_LOOKBACK = 120


def _ema_series(values, n):
    k, v, out = 2 / (n + 1), values[0], []
    for x in values:
        v = x * k + v * (1 - k)
        out.append(v)
    return out


def _votes(candles):
    """Each strategy says CALL, PUT, or nothing (None)."""
    close = [float(c["close"]) for c in candles]
    high = [float(c["high"]) for c in candles]
    low = [float(c["low"]) for c in candles]
    side = lambda up, down: "CALL" if up else "PUT" if down else None
    fast, slow = _ema_series(close, 9), _ema_series(close, 21)
    macd = [a - b for a, b in zip(_ema_series(close, 12), _ema_series(close, 26))]
    signal = _ema_series(macd, 9)
    rsi = _rsi(close)
    mid = sum(close[-20:]) / len(close[-20:])
    dev = (sum((x - mid) ** 2 for x in close[-20:]) / len(close[-20:])) ** 0.5
    top, bottom = max(high[-14:]), min(low[-14:])
    stoch = 100 * (close[-1] - bottom) / ((top - bottom) or 1)
    trend = sum(close[-50:]) / len(close[-50:])
    return {
        "EMA 9/21": side(fast[-1] > slow[-1], fast[-1] < slow[-1]),
        "MACD": side(macd[-1] > signal[-1], macd[-1] < signal[-1]),
        "RSI": side(50 < rsi < 70, 30 < rsi < 50),
        "Bollinger": side(mid < close[-1] < mid + 2 * dev, mid - 2 * dev < close[-1] < mid),
        "Stochastic": side(50 < stoch < 80, 20 < stoch < 50),
        "SMA 50": side(close[-1] > trend, close[-1] < trend),
    }


def analyze_waker_block(pair, frame, raw_candles, history=None, higher_timeframe_candles=None):
    candles = raw_candles[-_LOOKBACK:] if isinstance(raw_candles, list) else raw_candles
    result = _waker_only(pair, frame, candles, history, higher_timeframe_candles)
    votes = _votes(candles)
    agree = sum(v == result["bias"] for v in votes.values())
    score = round(0.6 * result["score"] + 0.4 * 100 * agree / len(votes))
    # stricter than before: Waker itself must pass AND at least 4 of the 6 must agree
    ok = bool(result["userEligible"]) and agree >= 4
    result.update(score=score, qualified=ok, userEligible=ok, strategies=votes, agreed=agree)
    return result
