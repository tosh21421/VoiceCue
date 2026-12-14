"""computer-use 模式的「手」：截圖、滑鼠鍵盤、停止機制。

預設不開（設定裡 cu_enabled = False）。這裡只負責「照指令動作」，要做什麼由 Claude 決定
（見 cu_engine.py / cu_cli.py）。每個動作前都會先檢查要不要停：
  - 使用者按 F9、按控制條的停止
  - 把滑鼠甩到螢幕左上角（保險絲，跟 pyautogui 一樣的習慣）
  - 動作數或時間超過上限

座標：送給 Claude 的截圖會縮小（長邊最多 SHOT_LONG_EDGE 像素），Claude 回來的座標是
「截圖上的位置」，這裡換算回螢幕的實際像素再動滑鼠。
"""
from __future__ import annotations

import base64
import io
import threading
import time
from dataclasses import dataclass, field

SHOT_LONG_EDGE = 1568      # 截圖長邊上限（API 上限 2576；小一點比較省、比較快）
CORNER = 6                 # 左上角幾個像素內算「甩到角落」
TYPE_CHUNK = 200           # 一次打字最多幾個字，太長分段打

HALT_TEXT = "Not executed: an earlier computer action in this turn failed."


class StopRequested(Exception):
    """使用者要停、或超過上限。訊息是給人看的中文原因。"""


class ActionError(Exception):
    """動作本身失敗（座標錯、不認得的鍵…）。會回給 Claude 當錯誤。"""


# ---------------------------------------------------------------- 螢幕與座標
@dataclass
class ScreenRect:
    """要操作的那個螢幕，用實體像素（跟 mss 一樣）。"""
    left: int
    top: int
    width: int
    height: int
    long_edge: int = SHOT_LONG_EDGE

    @property
    def scale(self) -> float:
        """截圖像素 / 實體像素（<= 1）。"""
        m = max(self.width, self.height)
        return min(1.0, self.long_edge / m) if m else 1.0

    @property
    def shot_size(self) -> tuple[int, int]:
        s = self.scale
        return max(1, round(self.width * s)), max(1, round(self.height * s))

    def to_screen(self, x, y) -> tuple[int, int]:
        """截圖座標 → 螢幕實體座標。超出截圖範圍就報錯，不亂點。"""
        try:
            fx, fy = float(x), float(y)
        except (TypeError, ValueError):
            raise ActionError(f"座標不是數字：{x}, {y}")
        w, h = self.shot_size
        if not (0 <= fx <= w and 0 <= fy <= h):
            raise ActionError(f"座標 ({x}, {y}) 超出截圖範圍 {w}x{h}")
        s = self.scale
        px = self.left + min(self.width - 1, int(round(fx / s)))
        py = self.top + min(self.height - 1, int(round(fy / s)))
        return px, py

    def to_shot(self, px, py) -> tuple[int, int]:
        """螢幕實體座標 → 截圖座標（回報游標位置用）。"""
        s = self.scale
        return int(round((px - self.left) * s)), int(round((py - self.top) * s))

    def region_to_screen(self, region) -> tuple[int, int, int, int]:
        try:
            x1, y1, x2, y2 = [float(v) for v in region]
        except (TypeError, ValueError):
            raise ActionError("region 要是 [x1, y1, x2, y2]")
        if x2 <= x1 or y2 <= y1:
            raise ActionError("region 的右下角要在左上角的右下方")
        ax, ay = self.to_screen(x1, y1)
        bx, by = self.to_screen(min(x2, self.shot_size[0]), min(y2, self.shot_size[1]))
        return ax, ay, max(1, bx - ax), max(1, by - ay)


def image_to_b64(img, fmt: str = "PNG") -> tuple[str, str]:
    """回傳 (base64 字串, media_type)。"""
    buf = io.BytesIO()
    if fmt.upper() == "JPEG":
        img.convert("RGB").save(buf, format="JPEG", quality=85)
        mt = "image/jpeg"
    else:
        img.convert("RGB").save(buf, format="PNG", optimize=True)
        mt = "image/png"
    return base64.standard_b64encode(buf.getvalue()).decode("ascii"), mt


