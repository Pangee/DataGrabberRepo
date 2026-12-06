"""Run a file search or a network search."""
import threading
import time

# ───────────────────────────── Search countdown ─────────────────────────────
# One number, for a file search and for a network search. It ticks with the
# clock about once a second. The paint is a subtraction. The plan is rebuilt
# only when a county starts, a response arrives, or a county finishes — not
# on a timer.
#
# A network county starts with one allowance for the request that is about
# to go out, because the record count is not known yet. That allowance is
# how long the last request actually took. Before any request has been
# timed, it is about a second: a flat eight seconds left "0:08" on screen
# for a search that finished in half a second. When a request runs long, a
# little time is dripped onto it so the digit keeps falling, just slower.
# The number on screen never jumps to a new estimate: a lower estimate is
# caught up a little faster than the clock, and a higher one only slows
# the tick. Later counties keep the cost they were given. When the response
# arrives, the pages still to fetch are priced from the record count and
# the size of the response. A file search is priced from the file size.
_LIVE_REQUEST_SECONDS = 1.0
# Extra displayed seconds, per real second, when the estimate fell.
_SMOOTH_CATCHUP = 0.75
# Part of each real second given back when the estimate rose.
_SMOOTH_SLOW = 0.3
# Remembered across searches in this launch. A new _SearchEta starts here.
_net_pace = {
    "latency": _LIVE_REQUEST_SECONDS,
    "s_per_byte": 0.25 / 4_000_000,
    "bytes_per_record": 2000.0,
}
_ETA_LABEL = "Estimated time remaining"
_search_eta = None
_eta_thread = threading.local()


def _eta_file_bytes(state, county):
    """Bytes a file search will scan, or 0 when that county has no finished file."""
    if not current_file_is_ready(state, county):
        return 0
    path = county_file_path(current_data_dir(), state, county)
    try:
        size = path.stat().st_size
    except OSError:
        return 0
    return size if size > 0 else 0


def _format_eta_clock(seconds):
    whole = max(0, int(seconds))
    minutes, sec = divmod(whole, 60)
    return f"{minutes}:{sec:02d}"


