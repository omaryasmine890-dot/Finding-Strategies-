"""مصدر البيانات: MetaTrader 5.

الـ EA (F_Style_Bridge.mq5) يعمل داخل MT5 ويدفع الشموع إلى هذا الخادم،
والبوت والباكتيست يقرآن منها فقط، فلا فروقات أسعار بين الإشارة والتنفيذ.
"""
import os
import threading
import time

EXCHANGE = "mt5"
STALE_SEC = float(os.getenv("MT5_STALE_SEC", "20"))   # أقصى مدة بلا بيانات قبل اعتبار الـ EA متوقفاً
MAX_BARS = 100000                                      # أقصى عدد شموع محفوظة لكل (رمز، فريم)

_LOCK = threading.Lock()
_STORE = {}        # (SYMBOL, tf_min) -> {t_ms: [o, h, l, c, v]}
_PUSH = {}         # (SYMBOL, tf_min) -> وقت آخر دفعة حيّة
_HIST_DONE = {}    # (SYMBOL, tf_min) -> عدد الأيام المكتملة
_HIST_REQ = {}     # (SYMBOL, tf_min) -> عدد الأيام المطلوبة من MT5
_REFRESH = {}      # (SYMBOL, tf_min) -> وقت آخر تحديث طُلب للبروفايل
_TICK = {"symbol": "", "bid": 0.0, "ask": 0.0, "t": 0.0}
MIN_LIVE_BARS = 150     # أقل عدد شموع يحتاجه البوت ليعمل
PREFETCH_BARS = 3000    # عدد الشموع التي نطلبها مسبقاً للرسم البياني (للتحريك إلى الخلف)


class Pending(RuntimeError):
    """تاريخ الشموع مطلوب من MT5 ولم يصل بعد."""


def tf_minutes(tf):
    """يحوّل أي صيغة فريم (1، 5m، 1h، 4h، D) إلى دقائق."""
    s = str(tf).strip().lower()
    if s in ("d", "1d"):
        return 1440
    if s in ("w", "1w"):
        return 10080
    if s.endswith("min") and s[:-3].isdigit():
        return int(s[:-3])
    if s.endswith("m") and s[:-1].isdigit():
        return int(s[:-1])
    if s.endswith("h") and s[:-1].isdigit():
        return int(s[:-1]) * 60
    if s.isdigit():
        return int(s)
    raise ValueError("الفريم غير مدعوم: %s" % tf)


def _key(symbol, tf_min):
    return (str(symbol).strip().upper(), int(tf_min))


def push(symbol, tf, bars, bid=0.0, ask=0.0, mode="live", days=0, last=False):
    """يستقبل دفعة شموع من الـ EA. كل شمعة: [t_ms, o, h, l, c, v]."""
    key = _key(symbol, tf)
    now = time.time()
    with _LOCK:
        d = _STORE.setdefault(key, {})
        for b in bars:
            d[int(b[0])] = [float(x) for x in b[1:6]]
        if len(d) > MAX_BARS:
            for t in sorted(d)[:len(d) - MAX_BARS]:
                del d[t]
        if mode == "hist":
            if last:
                _HIST_DONE[key] = max(_HIST_DONE.get(key, 0), int(days))
                if _HIST_REQ.get(key, 0) <= int(days):
                    _HIST_REQ.pop(key, None)
        else:
            _PUSH[key] = now
            _TICK.update(symbol=key[0], bid=float(bid or 0), ask=float(ask or 0), t=now)


def _days_for(tf_min, bars):
    """عدد الأيام التقريبي الذي يغطي `bars` شمعة (مع هامش لعطلة نهاية الأسبوع)."""
    return int(bars * tf_min / 1440.0 * 1.5) + 2


def _want_bars(key, bars):
    """يطلب من الـ EA تاريخاً يكفي `bars` شمعة (يُستدعى والقفل مأخوذ). لا يكرر طلباً اكتمل."""
    days = _days_for(key[1], min(bars, MAX_BARS))
    if _HIST_DONE.get(key, 0) >= days or _HIST_REQ.get(key, 0) >= days:
        return False
    _HIST_REQ[key] = max(_HIST_REQ.get(key, 0), days)
    return True


