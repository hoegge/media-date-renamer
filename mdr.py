import io
import os
import re
import datetime
import statistics
import struct
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

import yaml

# Ensure stdout uses UTF-8 for filenames with special characters
if sys.stdout.encoding != 'utf-8':
    sys.stdout.reconfigure(encoding='utf-8')


# Try to import Pillow for EXIF data
try:
    from PIL import Image
    PILLOW_AVAILABLE = True
except ImportError:
    PILLOW_AVAILABLE = False

# Configuration
IMAGE_EXTS = {'.jpg', '.jpeg', '.png', '.tif', '.tiff', '.heic'}
VIDEO_EXTS = {'.mp4', '.mov'}
SIDECAR_EXTS = {'.xmp', '.aae'}

def parse_date(date_str):
    """Attempts to parse various date string formats into a datetime object."""
    if not date_str:
        return None
    
    # Common formats found in XMP and EXIF
    formats = [
        "%Y:%m:%d %H:%M:%S", 
        "%Y-%m-%dT%H:%M:%S", 
        "%Y-%m-%d %H:%M:%S", 
        "%Y-%m-%d",
        "%Y:%m:%d"
    ]
    
    # Clean string (remove offsets like +02:00)
    date_str = re.sub(r'Z$|([+-]\d{2}:?\d{2})$', '', date_str.strip())
    # Drop fractional seconds so the time is kept instead of falling back to date-only
    date_str = re.sub(r'(\d{2}:\d{2}:\d{2})\.\d+$', r'\1', date_str)

    for fmt in formats:
        try:
            return datetime.datetime.strptime(date_str, fmt)
        except ValueError:
            continue
            
    # Fallback: Try to find anything that looks like a date using regex
    match = re.search(r'(\d{4})[-:/](\d{2})[-:/](\d{2})', date_str)
    if match:
        try:
            return datetime.datetime(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            pass
            
    return None

def get_os_dates(file_path):
    """Gets creation and modification dates from the OS."""
    stat = os.stat(file_path)
    return {
        "Creation Date": datetime.datetime.fromtimestamp(stat.st_ctime),
        "Modification Date": datetime.datetime.fromtimestamp(stat.st_mtime)
    }

EXIF_DATE_TAGS = {
    36867: "exif_datetime_original",   # "Date taken" in Windows
    36868: "exif_datetime_digitized",
    306: "exif_datetime",              # last changed
}


def exif_text(value):
    if isinstance(value, bytes):
        value = value.decode('utf-8', errors='ignore')
    return value.strip('\x00 ') if isinstance(value, str) else None


def get_exif_info(file_path):
    """Returns ({tag name: datetime}, camera name or None) from EXIF metadata."""
    dates = {}
    camera = None
    if not PILLOW_AVAILABLE:
        return dates, camera
    try:
        with open(file_path, 'rb') as f:
            with Image.open(f) as img:
                exif = img.getexif()
                if not exif:
                    return dates, camera
                # DateTimeOriginal and DateTimeDigitized normally live in the
                # Exif IFD rather than the top-level image tags.
                exif_ifd = exif.get_ifd(34665)
                for tag, name in EXIF_DATE_TAGS.items():
                    value = exif_text(exif_ifd.get(tag) or exif.get(tag))
                    parsed = parse_date(value) if value else None
                    if parsed:
                        dates[name] = parsed
                make, model = exif_text(exif.get(271)), exif_text(exif.get(272))
                # Models often repeat the make ("Canon" + "Canon PowerShot S95")
                if model and make and not model.lower().startswith(make.lower()):
                    model = f"{make} {model}"
                camera = model or make or None
    except Exception:
        pass
    return dates, camera


def get_exif_date(file_path):
    """Extracts the oldest available photo date from EXIF metadata."""
    dates, _ = get_exif_info(file_path)
    return min(dates.values()) if dates else None

QUICKTIME_EPOCH = datetime.datetime(1904, 1, 1, tzinfo=datetime.timezone.utc)
APPLE_CREATION_KEY = 'com.apple.quicktime.creationdate'


def iter_boxes(f, start, end):
    """Yield (type, payload_start, box_end) for MP4/QuickTime boxes in f[start:end]."""
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        header = f.read(8)
        if len(header) < 8:
            return
        size, box_type = struct.unpack('>I4s', header)
        payload = pos + 8
        if size == 1:  # 64-bit size follows the type
            large = f.read(8)
            if len(large) < 8:
                return
            size = struct.unpack('>Q', large)[0]
            payload += 8
        elif size == 0:  # box runs to the end of its container
            size = end - pos
        if size < payload - pos or pos + size > end:
            return  # malformed
        yield box_type, payload, pos + size
        pos += size


def get_apple_creation_date(meta):
    """Read com.apple.quicktime.creationdate from the bytes of a moov/meta box."""
    # QuickTime meta boxes start directly with hdlr; ISO ones have 4 bytes version/flags first.
    start = 0 if meta[4:8] == b'hdlr' else 4
    f = io.BytesIO(meta)
    keys = []
    values = {}
    for box_type, payload, box_end in iter_boxes(f, start, len(meta)):
        if box_type == b'keys':
            count = struct.unpack_from('>I', meta, payload + 4)[0]
            pos = payload + 8
            for _ in range(count):
                size = struct.unpack_from('>I', meta, pos)[0]
                if size < 8:
                    break
                keys.append(meta[pos + 8:pos + size].decode('utf-8', errors='ignore'))
                pos += size
        elif box_type == b'ilst':
            for item_type, item_payload, item_end in iter_boxes(f, payload, box_end):
                index = struct.unpack('>I', item_type)[0]  # 1-based index into keys
                for data_type, data_payload, data_end in iter_boxes(f, item_payload, item_end):
                    if data_type == b'data':
                        # Skip 4 bytes type indicator + 4 bytes locale
                        values[index] = meta[data_payload + 8:data_end]
    for index, value in values.items():
        if 0 < index <= len(keys) and keys[index - 1] == APPLE_CREATION_KEY:
            return parse_date(value.decode('utf-8', errors='ignore'))
    return None


def get_video_date(file_path):
    """Extracts the recording date ("Media created") from MP4/MOV metadata.

    Prefers Apple's creationdate (local time of recording) over the mvhd
    creation time, which is stored in UTC and converted to this computer's
    local time zone.
    """
    dates = get_video_dates(file_path)
    return dates.get("apple_creationdate") or dates.get("mvhd_creation_time")


def get_video_dates(file_path):
    """Returns {"apple_creationdate": ..., "mvhd_creation_time": ...} (where found)."""
    dates = {}
    try:
        with open(file_path, 'rb') as f:
            file_end = os.fstat(f.fileno()).st_size
            moov = next(((p, e) for t, p, e in iter_boxes(f, 0, file_end) if t == b'moov'), None)
            if not moov:
                return dates
            metas = []
            for box_type, payload, box_end in iter_boxes(f, *moov):
                if box_type == b'meta':  # iPhone: moov/meta
                    metas.append((payload, box_end))
                elif box_type == b'udta':  # other writers: moov/udta/meta
                    metas += [(p, e) for t, p, e in iter_boxes(f, payload, box_end) if t == b'meta']
                elif box_type == b'mvhd':
                    f.seek(payload)
                    data = f.read(12)
                    if data[0] == 1:
                        seconds = struct.unpack_from('>Q', data, 4)[0]
                    else:
                        seconds = struct.unpack_from('>I', data, 4)[0]
                    created = QUICKTIME_EPOCH + datetime.timedelta(seconds=seconds)
                    # 0 (= 1904) means the camera did not set it
                    if created.year >= 1970:
                        dates["mvhd_creation_time"] = created.astimezone().replace(tzinfo=None)
            for payload, box_end in metas:
                if box_end - payload < 16 * 1024 * 1024:
                    f.seek(payload)
                    apple_date = get_apple_creation_date(f.read(box_end - payload))
                    if apple_date:
                        dates["apple_creationdate"] = apple_date
                        break
    except Exception:
        pass
    return dates


def get_sidecar_date(media_file_path):
    """Searches for dates in .xmp or .aae sidecar files."""
    base_path = Path(media_file_path).with_suffix('')
    
    for ext in SIDECAR_EXTS:
        sidecar = base_path.with_suffix(ext)
        if sidecar.exists():
            try:
                with open(sidecar, 'r', encoding='utf-8', errors='ignore') as f:
                    content = f.read()
                    # Search for common date patterns in XML/text
                    # Look for <photoshop:DateCreated> or similar tags
                    date_matches = re.findall(r'(?:DateCreated|ModifyDate|DateTime)>([^<]+)<', content)
                    for match in date_matches:
                        parsed = parse_date(match)
                        if parsed:
                            return parsed
                            
                    # General date pattern search as fallback
                    general_matches = re.findall(r'(\d{4}[-:/]\d{2}[-:/]\d{2}(?:[ T]\d{2}:\d{2}:\d{2})?)', content)
                    for match in general_matches:
                        parsed = parse_date(match)
                        if parsed:
                            return parsed
            except Exception:
                continue
    return None

TIMESTAMP_PREFIX = re.compile(r'^\d{4}-\d{2}-\d{2} \d{2}_\d{2}_\d{2} ')


def without_timestamp(filename):
    """Keep a second run from adding another timestamp to an already renamed file."""
    return TIMESTAMP_PREFIX.sub('', filename, count=1)


def media_key(path):
    """Stem used to group media and sidecars, ignoring case and our timestamp prefix."""
    return without_timestamp(Path(path).stem).casefold()


def sidecar_media_key(sidecar, media_keys):
    """Return the media key a sidecar belongs to (may not be in media_keys if unmatched)."""
    key = media_key(sidecar)
    is_aae = Path(sidecar).suffix.lower() == '.aae'
    # Apple edit sidecars often append O to the matching media stem.
    if key not in media_keys and is_aae and key.endswith('o'):
        key = key[:-1]
    # Other Apple exports put the O after IMG_ instead (IMG_O1234.aae).
    if key not in media_keys and is_aae and key.startswith('img_o'):
        key = 'img_' + key[5:]
    # Numbered copies of a sidecar can accompany the unnumbered media.
    if key not in media_keys:
        base = re.sub(r' \(\d+\)$', '', key)
        if base in media_keys:
            key = base
    return key


# --- Suspicious-date checks -------------------------------------------------

SUSPICIOUS_BEFORE = datetime.datetime(1995, 1, 1)  # before consumer digital cameras
TOLERANCE = datetime.timedelta(days=1)             # time zones, FAT rounding etc.
OUTLIER_MIN_FILES = 5                              # folders smaller than this are not checked
OUTLIER_MIN_MARGIN = datetime.timedelta(days=30)

# The date that best describes the capture, in order of preference
CAPTURE_KEYS = ("exif_datetime_original", "exif_datetime_digitized",
                "apple_creationdate", "mvhd_creation_time", "exif_datetime")


def fmt(date):
    return f"{date:%Y-%m-%d %H:%M:%S}"


def collect_dates(path, ext):
    """Return ({name: datetime} of every date found for a media file, camera name)."""
    os_dates = get_os_dates(path)
    found = {"os_creation": os_dates["Creation Date"],
             "os_modification": os_dates["Modification Date"]}
    camera = None
    if ext in IMAGE_EXTS:
        exif_dates, camera = get_exif_info(path)
        found.update(exif_dates)
    else:
        found.update(get_video_dates(path))
    sidecar_d = get_sidecar_date(path)
    if sidecar_d:
        found["sidecar"] = sidecar_d
    return found, camera


def candidate_dates(found):
    """Dates competing in the earliest-date rule, keyed by source label."""
    candidates = {"Creation Date": found["os_creation"],
                  "Modification Date": found["os_modification"]}
    exif = [found[name] for name in EXIF_DATE_TAGS.values() if name in found]
    if exif:
        candidates["EXIF Date"] = min(exif)
    media = found.get("apple_creationdate") or found.get("mvhd_creation_time")
    if media:
        candidates["Media Created"] = media
    if "sidecar" in found:
        candidates["Sidecar Date"] = found["sidecar"]
    return candidates


def file_warnings(found, chosen_date, chosen_source, now):
    """Return [(code, message)] for dates of one media file that look wrong."""
    warnings = []
    embedded = {k: v for k, v in found.items() if not k.startswith("os_")}
    capture = next(((k, found[k]) for k in CAPTURE_KEYS if k in found), None)
    if not embedded:
        warnings.append(("no_metadata_date",
                         f"No date stored in the file or a sidecar; using OS file date "
                         f"({chosen_source} {fmt(chosen_date)})"))
    for key, value in embedded.items():
        if value < SUSPICIOUS_BEFORE:
            warnings.append(("too_old", f"{key} {fmt(value)} is before {SUSPICIOUS_BEFORE.year}; "
                                        f"camera clock probably not set"))
    for key, value in found.items():
        if value > now + TOLERANCE:
            warnings.append(("in_future", f"{key} {fmt(value)} is in the future"))
    if capture:
        key, value = capture
        if value > found["os_creation"] + TOLERANCE:
            warnings.append(("after_os_creation",
                             f"{key} {fmt(value)} is later than the OS creation date "
                             f"{fmt(found['os_creation'])}; camera clock ahead?"))
        if chosen_date < value - TOLERANCE:
            days = (value - chosen_date).total_seconds() / 86400
            warnings.append(("chosen_before_capture",
                             f"Chosen date ({chosen_source} {fmt(chosen_date)}) is {days:.1f} days "
                             f"before {key} {fmt(value)}"))
    # One warning per code, so e.g. several too-old EXIF tags give a single entry
    merged = {}
    for code, message in warnings:
        merged.setdefault(code, []).append(message)
    return [(code, "; ".join(messages)) for code, messages in merged.items()]


def folder_outliers(group_dates):
    """Return {group id: (q1, q3)} for groups whose date is far from the rest of the folder.

    Uses far-out fences (3 x interquartile range, at least OUTLIER_MIN_MARGIN)."""
    if len(group_dates) < OUTLIER_MIN_FILES:
        return {}
    epoch = datetime.datetime(1970, 1, 1)
    seconds = sorted((d - epoch).total_seconds() for d in group_dates.values())
    q1, _, q3 = statistics.quantiles(seconds, n=4)
    margin = max(3 * (q3 - q1), OUTLIER_MIN_MARGIN.total_seconds())
    q1_date = epoch + datetime.timedelta(seconds=q1)
    q3_date = epoch + datetime.timedelta(seconds=q3)
    return {gid: (q1_date, q3_date) for gid, d in group_dates.items()
            if not q1 - margin <= (d - epoch).total_seconds() <= q3 + margin}


# --- Plan ---------------------------------------------------------------------

def build_plan(directory):
    """Return (records, renames).

    records: one dict per media file, matched sidecar and unmatched sidecar, in display
    order, with all dates found, the chosen date and any warnings.
    renames: (source, destination) pairs for files whose name changes.
    """
    now = datetime.datetime.now()
    groups = {}
    orphan_sidecars = []
    for root, dirs, files in os.walk(directory):
        media_by_stem = {}
        sidecars = []
        for filename in files:
            ext = os.path.splitext(filename)[1].lower()
            path = Path(root) / filename
            if ext in SIDECAR_EXTS:
                sidecars.append(path)
                continue
            if ext not in IMAGE_EXTS and ext not in VIDEO_EXTS:
                continue

            found, camera = collect_dates(path, ext)
            dates = candidate_dates(found)
            source = min(dates, key=dates.get)
            key = media_key(path)
            group = media_by_stem.setdefault(key, {"media": [], "sidecars": []})
            group["media"].append({"path": path, "found": found, "camera": camera,
                                   "file_date": dates[source], "file_source": source})

        for sidecar in sidecars:
            key = sidecar_media_key(sidecar, media_by_stem)
            if key in media_by_stem:
                media_by_stem[key]["sidecars"].append(sidecar)
            else:
                orphan_sidecars.append(sidecar)
        for key, group in media_by_stem.items():
            # One timestamp for a shared stem keeps JPG/MOV/sidecar names together.
            first = min(group["media"], key=lambda m: m["file_date"])
            group["date"], group["source"] = first["file_date"], first["file_source"]
            groups[(root, key)] = group

    # Outliers are judged per folder on the dates that end up in the filenames.
    by_folder = {}
    for (root, key), group in groups.items():
        by_folder.setdefault(root, {})[(root, key)] = group["date"]
    outliers = {}
    for folder_dates in by_folder.values():
        outliers.update(folder_outliers(folder_dates))

    records = []
    renames = []
    for gid, group in groups.items():
        date, source = group["date"], group["source"]
        prefix = f"{date:%Y-%m-%d %H_%M_%S} "
        group_warnings = False
        for media in group["media"]:
            warnings = file_warnings(media["found"], date, source, now)
            if gid in outliers:
                q1, q3 = outliers[gid]
                warnings.append(("folder_outlier",
                                 f"Date {fmt(date)} is far from the other files in this folder "
                                 f"(the middle half is {fmt(q1)} to {fmt(q3)})"))
            group_warnings = group_warnings or bool(warnings)
            media["warnings"] = warnings
        media_names = [m["path"].name for m in group["media"]]
        entries = [(m["path"], "media", m) for m in group["media"]]
        entries += [(p, "sidecar", None) for p in group["sidecars"]]
        for path, kind, media in entries:
            destination = path.with_name(prefix + without_timestamp(path.name))
            if media:
                warnings = media["warnings"]
            elif group_warnings:
                warnings = [("media_suspicious",
                             f"Shares the date of {', '.join(media_names)}, which has warnings")]
            else:
                warnings = []
            records.append({
                "path": path, "kind": kind, "group": os.path.join(os.path.abspath(gid[0]), gid[1]),
                "camera": media["camera"] if media else None,
                "found": media["found"] if media else {},
                "file_date": (media["file_source"], media["file_date"]) if media else None,
                "chosen": (source if media else "Sidecar", date),
                "chosen_from": source,
                "destination": destination,
                "warnings": warnings,
            })
            if destination != path:
                renames.append((path, destination))

    records.sort(key=lambda r: (r["chosen"][1], str(r["path"]).casefold()))
    for path in sorted(orphan_sidecars, key=lambda p: str(p).casefold()):
        records.append({"path": path, "kind": "unmatched_sidecar", "group": None, "camera": None,
                        "found": {}, "file_date": None, "chosen": None, "chosen_from": None,
                        "destination": path, "warnings": []})
    return records, renames


def validate_plan(renames):
    """Reject duplicate or occupied destinations before changing any files."""
    seen = set()
    errors = []
    for source, destination in renames:
        key = str(destination).casefold()
        if key in seen:
            errors.append(f"Duplicate destination: {destination}")
        seen.add(key)
        if len(destination.name) > 255:
            errors.append(f"Filename too long: {destination}")
        if destination.exists():
            errors.append(f"Destination already exists: {destination}")
        if not source.is_file():
            errors.append(f"Source missing: {source}")
    return errors


def execute_plan(renames):
    completed = []
    try:
        for source, destination in renames:
            if destination.exists():
                raise FileExistsError(destination)
            source.rename(destination)
            completed.append((source, destination))
    except OSError:
        for source, destination in reversed(completed):
            destination.rename(source)
        raise


def set_modification_dates(records):
    """Set the OS modification date of each renamed media file and sidecar to its
    chosen date, so files sort by date in file managers. The access date is kept.

    Returns (set, skipped) lists of records. Dates the OS can't store (before
    1970 on Windows) are skipped. On failure, dates already changed are restored."""
    done = []
    skipped = []
    try:
        for r in records:
            if r["chosen"] is None:  # unmatched sidecar: left untouched
                continue
            try:
                new_ns = int(r["chosen"][1].timestamp()) * 1_000_000_000
            except (OSError, OverflowError, ValueError):
                skipped.append(r)
                continue
            path = r["destination"]
            stat = path.stat()
            if stat.st_mtime_ns == new_ns:
                continue
            os.utime(path, ns=(stat.st_atime_ns, new_ns))
            done.append((r, stat))
    except OSError:
        for r, stat in reversed(done):
            os.utime(r["destination"], ns=(stat.st_atime_ns, stat.st_mtime_ns))
        raise
    return [r for r, _ in done], skipped


# --- Reports ------------------------------------------------------------------

def write_reports(target_dir, records, status, errors, report_dir, started, mtime_set=()):
    """Write mdr_<time>.yaml (every file) and mdr_<time>.log (warnings only).

    mtime_set: records whose OS modification date was set to the chosen date."""
    stamp = f"{started:%Y-%m-%d_%H%M%S}"
    yaml_path = Path(report_dir) / f"mdr_{stamp}.yaml"
    log_path = Path(report_dir) / f"mdr_{stamp}.log"
    renamed = status == "renamed"
    mtime_set_ids = {id(r) for r in mtime_set}

    files = []
    for r in records:
        entry = {
            "path": os.path.abspath(r["path"]),
            "kind": r["kind"],
            "new_path": os.path.abspath(r["destination"]),
            "renamed": renamed and r["destination"] != r["path"],
            "modification_date_set": id(r) in mtime_set_ids,
            "suspicious": bool(r["warnings"]),
        }
        if r["group"]:
            entry["group"] = r["group"]
        if r["camera"]:
            entry["camera"] = r["camera"]
        if r["found"]:
            entry["dates"] = {k: fmt(v) for k, v in r["found"].items()}
        if r["file_date"]:
            entry["earliest_in_file"] = {"source": r["file_date"][0], "timestamp": fmt(r["file_date"][1])}
        if r["chosen"]:
            entry["chosen"] = {"source": r["chosen_from"], "timestamp": fmt(r["chosen"][1])}
        entry["warnings"] = [{"code": c, "message": m} for c, m in r["warnings"]]
        files.append(entry)

    report = {
        "run": {
            "tool": "mdr",
            "started": fmt(started),
            "target_dir": os.path.abspath(target_dir),
            "status": status,
            "files": len(records),
            "renames_planned": sum(r["destination"] != r["path"] for r in records),
            "modification_dates_set": len(mtime_set_ids),
            "suspicious_files": sum(bool(r["warnings"]) for r in records),
            "errors": errors,
        },
        "files": files,
    }
    with open(yaml_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(report, f, sort_keys=False, allow_unicode=True, width=1000)

    with open(log_path, "w", encoding="utf-8") as f:
        f.write(f"mdr {fmt(started)}  target: {os.path.abspath(target_dir)}  status: {status}\n")
        for error in errors:
            f.write(f"ERROR    {error}\n")
        for r in records:
            for code, message in r["warnings"]:
                if code != "media_suspicious":
                    f.write(f"WARNING  {os.path.abspath(r['path'])}  [{code}] {message}\n")
    return yaml_path, log_path


# --- Command line -------------------------------------------------------------

def main():
    if len(sys.argv) > 1:
        target_dir = sys.argv[1]
    else:
        print("Usage: python mdr.py <directory>")
        sys.exit(1)
    started = datetime.datetime.now()
    print("Target dir: " + target_dir)
    records, renames = build_plan(target_dir)
    print(f"{'File':<60} | {'Date':<19} | {'Source':<17} | New filename")
    print("-" * 120)
    for r in records:
        try:
            relative = r["path"].relative_to(target_dir)
        except ValueError:
            relative = r["path"]
        if r["chosen"] is None:
            print(f"{str(relative):<60} | {'':19} | {'Unmatched sidecar':<17} | (unchanged)")
            continue
        source, date = r["chosen"]
        codes = [c for c, _ in r["warnings"] if c != "media_suspicious"]
        flag = f"  ! {', '.join(codes)}" if codes else ""
        print(f"{str(relative):<60} | {fmt(date)} | {source:<17} | {r['destination'].name}{flag}")

    suspicious = sum(1 for r in records if r["kind"] == "media" and r["warnings"])
    orphans = sum(1 for r in records if r["kind"] == "unmatched_sidecar")
    errors = validate_plan(renames)

    def finish(status, mtime_set=()):
        yaml_path, log_path = write_reports(target_dir, records, status, errors, target_dir,
                                            started, mtime_set)
        print(f"\nReport:   {yaml_path}\nWarnings: {log_path}")

    if errors:
        print("\nRenaming blocked:")
        for error in errors:
            print(error)
        finish("blocked")
        return
    print(f"\n{len(renames)} files to rename; {orphans} unmatched sidecars left unchanged.")
    if suspicious:
        print(f"{suspicious} media files have suspicious dates (marked with !).")
    if input("Rename these files? Type yes to confirm: ").strip().lower() != 'yes':
        print("No files renamed.")
        finish("not_renamed")
        return
    set_mtimes = input("Also set each file's modification date to the date in its new name? "
                       "Type yes to confirm: ").strip().lower() == 'yes'
    try:
        execute_plan(renames)
    except OSError as error:
        print(f"Renaming failed (completed renames were rolled back): {error}")
        errors.append(f"Renaming failed: {error}")
        finish("failed_rolled_back")
        return
    print(f"Renamed {len(renames)} files.")
    mtime_set = []
    if set_mtimes:
        try:
            mtime_set, skipped = set_modification_dates(records)
            print(f"Set the modification date of {len(mtime_set)} files.")
            for r in skipped:
                message = f"Modification date not set for {r['destination']}: " \
                          f"{fmt(r['chosen'][1])} can't be stored as a file date"
                print(message)
                errors.append(message)
        except OSError as error:
            print(f"Setting modification dates failed (changed dates were restored): {error}")
            errors.append(f"Setting modification dates failed: {error}")
    else:
        print("Modification dates left unchanged.")
    finish("renamed", mtime_set)


if __name__ == "__main__":
    main()