class _SearchEta:
    """Countdown for one search.

    The main thread reads this under the lock. The search thread updates it
    under the lock, then lets go of the lock before it touches Tk. Holding
    the lock across a Tk call deadlocks: the main thread already has Tk, and
    it needs this lock to keep the clock moving.
    """

    def __init__(self, search_id, specs, live):
        self.search_id = search_id
        self.live = bool(live)
        self.lock = threading.Lock()
        self.running = True
        self.queue = []
        self.open_item = None
        self.inside = False
        self.key = None
        self.room = 0
        self.page = 2000
        self.latency = float(_net_pace["latency"])
        self.s_per_byte = float(_net_pace["s_per_byte"])
        self.bytes_per_record = float(_net_pace["bytes_per_record"])
        self.file_cold_bps = 500 * 1024 * 1024
        self.file_warm_bps = 1500 * 1024 * 1024
        # queue_seconds is the part that is not running yet. The open request
        # shrinks on its own. The timer reads these. It does not rebuild them.
        self.queue_seconds = 0.0
        self._extend_after = 0.0
        self._smooth = None
        self._smooth_mark = None
        self._smooth_whole = None
        self.painted = None
        self.after_id = None
        self._poked = False
        self._allow_poke = False
        for spec in specs:
            self.queue.extend(self._plan_spec(spec))
        self._retotal()
        self._allow_poke = True

    def _plan_spec(self, spec):
        key = spec["key"]
        if not self.live:
            size = int(spec.get("file_bytes") or 0)
            if size <= 0:
                return []
            return [
                {"kind": "file_cold", "key": key, "cost": self._file_cost(size, False), "nbytes": size},
                {"kind": "file_warm", "key": key, "cost": self._file_cost(size, True), "nbytes": size},
            ]
        kind = "live_query" if spec.get("two_step") else "live_count"
        n = int(spec.get("queries") or 1)
        return [
            {
                "kind": kind,
                "key": key,
                "cost": max(0.3, float(self.latency)),
                "nbytes": 600,
                "records": 1,
            }
            for _ in range(max(1, n))
        ]

    def _retotal(self):
        total = 0.0
        for item in self.queue:
            total += float(item.get("cost") or 0.0)
        self.queue_seconds = total

    def _file_cost(self, nbytes, warm):
        bps = self.file_warm_bps if warm else self.file_cold_bps
        if bps < 1:
            bps = 1
        return max(0.03, float(nbytes) / bps)

    def _request_cost(self, nbytes):
        return max(0.15, self.latency + max(0.0, float(nbytes)) * self.s_per_byte)

    def _has_work(self):
        return self.open_item is not None or bool(self.queue) or self.inside

    def _request_paint(self):
        """Schedule a redraw after the lock is released.

        root.after from the search thread waits until the main thread runs
        the call. The main thread takes this lock while it is already inside
        Tk. Calling after with the lock still held leaves both sides waiting.
        """
        if not self._allow_poke or not self.running:
            return
        with self.lock:
            if self._poked or not self.running:
                return
            self._poked = True
        try:
            root.after(0, lambda e=self: _eta_on_poke(e))
        except Exception:
            with self.lock:
                self._poked = False

    def _work_left(self, now):
        """Seconds still expected. Only the open request shrinks with the clock.

        Queued counties stay at the cost they were given. A slow request does
        not spend their time, and a fast one does not rewrite it.
        """
        total = self.queue_seconds
        item = self.open_item
        if item is not None:
            elapsed = max(0.0, now - item.get("started", now))
            total += float(item.get("cost") or 0.0) - elapsed
        return total

    def _extend_open(self, now):
        """The request in flight is near the end of its allowance. Add less
        time than passes, so the remainder keeps shrinking. Later counties
        are not touched, and the number on screen is not bumped upward.
        """
        item = self.open_item
        if item is None:
            return
        elapsed = max(0.0, now - item.get("started", now))
        # A short allowance is already about a second. Dripping at the start
        # would raise the first number. Wait until the request has actually
        # been out for a second, then only while it is near the end.
        if elapsed < 1.0:
            return
        cost = float(item.get("cost") or 0.0)
        if cost - elapsed > 3.5:
            return
        if now < self._extend_after:
            return
        item["cost"] = cost + 0.2
        self._extend_after = now + 0.4

    def _smooth_left(self, now, target):
        """Ease toward the estimate. The value only falls."""
        target = max(0.0, float(target))
        prev = self._smooth
        mark = self._smooth_mark
        if prev is None or mark is None:
            self._smooth = target
            self._smooth_mark = now
            return target
        dt = min(0.5, max(0.0, now - mark))
        shown = prev - dt
        if target + 0.05 < shown:
            extra = min(shown - target, dt * _SMOOTH_CATCHUP)
            shown -= extra
        elif target > shown + 0.05:
            shown += min(target - shown, dt * _SMOOTH_SLOW)
        if shown > prev:
            shown = prev
        if shown < 0:
            shown = 0.0
        self._smooth = shown
        self._smooth_mark = now
        return shown

    def seconds_left(self, now=None):
        now = time.perf_counter() if now is None else now
        with self.lock:
            self._extend_open(now)
            return max(0.0, self._work_left(now))

    def display_seconds(self, now=None):
        now = time.perf_counter() if now is None else now
        with self.lock:
            if not self._has_work():
                self._smooth = 0.0
                self._smooth_mark = now
                self._smooth_whole = 0
                return 0
            self._extend_open(now)
            left = self._smooth_left(now, max(0.0, self._work_left(now)))
            # One second on screen means work is still going. The smooth
            # value keeps falling, so this is not where the digit sits
            # for the whole search.
            if left < 1:
                whole = 1
            else:
                whole = int(left)
                if left > whole + 1e-9:
                    whole += 1
            last = self._smooth_whole
            if last is not None and last > 0:
                if whole > last:
                    whole = last
                elif whole < last - 1:
                    whole = last - 1
            self._smooth_whole = whole
            return whole

    def _open_next(self, now):
        if self.open_item is not None or not self.inside or not self.queue:
            return
        if self.queue[0]["key"] != self.key:
            return
        item = self.queue.pop(0)
        item["started"] = now
        self.open_item = item

    def county_begin(self, key, room, page, now=None):
        now = time.perf_counter() if now is None else now
        paint = False
        with self.lock:
            if not self.running:
                return
            self.inside = True
            self.key = key
            try:
                self.room = max(0, int(room or 0))
            except (TypeError, ValueError):
                self.room = 0
            try:
                self.page = int(page or 2000)
            except (TypeError, ValueError):
                self.page = 2000
            if self.page <= 0:
                self.page = 2000
            dropped = False
            if self.room == 0:
                before = len(self.queue)
                self.queue = [
                    item for item in self.queue
                    if not (item["key"] == key and item["kind"] == "file_warm")
                ]
                dropped = len(self.queue) != before
            self._open_next(now)
            self._retotal()
            paint = dropped
        if paint:
            self._request_paint()

    def county_end(self, now=None):
        now = time.perf_counter() if now is None else now
        with self.lock:
            if not self.running:
                return
            nbytes = 0
            if self.open_item is not None:
                nbytes = self.open_item.get("nbytes") or 0
            self._finish_open(now, nbytes, 0, failed=False)
            if self.key is not None:
                self.queue = [item for item in self.queue if item["key"] != self.key]
            self.inside = False
            self._reprice()
            self._retotal()
        self._request_paint()

    def _learn_net(self, item, actual, nbytes, nrecords):
        # The request that just finished sets the pace for the next search.
        # Counties already queued keep the cost they were given.
        if actual >= 0.2:
            observed = min(30.0, max(0.3, float(actual)))
            self.latency = 0.5 * self.latency + 0.5 * observed
        if item.get("kind") == "live_page":
            if nrecords and nbytes and nrecords > 0 and nbytes > 0:
                sample = min(20000.0, max(200.0, float(nbytes) / float(nrecords)))
                self.bytes_per_record = 0.7 * self.bytes_per_record + 0.3 * sample
            if nbytes and nbytes >= 80_000 and actual > 0:
                transfer = max(0.0, actual - self.latency)
                rate = min(transfer / float(nbytes), 5.0 / 1_000_000)
                self.s_per_byte = 0.7 * self.s_per_byte + 0.3 * rate
        _net_pace["latency"] = self.latency
        _net_pace["s_per_byte"] = self.s_per_byte
        _net_pace["bytes_per_record"] = self.bytes_per_record

    def _learn_file(self, item, actual):
        nbytes = item.get("nbytes") or 0
        if nbytes < 2_000_000 or actual < 0.02:
            return
        bps = min(4000 * 1024 * 1024, max(20 * 1024 * 1024, nbytes / actual))
        if item.get("kind") == "file_warm":
            self.file_warm_bps = 0.5 * self.file_warm_bps + 0.5 * bps
            return
        self.file_cold_bps = 0.5 * self.file_cold_bps + 0.5 * bps
        implied = min(4000 * 1024 * 1024, bps * 3)
        self.file_warm_bps = 0.5 * self.file_warm_bps + 0.5 * implied

    def _reprice(self):
        """Reprice pages that belong to the county in progress."""
        for item in self.queue:
            if item.get("kind") == "live_page" and item.get("key") == self.key:
                recs = item.get("records") or 1
                nbytes = recs * self.bytes_per_record
                item["nbytes"] = nbytes
                item["cost"] = self._request_cost(nbytes)

    def _queue_page_list(self, record_counts):
        items = []
        for recs in record_counts:
            recs = max(int(recs), 1)
            nbytes = recs * self.bytes_per_record
            items.append({
                "kind": "live_page",
                "key": self.key,
                "cost": self._request_cost(nbytes),
                "nbytes": nbytes,
                "records": recs,
            })
        self.queue[0:0] = items

    def _drop_pages(self):
        self.queue = [
            item for item in self.queue
            if not (item["key"] == self.key and item["kind"] == "live_page")
        ]

    def live_counted(self, seconds, count, now=None):
        now = time.perf_counter() if now is None else now
        with self.lock:
            if not self.running or not self.inside:
                return
            self._finish_open(now, 600, 0, failed=False)
            page = self.page or 2000
            room = self.room
            if count is None:
                if room > 0:
                    self._queue_page_list([1])
            elif count > 0 and room > 0:
                records = min(int(count), int(room))
                counts = []
                left = records
                while left > 0:
                    take = min(page, left)
                    counts.append(take)
                    left -= take
                if counts:
                    self._queue_page_list(counts)
            self._reprice()
            self._open_next(now)
            self._retotal()
        self._request_paint()

    def live_page(self, seconds, nbytes, nrecords, more, failed=False, now=None):
        now = time.perf_counter() if now is None else now
        with self.lock:
            if not self.running or not self.inside:
                return
            if failed:
                self._finish_open(now, nbytes, nrecords, failed=True)
                self._drop_pages()
                self._reprice()
            elif self.open_item is None:
                if seconds >= 0.05:
                    fake = {
                        "kind": "live_page",
                        "cost": self._request_cost(nbytes or 0),
                        "nbytes": nbytes or 0,
                        "started": now - max(0.0, seconds),
                    }
                    self._learn_net(fake, seconds, nbytes, nrecords)
                if more:
                    guess = nrecords if nrecords and nrecords > 0 else 1
                    self._queue_page_list([guess])
                self._reprice()
                self._open_next(now)
            else:
                self._finish_open(now, nbytes, nrecords, failed=False)
                if not more:
                    self._drop_pages()
                elif not any(item["key"] == self.key and item["kind"] == "live_page" for item in self.queue):
                    guess = nrecords if nrecords and nrecords > 0 else self.page
                    self._queue_page_list([guess])
                self._reprice()
                self._open_next(now)
            self._retotal()
        self._request_paint()

    def _finish_open(self, now, nbytes, nrecords, failed):
        item = self.open_item
        if item is None:
            return
        actual = max(0.0, now - item.get("started", now))
        self.open_item = None
        if failed and actual < 0.3:
            return
        if str(item.get("kind", "")).startswith("file"):
            self._learn_file(item, actual)
        else:
            self._learn_net(item, actual, nbytes, nrecords)

    def file_counted(self, seconds, nmatch, limit, now=None):
        now = time.perf_counter() if now is None else now
        with self.lock:
            if not self.running or not self.inside:
                return
            self._finish_open(now, 0, 0, failed=False)
            if not nmatch or limit == 0:
                self.queue = [
                    item for item in self.queue
                    if not (item["key"] == self.key and item["kind"] == "file_warm")
                ]
            self._reprice()
            self._open_next(now)
            self._retotal()
        self._request_paint()

    def file_scanned(self, seconds, now=None):
        now = time.perf_counter() if now is None else now
        with self.lock:
            if not self.running or not self.inside:
                return
            self._finish_open(now, 0, 0, failed=False)
            self._reprice()
            self._open_next(now)
            self._retotal()
        self._request_paint()

    def add_records(self, nmatch, limit, chunk, now=None):
        now = time.perf_counter() if now is None else now
        with self.lock:
            if not self.running or not self.inside:
                return
            try:
                nmatch = int(nmatch or 0)
                chunk = int(chunk or 50)
            except (TypeError, ValueError):
                return
            if nmatch <= 0 or chunk <= 0:
                return
            if limit is None:
                room = nmatch
            else:
                room = min(nmatch, max(int(limit), 0))
            if room <= 0:
                return
            counts = []
            left = room
            while left > 0:
                take = min(chunk, left)
                counts.append(take)
                left -= take
            self._queue_page_list(counts)
            self._reprice()
            self._open_next(now)
            self._retotal()
        self._request_paint()


