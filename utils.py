# utils.py
import matplotlib.pyplot as plt
import pandas as pd
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import letter

def make_simple_chart(data: dict, fname='chart.png'):
    df = pd.DataFrame(data)
    plt.figure()
    plt.bar(df['label'], df['value'])
    plt.tight_layout()
    plt.savefig(fname)
    plt.close()
    return fname

def markdown_to_pdf(md_text: str, out_pdf_path='report.pdf'):
    c = canvas.Canvas(out_pdf_path, pagesize=letter)
    c.setFont('Helvetica', 10)
    y = 750
    for line in md_text.split('\\n'):
        for i in range(0, len(line), 100):
            chunk = line[i:i+100]
            c.drawString(40, y, chunk)
            y -= 12
            if y < 40:
                c.showPage()
                c.setFont('Helvetica', 10)
                y = 750
    c.save()
    return out_pdf_path
