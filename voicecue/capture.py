"""截目前投影幕的畫面（交給模型看「這塊」是哪裡）。"""
from __future__ import annotations

import io


def grab_screen_jpeg(left: int, top: int, width: int, height: int, max_width: int = 1280,
                     quality: int = 80) -> bytes | None:
    """left/top/width/height 用實體像素。失敗回傳 None（不影響其他流程）。"""
    try:
        import mss
        from PIL import Image
        with mss.mss() as sct:
            shot = sct.grab({"left": left, "top": top, "width": width, "height": height})
            img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        return encode_jpeg(img, max_width, quality)
    except Exception:
        return None


def encode_jpeg(img, max_width: int = 1280, quality: int = 80) -> bytes:
    if img.width > max_width:
        h = int(img.height * max_width / img.width)
        img = img.resize((max_width, h))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=quality)
    return buf.getvalue()
