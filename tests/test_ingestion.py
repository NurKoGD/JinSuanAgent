from hashlib import sha256
from io import BytesIO

import pytest
from openpyxl import Workbook
from pypdf import PdfWriter


def test_csv_mapping_and_xlsx_values():
    from jinsuan.ingestion import Upload, read_table

    rows = read_table(Upload("offerings.csv", "编号,显存\nx1,48\n".encode("utf-8-sig")),
                      {"offering_id": "编号", "vram_gib": "显存"})
    assert rows == [{"offering_id": "x1", "vram_gib": "48"}]
    book = Workbook()
    book.active.append(["offering_id", "vram_gib"])
    book.active.append(["x1", 48])
    output = BytesIO()
    book.save(output)
    assert read_table(Upload("offers.xlsx", output.getvalue()))[0]["vram_gib"] == 48


def test_xlsx_formula_and_duplicate_csv_headers_are_rejected():
    from jinsuan.ingestion import Upload, read_table

    book = Workbook()
    book.active.append(["amount_cny"])
    book.active.append(["=6+1"])
    output = BytesIO()
    book.save(output)
    with pytest.raises(ValueError, match="formula"):
        read_table(Upload("price.xlsx", output.getvalue()))
    with pytest.raises(ValueError, match="duplicate"):
        read_table(Upload("price.csv", b"id,id\na,b\n"))


def text_pdf():
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    for text in ["Company background", "Computing service cooperation"]:
        page = writer.add_blank_page(width=600, height=800)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                 NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})})
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 20 700 Td ({text}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def test_pdf_citations_use_physical_pages_and_original_hash():
    from jinsuan.ingestion import Upload, read_document

    content = text_pdf()
    evidence, source = read_document(Upload("company.pdf", content), "demo-v1", "v2")
    assert [item["page"] for item in evidence] == [1, 2]
    assert all(item["file_sha256"] == sha256(content).hexdigest() for item in evidence)
    assert all(item["source_kind"] == "company_provided" for item in evidence)
    assert all(item["category"] == "background" for item in evidence)
    assert source["page_count"] == 2
    assert "Computing" in evidence[1]["text"]


def test_image_only_pdf_is_not_silently_imported():
    from jinsuan.ingestion import Upload, read_document

    writer = PdfWriter()
    writer.add_blank_page(width=600, height=800)
    output = BytesIO()
    writer.write(output)
    with pytest.raises(ValueError, match="OCR"):
        read_document(Upload("scan.pdf", output.getvalue()), "demo-v1", "v2")


def test_markdown_has_hash_and_section():
    from jinsuan.ingestion import Upload, read_document

    chunks, _ = read_document(Upload("policy.md", "# 交付\n交付日期需确认。".encode()), "demo-v1", "v2")
    assert chunks[0]["section"] == "交付"
    assert chunks[0]["page"] is None
    assert chunks[0]["file_sha256"]
