"""منطق GOLD Trading Studio (بدون مكتبات ثقيلة)."""
import os


def env(name, default, cast=float):
    v = os.getenv(name)
    return cast(v) if v not in (None, "") else default


def load_cfg():
    return {
        "exchange": os.getenv("EXCHANGE", "mt5").lower(),
        "symbol": os.getenv("SYMBOL", "XAUUSD247m").strip(),
        "tf": os.getenv("TF", "1"),
        "vol_on": env("VOL_ON", 1, int), "vol_n": env("VOL_LOOKBACK", 20, int),
        "vol_m": env("VOL_MULT", 1.2),
        "rsi_on": env("RSI_ON", 1, int), "rsi_method": os.getenv("RSI_METHOD", "trend").lower(),
        "rsi_n": env("RSI_PERIOD", 12, int),
        "rsi_b": env("RSI_BUY", 65), "rsi_s": env("RSI_SELL", 35),
        # سقف الشراء وأرضية البيع (0 = معطّل): لا شراء إذا RSI فوق السقف، ولا بيع إذا RSI تحت الأرضية
        "rsi_bmax": env("RSI_BUY_MAX", 0), "rsi_smin": env("RSI_SELL_MIN", 0),
        # فلتر Volume Profile: لا شراء إذا كانت مقاومة (POC/VAH/VAL) فوق السعر بأقل من vp_dist،
        # ولا بيع إذا كان دعم تحت السعر بأقل من vp_dist. vp_n = عدد الشموع لحساب البروفايل
        # فلتر السوق العرضي: كفاءة الحركة = |صافي التغير| ÷ المدى على آخر rg_n شمعة مغلقة
        # إذا كانت أقل من rg_min يُعتبر السوق عرضياً ولا يدخل البوت
        # الوضع التلقائي (rsi_method = auto):
        #  اتجاه: الدخول بعد تصحيح RSI (au_pb) ثم عودته فوق/تحت 50 مع الاتجاه
        #  عرضي: الشراء قرب VAL عند تشبع بيعي (au_os) والبيع قرب VAH عند تشبع شرائي (100-au_os)
        "au_pb": env("AU_PULLBACK", 45), "au_lb": env("AU_LOOKBACK", 6, int),
        "au_os": env("AU_OVERSOLD", 32), "au_zone": env("AU_ZONE", 5),
        "rg_on": env("RG_ON", 0, int), "rg_n": env("RG_LOOKBACK", 48, int), "rg_min": env("RG_MIN", 0.3),
        "vp_on": env("VP_ON", 0, int), "vp_n": env("VP_LOOKBACK", 70, int), "vp_dist": env("VP_DIST", 5),
        "macd_on": env("MACD_ON", 0, int), "macd_f": env("MACD_FAST", 12, int),
        "macd_s": env("MACD_SLOW", 26, int), "macd_g": env("MACD_SIGNAL", 9, int),
        "ha_on": env("HA_ON", 1, int), "ha_ema": env("HA_EMA", 50, int),
        "ha_c": env("HA_CONFIRM", 3, int), "ha_sh": env("HA_MAX_SHADOW", 0.8),
        "sl": env("SL", 15),
        "tp1": env("TP1", 5), "tp2": env("TP2", 10), "tp3": env("TP3", 15),
        "tp4": env("TP4", 20), "tp5": env("TP5", 25), "tp6": env("TP6", 30),
        "tp7": env("TP7", 35), "tp8": env("TP8", 40), "tp9": env("TP9", 45), "tp10": env("TP10", 50),
        "poll": env("POLL_SECONDS", 3),
        # حركة السوق اليدوية: auto (تلقائي) | side (عرضي) | up (صاعد) | down (هابط)
        "mkt": os.getenv("MKT", "auto").lower(),
    }


def ema(a, n):
    k, e, out = 2 / (n + 1), a[0], []
    for i, x in enumerate(a):
        e = x * k + e * (1 - k) if i else x
        out.append(e)
    return out


def rsi(c, n):
    u = d = 0.0
    out = [50.0]
    for i in range(1, len(c)):
        df = c[i] - c[i - 1]
        u = max(df, 0) / n + (1 - 1 / n) * u
        d = max(-df, 0) / n + (1 - 1 / n) * d
        out.append(100.0 if d == 0 else 100 - 100 / (1 + u / d))
    return out


def macd_hist(c, f, s, g):
    line = [a - b for a, b in zip(ema(c, f), ema(c, s))]
    sig = ema(line, g)
    return [a - b for a, b in zip(line, sig)]


def heikin(cs):
    out = []
    for i, c in enumerate(cs):
        cl = (c["o"] + c["h"] + c["l"] + c["c"]) / 4
        op = (out[-1]["o"] + out[-1]["c"]) / 2 if i else (c["o"] + c["c"]) / 2
        out.append({"o": op, "c": cl, "h": max(c["h"], op, cl), "l": min(c["l"], op, cl)})
    return out


