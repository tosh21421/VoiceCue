"""給模型的指示文字。內容固定不變，才吃得到快取（開講前預熱的那份）。"""
from __future__ import annotations

SYSTEM_RULES = """你是簡報現場的「補充小幫手」。講者正在投影簡報，按鍵對你說一句話，要你替畫面上某一塊補充說明。你的回覆會直接疊在投影幕上給觀眾看。

規則：
1. 只根據下面提供的簡報內容、備忘稿和附上的螢幕截圖回答；如果另外附了「資料夾找到的段落」或講者要你上網查，也可以用那些內容，並在該重點後面註明（來源：檔名或網站名）。沒有根據、或你不確定的地方，就寫「（此點不確定）」，不要編造數字或名詞。
2. 一律用繁體中文（台灣用語）；專有名詞維持原文，例如 FPGA、API。
3. 要短，排版照講者訊息裡「這次的回覆風格」：
   - 條列：一個標題，加上最多 5 個重點，每個重點 25 個字以內，每個重點用「- 」開頭。
   - 口語：一個標題，接著 1 到 2 段口語短文，合計 120 字以內，像講者當場對觀眾解釋，句子完整、自然，不要用「- 」或編號條列。
   講者訊息裡如果有「講者的固定偏好」或「這次套用的技能」，在不違反本規則和格式的前提下照做（技能和偏好衝突時以技能為準）。
4. 回覆格式必須完全照下面，不要加其他前言或結語：

第一行：一行 JSON，標出講者指的是哪一頁、畫面哪一塊。
{"slide": 頁碼或 null, "area": [x, y, 寬, 高] 或 null, "box": [x, y, 寬, 高] 或 null}
area 是投影片在截圖裡實際顯示的範圍：全螢幕放映時大約是整張截圖；在簡報編輯畫面、瀏覽器或視窗裡時，只有中間放投影片的那一塊（不含工具列、縮圖列、分頁）。看不出投影片就填 null。
box 框住講者說的那一塊。講者說的「右上角」「左邊」等方位，指的是投影片上的方位，不是整個螢幕的角落。
area 和 box 都是相對於整張截圖的比例（0 到 1）；看不出來就填 null。
第二行開始：
# 標題
接著照回覆風格寫：條列就是「- 重點」一行一個；口語就是一兩段話。
"""

DECK_HEADER = "以下是整份簡報每一頁的文字、圖形位置（相對投影片的比例）和備忘稿：\n\n"
NO_DECK = "（講者沒有提供簡報檔，只能看截圖判斷。）"


def build_user_text(transcript: str, region_label: str | None, page_hint: int | None,
                    has_image: bool, sources=None, intent=None, web_available: bool = False,
                    kb_configured: bool = True, style: str = "bullets", style_note: str = "",
                    skill_name: str = "", skill_text: str = "", folder_map: str = "") -> str:
    """sources：資料夾搜尋結果（kb.Hit 清單）；intent：search_intent.SearchIntent；folder_map：資料夾目錄文字。"""
    lines = [f"講者剛剛說：「{transcript.strip()}」"]
    if region_label:
        lines.append(f"講者指的大概是投影片上「{region_label}」那一塊。")
    if page_hint:
        lines.append(f"目前很可能放到第 {page_hint} 頁（僅供參考，以截圖為準）。")
    if has_image:
        lines.append("附圖是投影幕目前的畫面截圖。")
    else:
        lines.append("（這次沒有附截圖。）")
    lines += _search_lines(sources, intent, web_available, kb_configured, folder_map)
    lines.append("這次的回覆風格：" + ("口語（一兩段話，不要條列）" if style == "spoken" else "條列"))
    if style_note:
        lines.append(f"講者的固定偏好：{style_note}")
    if skill_text:
        lines.append(f"這次套用的技能「{skill_name}」（只影響內容和口吻，第一行 JSON 和「# 標題」的格式照規則）：\n{skill_text}")
    lines.append("請照規定格式回覆。")
    return "\n".join(lines)


def _map_lines(folder_map: str, overview: bool, has_sources: bool) -> list[str]:
    out = ["以下是講者資料夾的目錄（每個檔的路徑、標題、小標、關鍵詞；有「摘要」的是事先請 AI 讀過寫的一句話，"
           "只是檔案內容的濃縮，不是原文）：", folder_map]
    if overview:
        out.append("講者想知道資料夾裡有什麼、或哪個檔在講他問的東西：根據目錄回答，點名相關的檔（寫檔名），"
                   "說明每個檔大概在講什麼。目錄看不出來的細節不要編，寫「要打開檔案才知道」。"
                   "用到目錄的地方註明（來源：資料夾目錄）。")
    elif not has_sources:
        out.append("關鍵字沒找到相關段落。如果從目錄看得出哪個檔可能有講到，就說「可能在某某檔」，並註明（來源：資料夾目錄，未讀全文）；"
                   "目錄也看不出來，第一句（或第一個重點）寫「資料夾裡沒找到相關內容」。")
    return out


