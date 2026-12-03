import hmac
import json
import math
import os
import time

import requests
from flask import Flask, Response, jsonify, request, send_from_directory

import bot
import feed
from strategy import analyze
import strategy_va_rejection as va
import report_f

app = Flask(__name__, static_folder="static")
bot.start()


@app.route("/sw.js")
def service_worker():
    # التطبيق (PWA): الـ service worker خاصو يكون فالجذر باش يغطي الموقع كامل
    r = send_from_directory("static", "sw.js")
    r.headers["Cache-Control"] = "no-cache"
    r.headers["Service-Worker-Allowed"] = "/"
    return r


@app.route("/manifest.webmanifest")
def manifest():
    r = send_from_directory("static", "manifest.webmanifest")
    r.headers["Content-Type"] = "application/manifest+json"
    return r


@app.route("/")
def index():
    return send_from_directory("static", "index.html")


@app.route("/api/state")
def state():
    return jsonify(bot.snapshot())


@app.route("/api/chart")
def chart():
    """شموع الرسم البياني: ?limit=400 | ?since=ms (تحديث خفيف) | ?before=ms (أقدم) | ?prefetch=1"""
    try:
        limit = max(10, min(int(request.args.get("limit", 400)), 2000))
        before = request.args.get("before", type=int)
        since = request.args.get("since", type=int)
        return jsonify(bot.chart_data(limit, before, since, request.args.get("prefetch") == "1"))
    except Exception as e:
        return jsonify(error=str(e), candles=[], live=False, loading=False, end=False), 200


def authorized(data):
    pw = os.getenv("ADMIN_PASSWORD")
    return (not pw) or data.get("password") == pw


@app.route("/api/config", methods=["POST"])
def config():
    data = request.get_json(silent=True) or {}
    if not authorized(data):
        return jsonify(error="كلمة المرور غير صحيحة"), 403
    try:
        bot.update_cfg(data.get("cfg", {}))
    except (ValueError, TypeError) as e:
        return jsonify(error=str(e)), 400
    return jsonify(ok=True)


@app.route("/api/reset", methods=["POST"])
def reset():
    if not authorized(request.get_json(silent=True) or {}):
        return jsonify(error="كلمة المرور غير صحيحة"), 403
    bot.reset_stats()
    return jsonify(ok=True)


@app.route("/api/pause", methods=["POST"])
def pause():
    if not authorized(request.get_json(silent=True) or {}):
        return jsonify(error="كلمة المرور غير صحيحة"), 403
    return jsonify(ok=True, paused=bot.toggle_pause())


@app.route("/api/halt", methods=["POST"])
def halt():
    """وقف الطوارئ: {"on": 1|0, "close": 1|0, "password"}"""
    data = request.get_json(silent=True) or {}
    if not authorized(data):
        return jsonify(error="كلمة المرور غير صحيحة"), 403
    return jsonify(ok=True, **bot.emergency(bool(int(data.get("on", 1))), bool(int(data.get("close", 0)))))


@app.route("/api/history")
def history():
    return jsonify(trades=bot.history())


@app.route("/api/telegram/test", methods=["POST"])
def telegram_test():
    """كيصيفط رسالة اختبار لتلجرام (بالتوكن والـ Chat ID لي فالخانات، ولا المحفوظين)."""
    data = request.get_json(silent=True) or {}
    if not authorized(data):
        return jsonify(error="كلمة المرور غير صحيحة"), 403
    try:
        bot.test_telegram(str(data.get("token", "")).strip(), str(data.get("chat", "")).strip())
    except (ValueError, RuntimeError) as e:
        return jsonify(error=str(e)), 400
    return jsonify(ok=True)


@app.route("/api/debug")
def debug():
    try:
        return jsonify(bot.debug())
    except Exception as e:
        return jsonify(error=str(e)), 500


@app.route("/health")
def health():
    return "ok"


# ---------------------------------------------------------------------
# الربط مع MetaTrader 5: الـ EA يتصل بهاتين النقطتين بالمفتاح السري MT5_KEY
# ---------------------------------------------------------------------
def mt5_authorized():
    key = bot.MT5["key"]
    given = str(request.args.get("key", ""))
    return bool(key) and hmac.compare_digest(given.encode(), key.encode())


@app.route("/api/mt5/push", methods=["POST"])
def mt5_push():
    """الـ EA يرسل الشموع وسعر Bid/Ask (وضع live) أو دفعات التاريخ (وضع hist)."""
    if not mt5_authorized():
        return jsonify(error="مفتاح MT5 غير صحيح أو غير مضبوط"), 403
    d = request.get_json(silent=True, force=True) or {}
    try:
        feed.push(d["symbol"], d["tf"], d.get("bars", []), d.get("bid", 0), d.get("ask", 0),
                  d.get("mode", "live"), d.get("days", 0), bool(d.get("last", 0)))
    except (KeyError, ValueError, TypeError) as e:
        return jsonify(error="بيانات غير صالحة: %s" % e), 400
    return jsonify(ok=True)


