"""Local county sqlite files and the atomic replace."""
import re

# ───────────────────────────── Local taxlot files ─────────────────────────────
# The frozen app stores county files in Application Support, not inside the
# .app. Writing the bundle makes macOS ask for permission on every update, and
# it breaks when the app is moved. A source run keeps the files beside this
# script. Each county is one SQLite file. meta.updated is "YYYY-MM-DD HH:MM:SS"
# and meta.finished is "0" until every parcel is committed, then "1". A file
# left unfinished is deleted on the next launch. Searches read matching rows
# only. Older .py JSON files are converted once, not re-downloaded.

def _bundle_resources_dir():
    """Contents/Resources of the running .app, wherever that app is stored."""
    if not getattr(sys, "frozen", False):
        return None
    return Path(sys.executable).resolve().parent.parent / "Resources"


def _app_support_dir():
    return Path.home() / "Library" / "Application Support" / "DataGrabber"


def _resources_dir():
    if getattr(sys, "frozen", False):
        return _app_support_dir()
    return Path(__file__).resolve().parent


def _is_permission_error(exc):
    return isinstance(exc, PermissionError) or getattr(exc, "errno", None) in (1, 13)


def _protected_folder_name(path):
    """Desktop, Documents, or Downloads when path is inside one of those."""
    try:
        resolved = Path(path).resolve()
    except OSError:
        return None
    home = Path.home()
    for name in ("Desktop", "Documents", "Downloads"):
        try:
            resolved.relative_to(home / name)
            return name
        except ValueError:
            continue
    return None


def _copy_data_file(src, dst, before_replace=None):
    """Copy file bytes only.

    copy2 also copies the macOS permission tags, and those tags make the
    system ask again for every county that gets replaced. before_replace runs
    after the temp copy and before the atomic swap. Returning False leaves the
    destination file untouched.
    """
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".replacing")
    try:
        shutil.copyfile(src, tmp)
        if before_replace is not None and not before_replace():
            if tmp.exists():
                tmp.unlink()
            return False
        os.replace(tmp, dst)
    except Exception:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        raise
    return True


def _finished_stamp(path):
    """Updated stamp when the file is a finished county database.

    Temp downloads are named *.sqlite.replacing, so the suffix is not
    .sqlite. Peek the bytes anyway.
    """
    path = Path(path)
    if not path.is_file():
        return None
    name = _county_filename_stem(path.name)
    if name.endswith(".py") or path.suffix == ".py":
        header = _peek_py_header(path)
    else:
        header = peek_county_header(path)
    if not header or not header[1]:
        return None
    return header[0]


def migrate_bundled_taxlots(bundle_resources, support_dir):
    """Copy finished county files out of a .app into Application Support.

    A newer finished file already in Application Support stays there.
    """
    if disableDownload:
        return 0
    src_dir = Path(bundle_resources) / "taxlots_current"
    if not src_dir.is_dir():
        return 0
    dst_dir = Path(support_dir) / "taxlots_current"
    dst_dir.mkdir(parents=True, exist_ok=True)
    copied = 0
    for src in src_dir.rglob("*"):
        if not src.is_file() or src.suffix not in {".sqlite", ".py"}:
            continue
        src_stamp = _finished_stamp(src)
        if src_stamp is None:
            continue
        dst = _county_dest_path(dst_dir, src.name)
        dst_stamp = _finished_stamp(dst)
        if dst_stamp is not None and dst_stamp >= src_stamp:
            continue
        _copy_data_file(src, dst)
        copied += 1
    return copied


def _ask_for_saved_permission(path):
    """Send the user to the remembered privacy switch. The system dialog will
    not appear again after they choose Don't Allow."""
    kind = _protected_folder_name(path)
    where = f"your {kind} folder" if kind else str(path)
    try:
        from tkinter import messagebox
        messagebox.showinfo(
            "DataGrabber",
            f"DataGrabber needs a folder for county files at:\n{path}\n\n"
            f"macOS blocked access to {where}. "
            "Turn DataGrabber on under Privacy & Security in System Settings. "
            "Then open DataGrabber again. Network Search still works without "
            "that folder.",
        )
    except Exception:
        pass
    for url in (
        "x-apple.systempreferences:com.apple.settings.PrivacySecurity.extension?Privacy_FilesAndFolders",
        "x-apple.systempreferences:com.apple.preference.security?Privacy",
    ):
        try:
            subprocess.run(["open", url], check=False)
            break
        except OSError:
            continue


