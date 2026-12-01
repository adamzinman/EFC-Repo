"""Write a single-sheet Modbus review workbook with the Python standard library."""
from xml.etree.ElementTree import Element, SubElement, tostring
from zipfile import ZIP_DEFLATED, ZipFile

from modbus import HEADERS

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT = "http://schemas.openxmlformats.org/package/2006/content-types"


def write(path, settings, points):
    """Keep address offsets numeric and write all XSY strings as literal text."""
    workbook = Element("workbook", {"xmlns": MAIN, "xmlns:r": REL})
    SubElement(SubElement(workbook, "bookViews"), "workbookView")
    SubElement(SubElement(workbook, "sheets"), "sheet", {
        "name": "Modbus Map", "sheetId": "1", "r:id": "rId1",
    })
    sheet = Element("worksheet", {"xmlns": MAIN})
    header_row = len(settings) + 2
    if header_row + len(points) > 1048576:
        raise ValueError("The Modbus map exceeds the Excel worksheet row limit.")
    view = SubElement(SubElement(sheet, "sheetViews"), "sheetView", {"workbookViewId": "0"})
    SubElement(view, "pane", {"ySplit": str(header_row), "topLeftCell": "A%d" % (header_row + 1),
                             "activePane": "bottomLeft", "state": "frozen"})
    columns = SubElement(sheet, "cols")
    for index, width in enumerate((25, 25, 20, 14, 30, 20, 14, 14, 9, 18, 34, 62, 42, 24, 18), 1):
        SubElement(columns, "col", {"min": str(index), "max": str(index),
                                    "width": str(width), "customWidth": "1"})
    data = SubElement(sheet, "sheetData")
    for row_number, values in enumerate([*settings, (), HEADERS, *points], 1):
        row = SubElement(data, "row", {"r": str(row_number)})
        for column, value in enumerate(values):
            if value is None:
                continue
            cell = SubElement(row, "c", {"r": "%s%d" % (chr(65 + column), row_number)})
            if isinstance(value, int):
                SubElement(cell, "v").text = str(value)
            else:
                cell.set("t", "inlineStr")
                text = SubElement(SubElement(cell, "is"), "t", {"xml:space": "preserve"})
                text.text = str(value)[:32767]
    SubElement(sheet, "autoFilter", {"ref": "A%d:%s%d" % (header_row, chr(64 + len(HEADERS)), header_row + len(points))})

    types = Element("Types", {"xmlns": CONTENT})
    for extension, mime in (("xml", "application/xml"),
                            ("rels", "application/vnd.openxmlformats-package.relationships+xml")):
        SubElement(types, "Default", {"Extension": extension, "ContentType": mime})
    mime = "application/vnd.openxmlformats-officedocument.spreadsheetml."
    for part, suffix in (("workbook.xml", "sheet.main+xml"), ("worksheets/sheet1.xml", "worksheet+xml")):
        SubElement(types, "Override", {"PartName": "/xl/" + part, "ContentType": mime + suffix})
    root_rels = Element("Relationships", {"xmlns": PACKAGE})
    SubElement(root_rels, "Relationship", {"Id": "rId1", "Type": REL + "/officeDocument",
                                           "Target": "xl/workbook.xml"})
    workbook_rels = Element("Relationships", {"xmlns": PACKAGE})
    SubElement(workbook_rels, "Relationship", {"Id": "rId1", "Type": REL + "/worksheet",
                                               "Target": "worksheets/sheet1.xml"})
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
        for name, document in (
            ("[Content_Types].xml", types), ("_rels/.rels", root_rels),
            ("xl/workbook.xml", workbook), ("xl/_rels/workbook.xml.rels", workbook_rels),
            ("xl/worksheets/sheet1.xml", sheet),
        ):
            archive.writestr(name, tostring(document, encoding="utf-8", xml_declaration=True))
