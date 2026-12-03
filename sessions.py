from datetime import datetime, timezone

# ساعات UTC: [بداية, نهاية)  (حسب افتراض ثابت، لا يتغير مع التوقيت الصيفي)
SESSIONS = {
    "lon_ny": (7, 21),    # لندن + نيويورك
    "lon": (7, 16),       # لندن
    "ny": (12, 21),       # نيويورك
    "overlap": (12, 16),  # تقاطع لندن/نيويورك
    "asia": (0, 8),       # آسيا
}


def session_ok(t_ms, key="lon_ny"):
    """هل وقت الشمعة (ms) داخل الجلسة المحددة؟"""
    h = datetime.fromtimestamp(t_ms / 1000, timezone.utc).hour
    a, b = SESSIONS.get(key, SESSIONS["lon_ny"])
    return a <= h < b


def weekend_block(t_ms, fri_h=21.0, sun_h=23.0, after_h=2.0):
    """واش الوقت (ms) داخل فترة التوقف: من الجمعة fri_h (سدان السوق الحقيقي) حتى الحد sun_h (الافتتاح)
    + after_h ساعات من بعد الافتتاح (باش نبعدو على القفزة). كلشي بتوقيت UTC."""
    d = datetime.fromtimestamp(t_ms / 1000, timezone.utc)
    h = d.weekday() * 24 + d.hour + d.minute / 60.0          # الاثنين 00:00 = 0 · الأسبوع = 168 ساعة
    start = 4 * 24 + float(fri_h)
    end = 6 * 24 + float(sun_h) + float(after_h)
    if end > 168:
        return h >= start or h < end - 168
    return start <= h < end
