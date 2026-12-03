"""البوت: يقرأ شموع MetaTrader 5 (يدفعها الـ EA) ويتداول ورقيًا، ويرسل الإشارات للـ EA لتنفيذها."""
import json
import os
import threading
import time
from collections import deque

import requests

import feed
from feed import EXCHANGE, fetch_recent, offset_info
from sessions import SESSIONS, session_ok, weekend_block
from strategy import analyze, load_cfg, volume_profile
from tf import TF_MINUTES, norm_tf
import strategy_va_rejection as va
import report_f
import pair_study as ps

# ---------------------------------------------------------------------
# الأهداف: 10 أهداف (TP1 .. TP10)
# ---------------------------------------------------------------------
NTP = 10
TRAIL_BUF = 2.0   # الوقف لا يتحرك إلى TPk إلا بعد تجاوزه بنقطتين (مثل الباكتيست)
TP_KEYS = tuple("tp%d" % i for i in range(1, NTP + 1))
DEFAULT_TPS = {"tp1": 5.0, "tp2": 10.0, "tp3": 15.0, "tp4": 20.0, "tp5": 25.0,
               "tp6": 30.0, "tp7": 35.0, "tp8": 40.0, "tp9": 45.0, "tp10": 50.0}

# ---------------------------------------------------------------------
# دعم فريم 3 و5 دقائق (MT5 يدعمهما مباشرة)
# ---------------------------------------------------------------------
TF_MIN = dict(TF_MINUTES)
TF_MIN.setdefault("3", 3)
TF_MIN.setdefault("5", 5)
_EXTRA_TF = {"3": "3", "3m": "3", "3min": "3", "5": "5", "5m": "5", "5min": "5"}


def _norm_tf(v):
    """يستخدم norm_tf الأصلية، وإن رفضت الفريم يجرّب 3 و5 دقائق."""
    try:
        return norm_tf(v)
    except ValueError:
        k = _EXTRA_TF.get(str(v).strip().lower())
        if k:
            return k
        raise


CFG = load_cfg()
SETTINGS_FILE = os.getenv("SETTINGS_FILE", "settings.json")
try:
    with open(SETTINGS_FILE, encoding="utf-8") as f:
        CFG.update(json.load(f))
except Exception:
    pass
CFG.setdefault("ses_on", 0)
CFG.setdefault("mkt", "auto")   # حركة السوق: auto | side | up | down
CFG.setdefault("n_tp", 6)
CFG.setdefault("be_on", 1)      # نقل الوقف لنقطة الدخول فور لمس TP1
CFG.setdefault("au_pb", 45)     # auto: مستوى تصحيح RSI في الاتجاه
CFG.setdefault("au_lb", 6)      # auto: عدد الشموع للبحث عن التصحيح
CFG.setdefault("au_os", 32)     # auto: تشبع بيعي في النطاق (الشرائي = 100 - القيمة)
CFG.setdefault("au_zone", 5.0)  # auto: المسافة من VAL/VAH في النطاق
CFG.setdefault("vp_tf", "15")   # فريم Volume Profile (POC/VAH/VAL): يدوي، الافتراضي 15 دقيقة
CFG.setdefault("rg_on", 0)      # فلتر السوق العرضي
CFG.setdefault("rg_n", 48)      # عدد الشموع لقياس كفاءة الحركة
CFG.setdefault("rg_min", 0.3)   # أقل كفاءة مسموحة للدخول
CFG.setdefault("vp_on", 0)      # فلتر Volume Profile
CFG.setdefault("vp_n", 70)      # عدد الشموع لحساب البروفايل
CFG.setdefault("vp_dist", 5.0)  # أقل مسافة (نقطة) مسموحة بين الدخول وأقرب مستوى       # عدد الأهداف المستعملة (1..10): الصفقة تُغلق عند آخر هدف
CFG.setdefault("rsi_bmax", 0)   # سقف RSI للشراء (0 = معطّل)
CFG.setdefault("rsi_smin", 0)   # أرضية RSI للبيع (0 = معطّل)
CFG.setdefault("f_news", 0)           # خطة 1: 1 = ما تحلش صفقات قرب الأخبار القوية
CFG.setdefault("va_news", 0)          # خطة 2: 1 = ما تحلش صفقات قرب الأخبار القوية
CFG.setdefault("news_before", 30.0)   # دقائق قبل الخبر
CFG.setdefault("news_after", 30.0)    # دقائق من بعد الخبر
CFG.setdefault("news_imp", 3)         # 3 = غير الأخبار القوية · 2 = القوية والمتوسطة
CFG.setdefault("f_adx_min", 0.0)       # خطة 1: أقل ADX باش ندخلو (0 = طافي)
CFG.setdefault("f_vwap", "")          # خطة 1: البعد على VWAP ديال النهار ("" طافي · "lt:5" قريب · "gt:5" بعيد)
CFG.setdefault("va_maxbody", 0.0)     # خطة 2: أقصى جسم الشمعة % (0 = طافي)
CFG.setdefault("va_vwap", "")         # خطة 2: البعد على VWAP
CFG.setdefault("va_hours_off", "")    # خطة 2: الساعات لي ما كتخدمش فيها
CFG.setdefault("f_ttf", "0")          # خطة 1: فريم الاتجاه الكبير (0 = طافي · 5, 10, 15, 30, 60)
CFG.setdefault("f_tneut", 0)          # خطة 1: 1 = ما ندخلوش ملي يكون الفريم الكبير بلا اتجاه
CFG.setdefault("f_tmeth", "combo")    # خطة 1: طريقة حساب الاتجاه (ema, struct, delta, combo)
CFG.setdefault("f_wk", 0)             # خطة 1: 1 = ما تخدمش فالويكاند وعند الافتتاح
CFG.setdefault("va_wk", 0)            # خطة 2: 1 = ما تخدمش فالويكاند وعند الافتتاح
CFG.setdefault("wk_fri", 21.0)        # ساعة سدان السوق الحقيقي نهار الجمعة (UTC)
CFG.setdefault("wk_sun", 23.0)        # ساعة الافتتاح نهار الحد (UTC)
CFG.setdefault("wk_after", 2.0)       # شحال من ساعة كنتسناو من بعد الافتتاح
CFG.setdefault("f_ema_lo", 0.0)      # خطة 1: منطقة البعد على EMA لي ما كندخلوش فيها: من (×ATR)
CFG.setdefault("f_ema_hi", 0.0)      # … حتى (0 و 0 = طافي)
CFG.setdefault("f_states", report_f.ALL_STATES)   # خطة 1: حالات السوق لي كتخدم فيها (2,1,0,-1,-2)
CFG.setdefault("f_state_dir", 0)     # خطة 1: 0 = بلا · 1 = ماشي عكس حالة السوق · 2 = غير مع حالة السوق
CFG.setdefault("f_hours_off", "")    # خطة 1: الساعات لي ما كتخدمش فيها (asia,lon,lonny,ny,night)
CFG.setdefault("f_day_loss", 0.0)    # خطة 1: أقصى خسارة فالنهار بالنقط (0 = بلا)
CFG.setdefault("f_cl_n", 0)          # خطة 1: التوقف من بعد هاد العدد ديال الخسارات المتتابعة (0 = بلا)
CFG.setdefault("f_cl_h", 0.0)        # … لمدة هاد الساعات (0 = حتى لغدا)
CFG.setdefault("late_ema", 0.0)   # خطة 1: أقصى بعد على EMA 50 فاتجاه الصفقة (×ATR، 0 = معطّل)
CFG.setdefault("late_move", 0.0)  # خطة 1: أقصى حركة فآخر 10 شموع فاتجاه الصفقة (×ATR، 0 = معطّل)
CFG.setdefault("ses", "lon_ny")
CFG.setdefault("tg_on", 1)
CFG.setdefault("al_on", 1)       # تنبيه تيليغرام ملي يقرب الثمن من VAH/VAL ديال البروفايل لي فالرسم (0 = طافي)
CFG.setdefault("al_dist", 2.0)   # شحال من نقطة قبل المستوى كيتصيفط التنبيه
CFG.setdefault("al_rearm", 3.0)  # محاولة جديدة غير إلا بعد الثمن هاد النقط زايدين على المسافة ديال التنبيه
CFG.setdefault("tg_tp", 1)
# إعدادات التداول الفعلي عبر MT5
CFG.setdefault("mt5_on", 0)       # 1 = أرسل الإشارات للـ EA ليفتح صفقات حقيقية
CFG.setdefault("mt5_lot", 0.01)   # حجم اللوت ديال خطة 1
CFG.setdefault("va_lot", CFG.get("mt5_lot", 0.01))   # حجم اللوت ديال خطة 2
CFG.setdefault("f_spr", 0.0)      # خطة 1: أقصى سبريد (ask − bid بالنقط) باش تتحل صفقة · 0 = بلا حد
CFG.setdefault("va_spr", 0.0)     # خطة 2: أقصى سبريد · 0 = بلا حد
CFG.setdefault("halt", 0)         # وقف الطوارئ: 1 = ما تتحل حتى صفقة جديدة (الموقع و MT5)
CFG.setdefault("kill_id", 0)      # كيتزاد ملي كتطلب سد كل صفقات MT5
CFG.setdefault("mt5_tp", 2)       # رقم الهدف (1..6) كـ Take Profit عند إيقاف الوقف المتحرك
CFG.setdefault("mt5_trail", 1)    # 1 = وقف متحرك مع الأهداف (TP النهائي = TP10)
# خطة التداول: f = خطة 1 (F-Style) فقط | va = خطة 2 (رفض VAH/VAL) فقط | both = الخطتين معا
#               auto = حسب كفاءة الحركة: سوق عرضي -> خطة 2، ترند (صاعد/هابط) -> خطة 1
CFG.setdefault("plan", "f")
CFG.setdefault("va_sl", va.SL_BUFFER)   # خطة 2: مسافة الـ SL من الذيل (نقط)
CFG.setdefault("va_ptf", "5")           # خطة 2: فريم الفوليوم بروفايل (2 / 3 / 5 دقائق)
for _i, _v in enumerate(va.TPS_DEFAULT):   # خطة 2: الأهداف اليدوية (0 = مطفي)
    CFG.setdefault("va_tp%d" % (_i + 1), _v)
CFG.setdefault("va_gap", va.GAP_DEFAULT)  # خطة 2: فارق الـ SL المتحرك
CFG.setdefault("va_trend", "combo")       # خطة 2: فلتر الاتجاه (إجباري): ema / struct / delta / combo
if CFG.get("va_trend") == "off":          # الاتجاه ولا إجباري: الإعداد القديم «بلا فلتر» كيولي المجموع
    CFG["va_trend"] = "combo"
