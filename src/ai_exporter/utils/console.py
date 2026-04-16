"""Rich terminal output utilities."""

from __future__ import annotations

import sys

try:
    from rich.console import Console
    from rich.table import Table
    from rich.panel import Panel
    from rich.progress import Progress, SpinnerColumn, TextColumn  # noqa: F401
    _rich_available = True
except ImportError:
    _rich_available = False


def get_console() -> Console:
    """Get a Rich console instance."""
    if _rich_available:
        return Console(stderr=True)
    # Fallback: basic console that just prints
    return _FallbackConsole()


class _FallbackConsole:
    """Minimal console fallback when Rich is not available."""

    def print(self, *args, **kwargs):
        kwargs.pop("style", None)
        print(*args, file=sys.stderr)

    def status(self, msg: str):
        return _FallbackStatus(msg)


class _FallbackStatus:
    def __init__(self, msg):
        print(msg, file=sys.stderr)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def update(self, msg):
        print(msg, file=sys.stderr)


def print_document_info(document, console=None):
    """Print document inspection info using Rich tables."""
    if console is None:
        console = get_console()

    if not _rich_available:
        _print_document_info_plain(document, console)
        return

    # Header
    console.print(Panel(
        f"[bold]{document.title or 'Untitled'}[/bold]\n"
        f"Version: {document.version}\n"
        f"Creator: {document.creator}\n"
        f"Color Mode: {document.color_mode}",
        title="AI Document",
    ))

    # Bounding box
    if document.bounding_box:
        bb = document.bounding_box
        console.print(f"  Dimensions: {bb.width} x {bb.height} pt "
                      f"({bb.width/72:.1f} x {bb.height/72:.1f} in)")

    # Layers
    if document.layers:
        table = Table(title="Layers")
        table.add_column("#", style="dim")
        table.add_column("Name")
        table.add_column("Visible")
        table.add_column("Locked")
        table.add_column("Objects", justify="right")

        for i, layer in enumerate(document.layers, 1):
            table.add_row(
                str(i),
                layer.name,
                "yes" if layer.visible else "[dim]no[/dim]",
                "[red]locked[/red]" if layer.locked else "no",
                str(len(layer.children)),
            )
        console.print(table)

    # Spot colors
    if document.spot_colors:
        table = Table(title="Spot Colors")
        table.add_column("Name")
        table.add_column("CMYK")
        table.add_column("RGB Hex")

        for sc in document.spot_colors:
            table.add_row(
                sc.name,
                f"({sc.cyan:.2f}, {sc.magenta:.2f}, {sc.yellow:.2f}, {sc.black:.2f})",
                sc.to_hex(),
            )
        console.print(table)

    # Fonts
    if document.fonts_used:
        console.print(f"\n  Fonts: {', '.join(document.fonts_used)}")

    # Object count
    total = sum(len(layer.children) for layer in document.layers)
    console.print(f"\n  Total top-level objects: {total}")


def _print_document_info_plain(document, console):
    """Plain text fallback for document info."""
    console.print("=== AI Document ===")
    console.print(f"Title: {document.title or 'Untitled'}")
    console.print(f"Version: {document.version}")
    console.print(f"Color Mode: {document.color_mode}")
    if document.bounding_box:
        bb = document.bounding_box
        console.print(f"Dimensions: {bb.width} x {bb.height} pt")
    console.print(f"Layers: {len(document.layers)}")
    for i, layer in enumerate(document.layers, 1):
        console.print(f"  {i}. {layer.name} ({len(layer.children)} objects)")
    if document.spot_colors:
        console.print("Spot Colors:")
        for sc in document.spot_colors:
            console.print(f"  - {sc.name}: {sc.to_hex()}")
    if document.fonts_used:
        console.print(f"Fonts: {', '.join(document.fonts_used)}")
