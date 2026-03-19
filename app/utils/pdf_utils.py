from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from PyPDF2 import PdfMerger
import tempfile, os

def prepend_cover_letter_pdf(text: str, original_pdf: str) -> str:
    """
    Generate a new PDF with the cover letter and prepend it
    to the original document. Returns new file path.
    """
    # Create a temporary cover PDF
    cover_path = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf").name
    c = canvas.Canvas(cover_path, pagesize=letter)
    width, height = letter

    # Simple formatting
    textobject = c.beginText(50, height - 50)
    for line in text.splitlines():
        textobject.textLine(line)
    c.drawText(textobject)
    c.showPage()
    c.save()

    # Merge cover + original
    merged_path = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf").name
    merger = PdfMerger()
    merger.append(cover_path)
    merger.append(original_pdf)
    merger.write(merged_path)
    merger.close()

    # Cleanup
    os.remove(cover_path)
    return merged_path
