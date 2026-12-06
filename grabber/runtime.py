"""Search mode, locks, and download politeness."""
import threading
from datetime import datetime

from switches import disableDownload

# ───────────────────────────── Global state ─────────────────────────────
current_search_name = ""
current_search_county = ""
all_matching_taxlots = []
taxlot_to_owner_map = {}
displayed_results = 0
total_results = 0
BATCH_SIZE = 10
RESULT_DISPLAY_CAP = 10000


def _eta_emit(name, *args):
    """Tell the search countdown something happened. Never breaks a search."""
    fn = globals().get(name)
    if fn is None:
        return
    try:
        fn(*args)
    except Exception:
        return


def overflow_warning_line(total=None):
    """Top-of-results line when the search matched more than the display cap."""
    if total is None or total <= RESULT_DISPLAY_CAP:
        count = "more than 10000"
    else:
        count = str(int(total))
    return (
        f"WARNING: There are {count} results in your search and will stop "
        "displaying results at 10000. Narrow your search to get fewer results."
    )

SEARCH_MODE_FILE = "file"
SEARCH_MODE_LIVE = "live"
SEARCH_MODE_FILE_LABEL = "Network Download File Search"
SEARCH_MODE_LIVE_LABEL = "Network Search"
_MODE_TAB_ON_BG = "#0a6bcb"
_MODE_TAB_ON_FG = "#ffffff"
_MODE_TAB_OFF_BG = "#e6e6e6"
_MODE_TAB_OFF_FG = "#1a1a1a"
_MODE_TAB_DISABLED_BG = "#d0d0d0"
_MODE_TAB_DISABLED_FG = "#8e8e8e"
_AUTO_UPDATE_LABEL_FG = "#ffffff"
_AUTO_UPDATE_DISABLED_FG = "#8e8e8e"
_search_mode = SEARCH_MODE_LIVE if disableDownload else SEARCH_MODE_FILE
is_loading = False
blink_job = None
_search_id = 0  # incremented on every new search; old threads check this and abort
_shown_state = ""
_shown_county = ""
_open_choice = None
_holding_download_status = False
searches_allowed = True
session_failed_counties = set()  # (state, county) whose refresh failed this launch
_refresh_started = False  # one background refresh per launch
_session_refresh_claimed = set()  # counties this launch already queued
schedule = []  # [(state, county), ...] oldest current file first; rebuilt each launch
_pinned_result_notes = []  # lines kept at the top of the results window
_user_scrolled = False
# Cards from the search on screen, so Clean View can redraw them.
_result_replay = None
_display_gen = 0
UNINCORPORATED_CITY = "Unincorporated"
_US_STATES = {
    "ALABAMA": "AL", "ALASKA": "AK", "ARIZONA": "AZ", "ARKANSAS": "AR",
    "CALIFORNIA": "CA", "COLORADO": "CO", "CONNECTICUT": "CT", "DELAWARE": "DE",
    "FLORIDA": "FL", "GEORGIA": "GA", "HAWAII": "HI", "IDAHO": "ID",
    "ILLINOIS": "IL", "INDIANA": "IN", "IOWA": "IA", "KANSAS": "KS",
    "KENTUCKY": "KY", "LOUISIANA": "LA", "MAINE": "ME", "MARYLAND": "MD",
    "MASSACHUSETTS": "MA", "MICHIGAN": "MI", "MINNESOTA": "MN", "MISSISSIPPI": "MS",
    "MISSOURI": "MO", "MONTANA": "MT", "NEBRASKA": "NE", "NEVADA": "NV",
    "NEW HAMPSHIRE": "NH", "NEW JERSEY": "NJ", "NEW MEXICO": "NM", "NEW YORK": "NY",
    "NORTH CAROLINA": "NC", "NORTH DAKOTA": "ND", "OHIO": "OH", "OKLAHOMA": "OK",
    "OREGON": "OR", "PENNSYLVANIA": "PA", "RHODE ISLAND": "RI", "SOUTH CAROLINA": "SC",
    "SOUTH DAKOTA": "SD", "TENNESSEE": "TN", "TEXAS": "TX", "UTAH": "UT",
    "VERMONT": "VT", "VIRGINIA": "VA", "WASHINGTON": "WA", "WEST VIRGINIA": "WV",
    "WISCONSIN": "WI", "WYOMING": "WY", "DISTRICT OF COLUMBIA": "DC",
}
_US_ABBREVS = set(_US_STATES.values())
_county_line_job = None
_county_line_token = 0
_gold_blinking = False
_gold_blink_job = None
_gold_bright = False
_manual_lock = threading.Lock()
_manual_queue = []  # [(state, county), ...] waiting behind the active manual update
_manual_active = None  # (state, county) downloading now
_manual_thread_id = None
_manual_thread_running = False
_auto_download_county = None  # county the auto-update thread is writing
_file_search_jobs = {}  # search id -> {"scope": set, "manual": bool}
_deferred_replaces = []  # (state, county, src path or "", create missing current file)
_replace_lock = threading.Lock()
MANUAL_UPDATE_WARNING = (
    "WARNING: This county data was taken from an older file and not from "
    "your manual update. Trigger the search again to get updated data."
)
_DISABLED_FEATURE_TIP = (
    "This feature is currently disabled. Contact the developer with any questions."
)
_finish_seconds_left = 0
_finish_timer = None
_feature_cache = {}
_feature_cache_order = []
_session_started = datetime.now()
# Per download thread. A shared flag let one download turn politeness off
# for the other while a manual update and an auto-update overlapped.
_polite_local = threading.local()
_user_busy = threading.Event()
_user_busy_count = 0
_user_busy_threads = set()
_user_busy_lock = threading.Lock()
_counties_download_failed = set()
_auto_update_on = threading.Event()  # checkbox; off until a saved "on" is read
_refresh_active = False  # the one refresh thread is inside its county list
_refreshing_county = None  # county the gold line is grabbing an update for
_startup_ready = False  # county folders have been cleaned for this launch
_storage_ready = False  # local data folders exist and are writable
_ui_locked = False  # first-launch init: no searches or control changes