def _eta_active():
    eta = getattr(_eta_thread, "eta", None)
    if eta is None or not eta.running:
        return None
    return eta


def _eta_county_begin(state, county, room, cfg):
    eta = _eta_active()
    if eta is None:
        return
    page = 2000
    if cfg:
        try:
            page = int(cfg.get("max_record_count") or 2000)
        except (TypeError, ValueError):
            page = 2000
    eta.county_begin((state, county), 0 if room is None else room, page)


def _eta_county_end():
    eta = _eta_active()
    if eta is not None:
        eta.county_end()


def _eta_live_counted(seconds, count):
    eta = _eta_active()
    if eta is not None:
        eta.live_counted(seconds, count)


def _eta_live_page(seconds, nbytes, nrecords, more, failed=False):
    eta = _eta_active()
    if eta is not None:
        eta.live_page(seconds, nbytes, nrecords, bool(more), bool(failed))


def _eta_file_counted(seconds, nmatch, limit):
    eta = _eta_active()
    if eta is not None:
        eta.file_counted(seconds, nmatch, limit)


def _eta_file_scanned(seconds):
    eta = _eta_active()
    if eta is not None:
        eta.file_scanned(seconds)


def _eta_add_records(nmatch, limit, chunk):
    eta = _eta_active()
    if eta is not None:
        eta.add_records(nmatch, limit, chunk)


