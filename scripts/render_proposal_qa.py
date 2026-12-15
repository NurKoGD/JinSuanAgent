"""Local, optional DOCX visual QA using ONLYOFFICE and bundled Poppler.

Run with the bundled Codex Python (pypdf and Pillow). This is not a production
dependency. Use a fresh output directory per sample; existing files are preserved.
Nonblank checks and excerpts are diagnostics, not automatic visual approval.
"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import xml.etree.ElementTree as ET

from PIL import Image
from pypdf import PdfReader


DEFAULT_CONVERTER = r"F:\Program Files\ONLYOFFICE\DesktopEditors\converter\x2t.exe"
DEFAULT_FONTS = (
    r"C:\Users\NurKoGD\AppData\Local\ONLYOFFICE\DesktopEditors\data\fonts"
)
DEFAULT_POPPLER = (
    r"C:\Users\NurKoGD\.cache\codex-runtimes\codex-primary-runtime"
    r"\dependencies\native\poppler\Library\bin"
)


def run_tool(command, name, output, timeout):
    env = dict(os.environ, TEMP=str(output / "temp"), TMP=str(output / "temp"))
    with (output / f"{name}.stdout.log").open("xb") as stdout, (
        output / f"{name}.stderr.log"
    ).open("xb") as stderr:
        try:
            subprocess.run(
                [str(item) for item in command],
                cwd=output,
                env=env,
                stdout=stdout,
                stderr=stderr,
                timeout=timeout,
                check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError(
                f"{name} failed: {exc}; see {output / (name + '.stderr.log')} "
                f"and {output / (name + '.stdout.log')}"
            ) from exc


def render(args):
    source = args.input.resolve()
    output = args.output_dir.resolve()
    converter = args.converter.resolve()
    font_cache = args.font_cache.resolve()
    poppler = args.poppler_dir.resolve() / "pdftoppm.exe"
    if source.suffix.lower() != ".docx":
        raise ValueError("Input must be a .docx file")
    for path in (
        source, converter, poppler,
        font_cache / "AllFonts.js", font_cache / "font_selection.bin",
    ):
        if not path.is_file():
            raise FileNotFoundError(f"Required file not found: {path}")
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise ValueError(f"Output directory must be empty; preserved: {output}")
    output.mkdir(parents=True, exist_ok=True)
    (output / "fonts").mkdir()
    (output / "temp").mkdir()
    for name in ("AllFonts.js", "font_selection.bin"):
        shutil.copy2(font_cache / name, output / "fonts" / name)

    pdf = output / f"{source.stem}.pdf"
    xml = ET.Element("TaskQueueDataConvert")
    for key, value in {
        "m_sFileFrom": source,
        "m_sFileTo": pdf,
        "m_sFontDir": output / "fonts",
        "m_sAllFontsPath": output / "fonts" / "AllFonts.js",
        "m_sTempDir": output / "temp",
    }.items():
        ET.SubElement(xml, key).text = str(value)
    ET.indent(xml)
    params = output / "params.xml"
    ET.ElementTree(xml).write(params, encoding="utf-8", xml_declaration=True)
    run_tool([converter, params], "x2t", output, args.timeout)

    with pdf.open("rb") as stream:
        if not stream.read(8).startswith(b"%PDF-"):
            raise ValueError(f"Converter did not produce a PDF: {pdf}")
        stream.seek(0)
        reader = PdfReader(stream)
        texts = [page.extract_text() or "" for page in reader.pages]
    if not texts:
        raise ValueError("Converted PDF has no pages")
    run_tool(
        [poppler, "-png", "-r", args.dpi, pdf, output / "page"],
        "pdftoppm", output, args.timeout,
    )
    images = sorted(
        output.glob("page-*.png"),
        key=lambda path: int(path.stem.rsplit("-", 1)[1]),
    )
    if len(images) != len(texts):
        raise ValueError(f"Expected {len(texts)} PNGs, found {len(images)}")
    pages = []
    for number, (png, text) in enumerate(zip(images, texts), 1):
        with Image.open(png) as image:
            width, height = image.size
            nonwhite = sum(image.convert("L").histogram()[:245])
        pages.append({
            "page": number,
            "png": str(png),
            "width": width,
            "height": height,
            "nonblank": nonwhite > 0,
            "nonwhite_fraction": round(nonwhite / (width * height), 6),
            "text_excerpt": " ".join(text.split())[:600],
        })
    report = {
        "status": "ok",
        "input": str(source),
        "pdf": str(pdf),
        "pdf_bytes": pdf.stat().st_size,
        "dpi": args.dpi,
        "page_count": len(pages),
        "all_pages_nonblank": all(page["nonblank"] for page in pages),
        "pages": pages,
    }
    (output / "report.json").write_text(
        json.dumps(report, ensure_ascii=True, indent=2) + "\n", encoding="utf-8"
    )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, metavar="input.docx")
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--converter", type=Path, default=Path(DEFAULT_CONVERTER))
    parser.add_argument(
        "--font-cache", type=Path, default=Path(DEFAULT_FONTS),
        help="Directory containing AllFonts.js and font_selection.bin (read only)",
    )
    parser.add_argument("--poppler-dir", type=Path, default=Path(DEFAULT_POPPLER))
    parser.add_argument("--dpi", type=int, choices=(120, 144), default=120)
    parser.add_argument(
        "--timeout", type=int, default=60, help="Timeout per subprocess in seconds",
    )
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    try:
        report = render(args)
    except Exception as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=True))
        return 1
    print(json.dumps(report, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