def volume_profile(cs, bins=50, va=0.70):
    """Volume Profile: POC (أعلى حجم) و VAH/VAL (حدود منطقة 70% من الحجم)."""
    if not cs:
        return None
    lo, hi = min(c["l"] for c in cs), max(c["h"] for c in cs)
    if hi <= lo:
        return None
    step = (hi - lo) / bins
    vol = [0.0] * bins
    for c in cs:
        v = float(c.get("v") or 0)
        a = min(bins - 1, max(0, int((c["l"] - lo) / step)))
        b = min(bins - 1, max(0, int((c["h"] - lo) / step)))
        share = v / (b - a + 1)
        for k in range(a, b + 1):
            vol[k] += share
    total = sum(vol)
    if total <= 0:
        return None
    poc = max(range(bins), key=lambda k: vol[k])
    lo_i = hi_i = poc
    acc = vol[poc]
    while acc < va * total and (lo_i > 0 or hi_i < bins - 1):
        up = vol[hi_i + 1] if hi_i < bins - 1 else -1.0
        dn = vol[lo_i - 1] if lo_i > 0 else -1.0
        if up >= dn:
            hi_i += 1; acc += up
        else:
            lo_i -= 1; acc += dn
    return {"poc": round(lo + (poc + 0.5) * step, 2),
            "vah": round(lo + (hi_i + 1) * step, 2),
            "val": round(lo + lo_i * step, 2)}


def late_metrics(cs):
    """الدخول المتأخر: (البعد على EMA 50، الحركة فآخر 10 شموع) مقسومين على ATR 14، للشمعة المغلقة الأخيرة."""
    c = [x["c"] for x in cs]
    if len(c) < 12:
        return 0.0, 0.0
    e = ema(c, 50)[-1]
    a = None
    for i in range(1, len(cs)):
        tr = max(cs[i]["h"] - cs[i]["l"], abs(cs[i]["h"] - c[i - 1]), abs(cs[i]["l"] - c[i - 1]))
        a = tr if a is None else tr / 14 + (1 - 1 / 14) * a
    a = a or 1e-9
    return (c[-1] - e) / a, (c[-1] - c[-11]) / a


