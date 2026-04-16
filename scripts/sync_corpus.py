"""Copy a random sample of .ai files into a local test corpus.

The corpus lives at ``tests/_corpus/`` (gitignored) and is used by
``tests/test_corpus.py`` to verify the parser/exporter pipeline against
real-world Adobe Illustrator files.

Set AI_EXPORTER_SOURCE_DIR in .env or pass --source to override.

Usage:
    python scripts/sync_corpus.py                # default: 100 files, seed 42
    python scripts/sync_corpus.py --count 200
    python scripts/sync_corpus.py --seed 0       # 0 = unseeded (truly random)
    python scripts/sync_corpus.py --source /path/to/ai/files
    python scripts/sync_corpus.py --clean        # wipe corpus first
"""

from __future__ import annotations

import argparse
import os
import random
import shutil
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SOURCE = Path(os.environ.get("AI_EXPORTER_SOURCE_DIR", ""))
DEFAULT_DEST = PROJECT_ROOT / "tests" / "_corpus"
DEFAULT_COUNT = 100
DEFAULT_SEED = 42

# Files larger than this are skipped (network copies of huge files are slow
# and tend to be embedded raster nightmares rather than useful test inputs).
MAX_FILE_BYTES = 25 * 1024 * 1024  # 25 MB


def collect_candidates(source: Path, target_count: int, rng: random.Random) -> list[Path]:
    """Walk the source tree in random folder order and collect .ai paths.

    Stops once we have ~3x the target count of candidates so the final
    random.sample() draws from a wide pool without walking the whole tree
    (large source directories may have thousands of top-level folders).
    """
    print(f"  scanning {source} ...", flush=True)
    top_level = [d for d in source.iterdir() if d.is_dir()]
    rng.shuffle(top_level)
    print(f"  found {len(top_level)} top-level folders", flush=True)

    candidates: list[Path] = []
    target_pool = max(target_count * 3, target_count + 50)

    for i, folder in enumerate(top_level):
        if len(candidates) >= target_pool:
            break
        try:
            # rglob is recursive — picks up .ai files in subfolders too
            found = []
            for p in folder.rglob("*.ai"):
                try:
                    if p.is_file() and p.stat().st_size <= MAX_FILE_BYTES:
                        found.append(p)
                        if len(found) >= 5:  # cap per folder for breadth
                            break
                except OSError:
                    continue
            candidates.extend(found)
        except (OSError, PermissionError) as e:
            print(f"    skip {folder.name}: {e}", flush=True)
            continue

        if (i + 1) % 100 == 0:
            print(f"    walked {i + 1} folders, {len(candidates)} candidates", flush=True)

    print(f"  collected {len(candidates)} candidates", flush=True)
    return candidates


def safe_dest_name(src: Path, source_root: Path) -> str:
    """Build a flat, filesystem-safe destination filename that preserves origin."""
    try:
        rel = src.relative_to(source_root)
    except ValueError:
        rel = Path(src.name)
    # Flatten subdirs into the name with double-underscore separators so the
    # corpus is a single directory the test can iterate easily.
    parts = list(rel.parts)
    flat = "__".join(parts)
    # Strip characters that are awkward in filenames / pytest test ids
    for ch in "\"'<>|?*":
        flat = flat.replace(ch, "_")
    return flat


def copy_corpus(
    source: Path,
    dest: Path,
    count: int,
    seed: int,
    clean: bool,
) -> dict:
    if not source.exists():
        print(f"ERROR: source does not exist: {source}", file=sys.stderr)
        sys.exit(1)

    rng = random.Random(seed) if seed != 0 else random.Random()

    if clean and dest.exists():
        print(f"  cleaning {dest}", flush=True)
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)

    start = time.monotonic()
    candidates = collect_candidates(source, count, rng)

    if len(candidates) < count:
        print(
            f"  WARN: only found {len(candidates)} candidates, "
            f"requested {count}",
            flush=True,
        )
        picks = candidates
    else:
        picks = rng.sample(candidates, count)

    print(f"  copying {len(picks)} files to {dest} ...", flush=True)
    copied: list[Path] = []
    failures: list[tuple[Path, str]] = []
    total_bytes = 0

    for i, src in enumerate(picks, 1):
        name = safe_dest_name(src, source)
        out = dest / name
        try:
            shutil.copy2(src, out)
            copied.append(out)
            total_bytes += out.stat().st_size
        except (OSError, PermissionError) as e:
            failures.append((src, str(e)))
            print(f"    [{i}/{len(picks)}] FAIL {src.name}: {e}", flush=True)
            continue
        if i % 10 == 0 or i == len(picks):
            print(
                f"    [{i}/{len(picks)}] {total_bytes / 1e6:.1f} MB so far",
                flush=True,
            )

    elapsed = time.monotonic() - start
    print(
        f"  done: {len(copied)} copied, {len(failures)} failed, "
        f"{total_bytes / 1e6:.1f} MB, {elapsed:.1f}s",
        flush=True,
    )

    return {
        "source": str(source),
        "dest": str(dest),
        "requested": count,
        "candidates": len(candidates),
        "copied": len(copied),
        "failed": len(failures),
        "bytes": total_bytes,
        "elapsed_seconds": round(elapsed, 1),
        "seed": seed,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST)
    parser.add_argument("--count", type=int, default=DEFAULT_COUNT)
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help="random seed (0 = unseeded, default 42 for reproducibility)",
    )
    parser.add_argument("--clean", action="store_true", help="wipe dest first")
    args = parser.parse_args()

    summary = copy_corpus(
        source=args.source,
        dest=args.dest,
        count=args.count,
        seed=args.seed,
        clean=args.clean,
    )
    print()
    for k, v in summary.items():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
