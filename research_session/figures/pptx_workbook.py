"""Maintain exact cache values in the native chart's embedded worksheet."""

import io
from zipfile import ZipFile

import lxml.etree as etree
from openpyxl.utils.cell import rows_from_range

from research_session.figures.pptx_parity import CHART_NS, chart_xpath

SHEET = "xl/worksheets/sheet1.xml"
SS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
C = "{" + CHART_NS["c"] + "}"


def preserve_chart_numbers(chart, *, source=None, xlabel=None):
    """Store the same full-precision decimal tokens in the worksheet and cache."""
    workbook = chart.part.chart_workbook.xlsx_part
    numeric = {}
    for ref in chart._chartSpace.xpath(".//c:ser/*/c:numRef"):
        address, = chart_xpath(ref, "./c:f/text()")
        cells = [cell for row in rows_from_range(address.split("!", 1)[1]) for cell in row]
        for pt in chart_xpath(ref, "./c:numCache/c:pt"):
            numeric[cells[int(pt.get("idx"))]] = pt.findtext(f"{C}v")
    output = io.BytesIO()
    with ZipFile(io.BytesIO(workbook.blob)) as old, ZipFile(output, "w") as new:
        for entry in old.infolist():
            data = old.read(entry)
            if entry.filename == SHEET:
                root = etree.fromstring(data)
                sheet = root.find(f"{SS}sheetData")
                for cell in sheet.iter(f"{SS}c"):
                    address = cell.get("r")
                    if address in numeric:
                        cell.find(f"{SS}v").text = numeric[address]
                if xlabel:
                    for row in sheet:
                        cell, = row.findall(f"{SS}c") if len(row) == 1 else (None,)
                        if cell is not None and cell.get("r", "").startswith("B") and cell.get("t") == "s":
                            row.insert(0, _inline_string(f"A{row.get('r')}", xlabel))
                if source:
                    num = int(sheet[-1].get("r")) + 2
                    row = etree.SubElement(sheet, f"{SS}row", r=str(num))
                    row.append(_inline_string(f"A{num}", f"Source: {source}"))
                    dimension = root.find(f"{SS}dimension")
                    if dimension is not None:
                        start, end = dimension.get("ref").split(":")
                        column = end.rstrip("0123456789")
                        dimension.set("ref", f"{start}:{column}{num}")
                data = etree.tostring(root)
            new.writestr(entry, data)
    workbook.blob = output.getvalue()


def _inline_string(address, value):
    cell = etree.Element(f"{SS}c", r=address, t="inlineStr")
    etree.SubElement(etree.SubElement(cell, f"{SS}is"), f"{SS}t").text = value
    return cell
