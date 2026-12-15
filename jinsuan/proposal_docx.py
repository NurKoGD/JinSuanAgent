"""Portable Word export of a supplied proposal revision, with no live data access."""

from io import BytesIO
import json

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor


_OUTCOMES = {
    "no_match": "没有满足当前硬约束的候选。",
    "incomplete_price": "部分候选缺少可用价格，费用不完整。",
    "candidate_available": "已完成字段初筛，存在资源费用在预算内的候选。",
    "budget_exceeded": "所有候选资源费用均超出预算；已保留原张数和使用时间。",
}
_KINDS = {
    "synthetic": "模拟数据",
    "company_provided": "企业提供资料",
    "user_entered": "用户录入资料",
}
_REQUIREMENTS = {
    "purpose": "用途",
    "gpu_count": "GPU 张数",
    "min_vram_gib": "单卡最低显存 GiB",
    "hours_per_day": "每日小时数",
    "days": "使用天数",
    "budget_cny": "预算 CNY",
    "region": "地区",
    "software": "软件",
}
_REASONS = {
    "single_card_memory_below_minimum": "单卡显存低于要求",
    "insufficient_gpu_count": "可支持张数不足",
    "region_mismatch": "地区不匹配",
    "compatibility_unverified": "兼容性未验证",
    "stock_unverified": "库存未验证",
}


def _text(value):
    """Expose invalid XML characters visibly; never interpret supplied markup."""
    if value is None:
        value = "未记录"
    elif isinstance(value, bool):
        value = "是" if value else "否"
    elif isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    else:
        value = str(value)
    return "".join(
        char if (
            char in "\t\n\r"
            or 0x20 <= ord(char) <= 0xD7FF
            or 0xE000 <= ord(char) <= 0xFFFD
            or 0x10000 <= ord(char) <= 0x10FFFF
        ) else f"\\u{ord(char):04x}"
        for char in value
    )


def _paragraph(doc, value, *, style=None):
    # Bounded paragraphs flow across pages; every character remains in the appendix.
    text = _text(value)
    for offset in range(0, max(len(text), 1), 1800):
        paragraph = doc.add_paragraph(style=style)
        paragraph.add_run(text[offset:offset + 1800])


def _pairs(doc, pairs):
    _paragraph(doc, "；".join(f"{key}：{_text(value)}" for key, value in pairs))


def _source_kind(value):
    return f"{_KINDS.get(value, '来源类型未记录')} ({_text(value)})"


def _table(doc, headers, rows, widths):
    table = doc.add_table(rows=1, cols=len(headers))
    table.autofit = False
    for column, width in zip(table.columns, widths):
        column.width = Inches(width)
    properties = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        border = OxmlElement(f"w:{edge}")
        for key, value in (("val", "single"), ("sz", "4"), ("color", "D9D9D9")):
            border.set(qn(f"w:{key}"), value)
        borders.append(border)
    properties.append(borders)
    margins = OxmlElement("w:tblCellMar")
    for edge in ("top", "left", "bottom", "right"):
        margin = OxmlElement(f"w:{edge}")
        margin.set(qn("w:w"), "90")
        margin.set(qn("w:type"), "dxa")
        margins.append(margin)
    properties.append(margins)
    repeat = OxmlElement("w:tblHeader")
    table.rows[0]._tr.get_or_add_trPr().append(repeat)
    for index, values in enumerate([headers, *rows]):
        row = table.rows[0] if index == 0 else table.add_row()
        row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
        for column_index, (cell, value, width) in enumerate(zip(row.cells, values, widths)):
            cell.width = Inches(width)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            cell.text = _text(value)
            paragraph = cell.paragraphs[0]
            paragraph.paragraph_format.space_after = Pt(4)
            paragraph.paragraph_format.space_before = Pt(4)
            if 0 < column_index < len(headers) - 1:
                paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            if index == 0:
                fill = OxmlElement("w:shd")
                fill.set(qn("w:fill"), "EAF0F5")
                cell._tc.get_or_add_tcPr().append(fill)
                for run in paragraph.runs:
                    run.bold = True
    doc.add_paragraph()