class MssCapturer:
    """真正截圖（mss）。fake 版本只要有同樣的 grab(left, top, w, h) -> PIL.Image 即可。"""

    def grab(self, left: int, top: int, width: int, height: int):
        import mss
        from PIL import Image
        with mss.mss() as sct:
            shot = sct.grab({"left": int(left), "top": int(top), "width": int(width), "height": int(height)})
            return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")


# ---------------------------------------------------------------- 鍵盤名稱
_KEY_ALIASES = {
    "return": "enter", "enter": "enter", "kp_enter": "enter",
    "esc": "esc", "escape": "esc",
    "tab": "tab", "space": "space", "backspace": "backspace", "back_space": "backspace",
    "delete": "delete", "del": "delete", "insert": "insert",
    "home": "home", "end": "end",
    "page_up": "page_up", "pageup": "page_up", "prior": "page_up",
    "page_down": "page_down", "pagedown": "page_down", "next": "page_down",
    "up": "up", "down": "down", "left": "left", "right": "right",
    "ctrl": "ctrl", "control": "ctrl", "control_l": "ctrl", "ctrl_l": "ctrl",
    "shift": "shift", "shift_l": "shift", "alt": "alt", "alt_l": "alt", "option": "alt",
    "super": "cmd", "win": "cmd", "windows": "cmd", "meta": "cmd", "cmd": "cmd", "super_l": "cmd",
    "caps_lock": "caps_lock", "menu": "menu", "print": "print_screen", "print_screen": "print_screen",
}
_MODS = {"ctrl", "shift", "alt", "cmd"}
_BLOCKED_COMBOS = {  # 太危險、直接擋掉的組合（登出、工作管理員等）
    frozenset({"ctrl", "alt", "delete"}),
    frozenset({"cmd", "l"}),
}


def parse_keys(text: str) -> list[str]:
    """'ctrl+s' / 'Return' / 'ctrl+shift+Page_Down' → ['ctrl', 's'] 這種正規化名稱。"""
    parts = [p.strip() for p in str(text or "").replace(" ", "").split("+") if p.strip()]
    if not parts:
        raise ActionError("key 沒有寫按鍵")
    out = []
    for p in parts:
        low = p.lower()
        if low in _KEY_ALIASES:
            out.append(_KEY_ALIASES[low])
        elif len(low) >= 2 and low[0] == "f" and low[1:].isdigit() and 1 <= int(low[1:]) <= 24:
            out.append(low)
        elif len(p) == 1:
            out.append(low)
        else:
            raise ActionError(f"不認得的按鍵：{p}")
    if frozenset(out) in _BLOCKED_COMBOS:
        raise ActionError("這個組合鍵不允許（安全考量）")
    return out


# ---------------------------------------------------------------- 實際動手（pynput）
class PynputInput:
    """用 pynput 動滑鼠鍵盤。測試用 FakeInput 取代。"""

    def __init__(self):
        from pynput import keyboard, mouse  # 只有真的要動手時才載入
        self._kb = keyboard
        self._ms = mouse
        self.mouse = mouse.Controller()
        self.keys = keyboard.Controller()

    def _key(self, name: str):
        k = self._kb.Key
        table = {"enter": k.enter, "esc": k.esc, "tab": k.tab, "space": k.space,
                 "backspace": k.backspace, "delete": k.delete, "insert": getattr(k, "insert", k.delete),
                 "home": k.home, "end": k.end, "page_up": k.page_up, "page_down": k.page_down,
                 "up": k.up, "down": k.down, "left": k.left, "right": k.right,
                 "ctrl": k.ctrl, "shift": k.shift, "alt": k.alt, "cmd": k.cmd,
                 "caps_lock": k.caps_lock, "menu": getattr(k, "menu", k.alt),
                 "print_screen": getattr(k, "print_screen", k.esc)}
        if name in table:
            return table[name]
        if name.startswith("f") and name[1:].isdigit():
            return getattr(k, name)
        return name  # 單一字元

    def position(self) -> tuple[int, int]:
        x, y = self.mouse.position
        return int(x), int(y)

    def move(self, x: int, y: int) -> None:
        self.mouse.position = (int(x), int(y))

    def _btn(self, button: str):
        b = self._ms.Button
        return {"left": b.left, "right": b.right, "middle": b.middle}[button]

    def click(self, button: str = "left", count: int = 1) -> None:
        self.mouse.click(self._btn(button), count)

    def down(self, button: str = "left") -> None:
        self.mouse.press(self._btn(button))

    def up(self, button: str = "left") -> None:
        self.mouse.release(self._btn(button))

    def scroll(self, dx: int, dy: int) -> None:
        self.mouse.scroll(dx, dy)

    def press_keys(self, names: list[str]) -> None:
        keys = [self._key(n) for n in names]
        for k in keys:
            self.keys.press(k)
        for k in reversed(keys):
            self.keys.release(k)

    def hold(self, names: list[str], seconds: float) -> None:
        keys = [self._key(n) for n in names]
        for k in keys:
            self.keys.press(k)
        try:
            time.sleep(seconds)
        finally:
            for k in reversed(keys):
                self.keys.release(k)

    def mods_down(self, names: list[str]) -> None:
        for n in names:
            self.keys.press(self._key(n))

    def mods_up(self, names: list[str]) -> None:
        for n in reversed(names):
            self.keys.release(self._key(n))

    def type_text(self, text: str) -> None:
        self.keys.type(text)