def _tell_storage_error(path, exc):
    """Tell the user the data folder could not be created. Do not fail silently."""
    try:
        from tkinter import messagebox
        messagebox.showerror(
            "DataGrabber",
            "DataGrabber could not create its data folder at:\n"
            f"{path}\n\n{exc}\n\n"
            "Network Search still works. File Search needs this folder.",
        )
    except Exception:
        pass


def prepare_storage_access():
    """Create the folders this launch will use, and ask once if macOS blocks them.

    Updates write Application Support, which does not depend on where the .app
    sits. A new computer has no DataGrabber folder yet; this creates it. If an
    older copy of the app still has county files inside it, reading that folder
    is what shows the one system permission dialog.
    """
    if disableDownload:
        return True
    support = _app_support_dir() if getattr(sys, "frozen", False) else _resources_dir()
    folders = (support, support / "taxlots_current", support / "taxlots_update")
    try:
        for folder in folders:
            folder.mkdir(parents=True, exist_ok=True)
        probe = support / ".write_ok"
        probe.write_bytes(b"ok")
        probe.unlink()
    except OSError as exc:
        if _is_permission_error(exc):
            _ask_for_saved_permission(support)
            return False
        _tell_storage_error(support, exc)
        return False
    bundle = _bundle_resources_dir()
    if bundle is None:
        return True
    bundled = bundle / "taxlots_current"
    if not bundled.exists():
        return True
    try:
        os.listdir(bundled)
    except OSError as exc:
        if _is_permission_error(exc):
            _ask_for_saved_permission(bundled)
            return False
        _tell_storage_error(bundled, exc)
        return False
    return True


def current_data_dir():
    return _resources_dir() / "taxlots_current"


def update_data_dir():
    return _resources_dir() / "taxlots_update"


def _name_token(label):
    """oregon-jackson, oregon-newYork.  Drop a trailing 'County' word."""
    text = re.sub(r"\s+County$", "", (label or "").strip())
    parts = [p for p in re.split(r"\s+", text) if p]
    if not parts:
        return "unknown"
    token = parts[0].lower()
    for part in parts[1:]:
        token += part[:1].upper() + part[1:].lower()
    return token


def county_file_name(state, county):
    return f"{_name_token(state)}-{_name_token(county)}.sqlite"


def county_file_path(directory, state, county):
    return Path(directory) / _name_token(state) / county_file_name(state, county)


def _county_filename_stem(name):
    """oregon-jackson.sqlite from a county file or a sqlite sidecar."""
    name = Path(name).name
    if name.endswith(".replacing"):
        name = name[: -len(".replacing")]
    elif name.endswith("-journal"):
        name = name[: -len("-journal")]
    elif name.endswith("-wal"):
        name = name[: -len("-wal")]
    elif name.endswith("-shm"):
        name = name[: -len("-shm")]
    return name


def _county_dest_path(directory, filename):
    """taxlots_current/oregon/oregon-jackson.sqlite from a county filename."""
    name = Path(filename).name
    stem = _county_filename_stem(name)
    if stem.endswith(".sqlite"):
        key = stem[: -len(".sqlite")]
    elif stem.endswith(".py"):
        key = stem[: -len(".py")]
    else:
        key = Path(stem).stem
    folder = key.split("-", 1)[0] if "-" in key else key
    return Path(directory) / folder / name


def relocate_county_files(directory):
    """Move flat (or misplaced) county files into lowercase state folders."""
    if disableDownload:
        return
    directory = Path(directory)
    if not directory.is_dir():
        return
    for path in list(directory.rglob("*")):
        if not path.is_file():
            continue
        name = path.name
        if path.suffix not in {".sqlite", ".py"} and not name.endswith(
            (".replacing", "-journal", "-wal", "-shm")
        ):
            continue
        dest = _county_dest_path(directory, name)
        try:
            if path.resolve() == dest.resolve():
                continue
        except OSError:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            src_stamp = _finished_stamp(path) if path.suffix in {".sqlite", ".py"} else None
            dst_stamp = _finished_stamp(dest) if dest.suffix in {".sqlite", ".py"} else None
            if dst_stamp is not None and (src_stamp is None or dst_stamp >= src_stamp):
                try:
                    path.unlink()
                except OSError:
                    pass
                continue
        try:
            os.replace(path, dest)
        except OSError:
            pass
    _prune_empty_dirs(directory)


