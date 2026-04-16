"""CLI interface for ai-export tool."""

from __future__ import annotations

import logging
import re
import sys
from pathlib import Path

import click

from .parser.container import AIContainer, ContainerError
from .parser.lexer import tokenize
from .parser.parser import AIParser
from .export.svg import export_svg
from .export.json_export import export_json_to_file
from .utils.console import get_console, print_document_info

logger = logging.getLogger(__name__)


@click.group()
@click.option("--verbose", "-v", is_flag=True, help="Enable debug output")
def cli(verbose: bool):
    """AI Exporter — parse and export .ai files without Illustrator."""
    level = logging.DEBUG if verbose else logging.WARNING
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


@cli.command()
@click.argument("files", nargs=-1, required=True, type=click.Path(exists=True))
@click.option("--format", "-f", "fmt", type=click.Choice(["svg", "json", "all"]),
              default="all", help="Output format(s)")
@click.option("--output-dir", "-o", type=click.Path(), default="./output",
              help="Output directory")
@click.option("--per-layer", is_flag=True, help="Export each layer separately")
@click.option("--per-object", is_flag=True, help="Export each top-level object separately")
@click.option("--no-metadata", is_flag=True, help="Skip writing .ai-meta.json sidecar")
def extract(files, fmt, output_dir, per_layer, per_object, no_metadata):
    """Extract and export artwork from .ai files."""
    console = get_console()
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    formats = ["svg", "json"] if fmt == "all" else [fmt]

    had_errors = False
    for file_path in files:
        file_path = Path(file_path)
        console.print(f"\nProcessing: {file_path.name}")

        try:
            # Parse
            document, pgf_source, container_format = _parse_file(file_path, console, return_extras=True)

            # Write metadata sidecar
            if not no_metadata:
                from .export.metadata import extract_metadata, save_metadata
                meta = extract_metadata(document, container_format, pgf_source)
                meta_path = _safe_output(output_path, file_path.stem, ".ai-meta.json")
                save_metadata(meta, meta_path)
                console.print(f"  Metadata: {meta_path}")

            if per_layer:
                _export_per_layer(document, file_path, output_path, formats, console)
            elif per_object:
                _export_per_object(document, file_path, output_path, formats, console)
            else:
                _export_full(document, file_path, output_path, formats, console)

        except ContainerError as e:
            console.print(f"  Error: {e}", style="red" if hasattr(console, 'print') else None)
            had_errors = True
        except Exception as e:
            console.print(f"  Error: {e}", style="red" if hasattr(console, 'print') else None)
            logger.debug("Full traceback:", exc_info=True)
            had_errors = True

    console.print("\nDone.")
    if had_errors:
        sys.exit(1)


@cli.command()
@click.argument("file", type=click.Path(exists=True))
def inspect(file):
    """Show document info — layers, colors, objects, dimensions."""
    console = get_console()
    file_path = Path(file)

    try:
        document = _parse_file(file_path, console)
        print_document_info(document, console)
    except Exception as e:
        console.print(f"Error: {e}", style="red" if hasattr(console, 'print') else None)
        logging.debug("Full traceback:", exc_info=True)
        sys.exit(1)


@cli.command()
def check():
    """Verify that all dependencies are installed."""
    console = get_console()
    # Keep in sync with ``pyproject.toml`` ``[project].dependencies``.
    deps = {
        "click": "click",
        "pikepdf": "pikepdf",
        "Pillow": "PIL",
        "rich": "rich",
        "zstandard": "zstandard",
        "defusedxml": "defusedxml",
    }

    all_ok = True
    for name, module in deps.items():
        try:
            __import__(module)
            console.print(f"  {name}: OK")
        except (ImportError, OSError) as e:
            console.print(f"  {name}: MISSING ({e})")
            all_ok = False

    if all_ok:
        console.print("\nAll dependencies installed.")
    else:
        console.print("\nSome dependencies are missing. Run: pip install ai-exporter")
        sys.exit(1)


def _safe_stem(name: str) -> str:
    """Produce a filesystem-safe stem from an untrusted name."""
    safe = re.sub(r"[^\w\-]", "_", name)
    safe = safe.lstrip("._") or "unnamed"
    return safe[:64]


def _safe_output(base: Path, name: str, suffix: str) -> Path:
    """Build a safe output path that cannot escape the base directory."""
    safe = _safe_stem(name)
    candidate = (base / f"{safe}{suffix}").resolve()
    if not str(candidate).startswith(str(base.resolve())):
        raise click.ClickException(f"Output path escapes target directory: {candidate}")
    return candidate