def _set_thread_qos(background):
    """Background refresh stays below clicks and searches on macOS."""
    if sys.platform != "darwin":
        return
    try:
        libsystem = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        # QOS_CLASS_UTILITY is below QOS_CLASS_USER_INITIATED.
        qos = 0x11 if background else 0x19
        libsystem.pthread_set_qos_class_self_np.restype = ctypes.c_int
        libsystem.pthread_set_qos_class_self_np.argtypes = [ctypes.c_uint, ctypes.c_int]
        libsystem.pthread_set_qos_class_self_np(ctypes.c_uint(qos), ctypes.c_int(0))
    except Exception:
        return


def _quit_app(root):
    """End the process. root.quit() on macOS often returns without exiting."""
    try:
        root.destroy()
    except tk.TclError:
        pass


def _configure_macos_app(root):
    """Keep Aqua/Tk usable on Sequoia, Tahoe, and Apple Silicon Tk 8/9."""
    # One window. Closing it, or Quit from the Dock, has to end the app.
    # root.quit() only flags the current event loop, so the first Quit was ignored.
    quit_app = lambda: _quit_app(root)
    root._datagrabber_quit = quit_app
    try:
        root.protocol("WM_DELETE_WINDOW", quit_app)
    except tk.TclError:
        pass
    if sys.platform != "darwin":
        return
    try:
        root.createcommand("tk::mac::Quit", quit_app)
    except tk.TclError:
        pass
    try:
        root.tk.call("package", "require", "Tk")
    except tk.TclError:
        pass


def _user_work_enter():
    global _user_busy_count
    with _user_busy_lock:
        _user_busy_count += 1
        _user_busy_threads.add(threading.get_ident())
        _user_busy.set()


def _user_work_leave():
    global _user_busy_count
    with _user_busy_lock:
        _user_busy_count -= 1
        _user_busy_threads.discard(threading.get_ident())
        if _user_busy_count <= 0:
            _user_busy_count = 0
            _user_busy_threads.clear()
            _user_busy.clear()


def _release_user_work(release):
    """Drop one search's busy flag. A second call does nothing."""
    if not release or not release.get("open"):
        return
    release["open"] = False
    _user_work_leave()


def _wait_for_auto_update():
    """Stay on the current refresh step while the auto-update checkbox is off.

    The same download thread is waiting, so turning the box back on in this
    session continues that county instead of starting its file over.
    """
    while not _auto_update_on.is_set():
        _auto_update_on.wait(timeout=0.2)


class ManualPreempt(Exception):
    """The auto-update download must stop so a manual update can write that county."""


def _is_manual_download_thread():
    ident = _manual_thread_id
    return ident is not None and threading.get_ident() == ident


def _polite_pause():
    """Let a click or a search run. A first-time county download does not pause.

    A background refresh also waits here while auto-update is turned off, and
    while a manual county update is using the download worker. The manual
    update itself stays polite to a search, and it does not wait for the
    auto-update checkbox.
    """
    if not getattr(_polite_local, "on", False):
        return
    manual = _is_manual_download_thread()
    with _user_busy_lock:
        if threading.get_ident() in _user_busy_threads:
            return
    while _user_busy.is_set():
        with _user_busy_lock:
            if threading.get_ident() in _user_busy_threads:
                return
        if (not manual) and (not _auto_update_on.is_set()):
            _auto_update_on.wait(timeout=0.05)
            continue
        time.sleep(0.05)
    if manual:
        time.sleep(0.001)
        return
    _yield_to_manual_update()
    _wait_for_auto_update()
    time.sleep(0.001)


def _yield_to_manual_update():
    """Pause an auto-update download while a manual update is in progress.

    The manual thread itself does not wait here. If auto-update is writing the
    same county the user just queued, that download stops so the manual pass
    starts a new file.
    """
    if _manual_thread_id is not None and threading.get_ident() == _manual_thread_id:
        return
    while True:
        with _manual_lock:
            active = _manual_active
            queued = list(_manual_queue)
        if active is None and not queued:
            return
        current = _auto_download_county
        if current is not None and (current == active or current in queued):
            raise ManualPreempt()
        time.sleep(0.05)