def _prune_empty_dirs(directory):
    directory = Path(directory)
    if not directory.is_dir():
        return
    for path in sorted(directory.rglob("*"), reverse=True):
        if not path.is_dir() or path == directory:
            continue
        try:
            next(path.iterdir())
        except StopIteration:
            try:
                path.rmdir()
            except OSError:
                pass
        except OSError:
            pass


def configured_counties(state):
    """Searchable CONFIG counties for a state. Unavailable names are omitted."""
    blocked = set(unavailableCounties.get(state, []))
    return [county for county in CONFIG.get(state, {}) if county not in blocked]


def iter_implemented_counties():
    for state in CONFIG:
        for county in configured_counties(state):
            yield state, county


_UPDATED_RE = re.compile(r'^updated = "(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})"\s*$')
_FINISHED_RE = re.compile(r"^finished = (True|False)\s*$")


def _header_text(updated, finished_true):
    # "True " and "False" are the same length so the header can be rewritten in place.
    token = "True " if finished_true else "False"
    return f'updated = "{updated}"\nfinished = {token}\n'


def _peek_py_header(path):
    """Read the old text header. Return (updated_stamp, finished) or None."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            updated_line = handle.readline()
            finished_line = handle.readline()
    except OSError:
        return None
    updated_match = _UPDATED_RE.match(updated_line.rstrip("\n"))
    finished_match = _FINISHED_RE.match(finished_line.rstrip("\n"))
    if not updated_match or not finished_match:
        return None
    return updated_match.group(1), finished_match.group(1) == "True"


def _sqlite_ro_uri(path):
    return "file:" + quote(Path(path).resolve().as_posix(), safe="/") + "?mode=ro"


def _connect_county_db(path, *, readonly=False, synchronous="FULL"):
    path = Path(path)
    if readonly:
        con = sqlite3.connect(_sqlite_ro_uri(path), uri=True, timeout=30)
    else:
        if disableDownload:
            raise CountyDownloadError("Local county downloads are disabled")
        path.parent.mkdir(parents=True, exist_ok=True)
        if synchronous not in {"FULL", "NORMAL", "OFF"}:
            synchronous = "FULL"
        con = sqlite3.connect(path, timeout=30)
        con.execute(f"PRAGMA synchronous={synchronous}")
        con.execute("PRAGMA journal_mode=DELETE")
        # Index builds spill to disk so a multi-gigabyte county does not stall the machine.
        con.execute("PRAGMA temp_store=FILE")
    return con


def peek_county_header(path):
    """Return (updated_stamp, finished) or None if the file is unreadable."""
    path = Path(path)
    if path.suffix == ".py":
        return _peek_py_header(path)
    try:
        con = _connect_county_db(path, readonly=True)
    except sqlite3.Error:
        return None
    try:
        try:
            updated = con.execute("SELECT value FROM meta WHERE key='updated'").fetchone()
            finished = con.execute("SELECT value FROM meta WHERE key='finished'").fetchone()
        except sqlite3.Error:
            return None
    finally:
        con.close()
    if not updated or not finished:
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", updated[0]):
        return None
    if finished[0] not in ("0", "1"):
        return None
    return updated[0], finished[0] == "1"


def format_updated_for_user(stamp):
    moment = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")
    hour = str(moment.hour % 12 or 12)
    ampm = "AM" if moment.hour < 12 else "PM"
    return f"{moment.strftime('%B')} {moment.day}, {moment.year} {hour}:{moment.strftime('%M')} {ampm}"


def _now_stamp():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def mark_county_header(path, finished_true, updated=None):
    header = peek_county_header(path)
    if header is None:
        raise CountyDownloadError(f"Cannot read {Path(path).name}")
    current_updated, _current_finished = header
    if updated is None:
        updated = current_updated
    con = _connect_county_db(path)
    try:
        con.execute("UPDATE meta SET value=? WHERE key='finished'", ("1" if finished_true else "0",))
        con.execute("UPDATE meta SET value=? WHERE key='updated'", (updated,))
        con.commit()
    finally:
        con.close()


def _fsync(handle):
    handle.flush()
    os.fsync(handle.fileno())


def _fsync_dir(directory):
    """Keep the new file name itself if the app is closed right after creating it."""
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


_COUNTY_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS parcels (
    id INTEGER PRIMARY KEY,
    object_id INTEGER UNIQUE,
    owner TEXT NOT NULL,
    address TEXT NOT NULL,
    house_number TEXT NOT NULL,
    street_name TEXT NOT NULL,
    street_type TEXT NOT NULL,
    attributes TEXT NOT NULL
);
"""


