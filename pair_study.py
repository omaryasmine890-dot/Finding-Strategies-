"""
الخطة الجديدة (باكتيست فقط): جوج صفقات من الـ POC، غير بالفوليوم بروفايل (بلا RSI).

القواعد (من المكالمة):
  • كنحلو شراء + بيع ملي يمس الثمن الـ POC (المستويات كيتجمدو ملي كنحلو). الاتجاه ما كيهمناش.
  • ملي يوصل الثمن لـ VAH (ولا VAL بالعكس):
      - اختراق: شمعة تسدات برا VAH (+ فوليوم إلا كان الفلتر شاعل)، ومن بعد «إغلاق صريح»:
          شمعة كاملة برا VAH (الجسم والذيل بجوج فوق VAH · تحت VAL للبيع). إلا رجعات تسدات للداخل قبل = اختراق كاذب → بحال الرفض
          → كنسدو البيع · الشراء كيبقى · الـ SL ديالو = ثمن الإغلاق ناقص «المسافة»
          → أهداف الاختراق بالنقط (مثلا 3، 5، 10) · كل هدف كيطلع الـ SL للهدف لي قبلو
      - رفض: مس VAH وتسد للداخل
          → كنسدو الشراء بربح · البيع كيبقى · الـ SL ديالو = ثمن الإغلاق زايد «المسافة»
          → أهداف التصحيح بالنقط (مثلا 2، 4)، من بعد الـ POC، و (إلا اخترتي «كتكمل») VAL
            · كل هدف كيقفل الربح لي قبلو
  • «كتكمل»: من بعد آخر هدف (الاختراق والرفض) الـ SL كيولي نسبي: كيتبع أحسن ثمن بـ «trail» نقط
  • الربح ديال الدورة = الفرق بين الصفقة لي تسدات والصفقة لي بقات، ناقص جوج سبريدات.
  • أقصى وقت للصفقة لي بقات (دقائق) · من بعد الدورة كنتسناو لمسة جديدة للـ POC.

البحث الأوتوماتيكي: كل فريم بروفايل فالمدى × كل مسافة SL × فلتر الفوليوم (بلا / بيه).
كلشي على شموع 1m مسدودة. داخل الشمعة: الـ SL قبل الهدف (محافظ).
"""
import numpy as np

import strategy_va_rejection as va

PTF_ALL = ("1", "2", "3", "5", "10", "15", "30", "60")
GAPS = (0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 5.0, 7.0, 10.0, 15.0, 20.0)
VOLS = (0.0, 1.2)
MIN_N = 20


def _ptfs(a, b):
    a, b = int(a), int(b)
    lo, hi = min(a, b), max(a, b)
    return [p for p in PTF_ALL if lo <= int(p) <= hi] or ["5"]


def _day_states(d):
    """حالة كل نهار (UTC): صاعد / هابط / عرضي، من الكفاءة = |الإغلاق − الافتتاح| / (الأعلى − الأدنى)."""
    g = d.groupby(d.index.date).agg(o=("open", "first"), h=("high", "max"), l=("low", "min"), c=("close", "last"))
    out = {}
    for day, r in g.iterrows():
        rng = r.h - r.l
        eff = abs(r.c - r.o) / rng if rng > 0 else 0
        out[day] = ("up" if r.c > r.o else "down") if eff >= 0.5 else "range"
    return out


def _start(st, r, s, d, case, p, gap):
    """كنسدو وحدة من الجوج فإغلاق الشمعة r، والثانية (الاتجاه d) كتبقى."""
    c1 = float(r.close)
    P = st["lv"][1]
    if case == "brk":
        tps = [c1 + d * t for t in p["btps"]]
    else:
        tps = [c1 + d * t for t in p["rtps"] if t < abs(c1 - P)] + [P]
        if p.get("rej_end", "run") == "run":              # ما كتتسدش فالـ POC: كتكمل للمستوى لخر وما موراه
            F = st["lv"][2] if d == -1 else st["lv"][0]   # بيع → VAL · شراء → VAH
            tps += [F]
    st.update(ph="one", d=d, case=case, c1=c1, nb=0, tps=tps, k=0, sl=c1 - d * gap, mfe=0.0)