# ---------------------------------------------------------------- 停止機制
@dataclass
class StopGuard:
    max_steps: int = 30
    max_minutes: float = 10.0
    stop: threading.Event = field(default_factory=threading.Event)
    started: float = field(default_factory=time.monotonic)
    steps: int = 0
    reason: str = ""

    def request(self, reason: str = "你按了停止") -> None:
        if not self.reason:
            self.reason = reason
        self.stop.set()

    def check(self) -> None:
        if self.stop.is_set():
            raise StopRequested(self.reason or "你按了停止")
        if self.max_minutes and time.monotonic() - self.started > self.max_minutes * 60:
            self.request(f"超過時間上限 {self.max_minutes:g} 分鐘，已停下")
            raise StopRequested(self.reason)

    def count_step(self) -> None:
        self.check()
        self.steps += 1
        if self.max_steps and self.steps > self.max_steps:
            self.request(f"動作超過上限 {self.max_steps} 個，已停下")
            raise StopRequested(self.reason)


# ---------------------------------------------------------------- 執行 Claude 的動作
@dataclass
class ActionResult:
    text: str = "OK"
    image_b64: str = ""
    media_type: str = ""
    is_error: bool = False

    @property
    def has_image(self) -> bool:
        return bool(self.image_b64)


class ActionExecutor:
    """執行 computer toolset 的 17 個動作（名稱與參數照官方定義）。

    capturer / inp 可以換成假的來測試。virtual_origin 是整個虛擬桌面的左上角
    （多螢幕時可能是負數），甩到那個角落就停。
    """

    TOOLS = ("screenshot", "zoom", "left_click", "right_click", "middle_click", "double_click",
             "triple_click", "left_click_drag", "mouse_move", "left_mouse_down", "left_mouse_up",
             "cursor_position", "scroll", "type", "key", "hold_key", "wait")

    def __init__(self, screen: ScreenRect, guard: StopGuard, capturer=None, inp=None,
                 virtual_origin: tuple[int, int] = (0, 0), settle: float = 0.25, sleep=time.sleep,
                 image_format: str = "PNG"):
        self.screen = screen
        self.guard = guard
        self.capturer = capturer or MssCapturer()
        self._inp = inp
        self.virtual_origin = virtual_origin
        self.settle = settle
        self.sleep = sleep
        self.image_format = image_format
        self._last_set: tuple[int, int] | None = None

    @property
    def inp(self):
        if self._inp is None:
            self._inp = PynputInput()
        return self._inp

    # ---- 保險絲：使用者把滑鼠甩到左上角
    def check_corner(self) -> None:
        try:
            x, y = self.inp.position()
        except Exception:
            return
        ox, oy = self.virtual_origin
        if (x - ox) <= CORNER and (y - oy) <= CORNER and (x, y) != self._last_set:
            self.guard.request("你把滑鼠移到左上角，已停下")
            raise StopRequested(self.guard.reason)

    # ---- 截圖
    def screenshot(self) -> ActionResult:
        s = self.screen
        img = self.capturer.grab(s.left, s.top, s.width, s.height)
        w, h = s.shot_size
        if img.size != (w, h):
            img = img.resize((w, h))
        b64, mt = image_to_b64(img, self.image_format)
        return ActionResult(text="", image_b64=b64, media_type=mt)

    def zoom(self, region) -> ActionResult:
        left, top, w, h = self.screen.region_to_screen(region)
        img = self.capturer.grab(left, top, w, h)
        m = max(img.size)
        if m > SHOT_LONG_EDGE:
            r = SHOT_LONG_EDGE / m
            img = img.resize((max(1, round(img.width * r)), max(1, round(img.height * r))))
        b64, mt = image_to_b64(img, self.image_format)
        return ActionResult(text="", image_b64=b64, media_type=mt)

    # ---- 共用
    def _move_to(self, coord) -> None:
        if coord is None:
            return
        if not isinstance(coord, (list, tuple)) or len(coord) != 2:
            raise ActionError("coordinate 要是 [x, y]")
        px, py = self.screen.to_screen(*coord)
        self.inp.move(px, py)
        self._last_set = (px, py)

    def _with_mods(self, text, fn) -> None:
        mods = parse_keys(text) if text else []
        bad = [m for m in mods if m not in _MODS]
        if bad:
            raise ActionError(f"text 只能放修飾鍵（ctrl/shift/alt/super）：{bad}")
        if mods:
            self.inp.mods_down(mods)
        try:
            fn()
        finally:
            if mods:
                self.inp.mods_up(mods)

    def _sleep_checked(self, seconds: float) -> None:
        end = time.monotonic() + max(0.0, seconds)
        while True:
            self.guard.check()
            left = end - time.monotonic()
            if left <= 0:
                return
            self.sleep(min(0.2, left))

    # ---- 主入口
    def run(self, name: str, args: dict | None) -> ActionResult:
        """執行一個動作。StopRequested 往外丟；動作錯誤回傳 is_error 的結果。"""
        args = args or {}
        self.guard.count_step()
        if name not in ("screenshot", "zoom", "cursor_position", "wait"):
            self.check_corner()
        try:
            res = self._dispatch(name, args)
        except (StopRequested, KeyboardInterrupt):
            raise
        except ActionError as e:
            return ActionResult(text=f"Error: {e}", is_error=True)
        except Exception as e:  # 驅動或系統錯誤
            return ActionResult(text=f"Error: {type(e).__name__}: {e}", is_error=True)
        if name not in ("screenshot", "zoom", "cursor_position", "wait") and self.settle:
            self.sleep(self.settle)
        return res

    def _dispatch(self, name: str, a: dict) -> ActionResult:
        if name == "screenshot":
            return self.screenshot()
        if name == "zoom":
            return self.zoom(a.get("region"))
        if name in ("left_click", "right_click", "middle_click", "double_click", "triple_click"):
            button = {"right_click": "right", "middle_click": "middle"}.get(name, "left")
            count = {"double_click": 2, "triple_click": 3}.get(name, 1)
            self._move_to(a.get("coordinate"))
            self._with_mods(a.get("text"), lambda: self.inp.click(button, count))
            return ActionResult()
        if name == "mouse_move":
            if a.get("coordinate") is None:
                raise ActionError("mouse_move 需要 coordinate")
            self._move_to(a.get("coordinate"))
            return ActionResult()
        if name == "left_click_drag":
            if a.get("start_coordinate") is None or a.get("coordinate") is None:
                raise ActionError("left_click_drag 需要 start_coordinate 和 coordinate")
            self._move_to(a["start_coordinate"])
            self.inp.down("left")
            try:
                self.sleep(0.1)
                self._move_to(a["coordinate"])
                self.sleep(0.1)
            finally:
                self.inp.up("left")
            return ActionResult()
        if name == "left_mouse_down":
            self._move_to(a.get("coordinate"))
            self.inp.down("left")
            return ActionResult()
        if name == "left_mouse_up":
            self._move_to(a.get("coordinate"))
            self.inp.up("left")
            return ActionResult()
        if name == "cursor_position":
            x, y = self.screen.to_shot(*self.inp.position())
            return ActionResult(text=f"X={x},Y={y}")
        if name == "scroll":
            direction = str(a.get("scroll_direction", "down")).lower()
            amount = int(a.get("scroll_amount", 3) or 3)
            amount = max(1, min(amount, 30))
            dx, dy = {"up": (0, amount), "down": (0, -amount),
                      "left": (-amount, 0), "right": (amount, 0)}.get(direction, (None, None))
            if dx is None:
                raise ActionError(f"scroll_direction 不認得：{direction}")
            self._move_to(a.get("coordinate"))
            self._with_mods(a.get("text"), lambda: self.inp.scroll(dx, dy))
            return ActionResult()
        if name == "type":
            text = str(a.get("text", ""))
            for i in range(0, len(text), TYPE_CHUNK):
                self.guard.check()
                self.inp.type_text(text[i:i + TYPE_CHUNK])
            return ActionResult()
        if name == "key":
            names = parse_keys(a.get("text", ""))
            repeat = max(1, min(int(a.get("repeat", 1) or 1), 50))
            for _ in range(repeat):
                self.guard.check()
                self.inp.press_keys(names)
            return ActionResult()
        if name == "hold_key":
            names = parse_keys(a.get("text", ""))
            secs = max(0.0, min(float(a.get("duration", 0.5) or 0.5), 10.0))
            self.inp.hold(names, secs)
            return ActionResult()
        if name == "wait":
            self._sleep_checked(max(0.0, min(float(a.get("duration", 1) or 1), 30.0)))
            return ActionResult()
        raise ActionError(f"不認得的動作：{name}")