def fetch_recent(symbol, tf, limit=200, exchange=EXCHANGE):
    """آخر الشموع من الأقدم للأحدث؛ آخر شمعة هي الجارية."""
    key = _key(symbol, tf_minutes(tf))
    now = time.time()
    with _LOCK:
        d = _STORE.get(key)
        lp = _PUSH.get(key, 0.0)
        if not d or now - lp > STALE_SEC:
            if lp:
                raise RuntimeError("الـ EA متوقف عن إرسال الشموع منذ %d ثانية، تحقق من MT5" % (now - lp))
            raise RuntimeError("بانتظار الـ EA من MT5 (الرمز %s، الفريم %s)" % (key[0], tf))
        if len(d) < min(int(limit), MIN_LIVE_BARS):
            _want_bars(key, MIN_LIVE_BARS)          # بعد إعادة تشغيل الخادم لا يبقى إلا آخر 3 شموع: اطلب التاريخ
        ts = sorted(d)[-int(limit):]
        return [{"t": t, "o": d[t][0], "h": d[t][1], "l": d[t][2], "c": d[t][3], "v": d[t][4]} for t in ts]


def history(symbol, tf_min, days):
    """شموع آخر `days` يوم للباكتيست. إن لم تكن جاهزة يُطلب تحميلها من MT5."""
    key = _key(symbol, tf_min)
    with _LOCK:
        if _HIST_DONE.get(key, 0) >= days and _STORE.get(key):
            cut = (time.time() - days * 86400) * 1000
            d = _STORE[key]
            return [{"t": t, "o": d[t][0], "h": d[t][1], "l": d[t][2], "c": d[t][3], "v": d[t][4]}
                    for t in sorted(d) if t >= cut]
        _HIST_REQ[key] = max(_HIST_REQ.get(key, 0), int(days))
    raise Pending("طُلبت بيانات %d يوم من MT5 للفريم %s، اضغط ابدأ الاختبار مرة أخرى بعد نحو 30 ثانية" % (days, tf_min))


def pending_hist():
    """أول طلب تاريخ معلّق (يقرؤه الـ EA في /api/mt5/sync)."""
    with _LOCK:
        for (sym, tf), days in _HIST_REQ.items():
            return {"sym": sym, "tf": tf, "days": days}
    return None


def mt5_info():
    now = time.time()
    with _LOCK:
        t = _TICK["t"]
        return {"connected": bool(t) and now - t <= STALE_SEC,
                "age": int(now - t) if t else None,
                "symbol": _TICK["symbol"], "bid": _TICK["bid"], "ask": _TICK["ask"]}


def offset_info():
    """معلومات المصدر (الشموع تصل بتوقيت UTC من الـ EA)."""
    return {"source": "mt5", "host": "MetaTrader 5", "offset_sec": 0,
            "last_ok": int(_TICK["t"] * 1000)}

# ---------------------------------------------------------------------
# للرسم البياني: يعيد ما هو محفوظ دائماً (حتى لو توقف الـ EA) ولا يمسح شيئاً عند تغيير الفريم
# ---------------------------------------------------------------------
def chart(symbol, tf, limit=400, before=None, since=None, prefetch=False):
    """شموع للرسم: [[t,o,h,l,c,v],...] من الأقدم للأحدث.
    since: الشموع من هذا الوقت فقط (تحديث خفيف) | before: شموع أقدم من هذا الوقت (تحريك للخلف)."""
    tfm = tf_minutes(tf)
    key = _key(symbol, tfm)
    now = time.time()
    with _LOCK:
        d = _STORE.get(key) or {}
        loading = False
        end = False
        if prefetch and len(d) < PREFETCH_BARS:
            loading = _want_bars(key, PREFETCH_BARS) or key in _HIST_REQ
        ts = sorted(d)
        if since is not None:
            ts = [t for t in ts if t >= since]
        elif before is not None:
            older = [t for t in ts if t < before]
            if len(older) < limit:
                need = int((now * 1000 - before) / 86400000.0) + _days_for(tfm, limit)
                if _HIST_DONE.get(key, 0) >= need or need * 1440 / tfm > MAX_BARS * 1.3:
                    end = True                      # لا يوجد عند الوسيط أقدم من هذا
                else:
                    _HIST_REQ[key] = max(_HIST_REQ.get(key, 0), need)
                    loading = True
            ts = older[-limit:]
        else:
            ts = ts[-limit:]
        lp = _PUSH.get(key, 0.0)
        return {"sym": key[0], "tf": tfm, "total": len(d),
                "candles": [[t] + d[t] for t in ts],
                "live": bool(lp) and now - lp <= STALE_SEC,
                "loading": bool(loading or key in _HIST_REQ), "end": end}