def step(st, r, p, cost, i=0):
    """شمعة 1m مسدودة وحدة (نفس المنطق فالباكتيست وفالبوت الحقيقي).
    st = None (كنتسناو الـ POC) ولا حالة الدورة. كيرجع (st, صفقة مسدودة ولا None)."""
    gap, vmin, hold = float(p["gap"]), float(p["vol"]), int(p["hold"])
    if st is None:
        if (not np.isnan(r.poc) and r.vah > r.val and r.low <= r.poc <= r.high
                and r.val < r.close < r.vah):
            return {"ph": "pair", "i0": i, "ts": int(r.Index.value // 1000000), "e": float(r.close),
                    "lv": [float(r.vah), float(r.poc), float(r.val)]}, None
        return None, None
    H, P, L = st["lv"]
    if p.get("lvl") == "live" and st["ph"] in ("pair", "pend") and not np.isnan(r.poc) and r.vah > r.val:
        st["lv"] = [float(r.vah), float(r.poc), float(r.val)]   # مستويات متحركة: كتتبع آخر بروفايل حتى تتسد وحدة
        H, P, L = st["lv"]
    if st["ph"] == "pend":                                 # اختراق كيتسنى «الإغلاق الصريح»
        s = st["ps"]
        X = H if s == 1 else L
        full = (r.low > X) if s == 1 else (r.high < X)     # الشمعة كاملة برا (الجسم والذيل)
        back = (r.close < X) if s == 1 else (r.close > X)  # رجعات تسدات للداخل
        if full:
            _start(st, r, s, s, "brk", p, gap)
        elif back:
            _start(st, r, s, -s, "rej", p, gap)            # اختراق كاذب: بحال الرفض
        return st, None
    if st["ph"] == "pair":
        up, dn = r.high >= H, r.low <= L
        if up or dn:
            s = 1 if (up and (not dn or r.close >= P)) else -1     # جهة المستوى لي تمس
            X = H if s == 1 else L
            beyond = (r.close > X) if s == 1 else (r.close < X)
            volok = vmin <= 0 or (r.vol_avg > 0 and r.volume >= vmin * r.vol_avg)
            if beyond and not volok:
                return st, None                            # تسد برا بلا فوليوم: كنتسناو
            if beyond and p.get("confirm", "full") == "full" and not ((r.low > X) if s == 1 else (r.high < X)):
                st.update(ph="pend", ps=s)                 # كنتسناو شمعة كاملة برا
            elif beyond:
                _start(st, r, s, s, "brk", p, gap)
            else:
                _start(st, r, s, -s, "rej", p, gap)
        return st, None
    # ── الصفقة لي بقات ──
    d, c1 = st["d"], st["c1"]
    st["nb"] = st.get("nb", 0) + 1
    adv = r.low if d == 1 else r.high
    fav = r.high if d == 1 else r.low
    px, res = None, ""
    if d * (adv - st["sl"]) <= 0:
        px, res = st["sl"], ("sl" if st["k"] == 0 else "trail")
    else:
        st["mfe"] = max(st["mfe"], d * (fav - c1))
        while st["k"] < len(st["tps"]) and d * (fav - st["tps"][st["k"]]) >= 0:
            st["k"] += 1
            prev = c1 if st["k"] == 1 else st["tps"][st["k"] - 2]
            st["sl"] = prev if d * (prev - st["sl"]) > 0 else st["sl"]
        run_on = p.get("rej_end", "run") == "run"
        if st["k"] >= len(st["tps"]) and run_on:         # فات آخر هدف: الـ SL ولا نسبي، كيتبع الثمن بـ «trail» نقط
            best = c1 + d * st["mfe"]
            tsl = best - d * float(p.get("trail", 2.0))
            if d * (tsl - st["sl"]) > 0:
                st["sl"] = tsl
            if hold and st["nb"] >= hold:
                px, res = float(r.close), "time"
        elif st["k"] >= len(st["tps"]):
            px, res = st["tps"][-1], "tp"
        elif hold and st["nb"] >= hold:
            px, res = float(r.close), "time"
    if px is None:
        return st, None
    tr = {"pts": round(d * (px - c1) - 2 * cost, 2), "case": st["case"], "res": res, "i": st.get("i0", 0),
          "ts": st.get("ts", 0), "risk": gap + 2 * cost, "mfe": round(st["mfe"], 2), "k": st["k"],
          "d": d, "c1": round(c1, 2), "px": round(px, 2)}
    return None, tr


def run(rows, p, cost):
    """p: gap, vol, btps, rtps, hold, confirm, rej_end, trail."""
    out, st = [], None
    for i in range(1, len(rows)):
        st, tr = step(st, rows[i], p, cost, i)
        if tr:
            r0 = rows[tr["i"]]
            tr["day"] = r0.Index.date()
            tr["time"] = r0.Index.strftime("%m-%d %H:%M")
            out.append(tr)
    return out


def _sum(tr, n_bars=None):
    m = len(tr)
    if not m:
        return {"n": 0}
    pts = [t["pts"] for t in tr]
    w = [x for x in pts if x > 0]
    lo = [x for x in pts if x < 0]
    o = {"n": m, "wins": len(w), "losses": len(lo), "be": m - len(w) - len(lo),
         "wr": round(100 * len(w) / m, 1), "net": round(sum(pts), 1), "avg": round(sum(pts) / m, 2),
         "aw": round(sum(w) / len(w), 2) if w else 0, "al": round(sum(lo) / len(lo), 2) if lo else 0,
         "pf": round(sum(w) / abs(sum(lo)), 2) if lo else None}
    o["ratio"] = round(o["aw"] / abs(o["al"]), 2) if o["al"] else None
    if n_bars:
        half = n_bars // 2
        o["h1"] = round(sum(t["pts"] for t in tr if t["i"] < half), 1)
        o["h2"] = round(sum(t["pts"] for t in tr if t["i"] >= half), 1)
    return o


def study(cs: list, pfrom="1", pto="15", btps=(3, 5, 10), rtps=(2, 4), hold=240, cost=0.2, gaps=None,
          confirm="full", rej_end="run", trail=2.0, lvl="frozen") -> dict:
    gaps = sorted(set(float(g) for g in (gaps or GAPS) if 0 <= float(g) <= 100))[:16] or list(GAPS)
    btps = sorted(float(x) for x in btps if float(x) > 0) or [3.0, 5.0, 10.0]
    rtps = sorted(float(x) for x in rtps if float(x) > 0)
    base = va._ohlcv(cs)
    states = _day_states(base)
    res, best = [], None
    for ptf in _ptfs(pfrom, pto):
        d = va.prepare(base, ptf)
        rows = list(d.itertuples())
        n = len(rows)
        grid, top = [], None
        for vol in VOLS:
            for gap in gaps:
                tr = run(rows, {"gap": gap, "vol": vol, "btps": btps, "rtps": rtps, "hold": int(hold),
                                "confirm": confirm, "rej_end": rej_end, "trail": trail, "lvl": lvl}, cost)
                sm = _sum(tr, n)
                cell = {"gap": gap, "vol": vol, **sm}
                grid.append(cell)
                if sm["n"] >= MIN_N and (top is None or sm["net"] > top[0]["net"]):
                    top = (cell, tr)
        item = {"ptf": ptf, "bars": n, "grid": grid}
        if top:
            cell, tr = top
            item["best"] = cell
            item["cases"] = {k: _sum([t for t in tr if t["case"] == k]) for k in ("brk", "rej")}
            item["states"] = {k: _sum([t for t in tr if states.get(t["day"]) == k]) for k in ("up", "down", "range")}
            item["res"] = {k: sum(1 for t in tr if t["res"] == k) for k in ("tp", "trail", "sl", "time")}
            item["trades"] = [{k: t[k] for k in ("time", "case", "res", "pts", "mfe")} for t in tr[-30:][::-1]]
            if best is None or cell["net"] > best["net"]:
                best = dict(cell, ptf=ptf)
        res.append(item)
    days = {"up": 0, "down": 0, "range": 0}
    for v in states.values():
        days[v] += 1
    return {"strategy": "pair", "ptfs": res, "best": best, "btps": btps, "rtps": rtps, "hold": hold, "cost": cost,
            "gaps": gaps, "confirm": confirm, "rej_end": rej_end, "trail": trail, "lvl": lvl, "vols": list(VOLS), "days_by_state": days, "candles": len(cs), "min_n": MIN_N}
