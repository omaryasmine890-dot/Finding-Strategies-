"""
VA Rejection Strategy — GOLD Trading Studio
============================================
الخطة ثابتة (الإعداد اليدوي الوحيد: مسافة الـ SL من الذيل):

  - فريم الفوليوم بروفايل : 5m (يدوي: 2m / 3m / 5m) — آخر 100 شمعة مسدودة
  - فريم التداول          : 1m
  - المستويات            : VAH و VAL فقط (كل واحد كيخدم فالاتجاهين)
  - بيع  : شمعة 1m مسدودة، الذيل فوق المستوى والإغلاق تحتو  -> دخول مباشرة عند الإغلاق
           SL = أعلى الذيل + مسافة الـ SL (يدوي، الافتراضي 2 نقط)
  - شراء : شمعة 1m مسدودة، الذيل تحت المستوى والإغلاق فوقو  -> دخول مباشرة عند الإغلاق
           SL = أسفل الذيل - مسافة الـ SL
  - أقصى SL (يدوي، 0 = بلا حد): إلا كانت المسافة من الدخول للـ SL كتفوتو، ما كندخلوش الصفقة
  - فلتر الاتجاه (يدوي): ما كندخلوش عكس الاتجاه ديال فريم أكبر (1m حتى 1D)
      ema    : السعر فوق EMA 50 والميلان طالع = صاعد (والعكس)
      struct : الهيكل: قمة وقاع أعلى من 10 شموع قبل = صاعد، أدنى = هابط
      delta  : دلتا الفوليوم المقدرة (موقع الإغلاق فالشمعة × الفوليوم) على 20 شمعة
      combo  : المجموع، جوج من ثلاثة متفقين
      الاتجاه إجباري: بلا اتجاه واضح (0) = ما كندخلوش
  - أقل قوة (0 = بلا) و أقل فوليوم ديال شمعة الرفض قدام المتوسط (0 = بلا)
  - الأهداف يدوية (حتى 5، و 0 = مطفي)، الافتراضي 2.5 / 5 / 7.5 نقط (نقطة = 1$)
  - صفقة وحدة (بلا تقسيم) كتسد فـ «هدف الإغلاق»: يدوي (هدف 1..5) ولا «حسب قوة الحركة»
      حسب القوة = تقريب لفوق (القوة% × عدد الأهداف المفعّلة): كلما أقوى كلما أبعد
  - SL متحرك بفارق يدوي: ملي يتجاوز السعر TPk + الفارق (k قبل هدف الإغلاق) -> SL كيطلع لـ TPk

تفاصيل الحساب:
  - قوة الحركة 0–100% فاتجاه الصفقة: ADX 40% + جسم الشمعة 20% + الفوليوم 20% + ميلان EMA50 20%
  - إلا ضرب SL والهدف فنفس الشمعة: SL هو الأول (حساب محافظ)
  - صفقة وحدة فالمرة
  - شمعة رفضات مستوى من الفوق ومستوى آخر من التحت = إشارة متناقضة، ما كندخلوش
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sessions import weekend_block

# ───────────────────────── الخطة (ثابتة) ─────────────────────────
PROFILE_TF = "5min"
PROFILE_TFS = ("2", "3", "5")   # فريمات البروفايل المسموحة (دقائق)
PROFILE_TFS_ANY = ("1", "2", "3", "5", "10", "15", "30", "60", "240")   # خطة 3 كتقبل حتى هادو
PROFILE_CANDLES = 100
PROFILE_BINS = 70
VALUE_AREA = 0.70
SL_BUFFER = 2.0           # الافتراضي ديال الإعداد اليدوي
TPS_DEFAULT = (2.5, 5.0, 7.5, 0.0, 0.0)   # الأهداف اليدوية (0 = مطفي)
GAP_DEFAULT = 0.5                          # فارق الـ SL المتحرك (نقط)
MAX_TPS = 5
TRAIL_MODES = ("tp", "dist", "pct")


def trail_level(mode: str, val: float, start: float, entry: float, d: int, best: float):
    """SL لي كيتبع السعر (للخطتين):
    tp   : بلا (غير من هدف لهدف كيف قبل)
    dist : الـ SL كيبقى «val» نقط ورا أحسن سعر وصل ليه
    pct  : كيحفظ «val»% من أحسن ربح
    كيبدا يخدم غير ملي يكون الربح ≥ start. كيرجع مستوى الـ SL ولا None."""
    prof = d * (best - entry)
    if mode not in ("dist", "pct") or prof < start or prof <= 0:
        return None
    if mode == "dist":
        return best - d * float(val)
    return entry + d * prof * float(val) / 100.0


def better_sl(cur: float, new, d: int) -> float:
    """الـ SL كيتحرك غير فصالحنا، عمرو ما كيرجع لور."""
    return cur if new is None or d * (new - cur) <= 0 else new


def clean_tps(tps) -> tuple:
    """الأهداف المفعّلة (>0) مرتبة. خاص هدف واحد على الأقل."""
    out = sorted(float(x) for x in (tps or TPS_DEFAULT)[:MAX_TPS] if x not in (None, "") and float(x) > 0)
    if not out:
        raise ValueError("خاص هدف واحد على الأقل (أكبر من 0)")
    return tuple(out)


def n_targets(strength: float, n_active: int) -> int:
    """قوة الحركة -> عدد الأهداف: كلما كانت أقوى كلما بعدات الأهداف."""
    return max(1, min(n_active, int(np.ceil(float(strength) / 100.0 * n_active - 1e-9))))
TRADE_TF_MIN = 1          # فريم التداول (دقيقة)


class Params:
    """باقية غير للتوافق مع الكود القديم. الخطة ثابتة وما كتقبلش إعدادات."""


def params_from_dict(_d=None) -> Params:
    return Params()


# ───────────────────────── Volume Profile ─────────────────────────
def volume_profile(high, low, vol, bins: int = PROFILE_BINS, va_pct: float = VALUE_AREA):
    """كيرجع (POC, VAH, VAL)."""
    lo, hi = float(np.min(low)), float(np.max(high))
    if hi <= lo:
        return lo, hi, lo
    edges = np.linspace(lo, hi, bins + 1)
    centers = (edges[:-1] + edges[1:]) / 2
    hist = np.zeros(bins)
    for h, l, v in zip(high, low, vol):
        i0 = np.searchsorted(edges, l, side="right") - 1
        i1 = np.searchsorted(edges, h, side="left") - 1
        i0, i1 = max(i0, 0), min(max(i1, i0), bins - 1)
        hist[i0:i1 + 1] += v / (i1 - i0 + 1)
    poc_i = int(np.argmax(hist))
    total = hist.sum()
    if total <= 0:
        return centers[poc_i], hi, lo
    lo_i = hi_i = poc_i
    acc = hist[poc_i]
    while acc < va_pct * total and (lo_i > 0 or hi_i < bins - 1):
        up = hist[hi_i + 1] if hi_i < bins - 1 else -1
        dn = hist[lo_i - 1] if lo_i > 0 else -1
        if up >= dn:
            hi_i += 1; acc += up
        else:
            lo_i -= 1; acc += dn
    return centers[poc_i], edges[hi_i + 1], edges[lo_i]


def _ptf(ptf) -> str:
    v = str(ptf or "5").strip().lower().replace("min", "").replace("m", "")
    if v not in PROFILE_TFS_ANY:
        raise ValueError("فريم البروفايل غير صحيح")
    return v + "min"


def add_profile_levels(df: pd.DataFrame, ptf="5") -> pd.DataFrame:
    """كل شمعة 1m كتاخد POC/VAH/VAL محسوبين من آخر 100 شمعة (فريم البروفايل) مسدودة قبلها (بلا lookahead)."""
    agg = df.resample(_ptf(ptf), label="left", closed="left").agg(
        {"high": "max", "low": "min", "volume": "sum"}).dropna()
    H, L, V = agg["high"].values, agg["low"].values, agg["volume"].values
    rows = []
    for k in range(len(agg)):
        if k < PROFILE_CANDLES:
            rows.append((np.nan, np.nan, np.nan))
            continue
        s = slice(k - PROFILE_CANDLES, k)
        rows.append(volume_profile(H[s], L[s], V[s]))
    lv = pd.DataFrame(rows, index=agg.index, columns=["poc", "vah", "val"])
    out = df.copy()
    out[["poc", "vah", "val"]] = lv.reindex(out.index, method="ffill").values
    return out


# ───────────────────────── قوة الحركة ─────────────────────────
# ───────────────────────── فلتر الاتجاه ─────────────────────────
TREND_METHODS = ("off", "ema", "struct", "delta", "combo")
TREND_TFS = ("1", "2", "3", "5", "10", "15", "60", "240", "1440")
TREND_WARM = 70          # أقل عدد شموع باش يكون الاتجاه محسوب


def _ohlcv(cs: list) -> pd.DataFrame:
    df = pd.DataFrame(cs).rename(columns={"t": "time", "o": "open", "h": "high",
                                          "l": "low", "c": "close", "v": "volume"})
    if "volume" not in df:
        df["volume"] = 1.0
    df["time"] = pd.to_datetime(df["time"].astype("int64"), unit="ms")
    df = df.set_index("time")[["open", "high", "low", "close", "volume"]].astype(float)
    return df[~df.index.duplicated(keep="last")].sort_index()


def trend_series(tf: pd.DataFrame, method: str) -> pd.Series:
    """+1 صاعد / -1 هابط / 0 بلا اتجاه، لكل شمعة (محسوب بالشموع حتى هي)."""
    c, h, l, o, v = tf["close"], tf["high"], tf["low"], tf["open"], tf["volume"]
    ema = c.ewm(span=50, adjust=False).mean()
    slope = ema - ema.shift(5)
    v_ema = np.where((c > ema) & (slope > 0), 1, np.where((c < ema) & (slope < 0), -1, 0))
    hh, ll = h.rolling(10).max(), l.rolling(10).min()
    phh, pll = hh.shift(10), ll.shift(10)
    v_st = np.where((hh > phh) & (ll > pll), 1, np.where((hh < phh) & (ll < pll), -1, 0))
    rng = (h - l).replace(0, np.nan)
    dl = (v * (2 * c - h - l) / rng).fillna(0.0)
    ratio = dl.rolling(20).sum() / v.rolling(20).sum().replace(0, np.nan)
    v_dl = np.where(ratio > 0.1, 1, np.where(ratio < -0.1, -1, 0))
    if method == "ema":
        out = v_ema
    elif method == "struct":
        out = v_st
    elif method == "delta":
        out = v_dl
    else:   # combo: جوج من ثلاثة
        ups = (v_ema == 1).astype(int) + (v_st == 1).astype(int) + (v_dl == 1).astype(int)
        dns = (v_ema == -1).astype(int) + (v_st == -1).astype(int) + (v_dl == -1).astype(int)
        out = np.where(ups >= 2, 1, np.where(dns >= 2, -1, 0))
    out = pd.Series(out, index=tf.index).astype(int)
    out.iloc[:TREND_WARM] = 0                                   # ما كافيش ديال الشموع
    return out


def trend_now(tf_cs: list, method: str, tf_min: int, now_ms: float) -> int:
    """الاتجاه دابا من شموع الفريم الكبير المسدودة فقط."""
    if method == "off":
        return 0
    cs = [x for x in tf_cs if x["t"] + int(tf_min) * 60000 <= now_ms]
    if len(cs) <= TREND_WARM:
        return 0
    return int(trend_series(_ohlcv(cs), method).iloc[-1])


def trend_mask(d1: pd.DataFrame, method: str, tf_min: int, tf_cs: list | None = None):
    """لكل شمعة 1m: الاتجاه ديال الفريم الكبير لي كان معروف ملي تسدّات (بلا lookahead)."""
    if method not in TREND_METHODS or method == "off":
        return None
    tf_min = int(tf_min)
    if tf_cs:
        tf = _ohlcv(tf_cs)
    else:
        tf = d1.resample("%dmin" % tf_min, label="left", closed="left").agg(
            {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna()
    tr = trend_series(tf, method)
    tr.index = tr.index + pd.Timedelta(minutes=tf_min)          # متاح غير ملي تسد الشمعة
    return tr.reindex(d1.index + pd.Timedelta(minutes=1), method="ffill").fillna(0).astype(int).values


def trend_blocks(side: str, tr: int, strict: bool = True) -> bool:
    """واش الإشارة عكس الاتجاه؟ strict: بلا اتجاه واضح = ما كندخلوش حتى هي."""
    if tr == 0:
        return strict
    return (tr == 1 and side == "short") or (tr == -1 and side == "long")


def weak_signal(sig, min_str: float = 0.0, min_vol: float = 0.0, min_sl: float = 0.0, min_w: float = 0.0,
                max_wick: float = 0.0, ex: dict | None = None) -> str:
    """كيرجع السبب إلا كانت الإشارة ضعيفة ("str" · "vol" · "sl" ذيل صغير · "w" بروفايل ضيق)، ولا "" إلا كانت مزيانة."""
    if not sig:
        return ""
    if float(min_sl or 0) > 0 and abs(sig["entry"] - sig["sl"]) < float(min_sl) - 1e-9:
        return "sl"
    if float(min_w or 0) > 0 and (sig.get("vah", 0) - sig.get("val", 0)) < float(min_w) - 1e-9:
        return "w"
    if float(max_wick or 0) > 0 and sig.get("wick_r", 0) > float(max_wick) + 1e-9:
        return "wr"                     # الذيل كبير على النسبة المسموحة من الشمعة
    if ex:
        if float(ex.get("max_body") or 0) > 0 and sig.get("body_r", 0) > float(ex["max_body"]) + 1e-9:
            return "body"               # جسم الشمعة كبير
        off = [x for x in str(ex.get("hours_off") or "").split(",") if x and x != "-"]
        if off and "hr" in sig:
            import report_f
            if report_f.sess_of(sig["hr"]) in off:
                return "hr"             # وقت ما كنخدموش فيه
        if ex.get("vwap"):
            import report_f
            if report_f.vwap_block(ex["vwap"], sig.get("vw", 0)):
                return "vw"             # البعد على VWAP
    if float(min_str or 0) > 0 and sig["strength"] < float(min_str):
        return "str"
    if float(min_vol or 0) > 0 and sig.get("volr", 0) < float(min_vol):
        return "vol"
    return ""


# ───────────────────────── كفاءة الحركة ─────────────────────────
def efficiency(df: pd.DataFrame, n: int) -> pd.Series:
    """كفاءة الحركة = |صافي التغير| ÷ المدى على آخر n شمعة (نفس حساب strategy.analyze)."""
    n = max(5, int(n))
    rng = df["high"].rolling(n).max() - df["low"].rolling(n).min()
    move = df["close"] - df["open"].shift(n - 1)
    return (move.abs() / rng.replace(0, np.nan)).fillna(0.0)


def regime_mask(d1: pd.DataFrame, mode: str, tf_min: int, n: int, vmin: float):
    """لكل شمعة 1m: واش السوق (على فريم tf_min) عرضي ولا ترند ملي كتسد هاد الشمعة؟
    mode: all | range | trend. كيستعمل غير شموع tf_min لي تسدّو (بلا lookahead)."""
    if mode not in ("range", "trend"):
        return None
    tf_min = max(1, int(tf_min))
    agg = d1.resample("%dmin" % tf_min, label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    eff = efficiency(agg, n)
    eff.index = eff.index + pd.Timedelta(minutes=tf_min)          # متاحة غير ملي تسد الشمعة
    at = eff.reindex(d1.index + pd.Timedelta(minutes=1), method="ffill").fillna(0.0).values
    ok = at >= float(vmin)
    return ok if mode == "trend" else ~ok


def prepare(df: pd.DataFrame, ptf="5") -> pd.DataFrame:
    d = add_profile_levels(df, ptf)
    h, l, c = d["high"], d["low"], d["close"]
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    up, dn = h.diff(), -l.diff()
    pdm = pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=d.index)
    mdm = pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=d.index)
    a = 1 / 14
    atr = tr.ewm(alpha=a, adjust=False).mean()
    pdi = 100 * pdm.ewm(alpha=a, adjust=False).mean() / atr
    mdi = 100 * mdm.ewm(alpha=a, adjust=False).mean() / atr
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    d["adx"] = dx.ewm(alpha=a, adjust=False).mean()
    d["atr"] = atr
    d["ema50"] = c.ewm(span=50, adjust=False).mean()
    d["ema_prev"] = d["ema50"].shift(1)
    d["vol_avg"] = d["volume"].rolling(20).mean()
    # VWAP ديال النهار (UTC) + الساعة: للفلاتر ديال خطة 2
    tp_ = (h + l + c) / 3
    v_ = d["volume"].where(d["volume"] > 0, 1.0)
    day = d.index.normalize()
    d["vwap_d"] = (tp_ * v_).groupby(day).cumsum() / v_.groupby(day).cumsum()
    d["hr"] = d.index.hour
    return d


def strength(row, side: str) -> float:
    rng = row.high - row.low
    adx_s = min(row.adx / 50, 1.0) if pd.notna(row.adx) else 0.0
    body = (row.open - row.close) if side == "short" else (row.close - row.open)
    body_s = max(body, 0) / rng if rng > 0 else 0.0
    vol_s = min(row.volume / row.vol_avg / 2, 1.0) if pd.notna(row.vol_avg) and row.vol_avg > 0 else 0.0
    slope = row.ema50 - row.ema_prev if pd.notna(row.ema_prev) else 0.0
    slope = -slope if side == "short" else slope
    slope_s = min(max(slope, 0) / (0.1 * row.atr), 1.0) if row.atr > 0 else 0.0
    return round(100 * (0.4 * adx_s + 0.2 * body_s + 0.2 * vol_s + 0.2 * slope_s), 1)


# ───────────────────────── الإشارة ─────────────────────────
def close_index(close, strength_v: float, n_active: int) -> int:
    """رقم هدف الإغلاق (1..n): يدوي، ولا «auto» = حسب قوة الحركة."""
    if str(close).lower() in ("auto", "", "none"):
        return n_targets(strength_v, n_active)
    return max(1, min(n_active, int(float(close))))


def check_signal(row, sl_buffer: float = SL_BUFFER, tps=TPS_DEFAULT, close="auto"):
    """كيرجع dict ديال الصفقة ولا None. row = شمعة 1m مسدودة."""
    if np.isnan(row.vah):
        return None
    levels = {"VAH": row.vah, "VAL": row.val}
    sells = [k for k, L in levels.items() if row.high > L and row.close < L]
    buys = [k for k, L in levels.items() if row.low < L and row.close > L]
    if (sells and buys) or not (sells or buys):
        return None
    side = "short" if sells else "long"
    sgn = -1 if side == "short" else 1
    entry = float(row.close)
    sl = row.high + sl_buffer if side == "short" else row.low - sl_buffer
    st = strength(row, side)
    act = clean_tps(tps)
    dists = act[:close_index(close, st, len(act))]
    volr = float(row.volume / row.vol_avg) if pd.notna(row.vol_avg) and row.vol_avg > 0 else 0.0
    rng = row.high - row.low
    wick = (row.high - max(row.open, row.close)) if side == "short" else (min(row.open, row.close) - row.low)
    return dict(side=side, level="+".join(sells or buys), entry=entry, sl=float(sl),
                tps=[entry + sgn * x for x in dists], strength=st, volr=round(volr, 2),
                wick_r=round(float(100 * wick / rng), 1) if rng > 0 else 0.0,
                body_r=round(float(100 * abs(row.close - row.open) / rng), 1) if rng > 0 else 0.0,
                hr=int(row.hr), vw=round(float(row.close - row.vwap_d), 2),
                vah=float(row.vah), poc=float(row.poc), val=float(row.val))


def _to_df(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    if not isinstance(df.index, pd.DatetimeIndex):
        df["time"] = pd.to_datetime(df["time"], unit="ms" if np.issubdtype(df["time"].dtype, np.number) else None)
        df = df.set_index("time")
    return df.sort_index()


def sl_too_big(sig, max_sl) -> bool:
    """واش المسافة من الدخول للـ SL كتفوت «أقصى SL»؟ (0 = بلا حد)"""
    return bool(sig) and float(max_sl or 0) > 0 and abs(sig["entry"] - sig["sl"]) > float(max_sl) + 1e-9


def latest_signal(df: pd.DataFrame, sl_buffer: float = SL_BUFFER, ptf="5", tps=TPS_DEFAULT, close="auto",
                  max_sl: float = 0.0, min_str: float = 0.0, min_vol: float = 0.0,
                  min_sl: float = 0.0, min_w: float = 0.0, max_wick: float = 0.0, ex: dict | None = None):
    """للبوت المباشر: df = شموع 1m مسدودة فقط. كيرجع None إلا كان الـ SL كبير على «أقصى SL»."""
    d = prepare(_to_df(df), ptf)
    sig = check_signal(d.iloc[-1], sl_buffer, tps, close)
    if sl_too_big(sig, max_sl) or weak_signal(sig, min_str, min_vol, min_sl, min_w, max_wick, ex):
        return None
    if sig:
        sig["time"] = str(d.index[-1])
    return sig


# ───────────────────────── الباكتيست ─────────────────────────
# ───────────────────────── تقرير أسباب الخسارة ─────────────────────────
STATE_N = 20             # عدد شموع الفريم الكبير لحساب حالة السوق
MARKET = {2: "صاعد بقوة", -2: "هابط بقوة", 1: "متقلب (صاعد شوية)", -1: "متقلب (هابط شوية)", 0: "عرضي"}


def state_series(tf: pd.DataFrame) -> pd.Series:
    """حالة السوق على الفريم الكبير: كفاءة الحركة + الاتجاه على آخر STATE_N شمعة."""
    n = STATE_N
    move = tf["close"] - tf["open"].shift(n - 1)
    rng = (tf["high"].rolling(n).max() - tf["low"].rolling(n).min()).replace(0, np.nan)
    eff = (move.abs() / rng).fillna(0.0)
    sgn = np.sign(move.fillna(0.0))
    out = np.where(eff >= 0.5, 2 * sgn, np.where(eff >= 0.25, sgn, 0)).astype(int)
    out = pd.Series(out, index=tf.index)
    out.iloc[:n] = 0
    return out


def state_mask(d1: pd.DataFrame, tf_min: int, tf_cs: list | None = None):
    tf_min = int(tf_min)
    tf = _ohlcv(tf_cs) if tf_cs else d1.resample("%dmin" % tf_min, label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna()
    st = state_series(tf)
    st.index = st.index + pd.Timedelta(minutes=tf_min)
    return st.reindex(d1.index + pd.Timedelta(minutes=1), method="ffill").fillna(0).astype(int).values


def _bucket(v, edges, labels):
    for e, lb in zip(edges, labels):
        if v < e:
            return lb
    return labels[-1]


def trade_features(row, sig, state: int, trend: int, tf_label: str) -> dict:
    """الأسباب الممكنة ديال الصفقة ملي دخلات."""
    short = sig["side"] == "short"
    side = "بيع" if short else "شراء"
    rng = row.high - row.low
    wick = (row.high - max(row.open, row.close)) if short else (min(row.open, row.close) - row.low)
    wr = 100 * wick / rng if rng > 0 else 0
    volr = row.volume / row.vol_avg if row.vol_avg and row.vol_avg > 0 else 1
    sld = abs(sig["entry"] - sig["sl"])
    width = row.vah - row.val
    hr = row.Index.hour
    with_tr = "بلا اتجاه" if trend == 0 else ("مع الاتجاه" if (trend == 1) != short else "عكس الاتجاه")
    return {
        "النوع": side,
        "المستوى": sig["level"],
        "حالة السوق (%s)" % tf_label: MARKET[state],
        "النوع × حالة السوق": "%s · %s" % (side, MARKET[state]),
        "الاتجاه (%s)" % tf_label: with_tr,
        "مسافة الـ SL": _bucket(sld, [2, 3, 4, 5], ["أقل من 2", "2–3", "3–4", "4–5", "أكثر من 5"]),
        "الذيل / الشمعة": _bucket(wr, [30, 50, 70], ["أقل من 30%", "30–50%", "50–70%", "أكثر من 70%"]),
        "الفوليوم / المتوسط": _bucket(volr, [0.8, 1.2, 2], ["ضعيف (<0.8)", "عادي (0.8–1.2)", "قوي (1.2–2)", "قوي بزاف (>2)"]),
        "قوة الحركة": _bucket(sig["strength"], [30, 50, 70], ["أقل من 30%", "30–50%", "50–70%", "أكثر من 70%"]),
        "عرض البروفايل (VAH−VAL)": _bucket(width, [5, 10, 20], ["أقل من 5", "5–10", "10–20", "أكثر من 20"]),
        "الوقت (UTC)": _bucket(hr, [7, 12, 16, 20], ["آسيا 00–07", "لندن 07–12", "لندن+نيويورك 12–16",
                                                     "نيويورك 16–20", "الليل 20–24"]),
    }


MIN_CAUSE_N = 20         # أقل عدد صفقات باش يتعتبر السبب حقيقي وماشي صدفة


def loss_report(trades: list, min_share: float = 0.05) -> dict:
    """لكل سبب: شحال من رابحة وخاسرة. والأسباب الرئيسية = لي إلا حيدناها كتزيد النقط بزاف."""
    tot = len(trades)
    if not tot:
        return {}
    base_pts = sum(t["pts"] for t in trades)
    base_w = sum(t["pts"] > 0 for t in trades)
    factors = {}
    for t in trades:
        for f, b in t["feat"].items():
            # رابحة = سدات بربح (حتى بالـ SL المتحرك) · خاسرة = سدات بناقص · تعادل = سدات بزيرو
            g = factors.setdefault(f, {}).setdefault(b, [0, 0, 0.0, 0, 0.0])
            k = 0 if t["pts"] > 0 else (1 if t["pts"] < 0 else 3)
            g[k] += 1
            g[2] += t["pts"]
            if t["pts"] < 0:
                g[4] += t["pts"]
    table, causes = {}, []
    for f, bs in factors.items():
        rows = []
        for b, (w, l, p, e, lp) in bs.items():
            n = w + l + e
            rows.append({"b": b, "n": n, "w": w, "l": l, "e": e, "wr": round(100 * w / n, 1), "pts": round(p, 1),
                         "lpts": round(lp, 1)})
            if n >= max(MIN_CAUSE_N, min_share * tot) and p < 0 and n < tot:   # سبب بصفقات قليلة = صدفة
                rest = tot - n
                causes.append({"f": f, "b": b, "n": n, "w": w, "l": l, "e": e, "lpts": round(lp, 1),
                               "wr": round(100 * w / n, 1), "pts": round(p, 1),
                               "after_n": rest, "after_wr": round(100 * (base_w - w) / rest, 1),
                               "after_pts": round(base_pts - p, 1)})
        table[f] = sorted(rows, key=lambda r: r["pts"])
    causes.sort(key=lambda c: c["pts"])          # الأسباب لي كتخسر أكثر هوما اللولين
    return {"causes": causes[:6], "table": table, "base": {"n": tot, "wr": round(100 * base_w / tot, 1),
                                                           "pts": round(base_pts, 1),
                                                           "w": base_w, "l": sum(t["pts"] < 0 for t in trades),
                                                           "e": sum(t["pts"] == 0 for t in trades)}}


def daily_report(trades: list, d1: pd.DataFrame) -> list:
    """لكل نهار: النقط وعدد الصفقات وحالة السوق ديال النهار (من شموع 1m)."""
    if not trades:
        return []
    day = d1.resample("1D").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    out = []
    for dt, r in day.iterrows():
        key = dt.strftime("%Y-%m-%d")
        ts = [t for t in trades if t["day"] == key]
        if not ts:
            continue
        rng = r.high - r.low
        mv = r.close - r.open
        eff = abs(mv) / rng if rng > 0 else 0
        stt = MARKET[int(np.sign(mv)) * (2 if eff >= 0.5 else 1) if eff >= 0.25 else 0]
        out.append({"day": key, "n": len(ts), "w": sum(t["pts"] > 0 for t in ts),
                    "buy": sum(t["side"] == "long" for t in ts), "sell": sum(t["side"] == "short" for t in ts),
                    "pts": round(sum(t["pts"] for t in ts), 1), "state": stt,
                    "move": round(float(mv), 1), "range": round(float(rng), 1)})
    return out


MFE_BARS = 240           # أقصى مدة (شموع 1m) لقياس شحال مشى السعر فصالحنا


def excursion(H, L, i: int, entry: float, sl: float, short: bool, tp1_dist: float, bars: int = MFE_BARS):
    """شحال مشى السعر فصالحنا (نقط) قبل ما يضرب الـ SL الأصلي، وواش ضرب الـ SL قبل ما يوصل للهدف 1."""
    mfe, reached = 0.0, False
    for j in range(i + 1, min(len(H), i + 1 + bars)):
        if (H[j] >= sl) if short else (L[j] <= sl):
            return round(mfe, 2), not reached
        fav = (entry - L[j]) if short else (H[j] - entry)
        mfe = max(mfe, fav)
        if mfe >= tp1_dist:
            reached = True
    return round(mfe, 2), False


PATH_LEVELS = (0.5, 1, 1.5, 2, 2.5, 3, 3.5, 4, 5, 6, 7.5, 10)
PATH_EPS = 0.1      # أقل من هادا (نقط) ما كنحسبوهش «ربح» ولا «خسارة» (كيفاش بدات)
LEG_EPS = 0.5       # المسار: ما كنسجلو قمة ولا قاع جديد حتى يدوز الثمن ±0.5 نقطة (باش ما نعدّوش الضجيج)


def trade_path(O, H, L, C, i: int, j: int, entry: float, short: bool, final: float) -> dict:
    """المسار ديال الصفقة من الدخول (إغلاق الشمعة i) حتى الخروج (الشمعة j):
    كيفاش بدات (ربح ولا خسارة)، أقصى ربح وأقصى خسارة، والقمم والقيعان بالترتيب (+1.5 → −2 → +2.5 …).
    داخل كل شمعة: الشمعة الخضرا كنعتبرو الـ Low جا قبل الـ High، والحمرا بالعكس.
    الشمعة ديال الخروج ما كندخلوهاش (ما كنعرفوش الترتيب ديالها)، كنزيدو غير النتيجة النهائية."""
    pts = []
    for k in range(i + 1, j):
        seq = (L[k], H[k]) if C[k] >= O[k] else (H[k], L[k])
        for p in seq:
            pts.append((entry - p) if short else (p - entry))
    pts.append(float(final))
    mfe = max([0.0] + [x for x in pts[:-1]] + [final])
    mae = min([0.0] + [x for x in pts[:-1]] + [final])
    first = next((("ربح" if x > 0 else "خسارة") for x in pts if abs(x) >= PATH_EPS), "ربح" if final > 0 else "خسارة")
    legs, cur = [], None          # القمم والقيعان: كل ما كيتبدل الاتجاه (ربح ↔ خسارة) كنسجلو أقصى نقطة
    for x in pts:
        sg = 1 if x >= LEG_EPS else (-1 if x <= -LEG_EPS else 0)
        if sg == 0:
            continue
        if cur is None or sg != cur[0]:
            if cur:
                legs.append(round(float(cur[1]), 2))
            cur = [sg, x]
        elif abs(x) > abs(cur[1]):
            cur[1] = x
    if cur:
        legs.append(round(float(cur[1]), 2))
    if not legs or abs(legs[-1] - round(float(final), 2)) > 0.011:
        legs.append(round(float(final), 2))          # النتيجة النهائية ديما فالأخير
    if len(legs) > 8:
        legs = legs[:3] + ["…"] + legs[-4:]
    return {"pmfe": round(float(mfe), 2), "pmae": round(float(mae), 2), "first": first, "legs": legs,
            "green": bool(mfe >= PATH_EPS)}


def paths_report(trades: list) -> dict:
    """جدول المسار: شحال بداو بربح ولا بخسارة، شحال ما ربحو حتى سنت،
    ولكل مستوى ديال النقط: شحال وصلو ليه، وشحال منهم رجعو تسدّو بخسارة."""
    ts = [t for t in trades if "pmfe" in t]
    n = len(ts)
    if not n:
        return None
    rows = []
    for lv in PATH_LEVELS:
        r = [t for t in ts if t["pmfe"] >= lv]
        lost = sum(1 for t in r if t["pts"] < 0)
        be = sum(1 for t in r if t["pts"] == 0)
        rows.append({"lv": lv, "n": len(r), "pct": round(100 * len(r) / n, 1), "lost": lost, "be": be,
                     "lost_pct": round(100 * lost / len(r), 1) if r else 0})
    losers = [t for t in ts if t["pts"] < 0]
    return {"n": n,
            "start_win": sum(1 for t in ts if t["first"] == "ربح"),
            "start_loss": sum(1 for t in ts if t["first"] == "خسارة"),
            "never_green": sum(1 for t in ts if not t["green"]),
            "never_green_lost": sum(1 for t in ts if not t["green"] and t["pts"] < 0),
            "losers": len(losers),
            "losers_green": sum(1 for t in losers if t["green"]),
            "losers_avg_mfe": round(float(sum(t["pmfe"] for t in losers) / len(losers)), 2) if losers else 0,
            "avg_mfe": round(float(sum(t["pmfe"] for t in ts) / n), 2),
            "avg_mae": round(float(sum(t["pmae"] for t in ts) / n), 2),
            "rows": rows}


VOL_GROUPS = [(0, 1.2, "أقل من 1.2"), (1.2, 1.5, "1.2–1.5"), (1.5, 2, "1.5–2"),
              (2, 2.5, "2–2.5"), (2.5, 3, "2.5–3"), (3, 1e9, "3 فما فوق")]


def _pct(vals, q):
    return round(float(np.percentile(vals, q)), 1) if len(vals) else 0.0


def targets_report(trades: list) -> dict:
    """الأهداف حسب الإحصاء: لكل مجموعة فوليوم ولكل حالة سوق، شحال وصلو 80% و 50% من الصفقات."""
    def row(ts, label):
        m = [t["mfe"] for t in ts]
        n = len(ts)
        return {"b": label, "n": n,
                "wr": round(100 * sum(t["pts"] > 0 for t in ts) / n, 1) if n else 0,
                "pts": round(sum(t["pts"] for t in ts), 1),
                "avg": round(sum(t["pts"] for t in ts) / n, 2) if n else 0,
                "p80": _pct(m, 20),            # الرقم لي وصلو ليه 80% من الصفقات
                "p50": _pct(m, 50),            # الرقم لي وصلو ليه نص الصفقات
                "slf": round(100 * sum(t["sl_first"] for t in ts) / n, 1) if n else 0}
    by_vol = [row([t for t in trades if lo <= t["volr"] < hi], lb) for lo, hi, lb in VOL_GROUPS]
    states = sorted({t["state"] for t in trades}, key=lambda x: list(MARKET.values()).index(x))
    by_state = []
    for stn in states:
        ts = [t for t in trades if t["state"] == stn]
        r = row(ts, stn)
        r["vol"] = round(sum(t["volr"] for t in ts) / len(ts), 2)
        r["vol12"] = round(100 * sum(t["volr"] >= 1.2 for t in ts) / len(ts), 1)
        by_state.append(r)
    return {"by_vol": [r for r in by_vol if r["n"]], "by_state": by_state,
            "all": row(trades, "الكل") if trades else None}


# ───────────── الأهداف والـ SL النسبيين ─────────────
STAT_N, STAT_MIN = 50, 20     # آخر 50 إشارة · أقل من 20 = كنخدمو بالأهداف اليدوية


def raw_events(rows, H, L, sl_buffer: float) -> list:
    """كل إشارات الرفض الخام (بلا فلاتر): (المؤشر لي كتولي فيه معروفة، شحال مشى الثمن فصالحها قبل SL الذيل).
    كتولي معروفة غير من بعد ما كتسالي (SL ولا 240 شمعة)، باش ما نشوفوش المستقبل."""
    ev = []
    n = len(rows)
    for i in range(n):
        sig = check_signal(rows[i], sl_buffer, (1,), "1")
        if not sig:
            continue
        short = sig["side"] == "short"
        e, sl, mfe, end = sig["entry"], sig["sl"], 0.0, min(n - 1, i + MFE_BARS)
        for j in range(i + 1, min(n, i + 1 + MFE_BARS)):
            if (H[j] >= sl) if short else (L[j] <= sl):
                end = j
                break
            mfe = max(mfe, (e - L[j]) if short else (H[j] - e))
        ev.append((end + 1, round(float(mfe), 2), i))
    ev.sort()
    return ev


def stat_value(hist: list, p: float) -> float:
    """الربح لي كتوصل ليه p% من آخر الإشارات (0 إلا كانت قليلة)."""
    h = hist[-STAT_N:]
    if p <= 0 or len(h) < STAT_MIN:
        return 0.0
    return round(float(np.percentile(h, 100 - p)), 2)


def live_stat(df: pd.DataFrame, ptf, sl_buffer: float, p: float) -> tuple:
    """للبوت: الهدف 1 من الإحصاء دابا (من آخر الإشارات لي سالاو) · كيرجع (القيمة، عدد الإشارات)."""
    d = prepare(_to_df(df), ptf)
    rows = list(d.itertuples())
    ev = raw_events(rows, d["high"].values, d["low"].values, sl_buffer)
    hist = [x[1] for x in ev if x[0] <= len(rows) - 1]
    return stat_value(hist, p), len(hist)


def apply_rel(sig: dict, man_tps, close, tgt: float, slk: float) -> dict:
    """tgt > 0: الهدف 1 = tgt، والأهداف الأخرى بنفس النسب ديال الأهداف اليدوية.
    slk > 0: مسافة الـ SL = slk × الهدف 1 (من الدخول)."""
    if not sig or (tgt <= 0 and slk <= 0):
        return sig
    act = list(man_tps)
    if tgt > 0:
        f = tgt / act[0]
        act = [x * f for x in act]
    k = close_index(close, sig["strength"], len(act))
    sgn = -1 if sig["side"] == "short" else 1
    out = dict(sig, tps=[sig["entry"] + sgn * x for x in act[:k]], tp1d=round(act[0], 2))
    if slk > 0:
        out["sl"] = sig["entry"] - sgn * slk * act[0]
    return out


def run_backtest(df: pd.DataFrame, sl_buffer: float = SL_BUFFER, ptf="5",
                 rg: dict | None = None, tps=TPS_DEFAULT, gap: float = GAP_DEFAULT, close="auto",
                 max_sl: float = 0.0, trend: dict | None = None,
                 min_str: float = 0.0, min_vol: float = 0.0, _pre: dict | None = None, lite: bool = False,
                 tr: dict | None = None, min_sl: float = 0.0, min_w: float = 0.0,
                 wk: dict | None = None, news: dict | None = None, max_wick: float = 0.0,
                 rel: dict | None = None, ex: dict | None = None) -> dict:
    """trend = {"method": off|ema|struct|delta|combo, "tf": دقائق, "cs": شموع الفريم الكبير (اختياري)}
    _pre = {"d", "tmask", "smask", "cmask", "sigs"}: داتا محضرة من قبل (للإصلاح التلقائي) · lite: بلا تقارير"""
    """rg = {"mode": all|range|trend, "tf": دقائق, "n": شموع, "min": أقل كفاءة للترند}"""
    man_tps = clean_tps(tps)        # المسافات اليدوية
    tr = tr or {}
    tr_mode, tr_val = str(tr.get("mode", "tp")), float(tr.get("val") or 0)
    tr_start0 = float(tr.get("start") or 0)                     # 0 = من الهدف 1 (ديال كل صفقة)
    d = _pre["d"] if _pre else prepare(_to_df(df), ptf)
    rows = _pre["rows"] if _pre else list(d.itertuples())
    idx = d.index
    H, L = d["high"].values, d["low"].values
    O, C = d["open"].values, d["close"].values
    rg = rg or {}
    mask = None if _pre else regime_mask(d, rg.get("mode", "all"), rg.get("tf", 15), rg.get("n", 48), rg.get("min", 0.3))
    trades, i, n, skipped, sl_skipped, tr_skipped = [], 0, len(rows), 0, 0, 0
    weak_skipped = {"str": 0, "vol": 0, "sl": 0, "w": 0, "wr": 0, "body": 0, "hr": 0, "vw": 0}
    rel = rel or {}
    tgt_p, slk = float(rel.get("p") or 0), float(rel.get("slk") or 0)
    if tgt_p > 0:
        evs = _pre["ev"] if _pre else raw_events(rows, H, L, sl_buffer)
    else:
        evs = []
    ev_k, hist, rel_n = 0, [], {"stat": 0, "fixed": 0}
    wk_skipped, news_skipped = 0, 0
    news = news if news and int(news.get("on", 0)) else None   # التوقف قرب الأخبار القوية
    if news:
        import feed
    wk = wk if wk and int(wk.get("on", 0)) else None     # التوقف فالويكاند وعند الافتتاح
    trend = trend or {}
    r_tf = int(trend.get("tf", 5))
    if _pre:
        tmask, smask, cmask = _pre["tmask"], _pre["smask"], _pre["cmask"]
    else:
        tmask = trend_mask(d, trend.get("method", "off"), trend.get("tf", 5), trend.get("cs"))
        # للتقرير: حالة السوق والاتجاه المجموع على فريم الاتجاه (حتى إلا كان الفلتر مطفي)
        smask = state_mask(d, r_tf, trend.get("cs"))
        cmask = tmask if trend.get("method") == "combo" else trend_mask(d, "combo", r_tf, trend.get("cs"))
    tf_label = "%dm" % r_tf if r_tf < 60 else ("%dh" % (r_tf // 60) if r_tf < 1440 else "1D")

    while i < n - 1:
        if _pre:                          # الإشارات محسوبة مرة وحدة: غير كنعاودو الأهداف حسب «هدف الإغلاق»
            sig = _pre["sigs"][i]
            if sig:
                act = man_tps
                k = close_index(close, sig["strength"], len(act))
                sgn0 = -1 if sig["side"] == "short" else 1
                sig = dict(sig, tps=[sig["entry"] + sgn0 * x for x in act[:k]])
        else:
            sig = check_signal(rows[i], sl_buffer, man_tps, close)
        if sig and mask is not None and not mask[i]:
            skipped += 1                  # إشارة فحالة سوق ماشي المختارة
            sig = None
        if sig and wk and weekend_block(int(idx[i].value // 1_000_000), wk["fri"], wk["sun"], wk["after"]):
            wk_skipped += 1               # الويكاند ولا وقت الافتتاح
            sig = None
        if sig and news and feed.news_block(int(idx[i].value // 1_000_000) + 60000, news["before"], news["after"], news["imp"]):
            news_skipped += 1             # قرب خبر قوي
            sig = None
        if sl_too_big(sig, max_sl):
            sl_skipped += 1               # الـ SL كبير على «أقصى SL»
            sig = None
        if sig and tmask is not None and trend_blocks(sig["side"], tmask[i]):
            tr_skipped += 1               # عكس الاتجاه ولا بلا اتجاه
            sig = None
        why = weak_signal(sig, min_str, min_vol, min_sl, min_w, max_wick, ex)
        if why:
            weak_skipped[why] += 1        # القوة ولا الفوليوم تحت الحد
            sig = None
        if not sig:
            i += 1
            continue
        if tgt_p > 0 or slk > 0:                          # الأهداف والـ SL النسبيين
            while ev_k < len(evs) and evs[ev_k][0] <= i:
                hist.append(evs[ev_k][1])
                ev_k += 1
            tv = stat_value(hist, tgt_p)
            rel_n["stat" if tv > 0 else "fixed"] += 1 if tgt_p > 0 else 0
            sig = apply_rel(sig, man_tps, close, tv, slk)
        short = sig["side"] == "short"
        sgn = -1 if short else 1
        entry, sl, sig_tps = sig["entry"], sig["sl"], sig["tps"]
        tps = sig_tps               # مستويات الأهداف ديال هاد الصفقة
        pnl, hits, result, j, done = 0.0, 0, "open", i, False
        locked, best = 0, entry     # آخر هدف تقفل عليه الـ SL المتحرك · أحسن سعر وصل ليه
        for j in range(i + 1, n):
            r = rows[j]
            if (r.high >= sl) if short else (r.low <= sl):      # SL أولا (محافظ)
                pnl = sgn * (sl - entry)
                result = "trail" if (locked or pnl > 0) else "sl"
                done = True
                break
            fav = r.low if short else r.high
            best = min(best, fav) if short else max(best, fav)
            hits = max(hits, sum(1 for tp in tps if sgn * (fav - tp) >= 0))
            if hits >= len(tps):                                 # هدف الإغلاق
                pnl = sgn * (tps[-1] - entry)
                result, done = "tp", True
                break
            # SL متحرك: تجاوز TPk + الفارق -> SL فـ TPk (كيطبق من الشمعة الجاية)
            for k in range(len(tps) - 1):
                if k + 1 > locked and sgn * (fav - (tps[k] + sgn * gap)) >= 0:
                    locked, sl = k + 1, better_sl(sl, tps[k], sgn)
            # SL لي كيتبع السعر (إلا كان مشعول)
            sl = better_sl(sl, trail_level(tr_mode, tr_val, tr_start0 or sig.get("tp1d", man_tps[0]),
                                           entry, sgn, best), sgn)
        if not done:   # الداتا سالات والصفقة مازال مفتوحة
            pnl = sgn * (rows[j].close - entry)

        if lite:
            trades.append({"pts": round(pnl, 2), "side": sig["side"], "level": sig["level"], "tps": tps,
                           "result": result})
            i = j + 1
            continue
        trades.append(dict(
            time=idx[i].strftime("%m-%d %H:%M"), exit_time=idx[j].strftime("%m-%d %H:%M"),
            side=sig["side"], level=sig["level"], strength=sig["strength"],
            entry=round(entry, 2), sl=round(sig["sl"], 2), tps=[round(t, 2) for t in tps],
            hits=hits, result=result, pts=round(pnl, 2), day=idx[i].strftime("%Y-%m-%d"),
            volr=sig.get("volr", 0), state=MARKET[int(smask[i])],
            **dict(zip(("mfe", "sl_first"), excursion(H, L, i, entry, sig["sl"], short, man_tps[0]))),
            **trade_path(O, H, L, C, i, j, entry, short, pnl),
            feat=trade_features(rows[i], sig, int(smask[i]), int(cmask[i]), tf_label)))
        i = j + 1

    st = _stats(trades)
    st["rg_skipped"] = skipped
    st["sl_skipped"] = sl_skipped
    report = None if lite else {"loss": loss_report(trades), "daily": daily_report(trades, d),
                                "targets": targets_report(trades), "paths": paths_report(trades)}
    st["tr_skipped"] = tr_skipped
    st["str_skipped"] = weak_skipped["str"]
    st["vol_skipped"] = weak_skipped["vol"]
    st["minsl_skipped"] = weak_skipped["sl"]
    st["wk_skipped"] = wk_skipped
    st["wick_skipped"] = weak_skipped["wr"]
    st["ex_skipped"] = {"body": weak_skipped["body"], "hr": weak_skipped["hr"], "vw": weak_skipped["vw"]}
    st["rel"] = dict(rel_n, p=tgt_p, slk=slk, now=stat_value(hist, tgt_p) if tgt_p > 0 else 0)
    st["news_skipped"] = news_skipped
    st["w_skipped"] = weak_skipped["w"]
    return dict(stats=st, trades=trades, report=report)


def _stats(trades: list) -> dict:
    if not trades:
        return dict(trades=0, win_rate=0)
    pts = [t["pts"] for t in trades]
    wins = [p for p in pts if p > 0]
    loss = [p for p in pts if p < 0]
    by_level = {}
    for lv in ("VAH", "VAL"):
        g = [t for t in trades if lv in t["level"].split("+")]
        by_level[lv] = dict(trades=len(g), pts=round(sum(t["pts"] for t in g), 1),
                            win_rate=round(100 * sum(t["pts"] > 0 for t in g) / len(g), 1) if g else 0)
    return dict(
        trades=len(trades),
        win_rate=round(100 * len(wins) / len(trades), 1),
        total_pts=round(sum(pts), 1),
        profit_factor=round(sum(wins) / abs(sum(loss)), 2) if loss else None,
        shorts=sum(t["side"] == "short" for t in trades),
        longs=sum(t["side"] == "long" for t in trades),
        strong=sum(len(t["tps"]) > 1 for t in trades),
        by_n={str(k): sum(len(t["tps"]) == k for t in trades) for k in range(1, MAX_TPS + 1)
              if any(len(t["tps"]) == k for t in trades)},
        wins=len(wins), losses=len(loss), be=sum(1 for p in pts if p == 0),
        tp_full=sum(t["result"] == "tp" for t in trades),
        sl=sum(t["result"] == "sl" for t in trades),
        trail=sum(t["result"] == "trail" for t in trades),
        by_level=by_level,
    )


# ───────────────────────── الربط مع app.py ─────────────────────────
def backtest_candles(cs: list, opts: dict | None = None, last_n: int = 30) -> dict:
    """cs = شموع 1m {t(ms), o, h, l, c, v}.
    opts = {"sl_buffer": نقط, "profile_tf": 2|3|5, "rg": all|range|trend, "rg_tf": دقائق, "rg_n": شموع, "rg_min": 0-1,
            "tps": [أهداف يدوية], "gap": فارق الـ SL المتحرك, "close": auto|1..5}"""
    opts = opts or {}
    try:
        sl_buffer = float(opts.get("sl_buffer", SL_BUFFER))
    except (TypeError, ValueError):
        raise ValueError("قيمة SL غير صالحة")
    ptf = opts.get("profile_tf", "5")
    _ptf(ptf)
    try:
        tps = clean_tps(opts.get("tps") or TPS_DEFAULT)
        gap = float(opts.get("gap", GAP_DEFAULT))
    except (TypeError, ValueError) as e:
        raise ValueError(str(e) if "هدف" in str(e) else "قيم الأهداف ولا الفارق غير صالحة")
    if gap < 0:
        raise ValueError("الفارق خاصو يكون 0 ولا كثر")
    try:
        max_sl = float(opts.get("max_sl") or 0)
    except (TypeError, ValueError):
        raise ValueError("قيمة أقصى SL غير صالحة")
    if max_sl < 0:
        raise ValueError("أقصى SL خاصو يكون 0 ولا كثر")
    try:
        min_str = float(opts.get("min_str") or 0)
        min_vol = float(opts.get("min_vol") or 0)
    except (TypeError, ValueError):
        raise ValueError("قيمة أقل قوة ولا أقل فوليوم غير صالحة")
    if not (0 <= min_str <= 100) or min_vol < 0:
        raise ValueError("أقل قوة خاصها تكون بين 0 و 100، وأقل فوليوم 0 ولا كثر")
    try:
        min_sl = float(opts.get("min_sl") or 0)
        min_w = float(opts.get("min_w") or 0)
    except (TypeError, ValueError):
        raise ValueError("قيمة أقل SL ولا أقل عرض البروفايل غير صالحة")
    if min_sl < 0 or min_w < 0:
        raise ValueError("أقل SL وأقل عرض البروفايل خاصهم يكونو 0 ولا كثر")
    try:
        max_wick = float(opts.get("max_wick") or 0)
        rel = {"p": float(opts.get("tgt_p") or 0), "slk": float(opts.get("slk") or 0)}
    except (TypeError, ValueError):
        raise ValueError("قيم الذيل ولا الأهداف النسبيين غير صالحة")
    if not 0 <= max_wick <= 100 or not 0 <= rel["p"] < 100 or rel["slk"] < 0:
        raise ValueError("الذيل بين 0 و 100 · نسبة الهدف بين 0 و 99 · الـ SL النسبي 0 ولا كثر")
    ex = ex_opts(opts)
    trend = {"method": str(opts.get("trend", "combo")), "tf": str(opts.get("trend_tf", "5")),
             "cs": opts.get("trend_cs")}
    if trend["method"] not in TREND_METHODS or trend["tf"] not in TREND_TFS:
        raise ValueError("فلتر الاتجاه ولا الفريم ديالو غير صالح")
    close = str(opts.get("close", "auto"))
    if close != "auto" and close not in ("1", "2", "3", "4", "5"):
        raise ValueError("هدف الإغلاق خاصو يكون من 1 حتى 5 ولا حسب القوة")
    try:
        rg = {"mode": str(opts.get("rg", "all")), "tf": int(float(opts.get("rg_tf", 15))),
              "n": int(float(opts.get("rg_n", 48))), "min": float(opts.get("rg_min", 0.3))}
    except (TypeError, ValueError):
        raise ValueError("قيم كفاءة الحركة غير صالحة")
    if sl_buffer < 0:
        raise ValueError("SL خاصو يكون 0 ولا كثر")
    df = pd.DataFrame(cs).rename(columns={"t": "time", "o": "open", "h": "high",
                                          "l": "low", "c": "close", "v": "volume"})
    if "volume" not in df:
        df["volume"] = 1.0
    df["time"] = pd.to_datetime(df["time"].astype("int64"), unit="ms")
    df = df.set_index("time")[["open", "high", "low", "close", "volume"]].astype(float)
    df = df[~df.index.duplicated(keep="last")].sort_index()
    tr = {"mode": str(opts.get("tr_mode", "tp")), "val": float(opts.get("tr_val") or 0),
          "start": float(opts.get("tr_start") or 0)}
    if tr["mode"] not in TRAIL_MODES or tr["val"] < 0 or tr["start"] < 0:
        raise ValueError("إعدادات الـ SL لي كيتبع السعر غير صالحة")
    res = run_backtest(df, sl_buffer, ptf, rg, tps, gap, close, max_sl, trend, min_str, min_vol, tr=tr,
                       min_sl=min_sl, min_w=min_w, wk=wk_opts(opts, "va_wk"), news=news_opts(opts, "va_news"),
                       max_wick=max_wick, rel=rel, ex=ex)
    res["trades"] = res["trades"][-last_n:][::-1]
    return res


if __name__ == "__main__":
    import sys, json
    if len(sys.argv) < 2:
        print("usage: python strategy_va_rejection.py data_1m.csv  (columns: time,open,high,low,close,volume)")
        sys.exit(1)
    res = run_backtest(pd.read_csv(sys.argv[1]))
    print(json.dumps(res["stats"], indent=2, ensure_ascii=False))


# ───────────────────────── الإصلاح التلقائي ─────────────────────────
# كيجرب قيم مختلفة لكل إعداد (واحد بواحد، بترتيب الأسباب)، على 70% الأولى من الأيام،
# كيختار القيمة لي كتعطي أكثر ربح صافي (من بعد السبريد) بعدد صفقات كافي،
# ومن بعد كيتأكد على 30% الأخيرة ديال الأيام لي ما جربش عليها.
OPT_GRID = [
    ("trend_tf", "va_ttf", "فريم الاتجاه", ["2", "3", "5", "10", "15"]),
    ("min_str", "va_minstr", "أقل قوة", [0, 30, 40, 50, 60, 70]),
    ("min_vol", "va_minvol", "أقل فوليوم", [0, 0.8, 1.0, 1.2, 1.5, 2.0]),
    ("min_sl", "va_minsl", "أقل SL", [0, 2.5, 3, 3.5, 4, 5]),
    ("min_w", "va_minw", "أقل عرض البروفايل", [0, 3, 5, 7, 10]),
    ("sl_buffer", "va_sl", "SL من الذيل", [1.0, 1.5, 2.0, 2.5, 3.0]),
    ("close", "va_close", "هدف الإغلاق", ["auto", "1", "2", "3", "4", "5"]),
    ("gap", "va_gap", "فارق الـ SL المتحرك", [0, 0.5, 1.0, 1.5]),
    ("ptf", "va_ptf", "فريم البروفايل", ["2", "3", "5"]),
    ("max_wick", "va_maxwick", "أقصى ذيل من الشمعة (%)", [0, 30, 40, 50, 70]),
    ("tgt_p", "va_tgt_p", "الهدف 1 من الإحصاء (% لي كيوصلو)", [0, 60, 65, 70, 75, 80, 85]),
    ("slk", "va_slk", "الـ SL النسبي (× الهدف 1)", [0, 0.8, 1.0, 1.2, 1.5, 2.0]),
    ("max_body", "va_maxbody", "أقصى جسم الشمعة (%)", [0, 30, 40, 50, 60, 70]),
    ("hours_off", "va_hours_off", "الساعات لي ما كنخدموش فيها", ["", "asia", "lon", "lonny", "ny", "night", "asia,night"]),
    ("vwap", "va_vwap", "البعد على VWAP (lt = قريب · gt = بعيد)", ["", "lt:2", "lt:3", "lt:5", "lt:8", "gt:2", "gt:3", "gt:5"]),
    ("trail", "va_tr", "الـ SL لي كيتبع السعر", ["tp", "dist:0.5", "dist:1", "dist:1.5", "dist:2", "dist:3",
                                              "pct:50", "pct:60", "pct:70", "pct:80"]),
]
TRAIN_SHARE = 0.7


def ex_opts(o: dict) -> dict:
    """فلاتر خطة 2 الزايدين: أقصى جسم %، الساعات، البعد على VWAP."""
    h = str(o.get("hours_off") or "")
    return {"max_body": float(o.get("max_body") or 0), "hours_off": "" if h == "-" else h,
            "vwap": str(o.get("vwap") or "")}


def wk_opts(o: dict, key: str) -> dict:
    """إعدادات التوقف فالويكاند/الافتتاح من الإعدادات (key = va_wk ولا f_wk = واش الخطة متوقفة)."""
    return {"on": int(float(o.get(key) or 0)), "fri": float(o.get("wk_fri", 21) or 0),
            "sun": float(o.get("wk_sun", 23) or 0), "after": float(o.get("wk_after", 2) or 0)}


def news_opts(o: dict, key: str) -> dict:
    """إعدادات التوقف قرب الأخبار (key = va_news ولا f_news)."""
    return {"on": int(float(o.get(key) or 0)), "before": float(o.get("news_before", 30) or 0),
            "after": float(o.get("news_after", 30) or 0), "imp": int(float(o.get("news_imp", 3) or 3))}


GOALS = ("net", "quality")


def goal_score(s: dict, goal: str = "net") -> float:
    """net = أكثر نقاط صافية · quality = ربح الصفقة × √عدد الصفقات:
    كيفضل صفقات قل وأقوى، بلا ما يختار 3 صفقات بالصدفة."""
    if goal == "quality":
        return round(s["avg"] * (s["n"] ** 0.5), 2) if s["n"] else 0.0
    return s["net"]


def optimize(cs: list, opts: dict | None = None, cost: float = 0.11, goal: str = "net") -> dict:
    opts = dict(opts or {})
    goal = goal if goal in GOALS else "net"
    cur = {
        "trend_tf": str(opts.get("trend_tf", "5")), "min_str": float(opts.get("min_str") or 0),
        "min_vol": float(opts.get("min_vol") or 0),
        "min_sl": float(opts.get("min_sl") or 0), "min_w": float(opts.get("min_w") or 0), "sl_buffer": float(opts.get("sl_buffer", SL_BUFFER)),
        "close": str(opts.get("close", "auto")), "gap": float(opts.get("gap", GAP_DEFAULT)),
        "ptf": str(opts.get("profile_tf", "5")).replace("min", "").replace("m", ""),
        "trail": "tp" if str(opts.get("tr_mode", "tp")) == "tp" else "%s:%g" % (opts.get("tr_mode"), float(opts.get("tr_val") or 0)),
        "max_wick": float(opts.get("max_wick") or 0), "tgt_p": float(opts.get("tgt_p") or 0),
        "slk": float(opts.get("slk") or 0),
    }
    cur.update(ex_opts(opts))
    tr_start = float(opts.get("tr_start") or 0)
    method = str(opts.get("trend") or "combo")
    method = "combo" if method == "off" else method
    tps = clean_tps(opts.get("tps") or TPS_DEFAULT)
    max_sl = float(opts.get("max_sl") or 0)
    df = _ohlcv(cs)
    cache = {}

    def data(ptf, ttf, slb):
        key_d = ("d", ptf)
        if key_d not in cache:
            d = prepare(df, ptf)
            cache[key_d] = (d, list(d.itertuples()))
        d, rows = cache[key_d]
        key_t = ("t", ptf, ttf)
        if key_t not in cache:
            tm = trend_mask(d, method, int(ttf))
            cache[key_t] = (tm, state_mask(d, int(ttf)))
        key_s = ("s", ptf, slb)
        if key_s not in cache:
            cache[key_s] = [check_signal(r, slb, tps, "5") for r in rows]
        return d, rows, cache[key_t][0], cache[key_t][1], cache[key_s]

    def events(ptf, slb):
        key_e = ("e", ptf, slb)
        if key_e not in cache:
            d, rows = cache[("d", ptf)]
            cache[key_e] = raw_events(rows, d["high"].values, d["low"].values, slb)
        return cache[key_e]

    def sim(p, part):
        d, rows, tm, sm, sigs = data(p["ptf"], p["trend_tf"], p["sl_buffer"])
        cut = int(len(rows) * TRAIN_SHARE)
        a, b = (0, cut) if part == "train" else (cut, len(rows))
        ev = ([(x[0] - a, x[1], x[2] - a) for x in events(p["ptf"], p["sl_buffer"]) if x[2] < b]
              if p["tgt_p"] > 0 else [])
        pre = {"d": d.iloc[a:b], "rows": rows[a:b], "tmask": tm[a:b], "smask": sm[a:b],
               "cmask": tm[a:b], "sigs": sigs[a:b], "ev": ev}
        tm_, tv_ = (p["trail"].split(":") + ["0"])[:2] if p["trail"] != "tp" else ("tp", "0")
        r = run_backtest(None, p["sl_buffer"], p["ptf"], None, tps, p["gap"], p["close"], max_sl,
                         {"method": method, "tf": int(p["trend_tf"])}, p["min_str"], p["min_vol"],
                         _pre=pre, lite=True, tr={"mode": tm_, "val": float(tv_), "start": tr_start},
                         min_sl=p["min_sl"], min_w=p["min_w"], wk=wk_opts(opts, "va_wk"),
                         news=news_opts(opts, "va_news"), max_wick=p["max_wick"],
                         rel={"p": p["tgt_p"], "slk": p["slk"]}, ex=ex_opts(p))
        pts = [t["pts"] for t in r["trades"]]
        n = len(pts)
        w = [x for x in pts if x > 0]
        lo = [x for x in pts if x < 0]
        return {"n": n, "wr": round(100 * len(w) / n, 1) if n else 0, "pts": round(sum(pts), 1),
                "net": round(sum(pts) - cost * n, 1),
                "pf": round(sum(w) / abs(sum(lo)), 2) if lo else None,
                "avg": round((sum(pts) - cost * n) / n, 2) if n else 0}

    base = dict(cur)
    b_train = sim(base, "train")
    min_n = max(10, int(0.2 * b_train["n"])) if goal == "net" else max(20, int(0.25 * b_train["n"]))
    sc = lambda s: goal_score(s, goal)
    best, best_s, steps = dict(base), b_train, []
    for _round in range(2):
        changed = False
        for key, cfg_key, label, values in OPT_GRID:
            if key == "close":
                values = [v for v in values if v == "auto" or int(v) <= len(tps)]
            for v in values:
                if v == best[key]:
                    continue
                trial = dict(best, **{key: v})
                s = sim(trial, "train")
                step = max(1.0 if goal == "net" else 0.1, 0.03 * abs(sc(best_s)))
                if s["n"] >= min_n and s["net"] > 0 and sc(s) > sc(best_s) + step:
                    steps.append({"key": key, "cfg": cfg_key, "label": label, "old": best[key], "new": v,
                                  "before": best_s["net"], "after": s["net"], "n": s["n"], "wr": s["wr"]})
                    best, best_s, changed = trial, s, True
        if not changed:
            break
    res = {
        "before": {"train": b_train, "test": sim(base, "test")},
        "after": {"train": best_s, "test": sim(best, "test")},
        "steps": steps, "cost": cost, "train_share": TRAIN_SHARE, "goal": goal,
        "settings": dict({cfg: best[k] for k, cfg, _l, _v in OPT_GRID if k != "trail"},
                         va_tr_mode=best["trail"].split(":")[0],
                         **({"va_tr_val": float(best["trail"].split(":")[1])} if best["trail"] != "tp" else {})),
        "changed": bool(steps),
    }
    bt, at = res["before"]["test"], res["after"]["test"]
    if not steps:
        res["verdict"] = "same"            # الإعدادات دابا هي الأحسن
    elif sc(at) >= sc(bt) and at["net"] > 0:
        res["verdict"] = "ok"              # تأكد على الأيام الأخرى
    elif sc(at) >= sc(bt):
        res["verdict"] = "weak"            # تحسن، ولكن مازال خاسر فالأيام الأخرى
    else:
        res["verdict"] = "fail"            # ما تأكدش: غالبا صدفة
    return res
