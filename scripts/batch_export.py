"""Batch export .ai files to SVG + JSON.

Scans the first 100 folders (alphabetical) from the source directory,
exports each .ai file to SVG and JSON, and writes a summary report.

Set AI_EXPORTER_SOURCE_DIR in .env or pass --source to override.

Usage:
    python scripts/batch_export.py
    python scripts/batch_export.py --source /path/to/ai/files
    python scripts/batch_export.py --limit 50
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
import traceback
from pathlib import Path

# Add project root to path so we can import ai_exporter
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from ai_exporter.parser.container import AIContainer
from ai_exporter.parser.lexer import tokenize
from ai_exporter.parser.parser import AIParser
from ai_exporter.export.svg import export_svg
from ai_exporter.export.json_export import export_json

try:
    from rich.console import Console
    from rich.table import Table
    from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, MofNCompleteColumn
    HAS_RICH = True
except ImportError:
    HAS_RICH = False

logger = logging.getLogger(__name__)

DEFAULT_SOURCE = Path(os.environ.get("AI_EXPORTER_SOURCE_DIR", ""))
DEFAULT_OUTPUT = PROJECT_ROOT / "output"
DEFAULT_LIMIT = 100


def process_file(ai_path: Path, output_dir: Path) -> dict:
    """Process a single .ai file, exporting SVG and JSON.

    Returns a result dict with status, paths, and timing.
    """
    result = {
        "file": str(ai_path),
        "status": "success",
        "error": None,
        "svg_path": None,
        "json_path": None,
        "elapsed": 0.0,
    }
    start = time.monotonic()

    try:
        # Extract PGF source
        container = AIContainer(ai_path)
        pgf_source = container.extract()

        # Tokenize and parse
        tokens = tokenize(pgf_source)
        parser = AIParser()
        document = parser.parse(tokens)

        # Export SVG
        stem = ai_path.stem
        svg_path = output_dir / f"{stem}.svg"
        svg_str = export_svg(document)
        svg_path.write_text(svg_str, encoding="utf-8")
        result["svg_path"] = str(svg_path)

        # Export JSON
        json_path = output_dir / f"{stem}.json"
        json_str = export_json(document)
        json_path.write_text(json_str, encoding="utf-8")
        result["json_path"] = str(json_path)

    except Exception as e:
        result["status"] = "error"
        result["error"] = f"{type(e).__name__}: {e}"
        logger.error(f"Failed to process {ai_path}: {e}")
        logger.debug(traceback.format_exc())

    result["elapsed"] = time.monotonic() - start
    return result


def run_batch(source: Path, output: Path, limit: int) -> dict:
    """Run batch export on folders from source directory."""
    if not source.exists():
        print(f"ERROR: Source directory does not exist: {source}")
        sys.exit(1)

    # Discover subdirectories (alphabetical, limited)
    folders = sorted(
        [d for d in source.iterdir() if d.is_dir()],
        key=lambda p: p.name.lower(),
    )[:limit]

    if not folders:
        print(f"No subdirectories found in {source}")
        sys.exit(1)

    total_files = 0
    total_success = 0
    total_errors = 0
    all_results = []
    errors_detail = []
    batch_start = time.monotonic()

    if HAS_RICH:
        console = Console()
        console.print(f"\n[bold]Batch Export[/bold]")
        console.print(f"  Source: {source}")
        console.print(f"  Output: {output}")
        console.print(f"  Folders: {len(folders)}\n")
    else:
        print(f"\nBatch Export")
        print(f"  Source: {source}")
        print(f"  Output: {output}")
        print(f"  Folders: {len(folders)}\n")

    for folder_idx, folder in enumerate(folders, 1):
        ai_files = sorted(folder.glob("*.ai"))
        if not ai_files:
            if HAS_RICH:
                console.print(f"  [{folder_idx}/{len(folders)}] {folder.name}: no .ai files, skipping")
            else:
                print(f"  [{folder_idx}/{len(folders)}] {folder.name}: no .ai files, skipping")
            continue

        folder_output = output / folder.name
        folder_output.mkdir(parents=True, exist_ok=True)

        folder_success = 0
        folder_errors = 0

        for ai_file in ai_files:
            total_files += 1
            result = process_file(ai_file, folder_output)
            all_results.append(result)

            if result["status"] == "success":
                folder_success += 1
                total_success += 1
            else:
                folder_errors += 1
                total_errors += 1
                errors_detail.append({
                    "folder": folder.name,
                    "file": ai_file.name,
                    "error": result["error"],
                })

        status_icon = "[green]OK[/green]" if HAS_RICH and folder_errors == 0 else "OK" if folder_errors == 0 else "[red]ERRORS[/red]" if HAS_RICH else "ERRORS"
        msg = f"  [{folder_idx}/{len(folders)}] {folder.name}: {len(ai_files)} files, {folder_success} ok, {folder_errors} errors"
        if HAS_RICH:
            console.print(msg)
        else:
            print(msg)

    batch_elapsed = time.monotonic() - batch_start

    # Write summary report
    report = {
        "source": str(source),
        "output": str(output),
        "folders_scanned": len(folders),
        "total_files": total_files,
        "successes": total_success,
        "failures": total_errors,
        "elapsed_seconds": round(batch_elapsed, 2),
        "errors": errors_detail,
    }

    report_path = output / "_report.json"
    output.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    # Print summary
    if HAS_RICH:
        console.print(f"\n[bold]Summary[/bold]")
        table = Table()
        table.add_column("Metric", style="bold")
        table.add_column("Value")
        table.add_row("Folders scanned", str(len(folders)))
        table.add_row("Total .ai files", str(total_files))
        table.add_row("Successes", f"[green]{total_success}[/green]")
        table.add_row("Failures", f"[red]{total_errors}[/red]" if total_errors else "0")
        table.add_row("Time", f"{batch_elapsed:.1f}s")
        table.add_row("Report", str(report_path))
        console.print(table)

        if errors_detail:
            console.print(f"\n[bold red]Errors:[/bold red]")
            for err in errors_detail[:20]:
                console.print(f"  {err['folder']}/{err['file']}: {err['error']}")
            if len(errors_detail) > 20:
                console.print(f"  ... and {len(errors_detail) - 20} more (see _report.json)")
    else:
        print(f"\nSummary:")
        print(f"  Folders scanned: {len(folders)}")
        print(f"  Total .ai files: {total_files}")
        print(f"  Successes: {total_success}")
        print(f"  Failures: {total_errors}")
        print(f"  Time: {batch_elapsed:.1f}s")
        print(f"  Report: {report_path}")

        if errors_detail:
            print(f"\nErrors:")
            for err in errors_detail[:20]:
                print(f"  {err['folder']}/{err['file']}: {err['error']}")
            if len(errors_detail) > 20:
                print(f"  ... and {len(errors_detail) - 20} more (see _report.json)")

    return report


def main():
    parser = argparse.ArgumentParser(description="Batch export .ai files to SVG + JSON")
    parser.add_argument(
        "--source", type=Path, default=DEFAULT_SOURCE,
        help=f"Source directory containing folders of .ai files (default: {DEFAULT_SOURCE})",
    )
    parser.add_argument(
        "--output", type=Path, default=DEFAULT_OUTPUT,
        help=f"Output directory (default: {DEFAULT_OUTPUT})",
    )
    parser.add_argument(
        "--limit", type=int, default=DEFAULT_LIMIT,
        help=f"Max number of folders to process (default: {DEFAULT_LIMIT})",
    )
    parser.add_argument(
        "--verbose", "-v", action="store_true",
        help="Enable debug logging",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s: %(message)s",
    )

    run_batch(args.source, args.output, args.limit)


if __name__ == "__main__":
    main()