CFG.setdefault("va_tr_mode", "tp")        # خطة 2: الـ SL لي كيتبع السعر: tp (بلا) / dist (مسافة) / pct (نسبة)
CFG.setdefault("va_tr_val", 1.0)          # خطة 2: المسافة (نقط) ولا النسبة (%)
CFG.setdefault("va_tr_start", 0.0)        # خطة 2: كيبدا من ربح (نقط) · 0 = من الهدف 1
CFG.setdefault("tr_mode", "tp")           # خطة 1: الـ SL لي كيتبع السعر: tp (بلا) / dist / pct
CFG.setdefault("tr_val", 2.0)             # خطة 1: المسافة (نقط) ولا النسبة (%)
CFG.setdefault("tr_start", 0.0)           # خطة 1: كيبدا من ربح (نقط) · 0 = من الهدف 1
CFG.setdefault("va_minstr", 0.0)          # خطة 2: أقل قوة للدخول (0 = بلا)
CFG.setdefault("va_minvol", 0.0)          # خطة 2: أقل فوليوم ديال شمعة الرفض قدام المتوسط (0 = بلا)
# خطة 3: التصحيح من بعد التشبع (باكتيست فقط دابا · البوت ما كيحلش بيها صفقات)
for _k, _v in {"h_mode": "single", "h_rsi_n": 14, "h_ob": 80.0, "h_os": 20.0, "h_lo": 40.0, "h_hi": 60.0,
               "h_corr": 10.0, "h_corr_rsi": 0.0, "h_max_loss": 30.0, "h_max_bars": 16, "h_wait_bars": 0,
               "h_adx_max": 0.0, "h_trend_block": 0, "h_atr_min": 0.0, "h_atr_max": 0.0, "h_hours_off": "",
               "h_tf": "15",
               # نسخة البروفايل: جوج صفقات من POC، الخروج بـ VAH/VAL، الاختراق الكاذب و RSI
               "hp_ptf": "2", "hp_rsi_tf": "5", "hp_rsi_n": 14, "hp_ob": 80.0, "hp_os": 20.0, "hp_bk_vol": 1.2,
               "hp_bk_hold": 1, "hp_max_loss": 60.0, "hp_max_bars": 0, "hp_min_w": 0.0, "hp_hours_off": "",
               "hp_max_w": 0.0, "hp_cool": 0, "hp_max_day": 0, "hp_adx_min": 0.0, "hp_renew": 0,
               "hp_sat_exit": 0}.items():
    CFG.setdefault(_k, _v)
CFG.setdefault("va_maxwick", 0.0)         # خطة 2: أقصى ذيل كنسبة من الشمعة (%) · 0 = بلا
CFG.setdefault("va_tgt_p", 0.0)           # خطة 2: الهدف 1 = الربح لي كيوصلو ليه هاد % من آخر 50 إشارة · 0 = الأهداف اليدوية
CFG.setdefault("va_slk", 0.0)             # خطة 2: الـ SL = هاد الرقم × الهدف 1 (من الدخول) · 0 = من الذيل
CFG.setdefault("va_minsl", 0.0)           # خطة 2: أقل SL من الدخول: كيتجاهل الرفض بذيل صغير (0 = بلا)
CFG.setdefault("va_minw", 0.0)            # خطة 2: أقل عرض البروفايل VAH−VAL (0 = بلا)
CFG.setdefault("va_ttf", "5")             # خطة 2: فريم فلتر الاتجاه (1, 2, 3, 5, 10, 15, 60, 240, 1440)
CFG.setdefault("va_maxsl", 0.0)           # خطة 2: أقصى SL من الدخول (0 = بلا حد)
CFG.setdefault("va_close", "auto")        # خطة 2: هدف الإغلاق (1..5) ولا auto = حسب قوة الحركة
VA_TP_KEYS = tuple("va_tp%d" % i for i in range(1, va.MAX_TPS + 1))


def va_tps():
    return [float(CFG.get(k, 0) or 0) for k in VA_TP_KEYS]
for _k, _v in DEFAULT_TPS.items():     # tp7 .. tp10 (وأي هدف ناقص) تأخذ القيمة الافتراضية
    CFG.setdefault(_k, _v)
CFG["exchange"] = EXCHANGE              # المصدر الوحيد: MT5 (أي قيمة قديمة تُستبدل)

# بيانات تلجرام سرّية: لا تدخل CFG ولا تُعاد في /api/state
TG_FILE = os.getenv("TG_FILE", "telegram.json")
TG = {"token": os.getenv("TELEGRAM_TOKEN", ""), "chat": os.getenv("TELEGRAM_CHAT_ID", "")}
try:
    with open(TG_FILE, encoding="utf-8") as f:
        TG.update({k: v for k, v in json.load(f).items() if v})
except Exception:
    pass

# مفتاح الربط مع الـ EA (سرّي): يفضّل ضبطه كمتغير بيئة MT5_KEY في Railway
MT5_FILE = os.getenv("MT5_FILE", "mt5.json")
MT5 = {"key": os.getenv("MT5_KEY", "")}
try:
    with open(MT5_FILE, encoding="utf-8") as f:
        MT5.update({k: v for k, v in json.load(f).items() if v and not os.getenv("MT5_KEY")})
except Exception:
    pass

try:
    CFG["tf"] = _norm_tf(CFG["tf"])
except ValueError:
    CFG["tf"] = "1"
FIELDS = {"exchange": str, "symbol": str, "tf": str, "rsi_method": str, "vol_on": int, "vol_n": int,
          "vol_m": float, "rsi_on": int, "rsi_n": int, "rsi_b": float, "rsi_s": float, "rsi_bmax": float, "rsi_smin": float, "late_ema": float, "late_move": float,
          "f_ema_lo": float, "f_ema_hi": float, "f_states": str, "f_state_dir": int, "f_hours_off": str,
          "f_day_loss": float, "f_cl_n": int, "f_cl_h": float,
          "f_ttf": str, "f_tneut": int, "f_tmeth": str, "f_adx_min": float, "f_vwap": str,
          "va_maxbody": float, "va_vwap": str, "va_hours_off": str,
          "f_news": int, "va_news": int, "news_before": float, "news_after": float, "news_imp": int,
          "f_wk": int, "va_wk": int, "wk_fri": float, "wk_sun": float, "wk_after": float, "macd_on": int,
          "macd_f": int, "macd_s": int, "macd_g": int, "ha_on": int, "ha_ema": int, "ha_c": int,
          "ha_sh": float, "sl": float, "tp1": float, "tp2": float, "tp3": float,
          "tp4": float, "tp5": float, "tp6": float,
          "tp7": float, "tp8": float, "tp9": float, "tp10": float,
          "n_tp": int, "be_on": int, "au_pb": float, "au_lb": int, "au_os": float, "au_zone": float, "rg_on": int, "rg_n": int, "rg_min": float, "vp_on": int, "vp_n": int, "vp_tf": str, "vp_dist": float, "ses_on": int, "ses": str, "tg_on": int, "tg_tp": int, "al_on": int, "al_dist": float, "al_rearm": float,
          "mt5_on": int, "mt5_lot": float, "va_lot": float, "f_spr": float, "va_spr": float, "mt5_tp": int, "mt5_trail": int, "mkt": str,
          "plan": str, "va_sl": float, "va_ptf": str, "va_gap": float, "va_close": str, "va_maxsl": float, "va_trend": str, "va_ttf": str,
          "va_minstr": float, "va_minvol": float, "va_minsl": float, "va_minw": float,
          "va_maxwick": float, "va_tgt_p": float, "va_slk": float,
          "h_mode": str, "h_rsi_n": int, "h_ob": float, "h_os": float, "h_lo": float, "h_hi": float,
          "h_corr": float, "h_corr_rsi": float, "h_max_loss": float, "h_max_bars": int, "h_wait_bars": int,
          "h_adx_max": float, "h_trend_block": int, "h_atr_min": float, "h_atr_max": float, "h_hours_off": str,
          "h_tf": str,
          "hp_ptf": str, "hp_rsi_tf": str, "hp_rsi_n": int, "hp_ob": float, "hp_os": float, "hp_bk_vol": float,
          "hp_bk_hold": int, "hp_max_loss": float, "hp_max_bars": int, "hp_min_w": float, "hp_hours_off": str,
          "hp_max_w": float, "hp_cool": int, "hp_max_day": int, "hp_adx_min": float, "hp_renew": int, "hp_sat_exit": int,
          "va_tr_mode": str, "va_tr_val": float, "va_tr_start": float,
          "tr_mode": str, "tr_val": float, "tr_start": float,
          "va_tp1": float, "va_tp2": float, "va_tp3": float, "va_tp4": float, "va_tp5": float,
          # الخطة الجديدة (الجوج صفقات من الـ POC)
          "pr_ptf": str, "pr_gap": float, "pr_vol": float, "pr_conf": str, "pr_rend": str,
          "pr_trail": float, "pr_lvl": str, "pr_btps": str, "pr_rtps": str, "pr_hold": int, "pr_lot": float, "pr_cost": float}
PLANS = ("f", "pr", "both")   # f = خطة 1 بوحدها · pr = الخطة الجديدة بوحدها · both = بجوج
if CFG.get("plan") not in PLANS:
    CFG["plan"] = "f"
PLAN_NAME = {"F": "خطة 1 F-Style", "VA": "خطة 2 VAH/VAL"}


def plan_on(k):
    """k = "f" (خطة 1) ولا "pr" (الخطة الجديدة): واش مختارة فـ «الخطة»؟ خطة 2 القديمة ديما طافية."""
    p = CFG.get("plan", "f")
    if k == "f":
        return p in ("f", "both")
    if k == "pr":
        return p in ("pr", "both")
    return False


def market_regime(a):
    """حالة السوق للوضع التلقائي: من كفاءة الحركة (rg_n / rg_min)، ولا من «حركة السوق» إلا كانت يدوية."""
    m = str(CFG.get("mkt", "auto")).lower()
    if m == "side":
        return "range"
    if m in ("up", "down"):
        return m
    return a.get("regime") or "range"


def plan_allowed(k, regime):
    """واش الخطة k تقدر تحل صفقة دابا؟ فالوضع التلقائي: عرضي -> خطة 2 فقط، ترند -> خطة 1 فقط."""
    if not plan_on(k):
        return False
    if CFG.get("plan") != "auto":
        return True
    return (regime == "range") == (k == "va")

LOCK = threading.Lock()
STATE = {"status": "starting", "error": "", "price": None, "rsi": None, "vol": None, "macd": None,
         "candles": [], "ema": [], "rsi_series": [], "updated": 0, "candle_total": 0}
_trade = None      # صفقة خطة 1 (F-Style)
_vtrade = None     # صفقة خطة 2 (رفض VAH/VAL)
_pair = {"st": None, "cid": 0, "no": 0, "last": 0}   # الخطة الجديدة: حالة الدورة + آخر شمعة 1m تشافت
_closed = deque(maxlen=500)
_no = 0

# حفظ سجل الصفقات في ملف حتى لا يضيع عند إعادة التشغيل/النشر
# (في Railway: أضف Volume مثلاً على /data واضبط TRADES_FILE=/data/trades.json)
TRADES_FILE = os.getenv("TRADES_FILE", "trades.json")


def _save_trades():
    try:
        tmp = TRADES_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"no": _no, "closed": list(_closed), "trade": _trade, "vtrade": _vtrade,
                       "pair": _pair}, f)
        os.replace(tmp, TRADES_FILE)
    except Exception:
        pass


try:
    with open(TRADES_FILE, encoding="utf-8") as f:
        _d = json.load(f)
    _closed.extend(_d.get("closed", []))
    _no = int(_d.get("no", 0))
    _trade = _d.get("trade") or None
    _vtrade = _d.get("vtrade") or None
    if isinstance(_d.get("pair"), dict):
        _pair.update(_d["pair"])
except Exception:
    pass