def _parcel_columns(feature, cfg):
    """Search columns plus the full attribute record the results window prints."""
    attrs = feature.get("attributes") or {}
    if not isinstance(attrs, dict):
        attrs = {}
    owner_fields = cfg.get("owner_field", "NAME")
    if not isinstance(owner_fields, list):
        owner_fields = [owner_fields]
    owner = "\n".join(_field_text(attrs, field).upper() for field in owner_fields)
    raw_address = _field_text(attrs, cfg.get("address_field"))
    if not raw_address:
        raw_address, _used = _pick_street_value(
            (field, _field_text(attrs, field)) for field in _fallback_address_fields(cfg)
        )
    if cfg.get("is_two_step"):
        house = attrs.get("house_number")
        house_number = "" if house is None else str(house).strip()
        address = raw_address
        street_name = _field_text(attrs, "street_name")
        street_type = _field_text(attrs, "street_type")
    else:
        house_number = ""
        address = raw_address.upper()
        street_name = ""
        street_type = ""
    payload = json.dumps(attrs, ensure_ascii=False, separators=(",", ":"))
    object_id = _feature_object_id(
        {"attributes": attrs}, cfg.get("object_id_field", "OBJECTID")
    )
    return owner, address, house_number, street_name, street_type, payload, object_id


def write_feature_batches(path, batches, cfg, finished_stamp=None, synchronous="FULL"):
    """Write parcels with finished=0, then set finished=1 only after the last row.

    The unfinished database is committed before the first record is requested, so
    closing the app mid-download leaves finished = 0 on disk. Each ArcGIS object
    id is stored once. A listing that is already in the file is not written again
    when a later page contains it.
    """
    if disableDownload:
        raise CountyDownloadError("Local county downloads are disabled")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    started = finished_stamp or _now_stamp()
    con = _connect_county_db(path, synchronous=synchronous)
    try:
        con.executescript(_COUNTY_SCHEMA)
        con.execute(
            "INSERT INTO meta(key, value) VALUES ('updated', ?), ('finished', '0')",
            (started,),
        )
        con.commit()
        _fsync_dir(path.parent)
        pending = []
        written = 0
        seen_ids = set()

        def flush():
            nonlocal pending
            if not pending:
                return
            con.executemany(
                "INSERT OR IGNORE INTO parcels("
                "object_id, owner, address, house_number, street_name, street_type, attributes"
                ") VALUES (?, ?, ?, ?, ?, ?, ?)",
                pending,
            )
            con.commit()
            pending = []

        for batch in batches:
            _polite_pause()
            for feature in batch:
                row = _parcel_columns(feature, cfg)
                object_id = row[-1]
                if object_id is not None:
                    if object_id in seen_ids:
                        continue
                    seen_ids.add(object_id)
                pending.append((object_id,) + row[:-1])
                written += 1
                if len(pending) >= 1000:
                    flush()
                if written % 200 == 0:
                    _polite_pause()
        flush()
        if written == 0:
            raise CountyDownloadError("The county database returned no records")
        # Bulk inserts may use NORMAL. The finished flag is committed in FULL
        # so a completed file is still on disk after a power loss.
        con.execute("PRAGMA synchronous=FULL")
        con.execute("CREATE INDEX IF NOT EXISTS idx_address ON parcels(address)")
        done = finished_stamp or _now_stamp()
        con.execute("UPDATE meta SET value='1' WHERE key='finished'")
        con.execute("UPDATE meta SET value=? WHERE key='updated'", (done,))
        con.commit()
        return written
    finally:
        con.close()


