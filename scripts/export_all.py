"""Export all .ai files from the test directory to output/ for manual inspection.

For each .ai file, writes:
  - SVG export
  - JSON export
  - Metadata sidecar (.ai-meta.json)
  - Rebuilt .ai file (round-tripped through SVG import)

Usage:
    python scripts/export_all.py
    python scripts/export_all.py --source path/to/ai/files
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from ai_exporter.parser.container import AIContainer
from ai_exporter.parser.lexer import tokenize
from ai_exporter.parser.parser import AIParser
from ai_exporter.export.svg import export_svg
from ai_exporter.export.json_export import export_json
from ai_exporter.export.metadata import extract_metadata, save_metadata, load_metadata
from ai_exporter.writer.pgf_writer import write_pgf
from ai_exporter.writer.container_builder import build_ai


def process_file(ai_path: Path, output_dir: Path) -> dict:
    result = {
        "file": ai_path.name,
        "status": "success",
        "error": None,
        "pgf_original": 0,
        "pgf_rebuilt": 0,
        "delta": 0,
        "identical": False,
    }

    try:
        folder = output_dir / ai_path.stem
        folder.mkdir(parents=True, exist_ok=True)

        # Extract
        container = AIContainer(ai_path)
        pgf_source = container.extract()
        doc = AIParser().parse(tokenize(pgf_source))

        # Export SVG
        svg_text = export_svg(doc)
        (folder / f"{ai_path.stem}.svg").write_text(svg_text, encoding="utf-8")

        # Export JSON
        json_text = export_json(doc)
        (folder / f"{ai_path.stem}.json").write_text(json_text, encoding="utf-8")

        # Save metadata sidecar
        meta = extract_metadata(doc, container.format, pgf_source)
        meta_path = folder / f"{ai_path.stem}.ai-meta.json"
        save_metadata(meta, meta_path)

        # Load metadata back and rebuild PGF
        loaded = load_metadata(meta_path)
        rebuilt_pgf = write_pgf(doc, loaded)

        # Write rebuilt .ai
        rebuilt_path = folder / f"{ai_path.stem}_rebuilt.ai"
        build_ai(rebuilt_pgf, rebuilt_path, ai_path, loaded)

        result["pgf_original"] = len(pgf_source)
        result["pgf_rebuilt"] = len(rebuilt_pgf)
        result["delta"] = len(rebuilt_pgf) - len(pgf_source)
        result["identical"] = rebuilt_pgf == pgf_source

    except Exception as e:
        result["status"] = "error"
        result["error"] = f"{type(e).__name__}: {e}"

    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    default_source = os.environ.get("AI_EXPORTER_TEST_DIR", str(PROJECT_ROOT / "tst"))
    parser.add_argument("--source", type=Path, default=Path(default_source))
    parser.add_argument("--output", type=Path, default=PROJECT_ROOT / "output")
    args = parser.parse_args()

    if not args.source.exists():
        print(f"ERROR: source directory does not exist: {args.source}")
        sys.exit(1)

    ai_files = sorted(args.source.rglob("*.ai"))
    if not ai_files:
        print(f"No .ai files found in {args.source}")
        sys.exit(1)

    print(f"Source:  {args.source}")
    print(f"Output:  {args.output}")
    print(f"Files:   {len(ai_files)}")
    print()

    args.output.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()

    ok = 0
    errors = []
    non_identical = []

    for i, ai_file in enumerate(ai_files, 1):
        r = process_file(ai_file, args.output)
        if r["status"] == "success":
            ok += 1
            tag = "IDENTICAL" if r["identical"] else f"DELTA {r['delta']}"
            print(f"  [{i}/{len(ai_files)}] OK  {r['file']}  ({tag})")
            if not r["identical"]:
                non_identical.append(r)
        else:
            errors.append(r)
            print(f"  [{i}/{len(ai_files)}] ERR {r['file']}  ({r['error']})")

    elapsed = time.monotonic() - start
    print(f"\nDone in {elapsed:.1f}s: {ok} ok, {len(errors)} errors")
    if non_identical:
        print(f"\nNon-identical round-trips ({len(non_identical)}):")
        for r in non_identical:
            print(f"  {r['file']}: delta={r['delta']} bytes")
    if errors:
        print(f"\nErrors ({len(errors)}):")
        for r in errors:
            print(f"  {r['file']}: {r['error']}")


if __name__ == "__main__":
    main()