def _eta_add_requests(count, records_each):
    eta = _eta_active()
    if eta is None:
        return
    try:
        count = int(count)
        records_each = int(records_each)
    except (TypeError, ValueError):
        return
    if count <= 0 or records_each <= 0:
        return
    eta.add_records(count * records_each, count * records_each, records_each)


def _search_pairs(state, county):
    if state == COUNTRYWIDE:
        return [(st, name) for st in CONFIG for name in configured_counties(st)]
    if county == "Statewide":
        return [(state, name) for name in configured_counties(state)]
    return [(state, county)]


def _make_search_eta(search_id, state, county, live, name, address):
    both = bool((name or "").strip() and (address or "").strip())
    specs = []
    for st, cname in _search_pairs(state, county):
        cfg = CONFIG.get(st, {}).get(cname, {})
        try:
            page = int(cfg.get("max_record_count") or 2000)
        except (TypeError, ValueError):
            page = 2000
        if page <= 0:
            page = 2000
        two = bool(cfg.get("is_two_step"))
        specs.append({
            "key": (st, cname),
            "state": st,
            "page": page,
            "two_step": two,
            "queries": 2 if two and both else 1,
            "file_bytes": 0 if live else _eta_file_bytes(st, cname),
        })
    return _SearchEta(search_id, specs, live)


def _eta_halt(eta):
    if eta is None:
        return
    with eta.lock:
        eta.running = False


def _eta_is_current(eta):
    return (
        eta is not None
        and eta is _search_eta
        and eta.running
        and eta.search_id == _search_id
    )


def _eta_on_poke(eta):
    """Repaint after the plan changes, without waiting for the next tick."""
    try:
        eta._poked = False
    except AttributeError:
        return
    if not _eta_is_current(eta):
        return
    _eta_paint(eta)


def _eta_paint(eta):
    clock = _format_eta_clock(eta.display_seconds())
    if eta.painted == clock:
        return
    eta.painted = clock
    output.config(state=tk.NORMAL)
    output.delete("1.0", tk.END)
    output.insert("1.0", "\n\n")
    output.insert(tk.END, _ETA_LABEL + "\n", ("eta_label",))
    output.insert(tk.END, clock + "\n", ("eta_clock",))
    output.tag_configure("eta_label", justify="center", font=("Arial", 14))
    output.tag_configure("eta_clock", justify="center", font=("Arial", 32))
    output.config(state=tk.NORMAL)


def _eta_kick(eta):
    try:
        if not _eta_is_current(eta):
            return
        _eta_paint(eta)
        if not _eta_is_current(eta):
            return
        eta.after_id = root.after(200, lambda e=eta: _eta_kick(e))
    except (NameError, tk.TclError, RuntimeError):
        return


def _eta_dismiss():
    """Stop the countdown that is on screen. Safe to call when none is."""
    eta = _search_eta
    _eta_halt(eta)
    if eta is None:
        return
    job = eta.after_id
    eta.after_id = None
    if job is None:
        return
    try:
        root.after_cancel(job)
    except (NameError, tk.TclError, RuntimeError):
        pass


def _eta_arm(eta):
    global _search_eta
    previous = _search_eta
    _search_eta = eta
    if previous is not None and previous is not eta:
        _eta_halt(previous)
        job = previous.after_id
        previous.after_id = None
        if job is not None:
            try:
                root.after_cancel(job)
            except (NameError, tk.TclError, RuntimeError):
                pass
    _eta_kick(eta)


def _show_search_failure(err, search_id):
    if search_id != _search_id:
        return
    try:
        output.config(state=tk.NORMAL)
        output.delete("1.0", tk.END)
        append_output(f"Error: {err}\n")
        stop_loading(search_id)
    except (NameError, tk.TclError):
        pass


