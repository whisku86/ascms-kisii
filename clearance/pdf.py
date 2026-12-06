"""Certificate layout (ReportLab). No Django imports, so it can be tested on its own."""
from io import BytesIO

from reportlab.graphics import renderPDF, renderSVG
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

ROYAL = HexColor("#003399")
ROYAL_DARK = HexColor("#002B7F")
GOLD = HexColor("#F4B400")
SKY_SOFT = HexColor("#E6F4FF")
INK = HexColor("#1E293B")
SLATE = HexColor("#475569")
LINE = HexColor("#E2E8F0")
GREEN = HexColor("#15803D")
GREEN_BG = HexColor("#DCFCE7")


def _qr_drawing(text, size):
    widget = QrCodeWidget(text, barLevel="M")
    x1, y1, x2, y2 = widget.getBounds()
    drawing = Drawing(size, size, transform=[size / (x2 - x1), 0, 0, size / (y2 - y1), 0, 0])
    drawing.add(widget)
    return drawing


def qr_svg(text, size=180):
    """Inline SVG QR code for authenticator enrolment."""
    svg = renderSVG.drawToString(_qr_drawing(text, size))
    return svg[svg.index("<svg"):]


def _fit(pdf, x, y, text, font, size, max_width, colour=INK):
    """Draw text, shrinking it until it fits."""
    while size > 6 and stringWidth(text, font, size) > max_width:
        size -= 0.5
    pdf.setFillColor(colour)
    pdf.setFont(font, size)
    pdf.drawString(x, y, text)


def build_certificate(data):
    buffer = BytesIO()
    width, height = A4
    pdf = canvas.Canvas(buffer, pagesize=A4)
    pdf.setTitle(f"Certificate of Student Clearance {data['certificate_id']}")
    pdf.setAuthor("Kisii University, Office of the Registrar")
    margin = 48
    content = width - 2 * margin

    # Royal blue header with gold rule
    pdf.setFillColor(ROYAL)
    pdf.rect(0, height - 112, width, 112, stroke=0, fill=1)
    pdf.setFillColor(GOLD)
    pdf.rect(0, height - 119, width, 7, stroke=0, fill=1)
    pdf.setFillColor(white)
    pdf.setFont("Helvetica-Bold", 25)
    pdf.drawString(margin, height - 58, "KISII UNIVERSITY")
    pdf.setFont("Helvetica", 11)
    pdf.drawString(margin, height - 80, "Office of the Registrar")
    pdf.setFillColor(GOLD)
    pdf.setFont("Helvetica-Bold", 10)
    pdf.drawRightString(width - margin, height - 80, data["certificate_id"])

    y = height - 170
    pdf.setFillColor(ROYAL_DARK)
    pdf.setFont("Helvetica-Bold", 22)
    pdf.drawString(margin, y, "Certificate of Student Clearance")
    pdf.setFillColor(SLATE)
    pdf.setFont("Helvetica", 11)
    pdf.drawString(margin, y - 34, "This is to certify that")
    _fit(pdf, margin, y - 68, data["student_name"], "Helvetica-Bold", 23, content, ROYAL)
    _fit(pdf, margin, y - 90, f"{data['reg_no']}  |  {data['programme']}", "Helvetica-Bold", 11, content)
    statement = (f"has fulfilled all university clearance requirements for {data['clearance_type'].lower()} "
                 f"in the {data['academic_year']} academic year.")
    _fit(pdf, margin, y - 113, statement, "Helvetica", 11, content)

    # Six approvals
    top = y - 140
    columns = (margin + 10, margin + 205, margin + 365)
    pdf.setFillColor(ROYAL)
    pdf.rect(margin, top - 22, content, 22, stroke=0, fill=1)
    pdf.setFillColor(white)
    pdf.setFont("Helvetica-Bold", 9)
    for x, heading in zip(columns, ("UNIT", "APPROVED BY", "DATE SIGNED")):
        pdf.drawString(x, top - 15, heading)
    row_top = top - 22
    for unit in data["units"]:
        pdf.setStrokeColor(LINE)
        pdf.line(margin, row_top - 30, margin + content, row_top - 30)
        _fit(pdf, columns[0], row_top - 14, unit["name"], "Helvetica-Bold", 9.5, 185)
        pdf.setFillColor(GREEN_BG)
        pdf.roundRect(columns[0], row_top - 27, 46, 10, 3, stroke=0, fill=1)
        pdf.setFillColor(GREEN)
        pdf.setFont("Helvetica-Bold", 7)
        pdf.drawString(columns[0] + 5, row_top - 24.5, "CLEARED")
        _fit(pdf, columns[1], row_top - 19, unit["officer"], "Helvetica", 9.5, 150)
        _fit(pdf, columns[2], row_top - 19, unit["date"], "Helvetica", 9, content - 370)
        row_top -= 30

    # Verification panel
    panel_y = 108
    pdf.setFillColor(SKY_SOFT)
    pdf.roundRect(margin, panel_y, content, 108, 8, stroke=0, fill=1)
    renderPDF.draw(_qr_drawing(data["verify_url"], 92), pdf, margin + content - 102, panel_y + 8)
    pdf.setFillColor(SLATE)
    pdf.setFont("Helvetica-Bold", 8)
    pdf.drawString(margin + 14, panel_y + 88, "PUBLIC VERIFICATION ID")
    pdf.setFillColor(ROYAL)
    pdf.setFont("Helvetica-Bold", 17)
    pdf.drawString(margin + 14, panel_y + 68, data["certificate_id"])
    _fit(pdf, margin + 14, panel_y + 46, f"Issued {data['issued_at']}  |  Application {data['application_ref']}",
         "Helvetica", 9, content - 130)
    _fit(pdf, margin + 14, panel_y + 28, f"Verify at {data['verify_url']}", "Helvetica", 8.5, content - 130)
    _fit(pdf, margin + 14, panel_y + 12, "Digitally signed. Editing this file invalidates the signature.",
         "Helvetica-Oblique", 8.5, content - 130, SLATE)

    pdf.setFillColor(GOLD)
    pdf.rect(0, 44, width, 5, stroke=0, fill=1)
    pdf.setFillColor(ROYAL_DARK)
    pdf.rect(0, 0, width, 44, stroke=0, fill=1)
    pdf.setFillColor(white)
    pdf.setFont("Helvetica", 8.5)
    pdf.drawCentredString(width / 2, 18, "Authorised digitally through the Automated Student Clearance "
                                         "Management System")

    if data.get("specimen"):
        pdf.saveState()
        pdf.translate(width / 2, height / 2)
        pdf.rotate(52)
        pdf.setFillColor(HexColor("#B91C1C"))
        pdf.setFillAlpha(0.14)
        pdf.setFont("Helvetica-Bold", 86)
        pdf.drawCentredString(0, 0, "SPECIMEN")
        pdf.setFont("Helvetica-Bold", 20)
        pdf.drawCentredString(0, -36, "NOT AN OFFICIAL DOCUMENT")
        pdf.restoreState()

    pdf.showPage()
    pdf.save()
    return buffer.getvalue()