def analyze(all_c, cfg):
    """all_c: من الأقدم للأحدث وآخرها شمعة جارية؛ الإشارة تعتمد على آخر شمعة مغلقة."""
    cs = all_c[:-1]
    closes = [x["c"] for x in all_c]
    H = heikin(cs)
    E = ema([x["c"] for x in H], cfg["ha_ema"])
    Rall = rsi(closes, cfg["rsi_n"])
    i = len(cs) - 1
    r = Rall[i]
    vn = cfg["vol_n"]
    avg = sum(x["v"] for x in cs[-vn:]) / vn
    vol_ratio = cs[i]["v"] / avg if avg else 0
    hist = macd_hist(closes[:-1], cfg["macd_f"], cfg["macd_s"], cfg["macd_g"])[-1]

    vol_ok = (not cfg["vol_on"]) or vol_ratio > cfg["vol_m"]
    last = H[-cfg["ha_c"]:]
    body = lambda x: max(abs(x["c"] - x["o"]), 1e-9)
    bull = all(x["c"] > x["o"] and (min(x["o"], x["c"]) - x["l"]) / body(x) <= cfg["ha_sh"] for x in last) and H[i]["c"] > E[i]
    bear = all(x["c"] < x["o"] and (x["h"] - max(x["o"], x["c"])) / body(x) <= cfg["ha_sh"] for x in last) and H[i]["c"] < E[i]
    ha_b, ha_s = bull or not cfg["ha_on"], bear or not cfg["ha_on"]

    hi_r, lo_r = r >= cfg["rsi_b"], r <= cfg["rsi_s"]
    if cfg["rsi_method"] == "reversal":
        hi_r, lo_r = lo_r, hi_r          # عكس الاتجاه: شراء عند التشبع البيعي
    else:
        # طريقة الاتجاه: نطاق محدود لتفادي الدخول في التشبع (مثلاً شراء فقط بين 65 و 70)
        bmax, smin = float(cfg.get("rsi_bmax") or 0), float(cfg.get("rsi_smin") or 0)
        if bmax > 0:
            hi_r = hi_r and r <= bmax
        if smin > 0:
            lo_r = lo_r and r >= smin
    r_b = (not cfg["rsi_on"]) or hi_r
    r_s = (not cfg["rsi_on"]) or lo_r
    m_b = (not cfg["macd_on"]) or hist > 0
    m_s = (not cfg["macd_on"]) or hist < 0

    sig = None
    if vol_ok and ha_b and r_b and m_b:
        sig = "BUY"
    elif vol_ok and ha_s and r_s and m_s:
        sig = "SELL"

    # كفاءة الحركة (يعتمد على الماضي فقط: الشموع المغلقة)
    rn = max(5, int(cfg.get("rg_n") or 48))
    win = cs[-rn:]
    rng = max(x["h"] for x in win) - min(x["l"] for x in win)
    move = win[-1]["c"] - win[0]["o"]
    eff = abs(move) / rng if rng > 0 else 0.0
    rg_min = float(cfg.get("rg_min") or 0.3)
    regime = ("up" if move > 0 else "down") if eff >= rg_min else "range"
    mode = None
    auto = cfg["rsi_method"] == "auto"
    # حركة السوق اليدوية تتجاوز الكشف التلقائي في الوضع auto: عرضي = وضع النطاق
    mkt = str(cfg.get("mkt") or "auto").lower()
    if auto and mkt in ("side", "up", "down"):
        regime = "range" if mkt == "side" else mkt

    if auto:
        sig, mode = None, None
        candle = cs[i]
        if regime != "range":
            # ---- وضع الاتجاه: الدخول في التصحيح وليس في القمة ----
            lb = max(2, int(cfg.get("au_lb") or 6))
            pb = float(cfg.get("au_pb") or 45)
            recent = Rall[max(0, i - lb):i + 1]
            ema_t = E[i]
            if (regime == "up" and candle["c"] > ema_t and min(recent) <= pb
                    and Rall[i - 1] < 50 <= r and candle["c"] > candle["o"]
                    and ((not cfg["macd_on"]) or hist > 0)):
                sig = "BUY"
            elif (regime == "down" and candle["c"] < ema_t and max(recent) >= 100 - pb
                    and Rall[i - 1] > 50 >= r and candle["c"] < candle["o"]
                    and ((not cfg["macd_on"]) or hist < 0)):
                sig = "SELL"
            mode = "trend" if sig else None
        else:
            # ---- وضع النطاق: الارتداد من حدود Volume Profile ----
            vp_r = volume_profile(cs[-max(10, int(cfg.get("vp_n") or 70)):])
            if vp_r:
                os_ = float(cfg.get("au_os") or 32)
                zone = float(cfg.get("au_zone") or 5)
                px = candle["c"]
                if (px <= vp_r["val"] + zone and Rall[i - 1] <= os_ and r > Rall[i - 1]
                        and candle["c"] > candle["o"]):
                    sig = "BUY"
                elif (px >= vp_r["vah"] - zone and Rall[i - 1] >= 100 - os_ and r < Rall[i - 1]
                        and candle["c"] < candle["o"]):
                    sig = "SELL"
            mode = "range" if sig else None
        if sig and not vol_ok:
            sig, mode = None, None

    # فلتر السوق العرضي (لا يُطبَّق في الوضع التلقائي لأنه يتعامل مع النطاق بنفسه)
    rg_blocked = None
    if sig and not auto and int(cfg.get("rg_on") or 0) and eff < rg_min:
        rg_blocked, sig = sig, None

    # فلتر Volume Profile: منع الدخول إذا كان مستوى قريب جداً في اتجاه الصفقة
    # (لا يُطبَّق على صفقات النطاق في الوضع التلقائي لأنها تدخل عند المستويات عمداً)
    blocked = None
    if sig and mode != "range" and int(cfg.get("vp_on") or 0):
        n = max(10, int(cfg.get("vp_n") or 70))
        vp = volume_profile(cs[-n:])
        dist = float(cfg.get("vp_dist") or 5)
        if vp:
            price = cs[-1]["c"]
            lv = (vp["val"], vp["poc"], vp["vah"])
            if sig == "BUY" and any(0 < L - price < dist for L in lv):
                blocked, sig = "BUY", None
            elif sig == "SELL" and any(0 < price - L < dist for L in lv):
                blocked, sig = "SELL", None
    # فلتر الدخول المتأخر: ما ندخلوش إلا كان السعر مشى بزاف فاتجاه الصفقة (بعيد على EMA ولا حركة كبيرة قبل)
    late_blocked = None
    le, lm = float(cfg.get("late_ema") or 0), float(cfg.get("late_move") or 0)
    if sig and (le > 0 or lm > 0):
        dist, prior = late_metrics(cs)
        dd = 1 if sig == "BUY" else -1
        if (le > 0 and dd * dist > le) or (lm > 0 and dd * prior > lm):
            late_blocked, sig = sig, None
    # حركة السوق اليدوية: صاعد = شراء فقط، هابط = بيع فقط، عرضي/تلقائي = الاتجاهان
    mkt_blocked = None
    if sig and ((mkt == "up" and sig != "BUY") or (mkt == "down" and sig != "SELL")):
        mkt_blocked, sig = sig, None
    return {"sig": sig, "rsi": Rall[-1], "vol": vol_ratio, "macd": hist,
            "ema": ema(closes, cfg["ha_ema"]), "rsi_series": Rall, "vp_block": blocked,
            "rg_block": rg_blocked, "mkt_block": mkt_blocked, "late_block": late_blocked, "rg_eff": round(eff, 2), "regime": regime,
            "mode": (mode or ("trend" if sig else None))}