def search_name():
    global _search_id
    if not _search_ui_enabled():
        return
    name_input = name_entry.get().strip()
    address_input = address_entry.get().strip()
    if not name_input and not address_input:
        # Also cancel any in-flight search so its results cannot appear later
        _search_id += 1
        _eta_dismiss()
        stop_loading()
        clear_output()
        append_output("Please enter a name or an address.\n")
        clear_entry_selections()
        return

    county = get_current_county()
    state = state_var.get()
    live = _search_mode == SEARCH_MODE_LIVE

    # Bump the search id so any in-flight search becomes stale and aborts.
    # A file search holds county swaps from this moment, before the query
    # thread starts, so a finished update cannot land under the read.
    _search_id += 1
    my_id = _search_id
    if not live:
        _open_file_search(my_id, _counties_in_search(state, county))

    clear_output()
    # Reset Deschutes batch state so a prior Load-More session cannot leak
    global all_matching_taxlots, taxlot_to_owner_map, displayed_results, total_results
    all_matching_taxlots = []
    taxlot_to_owner_map = {}
    displayed_results = 0
    total_results = 0

    start_loading("Countrywide" if state == COUNTRYWIDE else county)
    eta = _make_search_eta(my_id, state, county, live, name_input, address_input)
    _eta_arm(eta)

    def still_current():
        return my_id == _search_id

    def do_search():
        global current_search_name, current_search_county, all_matching_taxlots
        global taxlot_to_owner_map, total_results, displayed_results
        _eta_thread.eta = eta
        _set_thread_qos(False)
        _user_work_enter()
        release = {"open": True}
        handed = False
        try:
            if not still_current():
                return
            current_search_county = "Countrywide" if state == COUNTRYWIDE else county

            # ── Countrywide search ────────────────────────────────────────
            if state == COUNTRYWIDE:
                all_results = []  # list of (state, county_name, feature, cfg)
                county_counts = {}
                missing_counties = []
                ready_counties = []
                overflow = False

                for st in CONFIG:
                    for cname in configured_counties(st):
                        cfg = CONFIG[st][cname]
                        if not still_current():
                            return
                        root.after(
                            0,
                            lambda c=cname: start_loading(c) if still_current() else None,
                        )
                        room = (
                            0 if len(all_results) >= RESULT_DISPLAY_CAP
                            else RESULT_DISPLAY_CAP - len(all_results)
                        )
                        try:
                            nmatch, features, blocked = _query_county_for_search(
                                st, cname, name_input, address_input, cfg, room, live,
                                should_abort=lambda: not still_current(),
                            )
                        except Exception as exc:
                            raise CountyDownloadError(f"{st} {cname}: {exc}") from exc
                        if blocked:
                            missing_counties.append((st, cname))
                            continue
                        ready_counties.append((st, cname))
                        if not still_current():
                            return
                        if nmatch:
                            county_counts[(st, cname)] = nmatch
                        for feature in features:
                            all_results.append((st, cname, feature, cfg))
                            if len(all_results) >= RESULT_DISPLAY_CAP:
                                break

                if not still_current():
                    return
                all_results, more = _cap_display_list(all_results)
                true_total = sum(county_counts.values())
                overflow = true_total > RESULT_DISPLAY_CAP or more
                n_unavail = sum(
                    1 for names in unavailableCounties.values() for c in names if c
                )
                n_zero = sum(1 for key in ready_counties if key not in county_counts)
                county_hits = [
                    (st, cname, county_counts[(st, cname)])
                    for st in CONFIG
                    for cname in configured_counties(st)
                    if (st, cname) in county_counts
                ]
                hit_states = len({st for st, _cname, _cnt in county_hits})
                if not all_results:
                    msg = "\n".join(
                        countrywide_summary_lines(
                            len(missing_counties), n_unavail, n_zero,
                            true_total, hit_states, county_hits, live=live,
                        )
                    ) + "\n"
                    handed = True
                    root.after(0, lambda m=msg: _show_pinned_message(m, [], my_id))
                    return
                total_results = len(all_results)
                displayed_results = 0

                def go_country(
                    results=all_results,
                    missing=len(missing_counties),
                    unavail=n_unavail,
                    zero=n_zero,
                    hits=county_hits,
                    states=hit_states,
                    hit_cap=overflow,
                    found=true_total,
                ):
                    finish_countrywide_search(
                        results, missing, unavail, zero, hits, states, my_id, release,
                        overflow=hit_cap, true_total=found, live=live,
                    )

                handed = True
                _release_user_work(release)
                try:
                    root.after(0, go_country)
                except Exception:
                    handed = False
                    raise
                return

            # ── Statewide search ──────────────────────────────────────────
            if county == "Statewide":
                county_names = configured_counties(state)
                all_results = []          # list of (county_name, feature, cfg)
                county_counts = {}
                missing_counties = []
                stale_lines = []
                overflow = False
                searched_ready = []

                for cname in county_names:
                    if not still_current():
                        return
                    root.after(0, lambda c=cname: start_loading(c) if still_current() else None)
                    cfg = CONFIG[state][cname]
                    room = (
                        0 if len(all_results) >= RESULT_DISPLAY_CAP
                        else RESULT_DISPLAY_CAP - len(all_results)
                    )
                    try:
                        nmatch, features, blocked = _query_county_for_search(
                            state, cname, name_input, address_input, cfg, room, live,
                            should_abort=lambda: not still_current(),
                        )
                    except Exception as exc:
                        raise CountyDownloadError(f"{cname}: {exc}") from exc
                    if blocked:
                        missing_counties.append(cname)
                        continue
                    searched_ready.append(cname)
                    if not live:
                        notice = stale_notice_line(state, cname)
                        if notice:
                            stale_lines.append(notice)
                    if not still_current():
                        return
                    if nmatch:
                        county_counts[cname] = nmatch
                    for feature in features:
                        all_results.append((cname, feature, cfg))
                        if len(all_results) >= RESULT_DISPLAY_CAP:
                            break

                if not still_current():
                    return
                all_results, more = _cap_display_list(all_results)
                true_total = sum(county_counts.values())
                overflow = true_total > RESULT_DISPLAY_CAP or more
                preface_lines = statewide_preface_lines(stale_lines, missing_counties)
                if not all_results:
                    empty = "No matching properties found.\n"
                    if preface_lines:
                        msg = "\n".join(preface_lines) + "\n\n" + empty
                    else:
                        msg = empty
                    handed = True
                    root.after(0, lambda m=msg: _show_pinned_message(m, [], my_id))
                    return

                total_results = len(all_results)
                displayed_results = 0
                zero_names = [
                    c for c in searched_ready
                    if c not in county_counts
                ]

                def go_state(
                    results=all_results,
                    counts=county_counts,
                    names=county_names,
                    preface=preface_lines,
                    missing=missing_counties,
                    zeros=zero_names,
                    hit_cap=overflow,
                    found=true_total,
                ):
                    finish_statewide_search(
                        results, counts, names, my_id, preface, missing, release,
                        overflow=hit_cap, zero_counties=zeros, true_total=found,
                    )

                handed = True
                # The query is finished. Drawing must not keep the refresh paused.
                _release_user_work(release)
                try:
                    root.after(0, go_state)
                except Exception:
                    handed = False
                    raise
                return

            # ── Single-county search ──────────────────────────────────────
            cfg = get_cfg()
            try:
                nmatch, features, blocked = _query_county_for_search(
                    state, county, name_input, address_input, cfg,
                    RESULT_DISPLAY_CAP, live,
                    should_abort=lambda: not still_current(),
                )
            except Exception as exc:
                raise CountyDownloadError(f"{county}: {exc}") from exc
            if blocked:
                msg = offline_county_message(county)
                handed = True
                root.after(0, lambda m=msg: _show_pinned_message(m, [], my_id))
                return
            notice = None if live else stale_notice_line(state, county)
            overflow = nmatch > RESULT_DISPLAY_CAP
            if not still_current():
                return
            features, more = _cap_display_list(features)
            overflow = overflow or more
            if not features:
                msg = ((notice + "\n\n") if notice else "") + "No matching properties found.\n"
                notes = [notice] if notice else []
                handed = True
                root.after(0, lambda m=msg, notes=notes: _show_pinned_message(m, notes, my_id))
                return
            total_results = len(features)
            displayed_results = 0

            def go_one(
                found=features, county_cfg=cfg, note=notice, hit_cap=overflow,
                n=nmatch,
            ):
                finish_normal_search(
                    found, county_cfg, my_id, note, release, overflow=hit_cap,
                    true_total=n,
                )

            handed = True
            # The query is finished. Drawing must not keep the refresh paused.
            _release_user_work(release)
            try:
                root.after(0, go_one)
            except Exception:
                handed = False
                raise
        except Exception as e:
            err = e
            if still_current():
                root.after(0, lambda err=err: _show_search_failure(err, my_id))
        finally:
            _eta_halt(eta)
            if getattr(_eta_thread, "eta", None) is eta:
                _eta_thread.eta = None
            if not handed:
                _release_user_work(release)
                if not live:
                    _close_file_search(my_id)

    threading.Thread(target=do_search, daemon=True).start()