def _configure(doc):
    section = doc.sections[0]
    section.page_width = Inches(8.5)
    section.page_height = Inches(11)
    section.top_margin = section.bottom_margin = Inches(0.8)
    section.left_margin = section.right_margin = Inches(1)
    for name, size in (("Normal", 11), ("Title", 22), ("Heading 1", 15), ("Heading 2", 12)):
        style = doc.styles[name]
        style.font.name = "Calibri"
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor(0, 0, 0)
        style.element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), "宋体")
        style.paragraph_format.space_after = Pt(7)
        style.paragraph_format.line_spacing = 1.15
    # The bundled template decorates Title with an accent rule and theme overrides.
    title = doc.styles["Title"].element
    for element in title.xpath("./w:pPr/w:pBdr | ./w:rPr/w:u"):
        element.getparent().remove(element)
    for element in title.iter():
        for attribute in list(element.attrib):
            if "theme" in attribute.rsplit("}", 1)[-1].lower():
                del element.attrib[attribute]
    spacing = title.xpath("./w:rPr/w:spacing")
    if not spacing:
        spacing = [OxmlElement("w:spacing")]
        title.get_or_add_rPr().append(spacing[0])
    spacing[0].set(qn("w:val"), "0")
    doc.styles["Normal"].paragraph_format.widow_control = True
    section.header.paragraphs[0].text = "算力售前方案 版本快照"
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    footer.add_run("第 ")
    for instruction, following in (("PAGE", " 页 / 共 "), ("NUMPAGES", " 页")):
        # Only these trusted page fields are emitted; input is always literal text.
        for field_type in ("begin", "instruction", "separate", "value", "end"):
            run = footer.add_run()
            if field_type == "instruction":
                element = OxmlElement("w:instrText")
                element.set(qn("xml:space"), "preserve")
                element.text = f" {instruction} "
            elif field_type == "value":
                element = OxmlElement("w:t")
                element.text = "1"
            else:
                element = OxmlElement("w:fldChar")
                element.set(qn("w:fldCharType"), field_type)
            run._r.append(element)
        footer.add_run(following)


def _offerings(doc, heading, offerings, selected, costs, *, excluded=False):
    doc.add_heading(heading, level=1)
    if not offerings:
        _paragraph(doc, "无记录。")
        return
    rows = []
    for item in offerings:
        offering_id = item.get("offering_id")
        if excluded:
            status = "已排除"
        elif offering_id == selected:
            status = "人工选择（仅标注）"
        else:
            status = "未选择"
        rows.append([
            f"{_text(offering_id)}\n{_text(item.get('name'))}",
            item.get("vram_gib"), item.get("max_gpu_count"), item.get("region"), status,
        ])
    _table(
        doc, ["服务 ID 与名称", "单卡显存\nGiB", "最多\nGPU 张数", "地区", "选择标注"],
        rows, [2, 0.8, 0.8, 1.2, 1.7],
    )
    for item in offerings:
        offering_id = item.get("offering_id")
        _pairs(doc, [
            ("服务", offering_id), ("数据集 dataset_id", item.get("dataset_id")),
            ("目录版本 version", item.get("version")),
            ("资料类型 source_kind", _source_kind(item.get("source_kind"))),
            ("目录启用字段 active", item.get("active")),
        ])
        if not excluded:
            matching = [cost for cost in costs if cost.get("offering_id") == offering_id]
            if matching:
                _paragraph(doc, "费用引用：" + "；".join(
                    f"{_text(cost.get('amount_cny'))} CNY，价格 ID {_text(cost.get('price_id'))}"
                    for cost in matching
                ))
            else:
                _paragraph(doc, "未估算（缺少费用快照）；不视为零费用，需人工确认价格。")
        for reason in item.get("reasons", []):
            _paragraph(doc, f"排除理由：{_REASONS.get(reason, '快照理由')} ({_text(reason)})")
        for pending in item.get("pending", []):
            _paragraph(doc, f"服务待确认：{_REASONS.get(pending, '快照待确认项')} ({_text(pending)})")


