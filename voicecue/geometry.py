"""座標換算：投影片比例座標 ↔ 螢幕像素；以及把粗框「貼齊」頁面上的圖形。"""
from __future__ import annotations

from .deck import ShapeInfo

Rect = tuple[float, float, float, float]


def slide_area_on_screen(screen_w: int, screen_h: int, slide_aspect: float) -> tuple[float, float, float, float]:
    """全螢幕放映時，投影片在螢幕上的實際範圍（考慮上下或左右的黑邊）。回傳像素 (x, y, w, h)。"""
    if screen_w <= 0 or screen_h <= 0:
        return (0, 0, screen_w, screen_h)
    screen_aspect = screen_w / screen_h
    if slide_aspect >= screen_aspect:      # 投影片比較寬 → 上下黑邊
        w = screen_w
        h = screen_w / slide_aspect
        return (0.0, (screen_h - h) / 2, float(w), float(h))
    h = screen_h                           # 投影片比較窄 → 左右黑邊
    w = screen_h * slide_aspect
    return ((screen_w - w) / 2, 0.0, float(w), float(h))


def slide_rect_to_screen(rect: Rect, screen_w: int, screen_h: int, slide_aspect: float) -> tuple[int, int, int, int]:
    ax, ay, aw, ah = slide_area_on_screen(screen_w, screen_h, slide_aspect)
    x, y, w, h = rect
    return (int(round(ax + x * aw)), int(round(ay + y * ah)), int(round(w * aw)), int(round(h * ah)))


def rect_in_area(rect: Rect, area_px) -> tuple[int, int, int, int]:
    """投影片比例座標 → 螢幕像素，投影片在螢幕上的範圍已知（例如在編輯畫面裡只佔中間一塊）。"""
    ax, ay, aw, ah = area_px
    x, y, w, h = rect
    return (int(round(ax + x * aw)), int(round(ay + y * ah)), int(round(w * aw)), int(round(h * ah)))


def valid_area(area) -> Rect | None:
    """模型回的「投影片在截圖裡的範圍」：太小（不到截圖的 15% 寬或高）就不信。"""
    r = valid_box(area)
    if r and r[2] >= 0.15 and r[3] >= 0.15:
        return r
    return None


def grow(rect_px, frac: float):
    """把框往四周各撐大自身寬高的 frac 倍（用來放寬「模型的框是否落在講者說的那塊」的判斷）。"""
    x, y, w, h = rect_px
    return (x - w * frac, y - h * frac, w * (1 + 2 * frac), h * (1 + 2 * frac))


def screen_frac_to_pixels(rect: Rect, screen_w: int, screen_h: int) -> tuple[int, int, int, int]:
    x, y, w, h = rect
    return (int(round(x * screen_w)), int(round(y * screen_h)), int(round(w * screen_w)), int(round(h * screen_h)))


def _area(r: Rect) -> float:
    return max(0.0, r[2]) * max(0.0, r[3])


def _intersection(a: Rect, b: Rect) -> float:
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    return max(0.0, x2 - x1) * max(0.0, y2 - y1)


def clamp_rect(r: Rect) -> Rect:
    x, y, w, h = r
    x = min(max(x, 0.0), 1.0)
    y = min(max(y, 0.0), 1.0)
    w = min(max(w, 0.0), 1.0 - x)
    h = min(max(h, 0.0), 1.0 - y)
    return (x, y, w, h)


def snap_to_shape(region: Rect, shapes: list[ShapeInfo], pad: float = 0.015) -> Rect | None:
    """在粗框裡找最可能是「那一塊」的圖形，回傳它的框（加一點邊）。找不到回傳 None。

    規則：排除幾乎蓋滿整頁的背景圖形；優先選「中心點落在粗框裡」的圖形中最大的；
    都沒有的話，選和粗框重疊比例最高的（至少 25%）。
    """
    candidates = [s for s in shapes if 0.0005 < _area(s.rect) < 0.6]
    inside = []
    for s in candidates:
        cx = s.rect[0] + s.rect[2] / 2
        cy = s.rect[1] + s.rect[3] / 2
        if region[0] <= cx <= region[0] + region[2] and region[1] <= cy <= region[1] + region[3]:
            inside.append(s)
    chosen = None
    if inside:
        chosen = max(inside, key=lambda s: _area(s.rect))
    else:
        best, best_ratio = None, 0.0
        for s in candidates:
            ratio = _intersection(region, s.rect) / _area(s.rect)
            if ratio > best_ratio:
                best, best_ratio = s, ratio
        if best is not None and best_ratio >= 0.25:
            chosen = best
    if chosen is None:
        return None
    x, y, w, h = chosen.rect
    return clamp_rect((x - pad, y - pad, w + 2 * pad, h + 2 * pad))


def valid_box(box) -> Rect | None:
    """檢查模型回的 [x, y, w, h]（0~1）是否合理。"""
    try:
        x, y, w, h = (float(v) for v in box)
    except (TypeError, ValueError):
        return None
    if not (0 <= x <= 1 and 0 <= y <= 1 and 0.02 <= w <= 1 and 0.02 <= h <= 1):
        return None
    return clamp_rect((x, y, w, h))


def expand_for_content(rect_px: tuple[int, int, int, int], screen_w: int, screen_h: int,
                       min_w_frac: float, min_h_frac: float) -> tuple[int, int, int, int]:
    """補充內容需要空間：框太小就以原框為中心往外撐大，並留在螢幕內。"""
    x, y, w, h = rect_px
    min_w = int(screen_w * min_w_frac)
    min_h = int(screen_h * min_h_frac)
    if w < min_w:
        x -= (min_w - w) // 2
        w = min_w
    if h < min_h:
        y -= (min_h - h) // 2
        h = min_h
    w = min(w, screen_w)
    h = min(h, screen_h)
    x = max(0, min(x, screen_w - w))
    y = max(0, min(y, screen_h - h))
    return (x, y, w, h)