_PAINT_BUDGET_S = 0.012
_PAINT_MAX_CARDS = 3
_PAINT_GAP_MS = 1


def _drop_cancelled_display(search_id):
    """Clear "Displaying results" when this paint lost to a county change."""
    if search_id is None or search_id == _search_id:
        return False
    _close_file_search(search_id)
    try:
        if loading_label.cget("text") == "Displaying results":
            stop_loading()
    except (NameError, tk.TclError):
        pass
    return True


def _paint_result_chunks(search_id, items, paint_one, on_setup, on_chunk_done, release):
    """Draw a little, then return to the window so clicks stay responsive.

    The red loading dot stays up until the last card. The search query is
    already finished, so drawing does not keep the background refresh paused.
    A newer paint of the same search (Clean View) takes over. The old paint
    stops without closing the file-search hold the new paint still needs.
    """
    global _display_gen
    _display_gen += 1
    my_gen = _display_gen
    _release_user_work(release)
    shown = 0
    total = len(items)

    def step():
        nonlocal shown
        more = False
        try:
            if my_gen != _display_gen:
                return
            if _drop_cancelled_display(search_id):
                return
            top = None
            try:
                if shown == 0 and on_setup is not None:
                    on_setup()
                    if _drop_cancelled_display(search_id):
                        return
                top = _snapshot_yview()
                deadline = time.perf_counter() + _PAINT_BUDGET_S
                painted = 0
                if shown < total:
                    output.config(state=tk.NORMAL)
                    try:
                        while shown < total and painted < _PAINT_MAX_CARDS:
                            if painted and time.perf_counter() >= deadline:
                                break
                            if search_id is not None and search_id != _search_id:
                                break
                            paint_one(items[shown], shown + 1)
                            shown += 1
                            painted += 1
                    finally:
                        output.config(state=tk.NORMAL)
                    if painted and on_chunk_done is not None and (search_id is None or search_id == _search_id):
                        on_chunk_done(shown)
            finally:
                if not _user_scrolled:
                    _restore_yview(top)
            if _drop_cancelled_display(search_id):
                return
            if shown < total:
                root.after(_PAINT_GAP_MS, step)
                more = True
                return
            search_button.config(text="Search", command=search_name)
            root.after(10, position_loading)
            stop_loading(search_id)
        except Exception as e:
            try:
                append_output(f"\nDisplay error: {e}\n")
                root.after(10, position_loading)
                stop_loading(search_id)
            except Exception:
                pass
        finally:
            if not more and my_gen == _display_gen:
                _release_user_work(release)
                if search_id is not None:
                    _ensure_manual_warning_visible(search_id)
                    _close_file_search(search_id)

    root.after(_PAINT_GAP_MS, step)