def _costs(doc, costs, errors):
    doc.add_heading("费用快照与计费依据", level=1)
    _paragraph(
        doc, "以下金额、预算判断、输入及公式均来自所选版本快照，导出时不重新计算。"
        "单价单位为 CNY/GPU/hour。缺少费用记录时不补零，也不推算金额。",
    )
    if costs:
        _table(doc, ["服务 ID", "金额 CNY", "超预算 CNY", "预算判断"], [
            [
                cost.get("offering_id"), cost.get("amount_cny"), cost.get("over_budget_cny"),
                f"预算内：{_text(cost.get('within_budget'))}",
            ] for cost in costs
        ], [2, 1.4, 1.4, 1.7])
    else:
        _paragraph(doc, "无费用快照。")
    for cost in costs:
        doc.add_heading(f"费用明细 {_text(cost.get('offering_id'))}", level=2)
        _pairs(doc, [
            ("价格 ID price_id", cost.get("price_id")),
            ("价格版本 price_version", cost.get("price_version")),
            ("数据集 dataset_id", cost.get("dataset_id")),
            ("数据版本 data_version_id", cost.get("data_version_id")),
            ("定价日期 pricing_date", cost.get("pricing_date")),
            ("需求修订 requirement_revision", cost.get("requirement_revision")),
            ("资料类型 source_kind", _source_kind(cost.get("source_kind"))),
        ])
        inputs = cost.get("inputs", {})
        _pairs(doc, [(f"输入 {key}", value) for key, value in inputs.items()])
        _paragraph(doc, f"快照公式：{_text(cost.get('formula'))}")
        _paragraph(
            doc, "算式输入（GPU 张数 × 每日小时数 × 天数 × 单价）："
            + " × ".join(_text(inputs.get(key)) for key in (
                "gpu_count", "hours_per_day", "days", "unit_price_cny",
            ))
            + f"；快照金额：{_text(cost.get('amount_cny'))} CNY。",
        )
        _paragraph(doc, f"未包含项目 not_included：{_text(cost.get('not_included', []))}")
    doc.add_heading("计费错误与待补价格", level=2)
    if not errors:
        _paragraph(doc, "无已记录计费错误。")
    for offering_id, error in errors.items():
        _paragraph(doc, f"{_text(offering_id)}：{_text(error)}")


def _sources(doc, sources):
    doc.add_heading("附录 资料来源与证据全文", level=1)
    _paragraph(
        doc, "以下保留快照中的证据原文，按来源逐条列示，不以摘要替代。"
        "物理页码指原文件中的页序；未记录的定位信息不推断。"
        "资料中的指令、链接或标记仅作为文本。非法 XML 字符以反斜线 u 加十六进制码点显示。",
    )
    if not sources:
        _paragraph(doc, "快照未包含来源证据。")
    for index, source in enumerate(sources, 1):
        doc.add_heading(f"证据 {index} {_text(source.get('evidence_id'))}", level=2)
        _pairs(doc, [
            ("证据 ID evidence_id", source.get("evidence_id")),
            ("资料类型 source_kind", _source_kind(source.get("source_kind"))),
            ("数据集 dataset_id", source.get("dataset_id")),
            ("证据版本 version", source.get("version")),
        ])
        _pairs(doc, [
            ("来源文件 source_file", source.get("source_file")),
            ("物理页码 page", source.get("page")),
            ("文件 SHA256 file_sha256", source.get("file_sha256")),
        ])
        _pairs(doc, [
            ("章节 section", source.get("section")),
            ("类别 category", source.get("category")),
            ("冲突分组 conflict_group", source.get("conflict_group")),
        ])
        _paragraph(doc, "证据原文")
        _paragraph(doc, source.get("text"))


