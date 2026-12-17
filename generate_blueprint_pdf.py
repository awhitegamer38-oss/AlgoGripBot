from pathlib import Path
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, HRFlowable

base_dir = Path(__file__).parent
txt_path = base_dir / "INTHRIAL_ALGO_STRATEGY_BLUEPRINT.txt"
pdf_path = base_dir / "INTHRIAL_ALGO_STRATEGY_BLUEPRINT.pdf"

content = txt_path.read_text(encoding="utf-8")
lines = content.splitlines()

doc = SimpleDocTemplate(
    str(pdf_path),
    pagesize=A4,
    rightMargin=40,
    leftMargin=40,
    topMargin=40,
    bottomMargin=40,
    title="INTHRIAL ALGO GRIP - Strategy & Operating Manual"
)

styles = getSampleStyleSheet()
title_style = ParagraphStyle(
    "TitleCustom",
    parent=styles["Heading1"],
    fontName="Helvetica-Bold",
    fontSize=15,
    textColor=colors.HexColor("#0284c7"),
    spaceAfter=6,
    alignment=1
)
subtitle_style = ParagraphStyle(
    "SubtitleCustom",
    parent=styles["Normal"],
    fontName="Helvetica-Bold",
    fontSize=10,
    textColor=colors.HexColor("#475569"),
    spaceAfter=14,
    alignment=1
)
section_style = ParagraphStyle(
    "SectionCustom",
    parent=styles["Heading2"],
    fontName="Helvetica-Bold",
    fontSize=11.5,
    textColor=colors.HexColor("#0f172a"),
    spaceBefore=12,
    spaceAfter=4
)
body_style = ParagraphStyle(
    "BodyCustom",
    parent=styles["Normal"],
    fontName="Helvetica",
    fontSize=9.8,
    leading=14,
    textColor=colors.HexColor("#1e293b"),
    spaceAfter=3
)
bullet_style = ParagraphStyle(
    "BulletCustom",
    parent=body_style,
    leftIndent=14,
    firstLineIndent=-8,
    spaceAfter=2.5
)

story = []

def esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

i = 0
while i < len(lines):
    line = lines[i].strip()
    if not line or set(line) <= set("=-"):
        i += 1
        continue

    if "INTHRIAL ALGO GRIP — COMPLETE STRATEGY" in line:
        story.append(Paragraph(esc(line), title_style))
    elif "Automated Delivery Swing Trading Engine" in line:
        story.append(Paragraph(esc(line), subtitle_style))
        story.append(HRFlowable(width="100%", thickness=1.5, color=colors.HexColor("#0284c7"), spaceAfter=10))
    elif len(line) > 3 and line[0].isdigit() and ". " in line[:5]:
        story.append(Paragraph(esc(line), section_style))
        story.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#cbd5e1"), spaceAfter=6))
    elif line.startswith("- ") or line.startswith("* "):
        clean = line[2:].strip()
        story.append(Paragraph(f"• {esc(clean)}", bullet_style))
    else:
        story.append(Paragraph(esc(line), body_style))
    i += 1

doc.build(story)
print(f"PDF generated successfully: {pdf_path} ({pdf_path.stat().st_size} bytes)")