_last_t = None
_paused = False
# آخر إشارة جاهزة للـ EA (المسافات بوحدة السعر، والـ EA يحسب المستويات من سعر التنفيذ الفعلي)
_signal = {"id": 0, "side": "", "sl": 0.0, "tp": 0.0, "t": 0.0}
# إشارة خطة 2 للـ EA: مسافة الـ SL ومسافات الأهداف (1 ولا 3) من سعر التنفيذ
_vsignal = {"id": 0, "side": "", "sl": 0.0, "tps": [], "t": 0.0}
_vlast_t = None    # آخر شمعة 1m مسدودة تشافت فخطة 2

# ذاكرة مؤقتة قصيرة لطلبات المنصة: طلب واحد كل CACHE_SEC ثانية
CACHE_SEC = float(os.getenv("CACHE_SEC", "3"))
_cache = {"key": None, "t": 0.0, "cs": [], "err": "", "err_t": 0.0}
_cache_lock = threading.Lock()


def fetch_candles(limit=200):
    tf = _norm_tf(CFG["tf"])
    key = (CFG["exchange"], CFG["symbol"], tf)
    now = time.time()
    with _cache_lock:
        fresh = _cache["key"] == key and now - _cache["t"] < CACHE_SEC
        if not fresh:
            if _cache["key"] == key and _cache["err"] and now - _cache["err_t"] < 5:   # لا نكرر الطلب الفاشل بسرعة
                raise RuntimeError(_cache["err"])
            try:
                cs = fetch_recent(CFG["symbol"], tf, 200, CFG["exchange"])
            except Exception as e:
                _cache.update(key=key, err=str(e), err_t=now)
                raise
            _cache.update(key=key, t=now, cs=cs, err="")
        return list(_cache["cs"][-limit:])


def fetch_price():
    """آخر سعر = إغلاق الشمعة الجارية من الكاش (بدون طلب إضافي)."""
    return fetch_candles(1)[-1]["c"]


TG_STATUS = {"ok": None, "t": 0, "err": ""}    # آخر محاولة إرسال لتلجرام (لعلامة الاتصال)


def _send(text, token, chat):
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          json={"chat_id": chat, "text": text}, timeout=10)
        j = r.json()
        if not j.get("ok"):
            raise RuntimeError(j.get("description", "خطأ من تلجرام"))
    except Exception as e:
        TG_STATUS.update(ok=False, t=int(time.time()), err=str(e)[:120])
        raise
    TG_STATUS.update(ok=True, t=int(time.time()), err="")


def notify(text):
    """إرسال إشعار تلجرام في خيط منفصل حتى لا يعطّل حلقة البوت."""
    if not int(CFG.get("tg_on", 1)):
        return
    tok, chat = TG["token"], TG["chat"]
    if not tok or not chat:
        return

    def run():
        try:
            _send(text, tok, chat)
        except Exception:
            pass
    threading.Thread(target=run, daemon=True).start()


def test_telegram(token="", chat=""):
    token, chat = token or TG["token"], chat or TG["chat"]
    if not token or not chat:
        raise ValueError("أدخل Bot Token و Chat ID أولاً")
    try:
        _send("✅ اختبار GOLD.Trading.Studio: الإشعارات تعمل", token, chat)
    except (requests.RequestException, ValueError):
        raise RuntimeError("تعذّر الاتصال بتلجرام، تحقق من التوكن")


def f_filter_block(sig, cs):
    """فلاتر خطة 1 الجداد (نفس الباكتيست): منطقة EMA، حالة السوق، الساعات، خسارة النهار، الخسارات المتتابعة."""
    try:
        d = 1 if sig == "BUY" else -1
        why = report_f.entry_block(CFG, d, report_f.entry_feats(cs[-122:-1]))
        if why:
            return why
        ttf = str(CFG.get("f_ttf") or "0")
        if ttf != "0" and int(ttf) > feed.tf_minutes(CFG["tf"]):
            try:
                hcs, _ = feed.series(CFG["symbol"], ttf, va.TREND_WARM + 60)
            except feed.Pending:
                return "كنتسناو شموع %sm من MT5" % ttf
            tr = va.trend_now(hcs, str(CFG.get("f_tmeth") or "combo"), int(ttf), time.time() * 1000)
            STATE["f_trend"] = tr
            why = report_f.htf_block(CFG, d, tr)
            if why:
                return why
        gate = report_f.RiskGate.of(CFG)
        for t in sorted((x for x in _closed if x.get("plan", "F") == "F"), key=lambda x: x.get("t", 0)):
            gate.close(int(t.get("t", 0)) * 1000, float(t["pts"]))
        return gate.block(int(time.time() * 1000))
    except Exception:
        return ""


def news_why(key):
    """إلا كانت الخطة (key = f_news / va_news) متوقفة قرب الأخبار ودابا وقت خبر: كيرجع السبب."""
    if not int(CFG.get(key, 0)):
        return ""
    name = feed.news_block(int(time.time() * 1000), float(CFG.get("news_before", 30)),
                           float(CFG.get("news_after", 30)), int(CFG.get("news_imp", 3)))
    return "خبر: %s" % name if name else ""


def spread_now():
    """السبريد دابا (ask − bid) من الـ EA، ولا None إلا ما كانش متصل."""
    m = feed.mt5_info()
    if not m.get("connected") or not m.get("bid") or not m.get("ask"):
        return None
    return round(float(m["ask"]) - float(m["bid"]), 3)


def spread_block(plan):
    """كيرجع السبب إلا كان السبريد كبير على الحد ديال الخطة، ولا "" إلا كان مزيان (ولا الحد طافي)."""
    lim = float(CFG.get("f_spr" if plan == "f" else "va_spr", 0) or 0)
    if lim <= 0:
        return ""
    sp = spread_now()
    if sp is None:
        return ""            # بلا MT5 ما نعرفوش السبريد: الـ EA غادي يتحقق منو حتى هو
    return "السبريد %.2f كبر من %.2f" % (sp, lim) if sp > lim + 1e-9 else ""


def n_tp():
    """عدد الأهداف الفعّالة (بين 1 و NTP)."""
    try:
        return max(1, min(NTP, int(CFG.get("n_tp", 6))))
    except (TypeError, ValueError):
        return 6


def open_trade(side, price):
    global _trade, _no
    _no += 1
    s = 1 if side == "BUY" else -1
    keys = TP_KEYS[:n_tp()]
    _trade = {"no": _no, "side": side, "s": s, "entry": price, "sl": price - s * CFG["sl"],
              "tps": [price + s * CFG[k] for k in keys], "hit": [0] * len(keys),
              "slv": CFG["sl"], "pv": [CFG[k] for k in keys], "stage": 0, "be": 0,
              "tr": {"mode": CFG.get("tr_mode", "tp"), "val": float(CFG.get("tr_val") or 0),
                     "start": float(CFG.get("tr_start") or 0) or float(CFG[keys[0]])},
              "t_open": int(time.time() * 1000)}
    if int(CFG.get("mt5_on", 0)):
        k = "tp%d" % (n_tp() if int(CFG.get("mt5_trail", 1)) else min(int(CFG.get("mt5_tp", 2)), n_tp()))
        _signal.update(id=int(time.time()), side=side, sl=float(CFG["sl"]),
                       tp=float(CFG[k]), t=time.time())
    _save_trades()
    notify(f"🔔 [خطة 1 F-Style] صفقة جديدة #{_no}\n{'🟢 شراء' if side == 'BUY' else '🔴 بيع'} {CFG['symbol']}\n"
           f"الدخول: {price:.2f}\nSL: {_trade['sl']:.2f}\n" +
           "\n".join(f"TP{i + 1}: {x:.2f}" for i, x in enumerate(_trade["tps"])))


def close_trade(outcome, note, pts):
    global _trade
    _closed.append({"no": _trade["no"], "plan": "F", "side": _trade["side"], "entry": _trade["entry"],
                    "hit": list(_trade["hit"]), "outcome": outcome, "note": note, "pts": pts,
                    "exit": round(_trade["entry"] + _trade["s"] * pts, 2),
                    "lot": float(CFG.get("mt5_lot", 0.01)), "t0": int(_trade.get("t_open", 0) / 1000),
                    "t": int(time.time())})
    notify(f"{'✅' if pts > 0 else ('⚪' if pts == 0 else '❌')} [خطة 1] أُغلقت الصفقة #{_trade['no']} {_trade['side']}: {note} ({pts:+g} نقطة)")
    _trade = None
    _save_trades()