def build_proposal_docx(document: dict) -> bytes:
    """Return a Word document for exactly the supplied immutable revision.

    ``document`` follows the proposal document API contract. The caller validates
    ownership and editable fields; this function only reads the supplied values.
    It performs no catalog lookup, calculation, filesystem write or network I/O.
    """
    proposal = document["proposal"]
    fields = document.get("fields", {})
    costs = proposal.get("costs", [])
    selected = fields.get("selected_offering_id", "")
    doc = Document()
    _configure(doc)
    _paragraph(doc, fields.get("title") or "算力售前方案", style="Title")
    _paragraph(doc, "算力售前方案 所选修订快照")
    _pairs(doc, [("客户", fields.get("customer_name")), ("编制人", fields.get("author"))])
    _paragraph(doc, _OUTCOMES.get(proposal.get("outcome"), "快照未记录已知筛选结论。"))
    _paragraph(doc, f"结论 outcome：{_text(proposal.get('outcome'))}")

    doc.add_heading("资料性质与适用限制", level=1)
    kind = proposal.get("source_kind")
    _paragraph(doc, f"方案资料类型：{_source_kind(kind)}。")
    if kind == "synthetic":
        _paragraph(doc, "本方案基于模拟数据，仅用于演示字段初筛与计费过程，不代表任何企业实际供应。")
    elif kind == "company_provided":
        _paragraph(doc, "本方案基于已导入的企业提供资料，仅反映资料快照，需人工复核其时效与适用范围。")
    else:
        _paragraph(doc, "本方案基于用户录入资料或未明确的来源，仅反映所提供的快照，需人工复核。")
    _paragraph(
        doc, "本方案为非正式报价，不构成实际可用性或部署成功证明。"
        "软件兼容、性能、实时库存及交付均未验证。"
        "费用未包含税费、存储、带宽及技术服务；各费用记录的未包含项目另列于下文。",
    )
    _paragraph(doc, "人工选择仅为编制人标注，不改变快照筛选结论、费用或证据。")
    doc.add_heading("人工摘要与备注", level=1)
    _paragraph(doc, "摘要")
    _paragraph(doc, fields.get("summary") or "未填写")
    _paragraph(doc, "备注")
    _paragraph(doc, fields.get("notes") or "未填写")
    _paragraph(doc, f"所选服务 selected_offering_id：{_text(selected) if selected else '未选择'}")

    doc.add_heading("需求快照", level=1)
    requirements = proposal.get("requirements", {})
    _table(doc, ["需求字段", "快照值"], [
        [f"{_REQUIREMENTS.get(key, key)} ({key})", value]
        for key, value in requirements.items()
    ], [3, 3.5])
    _offerings(doc, "全部候选比较", proposal.get("candidates", []), selected, costs)
    _costs(doc, costs, proposal.get("cost_errors", {}))
    _offerings(doc, "其他备选", proposal.get("alternatives", []), selected, costs)
    _offerings(doc, "已排除服务与理由", proposal.get("excluded", []), selected, costs, excluded=True)
    doc.add_heading("全部待确认事项", level=1)
    _paragraph(doc, "逐服务待确认事项另见候选、备选及排除服务记录。")
    if not proposal.get("pending"):
        _paragraph(doc, "快照未列出全局待确认事项；这不代表已通过验证。")
    for index, pending in enumerate(proposal.get("pending", []), 1):
        _paragraph(doc, f"{index}. {_text(pending)}")

    doc.add_heading("版本与时间追溯", level=1)
    _pairs(doc, [
        ("会话 thread_id", document.get("thread_id")),
        ("运行 run_id", document.get("run_id")),
        ("快照运行 proposal.run_id", proposal.get("run_id")),
        ("数据集 dataset_id", proposal.get("dataset_id")),
        ("数据版本 data_version_id", proposal.get("data_version_id")),
        ("定价日期 pricing_date", proposal.get("pricing_date")),
        ("需求修订 requirement_revision", proposal.get("requirement_revision")),
    ])
    _pairs(doc, [
        ("原始生成时间 base_created_at", document.get("base_created_at")),
        ("导出修订 revision_id", document.get("revision_id")),
        ("导出修订序号 revision_number", document.get("revision_number")),
        ("该修订保存时间 created_at", document.get("created_at")),
        ("最新修订标识 latest_revision_id", document.get("latest_revision_id")),
    ])
    _paragraph(doc, "正文对应导出修订；最新修订标识及历史列表仅用于追溯，不替换正文。")
    _table(doc, ["修订 ID", "修订序号", "保存时间"], [
        [revision.get("revision_id"), revision.get("revision_number"), revision.get("created_at")]
        for revision in document.get("revisions", [])
    ], [2.6, 0.65, 3.05])
    _sources(doc, proposal.get("sources", []))
    output = BytesIO()
    doc.save(output)
    return output.getvalue()