def series(symbol, tf, n):
    """آخر n شمعة محفوظة لهذا الفريم (دون اشتراط أن تكون حيّة). تطلب تحديثاً من MT5 عند قدم آخر شمعة.
    تعيد (شموع, محمّلة؟)"""
    tfm = tf_minutes(tf)
    key = _key(symbol, tfm)
    now = time.time()
    with _LOCK:
        d = _STORE.get(key) or {}
        lp = _PUSH.get(key, 0.0)
        have = len(d) >= n
        newest = max(d) if d else 0
        fresh = bool(lp) and now - lp <= STALE_SEC     # الفريم الحي (فريم البوت) يتحدث وحده
        if not have:
            _want_bars(key, n)
        elif not fresh and now * 1000 >= newest + tfm * 60000 and key not in _HIST_REQ:
            # بدأت شمعة جديدة منذ آخر تحديث: أعد تحميل الأيام الأخيرة
            if now - _REFRESH.get(key, 0) >= 45:
                _REFRESH[key] = now
                _HIST_REQ[key] = max(_HIST_REQ.get(key, 0), _days_for(tfm, n))
                _HIST_DONE.pop(key, None)
        ts = sorted(d)[-n:]
        return [{"t": t, "o": d[t][0], "h": d[t][1], "l": d[t][2], "c": d[t][3], "v": d[t][4]} for t in ts], have

# ───────────────────────── الأخبار الاقتصادية (من تقويم MT5 عبر الـ EA) ─────────────────────────
import bisect
import json

NEWS_FILE = os.getenv("NEWS_FILE", "news.json")
_NEWS = {"t": [], "ev": [], "upd": 0.0}      # t = أوقات الأخبار (ms UTC، مرتبة) · ev = [t_ms, الاسم, الأهمية]


def _news_load():
    try:
        with open(NEWS_FILE, encoding="utf-8") as f:
            _news_set(json.load(f), save=False)
    except (OSError, ValueError, TypeError):
        pass


def _news_set(events, save=True):
    """events = [[t (ثواني UTC), الاسم, الأهمية 1-3], ...] (من الـ EA)."""
    ev = []
    for e in events or []:
        try:
            t = int(e[0]) * 1000 if int(e[0]) < 10 ** 11 else int(e[0])
            ev.append([t, str(e[1])[:80], int(e[2]) if len(e) > 2 else 3])
        except (TypeError, ValueError, IndexError):
            continue
    ev.sort(key=lambda x: x[0])
    with _LOCK:
        _NEWS["ev"], _NEWS["t"], _NEWS["upd"] = ev, [x[0] for x in ev], time.time()
    if save:
        try:
            with open(NEWS_FILE, "w", encoding="utf-8") as f:
                json.dump([[x[0] // 1000, x[1], x[2]] for x in ev], f)
        except OSError:
            pass
    return len(ev)


def push_news(events):
    return _news_set(events)


def news_block(t_ms, before_min=30, after_min=30, min_imp=3):
    """كيرجع اسم الخبر إلا كان t_ms داخل [الخبر − before، الخبر + after]، ولا "" (أهمية ≥ min_imp)."""
    with _LOCK:
        ts, ev = _NEWS["t"], _NEWS["ev"]
        if not ts:
            return ""
        lo = bisect.bisect_left(ts, t_ms - after_min * 60000)
        hi = bisect.bisect_right(ts, t_ms + before_min * 60000)
        for x in ev[lo:hi]:
            if x[2] >= min_imp:
                return x[1]
    return ""


def news_info(min_imp=3):
    """للواجهة: عدد الأخبار المحفوظة، آخر تحديث، والخبر الجاي."""
    now = time.time() * 1000
    with _LOCK:
        ev = [x for x in _NEWS["ev"] if x[2] >= min_imp]
        upd = _NEWS["upd"]
    nxt = next((x for x in ev if x[0] >= now - 30 * 60000), None)
    return {"n": len(ev), "upd": int(upd), "first": ev[0][0] // 1000 if ev else None,
            "next": {"t": nxt[0] // 1000, "name": nxt[1]} if nxt else None}


_news_load()
