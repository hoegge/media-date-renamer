"""Find sidecar files (.xmp, .aae) with no matching image/video and move them
to an "orphaned_sidecars" subfolder of the target directory after confirmation.

Matching uses the same rules as date_analyzer.py, so a sidecar that
date_analyzer would rename along with its media is never treated as orphaned.
"""
import os
import sys
from pathlib import Path

from date_analyzer import (
    IMAGE_EXTS,
    VIDEO_EXTS,
    SIDECAR_EXTS,
    media_key,
    sidecar_media_key,
)

ORPHAN_DIR_NAME = "orphaned_sidecars"


def find_orphans(directory):
    """Return sidecars whose folder has no matching image or video."""
    orphans = []
    for root, dirs, files in os.walk(directory):
        # Don't rescan sidecars that were already moved aside.
        dirs[:] = [d for d in dirs if d != ORPHAN_DIR_NAME]
        media_keys = set()
        sidecars = []
        for filename in files:
            ext = os.path.splitext(filename)[1].lower()
            path = Path(root) / filename
            if ext in SIDECAR_EXTS:
                sidecars.append(path)
            elif ext in IMAGE_EXTS or ext in VIDEO_EXTS:
                media_keys.add(media_key(path))
        for sidecar in sidecars:
            if sidecar_media_key(sidecar, media_keys) not in media_keys:
                orphans.append(sidecar)
    orphans.sort(key=lambda p: str(p).casefold())
    return orphans


def build_moves(directory, orphans):
    """Map each orphan into orphaned_sidecars/, keeping its relative folder path
    so files with the same name from different folders don't collide."""
    target_root = Path(directory) / ORPHAN_DIR_NAME
    return [(path, target_root / path.relative_to(directory)) for path in orphans]


def validate_moves(moves):
    seen = set()
    errors = []
    for source, destination in moves:
        key = str(destination).casefold()
        if key in seen:
            errors.append(f"Duplicate destination: {destination}")
        seen.add(key)
        if destination.exists():
            errors.append(f"Destination already exists: {destination}")
        if not source.is_file():
            errors.append(f"Source missing: {source}")
    return errors


def execute_moves(moves):
    """Move all files, rolling back the ones already moved if any move fails."""
    completed = []
    try:
        for source, destination in moves:
            if destination.exists():
                raise FileExistsError(destination)
            destination.parent.mkdir(parents=True, exist_ok=True)
            source.rename(destination)
            completed.append((source, destination))
    except OSError:
        for source, destination in reversed(completed):
            destination.rename(source)
        raise


def main():
    if len(sys.argv) < 2:
        print("Usage: python clean_sidecar.py <directory>")
        sys.exit(1)
    target_dir = Path(sys.argv[1])
    if not target_dir.is_dir():
        print(f"Not a directory: {target_dir}")
        sys.exit(1)
    print(f"Target dir: {target_dir}")

    orphans = find_orphans(target_dir)
    if not orphans:
        print("No orphaned sidecar files found.")
        return

    moves = build_moves(target_dir, orphans)
    print(f"\nOrphaned sidecars (no matching image or video):")
    print("-" * 80)
    for source, _ in moves:
        print(source.relative_to(target_dir))

    errors = validate_moves(moves)
    if errors:
        print("\nMoving blocked:")
        for error in errors:
            print(error)
        return

    print(f"\n{len(moves)} orphaned sidecar files found.")
    answer = input(f'Move them to "{target_dir / ORPHAN_DIR_NAME}"? Type yes to confirm: ')
    if answer.strip().lower() != 'yes':
        print("No files moved.")
        return
    try:
        execute_moves(moves)
    except OSError as error:
        print(f"Moving failed (completed moves were rolled back): {error}")
        return
    print(f"Moved {len(moves)} files.")


if __name__ == "__main__":
    main()