@app.route("/api/mt5/news", methods=["POST"])
def mt5_news():
    """الـ EA كيصيفط الأخبار القوية ديال الدولار من تقويم MT5: {"events": [[t, name, imp], ...]}"""
    if not mt5_authorized():
        return jsonify(error="مفتاح MT5 غير صحيح أو غير مضبوط"), 403
    d = request.get_json(silent=True, force=True) or {}
    return jsonify(ok=True, n=feed.push_news(d.get("events", [])))


@app.route("/api/mt5/sync")
def mt5_sync():
    """الـ EA يسحب الرمز والفريم وإعدادات التداول وآخر إشارة وطلب التاريخ."""
    if not mt5_authorized():
        return jsonify(error="مفتاح MT5 غير صحيح أو غير مضبوط"), 403
    return Response(json.dumps(bot.mt5_sync(), separators=(",", ":")), mimetype="application/json")


# ---------------------------------------------------------------------
# الاختبار التاريخي: من MT5 إذا كان الـ EA متصلاً (نفس أسعار وسيطك)، وإلا من Bybit (الرمز XAUUSDT)
# ---------------------------------------------------------------------
KLINE_URL = "https://api.bybit.com/v5/market/kline"
BT_SYMBOL = os.getenv("BT_SYMBOL", "XAUUSDT")
MAX_CANDLES = 45000      # ~31 يوم على 1m
ER_N, ER_T = 30, 0.25   # نافذة ومعامل كفاءة الاتجاه لتحديد مناطق الصعود/الهبوط


def fetch_klines(symbol, interval, days):
    end = int(time.time() * 1000)
    start = end - int(days * 86400 * 1000)
    out = []
    while end > start:
        r = requests.get(
            KLINE_URL,
            params={"category": "linear", "symbol": symbol,
                    "interval": interval, "end": end, "limit": 1000},
            timeout=15).json()
        lst = r.get("result", {}).get("list") or []
        if r.get("retCode") != 0 or not lst:
            break
        out.extend(lst)
        end = int(lst[-1][0]) - 1
    out = [k for k in out if int(k[0]) >= start]
    out.sort(key=lambda k: int(k[0]))
    return [{"t": int(k[0]), "o": float(k[1]), "h": float(k[2]),
             "l": float(k[3]), "c": float(k[4]), "v": float(k[5])} for k in out]


def trend_zone(closes, i):
    seg = closes[i - ER_N:i + 1]
    path = sum(abs(seg[j] - seg[j - 1]) for j in range(1, len(seg)))
    er = (seg[-1] - seg[0]) / path if path else 0
    return "up" if er >= ER_T else "down" if er <= -ER_T else "side"