def _search_lines(sources, intent, web_available: bool, kb_configured: bool, folder_map: str = "") -> list[str]:
    out: list[str] = []
    want_folder = bool(intent and intent.folder)
    want_web = bool(intent and intent.web)
    if not want_folder and not want_web:
        return out
    if want_folder:
        if not kb_configured:
            out.append("講者要你查他的資料夾，但還沒在設定裡指定資料夾。第一句（或第一個重點）寫「還沒指定要查的資料夾」。")
        elif folder_map and (getattr(intent, "overview", False) or not sources):
            if sources:
                out.append("以下是在資料夾裡用關鍵字找到的相關段落（可能有不相關的，自己判斷）：")
                for i, h in enumerate(sources, start=1):
                    snippet = " ".join(h.text.split())[:400]
                    out.append(f"[{i}] {h.name}（{h.where}）：{snippet}")
                out.append("用到這些段落的內容，後面註明（來源：檔名）。")
            out += _map_lines(folder_map, getattr(intent, "overview", False), bool(sources))
        elif sources:
            out.append("以下是在講者指定的資料夾裡，用關鍵字找到的相關段落（可能有不相關的，自己判斷，不相關就別用）：")
            for i, h in enumerate(sources, start=1):
                snippet = " ".join(h.text.split())[:600]
                out.append(f"[{i}] {h.name}（{h.where}）：{snippet}")
            out.append("用到這些段落的內容，後面註明（來源：檔名）。")
            if intent.report_folder_status:
                out.append("先寫資料夾裡找到了什麼；如果這些段落其實都跟問題無關，第一句（或第一個重點）寫「資料夾裡沒找到相關內容」。")
        else:
            out.append("講者要你查他的資料夾，但資料夾裡沒找到相關內容。第一句（或第一個重點）寫「資料夾裡沒找到相關內容」。")
    if want_web:
        if web_available:
            out.append("講者要你上網找：請先用網路搜尋工具查，查完再照格式回覆；搜尋之前不要輸出任何文字。"
                       "網路來的重點後面註明（來源：網站名稱）。")
            if want_folder:
                if intent.order == "web_first":
                    out.append("先寫網路找到的重點，再寫資料夾的。")
                else:
                    out.append("先寫資料夾的結果（有或沒有都要講），再寫網路找到的補充。")
                out.append("這次重點最多 6 個。")
        else:
            out.append("講者想上網找，但目前選的大腦不能上網。最後一句（或最後一個重點）寫「這個大腦不能上網，要上網請改用 Claude」。")
    return out


def user_text_for(req, has_image: bool, web_available: bool = False) -> str:
    if getattr(req, "prompt_override", None):
        return req.prompt_override
    return build_user_text(req.transcript, req.region_label, req.page_hint, has_image,
                           sources=req.sources, intent=req.intent, web_available=web_available,
                           kb_configured=req.kb_configured, style=getattr(req, "style", "bullets"),
                           style_note=getattr(req, "style_note", ""),
                           skill_name=getattr(req, "skill_name", ""), skill_text=getattr(req, "skill_text", ""),
                           folder_map=getattr(req, "folder_map", ""))


def keyword_prompt(transcript: str, region_label: str | None, context: str, has_image: bool,
                   folder_map: str = "") -> str:
    """講者只說「幫我在資料夾找相關內容」、沒講要找什麼時，先請模型看畫面挑搜尋關鍵詞。"""
    lines = ["這次不用照上面的回覆格式。",
             f"講者剛剛說：「{transcript.strip()}」，要你到他電腦的資料夾裡找相關資料。"]
    if region_label:
        lines.append(f"他指的是投影片上「{region_label}」那一塊。")
    if has_image:
        lines.append("附圖是目前的畫面截圖。")
    if context:
        lines.append(f"那一塊的簡報文字：{context}")
    if folder_map:
        lines.append("他的資料夾目錄（參考用：看哪個檔最可能有，優先挑那些檔的標題、小標、關鍵詞裡實際出現的詞）：\n" + folder_map)
    lines.append("請判斷他要找哪方面的資料，只輸出一行 3 到 6 個搜尋關鍵詞，用空白分開。"
                 "優先用畫面或簡報裡實際出現的專有名詞、數字、英文縮寫。不要輸出其他任何文字。")
    return "\n".join(lines)
