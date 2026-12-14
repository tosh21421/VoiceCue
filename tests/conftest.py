import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pytest  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    return app


@pytest.fixture
def make_pptx(tmp_path):
    def _make(width_in=13.333, height_in=7.5):
        from pptx import Presentation
        from pptx.util import Inches, Pt
        prs = Presentation()
        prs.slide_width, prs.slide_height = Inches(width_in), Inches(height_in)
        layout = prs.slide_layouts[6]
        for n in range(3):
            s = prs.slides.add_slide(layout)
            tb = s.shapes.add_textbox(Inches(0.5), Inches(0.3), Inches(8), Inches(1))
            tb.text_frame.text = f"第{n + 1}頁 標題：溫室監測系統"
            box = s.shapes.add_textbox(Inches(width_in * 0.7), Inches(height_in * 0.05),
                                       Inches(width_in * 0.26), Inches(height_in * 0.25))
            box.name = "右上說明"
            box.text_frame.text = "ESP32 + LoRa 控制 12 個感測節點"
            box.text_frame.paragraphs[0].runs[0].font.size = Pt(18)
            s.notes_slide.notes_text_frame.text = f"備忘稿 {n + 1}：強調灌溉節水率"
        p = tmp_path / "deck.pptx"
        prs.save(p)
        return p
    return _make


@pytest.fixture(autouse=True)
def _no_real_claude_cli(request, monkeypatch):
    """預設大腦是本機 claude -p；Qt 測試啟動時別真的去叫這台機器上的 claude（測 CLI 的檔案自己用假程式）。"""
    if request.module.__name__.endswith("test_cli"):
        return
    from voicecue import cli_brain
    monkeypatch.setattr(cli_brain.ClaudeCliBrain, "prewarm", lambda self, deck: None)
