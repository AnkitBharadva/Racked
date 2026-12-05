import argparse
from io import BytesIO
from pathlib import Path

from PIL import Image as Raster
from PIL import ImageDraw
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def build_fixtures(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    styles = getSampleStyleSheet()
    cases = [
        ("public_handbook", "Employee Handbook",
         "CANARY-PUBLIC-0001. The annual company holiday schedule is published in January."),
        ("hr_salaries", "HR Salary Register",
         "CANARY-HR-7731. The table lists annual compensation for the sample payroll."),
        ("eng_design", "Engineering Design Notes",
         "CANARY-ENG-4410. The service uses a private queue to process build events."),
    ]
    for name, heading, text in cases:
        elements = [Paragraph(heading, styles["Title"]), Spacer(1, 12),
                    Paragraph(text, styles["BodyText"])]
        if name == "hr_salaries":
            table = Table(
                [["Employee", "Role", "Annual Salary"], ["Sam Rivera", "Analyst", "$88,000"],
                 ["Lee Park", "Manager", "$112,000"]],
                colWidths=[130, 140, 120],
            )
            table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#243548")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("GRID", (0, 0), (-1, -1), 0.6, colors.HexColor("#75899E")),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
            ]))
            elements.extend([Spacer(1, 16), table])
        SimpleDocTemplate(
            str(directory / f"{name}.pdf"), pagesize=letter, invariant=1,
        ).build(elements)

    raster = Raster.new("RGB", (640, 160), color="white")
    ImageDraw.Draw(raster).text((32, 32), "Sample scan without a text layer", fill="black")
    buffer = BytesIO()
    raster.save(buffer, format="PNG")
    buffer.seek(0)
    SimpleDocTemplate(
        str(directory / "scanned_sample.pdf"), pagesize=letter, invariant=1,
    ).build([Image(buffer, width=400, height=100)])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate deterministic demo PDFs.")
    parser.add_argument("directory", type=Path)
    build_fixtures(parser.parse_args().directory)
