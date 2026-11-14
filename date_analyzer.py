import os
import re
import datetime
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
TARGET_DIR = r"\\192.168.0.45\mhpnas\BU\Morten\xtra to trash\temp\done\old\S\_then\all"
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

def main():
    results = []

    for root, dirs, files in os.walk(TARGET_DIR):
        for filename in files:
            ext = os.path.splitext(filename)[1].lower()
            if ext not in IMAGE_EXTS and ext not in VIDEO_EXTS:
                continue
            
            file_path = os.path.join(root, filename)
            dates = {}

            # 1 & 2: OS Dates
            dates.update(get_os_dates(file_path))

            # 3: EXIF (Images only)
            if ext in IMAGE_EXTS:
                exif_d = get_exif_date(file_path)
                if exif_d:
                    dates["EXIF Date"] = exif_d

            # 4: Sidecar
            sidecar_d = get_sidecar_date(file_path)
            if sidecar_d:
                dates["Sidecar Date"] = sidecar_d

            if dates:
                oldest_source = min(dates, key=dates.get)
                oldest_date = dates[oldest_source]

                suggested_name = f"{oldest_date:%Y-%m-%d %H_%M_%S} {filename}"
                results.append((oldest_date, filename, oldest_source, suggested_name))

    results.sort(key=lambda row: (row[0], row[1].casefold()))
    print(f"{'Filename':<60} | {'Date':<19} | {'Source':<17} | Suggested filename")
    print("-" * 120)
    for date, filename, source, suggested_name in results:
        print(f"{filename:<60} | {date:%Y-%m-%d %H:%M:%S} | {source:<17} | {suggested_name}")

if __name__ == "__main__":
    main()
