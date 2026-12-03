"""
تقرير أسباب الخسارة ديال خطة 1 (F-Style) — GOLD Trading Studio
================================================================
تحليل فقط: ما كيبدل والو فالاستراتيجية ولا فالبوت.

لكل صفقة فالباكتيست كنسجلو:
  - الأسباب الممكنة ملي دخلات: النوع، حالة السوق، البعد على EMA 50، الحركة لي مشات قبل الدخول،
    RSI فاتجاه الصفقة، الفوليوم، الوقت
  - النتيجة: شحال مشى السعر فصالحنا قبل الـ SL (MFE)، شحال مشى ضدنا قبل TP1 (MAE)،
    وواش ضرب الـ SL قبل TP1
ومن بعد كنعاودو نستعملو نفس التقارير ديال خطة 2 (الأسباب، الأيام، الأهداف حسب الإحصاء).
"""
import numpy as np

import strategy_va_rejection as va

EXC_BARS = 200      # أقصى عدد شموع لقياس MFE / MAE


class FReport:
    def __init__(self, cs: list, tf_min: int, rsi_n: int = 14):
        self.cs = cs
        self.tf_label = "%dm" % tf_min if tf_min < 60 else ("%dh" % (tf_min // 60) if tf_min < 1440 else "1D")
        o = np.array([c["o"] for c in cs], float)
        h = np.array([c["h"] for c in cs], float)
        l = np.array([c["l"] for c in cs], float)
        c_ = np.array([c["c"] for c in cs], float)
        v = np.array([float(c.get("v") or 0) for c in cs], float)
        self.o, self.h, self.l, self.c, self.v = o, h, l, c_, v
        # EMA 50
        k, e = 2 / 51, c_[0]
        ema = np.empty_like(c_)
        for i, x in enumerate(c_):
            e = x * k + e * (1 - k) if i else x
            ema[i] = e
        self.ema = ema
        # ATR 14 (Wilder)
        tr = np.maximum(h - l, np.maximum(np.abs(h - np.r_[c_[0], c_[:-1]]), np.abs(l - np.r_[c_[0], c_[:-1]])))
        atr = np.empty_like(tr)
        a = tr[0]
        for i, x in enumerate(tr):
            a = x / 14 + (1 - 1 / 14) * a if i else x
            atr[i] = a
        self.atr = atr
        # RSI
        up = dn = 0.0
        rsi = np.full_like(c_, 50.0)
        for i in range(1, len(c_)):
            df = c_[i] - c_[i - 1]
            up = max(df, 0) / rsi_n + (1 - 1 / rsi_n) * up
            dn = max(-df, 0) / rsi_n + (1 - 1 / rsi_n) * dn
            rsi[i] = 100.0 if dn == 0 else 100 - 100 / (1 + up / dn)
        self.rsi = rsi
        self.trades = []

    def _state(self, i: int) -> int:
        n = va.STATE_N
        if i < n:
            return 0
        move = self.c[i] - self.o[i - n + 1]
        rng = self.h[i - n + 1:i + 1].max() - self.l[i - n + 1:i + 1].min()
        eff = abs(move) / rng if rng > 0 else 0
        s = int(np.sign(move))
        return 2 * s if eff >= 0.5 else (s if eff >= 0.25 else 0)

    def features(self, i: int, d: int) -> dict:
        side = "شراء" if d == 1 else "بيع"
        atr = self.atr[i] if self.atr[i] > 0 else 1e-9
        dist = d * (self.c[i] - self.ema[i]) / atr
        prior = d * (self.c[i] - self.c[max(0, i - 10)]) / atr
        r = self.rsi[i] if d == 1 else 100 - self.rsi[i]
        avg = self.v[max(0, i - 19):i + 1].mean()
        volr = self.v[i] / avg if avg > 0 else 1.0
        stt = va.MARKET[self._state(i)]
        hr = int((self.cs[i]["t"] // 3600000) % 24)
        atr_b = ([0, 0.5, 1, 2, 3], ["عكس الاتجاه (<0)", "0–0.5", "0.5–1", "1–2", "2–3", "أكثر من 3"])
        return {
            "النوع": side,
            "حالة السوق (%s)" % self.tf_label: stt,
            "النوع × حالة السوق": "%s · %s" % (side, stt),
            "البعد على EMA 50 (×ATR)": va._bucket(dist, *atr_b),
            "الحركة لي مشات قبل الدخول (10 شموع ×ATR)": va._bucket(prior, *atr_b),
            "RSI فاتجاه الصفقة": va._bucket(r, [50, 60, 70, 80], ["أقل من 50", "50–60", "60–70", "70–80", "أكثر من 80"]),
            "الفوليوم / المتوسط": va._bucket(volr, [0.8, 1.2, 2], ["ضعيف (<0.8)", "عادي (0.8–1.2)", "قوي (1.2–2)", "قوي بزاف (>2)"]),
            "الوقت (UTC)": va._bucket(hr, [7, 12, 16, 20], ["آسيا 00–07", "لندن 07–12", "لندن+نيويورك 12–16",
                                                       "نيويورك 16–20", "الليل 20–24"]),
        }, round(float(volr), 2), stt

    def excursion(self, i: int, d: int, entry: float, sl: float, tp1: float):
        """MFE قبل الـ SL الأصلي، MAE قبل TP1، وواش ضرب الـ SL قبل TP1."""
        mfe = mae = 0.0
        reached = False
        for j in range(i + 1, min(len(self.c), i + 1 + EXC_BARS)):
            adv = (entry - self.l[j]) if d == 1 else (self.h[j] - entry)
            fav = (self.h[j] - entry) if d == 1 else (entry - self.l[j])
            if not reached:
                mae = max(mae, adv)
            if (self.l[j] <= sl) if d == 1 else (self.h[j] >= sl):
                return round(mfe, 2), round(mae, 2), not reached
            mfe = max(mfe, fav)
            if mfe >= tp1:
                reached = True
        return round(mfe, 2), round(mae, 2), False

    def open(self, i: int, d: int, entry: float, sl_dist: float, tp1: float) -> dict:
        feat, volr, stt = self.features(i, d)
        mfe, mae, slf = self.excursion(i, d, entry, entry - d * sl_dist, tp1)
        return {"i": i, "side": "long" if d == 1 else "short", "feat": feat, "volr": volr, "state": stt,
                "mfe": mfe, "mae": mae, "sl_first": slf,
                "day": va.pd.to_datetime(self.cs[i]["t"], unit="ms").strftime("%Y-%m-%d")}

    def close(self, rec: dict, pts: float):
        rec = dict(rec, pts=round(float(pts), 2))
        self.trades.append(rec)

    def report(self) -> dict:
        tr = self.trades
        if not tr:
            return {}
        d1 = va._ohlcv(self.cs)
        tg = va.targets_report(tr)
        maes = [t["mae"] for t in tr if not t["sl_first"]]
        tg["mae80"] = va._pct(maes, 80) if maes else 0      # 80% من الصفقات لي وصلات TP1 ما مشاتش ضدنا أكثر من هاد الرقم
        return {"loss": va.loss_report(tr), "daily": va.daily_report(tr, d1), "targets": tg}


# ───────────────────────── الإصلاح التلقائي ديال خطة 1 ─────────────────────────
# كنحسبو الإشارات مرة وحدة (بلا فلتر الحجم و RSI والدخول المتأخر)، ومن بعد كنطبقو الفلاتر
# على كل إشارة بالأرقام المحفوظة: هادشي كيعطي نفس النتيجة ديال الباكتيست بسرعة كبيرة.
from strategy import analyze, late_metrics   # noqa: E402
from sessions import weekend_block           # noqa: E402

W_ANALYZE = 120

# ───────────────────────── فلاتر خطة 1 الجداد (كتخدم فالبوت والباكتيست والإصلاح التلقائي) ─────────────────────────
SESS = (("asia", 0, 7, "آسيا 00–07"), ("lon", 7, 12, "لندن 07–12"), ("lonny", 12, 16, "لندن+نيويورك 12–16"),
        ("ny", 16, 20, "نيويورك 16–20"), ("night", 20, 24, "الليل 20–24"))
STATES = ((2, "صاعد بقوة"), (1, "متقلب (صاعد شوية)"), (0, "عرضي"), (-1, "متقلب (هابط شوية)"), (-2, "هابط بقوة"))
ALL_STATES = "2,1,0,-1,-2"
FKEYS = ("f_ema_lo", "f_ema_hi", "f_states", "f_state_dir", "f_hours_off", "f_day_loss", "f_cl_n", "f_cl_h",
         "f_wk", "wk_fri", "wk_sun", "wk_after", "f_news", "news_before", "news_after", "news_imp",
         "f_ttf", "f_tneut", "f_tmeth", "f_adx_min", "f_vwap")
WKKEYS = ("f_wk", "wk_fri", "wk_sun", "wk_after", "f_news", "news_before", "news_after", "news_imp")


def sess_of(hour: int) -> str:
    for k, a, b, _l in SESS:
        if a <= hour < b:
            return k
    return "night"


def state_of(cs: list) -> int:
    """حالة السوق على آخر 20 شمعة مسدودة (نفس حساب التقرير): ±2 قوي · ±1 متقلب · 0 عرضي."""
    n = va.STATE_N
    if len(cs) < n:
        return 0
    w = cs[-n:]
    move = w[-1]["c"] - w[0]["o"]
    rng = max(x["h"] for x in w) - min(x["l"] for x in w)
    eff = abs(move) / rng if rng > 0 else 0
    sg = 1 if move > 0 else (-1 if move < 0 else 0)
    return 2 * sg if eff >= 0.5 else (sg if eff >= 0.25 else 0)


def adx_of(cs: list, n: int = 14) -> float:
    """ADX (Wilder) على الشموع المسدودة."""
    if len(cs) < n * 2 + 2:
        return 0.0
    a = 1.0 / n
    atr = pdm_s = mdm_s = adx = None
    for k in range(1, len(cs)):
        h, l, pc = cs[k]["h"], cs[k]["l"], cs[k - 1]["c"]
        up, dn = h - cs[k - 1]["h"], cs[k - 1]["l"] - l
        tr = max(h - l, abs(h - pc), abs(l - pc))
        pdm = up if (up > dn and up > 0) else 0.0
        mdm = dn if (dn > up and dn > 0) else 0.0
        atr = tr if atr is None else atr + a * (tr - atr)
        pdm_s = pdm if pdm_s is None else pdm_s + a * (pdm - pdm_s)
        mdm_s = mdm if mdm_s is None else mdm_s + a * (mdm - mdm_s)
        if atr > 0:
            pdi, mdi = 100 * pdm_s / atr, 100 * mdm_s / atr
            dx = 100 * abs(pdi - mdi) / (pdi + mdi) if pdi + mdi > 0 else 0.0
            adx = dx if adx is None else adx + a * (dx - adx)
    return round(float(adx or 0), 1)


def vwap_dist(cs: list) -> float:
    """البعد (نقط، بالإشارة) ديال آخر إغلاق على VWAP ديال النهار (UTC) من الشموع لي كاينين."""
    day = cs[-1]["t"] // 86400000
    pv = vv = 0.0
    for c in reversed(cs):
        if c["t"] // 86400000 != day:
            break
        v = float(c.get("v") or 1.0)
        pv += (c["h"] + c["l"] + c["c"]) / 3 * v
        vv += v
    return round(cs[-1]["c"] - pv / vv, 2) if vv > 0 else 0.0


def vwap_block(mode: str, dist: float) -> bool:
    """mode = "" (طافي) · "lt:X" = ما ندخلوش إلا كنا بعاد كثر من X · "gt:X" = ما ندخلوش إلا كنا قراب من X."""
    m = str(mode or "")
    if ":" not in m:
        return False
    k, x = m.split(":", 1)
    x = float(x)
    return abs(dist) > x if k == "lt" else (abs(dist) < x if k == "gt" else False)


def entry_feats(closed: list) -> dict:
    """الأرقام لي كتحتاجهم الفلاتر، من الشموع المسدودة (آخرها = شمعة الإشارة)."""
    dist, prior = late_metrics(closed)
    return {"dist": dist, "prior": prior, "st": state_of(closed),
            "hr": int((closed[-1]["t"] // 3600000) % 24), "t": int(closed[-1]["t"]),
            "adx": adx_of(closed), "vw": vwap_dist(closed)}


def _states_set(v) -> set:
    try:
        return {int(x) for x in str(v if v not in (None, "") else ALL_STATES).split(",") if x.strip() != ""}
    except ValueError:
        return {2, 1, 0, -1, -2}


def entry_block(cfg: dict, d: int, f: dict) -> str:
    """كيرجع سبب المنع (ولا "") حسب: الويكاند/الافتتاح، منطقة البعد على EMA، حالات السوق، الاتجاه مع الحالة، والساعات."""
    if float(cfg.get("f_adx_min") or 0) > 0 and f.get("adx", 99) < float(cfg.get("f_adx_min")):
        return "ADX ضعيف"
    if vwap_block(cfg.get("f_vwap", ""), f.get("vw", 0)):
        return "البعد على VWAP"
    if int(float(cfg.get("f_wk") or 0)) and "t" in f and weekend_block(
            f["t"], float(cfg.get("wk_fri", 21) or 0), float(cfg.get("wk_sun", 23) or 0), float(cfg.get("wk_after", 2) or 0)):
        return "الويكاند ولا وقت الافتتاح"
    if int(float(cfg.get("f_news") or 0)) and "t" in f:
        import feed
        # وقت شمعة الإشارة قريب من الخبر (قبل ولا من بعد)
        nm = feed.news_block(f["t"], float(cfg.get("news_before", 30) or 0), float(cfg.get("news_after", 30) or 0),
                             int(float(cfg.get("news_imp", 3) or 3)))
        if nm:
            return "خبر: %s" % nm
    lo, hi = float(cfg.get("f_ema_lo") or 0), float(cfg.get("f_ema_hi") or 0)
    dd = d * f["dist"]
    if hi > lo and lo <= dd < hi:
        return "البعد على EMA بين %g و %g" % (lo, hi)
    st = f["st"]
    if st not in _states_set(cfg.get("f_states", ALL_STATES)):
        return "حالة السوق: %s" % dict(STATES).get(st, st)
    sd = int(float(cfg.get("f_state_dir") or 0))
    if sd == 1 and d * st < 0:
        return "عكس حالة السوق"
    if sd == 2 and d * st <= 0:
        return "ماشي مع حالة السوق"
    off = [x for x in str(cfg.get("f_hours_off") or "").split(",") if x and x != "-"]
    if sess_of(f["hr"]) in off:
        return "الوقت: %s" % dict((k, l) for k, _a, _b, l in SESS)[sess_of(f["hr"])]
    return ""


# ───────────── فلتر الاتجاه ديال الفريم الكبير (خطة 1) ─────────────
TTF_OPTS = ("0", "5", "10", "15", "30", "60")      # "0" = طافي


def tf_of(cs: list) -> int:
    """فريم الشموع بالدقائق (من أصغر فرق بين جوج شموع)."""
    ds = [cs[i + 1]["t"] - cs[i]["t"] for i in range(min(len(cs) - 1, 50))]
    ds = [x for x in ds if x > 0]
    return max(1, int(min(ds) // 60000)) if ds else 1


def htf_trend_list(cs: list, htf: int, method: str = "combo") -> list:
    """لكل شمعة i: اتجاه الفريم الكبير لي كان معروف ملي تسدّات i (من الشموع الكبار المسدودة فقط، بلا lookahead).
    الشموع الكبار كتتجمع من نفس الشموع (UTC)."""
    from tf import aggregate
    n, htf = len(cs), int(htf)
    if not cs or htf <= 0:
        return [0] * n
    base = tf_of(cs)
    agg = aggregate(cs, htf)
    vals = va.trend_series(va._ohlcv(agg), method if method in va.TREND_METHODS and method != "off" else "combo").tolist()
    out, j, H, B = [0] * n, -1, htf * 60000, base * 60000
    for i, c in enumerate(cs):
        T = c["t"] + B
        while j + 1 < len(agg) and agg[j + 1]["t"] + H <= T:
            j += 1
        out[i] = int(vals[j]) if j >= va.TREND_WARM else 0
    return out


def htf_block(cfg: dict, d: int, tr: int) -> str:
    """إلا كان الفلتر مشعول: كيمنع الدخول عكس اتجاه الفريم الكبير (و «بلا اتجاه» إلا f_tneut = 1)."""
    ttf = str(cfg.get("f_ttf") or "0")
    if ttf == "0":
        return ""
    if d * tr < 0:
        return "عكس اتجاه %sm" % ttf
    if tr == 0 and int(float(cfg.get("f_tneut") or 0)):
        return "بلا اتجاه فـ %sm" % ttf
    return ""


class RiskGate:
    """الحد ديال الخسارة اليومية + التوقف من بعد خسارات متتابعة.
    day_loss: إلا وصلات خسارة النهار (UTC) لهاد الرقم، ما كتتحل حتى صفقة حتى لغدا (0 = بلا).
    cl_n / cl_h: من بعد cl_n خسارات ورا بعضياتهم، كنوقفو cl_h ساعات (0 = حتى لغدا) · cl_n = 0 = بلا."""

    def __init__(self, day_loss=0.0, cl_n=0, cl_h=0.0):
        self.day_loss, self.cl_n, self.cl_h = float(day_loss or 0), int(float(cl_n or 0)), float(cl_h or 0)
        self.day, self.day_pts, self.cons, self.until = None, 0.0, 0, 0

    @classmethod
    def of(cls, cfg):
        return cls(cfg.get("f_day_loss"), cfg.get("f_cl_n"), cfg.get("f_cl_h"))

    def _roll(self, t_ms):
        d = int(t_ms // 86400000)
        if d != self.day:
            self.day, self.day_pts = d, 0.0

    def block(self, t_ms) -> str:
        self._roll(t_ms)
        if self.day_loss > 0 and self.day_pts <= -self.day_loss + 1e-9:
            return "وصلات خسارة النهار %.1f" % self.day_pts
        if t_ms < self.until:
            return "توقف من بعد %d خسارات متتابعة" % self.cl_n
        return ""

    def close(self, t_ms, pts):
        self._roll(t_ms)
        self.day_pts += float(pts)
        if pts < 0:
            self.cons += 1
            if self.cl_n > 0 and self.cons >= self.cl_n:
                self.until = (t_ms + self.cl_h * 3600000) if self.cl_h > 0 else (int(t_ms // 86400000) + 1) * 86400000
                self.cons = 0
        elif pts > 0:
            self.cons = 0


F_GRID = [
    ("vol_m", "فلتر الحجم الذكي (المعامل · 0 = مطفي)", [0, 1.0, 1.2, 1.5, 2.0]),
    ("rsi_b", "تشبع الشراء RSI (والبيع = 100 − الرقم · 0 = مطفي)", [0, 50, 55, 60, 65, 70]),
    ("rsi_cap", "سقف RSI للشراء (والأرضية للبيع · 0 = بلا)", [0, 70, 75, 80, 85]),
    ("late_ema", "أقصى بعد على EMA 50 (×ATR · 0 = بلا)", [0, 1.0, 1.5, 2.0, 3.0]),
    ("late_move", "أقصى حركة قبل الدخول (×ATR · 0 = بلا)", [0, 1.0, 1.5, 2.0, 3.0]),
    ("sl", "وقف الخسارة (SL)", [8, 10, 12, 15, 20]),
    ("n_tp", "هدف الإغلاق (عدد الأهداف)", [1, 2, 3, 4, 5, 6]),
    ("trail", "الـ SL لي كيتبع السعر", ["tp", "dist:1.5", "dist:2", "dist:3", "dist:4", "dist:5",
                                       "pct:50", "pct:60", "pct:70", "pct:80"]),
    # كل المناطق من 0 حتى 5 بخطوة 0.5 (و «من X فما فوق»): الإصلاح هو لي كيختار، حنا ما كنفرضو والو
    ("ema_band", "منطقة البعد على EMA لي ما كندخلوش فيها (×ATR)",
     ["off"] + ["%g-%g" % (lo / 2, hi / 2) for lo in range(0, 10) for hi in range(lo + 1, 11)]
     + ["%g-99" % (lo / 2) for lo in range(0, 11)]),
    ("states", "حالات السوق لي كتخدم فيها", [ALL_STATES, "2,1,-1,-2", "2,0,-2", "2,-2", "2,0,-1,-2", "2,1,0,-2"]),
    ("state_dir", "الاتجاه مع حالة السوق (0 = بلا · 1 = ماشي عكسها · 2 = غير معاها)", [0, 1, 2]),
    ("hours_off", "الساعات لي ما كتخدمش فيها", ["", "asia", "lon", "lonny", "ny", "night", "night,asia"]),
    ("ttf", "فريم الاتجاه الكبير (0 = طافي)", list(TTF_OPTS)),
    ("adx_min", "أقل ADX (0 = طافي)", [0, 15, 20, 25, 30]),
    ("vwap", "البعد على VWAP (lt = قريب · gt = بعيد)", ["", "lt:3", "lt:5", "lt:10", "lt:15", "gt:3", "gt:5", "gt:10"]),
    ("tneut", "ملي يكون الفريم الكبير بلا اتجاه (0 = ندخلو · 1 = ما ندخلوش)", [0, 1]),
    ("day_loss", "أقصى خسارة فالنهار (نقط · 0 = بلا)", [0, 20, 30, 45, 60]),
    ("cl", "التوقف من بعد خسارات متتابعة (عدد:ساعات · 0 ساعات = حتى لغدا)", ["off", "2:0", "3:0", "2:2", "3:2", "3:4"]),
]


def _band(v):
    if v in ("off", "", None):
        return 0.0, 0.0
    a, b = str(v).split("-")
    return float(a), float(b)


def _pcfg(p: dict) -> dict:
    """القيم ديال الإصلاح التلقائي → مفاتيح الإعدادات ديال الفلاتر الجداد."""
    lo, hi = _band(p.get("ema_band", "off"))
    cn, ch = (0, 0.0) if p.get("cl", "off") == "off" else (int(p["cl"].split(":")[0]), float(p["cl"].split(":")[1]))
    return {**p.get("_wk", {}), "f_ema_lo": lo, "f_ema_hi": hi, "f_states": p.get("states", ALL_STATES),
            "f_state_dir": int(p.get("state_dir", 0)), "f_hours_off": p.get("hours_off", "") or "-",
            "f_day_loss": float(p.get("day_loss", 0)), "f_cl_n": cn, "f_cl_h": ch,
            "f_ttf": str(p.get("ttf", "0")), "f_tneut": int(p.get("tneut", 0)),
            "f_adx_min": float(p.get("adx_min", 0)), "f_vwap": str(p.get("vwap", ""))}


def precompute_f(cs: list, cfg: dict, start: int, rg_ok=None) -> list:
    """لكل شمعة: الإشارة الخام + الأرقام لي كتحتاجهم الفلاتر (RSI، الحجم، البعد على EMA، الحركة قبل)."""
    rsi_ok = cfg.get("rsi_method", "trend") == "trend" and int(cfg.get("ha_on", 1))
    base = dict(cfg, vol_on=0, late_ema=0, late_move=0)
    if rsi_ok:
        base["rsi_on"] = 0
    out = [None] * len(cs)
    base_tf = tf_of(cs)
    meth = str(cfg.get("f_tmeth") or "combo")
    htf = {t: htf_trend_list(cs, int(t), meth) for t in TTF_OPTS if t != "0" and int(t) > base_tf}
    for i in range(start, len(cs) - 1):
        if rg_ok is not None and not rg_ok[i]:
            continue
        win = cs[max(0, i - W_ANALYZE):i + 2]
        a = analyze(win, base)
        if not a["sig"]:
            continue
        f = entry_feats(win[:-1])
        out[i] = dict(f, sig=a["sig"], r=a["rsi_series"][-2], vol=a["vol"], htf={t: v[i] for t, v in htf.items()})
    return out, bool(rsi_ok)


def _passes(x, p, rsi_ok):
    if p["vol_m"] > 0 and not x["vol"] > p["vol_m"]:
        return False
    d = 1 if x["sig"] == "BUY" else -1
    if rsi_ok and p["rsi_b"] > 0:
        r = x["r"]
        if d == 1 and not (r >= p["rsi_b"] and (p["rsi_cap"] <= 0 or r <= p["rsi_cap"])):
            return False
        if d == -1 and not (r <= 100 - p["rsi_b"] and (p["rsi_cap"] <= 0 or r >= 100 - p["rsi_cap"])):
            return False
    if p["late_ema"] > 0 and d * x["dist"] > p["late_ema"]:
        return False
    if p["late_move"] > 0 and d * x["prior"] > p["late_move"]:
        return False
    if entry_block(p["_fc"], d, x):
        return False
    t = str(p.get("ttf", "0"))
    if t != "0" and htf_block({"f_ttf": t, "f_tneut": p.get("tneut", 0)}, d, x.get("htf", {}).get(t, 0)):
        return False
    return True


def fsim(cs, pre, p, pv_all, buf, be_on, a, b, rsi_ok):
    """نفس منطق الباكتيست ديال خطة 1 (الوقف أولا، الأهداف، الوقف المتحرك، BE)، بين الشموع a و b."""
    PV = pv_all[:max(1, int(p["n_tp"]))]
    N, SL = len(PV), float(p["sl"])
    trm, trv = (p.get("trail", "tp").split(":") + ["0"])[:2] if p.get("trail", "tp") != "tp" else ("tp", "0")
    trv = float(trv)
    trs = float(p.get("tr_start") or 0) or pv_all[0]
    res, pos = [], None
    p = dict(p, _fc=_pcfg(p))
    gate = RiskGate.of(p["_fc"])
    for i in range(a, b - 1):
        c = cs[i]
        if pos:
            d, st = pos["d"], pos["stage"]
            if (c["l"] <= pos["sl"]) if d == 1 else (c["h"] >= pos["sl"]):
                res.append(round(d * (pos["sl"] - pos["entry"]), 2))
                gate.close(c["t"], res[-1])
                pos = None
                continue
            for k in range(N):
                if not pos["hit"][k] and ((c["h"] >= pos["entry"] + PV[k]) if d == 1 else (c["l"] <= pos["entry"] - PV[k])):
                    pos["hit"][k] = 1
            if pos["hit"][N - 1]:
                res.append(PV[N - 1])
                gate.close(c["t"], res[-1])
                pos = None
                continue
            ext = c["h"] if d == 1 else c["l"]
            for k in range(1, N):
                if st < k and d * (ext - (pos["entry"] + d * (PV[k - 1] + buf))) >= 0:
                    st = k
            if st != pos["stage"]:
                pos["stage"] = st
                pos["sl"] = va.better_sl(pos["sl"], pos["entry"] + d * PV[st - 1], d)
            elif st == 0 and pos["hit"][0] and not pos["be"] and be_on:
                pos["be"] = 1
                pos["sl"] = va.better_sl(pos["sl"], pos["entry"], d)
            pos["best"] = max(pos["best"], c["h"]) if d == 1 else min(pos["best"], c["l"])
            pos["sl"] = va.better_sl(pos["sl"], va.trail_level(trm, trv, trs, pos["entry"], d, pos["best"]), d)
            continue
        x = pre[i]
        if not x or not _passes(x, p, rsi_ok) or gate.block(c["t"]):
            continue
        d = 1 if x["sig"] == "BUY" else -1
        e = c["c"]
        pos = {"d": d, "entry": e, "sl": e - d * SL, "hit": [0] * N, "stage": 0, "be": 0, "best": e}
    return res


def optimize_f(cs: list, cfg: dict, sl: float, pv_all: list, buf: float, be_on: int, start: int,
               rg_ok=None, cost: float = 0.11, goal: str = "net") -> dict:
    from strategy_va_rejection import goal_score
    goal = goal if goal in ("net", "quality") else "net"
    sc = lambda s_: goal_score(s_, goal)
    pre, rsi_ok = precompute_f(cs, cfg, start, rg_ok)
    rsi_on = int(cfg.get("rsi_on", 1))
    cur = {"vol_m": float(cfg.get("vol_m", 1.2)) if int(cfg.get("vol_on", 1)) else 0.0,
           "rsi_b": float(cfg.get("rsi_b", 65)) if rsi_on else 0.0,
           "rsi_cap": float(cfg.get("rsi_bmax") or 0),
           "late_ema": float(cfg.get("late_ema") or 0), "late_move": float(cfg.get("late_move") or 0),
           "sl": float(sl), "n_tp": max(1, min(len(pv_all), int(cfg.get("n_tp", len(pv_all))))),
           "trail": "tp" if cfg.get("tr_mode", "tp") not in ("dist", "pct") else "%s:%g" % (cfg["tr_mode"], float(cfg.get("tr_val") or 0)),
           "tr_start": float(cfg.get("tr_start") or 0),
           "_wk": {k: cfg.get(k) for k in WKKEYS if k in cfg},
           "ttf": str(cfg.get("f_ttf") or "0"), "tneut": int(float(cfg.get("f_tneut") or 0)),
           "adx_min": float(cfg.get("f_adx_min") or 0), "vwap": str(cfg.get("f_vwap") or ""),
           "ema_band": "off" if not float(cfg.get("f_ema_hi") or 0) > float(cfg.get("f_ema_lo") or 0)
                       else "%g-%g" % (float(cfg.get("f_ema_lo") or 0), float(cfg.get("f_ema_hi") or 0)),
           "states": str(cfg.get("f_states") or ALL_STATES), "state_dir": int(float(cfg.get("f_state_dir") or 0)),
           "hours_off": str(cfg.get("f_hours_off") or "").replace("-", ""), "day_loss": float(cfg.get("f_day_loss") or 0),
           "cl": "off" if not int(float(cfg.get("f_cl_n") or 0)) else "%d:%g" % (int(float(cfg["f_cl_n"])), float(cfg.get("f_cl_h") or 0))}
    cut = start + int((len(cs) - start) * 0.7)

    def score(p, part):
        a, b = (start, cut) if part == "train" else (cut, len(cs))
        r = fsim(cs, pre, p, pv_all, buf, be_on, a, b, rsi_ok)
        n = len(r)
        w = [x for x in r if x > 0]
        lo = [x for x in r if x < 0]
        return {"n": n, "wr": round(100 * len(w) / n, 1) if n else 0, "pts": round(sum(r), 1),
                "net": round(sum(r) - cost * n, 1), "pf": round(sum(w) / abs(sum(lo)), 2) if lo else None,
                "avg": round((sum(r) - cost * n) / n, 2) if n else 0}

    base = dict(cur)
    b_train = score(base, "train")
    min_n = max(8, int(0.2 * b_train["n"])) if goal == "net" else max(15, int(0.25 * b_train["n"]))
    best, best_s, steps = dict(base), b_train, []
    grid = [g for g in F_GRID if rsi_ok or g[0] not in ("rsi_b", "rsi_cap")]
    for _round in range(2):
        changed = False
        for key, label, values in grid:
            if key == "n_tp":
                values = [v for v in values if v <= len(pv_all)]
            if key == "ttf":
                values = [v for v in values if v == "0" or int(v) > tf_of(cs)]
            for v in values:
                v = v if key in ("trail", "ema_band", "states", "hours_off", "cl", "ttf", "vwap") else (int(v) if key in ("state_dir", "tneut") else float(v))
                if v == best[key]:
                    continue
                trial = dict(best, **{key: v})
                s = score(trial, "train")
                step = max(1.0 if goal == "net" else 0.1, 0.03 * abs(sc(best_s)))
                if s["n"] >= min_n and s["net"] > 0 and sc(s) > sc(best_s) + step:
                    steps.append({"key": key, "label": label, "old": best[key], "new": v,
                                  "before": best_s["net"], "after": s["net"]})
                    best, best_s, changed = trial, s, True
        if not changed:
            break
    settings = {"vol_on": 1 if best["vol_m"] > 0 else 0, "vol_m": best["vol_m"] or float(cfg.get("vol_m", 1.2)),
                "late_ema": best["late_ema"], "late_move": best["late_move"],
                "sl": best["sl"], "n_tp": int(best["n_tp"]), "tr_mode": best["trail"].split(":")[0]}
    if best["trail"] != "tp":
        settings["tr_val"] = float(best["trail"].split(":")[1])
    settings.update(_pcfg(best))
    if rsi_ok:
        settings.update(rsi_on=1 if best["rsi_b"] > 0 else 0,
                        rsi_b=best["rsi_b"] or float(cfg.get("rsi_b", 65)),
                        rsi_s=round(100 - (best["rsi_b"] or float(cfg.get("rsi_b", 65))), 1),
                        rsi_bmax=best["rsi_cap"], rsi_smin=round(100 - best["rsi_cap"], 1) if best["rsi_cap"] else 0)
    res = {"before": {"train": b_train, "test": score(base, "test")},
           "after": {"train": best_s, "test": score(best, "test")},
           "steps": steps, "cost": cost, "goal": goal, "settings": settings, "rsi_tuned": rsi_ok,
           "labels": {k: l for k, l, _v in F_GRID}, "base": base, "best": best}
    bt, at = res["before"]["test"], res["after"]["test"]
    res["verdict"] = ("same" if not steps else "ok" if sc(at) >= sc(bt) and at["net"] > 0
                      else "weak" if sc(at) >= sc(bt) else "fail")
    return res