def finish_normal_search(
    features, cfg, search_id=None, notice=None, release=None, overflow=False,
    true_total=None,
):
    global _result_replay
    if search_id is not None and search_id != _search_id:
        _release_user_work(release)
        _close_file_search(search_id)
        return

    extra = [notice] if notice else []
    pinned = _manual_warning_notes(
        search_id, _pin_overflow_notes(overflow, extra, total=true_total),
    )
    previous = _result_replay
    if (
        previous
        and previous.get("kind") == "normal"
        and previous.get("search_id") == search_id
        and previous.get("notes") is not None
    ):
        pinned = list(previous["notes"])
    _result_replay = {
        "kind": "normal",
        "search_id": search_id,
        "features": features,
        "cfg": cfg,
        "notice": notice,
        "overflow": bool(overflow),
        "true_total": true_total,
        "notes": list(pinned),
    }

    def on_setup():
        global displayed_results, total_results, _pinned_result_notes, _user_scrolled
        if search_id is not None and search_id != _search_id:
            return
        total_results = len(features)
        displayed_results = 0
        _user_scrolled = False
        _pinned_result_notes = list(pinned)
        output.config(state=tk.NORMAL)
        output.delete("1.0", tk.END)
        _link_urls.clear()
        update_header()
        start_loading_message("Displaying results")

    def on_chunk(shown):
        global displayed_results, total_results
        if search_id is not None and search_id != _search_id:
            return
        displayed_results = shown
        total_results = len(features)
        update_header()

    def paint_one(feature, number):
        display_result(feature, number, cfg, hold_state=True)

    try:
        _paint_result_chunks(search_id, features, paint_one, on_setup, on_chunk, release)
    except Exception:
        _release_user_work(release)
        _close_file_search(search_id)
        raise


def finish_statewide_search(
    all_results, county_counts, all_county_names, search_id=None, preface_lines=None,
    missing_counties=None, release=None, overflow=False, zero_counties=None,
    true_total=None,
):
    """Display statewide results with the summary first, then cards in small batches."""
    global _result_replay
    if search_id is not None and search_id != _search_id:
        _release_user_work(release)
        _close_file_search(search_id)
        return
    try:
        total = sum(county_counts.values()) if true_total is None else true_total
        skipped = set(missing_counties or [])
        if zero_counties is None:
            zero_counties = [
                c for c in all_county_names if c not in county_counts and c not in skipped
            ]
        state = state_var.get()
        unavail = [c for c in unavailableCounties.get(state, []) if c]
        lines = statewide_result_header_lines(
            preface_lines, unavail, zero_counties, county_counts, all_county_names, state,
            overflow=overflow, total=total,
        )
        header = "\n".join(lines) + "\n\n"
        pinned = _manual_warning_notes(
            search_id, _pin_overflow_notes(overflow, total=total),
        )
        previous = _result_replay
        if (
            previous
            and previous.get("kind") == "state"
            and previous.get("search_id") == search_id
            and previous.get("notes") is not None
        ):
            pinned = list(previous["notes"])
        _result_replay = {
            "kind": "state",
            "search_id": search_id,
            "results": all_results,
            "counts": county_counts,
            "names": all_county_names,
            "preface": preface_lines,
            "missing": missing_counties,
            "zeros": zero_counties,
            "overflow": bool(overflow),
            "true_total": true_total,
            "notes": list(pinned),
        }

        def on_setup():
            global displayed_results, total_results, _pinned_result_notes, _user_scrolled
            total_results = len(all_results)
            displayed_results = 0
            _user_scrolled = False
            # Do not pin last-updated lines. Restoring them on every header
            # rewrite moved them above the offline notices and added blanks.
            _pinned_result_notes = list(pinned)
            output.config(state=tk.NORMAL)
            output.delete(1.0, tk.END)
            _link_urls.clear()
            output.insert("1.0", header)
            output.config(state=tk.NORMAL)
            if total_results:
                update_header()
            start_loading_message("Displaying results")

        def on_chunk(shown):
            global displayed_results, total_results
            if search_id is not None and search_id != _search_id:
                return
            displayed_results = shown
            total_results = len(all_results)
            update_header()

        def paint_one(item, number):
            cname, feature, cfg = item
            display_result(feature, number, cfg, county_label=cname, hold_state=True)

        _paint_result_chunks(search_id, all_results, paint_one, on_setup, on_chunk, release)
    except Exception as e:
        _release_user_work(release)
        _close_file_search(search_id)
        append_output(f"\nDisplay error: {e}\n")
        root.after(10, position_loading)
        stop_loading(search_id)


