"""全域熱鍵（pynput）：就算焦點在瀏覽器的 Google 簡報上也收得到。

熱鍵寫法：小寫，用 + 連接，例如 "f8"、"shift+f9"、"ctrl+shift+up"。
注意：熱鍵不會被攔下來，按鍵仍然會傳給簡報，所以預設用簡報不用的 F8 / F9。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

MODS = {"ctrl", "shift", "alt", "cmd"}
_MOD_ALIASES = {
    "ctrl_l": "ctrl", "ctrl_r": "ctrl", "control": "ctrl",
    "shift_l": "shift", "shift_r": "shift",
    "alt_l": "alt", "alt_r": "alt", "alt_gr": "alt",
    "cmd_l": "cmd", "cmd_r": "cmd", "win": "cmd",
}


@dataclass(frozen=True)
class Combo:
    mods: frozenset
    key: str


def parse_combo(text: str) -> Combo:
    parts = [p.strip().lower() for p in (text or "").split("+") if p.strip()]
    if not parts:
        raise ValueError("熱鍵是空的")
    mods = frozenset(_MOD_ALIASES.get(p, p) for p in parts[:-1])
    bad = [m for m in mods if m not in MODS]
    if bad:
        raise ValueError(f"不認得的修飾鍵：{bad}")
    key = _MOD_ALIASES.get(parts[-1], parts[-1])
    return Combo(mods=mods, key=key)


def key_name(key) -> str:
    """把 pynput 的 key 物件轉成字串名稱。"""
    name = getattr(key, "name", None)
    if name:
        return _MOD_ALIASES.get(name, name)
    char = getattr(key, "char", None)
    vk = getattr(key, "vk", None)
    if vk is not None and (0x41 <= vk <= 0x5A or 0x30 <= vk <= 0x39):
        return chr(vk).lower()
    if char:
        return char.lower()
    return f"vk{vk}"


class HotkeyMatcher:
    """純邏輯，不依賴 pynput，方便測試。"""

    def __init__(self, bindings: dict[str, str], on_action: Callable[[str], None],
                 hold_action: str = "talk"):
        self.combos = {name: parse_combo(txt) for name, txt in bindings.items() if txt}
        self.on_action = on_action
        self.hold_action = hold_action
        self.mods_down: set[str] = set()
        self.keys_down: set[str] = set()
        self.holding = False

    def press(self, name: str) -> None:
        if name in MODS:
            self.mods_down.add(name)
            return
        repeat = name in self.keys_down
        self.keys_down.add(name)
        for action, combo in self.combos.items():
            if combo.key == name and combo.mods == frozenset(self.mods_down):
                if action == self.hold_action:
                    if not self.holding:
                        self.holding = True
                        self.on_action(action + "_down")
                elif not repeat:
                    self.on_action(action)
                return

    def release(self, name: str) -> None:
        if name in MODS:
            self.mods_down.discard(name)
            return
        self.keys_down.discard(name)
        hold = self.combos.get(self.hold_action)
        if self.holding and hold and hold.key == name:
            self.holding = False
            self.on_action(self.hold_action + "_up")


class GlobalHotkeys:
    def __init__(self, bindings: dict[str, str], on_action: Callable[[str], None]):
        self.matcher = HotkeyMatcher(bindings, on_action)
        self.listener = None

    def start(self) -> None:
        from pynput import keyboard
        self.listener = keyboard.Listener(
            on_press=lambda k: self.matcher.press(key_name(k)),
            on_release=lambda k: self.matcher.release(key_name(k)))
        self.listener.daemon = True
        self.listener.start()

    def stop(self) -> None:
        if self.listener is not None:
            self.listener.stop()
            self.listener = None
