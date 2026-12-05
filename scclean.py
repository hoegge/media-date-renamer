"""Move sidecar files (.xmp, .aae) out of the media folders after confirmation:

- sidecars with no matching image/video go to an "orphaned_sidecars" subfolder
- sidecars that do belong to an image/video go to a "sidecars" subfolder

Both subfolders are created in the target directory and keep the relative
folder path of each file. Afterwards only media files are left in the
original folders.

Matching uses the same rules as mdr.py, so a sidecar that
mdr would rename along with its media is never treated as orphaned.
"""
import os
import sys
from pathlib import Path

from mdr import (
    IMAGE_EXTS,
    VIDEO_EXTS,
    SIDECAR_EXTS,
    media_key,
    sidecar_media_key,
)

ORPHAN_DIR_NAME = "orphaned_sidecars"
SIDECAR_DIR_NAME = "sidecars"
SKIP_DIRS = {ORPHAN_DIR_NAME, SIDECAR_DIR_NAME}


def find_sidecars(directory):
    """Return (orphans, matched): sidecars without and with a matching image or video."""
    orphans = []
    matched = []
    for root, dirs, files in os.walk(directory):
        # Don't rescan sidecars that were already moved aside.
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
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
            if sidecar_media_key(sidecar, media_keys) in media_keys:
                matched.append(sidecar)
            else:
                orphans.append(sidecar)
    orphans.sort(key=lambda p: str(p).casefold())
    matched.sort(key=lambda p: str(p).casefold())
    return orphans, matched


def build_moves(directory, paths, dir_name):
    """Map each file into <directory>/<dir_name>/, keeping its relative folder path
    so files with the same name from different folders don't collide."""
    target_root = Path(directory) / dir_name
    return [(path, target_root / path.relative_to(directory)) for path in paths]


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


def print_moves(title, moves, target_dir):
    if not moves:
        return
    print(f"\n{title}:")
    print("-" * 80)
    for source, _ in moves:
        print(source.relative_to(target_dir))


def main():
    if len(sys.argv) < 2:
        print("Usage: python scclean.py <directory>")
        sys.exit(1)
    target_dir = Path(sys.argv[1])
    if not target_dir.is_dir():
        print(f"Not a directory: {target_dir}")
        sys.exit(1)
    print(f"Target dir: {target_dir}")

    orphans, matched = find_sidecars(target_dir)
    if not orphans and not matched:
        print("No sidecar files found.")
        return

    orphan_moves = build_moves(target_dir, orphans, ORPHAN_DIR_NAME)
    matched_moves = build_moves(target_dir, matched, SIDECAR_DIR_NAME)
    print_moves(f'Orphaned sidecars (no matching image or video) -> "{ORPHAN_DIR_NAME}"',
                orphan_moves, target_dir)
    print_moves(f'Sidecars with matching image or video -> "{SIDECAR_DIR_NAME}"',
                matched_moves, target_dir)

    moves = orphan_moves + matched_moves
    errors = validate_moves(moves)
    if errors:
        print("\nMoving blocked:")
        for error in errors:
            print(error)
        return

    print(f"\n{len(orphan_moves)} orphaned sidecars to "
          f'"{target_dir / ORPHAN_DIR_NAME}"')
    print(f"{len(matched_moves)} matched sidecars to "
          f'"{target_dir / SIDECAR_DIR_NAME}"')
    answer = input("Move them? Type yes to confirm: ")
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