def finish_countrywide_search(
    all_results, n_missing, n_unavail, n_zero, county_hits, hit_states,
    search_id=None, release=None, overflow=False, true_total=None, live=False,
):
    """Display countrywide results with compact counts, then cards."""
    global _result_replay
    if search_id is not None and search_id != _search_id:
        _release_user_work(release)
        _close_file_search(search_id)
        return
    try:
        found = sum(count for _st, _c, count in county_hits) if true_total is None else true_total
        header = "\n".join(
            _overflow_header_lines(overflow, found)
            + countrywide_summary_lines(
                n_missing, n_unavail, n_zero, found, hit_states, county_hits,
                live=live,
            )
        ) + "\n\n"
        pinned = _manual_warning_notes(
            search_id, _pin_overflow_notes(overflow, total=found),
        )
        previous = _result_replay
        if (
            previous
            and previous.get("kind") == "country"
            and previous.get("search_id") == search_id
            and previous.get("notes") is not None
        ):
            pinned = list(previous["notes"])
        _result_replay = {
            "kind": "country",
            "search_id": search_id,
            "results": all_results,
            "missing": n_missing,
            "unavail": n_unavail,
            "zero": n_zero,
            "hits": county_hits,
            "states": hit_states,
            "overflow": bool(overflow),
            "true_total": true_total,
            "live": bool(live),
            "notes": list(pinned),
        }

        def on_setup():
            global displayed_results, total_results, _pinned_result_notes, _user_scrolled
            total_results = len(all_results)
            displayed_results = 0
            _user_scrolled = False
            _pinned_result_notes = list(pinned)
            output.config(state=tk.NORMAL)
            output.delete(1.0, tk.END)
            _link_urls.clear()
            output.insert("1.0", header)
            output.config(state=tk.NORMAL)
            if total_results:
                update_header()
            start_loading_message("Displaying results")

        def on_chunk(shown):
            global displayed_results, total_results
            if search_id is not None and search_id != _search_id:
                return
            displayed_results = shown
            total_results = len(all_results)
            update_header()

        def paint_one(item, number):
            st, cname, feature, cfg = item
            display_result(
                feature, number, cfg, county_label=cname, hold_state=True, result_state=st,
            )

        _paint_result_chunks(search_id, all_results, paint_one, on_setup, on_chunk, release)
    except Exception as e:
        _release_user_work(release)
        _close_file_search(search_id)
        append_output(f"\nDisplay error: {e}\n")
        root.after(10, position_loading)
        stop_loading(search_id)


def _replay_saved_results():
    """Draw the stored cards again. Returns False when there is nothing to draw."""
    session = _result_replay
    if not session or session.get("search_id") != _search_id:
        return False
    kind = session.get("kind")
    if kind == "normal":
        features = session.get("features") or []
        if not features:
            return False
        finish_normal_search(
            features, session.get("cfg"), session.get("search_id"),
            session.get("notice"), None, bool(session.get("overflow")),
            session.get("true_total"),
        )
        return True
    if kind == "state":
        results = session.get("results") or []
        if not results:
            return False
        finish_statewide_search(
            results, session.get("counts") or {}, session.get("names") or [],
            session.get("search_id"), session.get("preface"), session.get("missing"),
            None, bool(session.get("overflow")), session.get("zeros"),
            session.get("true_total"),
        )
        return True
    if kind == "country":
        results = session.get("results") or []
        if not results:
            return False
        finish_countrywide_search(
            results, session.get("missing"), session.get("unavail"),
            session.get("zero"), session.get("hits") or [], session.get("states"),
            session.get("search_id"), None, bool(session.get("overflow")),
            session.get("true_total"), bool(session.get("live")),
        )
        return True
    return False


def show_next_batch(search_id=None):
    """Fetch the next batch of Deschutes details (network) then schedule all GUI
    updates on the main thread. Safe to call from a background thread."""
    global displayed_results
    if search_id is None:
        search_id = _search_id
    if search_id != _search_id:
        return
    cfg = get_cfg()
    start = displayed_results
    end = min(start + BATCH_SIZE, total_results)
    batch = all_matching_taxlots[start:end]

    prepared = []          # list of feature dicts ready for display_result
    failed_taxlots = []

    for taxlot in batch:
        if search_id != _search_id:
            return
        safe = str(taxlot).replace("'", "''")
        where = f"taxlot = '{safe}'"
        params = {
            "where": where,
            "outFields": "*",
            "returnGeometry": "false",
            "f": "pjson",
        }
        url = f"{cfg['base_url_details']}?{urlencode(params, quote_via=quote)}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with _urlopen(req, timeout=12) as response:
                data = _parse_arcgis_json(response.read())
                details = data.get("features", [])
                for d in details:
                    owner = taxlot_to_owner_map.get(taxlot, "Unknown Owner")
                    if "," in owner and ", " not in owner:
                        owner = owner.replace(",", ", ")
                    d["attributes"]["name"] = owner
                    d["attributes"]["state"] = "OR"
                    prepared.append(d)
        except Exception as e:
            failed_taxlots.append((taxlot, str(e)))
        time.sleep(0.1)

    def update_gui():
        global displayed_results
        if search_id != _search_id:
            return
        session = _result_replay
        if (
            prepared
            and session
            and session.get("kind") == "normal"
            and session.get("search_id") == search_id
        ):
            session["features"] = list(session.get("features") or []) + list(prepared)
        for item in failed_taxlots:
            taxlot, err = item
            append_output(f"Warning: Failed for taxlot {taxlot} ({err})\n")
        for d in prepared:
            display_result(d, displayed_results + 1, cfg)
            displayed_results += 1
        update_header()
        if displayed_results < total_results:
            remaining = total_results - displayed_results
            search_button.config(
                text=f"Load More Results ({remaining} left)",
                command=load_more_results,
            )
        else:
            search_button.config(text="Search", command=search_name)
            append_output("\n--- All results loaded ---\n")
        root.after(10, position_loading)
        stop_loading(search_id)

    root.after(0, update_gui)


def load_more_results():
    my_id = _search_id  # stay on the same search; don't bump id
    start_loading(current_search_county)

    def do_load():
        _set_thread_qos(False)
        _user_work_enter()
        try:
            if my_id != _search_id:
                return
            show_next_batch(my_id)
        except Exception as e:
            if my_id == _search_id:
                root.after(0, lambda: append_output(f"Error: {e}"))
                root.after(0, lambda: stop_loading(my_id))
        finally:
            _user_work_leave()

    threading.Thread(target=do_load, daemon=True).start()