@app.route("/api/backtest", methods=["POST"])
def backtest():
    """نفس منطق bot.manage(): وقف متحرك إلى TPk بعد تجاوزه بـ TRAIL_BUF، ونقل الوقف للدخول عند TP1."""
    try:
        data = request.get_json(silent=True) or {}
        cfg = dict(bot.snapshot()["cfg"])
        symbol = data.get("symbol") or BT_SYMBOL
        tf = str(data.get("interval") or "15").replace("m", "")
        if data.get("strategy") == "pair":
            tf = "1"                    # الخطة الجديدة: جوج صفقات من POC على 1m
        days = float(data.get("days") or 30)
        if days * 1440 / max(1, int(tf)) > MAX_CANDLES:
            lim = round(MAX_CANDLES * int(tf) / 1440, 1)
            return jsonify(error="المدة طويلة لهذا الفريم، الحد الأقصى %s يوم على فريم %s دقيقة" % (lim, tf),
                           total_trades=0, win_rate=0), 200

        SL = float(data.get("sl") or cfg["sl"])
        PV = [float(x) for x in (data.get("tps") or [cfg["tp%d" % k] for k in range(1, 7)])]
        N = len(PV)
        if N < 1:
            return jsonify(error="أدخل هدفاً واحداً على الأقل", total_trades=0, win_rate=0), 200
        cfg["sl"] = SL
        for _k in report_f.FKEYS:          # فلاتر خطة 1 الجداد: من الخانات (بلا حفظ)
            if _k in data and data[_k] is not None:
                cfg[_k] = data[_k]
        if data.get("mkt") in ("auto", "side", "up", "down"):
            cfg["mkt"] = data["mkt"]
        zones = data.get("zones") or "all"
        # كفاءة الحركة: all = كل السوق | range = السوق العرضي فقط | trend = الترند فقط
        rg = data.get("rg") if data.get("rg") in ("range", "trend") else "all"
        try:
            rg_n = max(5, int(float(data.get("rg_n") or cfg.get("rg_n", 48))))
            rg_min = float(data.get("rg_min") or cfg.get("rg_min", 0.3))
        except (TypeError, ValueError):
            return jsonify(error="قيم كفاءة الحركة غير صالحة", total_trades=0, win_rate=0), 200
        be_on = int(cfg.get("be_on", 1))
        BUF = bot.TRAIL_BUF
        # الـ SL لي كيتبع السعر (خطة 1): من الطلب ولا من الإعدادات
        TRM = str(data.get("tr_mode") or cfg.get("tr_mode", "tp"))
        TRV = float(data.get("tr_val") if data.get("tr_val") not in (None, "") else cfg.get("tr_val", 0) or 0)
        TRS = float(data.get("tr_start") or cfg.get("tr_start", 0) or 0) or PV[0]
        if TRM not in va.TRAIL_MODES:
            TRM = "tp"

        src = "bybit"
        if feed.mt5_info()["connected"]:
            try:
                cs = feed.history(bot.CFG["symbol"], int(tf), max(1, math.ceil(days)))
                symbol, src = bot.CFG["symbol"], "mt5"
            except feed.Pending as e:
                return jsonify(error=str(e), total_trades=0, win_rate=0), 200
        else:
            cs = fetch_klines(symbol, tf, days)
        if len(cs) < 100:
            return jsonify(error="بيانات غير كافية", total_trades=0, win_rate=0), 200

        # ── الخطة الجديدة: جوج صفقات من الـ POC (باكتيست فقط) ──
        if data.get("strategy") == "pair":
            import pair_study as ps
            num = lambda v: [float(x) for x in str(v or "").replace("،", ",").split(",") if x.strip()]
            res = ps.study(cs, str(data.get("pfrom") or "1"), str(data.get("pto") or "15"),
                           num(data.get("btps")) or (3, 5, 10), num(data.get("rtps")),
                           max(5, min(2880, int(float(data.get("hold") or 240)))),
                           max(0.0, float(data.get("cost") or 0)), num(data.get("gaps")) or None,
                           "close" if data.get("confirm") == "close" else "full",
                           "poc" if data.get("rej_end") == "poc" else "run",
                           max(0.1, min(100.0, float(data.get("trail") or 2))),
                           "live" if data.get("lvl") == "live" else "frozen")
            res.update(symbol=symbol, source=src, interval=tf, days=days)
            return jsonify(res)
        closes = [c["c"] for c in cs]
        W = 120
        # ── الإصلاح التلقائي ديال خطة 1: كيجرب القيم على 70% من الشموع وكيتأكد على 30% الأخيرة ──
        if data.get("optimize"):
            def _eff(i):
                win = cs[max(0, i - rg_n + 1):i + 1]
                r_ = max(x["h"] for x in win) - min(x["l"] for x in win)
                return abs(win[-1]["c"] - win[0]["o"]) / r_ if r_ > 0 else 0.0
            rg_ok = None if rg == "all" else [(_eff(i) >= rg_min) == (rg == "trend") for i in range(len(cs))]
            if data.get("n_tp"):
                cfg["n_tp"] = int(data["n_tp"])
            pv_all = [float(x) for x in (data.get("tps_all") or PV)]
            cfg.update(tr_mode=TRM, tr_val=TRV, tr_start=float(data.get("tr_start") or cfg.get("tr_start", 0) or 0))
            res = report_f.optimize_f(cs, cfg, SL, pv_all, BUF, be_on, max(60, ER_N), rg_ok,
                                      max(0.0, float(data.get("cost") or 0.11)), str(data.get("goal") or "net"))
            return jsonify(strategy="f_opt", candles=len(cs), source=src, symbol=symbol, **res)
        results, hits, sl_n, be_n, trail_n, filtered, pos = [], [0] * N, 0, 0, 0, 0, None
        rg_skipped = 0
        frep = report_f.FReport(cs, int(tf), int(cfg.get("rsi_n", 14) or 14))   # تقرير أسباب الخسارة (تحليل فقط)

        def eff_at(i):
            """كفاءة الحركة على آخر rg_n شمعة مسدودة (نفس حساب البوت)."""
            win = cs[max(0, i - rg_n + 1):i + 1]
            r = max(x["h"] for x in win) - min(x["l"] for x in win)
            return abs(win[-1]["c"] - win[0]["o"]) / r if r > 0 else 0.0

        gate = report_f.RiskGate.of(cfg)
        _ttf = str(cfg.get("f_ttf") or "0")
        htl = (report_f.htf_trend_list(cs, int(_ttf), str(cfg.get("f_tmeth") or "combo"))
               if _ttf != "0" and int(_ttf) > report_f.tf_of(cs) else None)
        fskip = {}

        def close(pts):
            nonlocal pos
            results.append(pts)
            frep.close(pos["rec"], pts)
            gate.close(c["t"], pts)
            pos = None

        for i in range(max(60, ER_N), len(cs) - 1):
            c = cs[i]
            if pos:
                d, st = pos["d"], pos["stage"]
                # 1) الوقف أولاً (تقدير متحفظ عند التلامس في نفس الشمعة)
                if (c["l"] <= pos["sl"]) if d == 1 else (c["h"] >= pos["sl"]):
                    got = round(d * (pos["sl"] - pos["entry"]), 2)
                    if got > 0:
                        trail_n += 1          # وقف متحرك (من هدف لهدف ولا كيتبع السعر)
                    elif got == 0:
                        be_n += 1
                    else:
                        sl_n += 1
                    close(got)
                    continue
                # 2) الأهداف المحققة
                for k in range(N):
                    if not pos["hit"][k] and ((c["h"] >= pos["entry"] + PV[k]) if d == 1 else (c["l"] <= pos["entry"] - PV[k])):
                        pos["hit"][k] = 1
                        hits[k] += 1
                if pos["hit"][N - 1]:
                    close(PV[N - 1])
                    continue
                # 3) تحريك الوقف إلى TPk بعد تجاوزه بـ BUF
                ext = c["h"] if d == 1 else c["l"]
                for k in range(1, N):
                    if st < k and d * (ext - (pos["entry"] + d * (PV[k - 1] + BUF))) >= 0:
                        st = k
                if st != pos["stage"]:
                    pos["stage"] = st
                    pos["sl"] = va.better_sl(pos["sl"], pos["entry"] + d * PV[st - 1], d)
                elif st == 0 and pos["hit"][0] and not pos["be"] and be_on:
                    pos["be"] = 1
                    pos["sl"] = va.better_sl(pos["sl"], pos["entry"], d)
                # 4) SL لي كيتبع السعر
                pos["best"] = max(pos["best"], c["h"]) if d == 1 else min(pos["best"], c["l"])
                pos["sl"] = va.better_sl(pos["sl"], va.trail_level(TRM, TRV, TRS, pos["entry"], d, pos["best"]), d)
                continue

            if rg != "all" and (eff_at(i) >= rg_min) != (rg == "trend"):
                rg_skipped += 1
                continue
            zone = trend_zone(closes, i)
            if zones == "trend" and zone == "side":
                continue
            if zones == "up" and zone != "up":
                continue
            if zones == "down" and zone != "down":
                continue

            sig = analyze(cs[max(0, i - W):i + 2], cfg)["sig"]
            if not sig:
                continue
            if zones != "all" and ((sig == "BUY") != (zone == "up")):
                filtered += 1
                continue
            d = 1 if sig == "BUY" else -1
            why = ((report_f.htf_block(cfg, d, htl[i]) if htl else "") or
                   report_f.entry_block(cfg, d, report_f.entry_feats(cs[max(0, i - W):i + 1])) or gate.block(c["t"]))
            if why:
                key = why.split(" ")[0] if not why.startswith("الوقت") else "الوقت"
                key = {"ADX": "ADX ضعيف"}.get(key, key) if "VWAP" not in why else "البعد على VWAP"
                key = {"البعد": "البعد على EMA", "حالة": "حالة السوق", "عكس": "الاتجاه مع الحالة", "ماشي": "الاتجاه مع الحالة",
                       "وصلات": "خسارة النهار", "توقف": "خسارات متتابعة", "الويكاند": "الويكاند والافتتاح", "خبر:": "الأخبار",
                       "عكس": "عكس الاتجاه الكبير", "بلا": "بلا اتجاه كبير"}.get(key, key)
                fskip[key] = fskip.get(key, 0) + 1
                continue
            e = cs[i]["c"]
            pos = {"d": d, "entry": e, "sl": e - d * SL, "hit": [0] * N, "stage": 0, "be": 0, "best": e,
                   "rec": frep.open(i, d, e, SL, PV[0])}

        n = len(results)
        wins = sum(1 for p in results if p > 0)
        return jsonify(total_trades=n, winning_trades=wins, losing_trades=sl_n,
                       be_hits=be_n, trail_hits=trail_n,
                       win_rate=round(wins / n * 100, 2) if n else 0,
                       total_points=round(sum(results), 1),
                       tp_hits=hits, sl_hits=sl_n, filtered=filtered, rg=rg, rg_skipped=rg_skipped, fskip=fskip,
                       report=frep.report(),
                       candles=len(cs), symbol=symbol, source=src)
    except Exception as e:
        return jsonify(error=str(e), total_trades=0, win_rate=0), 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 8000)))
