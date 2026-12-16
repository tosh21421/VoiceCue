"""聽講者那一句話，判斷要不要「查資料夾」「上網找」、誰先誰後。

例：
- 「幫我在資料夾內搜尋相關內容」 → 只查資料夾
- 「幫我在資料夾內搜尋相關內容，沒有再去網路上找」 → 先查資料夾，不管有沒有找到都講狀況，再上網補
- 「上網查一下這個」 → 只上網
- 「先上網找，再看資料夾有沒有」 → 先網路再資料夾
- 說出某個已設定資料夾的名字（例如「在年度報告資料夾找」）→ 只查那一個
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

FOLDER_WORDS = ("資料夾", "本機", "電腦裡", "我的資料", "檔案裡", "文件裡", "知識庫", "我的檔案")
# 只認「上網找」這類說法；單講「網路」可能是簡報主題（例如神經網路），不算
WEB_WORDS = ("上網", "網路上", "網上", "去網路", "查網路", "找網路", "網路查", "網路找", "網路搜", "從網路",
             "google", "谷歌", "線上查", "線上找", "搜尋引擎", "網頁上")
NO_WEB = ("不要上網", "別上網", "不用上網", "不要網路", "不用網路", "只在資料夾", "只找資料夾", "只查資料夾", "不要查網路")
NO_FOLDER = ("不要查資料夾", "不用查資料夾", "不用資料夾", "只上網", "只查網路", "只找網路")
FALLBACK = ("沒有再", "找不到再", "沒找到再", "沒有的話", "找不到的話", "沒找到的話", "不夠再", "不夠的話", "沒有就")
# 問「資料夾裡有什麼」「哪個檔在講 X」：要看整個資料夾的目錄，而不是只找幾段（1.1.0）
OVERVIEW_WORDS = ("資料夾裡有什麼", "資料夾有什麼", "資料夾裡面有什麼", "資料夾在講什麼", "資料夾的內容", "資料夾內容",
                  "有哪些檔", "有什麼檔", "有幾個檔", "哪些檔", "哪個檔", "哪一個檔", "哪份", "哪一份", "哪些文件",
                  "哪個文件", "哪一個文件", "檔案清單", "檔案列表", "資料夾目錄", "整理一下資料夾", "資料夾概要",
                  "資料夾總覽", "有哪些資料")
WEB_FIRST = ("先上網", "先網路", "先查網路", "先找網路", "先去網路", "先google", "先谷歌")


@dataclass
class SearchIntent:
    folder: bool = False
    web: bool = False
    order: str = "folder_first"            # folder_first / web_first
    report_folder_status: bool = False     # 「沒有再上網」：先講資料夾找到什麼（或沒找到）
    folder_names: list[str] = field(default_factory=list)   # 指定只查哪幾個資料夾（完整路徑）；空 = 全部
    explicit: bool = False                 # 講者有明講要查
    overview: bool = False                 # 問資料夾裡有什麼／哪個檔在講什麼：交給大腦看資料夾目錄

    @property
    def any(self) -> bool:
        return self.folder or self.web

    def describe(self) -> str:
        if self.folder and self.web:
            return "先查資料夾再上網" if self.order == "folder_first" else "先上網再查資料夾"
        if self.folder:
            return "看資料夾目錄" if self.overview else "查資料夾"
        if self.web:
            return "上網查"
        return ""


def _has(text: str, words) -> bool:
    return any(w in text for w in words)


def parse_search(text: str, kb_folders: list[str] | None = None, kb_always: bool = False) -> SearchIntent:
    t = re.sub(r"\s+", "", text.lower())
    kb_folders = kb_folders or []
    it = SearchIntent()

    named = []
    for f in kb_folders:
        base = re.split(r"[\\/]", f.rstrip("\\/"))[-1].lower()
        if base and len(base) >= 2 and base.replace(" ", "") in t:
            named.append(f)
    if named:
        it.folder_names = named

    overview = _has(t, OVERVIEW_WORDS)
    want_folder = _has(t, FOLDER_WORDS) or bool(named) or (overview and bool(kb_folders))
    want_web = _has(t, WEB_WORDS)
    if _has(t, NO_WEB):
        want_web = False
        want_folder = True
    if _has(t, NO_FOLDER):
        want_folder = False
        want_web = True

    it.explicit = want_folder or want_web
    it.folder = want_folder or (kb_always and bool(kb_folders) and not _has(t, NO_FOLDER))
    it.web = want_web
    it.overview = overview and it.folder
    if it.folder and it.web:
        if _has(t, WEB_FIRST):
            it.order = "web_first"
        else:
            it.order = "folder_first"
            # 「沒有再上網」或單純同時提到：都先講資料夾的結果
            it.report_folder_status = True
    elif it.folder and it.explicit:
        it.report_folder_status = True
    return it
