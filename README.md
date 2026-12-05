# MDR — Media Date Renamer

A small Python command-line utility that helps organize photo and video files by their real capture date.

It walks through a folder tree, looks for the earliest reliable timestamp from:

- operating-system file dates
- EXIF metadata for JPG/PNG images
- the embedded recording date ("Media created") in MP4/MOV videos
- matching Apple sidecar files such as `.xmp` and `.aae`
- filename patterns used by some camera exports

Then it previews a rename plan and, after confirmation, renames grouped files to a consistent `YYYY-MM-DD HH_MM_SS` format.

## Why use it?

If you have a folder full of media files that were copied from different devices, cloud backups, or exports, their names often do not match the actual capture time. This tool gives you a fast, non-destructive preview so you can sort and rename them consistently before changing anything.

## Features

- Scans nested directories recursively
- Identifies media files with `.jpg`, `.jpeg`, `.png`, `.heic`, `.mp4`, and `.mov`
- Detects date metadata from EXIF, MP4/MOV metadata, and sidecar files
- Groups related files by stem name so media + sidecars stay together
- Prints a rename preview before any changes happen
- Validates potential collisions before renaming
- Renames only after you explicitly confirm with `yes`
- Leaves unmatched sidecars untouched

## Requirements

- Python 3.13+
- Pillow (installed automatically from `pyproject.toml`)

## Installation

From the project root, create a virtual environment and install the package dependencies:

```bash
python -m venv .venv
# On macOS/Linux:
source .venv/bin/activate
# On Windows:
.\.venv\Scripts\activate
pip install -e .
```

If you use `uv`, this project also works with:

```bash
uv sync
```

## Usage

Run the script against the directory you want to clean up:

```bash
python mdr.py "C:\path\to\photos"
```

Example:

```bash
python mdr.py "D:\Family\Vacations"
```

The tool will print a table showing each file, the date it found, the source used (`Creation Date`, `Modification Date`, `EXIF Date`, `Media Created`, `Sidecar Date`, etc.), and the proposed new filename.

Then it will ask:

```text
Rename these files? Type yes to confirm:
```

Type `yes` to apply the renames. Anything else leaves the files unchanged.

## Cleaning up orphaned sidecars

`scclean.py` finds `.xmp` / `.aae` sidecar files that have no matching image or video in the same folder. It uses the same matching rules as `mdr.py`.

```bash
python scclean.py "C:\path\to\photos"
```

It lists the orphaned sidecars and asks for confirmation. If you type `yes`, it moves them into an `orphaned_sidecars` folder under the target directory. The original subfolder structure is kept inside that folder, so files with the same name from different folders don't collide. Running it again skips the `orphaned_sidecars` folder.

## How the naming works

Files are renamed using a single timestamp shared across a stem group:

```text
2025-07-12 14_35_22 IMG_1234.jpg
2025-07-12 14_35_22 IMG_1234.xmp
```

This keeps matching media and sidecar files together and makes ordering in file explorers much easier.

## Notes

- The tool previews instead of making changes automatically.
- For videos, Apple's `com.apple.quicktime.creationdate` (local time at recording, written by iPhones) is preferred. Otherwise the standard MP4/MOV creation time is used. That value is stored in UTC and converted to this computer's time zone, so videos recorded in another time zone are shown in local time here. Some cameras write local time into that UTC field, which shifts the date by the time zone offset.
- Duplicate or occupied destination names are blocked before renaming.
- Unmatched sidecar files are reported separately and left unchanged.
- This is intended for organizing media collections, not for editing original metadata.

## Example output

```text
File                                                       | Date                 | Source             | New filename
------------------------------------------------------------------------------------------------------------------------------
2024/IMG_0012.JPG                                         | 2024-06-03 10:45:12 | EXIF Date          | 2024-06-03 10_45_12 IMG_0012.JPG
2024/IMG_0012.xmp                                         | 2024-06-03 10:45:12 | Sidecar            | 2024-06-03 10_45_12 IMG_0012.xmp

2 files to rename; 0 unmatched sidecars left unchanged.
Rename these files? Type yes to confirm:
```

## License

This project is provided as-is for local use and organization of personal media files.
