#!/usr/bin/env python3
"""Pure-Python headless 1-page Daily Report generator (PDF + PPTX + WeChat summary).

Aligned with advisor meeting requirements and Q7A / Q13A:
- Zero GUI, browser, or LaTeX dependencies (runs identically on Windows & headless Linux)
- Emits a strict 1-page 16:9 PDF (reportlab), 1-slide 16:9 PPTX (python-pptx),
  and a fixed 4-part 3-5 sentence WeChat summary text file.
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
from typing import Any

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Inches, Pt
from reportlab.lib import colors
from reportlab.lib.pagesizes import landscape
from reportlab.lib.units import inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas


def _register_cjk_font() -> str:
    """Register a usable CJK font on Windows or Linux; fall back to built-in CID font."""
    candidates = [
        ("ArisCJK", Path(r"C:\Windows\Fonts\msyh.ttc"), 0),
        ("ArisCJK", Path(r"C:\Windows\Fonts\simhei.ttf"), None),
        ("ArisCJK", Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"), 0),
        ("ArisCJK", Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"), 0),
    ]
    for name, path, sub_idx in candidates:
        if path.is_file():
            try:
                if sub_idx is not None:
                    pdfmetrics.registerFont(TTFont(name, str(path), subfontIndex=sub_idx))
                else:
                    pdfmetrics.registerFont(TTFont(name, str(path)))
                return name
            except Exception:
                continue
    # ReportLab built-in CJK CID font (always available, zero system fonts required)
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    return "STSong-Light"


def _wrap_text(text: str, max_chars: int) -> list[str]:
    lines: list[str] = []
    for para in text.splitlines():
        para = para.strip()
        if not para:
            continue
        buf = ""
        width = 0.0
        for ch in para:
            w = 1.0 if ord(ch) > 127 else 0.55
            if width + w > max_chars and buf:
                lines.append(buf)
                buf = ch
                width = w
            else:
                buf += ch
                width += w
        if buf:
            lines.append(buf)
    return lines


def build_wechat_summary(payload: dict[str, Any]) -> str:
    today = payload.get("date") or date.today().isoformat()
    study = payload.get("study_name", "二维钝体绕流课题")
    done_txt = "；".join(payload.get("accomplishments", ["推进当前阶段任务"])[:2])
    issue_txt = "；".join(payload.get("issues", ["暂无阻塞性异常"])[:2])
    resolved_txt = payload.get("resolved", "已完成本轮自检并记录证据路径")
    next_txt = "；".join(payload.get("next_plan", ["按计划推进下一阶段验证"])[:2])
    return (
        f"【每日科研进展 | {today} | {study}】\n"
        f"1. 今日完成：{done_txt}。\n"
        f"2. 遇到问题：{issue_txt}。\n"
        f"3. 解决情况：{resolved_txt}。\n"
        f"4. 明日计划：{next_txt}。\n"
    )


def render_pdf(payload: dict[str, Any], out_pdf: Path, figure_path: Path | None = None) -> Path:
    font_name = _register_cjk_font()
    page_w, page_h = 13.333 * inch, 7.5 * inch  # Strict 16:9 single page
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(out_pdf), pagesize=(page_w, page_h))

    # Background & outer frame
    c.setFillColor(colors.HexColor("#F8FAFC"))
    c.rect(0, 0, page_w, page_h, fill=1, stroke=0)

    # Header bar
    c.setFillColor(colors.HexColor("#0F172A"))
    c.roundRect(0.35 * inch, page_h - 1.15 * inch, page_w - 0.7 * inch, 0.85 * inch, 8, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont(font_name, 17)
    title = f"{payload.get('study_name', 'ARIS-CFD 每日科研汇报')} · 每日进展单页"
    c.drawString(0.55 * inch, page_h - 0.68 * inch, title)
    c.setFont(font_name, 10)
    subtitle = (
        f"日期: {payload.get('date', date.today().isoformat())}   |   "
        f"当前阶段: {payload.get('stage', 'W1.5 V&V')}   |   "
        f"协议哈希: {str(payload.get('protocol_sha256', 'UNFROZEN'))[:12]}   |   "
        f"科学门禁: {payload.get('scientific_status', 'IN_PROGRESS')}"
    )
    c.setFillColor(colors.HexColor("#CBD5E1"))
    c.drawString(0.55 * inch, page_h - 0.98 * inch, subtitle)

    # KPI strip (4 boxes)
    kpis = payload.get("kpis", [
        {"label": "G0-G5 门禁", "value": payload.get("scientific_status", "PENDING")},
        {"label": "已完成工况", "value": str(payload.get("completed_cases", 0))},
        {"label": "计算后端", "value": str(payload.get("backend", "local-cpu"))},
        {"label": "关键指标", "value": str(payload.get("key_metric", "待验证"))},
    ])[:4]
    kpi_y = page_h - 2.05 * inch
    kpi_gap = 0.18 * inch
    kpi_w = (page_w - 0.7 * inch - 3 * kpi_gap) / 4.0
    for idx, item in enumerate(kpis):
        kx = 0.35 * inch + idx * (kpi_w + kpi_gap)
        c.setFillColor(colors.white)
        c.setStrokeColor(colors.HexColor("#CBD5E1"))
        c.roundRect(kx, kpi_y, kpi_w, 0.75 * inch, 6, fill=1, stroke=1)
        c.setFillColor(colors.HexColor("#475569"))
        c.setFont(font_name, 9)
        c.drawString(kx + 0.14 * inch, kpi_y + 0.50 * inch, str(item["label"]))
        c.setFillColor(colors.HexColor("#0F172A"))
        c.setFont(font_name, 13)
        c.drawString(kx + 0.14 * inch, kpi_y + 0.18 * inch, str(item["value"])[:24])

    # Main 2-column body: Left (Figure card), Right (3 structured status cards)
    body_top = kpi_y - 0.2 * inch
    body_bottom = 0.55 * inch
    body_h = body_top - body_bottom
    left_w = 6.1 * inch
    right_x = 0.35 * inch + left_w + 0.22 * inch
    right_w = page_w - 0.35 * inch - right_x

    # Left Figure card
    c.setFillColor(colors.white)
    c.setStrokeColor(colors.HexColor("#CBD5E1"))
    c.roundRect(0.35 * inch, body_bottom, left_w, body_h, 8, fill=1, stroke=1)
    c.setFillColor(colors.HexColor("#0F172A"))
    c.setFont(font_name, 11)
    c.drawString(0.55 * inch, body_top - 0.32 * inch, payload.get("figure_title", "关键进展图 / 验证曲线"))
    if figure_path is not None and figure_path.is_file():
        c.drawImage(
            str(figure_path),
            0.50 * inch,
            body_bottom + 0.38 * inch,
            width=left_w - 0.30 * inch,
            height=body_h - 0.85 * inch,
            preserveAspectRatio=True,
            anchor="c",
        )
    else:
        c.setFillColor(colors.HexColor("#94A3B8"))
        c.setFont(font_name, 11)
        c.drawCentredString(0.35 * inch + left_w / 2.0, body_bottom + body_h / 2.0, "[当日暂无新增图像，见右侧文字摘要]")
    c.setFillColor(colors.HexColor("#64748B"))
    c.setFont(font_name, 8.5)
    c.drawString(0.55 * inch, body_bottom + 0.14 * inch, str(payload.get("figure_caption", ""))[:72])

    # Right 3 stacked cards
    sections = [
        ("昨日与今日成果", payload.get("accomplishments", []), "#0F766E"),
        ("遇到问题与风险", payload.get("issues", []), "#B45309"),
        ("明日 AI 调教与推进计划", payload.get("next_plan", []), "#1D4ED8"),
    ]
    card_gap = 0.16 * inch
    card_h = (body_h - 2 * card_gap) / 3.0
    for s_idx, (heading, bullets, accent_hex) in enumerate(sections):
        cy = body_top - (s_idx + 1) * card_h - s_idx * card_gap
        c.setFillColor(colors.white)
        c.setStrokeColor(colors.HexColor("#CBD5E1"))
        c.roundRect(right_x, cy, right_w, card_h, 8, fill=1, stroke=1)
        c.setFillColor(colors.HexColor(accent_hex))
        c.rect(right_x, cy + card_h - 0.06 * inch, right_w, 0.06 * inch, fill=1, stroke=0)
        c.setFont(font_name, 11)
        c.drawString(right_x + 0.18 * inch, cy + card_h - 0.30 * inch, heading)
        c.setFillColor(colors.HexColor("#1E293B"))
        c.setFont(font_name, 9.5)
        text_y = cy + card_h - 0.54 * inch
        for bullet in bullets[:4]:
            for wrapped in _wrap_text(f"• {bullet}", max_chars=36)[:2]:
                if text_y < cy + 0.12 * inch:
                    break
                c.drawString(right_x + 0.18 * inch, text_y, wrapped)
                text_y -= 0.21 * inch

    # Footer
    c.setFillColor(colors.HexColor("#64748B"))
    c.setFont(font_name, 8)
    c.drawString(0.35 * inch, 0.25 * inch, "ARIS-CFD 自动化科研汇报 · 严禁混入未通过 G0–G5 门禁的未验证数值宣称")
    c.drawRightString(page_w - 0.35 * inch, 0.25 * inch, "Page 1 / 1")

    c.showPage()
    c.save()
    return out_pdf


def render_pptx(payload: dict[str, Any], out_pptx: Path, figure_path: Path | None = None) -> Path:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    slide = prs.slides.add_slide(prs.slide_layouts[6])  # blank

    # Header
    hdr = slide.shapes.add_textbox(Inches(0.4), Inches(0.25), Inches(12.5), Inches(0.85))
    tf = hdr.text_frame
    tf.word_wrap = True
    p0 = tf.paragraphs[0]
    p0.text = f"{payload.get('study_name', 'ARIS-CFD 每日科研汇报')} · 每日进展单页 ({payload.get('date', date.today().isoformat())})"
    p0.font.size = Pt(20)
    p0.font.bold = True
    p0.font.color.rgb = RGBColor(15, 23, 42)
    p1 = tf.add_paragraph()
    p1.text = (
        f"阶段: {payload.get('stage', 'W1.5 V&V')}  |  "
        f"科学门禁: {payload.get('scientific_status', 'IN_PROGRESS')}  |  "
        f"协议哈希: {str(payload.get('protocol_sha256', 'UNFROZEN'))[:12]}"
    )
    p1.font.size = Pt(11)
    p1.font.color.rgb = RGBColor(71, 85, 105)

    # Left Figure
    if figure_path is not None and figure_path.is_file():
        slide.shapes.add_picture(str(figure_path), Inches(0.4), Inches(1.25), width=Inches(6.2))
    else:
        ph = slide.shapes.add_textbox(Inches(0.4), Inches(3.2), Inches(6.0), Inches(1.0))
        ph.text_frame.paragraphs[0].text = "[当日暂无新增图像]"

    # Right 3 Sections
    right_box = slide.shapes.add_textbox(Inches(6.85), Inches(1.2), Inches(6.05), Inches(5.9))
    rtf = right_box.text_frame
    rtf.word_wrap = True
    first = True
    for heading, key in (
        ("一、昨日与今日成果", "accomplishments"),
        ("二、遇到问题与风险", "issues"),
        ("三、明日 AI 调教与推进计划", "next_plan"),
    ):
        hp = rtf.paragraphs[0] if first else rtf.add_paragraph()
        first = False
        hp.text = heading
        hp.font.size = Pt(14)
        hp.font.bold = True
        hp.font.color.rgb = RGBColor(15, 23, 42)
        for item in payload.get(key, ["（无）"])[:4]:
            bp = rtf.add_paragraph()
            bp.text = f"• {item}"
            bp.font.size = Pt(11.5)
            bp.font.color.rgb = RGBColor(30, 41, 59)

    out_pptx.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out_pptx))
    return out_pptx


def generate_daily_bundle(payload: dict[str, Any], out_dir: Path, figure_path: Path | None = None) -> dict[str, Path]:
    day = str(payload.get("date") or date.today().isoformat())
    out_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = render_pdf(payload, out_dir / f"daily_{day}.pdf", figure_path=figure_path)
    pptx_path = render_pptx(payload, out_dir / f"daily_{day}.pptx", figure_path=figure_path)
    txt_path = out_dir / f"wechat_summary_{day}.txt"
    txt_path.write_text(build_wechat_summary(payload), encoding="utf-8")
    return {"pdf": pdf_path, "pptx": pptx_path, "wechat_txt": txt_path}


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate strict 1-page PDF + PPTX + WeChat daily report.")
    ap.add_argument("--input", type=Path, required=True, help="JSON payload describing daily progress")
    ap.add_argument("--out-dir", type=Path, required=True, help="Output directory (e.g. reports/daily)")
    ap.add_argument("--figure", type=Path, default=None, help="Optional PNG/JPG figure to embed")
    args = ap.parse_args()

    payload = json.loads(args.input.read_text(encoding="utf-8-sig"))
    outputs = generate_daily_bundle(payload, args.out_dir, figure_path=args.figure)
    print(json.dumps({k: str(v) for k, v in outputs.items()}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
