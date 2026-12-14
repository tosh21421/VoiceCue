"""決定灰框要放在螢幕哪裡（純計算，不碰 Qt，方便測試）。

座標：local 指「目標螢幕左上角為原點」的邏輯像素。
"""
from __future__ import annotations

from dataclasses import dataclass

from . import geometry
from .deck import Deck
from .region import Region

DEFAULT_RECT = (0.2, 0.18, 0.6, 0.64)   # 沒講位置時：畫面中間偏大的框


@dataclass
class Plan:
    rect: tuple[int, int, int, int]       # 目標螢幕上的 (x, y, w, h)
    region_rect: tuple[float, float, float, float] | None  # 投影片比例座標（給模型框比對用）
    snapped: bool
    label: str | None


def _to_screen(rect, deck: Deck | None, screen_w: int, screen_h: int, area_px=None):
    """投影片比例座標 → 螢幕像素。area_px 是投影片在螢幕上的實際範圍（模型從截圖看出來的）；
    沒有就假設全螢幕放映（加上黑邊）。"""
    if area_px:
        return geometry.rect_in_area(rect, area_px)
    aspect = deck.aspect if deck and deck.has_layout else screen_w / max(1, screen_h)
    return geometry.slide_rect_to_screen(rect, screen_w, screen_h, aspect)


def plan_pending(region: Region | None, page: int | None, deck: Deck | None,
                 screen_w: int, screen_h: int, area_px=None) -> Plan:
    """area_px：上一題模型看出的「投影片在螢幕上的範圍」，沒有就當全螢幕放映。"""
    rect = region.rect if region else DEFAULT_RECT
    snapped = False
    if region and deck and page:
        s = deck.slide(page)
        if s:
            snap = geometry.snap_to_shape(region.rect, s.shapes)
            if snap:
                rect, snapped = snap, True
    px = _to_screen(rect, deck, screen_w, screen_h, area_px if region else None)
    return Plan(rect=_min_size(px, screen_w, screen_h), region_rect=rect if region else None,
                snapped=snapped, label=region.label if region else None)


def area_from_header(header: dict | None, screen_w: int, screen_h: int):
    """模型第一行裡的 area（投影片在截圖裡的範圍）→ 螢幕像素；沒有或不合理回傳 None。"""
    if not header:
        return None
    a = geometry.valid_area(header.get("area"))
    return geometry.screen_frac_to_pixels(a, screen_w, screen_h) if a else None


def _inside(cx: float, cy: float, rect) -> bool:
    x, y, w, h = rect
    return x <= cx <= x + w and y <= cy <= y + h


def refine_with_header(plan: Plan, header: dict | None, deck: Deck | None, region: Region | None,
                       screen_w: int, screen_h: int) -> tuple[int, int, int, int] | None:
    """模型回第一行後，看要不要把框移到更準的位置。不用移就回傳 None。

    講者說的方位（右上角…）是「投影片上」的方位。投影片不是全螢幕時（例如在 Google 簡報編輯畫面），
    要靠模型回的 area 找出投影片在螢幕上的位置，才知道「右上角」在哪裡。
    """
    if not header:
        return None
    box = geometry.valid_box(header.get("box"))
    slide_no = header.get("slide")
    area_px = area_from_header(header, screen_w, screen_h)
    box_px = geometry.screen_frac_to_pixels(box, screen_w, screen_h) if box else None
    if region is None:
        return _min_size(box_px, screen_w, screen_h) if box_px else None
    # 講者說的那塊在螢幕上的位置：有 area 就用 area 重算，沒有就沿用一開始的灰框
    expected_rel = plan.region_rect or region.rect
    if region and deck and not plan.snapped and isinstance(slide_no, int) and deck.slide(slide_no):
        snap = geometry.snap_to_shape(region.rect, deck.slide(slide_no).shapes)
        if snap:
            expected_rel = snap
    if area_px:
        expected = _to_screen(expected_rel, deck, screen_w, screen_h, area_px)
    elif expected_rel is not (plan.region_rect or region.rect):
        expected = _to_screen(expected_rel, deck, screen_w, screen_h)
    else:
        expected = plan.rect
    # 模型的框中心落在那塊附近（往外放寬一半）就用模型的框，最準
    if box_px:
        bx, by, bw, bh = box_px
        if _inside(bx + bw / 2, by + bh / 2, geometry.grow(expected, 0.5)):
            return _min_size(box_px, screen_w, screen_h)
    new = _min_size(expected, screen_w, screen_h)
    return None if new == plan.rect else new


def _min_size(px, screen_w, screen_h, min_w: int = 220, min_h: int = 120):
    x, y, w, h = px
    if w < min_w:
        x -= (min_w - w) // 2; w = min_w
    if h < min_h:
        y -= (min_h - h) // 2; h = min_h
    w, h = min(w, screen_w), min(h, screen_h)
    return (max(0, min(x, screen_w - w)), max(0, min(y, screen_h - h)), w, h)
