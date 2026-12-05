# MDR — Media Date Renamer

A small Python command-line utility that helps organize photo and video files by their real capture date.

It walks through a folder tree and uses the earliest date it finds for each file in:

- operating-system file dates
- EXIF metadata for JPG/PNG/TIFF images
- the embedded recording date ("Media created") in MP4/MOV videos
- matching Apple sidecar files such as `.xmp` and `.aae`

Then it previews a rename plan and, after confirmation, renames grouped files to a consistent `YYYY-MM-DD HH_MM_SS` format.

## Why use it?

If you have a folder full of media files that were copied from different devices, cloud backups, or exports, their names often do not match the actual capture time. This tool gives you a fast, non-destructive preview so you can sort and rename them consistently before changing anything.

## Features

- Scans nested directories recursively
- Identifies media files with `.jpg`, `.jpeg`, `.png`, `.tif`, `.tiff`, `.heic`, `.mp4`, and `.mov`
- Detects date metadata from EXIF, MP4/MOV metadata, and sidecar files
- Groups related files by stem name so media + sidecars stay together
- Prints a rename preview before any changes happen
- Validates potential collisions before renaming
- Renames only after you explicitly confirm with `yes`
- Leaves unmatched sidecars untouched
- Flags suspicious dates and writes a YAML report and a warnings log

## Requirements

- Python 3.13+
- Pillow and PyYAML (installed automatically from `pyproject.toml`)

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
or with uv:

```
uv run mdr.py "C:\path\to\photos"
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

If you typed `yes`, it asks one more question before renaming:

```text
Also set each file's modification date to the date in its new name? Type yes to confirm:
```

Type `yes` to also set the OS modification date of each renamed media file and its sidecars to the chosen date, so file managers that sort by date show them in capture order. The access date is kept and unmatched sidecars are left alone. Anything else, including just Enter, leaves the modification dates unchanged. Dates before 1970 can't be stored as a file date on Windows; those files are skipped and listed in the report.

## Suspicious dates and reports

A wrong camera clock can't be detected for certain, because the camera writes the EXIF date and the file date from the same clock. `mdr.py` flags dates that look wrong. Flagged files are marked with `!` and the warning codes in the preview:

| Code | Meaning |
|------|---------|
| `no_metadata_date` | No date in the file or a sidecar; only OS file dates were available |
| `too_old` | An embedded date is before 1995 (camera clock probably never set) |
| `in_future` | A date is in the future |
| `after_os_creation` | The capture date is later than the date the file was created on this disk (camera clock ahead?) |
| `chosen_before_capture` | The earliest date, used for the name, is more than a day before the capture date in the metadata |
| `folder_outlier` | The date is far from the other files in the same folder (outside 3 × the interquartile range, at least 30 days; folders with 5+ files) |
| `media_suspicious` | (sidecars only) the media file this sidecar belongs to has warnings |

Every run writes two files to the top of the processed folder, whether or not you rename. Both tools ignore them on later runs:

- `mdr_<date>_<time>.log`: one line per warning, for reading.
- `mdr_<date>_<time>.yaml`: one entry per file, for scripts or an agent to do cleanup afterwards. Each entry has:
  - `path` and `new_path`
  - `renamed`
  - `modification_date_set`: whether the OS modification date was changed to the chosen date
  - `suspicious` (true/false)
  - `group`: files sharing a name, such as a JPG and its sidecars
  - `camera` (EXIF make and model)
  - all `dates` found: OS creation and modification, each EXIF tag, Apple and MP4 video dates, sidecar
  - `earliest_in_file` and `chosen` (source and timestamp)
  - `warnings` (code and message)

  The `run` section at the top holds the target folder, the status (`renamed`, `not_renamed`, `blocked` or `failed_rolled_back`) and the counts.

## Moving sidecars out of the way

`scclean.py` moves all `.xmp` / `.aae` sidecar files out of the media folders, so only the images and videos are left. It uses the same matching rules as `mdr.py` to sort them:

- sidecars with no matching image or video in the same folder go to `orphaned_sidecars`
- sidecars that belong to an image or video go to `sidecars`

```bash
python scclean.py "C:\path\to\photos"
```

It lists both groups and asks for confirmation. If you type `yes`, it moves them into the two folders under the target directory. The original subfolder structure is kept inside each folder, so files with the same name from different folders don't collide. If any move fails, the files already moved are moved back. Running it again skips both folders.

Run `mdr.py` before `scclean.py`: once the sidecars are moved, `mdr.py` can no longer rename them together with their media.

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
- HEIC files are recognized, but Pillow can't read their EXIF without the `pillow-heif` add-on, so they get OS file dates only (flagged `no_metadata_date`).
- Camera memory cards (FAT) store file times rounded down to 2 seconds, so the file modification date can be 1 second before the EXIF date and win the earliest-date rule.
- Duplicate or occupied destination names are blocked before renaming.
- Unmatched sidecar files are reported separately and left unchanged.
- This is intended for organizing media collections, not for editing original metadata.

## Example output

```text
File                                                       | Date                 | Source             | New filename
------------------------------------------------------------------------------------------------------------------------------
2024/IMG_0013.JPG                                         | 1980-01-01 00:00:00 | EXIF Date          | 1980-01-01 00_00_00 IMG_0013.JPG  ! too_old
2024/IMG_0012.JPG                                         | 2024-06-03 10:45:12 | EXIF Date          | 2024-06-03 10_45_12 IMG_0012.JPG
2024/IMG_0012.xmp                                         | 2024-06-03 10:45:12 | Sidecar            | 2024-06-03 10_45_12 IMG_0012.xmp

3 files to rename; 0 unmatched sidecars left unchanged.
1 media files have suspicious dates (marked with !).
Rename these files? Type yes to confirm: yes
Also set each file's modification date to the date in its new name? Type yes to confirm: yes
Renamed 3 files.
Set the modification date of 3 files.

Report:   D:\Family\Vacations\mdr_2026-12-05_130102.yaml
Warnings: D:\Family\Vacations\mdr_2026-12-05_130102.log
```

## License

This project is provided as-is for local use and organization of personal media files.