def run_batch(executor: ActionExecutor, calls: list[tuple[str, dict]],
              run_other=None, before=None) -> list[ActionResult]:
    """照順序執行同一回合的多個動作；第一個失敗之後的全部回 HALT_TEXT（官方規則）。

    run_other(name, args) 處理不是 computer 的自訂工具（Excel、回報進度）；
    回傳 None 表示它不認得。StopRequested 直接往外丟。
    """
    out: list[ActionResult] = []
    failed = False
    for name, args in calls:
        if failed:
            out.append(ActionResult(text=HALT_TEXT, is_error=True))
            continue
        if name in ActionExecutor.TOOLS:
            if before is not None:
                before(executor.guard.steps + 1, name)
            r = executor.run(name, args)
        elif run_other is not None:
            r = run_other(name, args)
            if r is None:
                r = ActionResult(text=f"Error: 不認得的工具 {name}", is_error=True)
        else:
            r = ActionResult(text=f"Error: 不認得的工具 {name}", is_error=True)
        out.append(r)
        failed = failed or r.is_error
    return out


# ---------------------------------------------------------------- 假的（測試用）
class FakeInput:
    def __init__(self, pos=(500, 500)):
        self.pos = tuple(pos)
        self.log: list[tuple] = []

    def position(self):
        return self.pos

    def move(self, x, y):
        self.pos = (x, y)
        self.log.append(("move", x, y))

    def click(self, button="left", count=1):
        self.log.append(("click", button, count))

    def down(self, button="left"):
        self.log.append(("down", button))

    def up(self, button="left"):
        self.log.append(("up", button))

    def scroll(self, dx, dy):
        self.log.append(("scroll", dx, dy))

    def press_keys(self, names):
        self.log.append(("keys", tuple(names)))

    def hold(self, names, seconds):
        self.log.append(("hold", tuple(names), seconds))

    def mods_down(self, names):
        self.log.append(("mods_down", tuple(names)))

    def mods_up(self, names):
        self.log.append(("mods_up", tuple(names)))

    def type_text(self, text):
        self.log.append(("type", text))


class FakeCapturer:
    def __init__(self, color=(200, 200, 200)):
        self.color = color
        self.calls: list[tuple] = []

    def grab(self, left, top, width, height):
        from PIL import Image
        self.calls.append((left, top, width, height))
        return Image.new("RGB", (int(width), int(height)), self.color)
