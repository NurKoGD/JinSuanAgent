"""Explicitly combine synthetic business records and the two supplied background PDFs."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from jinsuan.config import ROOT, Settings
from jinsuan.datasets import DatasetStore, timestamp
from jinsuan.ingestion import Upload, read_document


def seed(data_dir: Path, source_dir: Path, package_dir: Path = ROOT / "demo/expanded"):
    store = DatasetStore(data_dir)
    raw = json.loads((package_dir / "catalog.json").read_text(encoding="utf-8"))
    raw["evidence"] = json.loads((package_dir / "knowledge.json").read_text(encoding="utf-8"))
    for note in json.loads((package_dir / "compatibility.json").read_text(encoding="utf-8")):
        raw["evidence"].append({
            "evidence_id": note["note_id"], "dataset_id": note["dataset_id"], "version": note["version"],
            "source_file": "demo/expanded/compatibility.json", "section": note["offering_id"] + " / " + note["software"],
            "text": note["text"], "source_kind": "synthetic", "category": "compatibility",
        })
    sources = []
    for name in ["上海锦源昇公司介绍.pdf", "锦源昇科技智算项目介绍.pdf"]:
        path = source_dir / name
        content = path.read_bytes()
        chunks, metadata = read_document(Upload(name, content), "demo-v1", "2026-11-29.2")
        store.archive_source(metadata, content)
        raw["evidence"].extend(chunks)
        sources.append({**metadata, "chunks": len(chunks)})
    report = store.preview_records("demo-v1", "synthetic", raw, "公司背景 + 演示业务 v2")
    if not report["valid"]:
        raise ValueError(json.dumps(report["errors"], ensure_ascii=False))
    previous = store.active("demo-v1")
    if store.version(previous["version_id"])["payload"] == report["payload"]:
        active = previous
    else:
        active = store.activate(report["preview_id"])
    result = {"created_at": timestamp(), "data_version": active, "sources": sources,
              "classification": "company PDFs are background; offerings/prices/FAQ/compatibility are synthetic",
              "reviewed_conflicts": ["公司介绍物理第3页与第5页的工期口径"], "valid": True}
    output = data_dir / "verification"
    output.mkdir(parents=True, exist_ok=True)
    (output / "company-import.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-dir", type=Path, default=Path("E:/GAODUAN/材料"))
    parser.add_argument("--data-dir", type=Path)
    args = parser.parse_args()
    directory = args.data_dir or Settings.load().data_dir
    print(json.dumps(seed(directory, args.source_dir), ensure_ascii=False, indent=2))