def _parse_file(file_path: Path, console, return_extras: bool = False):
    """Parse an .ai file into an AIDocument.

    If return_extras is True, returns (document, pgf_source, format_type).
    """

    # Extract PGF source
    container = AIContainer(file_path)
    pgf_source = container.extract()
    console.print(f"  Format: {container.format} ({len(pgf_source):,} chars)")

    # Tokenize and parse
    tokens = tokenize(pgf_source)
    parser = AIParser()
    document = parser.parse(tokens)

    console.print(f"  Layers: {len(document.layers)}")
    total_objects = sum(len(layer.children) for layer in document.layers)
    console.print(f"  Objects: {total_objects}")
    if document.spot_colors:
        console.print(f"  Spot colors: {len(document.spot_colors)}")

    if return_extras:
        return document, pgf_source, container.format
    return document


def _export_full(document, file_path, output_path, formats, console):
    """Export the full document."""
    stem = file_path.stem

    if "svg" in formats:
        svg_str = export_svg(document)
        svg_path = _safe_output(output_path, stem, ".svg")
        svg_path.write_text(svg_str, encoding="utf-8")
        console.print(f"  SVG: {svg_path}")

    if "json" in formats:
        json_path = _safe_output(output_path, stem, ".json")
        export_json_to_file(document, json_path)
        console.print(f"  JSON: {json_path}")


def _export_per_layer(document, file_path, output_path, formats, console):
    """Export each layer as a separate file."""
    from .model.document import AIDocument

    stem = file_path.stem

    for i, layer in enumerate(document.layers):
        layer_name = _safe_stem(layer.name)
        layer_doc = AIDocument(
            layers=[layer],
            bounding_box=document.bounding_box,
            version=document.version,
            color_mode=document.color_mode,
        )
        console.print(f"  Layer: {layer.name}")
        _export_full(layer_doc, Path(f"{stem}_{layer_name}"), output_path, formats, console)


def _export_per_object(document, file_path, output_path, formats, console):
    """Export each top-level object as a separate file."""
    from .model.document import AIDocument, AILayer

    stem = file_path.stem
    obj_idx = 0

    for layer in document.layers:
        for obj in layer.children:
            obj_name = getattr(obj, "name", None) or f"object_{obj_idx}"
            obj_name = _safe_stem(obj_name)
            obj_layer = AILayer(name=layer.name, children=[obj])
            obj_doc = AIDocument(
                layers=[obj_layer],
                bounding_box=document.bounding_box,
                version=document.version,
                color_mode=document.color_mode,
            )
            _export_full(obj_doc, Path(f"{stem}_{obj_name}"), output_path, formats, console)
            obj_idx += 1


@cli.command()
@click.argument("svg_file", type=click.Path(exists=True))
@click.option("--original", "-r", type=click.Path(exists=True), default=None,
              help="Original .ai file for structure/metadata preservation")
@click.option("--output", "-o", type=click.Path(), default=None,
              help="Output .ai file path")
@click.option("--metadata", "-m", type=click.Path(exists=True), default=None,
              help="Metadata sidecar .ai-meta.json (auto-detected if not specified)")
def rebuild(svg_file, original, output, metadata):
    """Rebuild an .ai file from an edited SVG."""
    from .importer.svg_importer import import_svg
    from .writer.pgf_writer import write_pgf
    from .writer.container_builder import build_ai
    from .export.metadata import load_metadata, AIMetadata

    console = get_console()
    svg_path = Path(svg_file)

    # Determine output path
    if output:
        output_path = Path(output)
    else:
        output_path = svg_path.with_suffix(".ai")

    output_path.parent.mkdir(parents=True, exist_ok=True)

    console.print(f"\nRebuilding: {svg_path.name}")

    try:
        # Load metadata sidecar
        meta: AIMetadata | None = None
        if metadata:
            meta = load_metadata(Path(metadata))
            console.print(f"  Metadata: {metadata}")
        else:
            # Auto-detect
            auto_meta = svg_path.with_suffix(".ai-meta.json")
            if not auto_meta.exists():
                auto_meta = svg_path.parent / f"{svg_path.stem}.ai-meta.json"
            if auto_meta.exists():
                meta = load_metadata(auto_meta)
                console.print(f"  Metadata: {auto_meta} (auto-detected)")

        # Import SVG
        document = import_svg(svg_path, metadata_path=metadata)
        total_objects = sum(len(layer.children) for layer in document.layers)
        console.print(f"  Layers: {len(document.layers)}")
        console.print(f"  Objects: {total_objects}")

        # Clear layer_pgf so write_pgf generates fresh PGF from the
        # imported document instead of replaying the original verbatim.
        # The SVG may have been edited — lossless replay would discard edits.
        if meta:
            meta.layer_pgf = []

        # Generate PGF PostScript
        pgf_source = write_pgf(document, meta)
        console.print(f"  PGF: {len(pgf_source):,} chars")

        # Build .ai file
        original_path = Path(original) if original else None
        build_ai(pgf_source, output_path, original_path, meta)
        console.print(f"  Output: {output_path}")

    except Exception as e:
        console.print(f"  Error: {e}", style="red" if hasattr(console, 'print') else None)
        logging.debug("Full traceback:", exc_info=True)
        sys.exit(1)

    console.print("\nDone.")


if __name__ == "__main__":
    cli()
