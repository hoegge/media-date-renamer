import io
import os
import re
import datetime
import struct
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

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
IMAGE_EXTS = {'.jpg', '.jpeg', '.png', '.heic'}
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

def get_exif_date(file_path):
    """Extracts the oldest available photo date from EXIF metadata."""
    if not PILLOW_AVAILABLE:
        return None
    
    try:
        with open(file_path, 'rb') as f:
            with Image.open(f) as img:
                exif = img.getexif()
                if not exif:
                    return None
                # DateTimeOriginal and DateTimeDigitized normally live in the
                # Exif IFD rather than the top-level image tags.
                exif_ifd = exif.get_ifd(34665)
                values = [exif_ifd.get(tag) or exif.get(tag)
                          for tag in (36867, 36868, 306)]
                dates = []
                for value in values:
                    if isinstance(value, bytes):
                        value = value.decode('utf-8', errors='ignore')
                    if isinstance(value, str):
                        parsed = parse_date(value)
                        if parsed:
                            dates.append(parsed)
                return min(dates) if dates else None
    except Exception:
        pass
    return None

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
    try:
        with open(file_path, 'rb') as f:
            file_end = os.fstat(f.fileno()).st_size
            moov = next(((p, e) for t, p, e in iter_boxes(f, 0, file_end) if t == b'moov'), None)
            if not moov:
                return None
            mvhd_date = None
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
                        mvhd_date = created.astimezone().replace(tzinfo=None)
            for payload, box_end in metas:
                if box_end - payload < 16 * 1024 * 1024:
                    f.seek(payload)
                    apple_date = get_apple_creation_date(f.read(box_end - payload))
                    if apple_date:
                        return apple_date
            return mvhd_date
    except Exception:
        return None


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


def build_plan(directory):
    """Return sorted preview rows, proposed renames, and unmatched sidecars."""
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

            dates = {}
            dates.update(get_os_dates(path))
            if ext in IMAGE_EXTS:
                exif_d = get_exif_date(path)
                if exif_d:
                    dates["EXIF Date"] = exif_d
            else:
                video_d = get_video_date(path)
                if video_d:
                    dates["Media Created"] = video_d
            sidecar_d = get_sidecar_date(path)
            if sidecar_d:
                dates["Sidecar Date"] = sidecar_d
            source = min(dates, key=dates.get)
            key = media_key(path)
            group = media_by_stem.setdefault(key, {"media": [], "sidecars": [], "dates": []})
            group["media"].append(path)
            group["dates"].append((dates[source], source))

        for sidecar in sidecars:
            key = sidecar_media_key(sidecar, media_by_stem)
            if key in media_by_stem:
                media_by_stem[key]["sidecars"].append(sidecar)
            else:
                orphan_sidecars.append(sidecar)
        for key, group in media_by_stem.items():
            groups[(root, key)] = group

    rows = []
    renames = []
    for group in groups.values():
        # One timestamp for a shared stem keeps JPG/MOV/sidecar names together.
        date, source = min(group["dates"], key=lambda item: item[0])
        prefix = f"{date:%Y-%m-%d %H_%M_%S} "
        for path in group["media"] + group["sidecars"]:
            destination = path.with_name(prefix + without_timestamp(path.name))
            rows.append((date, path, source if path in group["media"] else "Sidecar", destination.name))
            if destination != path:
                renames.append((path, destination))

    rows.sort(key=lambda row: (row[0], str(row[1]).casefold()))
    return rows, renames, orphan_sidecars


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


def main():
    if len(sys.argv) > 1:
        target_dir = sys.argv[1]
    else:
        print("Usage: python mdr.py <directory>")
        sys.exit(1)
    print("Target dir: "+target_dir)
    rows, renames, orphans = build_plan(target_dir)
    print(f"{'File':<60} | {'Date':<19} | {'Source':<17} | New filename")
    print("-" * 120)
    for date, path, source, new_name in rows:
        try:
            relative = path.relative_to(target_dir)
        except ValueError:
            relative = path
        print(f"{str(relative):<60} | {date:%Y-%m-%d %H:%M:%S} | {source:<17} | {new_name}")
    for path in sorted(orphans, key=lambda p: str(p).casefold()):
        try:
            relative = path.relative_to(target_dir)
        except ValueError:
            relative = path
        print(f"{str(relative):<60} | {'':19} | {'Unmatched sidecar':<17} | (unchanged)")

    errors = validate_plan(renames)
    if errors:
        print("\nRenaming blocked:")
        for error in errors:
            print(error)
        return
    print(f"\n{len(renames)} files to rename; {len(orphans)} unmatched sidecars left unchanged.")
    if input("Rename these files? Type yes to confirm: ").strip().lower() != 'yes':
        print("No files renamed.")
        return
    try:
        execute_plan(renames)
    except OSError as error:
        print(f"Renaming failed: {error}")
        return
    print(f"Renamed {len(renames)} files.")

if __name__ == "__main__":
    main()