def manage(p, cs1=None):
    """إدارة صفقة خطة 1 بنفس منطق الباكتيست والـ EA، على أعلى/أدنى ديال شموع 1m من وقت الدخول
    (باش ما تفلتش لمسة سريعة للهدف ولا للوقف بين جوج قراءات ديال السعر):
    الوقف ينتقل إلى TPk بعد تجاوز السعر TPk + TRAIL_BUF، والإغلاق عند رجوع السعر للوقف.
    كل مرة كنعاودو الحساب من الحالة الأولى ديال الصفقة، داكشي علاش ما كاينش حساب مكرر."""
    t = _trade
    if not t:
        return
    s, e, pv, tps = t["s"], t["entry"], t["pv"], t["tps"]
    n = len(tps)
    t0 = (int(t.get("t_open", 0)) // 60000) * 60000
    bars = [(c["h"], c["l"]) for c in (cs1 or []) if t0 and c["t"] >= t0]   # صفقة قديمة بلا t_open: غير السعر
    bars.append((p, p))                                   # آخر سعر
    sl, hit, st, be, best = e - s * t["slv"], [0] * n, 0, 0, e
    be_on = int(CFG.get("be_on", 1))
    trc = t.get("tr") or {"mode": "tp"}
    outcome = None
    for hi, lo in bars:
        adv, fav = (hi, lo) if s == -1 else (lo, hi)
        if s * (adv - sl) <= 0:                           # 1) الوقف أولاً (كما في الباكتيست)
            got = round(s * (sl - e), 2)
            outcome = ("TRAIL", ("TP%d Hit, then SL (%+g)" % (st, got)) if st else "SL متحرك (%+g)" % got, got) if got > 0 else \
                      (("BE", "TP1 Hit, then Breakeven", 0) if got == 0 else ("SL", "SL Hit (Loss)", got))
            break
        best = min(best, fav) if s == -1 else max(best, fav)
        for i, tp in enumerate(tps):                      # 2) الأهداف المحققة
            if not hit[i] and s * (fav - tp) >= 0:
                hit[i] = 1
        if hit[n - 1]:
            outcome = ("TP%d" % n, "TP%d Hit (Full Win)" % n, pv[n - 1])
            break
        k0 = st                                           # 3) تحريك الوقف إلى TPk عند تجاوز TPk + TRAIL_BUF
        for k in range(1, n):
            if st < k and s * (fav - (e + s * (pv[k - 1] + TRAIL_BUF))) >= 0:
                st = k
        if st != k0:
            sl = va.better_sl(sl, e + s * pv[st - 1], s)
        elif st == 0 and hit[0] and not be and be_on:     # 4) لمس TP1: الوقف لنقطة الدخول
            be, sl = 1, va.better_sl(sl, e, s)
        sl = va.better_sl(sl, va.trail_level(trc.get("mode", "tp"), trc.get("val", 0),     # 5) SL لي كيتبع السعر
                                             trc.get("start", 0), e, s, best), s)
    for i in range(n - 1):                                # إشعار الأهداف الجديدة (آخر هدف يغطيه إشعار الإغلاق)
        if hit[i] and not t["hit"][i] and int(CFG.get("tg_tp", 1)):
            notify(f"🎯 #{t['no']} {CFG['symbol']}: تحقق TP{i + 1} @ {tps[i]:.2f} (+{pv[i]:g} نقطة)")
    if be and not t.get("be") and not outcome:
        notify(f"🛡️ #{t['no']} {CFG['symbol']}: الوقف انتقل لنقطة الدخول {e:.2f}")
    changed = hit != t["hit"] or st != t.get("stage", 0) or be != t.get("be", 0) or abs(sl - t["sl"]) > 1e-9
    t.update(hit=hit, stage=st, be=be, sl=sl)
    if outcome:
        return close_trade(*outcome)
    if changed:
        _save_trades()


# ---------------------------------------------------------------------
# خطة 2: رفض VAH / VAL (بروفايل 2/3/5m على آخر 100 شمعة، تداول 1m)
#   - SL = الذيل ± va_sl
#   - الأهداف يدوية (va_tp1..va_tp5)، صفقة وحدة كتسد فـ «هدف الإغلاق» (va_close: 1..5 ولا حسب القوة)
#   - SL متحرك: تجاوز TPk + va_gap (قبل هدف الإغلاق) -> SL فـ TPk
# ---------------------------------------------------------------------
VA_BARS = 700      # شموع 1m لازمة: 100 × فريم البروفايل (حتى 5m = 500) + المؤشرات


def open_vtrade(sig, price):
    global _vtrade, _no
    s = 1 if sig["side"] == "long" else -1
    side = "BUY" if s == 1 else "SELL"
    sl_dist = s * (sig["entry"] - sig["sl"])           # المسافة من إغلاق شمعة الرفض للـ SL
    pv = [round(s * (tp - sig["entry"]), 4) for tp in sig["tps"]]
    if s * (price - sig["sl"]) <= 0:                     # السعر فات الـ SL قبل الدخول
        return
    _no += 1
    _vtrade = {"no": _no, "plan": "VA", "side": side, "s": s, "entry": price,
               "sl": price - s * sl_dist, "slv": round(sl_dist, 2),
               "tps": [price + s * x for x in pv], "pv": pv, "hit": [0] * len(pv),
               "part": 1.0 / len(pv), "pnl": 0.0, "stage": 0,
               "sl0": price - s * sl_dist, "t_open": int(time.time() * 1000),
               "gap": float(CFG.get("va_gap", va.GAP_DEFAULT)),
               "tr": {"mode": CFG.get("va_tr_mode", "tp"), "val": float(CFG.get("va_tr_val") or 0),
                      "start": float(CFG.get("va_tr_start") or 0) or pv[0]},
               "level": sig["level"], "strength": sig["strength"]}
    if int(CFG.get("mt5_on", 0)):
        _vsignal.update(id=int(time.time()), side=side, sl=float(sl_dist),
                        tps=[float(x) for x in pv], t=time.time())
    _save_trades()
    notify(f"🔔 [خطة 2 VAH/VAL] صفقة جديدة #{_no}\n{'🟢 شراء' if s == 1 else '🔴 بيع'} {CFG['symbol']} "
           f"(رفض {sig['level']} · قوة {sig['strength']}%)\nالدخول: {price:.2f}\nSL: {_vtrade['sl']:.2f}\n" +
           "\n".join(f"TP{i + 1}: {x:.2f}" for i, x in enumerate(_vtrade["tps"])))


def close_vtrade(outcome, note):
    global _vtrade
    t = _vtrade
    pts = round(t["pnl"], 2)
    _closed.append({"no": t["no"], "plan": "VA", "side": t["side"], "entry": t["entry"],
                    "hit": list(t["hit"]), "outcome": outcome, "note": note, "pts": pts,
                    "level": t.get("level"), "lot": float(CFG.get("va_lot", 0.01)),
                    "exit": round(t["entry"] + t["s"] * pts, 2),
                    "t0": int(t.get("t_open", 0) / 1000), "t": int(time.time())})
    notify(f"{'✅' if pts > 0 else ('⚪' if pts == 0 else '❌')} [خطة 2] أُغلقت الصفقة #{t['no']} {t['side']}: {note} ({pts:+g} نقطة)")
    _vtrade = None
    _save_trades()


def manage_va(p, cs1=None):
    """إدارة صفقة خطة 2 بنفس منطق الباكتيست، على أعلى/أدنى ديال شموع 1m من وقت الدخول.
    صفقة وحدة كتسد فآخر هدف (هدف الإغلاق)، و SL كيطلع لـ TPk ملي يتجاوز السعر TPk + الفارق.
    كل مرة كنعاودو الحساب من الحالة الأولى ديال الصفقة، داكشي علاش ما كاينش حساب مكرر."""
    t = _vtrade
    if not t:
        return
    s, e, tps = t["s"], t["entry"], t["tps"]
    gap = float(t.get("gap", CFG.get("va_gap", va.GAP_DEFAULT)))
    t0 = (int(t.get("t_open", 0)) // 60000) * 60000
    bars = [(c["h"], c["l"]) for c in (cs1 or []) if t0 and c["t"] >= t0]   # صفقة قديمة بلا t_open: غير السعر
    bars.append((p, p))                                   # آخر سعر
    sl, hits, pnl, locked, best = t.get("sl0", t["sl"]), 0, 0.0, 0, e
    trc = t.get("tr") or {"mode": "tp"}
    outcome = None
    for hi, lo in bars:
        adv, fav = (hi, lo) if s == -1 else (lo, hi)
        if s * (adv - sl) <= 0:                           # 1) الـ SL أولا
            pnl = s * (sl - e)
            outcome = ("TRAIL", "SL متحرك: تسدّات بـ %+.2f" % pnl) if (locked or pnl > 0) else \
                      ("SL", "SL Hit (Loss)")
            break
        best = min(best, fav) if s == -1 else max(best, fav)
        hits = max(hits, sum(1 for tp in tps if s * (fav - tp) >= 0))   # 2) الأهداف
        if hits >= len(tps):                              #    هدف الإغلاق
            pnl = s * (tps[-1] - e)
            outcome = ("TP%d" % len(tps), "TP%d Hit (Full Win)" % len(tps))
            break
        for k in range(len(tps) - 1):                     # 3) SL متحرك: تجاوز TPk + الفارق
            if k + 1 > locked and s * (fav - (tps[k] + s * gap)) >= 0:
                locked, sl = k + 1, va.better_sl(sl, tps[k], s)
        sl = va.better_sl(sl, va.trail_level(trc.get("mode", "tp"), trc.get("val", 0),     # 4) SL لي كيتبع السعر
                                             trc.get("start", 0), e, s, best), s)
    hit = [1 if i < hits else 0 for i in range(len(tps))]
    for i in range(len(tps) - 1):                         # إشعار الأهداف الجديدة
        if hit[i] and not t["hit"][i] and int(CFG.get("tg_tp", 1)):
            notify(f"🎯 [خطة 2] #{t['no']}: تحقق TP{i + 1} @ {tps[i]:.2f}")
    if locked > t.get("stage", 0) and not outcome:
        notify(f"🔒 [خطة 2] #{t['no']}: الـ SL طلع لـ TP{locked} ({tps[locked - 1]:.2f})")
    changed = (hit != t["hit"]) or locked != t.get("stage", 0) or abs(sl - t["sl"]) > 1e-9
    t.update(hit=hit, pnl=pnl, stage=locked, sl=sl)
    if outcome:
        return close_vtrade(*outcome)
    if changed:
        _save_trades()


def va_signal(cs1=None):
    """كيشوف آخر شمعة 1m مسدودة. كيرجع (إشارة ولا None, حالة)."""
    global _vlast_t
    cs, ok = feed.series(CFG["symbol"], "1", 1500 if CFG.get("va_vwap") else VA_BARS)   # VWAP = النهار كامل
    now_ms = time.time() * 1000
    closed = [c for c in cs if c["t"] + 60000 <= now_ms]
    ptf = str(CFG.get("va_ptf", "5"))
    need = va.PROFILE_CANDLES * int(ptf) + 100
    if not ok or len(closed) < need:
        return None, "جاري تحميل شموع 1m (%d/%d)" % (len(closed), need)
    last = closed[-1]
    if last["t"] == _vlast_t:
        return None, "running"
    _vlast_t = last["t"]
    if now_ms - (last["t"] + 60000) > 90000:          # شموع قديمة: ما كندخلوش
        return None, "شموع 1m متأخرة"
    import pandas as pd
    df = pd.DataFrame(closed).rename(columns={"t": "time", "o": "open", "h": "high",
                                              "l": "low", "c": "close", "v": "volume"})
    df["time"] = pd.to_datetime(df["time"].astype("int64"), unit="ms")
    df = df.set_index("time")[["open", "high", "low", "close", "volume"]].astype(float)
    sig = va.latest_signal(df, float(CFG.get("va_sl", va.SL_BUFFER)), ptf, va_tps(),
                           CFG.get("va_close", "auto"), float(CFG.get("va_maxsl", 0) or 0),
                           float(CFG.get("va_minstr", 0) or 0), float(CFG.get("va_minvol", 0) or 0),
                           float(CFG.get("va_minsl", 0) or 0), float(CFG.get("va_minw", 0) or 0),
                           float(CFG.get("va_maxwick", 0) or 0),
                           va.ex_opts({"max_body": CFG.get("va_maxbody"), "hours_off": CFG.get("va_hours_off"),
                                       "vwap": CFG.get("va_vwap")}))
    p, slk = float(CFG.get("va_tgt_p", 0) or 0), float(CFG.get("va_slk", 0) or 0)
    if sig and (p > 0 or slk > 0):
        tv = va_stat_now() if p > 0 else 0.0
        sig = va.apply_rel(sig, va.clean_tps(va_tps()), CFG.get("va_close", "auto"), tv, slk)
    return sig, "running"


_VSTAT = {"t": 0, "key": None, "v": 0.0, "n": 0}
VSTAT_BARS = 6000          # شموع 1m لحساب الإحصاء (~4 أيام)


def va_stat_now():
    """الهدف 1 من الإحصاء ديال آخر 50 إشارة (كيتعاود الحساب كل 15 دقيقة)."""
    key = (CFG["symbol"], str(CFG.get("va_ptf", "5")), float(CFG.get("va_sl", va.SL_BUFFER)),
           float(CFG.get("va_tgt_p", 0) or 0))
    if key == _VSTAT["key"] and time.time() - _VSTAT["t"] < 900:
        return _VSTAT["v"]
    try:
        import pandas as pd
        cs, _ = feed.series(CFG["symbol"], "1", VSTAT_BARS)
        now_ms = time.time() * 1000
        cs = [c for c in cs if c["t"] + 60000 <= now_ms]
        df = pd.DataFrame(cs).rename(columns={"t": "time", "o": "open", "h": "high",
                                              "l": "low", "c": "close", "v": "volume"})
        df["time"] = pd.to_datetime(df["time"].astype("int64"), unit="ms")
        df = df.set_index("time")[["open", "high", "low", "close", "volume"]].astype(float)
        v, n = va.live_stat(df, key[1], key[2], key[3])
        _VSTAT.update(t=time.time(), key=key, v=v, n=n)
        STATE["va_stat"] = {"v": v, "n": n, "p": key[3]}
    except Exception:
        _VSTAT.update(t=time.time(), key=key)
    return _VSTAT["v"]


def va_trend_now():
    """الاتجاه دابا على فريم فلتر الاتجاه: +1 صاعد / -1 هابط / 0 بلا اتجاه (ولا الفلتر مطفي)."""
    m = str(CFG.get("va_trend", "combo"))
    if m == "off":                        # الاتجاه إجباري
        m = "combo"
    tfm = int(CFG.get("va_ttf", "5"))
    cs, _ = feed.series(CFG["symbol"], str(tfm), va.TREND_WARM + 60)
    return va.trend_now(cs, m, tfm, time.time() * 1000)


def _va_levels():
    """POC/VAH/VAL ديال خطة 2 للعرض (آخر 100 شمعة على فريم البروفايل)."""
    try:
        ptf = int(CFG.get("va_ptf", "5"))
        cs, _ = feed.series(CFG["symbol"], str(ptf), va.PROFILE_CANDLES + 1)
        cs = [c for c in cs if c["t"] + ptf * 60000 <= time.time() * 1000][-va.PROFILE_CANDLES:]
        if len(cs) < 20:
            return None
        poc, vah, val = va.volume_profile([c["h"] for c in cs], [c["l"] for c in cs], [c["v"] for c in cs])
        return {"poc": round(float(poc), 2), "vah": round(float(vah), 2), "val": round(float(val), 2), "tf": ptf}
    except Exception:
        return None


# ---------------------------------------------------------------------
# Volume Profile ثابت على فريم 15 دقيقة (POC / VAH / VAL) مهما كان فريم البوت
# ---------------------------------------------------------------------
PROF_N = 192
_vp15 = {"t": 0.0, "key": None, "v": None}


def profile15(cs_now):
    """POC/VAH/VAL على الفريم المختار يدوياً (vp_tf، الافتراضي 15 دقيقة) وليس تلقائياً.
    إن لم تتوفر الشموع بعد يُطلب تحميلها من MT5 ويبقى آخر بروفايل معروضاً."""
    now = time.time()
    tf = str(CFG.get("vp_tf", "15"))
    key = (CFG["symbol"], tf)
    if _vp15["key"] == key and now - _vp15["t"] < (20 if _vp15["v"] else 3):
        return _vp15["v"]
    old = _vp15["v"] if _vp15["key"] == key else None
    v = old
    try:
        c, ok = feed.series(CFG["symbol"], tf, PROF_N)
        if len(c) >= 20:
            v = volume_profile(c)
            if v:
                v["src"] = "%sm" % tf
                v["tf"] = tf
                v["full"] = bool(ok)
    except Exception:
        pass
    _vp15.update(key=key, t=now, v=v)
    return v


_ALERT = {"key": None, "armed": {"vah": True, "val": True}}


def level_alerts(price, vp):
    """تنبيه تيليغرام كل مرة يقرب الثمن al_dist نقط من VAH ولا VAL ديال البروفايل لي مختار فالرسم.
    من بعد التنبيه، ما كيعاودش حتى يبعد الثمن al_dist + al_rearm نقط على المستوى (= محاولة جديدة)."""
    if not int(CFG.get("al_on", 1)) or not vp or price is None:
        return
    tf = str(CFG.get("vp_tf", "15"))
    key = (CFG["symbol"], tf)
    if _ALERT["key"] != key:                       # تبدل البروفايل ولا الرمز: كنبداو من جديد
        _ALERT.update(key=key, armed={"vah": True, "val": True})
    near = float(CFG.get("al_dist", 2) or 2)
    far = near + float(CFG.get("al_rearm", 3) or 0)
    for k, name in (("vah", "VAH"), ("val", "VAL")):
        lv = vp.get(k)
        if lv is None:
            continue
        d = abs(price - float(lv))
        if _ALERT["armed"][k] and d <= near:
            _ALERT["armed"][k] = False
            where = "تحت" if price < lv else "فوق"
            lab = "%sm" % tf if int(tf) < 60 else "%dh" % (int(tf) // 60)
            msg = ("🔔 الثمن قريب من %s · بروفايل %s\n%s %s %s بـ %.2f نقطة\n%s: %.2f · الثمن: %.2f\n"
                   "POC: %.2f · VAH: %.2f · VAL: %.2f" % (
                       name, lab, CFG["symbol"], where, name, d, name, lv, price,
                       vp.get("poc", 0), vp.get("vah", 0), vp.get("val", 0)))
            notify(msg)
            STATE.setdefault("alerts", [])
            STATE["alerts"] = ([{"t": int(time.time()), "lvl": name, "tf": tf, "p": round(price, 2),
                                 "v": round(float(lv), 2)}] + STATE["alerts"])[:10]
        elif not _ALERT["armed"][k] and d >= far:
            _ALERT["armed"][k] = True


# ---------------------------------------------------------------------
# الخطة الجديدة: جوج صفقات (شراء + بيع) من الـ POC · نفس الكود ديال الباكتيست (pair_study.step)
#   البوت كيحسب كلشي على شموع 1m مسدودة، والـ EA كينفذ الحالة المطلوبة:
#   pr_b / pr_s = واش خاص الشراء / البيع يكون مفتوح · pr_slb / pr_sls = الـ SL (ثمن) · pr_tpb / pr_tps = الهدف
# ---------------------------------------------------------------------
PR_DEF = {"pr_ptf": "5", "pr_gap": 20.0, "pr_vol": 0.0, "pr_conf": "full", "pr_rend": "run",
          "pr_trail": 2.0, "pr_lvl": "frozen", "pr_btps": "3,5,10", "pr_rtps": "2,4", "pr_hold": 1440, "pr_lot": 0.01, "pr_cost": 0.2}


def prc(k):
    v = CFG.get(k)
    return PR_DEF[k] if v is None or v == "" else v


def _nums(txt):
    out = []
    for x in str(txt or "").replace(" ", "").split(","):
        try:
            if float(x) > 0:
                out.append(float(x))
        except ValueError:
            pass
    return sorted(out)


def pr_params():
    return {"gap": float(prc("pr_gap")), "vol": float(prc("pr_vol")), "hold": int(prc("pr_hold")),
            "btps": _nums(prc("pr_btps")) or [3.0, 5.0, 10.0], "rtps": _nums(prc("pr_rtps")),
            "confirm": "close" if prc("pr_conf") == "close" else "full",
            "rej_end": "poc" if prc("pr_rend") == "poc" else "run", "trail": float(prc("pr_trail")),
            "lvl": "live" if prc("pr_lvl") == "live" else "frozen"}


def _pr_desc(st):
    if not st:
        return "كنتسناو لمسة الـ POC"
    if st["ph"] == "pair":
        return "الجوج مفتوحين (شراء + بيع) · VAH %.2f · POC %.2f · VAL %.2f" % tuple(st["lv"])
    if st["ph"] == "pend":
        return "اختراق %s: كنتسناو الإغلاق الصريح" % ("VAH" if st["ps"] == 1 else "VAL")
    return "بقات %s (%s) · SL %.2f · هدف %d/%d" % ("الشراء" if st["d"] == 1 else "البيع",
                                                   "اختراق" if st["case"] == "brk" else "رفض",
                                                   st["sl"], st["k"], len(st["tps"]))


def pair_step():
    """كتخدم فكل دورة ديال البوت: كتدوز شموع 1m الجداد (المسدودين) على pair_study.step."""
    st = _pair.get("st")
    on = plan_on("pr")
    if not on and not st:
        STATE["pr_status"] = "طافية"
        return
    ptf = str(prc("pr_ptf"))
    need = ps.va.PROFILE_CANDLES * int(ptf) + 60
    cs, ok = feed.series(CFG["symbol"], "1", need + 30)
    now = time.time() * 1000
    closed = [c for c in cs if c["t"] + 60000 <= now]
    if len(closed) < need:
        STATE["pr_status"] = "جاري تحميل شموع 1m (%d/%d)" % (len(closed), need)
        return
    if closed[-1]["t"] <= int(_pair.get("last") or 0):
        STATE["pr_status"] = _pr_desc(st)
        return
    d = ps.va.prepare(ps.va._ohlcv(closed), ptf)
    rows = list(d.itertuples())
    last = int(_pair.get("last") or 0)
    new = [r for r in rows if int(r.Index.value // 1000000) > last]
    if st is None:
        new = new[-1:]                         # ما كنحلوش دورة على شمعة قديمة
    fresh = now - (closed[-1]["t"] + 60000) < 150000
    p = pr_params()
    sp = spread_now()
    cost = float(prc("pr_cost")) if sp is None else max(float(prc("pr_cost")), sp)
    lot = float(prc("pr_lot"))
    for r in new:
        before = st["ph"] if st else None
        if st is None and (r is not new[-1] or not on or not fresh or int(CFG.get("halt", 0))):
            continue
        st, tr = ps.step(st, r, p, cost)
        if st and before is None:
            _pair["no"] = int(_pair.get("no") or 0) + 1
            _pair["cid"] = int(time.time())
            st["no"], st["t_open"] = _pair["no"], int(time.time())
            notify("🔔 [الخطة الجديدة] دورة #%d\nتحلّو جوج: 🟢 شراء + 🔴 بيع %s @ %.2f\nVAH %.2f · POC %.2f · VAL %.2f\n"
                   "بروفايل %sm · SL %g · لوت %g" % (st["no"], CFG["symbol"], st["e"], st["lv"][0], st["lv"][1],
                                                      st["lv"][2], ptf, p["gap"], lot))
        elif st and before in ("pair", "pend") and st["ph"] == "pend" and before == "pair":
            notify("⏳ [الخطة الجديدة] #%d: تسدات شمعة برا %s، كنتسناو الإغلاق الصريح" % (
                st["no"], "VAH" if st["ps"] == 1 else "VAL"))
        elif st and before in ("pair", "pend") and st["ph"] == "one":
            notify("✂️ [الخطة الجديدة] #%d: %s → تسدّ %s @ %.2f\nبقا %s · SL %.2f\nالأهداف: %s" % (
                st["no"], "اختراق" if st["case"] == "brk" else "رفض", "البيع" if st["d"] == 1 else "الشراء",
                st["c1"], "الشراء" if st["d"] == 1 else "البيع", st["sl"],
                " · ".join("%.2f" % x for x in st["tps"])))
        if tr:
            no = _pair.get("st", {}).get("no") if _pair.get("st") else _pair.get("no")
            ent = _pair["st"] or {}
            rec = {"no": no or _pair.get("no"), "plan": "PR", "side": "BUY" if tr["d"] == 1 else "SELL",
                   "entry": tr["c1"], "exit": tr["px"], "hit": [], "outcome": tr["res"].upper(),
                   "note": "%s · %s · هدف %d" % ("اختراق" if tr["case"] == "brk" else "رفض",
                                                {"sl": "SL", "trail": "SL متحرك", "tp": "هدف", "time": "الوقت"}[tr["res"]],
                                                tr["k"]),
                   "pts": tr["pts"], "lot": lot, "t0": int(ent.get("t_open") or tr["ts"] // 1000), "t": int(time.time())}
            _closed.append(rec)
            notify("%s [الخطة الجديدة] #%s تسدّات الدورة: %s (%+g نقطة)" % (
                "✅" if tr["pts"] > 0 else "❌", rec["no"], rec["note"], tr["pts"]))
        _pair["st"] = st
    _pair["last"] = int(rows[-1].Index.value // 1000000)
    STATE["pr_last"] = int(closed[-1]["t"] // 1000)
    _save_trades()
    STATE["pr_status"] = _pr_desc(st)


# ---------------------------------------------------------------------
# حالة الخطة الجديدة بوضوح: خدامة ولا واقفة، علاش، ومن إمتى (+ تيليغرام ملي كتبدل)
#   lvl: ok = خدامة · warn = خدامة بنقص · off = طافية · bad = واقفة/مشكل
# ---------------------------------------------------------------------
_PH = {"code": None, "since": 0, "pend": None, "pend_t": 0, "log": deque(maxlen=10)}


def _ph_now():
    now = time.time()
    st = _pair.get("st")
    sel = plan_on("pr")
    real = int(CFG.get("mt5_on", 0))
    halt = int(CFG.get("halt", 0))
    m = feed.mt5_info()
    beat = int(STATE.get("updated") or 0)
    pst = str(STATE.get("pr_status") or "")
    cyc = " · الدورة المفتوحة كتكمل وكتتسيّر عادي" if st else ""
    if _paused:
        return "bad", "paused", "البوت موقوف (زر الإيقاف)" + (" · ⚠ الدورة المفتوحة ما كتتسيّرش!" if st else "")
    if STATE.get("status") == "error" or (beat and now - beat > 90):
        why = STATE.get("error") or "ما كيتحدّثش من %d ث" % (now - beat)
        return "bad", "error", "البوت فيه مشكل: %s" % why + (" · ⚠ الدورة المفتوحة ما كتتسيّرش!" if st else "")
    if not sel:
        return ("warn", "off_cycle", "طافية فالإعدادات (مختارة «خطة 1»)" + cyc) if st else \
               ("off", "off", "طافية: فالإعدادات «شكون لي كيخدم» مختارة «خطة 1»")
    if halt:
        return "bad", "halt", "وقف الطوارئ مشعول: ما كتحلّش دورات جداد" + cyc
    if pst.startswith("خطأ"):
        return "bad", "perr", pst
    if pst.startswith("جاري"):
        return "warn", "load", pst
    if real and not m.get("connected"):
        return "bad", "ea", "الـ EA ما متصلش (آخر اتصال قبل %s ث): الصفقات فـ MT5 ما كتتحلّش وما كتتسيّرش" % (m.get("age") if m.get("age") is not None else "؟")
    last = int(STATE.get("pr_last") or 0)
    if last and now - last > 300:
        return "warn", "stale", "ما كاينينش شموع جداد من %d د (السوق مسدود؟)" % ((now - last) // 60)
    if not real:
        return "warn", "paper", "خدامة ورقي فقط: «التداول الفعلي عبر MT5» طافي"
    return "ok", "ok", "خدامة بالفلوس الحقيقية"


def pair_health():
    """كتحسب الحالة وكتسجل التبديلات (ما كتبدلش حتى تبقى 45 ث، باش ما تزعجش بالتقطعات الصغار)."""
    now = time.time()
    lvl, code, msg = _ph_now()
    if _PH["code"] is None:
        _PH.update(code=code, since=now)
        _PH["log"].append({"t": int(now), "lvl": lvl, "msg": "بدا البوت · " + msg})
    elif code != _PH["code"]:
        if _PH["pend"] != code:
            _PH.update(pend=code, pend_t=now)
        elif now - _PH["pend_t"] >= 45 or code in ("halt", "off", "off_cycle", "paused"):
            _PH.update(code=code, since=_PH["pend_t"], pend=None)
            _PH["log"].append({"t": int(_PH["pend_t"]), "lvl": lvl, "msg": msg})
            icon = {"ok": "🟢", "warn": "🟡", "off": "⚪", "bad": "🔴"}[lvl]
            notify("%s [الخطة الجديدة] تبدلات الحالة:\n%s" % (icon, msg))
    else:
        _PH["pend"] = None
    STATE["ph"] = {"lvl": lvl, "code": code, "msg": msg, "since": int(_PH["since"]),
                   "real": int(CFG.get("mt5_on", 0)), "sel": int(plan_on("pr")),
                   "log": list(_PH["log"])[::-1]}


def pair_want():
    """الحالة المطلوبة من الـ EA."""
    st = _pair.get("st")
    w = {"pr_id": int(_pair.get("cid") or 0), "pr_b": 0, "pr_s": 0, "pr_slb": 0.0, "pr_sls": 0.0,
         "pr_tpb": 0.0, "pr_tps": 0.0, "pr_lot": float(prc("pr_lot")),
         "pr_age": int(time.time() - int(st.get("t_open") or 0)) if st else 9999}
    if st and st["ph"] in ("pair", "pend"):
        w.update(pr_b=1, pr_s=1)
    elif st and st["ph"] == "one":
        tp = round(st["tps"][-1], 2) if prc("pr_rend") == "poc" else 0.0
        if st["d"] == 1:
            w.update(pr_b=1, pr_slb=round(st["sl"], 2), pr_tpb=tp)
        else:
            w.update(pr_s=1, pr_sls=round(st["sl"], 2), pr_tps=tp)
    return w


def pair_stats():
    pc = [t for t in _closed if t.get("plan") == "PR"]
    n = len(pc)
    w = sum(1 for t in pc if t["pts"] > 0)
    return {"n": n, "wins": w, "win": round(100 * w / n, 1) if n else None,
            "pts": round(sum(t["pts"] for t in pc), 2), "open": 1 if _pair.get("st") else 0}


def session_allowed():
    """فلتر الجلسات: لا دخول جديد خارج الجلسة المختارة (لا يُطبَّق على فريم اليوم)."""
    if not int(CFG.get("ses_on", 0)) or _norm_tf(CFG["tf"]) == "D":
        return True
    return session_ok(int(time.time() * 1000), CFG.get("ses", "lon_ny"))


def step():
    global _last_t
    cs = fetch_candles()
    kclose = cs[-1]["c"]
    try:
        price = fetch_price()
    except Exception:
        price = kclose
    lag = max(0, int(time.time() - cs[-1]["t"] / 1000) - TF_MIN[_norm_tf(CFG["tf"])] * 60)
    cs[-1] = dict(cs[-1], c=price, h=max(cs[-1]["h"], price), l=min(cs[-1]["l"], price))
    a = analyze(cs, CFG)
    vp15 = profile15(cs)
    try:
        level_alerts(price, vp15)
    except Exception:
        pass
    rgm = market_regime(a)
    # شموع 1m: لتسيير الصفقات (أعلى/أدنى سعر) ولإشارات خطة 2
    cs1 = None
    if _trade or _vtrade or plan_on("va"):
        try:
            cs1, _ = feed.series(CFG["symbol"], "1", VA_BARS)
        except Exception:
            cs1 = None
    with LOCK:
        manage(price, cs1)
        t = cs[-2]["t"]
        skip = _last_t == -1          # تغيير الفريم: لا تُفتح صفقة فوراً على شمعة الفريم الجديد
        if t != _last_t:
            STATE["candle_total"] = len(cs) if _last_t is None else STATE["candle_total"] + 1
            _last_t = t
            if plan_allowed("f", rgm) and not _trade and a["sig"] and session_allowed() and not skip:
                why = ("وقف الطوارئ مشعول" if int(CFG.get("halt", 0)) else
                       f_filter_block(a["sig"], cs) or spread_block("f"))
                if why:
                    STATE["f_skip"] = "%s: تجاهلات إشارة %s (%s)" % (
                        time.strftime("%H:%M", time.gmtime()), "شراء" if a["sig"] == "BUY" else "بيع", why)
                else:
                    open_trade(a["sig"], price)
    # ── الخطة الجديدة ──
    with LOCK:
        try:
            pair_step()
        except Exception as e:
            STATE["pr_status"] = "خطأ: %s" % e
    # ── خطة 2 ──
    with LOCK:
        manage_va(price, cs1)
    va_st, vtr = "off", 0
    if plan_on("va"):
        try:
            sig, va_st = va_signal()
            vtr = va_trend_now()
        except Exception as e:
            sig, va_st = None, "خطأ خطة 2: %s" % e
        if sig and va.trend_blocks(sig["side"], vtr):           # عكس الاتجاه ديال الفريم الكبير
            with LOCK:
                STATE["va_skip"] = "%s: تجاهلات إشارة %s %s" % (
                    time.strftime("%H:%M", time.gmtime()), "بيع" if sig["side"] == "short" else "شراء",
                    "بلا اتجاه واضح" if vtr == 0 else "عكس الاتجاه")
            sig = None
        with LOCK:
            if sig and not _vtrade and session_allowed() and plan_allowed("va", rgm):
                why = ("وقف الطوارئ مشعول" if int(CFG.get("halt", 0)) else
                       ("الويكاند ولا وقت الافتتاح" if int(CFG.get("va_wk", 0)) and weekend_block(
                           int(time.time() * 1000), CFG.get("wk_fri", 21), CFG.get("wk_sun", 23), CFG.get("wk_after", 2))
                        else news_why("va_news") or spread_block("va")))
                if why:
                    STATE["va_skip"] = "%s: تجاهلات إشارة %s (%s)" % (
                        time.strftime("%H:%M", time.gmtime()), "بيع" if sig["side"] == "short" else "شراء", why)
                else:
                    open_vtrade(sig, price)
    with LOCK:
        STATE.update(status="running", error="", price=price, rsi=a["rsi"], vol=a["vol"], macd=a["macd"],
                     candles=cs[-70:], ema=a["ema"][-70:], rsi_series=a["rsi_series"][-70:], vp=volume_profile(cs[-70:]), vp15=vp15, rg_eff=a.get("rg_eff"), regime=a.get("regime"),
                     updated=int(time.time()), feed_lag=lag, kline_close=kclose, va_status=va_st, market=rgm, va_trend=vtr)


def loop():
    """الحلقة الرئيسية: تستدعي step() كل بضع ثوانٍ ولا تتوقف عند الأخطاء."""
    while True:
        try:
            if _paused:
                with LOCK:
                    STATE.update(status="paused")
            else:
                step()
        except Exception as e:
            with LOCK:
                STATE.update(status="error", error=str(e))
        try:
            with LOCK:
                pair_health()
        except Exception:
            pass
        time.sleep(5)


_started = False


def start():
    global _started
    if not _started:
        _started = True
        threading.Thread(target=loop, daemon=True).start()


def mt5_sync():
    """ما يقرؤه الـ EA: الرمز والفريم المطلوبان، إعدادات التداول، وآخر إشارة، وطلب تاريخ إن وجد."""
    with LOCK:
        d = {"trade_on": 1 if int(CFG.get("mt5_on", 0)) and not int(CFG.get("halt", 0)) else 0, "symbol": CFG["symbol"],
             "tf": feed.tf_minutes(CFG["tf"]), "lot": float(CFG.get("mt5_lot", 0.01)),
             "va_lot": float(CFG.get("va_lot", CFG.get("mt5_lot", 0.01))),
             "spr1": float(CFG.get("f_spr", 0) or 0), "spr2": float(CFG.get("va_spr", 0) or 0),
             "kill": int(CFG.get("kill_id", 0) or 0),
             "sig_id": _signal["id"], "side": _signal["side"], "sl": _signal["sl"], "tp": _signal["tp"],
             "age": int(time.time() - _signal["t"]) if _signal["id"] else 0,
             "trail": 1 if int(CFG.get("mt5_trail", 1)) else 0, "buf": TRAIL_BUF, "n_tp": n_tp(),
             # خطة 2
             # va_on: الـ EA كيصيفط شموع 1m (خطة 2 مفعّلة ولا صفقة خطة 1 مفتوحة)
             "va_on": 1 if (plan_on("va") or _trade or plan_on("pr") or _pair.get("st")) else 0,
             "va_id": _vsignal["id"], "va_side": _vsignal["side"],
             "va_trm": va.TRAIL_MODES.index(CFG.get("va_tr_mode", "tp")) if CFG.get("va_tr_mode", "tp") in va.TRAIL_MODES else 0,
             "va_trv": float(CFG.get("va_tr_val") or 0), "va_trs": float(CFG.get("va_tr_start") or 0),
             "f_trm": va.TRAIL_MODES.index(CFG.get("tr_mode", "tp")) if CFG.get("tr_mode", "tp") in va.TRAIL_MODES else 0,
             "f_trv": float(CFG.get("tr_val") or 0), "f_trs": float(CFG.get("tr_start") or 0),
             "va_sl": _vsignal["sl"], "va_n": len(_vsignal["tps"]), "va_gap": float(CFG.get("va_gap", va.GAP_DEFAULT)),
             "va_age": int(time.time() - _vsignal["t"]) if _vsignal["id"] else 0}
        for i, x in enumerate(_vsignal["tps"][:va.MAX_TPS]):
            d["va_tp%d" % (i + 1)] = x
        for k in TP_KEYS:
            d[k] = float(CFG[k])
        d.update(pair_want())
    h = feed.pending_hist()
    d.update(hist_sym=h["sym"] if h else "", hist_tf=h["tf"] if h else 0, hist_days=h["days"] if h else 0)
    return d


def _stats():
    """إحصائيات خطة 1 (F-Style)."""
    fc = [t for t in _closed if t.get("plan", "F") == "F"]
    tr = fc + ([_trade] if _trade else [])
    n = len(tr)
    hits = [sum(t["hit"][i] if i < len(t["hit"]) else 0 for t in tr) for i in range(NTP)]
    pts = sum(t["pts"] for t in fc)
    if _trade:
        k = max([i for i, h in enumerate(_trade["hit"]) if h], default=-1)
        pts += _trade["pv"][k] if k >= 0 else 0
    return {"n": n, "closed": len(_closed), "hits": hits,
            "sl": sum(1 for t in fc if t["outcome"] == "SL"), "pts": pts,
            "win": (sum(hits) / (NTP * n) * 100) if n else None}


def _vstats():
    """إحصائيات خطة 2 (VAH/VAL)."""
    vc = [t for t in _closed if t.get("plan") == "VA"]
    n = len(vc)
    return {"n": n, "wins": sum(1 for t in vc if t["pts"] > 0),
            "win": round(100 * sum(1 for t in vc if t["pts"] > 0) / n, 1) if n else None,
            "pts": round(sum(t["pts"] for t in vc), 2),
            "sl": sum(1 for t in vc if t["outcome"] == "SL"),
            "trail": sum(1 for t in vc if t["outcome"] == "TRAIL"),
            "tp": sum(1 for t in vc if str(t["outcome"]).startswith("TP")),
            "open": 1 if _vtrade else 0}


def today_stats():
    """ربح اليوم (UTC) لكل خطة: عدد الصفقات، النجاح، النقط، والدولار التقريبي (نقطة × لوت × 100)."""
    day0 = int(time.time()) // 86400 * 86400
    out = {}
    for plan, key in (("F", "f"), ("VA", "va"), ("PR", "pr")):
        ts = [t for t in _closed if t.get("plan", "F") == plan and int(t.get("t", 0)) >= day0]
        lot_now = float(CFG.get({"F": "mt5_lot", "VA": "va_lot", "PR": "pr_lot"}[plan], 0.01) or 0.01)
        pts = sum(float(t["pts"]) for t in ts)
        usd = sum(float(t["pts"]) * float(t.get("lot") or lot_now) * 100 for t in ts)
        w = sum(1 for t in ts if float(t["pts"]) > 0)
        out[key] = {"n": len(ts), "wins": w, "win": round(100 * w / len(ts), 1) if ts else None,
                    "pts": round(pts, 2), "usd": round(usd, 2)}
    return out


def history():
    """كل الصفقات المسدودة (الأحدث هو الأول) لصفحة السجل."""
    with LOCK:
        return list(_closed)[::-1]


def emergency(on, close_all=False):
    """وقف الطوارئ: on = ما تتحل حتى صفقة جديدة · close_all = سد كل الصفقات (الورقية و MT5) دابا."""
    global _trade, _vtrade
    with LOCK:
        CFG["halt"] = 1 if on else 0
        closed = 0
        if close_all:
            try:
                p = fetch_price()
            except Exception:
                p = None
            if p is not None and _trade:
                close_trade("STOP", "وقف الطوارئ", round(_trade["s"] * (p - _trade["entry"]), 2))
                closed += 1
            if _pair.get("st"):
                _pair["st"] = None             # الدورة كتوقف، والـ EA كيسد الصفقات ديالها
                _save_trades()
                closed += 1
            if p is not None and _vtrade:
                _vtrade["pnl"] = _vtrade["s"] * (p - _vtrade["entry"])
                close_vtrade("STOP", "وقف الطوارئ")
                closed += 1
            CFG["kill_id"] = int(time.time())       # الـ EA كيسد كل صفقات الخطتين مرة وحدة
        try:
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(CFG, f)
        except Exception:
            pass
    notify("🛑 وقف الطوارئ: %s%s" % ("مشعول (ما كتتحل حتى صفقة)" if on else "طافي (البوت رجع يخدم)",
                                     " · تسدّو كل الصفقات" if close_all else ""))
    return {"halt": CFG["halt"], "closed": closed, "kill": bool(close_all)}


_FLOW = {"t": 0, "v": None}


def flow(cs: list, n: int = 20):
    """نسبة المشترين/البائعين (تقريبية) من آخر n شموع مسدودة: فين تسدّات الشمعة بين القاع والقمة × الفوليوم.
    (فالذهب على MT5 الفوليوم = عدد التيكات، ما كيقولش شكون شرا وشكون باع بالضبط.)"""
    b = s = 0.0
    for c in cs[-n:]:
        rng = c["h"] - c["l"]
        if rng <= 0:
            continue
        v = float(c.get("v") or 1.0)
        b += v * (c["c"] - c["l"]) / rng
        s += v * (c["h"] - c["c"]) / rng
    return round(100 * b / (b + s), 1) if b + s > 0 else None


def flow_now():
    """كل 20 ثانية: نسبة المشترين على فريم البوت (آخر 20 شمعة) وعلى 1m (آخر 30)."""
    if time.time() - _FLOW["t"] < 20 and _FLOW["v"] is not None:
        return _FLOW["v"]
    out = {}
    try:
        now = time.time() * 1000
        for key, tf, n in (("tf", feed.tf_minutes(CFG["tf"]), 20), ("m1", 1, 30)):
            cs, _ok = feed.series(CFG["symbol"], str(tf), n + 5)
            cs = [c for c in cs if c["t"] + tf * 60000 <= now]
            out[key] = flow(cs, n)
        out["tfl"] = str(CFG["tf"])
    except Exception:
        out = None
    _FLOW.update(t=time.time(), v=out)
    return out


def snapshot():
    with LOCK:
        d = dict(STATE)
        d["cfg"] = dict(CFG)
        d["trade"] = dict(_trade) if _trade else None
        d["vtrade"] = dict(_vtrade) if _vtrade else None
        d["vstats"] = _vstats()
        d["pstats"] = pair_stats()
        d["pair"] = _pair.get("st")
        d["pr_cfg"] = {k: prc(k) for k in PR_DEF}
        d["log"] = list(_closed)[::-1][:30]
        d["stats"] = _stats()
        d["paused"] = _paused
        d["offset"] = offset_info()
        d["tg_set"] = bool(TG["token"] and TG["chat"])
        d["mt5"] = feed.mt5_info()
        d["mt5_key_set"] = bool(MT5["key"])
        d["tfs"] = sorted(TF_MIN, key=lambda k: TF_MIN[k])
        d["spread"] = spread_now()
        d["halt"] = int(CFG.get("halt", 0))
        d["tg"] = dict(TG_STATUS, on=int(CFG.get("tg_on", 1)))
        d["today"] = today_stats()
        d["news"] = feed.news_info(int(CFG.get("news_imp", 3)))
    d["flow"] = flow_now()
    if plan_on("va"):
        d["va_vp"] = _va_levels()
    return d


def update_cfg(new):
    global _trade, _vtrade, _last_t
    clean = {}
    for k, t in FIELDS.items():
        if k in new and str(new[k]).strip().lower() not in ("", "none", "null", "undefined", "nan"):
            try:
                v = t(new[k])
            except (ValueError, TypeError):
                raise ValueError(f"قيمة غير صالحة في الحقل: {k}")
            if t is str:
                v = v.strip().upper() if k == "symbol" else v.strip().lower()
            elif v < 0:
                raise ValueError(f"قيمة غير صحيحة: {k}")
            clean[k] = v
    clean["exchange"] = EXCHANGE
    if "tf" in clean:
        try:
            clean["tf"] = _norm_tf(clean["tf"])
        except ValueError:
            raise ValueError("الفريم غير مدعوم")
    if "vp_tf" in clean:
        try:
            clean["vp_tf"] = str(feed.tf_minutes(clean["vp_tf"]))
        except ValueError:
            raise ValueError("فريم البروفايل غير مدعوم")
    if clean.get("rsi_method", CFG["rsi_method"]) not in ("trend", "reversal", "auto"):
        raise ValueError("طريقة RSI غير صحيحة")
    if clean.get("ses", CFG.get("ses", "lon_ny")) not in SESSIONS:
        raise ValueError("الجلسة غير مدعومة")
    if clean.get("mkt", CFG.get("mkt", "auto")) not in ("auto", "side", "up", "down"):
        raise ValueError("حركة السوق غير صحيحة")
    if clean.get("plan", CFG.get("plan", "f")) not in PLANS:
        raise ValueError("خطة التداول غير صحيحة")
    if "va_ptf" in clean:
        clean["va_ptf"] = clean["va_ptf"].replace("min", "").replace("m", "")
        if clean["va_ptf"] not in va.PROFILE_TFS:
            raise ValueError("فريم البروفايل ديال خطة 2 خاصو يكون 2m ولا 3m ولا 5m")
    for _k in ("va_tr_mode", "tr_mode"):
        if _k in clean and clean[_k] not in va.TRAIL_MODES:
            raise ValueError("طريقة الـ SL لي كيتبع السعر غير صحيحة")
    for _k in ("va_tr_mode", "tr_mode"):
        _m = clean.get(_k, CFG.get(_k, "tp"))
        _v = clean.get(_k.replace("mode", "val"), CFG.get(_k.replace("mode", "val"), 0))
        if _m == "pct" and not 0 < float(_v) < 100:
            raise ValueError("النسبة ديال الـ SL لي كيتبع السعر خاصها تكون بين 0 و 100")
        if _m == "dist" and not float(_v) > 0:
            raise ValueError("المسافة ديال الـ SL لي كيتبع السعر خاصها تكون أكبر من 0")
    if "pr_ptf" in clean:
        clean["pr_ptf"] = clean["pr_ptf"].replace("min", "").replace("m", "")
        if clean["pr_ptf"] not in ps.PTF_ALL:
            raise ValueError("فريم البروفايل ديال الخطة الجديدة غير مدعوم")
    if "pr_conf" in clean and clean["pr_conf"] not in ("full", "close"):
        raise ValueError("نوع الإغلاق خاصو يكون full ولا close")
    if "pr_lvl" in clean and clean["pr_lvl"] not in ("frozen", "live"):
        raise ValueError("المستويات خاصها تكون frozen ولا live")
    if "pr_rend" in clean and clean["pr_rend"] not in ("run", "poc"):
        raise ValueError("نهاية الرفض خاصها تكون run ولا poc")
    for _k in ("pr_btps", "pr_rtps"):
        if _k in clean:
            clean[_k] = ",".join("%g" % x for x in _nums(clean[_k]))
    if "pr_btps" in clean and not clean["pr_btps"]:
        raise ValueError("خاص هدف واحد على الأقل للاختراق")
    if "pr_gap" in clean and clean["pr_gap"] > 100:
        raise ValueError("مسافة الـ SL كبيرة بزاف")
    if "pr_trail" in clean and not 0.1 <= clean["pr_trail"] <= 100:
        raise ValueError("الـ SL النسبي خاصو يكون بين 0.1 و 100")
    if "pr_lot" in clean and not 0.01 <= clean["pr_lot"] <= 1:
        raise ValueError("اللوت خاصو يكون بين 0.01 و 1")
    for _k in [k for k in clean if k.startswith(("h_", "hp_"))]:
        clean.pop(_k)                       # خطة 3 القديمة تحيدات
    if any(k.startswith("h_") for k in clean):
        import strategy_hedge as _hg
        _hp = {k[2:]: CFG.get(k) for k in CFG if k.startswith("h_")}
        _hp.update({k[2:]: v for k, v in clean.items() if k.startswith("h_")})
        if "h_ob" in clean and "h_os" not in clean:
            _hp["os"] = clean["h_os"] = 100 - clean["h_ob"]
        _hg.params(_hp)                  # كيرمي ValueError إلا كانت القيم غالطة
    if any(k.startswith("hp_") for k in clean):
        import strategy_hedge as _hg
        if "hp_ob" in clean:
            clean["hp_os"] = 100 - clean["hp_ob"]
        _pp = {k[3:]: CFG.get(k) for k in CFG if k.startswith("hp_")}
        _pp.update({k[3:]: v for k, v in clean.items() if k.startswith("hp_")})
        _hg.pparams(_pp)
    if "va_maxwick" in clean and not 0 <= clean["va_maxwick"] <= 100:
        raise ValueError("أقصى ذيل خاصو يكون بين 0 و 100")
    if "va_tgt_p" in clean and not 0 <= clean["va_tgt_p"] < 100:
        raise ValueError("نسبة الهدف من الإحصاء خاصها تكون بين 0 و 99")
    if "va_slk" in clean and not 0 <= clean["va_slk"] <= 10:
        raise ValueError("الـ SL النسبي خاصو يكون بين 0 و 10")
    for _k in ("va_minsl", "va_minw"):
        if _k in clean and clean[_k] < 0:
            raise ValueError("أقل SL وأقل عرض البروفايل خاصهم يكونو 0 ولا كثر")
    if "va_minstr" in clean and not 0 <= clean["va_minstr"] <= 100:
        raise ValueError("أقل قوة خاصها تكون بين 0 و 100")
    if "va_trend" in clean and (clean["va_trend"] not in va.TREND_METHODS or clean["va_trend"] == "off"):
        raise ValueError("فلتر الاتجاه غير صحيح")
    if "va_ttf" in clean and clean["va_ttf"] not in va.TREND_TFS:
        raise ValueError("فريم فلتر الاتجاه غير مدعوم")
    if "va_close" in clean and clean["va_close"] not in ("auto", "1", "2", "3", "4", "5"):
        raise ValueError("هدف الإغلاق خاصو يكون من 1 حتى 5 ولا حسب القوة")
    if any(k in clean for k in VA_TP_KEYS):
        va.clean_tps([clean.get(k, CFG.get(k, 0)) for k in VA_TP_KEYS])   # خاص هدف واحد على الأقل
    if "rg_min" in clean and not 0 < clean["rg_min"] < 1:
        raise ValueError("أقل كفاءة للترند خاصها تكون بين 0 و 1")
    if "rg_n" in clean and not 5 <= clean["rg_n"] <= 500:
        raise ValueError("عدد شموع كفاءة الحركة خاصو يكون بين 5 و 500")
    if "n_tp" in clean and not 1 <= clean["n_tp"] <= NTP:
        raise ValueError("عدد الأهداف يجب أن يكون بين 1 و %d" % NTP)
    if "mt5_tp" in clean and not 1 <= clean["mt5_tp"] <= NTP:
        raise ValueError("رقم الهدف في MT5 يجب أن يكون بين 1 و %d" % NTP)
    for _k in ("mt5_lot", "va_lot"):
        if _k in clean and not 0 < clean[_k] <= 100:
            raise ValueError("حجم اللوت غير صحيح")
    for _k in ("f_vwap", "va_vwap"):
        if _k in clean:
            clean[_k] = clean[_k].strip()
            try:
                report_f.vwap_block(clean[_k], 0)
                assert clean[_k] == "" or clean[_k].split(":")[0] in ("lt", "gt")
            except (ValueError, AssertionError):
                raise ValueError("فلتر VWAP خاصو يكون فارغ ولا بحال lt:5 ولا gt:5")
    if "va_hours_off" in clean:
        _h = [x for x in clean["va_hours_off"].replace(" ", "").split(",") if x and x != "-"]
        if any(x not in [k for k, *_ in report_f.SESS] for x in _h) or len(_h) >= len(report_f.SESS):
            raise ValueError("الساعات ديال خطة 2 غير صحيحة")
        clean["va_hours_off"] = ",".join(_h) or "-"
    if "va_maxbody" in clean and not 0 <= clean["va_maxbody"] <= 100:
        raise ValueError("أقصى جسم خاصو يكون بين 0 و 100")
    if "f_ttf" in clean and clean["f_ttf"] not in report_f.TTF_OPTS:
        raise ValueError("فريم الاتجاه ديال خطة 1 غير مدعوم")
    if "f_tmeth" in clean and clean["f_tmeth"] not in ("ema", "struct", "delta", "combo"):
        raise ValueError("طريقة الاتجاه ديال خطة 1 غير صحيحة")
    if "f_tneut" in clean and clean["f_tneut"] not in (0, 1):
        raise ValueError("خيار «بلا اتجاه» خاصو يكون 0 ولا 1")
    for _k in ("news_before", "news_after"):
        if _k in clean and not 0 <= clean[_k] <= 240:
            raise ValueError("دقائق الأخبار خاصها تكون بين 0 و 240")
    if "news_imp" in clean and clean["news_imp"] not in (2, 3):
        raise ValueError("أهمية الأخبار خاصها تكون 2 ولا 3")
    for _k in ("wk_fri", "wk_sun"):
        if _k in clean and not 0 <= clean[_k] < 24:
            raise ValueError("ساعات الويكاند خاصها تكون بين 0 و 23")
    if "wk_after" in clean and not 0 <= clean["wk_after"] <= 24:
        raise ValueError("ساعات الانتظار من بعد الافتتاح خاصها تكون بين 0 و 24")
    if "f_states" in clean:
        _st = [x for x in clean["f_states"].replace(" ", "").split(",") if x]
        if not _st or any(x not in ("2", "1", "0", "-1", "-2") for x in _st):
            raise ValueError("اختار حالة سوق وحدة على الأقل لخطة 1")
        clean["f_states"] = ",".join(_st)
    if "f_hours_off" in clean:
        _h = [x for x in clean["f_hours_off"].replace(" ", "").split(",") if x and x != "-"]
        if any(x not in [k for k, *_ in report_f.SESS] for x in _h):
            raise ValueError("الساعات ديال خطة 1 غير صحيحة")
        if len(_h) >= len(report_f.SESS):
            raise ValueError("ما يمكنش توقف خطة 1 فكل الساعات")
        clean["f_hours_off"] = ",".join(_h) or "-"      # "-" = حتى ساعة ما موقوفة
    if "f_state_dir" in clean and clean["f_state_dir"] not in (0, 1, 2):
        raise ValueError("الاتجاه مع حالة السوق خاصو يكون 0 ولا 1 ولا 2")
    for _k in ("f_ema_lo", "f_ema_hi", "f_day_loss", "f_cl_n", "f_cl_h"):
        if _k in clean and clean[_k] < 0:
            raise ValueError("قيم فلاتر خطة 1 خاصها تكون 0 ولا كثر")
    for _k in ("f_spr", "va_spr"):
        if _k in clean and clean[_k] < 0:
            raise ValueError("أقصى سبريد خاصو يكون 0 ولا كثر")
    tok, chat = str(new.get("tg_token", "")).strip(), str(new.get("tg_chat", "")).strip()
    mkey = str(new.get("mt5_key", "")).strip()
    with LOCK:
        changed = any(k in clean and clean[k] != CFG.get(k) for k in ("exchange", "symbol"))
        tf_changed = "tf" in clean and clean["tf"] != CFG.get("tf")
        CFG.update(clean)
        if changed:   # صفقة الرمز القديم لا تُدار بأسعار رمز جديد
            if _trade:
                notify(f"⚠️ أُلغيت الصفقة #{_trade['no']} بسبب تغيير الرمز")
            if _vtrade:
                notify(f"⚠️ أُلغيت صفقة خطة 2 #{_vtrade['no']} بسبب تغيير الرمز")
            _trade = None
            _vtrade = None
            _last_t = None
            STATE["candle_total"] = 0
        elif tf_changed:   # الفريم فقط: الصفقة تبقى (تُدار بالسعر)، والشموع لا تُمسح، ولا إشارة فورية
            _last_t = -1
        try:
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(CFG, f)
        except Exception:
            pass
        if tok or chat:
            if tok:
                TG["token"] = tok
            if chat:
                TG["chat"] = chat
            try:
                with open(TG_FILE, "w", encoding="utf-8") as f:
                    json.dump(TG, f)
            except Exception:
                pass
        if mkey and not os.getenv("MT5_KEY"):
            MT5["key"] = mkey
            try:
                with open(MT5_FILE, "w", encoding="utf-8") as f:
                    json.dump(MT5, f)
            except Exception:
                pass


def reset_stats():
    global _trade, _vtrade, _no
    with LOCK:
        _closed.clear()
        _trade = None
        _vtrade = None
        _no = 0
        _save_trades()


def toggle_pause():
    global _paused
    _paused = not _paused
    return _paused


def debug():
    """عرض آخر شموع المصدر وسعر الإغلاق الجاري لكشف تأخر البيانات."""
    cs = fetch_candles(5)
    return {"exchange": CFG["exchange"], "symbol": CFG["symbol"], "tf": CFG["tf"],
            "offset": offset_info(), "ticker_price": fetch_price(), "server_time": int(time.time()),
            "mt5": feed.mt5_info(),
            "last_candles": [{"open_time": time.strftime("%H:%M:%S", time.gmtime(c["t"] / 1000)) + " UTC",
                              "o": c["o"], "h": c["h"], "l": c["l"], "c": c["c"]} for c in cs]}


def chart_data(limit=400, before=None, since=None, prefetch=False):
    """شموع الرسم البياني لفريم البوت الحالي (من المخزن، لا يُمسح عند تغيير الفريم)."""
    return feed.chart(CFG["symbol"], CFG["tf"], limit, before, since, prefetch)