def iter_legacy_features(path):
    """Stream feature objects out of an older header-plus-JSON county file."""
    path = Path(path)
    decoder = json.JSONDecoder()
    with path.open("r", encoding="utf-8") as handle:
        handle.readline()
        handle.readline()
        buf = ""
        pos = 0
        eof = False

        def fill(min_have):
            nonlocal buf, pos, eof
            if pos > 1_000_000:
                buf = buf[pos:]
                pos = 0
            while not eof and len(buf) - pos < min_have:
                chunk = handle.read(1 << 20)
                if not chunk:
                    eof = True
                    break
                buf += chunk

        def skip_ws():
            nonlocal pos
            while True:
                fill(1)
                if pos >= len(buf):
                    return
                if buf[pos] in " \t\r\n":
                    pos += 1
                else:
                    return

        skip_ws()
        fill(1)
        if pos >= len(buf) or buf[pos] != "[":
            raise CountyDownloadError(f"{path.name} does not contain a feature list")
        pos += 1
        while True:
            skip_ws()
            fill(1)
            if pos >= len(buf):
                raise CountyDownloadError(f"{path.name} ended before the feature list closed")
            if buf[pos] == "]":
                break
            if buf[pos] == ",":
                pos += 1
                continue
            while True:
                try:
                    feature, end = decoder.raw_decode(buf, pos)
                    pos = end
                    break
                except json.JSONDecodeError:
                    if eof:
                        raise
                    fill((1 << 20))
            if not isinstance(feature, dict):
                raise CountyDownloadError(f"{path.name} contains a record that is not an object")
            yield feature


def convert_legacy_py_file(py_path, sqlite_path, cfg, updated_stamp):
    """Turn one finished JSON county file into a SQLite file with the same date."""
    counter = {"n": 0}

    def batches():
        group = []
        for feature in iter_legacy_features(py_path):
            counter["n"] += 1
            group.append(feature)
            if len(group) >= 2000:
                yield group
                group = []
        if group:
            yield group

    written = write_feature_batches(
        sqlite_path, batches(), cfg, finished_stamp=updated_stamp, synchronous="NORMAL",
    )
    if written != counter["n"]:
        raise CountyDownloadError(
            f"{Path(py_path).name} converted {written} rows from {counter['n']} records"
        )
    return written


def adopt_legacy_county_file(state, county):
    """Build the SQLite file from a finished .py file when the new file is missing."""
    if disableDownload:
        return False
    dest = county_file_path(current_data_dir(), state, county)
    if current_file_is_ready(state, county):
        return False
    legacy = dest.with_suffix(".py")
    header = _peek_py_header(legacy) if legacy.is_file() else None
    if not header or not header[1]:
        return False
    convert_legacy_py_file(legacy, dest, CONFIG[state][county], header[0])
    return current_file_is_ready(state, county)


def delete_unfinished_files(directory):
    """Delete every file in the directory that did not finish downloading.

    finished is false, a missing or unreadable header, a partial file, and a
    replacing file are unfinished. A finished county file is kept.
    """
    if disableDownload:
        return
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    for path in list(directory.rglob("*")):
        if not path.is_file():
            continue
        name = path.name
        if (
            name.endswith(".replacing")
            or name.endswith("-journal")
            or name.endswith("-wal")
            or name.endswith("-shm")
            or path.suffix == ".partial"
        ):
            unfinished = True
        elif path.suffix in {".py", ".sqlite"}:
            header = peek_county_header(path)
            unfinished = header is None or not header[1]
        else:
            unfinished = False
        if not unfinished:
            continue
        try:
            path.unlink()
        except OSError:
            pass
    _prune_empty_dirs(directory)


def delete_unconfigured_county_files(directory):
    """Remove county files that are not a searchable CONFIG county.

    Counties moved to unavailableCounties, leftover names, and files that do
    not match CONFIG are deleted so the dropdown cannot be confused with the
    taxlots_current folder.
    """
    directory = Path(directory)
    if not directory.is_dir():
        return
    allowed = {
        county_file_name(state, county)
        for state, county in iter_implemented_counties()
    }
    for path in list(directory.rglob("*")):
        if not path.is_file():
            continue
        name = path.name
        if path.suffix not in {".sqlite", ".py"} and not name.endswith(
            (".replacing", "-journal", "-wal", "-shm")
        ):
            continue
        stem = _county_filename_stem(name)
        if stem.endswith(".py"):
            stem = stem[: -len(".py")] + ".sqlite"
        elif not stem.endswith(".sqlite"):
            stem = stem + ".sqlite"
        if stem in allowed:
            continue
        try:
            path.unlink()
        except OSError:
            pass
    _prune_empty_dirs(directory)


def clear_directory(directory):
    if disableDownload:
        return
    directory = Path(directory)
    if directory.exists():
        for path in directory.iterdir():
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
    directory.mkdir(parents=True, exist_ok=True)


def current_file_is_ready(state, county):
    path = county_file_path(current_data_dir(), state, county)
    if not path.is_file():
        return False
    header = peek_county_header(path)
    return bool(header and header[1])

