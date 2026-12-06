"""Startup, auto-update, and manual county update."""
# ───────────────────────────── Download / update services ─────────────────────
def set_searches_allowed(allowed):
    global searches_allowed, _search_id, _ui_locked
    searches_allowed = bool(allowed)
    _ui_locked = not searches_allowed
    if not searches_allowed and _search_mode != SEARCH_MODE_LIVE:
        _search_id += 1
        if not _holding_download_status:
            stop_loading()
    _sync_search_controls()


# Arial 18's bullet sits low in its line box. Geometric centering puts the
# 10pt status text about 3px above the bullet's ink.
_GOLD_TEXT_NUDGE = 3
_GOLD_DOT_X = -1
_DROPDOWN_Y_NUDGE = 3
_CHECKBOX_Y_NUDGE = 2


def align_gold_text(event=None):
    """Line the gold status text up with the bullet, using their real sizes."""
    global _gold_layout
    if getattr(align_gold_text, "busy", False):
        return
    align_gold_text.busy = True
    try:
        try:
            gold_dot.update_idletasks()
            dot_h = gold_dot.winfo_height()
            dot_w = gold_dot.winfo_width()
            if dot_h <= 1:
                dot_h = gold_dot.winfo_reqheight()
            if dot_w <= 1:
                dot_w = gold_dot.winfo_reqwidth()
            lab_h = gold_label.winfo_reqheight()
            # The bullet's ink sits low in the 18pt box. Drop the 10pt line
            # so the two inks share a center. Wrapped text stays top-aligned.
            nudge = _GOLD_TEXT_NUDGE if lab_h <= dot_h else 0
            y_guess = (dot_h - lab_h) // 2 + nudge
            if y_guess < 0:
                y_guess = 0
            row_h = max(dot_h, y_guess + lab_h)
            gold_row.pack_propagate(False)
            gold_row.configure(height=row_h)
            gold_row.update_idletasks()
            dot_y = gold_dot.winfo_y()
            live_h = gold_dot.winfo_height()
            if live_h > 1:
                dot_h = live_h
            else:
                dot_y = 0
            y = dot_y + (dot_h - lab_h) // 2 + nudge
            if y < 0:
                y = 0
            if y + lab_h > gold_row.winfo_height():
                gold_row.configure(height=y + lab_h)
            dot_place_y = dot_y if live_h > 1 else 0
            x = _GOLD_DOT_X + max(dot_w, gold_dot.winfo_width()) + 4
            shown = ""
            try:
                shown = str(gold_label.cget("text") or "")
            except tk.TclError:
                shown = ""
            text_w = 0
            if shown:
                try:
                    text_w = int(gold_label.tk.call(
                        "font", "measure", gold_label.cget("font"), shown,
                    ))
                except (tk.TclError, ValueError):
                    text_w = gold_label.winfo_reqwidth()
            wrap = 0
            try:
                wrap = int(float(gold_label.cget("wraplength")))
            except (tk.TclError, ValueError):
                wrap = 0
            if wrap > 0 and text_w > wrap:
                text_w = wrap
            _gold_layout = (
                _GOLD_DOT_X,
                dot_place_y,
                max(dot_w, 1),
                max(dot_h, 1),
                x,
                y,
                max(text_w, 0),
                max(lab_h, 1),
            )
            # While settings is open the bright copies are drawn on the root.
            if _settings_open and not getattr(align_gold_text, "keep_visible", False):
                gold_dot.place_forget()
                gold_label.place_forget()
            else:
                gold_dot.place(x=_GOLD_DOT_X, y=dot_place_y)
                gold_label.place(x=x, y=y, relwidth=1.0, width=-x)
        except (NameError, tk.TclError):
            pass
    finally:
        align_gold_text.busy = False


def fit_status_wrap(event=None):
    """Keep the dim sheet glued to the page, and do the real layout at most once a frame.

    A live resize sends a Configure for every pixel. Measuring text and
    flushing idle tasks on each one makes the window hitch.
    """
    try:
        if _settings_open:
            _track_settings_layers()
    except NameError:
        pass
    if getattr(fit_status_wrap, "job", None) is not None:
        return
    try:
        fit_status_wrap.job = root.after(16, _fit_status_wrap_now)
    except (NameError, tk.TclError):
        _fit_status_wrap_now()


def _fit_status_wrap_now():
    fit_status_wrap.job = None
    if getattr(fit_status_wrap, "busy", False):
        return
    fit_status_wrap.busy = True
    try:
        try:
            width = max(root.winfo_width() - 80, 240)
            gold_label.config(wraplength=width)
            update_prompt.config(wraplength=width)
            county_update_line.config(wraplength=width)
        except (NameError, tk.TclError):
            pass
        align_gold_text()
        try:
            _position_gear()
        except (NameError, tk.TclError):
            pass
        try:
            if _settings_open:
                _place_settings()
        except (NameError, tk.TclError):
            pass
        choice = _open_choice
        if choice is not None:
            choice.place()
    finally:
        fit_status_wrap.busy = False


def _clear_idle_gold():
    """Drop the grabbing message when this launch has nothing left to refresh."""
    if _gold_blinking and gold_label.cget("text").startswith("Grabbing most recent data"):
        stop_gold_blink("")
        gold_dot.config(fg="#6e5600")


def _grabbing_update_text(county):
    return (
        f"Grabbing most recent data from online taxlots for "
        f"{_county_sentence_name(county)} county."
    )


def _show_grabbing_gold(county):
    global _refreshing_county
    _refreshing_county = county
    if _manual_pending():
        start_gold(_manual_gold_text())
        return
    start_gold(_grabbing_update_text(county))


def start_gold(text):
    global _gold_blinking, _gold_blink_job, _gold_bright
    gold_label.config(text=text)
    fit_status_wrap()
    if _gold_blinking:
        return
    _gold_blinking = True
    _gold_bright = False
    if _gold_blink_job:
        try:
            root.after_cancel(_gold_blink_job)
        except Exception:
            pass
        _gold_blink_job = None
    blink_gold()


def stop_gold_blink(text):
    global _gold_blinking, _gold_blink_job, _gold_bright
    _gold_blinking = False
    _gold_bright = True
    if _gold_blink_job:
        try:
            root.after_cancel(_gold_blink_job)
        except Exception:
            pass
        _gold_blink_job = None
    gold_dot.config(fg="#e1b000")
    gold_label.config(text=text)
    fit_status_wrap()
    try:
        _sync_gold_overlay_color()
    except NameError:
        pass


def _pause_gold_for_auto_update():
    """Dim the refresh dot while the checkbox is holding the download."""
    if _manual_pending():
        start_gold(_manual_gold_text())
        return
    stop_gold_blink("Auto update paused.")
    try:
        gold_dot.config(fg="#6e5600")
        _sync_gold_overlay_color()
    except (NameError, tk.TclError):
        pass


def blink_gold():
    global _gold_blink_job, _gold_bright
    if not _gold_blinking:
        _gold_blink_job = None
        return
    _gold_bright = not _gold_bright
    gold_dot.config(fg="#e1b000" if _gold_bright else "#6e5600")
    try:
        _sync_gold_overlay_color()
    except NameError:
        pass
    _gold_blink_job = root.after(250, blink_gold)


_UPDATED_RECORDS_TEXT = "Taxlot records updated to most recent data."


def show_finished_updating():
    """Leave the finished sentence on screen. It does not expire."""
    global _finish_seconds_left, _finish_timer
    _finish_seconds_left = 0
    if _finish_timer is not None:
        try:
            root.after_cancel(_finish_timer)
        except Exception:
            pass
        _finish_timer = None
    update_prompt.config(text=_UPDATED_RECORDS_TEXT)
    if not update_prompt.winfo_ismapped():
        update_prompt.pack(anchor="w", pady=(2, 0))
    fit_status_wrap()


def show_county_up_to_date(county):
    """Show "{name} county up to date" for 5 seconds.

    The countdown starts immediately. It keeps running when the window is in
    the background, and a newer county replaces the line and starts its own
    5 seconds.
    """
    global _county_line_job, _county_line_token
    _county_line_token += 1
    token = _county_line_token
    name = _county_sentence_name(county)
    try:
        county_update_line.config(text=f"{name} county up to date")
    except (NameError, tk.TclError):
        return
    if _county_line_job is not None:
        try:
            root.after_cancel(_county_line_job)
        except Exception:
            pass

    def clear(token=token):
        global _county_line_job
        if token != _county_line_token:
            return
        _county_line_job = None
        try:
            county_update_line.config(text="")
        except (NameError, tk.TclError):
            pass

    _county_line_job = root.after(5000, clear)


def on_app_focus_change(event=None):
    return


def initial_download(missing):
    if disableDownload:
        def finished_disabled():
            global _holding_download_status
            _holding_download_status = False
            stop_loading()
            set_searches_allowed(True)
        root.after(0, finished_disabled)
        return
    for state, county in missing:
        _show_loading_status(f"Downloading {county} in {state} from ArcGIS")
        time.sleep(0.15)
        path = county_file_path(current_data_dir(), state, county)
        try:
            download_county_file(CONFIG[state][county], path, polite=False)
        except Exception:
            _counties_download_failed.add((state, county))
            leave_download_unfinished(path)
            root.after(0, lambda c=county, st=state: append_output(offline_county_message(c, st)))

    def finished():
        global _holding_download_status
        _holding_download_status = False
        stop_loading()
        set_searches_allowed(True)
        note_offline_selection()
        # First-time downloads are finished. One refresh pass may start now.
        _begin_session_refresh()

    root.after(0, finished)


def _auto_update_pref_path():
    return _app_support_dir() / "auto_update.txt"


def _read_auto_update_pref():
    """Off until the user turns it on. Missing or invalid files stay off."""
    if disableDownload:
        return False
    try:
        return _auto_update_pref_path().read_text(encoding="utf-8").strip() == "1"
    except OSError:
        return bool(AUTO_UPDATE_DEFAULT)


def _write_auto_update_pref(enabled):
    if disableDownload:
        return
    path = _auto_update_pref_path()
    tmp = path.with_name(path.name + ".replacing")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text("1\n" if enabled else "0\n", encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def on_auto_update_toggle():
    """Pause or resume this launch's refresh. The choice is kept for next time.

    Turning it off does not delete the update file. Closing the app does that
    on the next launch, the same way any unfinished download is removed.
    Turning it back on here wakes the waiting download thread.
    """
    if disableDownload or not searches_allowed:
        return
    enabled = bool(auto_update_var.get())
    _write_auto_update_pref(enabled)
    if enabled:
        _auto_update_on.set()
        if _refresh_active:
            if _refreshing_county:
                start_gold(_grabbing_update_text(_refreshing_county))
            else:
                start_gold("Grabbing most recent data from online taxlots.")
            return
        # Startup deletes unfinished update files before a refresh may start.
        # A pass that already finished stays finished. First-time downloads
        # call _begin_session_refresh when they are done.
        if not _startup_ready or _holding_download_status or _refresh_started:
            return
        _begin_session_refresh()
        return
    _auto_update_on.clear()
    if _refresh_active:
        _pause_gold_for_auto_update()


def _current_file_is_from_this_session(state, county):
    """True when the file's updated stamp was written during this launch."""
    path = county_file_path(current_data_dir(), state, county)
    header = peek_county_header(path) if path.is_file() else None
    if not header:
        return False
    try:
        stamp = datetime.strptime(header[0], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return False
    return stamp >= _session_started.replace(microsecond=0)


def refresh_candidates():
    """Counties whose saved date is older than this launch, oldest first.

    The clock moving forward does not make a county due again. A file written
    during this launch is skipped, and so is a county this launch already
    queued. A county with no finished file is skipped. It does not block the
    refresh, and this pass does not create a current file for it. The oldest
    saved date is first so a later launch continues with whoever has waited longest.
    """
    ranked = []
    for state, county in iter_implemented_counties():
        if (state, county) in _session_refresh_claimed:
            continue
        if not current_file_is_ready(state, county):
            continue
        if _current_file_is_from_this_session(state, county):
            continue
        path = county_file_path(current_data_dir(), state, county)
        header = peek_county_header(path)
        stamp = header[0] if header else ""
        ranked.append((stamp, state, county))
    ranked.sort()
    return [(state, county) for _stamp, state, county in ranked]


def _begin_session_refresh():
    """Start the one refresh pass for this launch, after startup loading.

    The pass stays idle while the auto-update checkbox is off. Turning the
    box on later in this launch starts it then.
    """
    global _refresh_started, _refresh_active, schedule
    if disableDownload:
        return
    if _refresh_started:
        return
    if not _auto_update_on.is_set():
        return
    due = list(refresh_candidates())
    # This launch's order. The next launch builds a new list from the files on disk.
    schedule = due
    if not due:
        return
    _refresh_started = True
    _refresh_active = True
    for pair in due:
        _session_refresh_claimed.add(pair)
    _show_grabbing_gold(due[0][1])
    threading.Thread(target=lambda due=list(schedule): background_update(due), daemon=True).start()


def background_update(due):
    """Update one scheduled county fully, then move to the next.

    `due` is this session's schedule, oldest current file first. The list is
    fixed when the pass starts. A later clock reading cannot add counties or
    start another pass. Each finished update file replaces that county before
    the next download starts.
    """
    if disableDownload:
        root.after(0, _mark_refresh_inactive)
        return
    _set_thread_qos(True)
    due = list(due)
    if not due:
        root.after(0, _clear_idle_gold)
        root.after(0, _mark_refresh_inactive)
        return
    global _refreshing_county, _auto_download_county
    failed = []
    succeeded = []
    swapped = 0
    for state, county in due:
        # A manual update pauses this pass and uses its own file.
        _wait_while_manual()
        _wait_for_auto_update()
        if _current_file_is_from_this_session(state, county):
            succeeded.append((state, county))
            continue
        _refreshing_county = county
        root.after(0, lambda c=county: _show_grabbing_gold(c))
        path = county_file_path(update_data_dir(), state, county)
        _auto_download_county = (state, county)
        try:
            download_county_file(CONFIG[state][county], path, polite=True)
            outcome = _commit_county_update(state, county)
            if outcome == "failed":
                failed.append((state, county))
                continue
        except ManualPreempt:
            try:
                if path.exists():
                    path.unlink()
            except OSError:
                pass
            _wait_while_manual()
            if _current_file_is_from_this_session(state, county):
                succeeded.append((state, county))
                swapped += 1
            else:
                failed.append((state, county))
            continue
        except Exception:
            failed.append((state, county))
            if path.exists():
                try:
                    path.unlink()
                except OSError:
                    pass
            continue
        finally:
            _auto_download_county = None
        succeeded.append((state, county))
        if outcome == "replaced":
            swapped += 1

    def finish():
        global session_failed_counties
        _mark_refresh_inactive()
        session_failed_counties = set(failed)
        missed = len(due) - len(succeeded)
        if missed:
            when = format_updated_for_user(_now_stamp())
            noun = "county" if missed == 1 else "counties"
            stop_gold_blink(
                f"All except {missed} {noun} up to date as of {when}. "
                "Counties that were not updated in this session will notify you before displaying results."
            )
            return
        session_failed_counties = set()
        _feature_cache.clear()
        _feature_cache_order.clear()
        stop_gold_blink("All downloaded taxlots up to date.")
        # The sentence stays only after a current file was actually swapped.
        if swapped:
            show_finished_updating()

    root.after(0, finish)


def _mark_refresh_inactive():
    global _refresh_active, _refreshing_county
    _refresh_active = False
    _refreshing_county = None


def _manual_pending():
    return _manual_active is not None or bool(_manual_queue)


def _manual_gold_text():
    """One county uses the manual sentence. A queue lists state and county."""
    items = []
    if _manual_active is not None:
        items.append(_manual_active)
    items.extend(_manual_queue)
    if not items:
        return ""
    if len(items) == 1:
        _state, county = items[0]
        return f"Manually updating {_county_sentence_name(county)} County"
    parts = [
        f"{state}: {_county_sentence_name(county)}"
        for state, county in items
    ]
    return "Updating " + ", ".join(parts)


def _refresh_manual_gold():
    """Show the manual line, or hand the dot back when that queue is empty."""
    text = _manual_gold_text()
    if text:
        start_gold(text)
        return
    if _refresh_active and not _auto_update_on.is_set():
        _pause_gold_for_auto_update()
        return
    if _refresh_active and _refreshing_county:
        start_gold(_grabbing_update_text(_refreshing_county))
        return
    if _refresh_active:
        start_gold("Grabbing most recent data from online taxlots.")
        return
    try:
        current = gold_label.cget("text")
    except (NameError, tk.TclError):
        return
    if current.startswith("Manually updating ") or current.startswith("Updating "):
        stop_gold_blink("")
        try:
            gold_dot.config(fg="#6e5600")
        except (NameError, tk.TclError):
            pass


def _counties_in_search(state, county):
    """Counties a file-mode search will read. Live search does not use this."""
    if state == COUNTRYWIDE:
        return set(iter_implemented_counties())
    if county == "Statewide":
        return {(state, name) for name in configured_counties(state)}
    return {(state, county)}


def _open_file_search(search_id, scope):
    """Hold county-file swaps for this search until its results are on screen."""
    scope = set(scope)
    # manual lock, then replace lock. A manual queue change cannot land
    # between the snapshot and the job record.
    with _manual_lock:
        pending = set(_manual_queue)
        if _manual_active is not None:
            pending.add(_manual_active)
        with _replace_lock:
            previous = _file_search_jobs.get(search_id) or {}
            _file_search_jobs[search_id] = {
                "scope": scope,
                "manual": bool(previous.get("manual") or (scope & pending)),
            }


def _close_file_search(search_id):
    with _replace_lock:
        if search_id not in _file_search_jobs:
            return
        del _file_search_jobs[search_id]
    threading.Thread(target=_flush_deferred_replaces, daemon=True).start()


def _county_search_held(state, county):
    pair = (state, county)
    with _replace_lock:
        return any(pair in job["scope"] for job in _file_search_jobs.values())


def _mark_manual_overlap(state, county):
    pair = (state, county)
    with _replace_lock:
        for job in _file_search_jobs.values():
            if pair in job["scope"]:
                job["manual"] = True


def _manual_warning_notes(search_id, notes):
    with _manual_lock:
        pending = set(_manual_queue)
        if _manual_active is not None:
            pending.add(_manual_active)
        with _replace_lock:
            job = _file_search_jobs.get(search_id)
            manual = bool(job and job.get("manual"))
            if job and (job["scope"] & pending):
                job["manual"] = True
                manual = True
    lines = list(notes or [])
    if not manual:
        return lines
    body = []
    for line in lines:
        text = "" if line is None else str(line).strip()
        if not text or text == MANUAL_UPDATE_WARNING:
            continue
        body.append(text)
    return _space_after_warnings([MANUAL_UPDATE_WARNING, *body])


def _ensure_manual_warning_visible(search_id):
    """Put the manual-update warning on screen if that update overlapped this search."""
    global _pinned_result_notes
    notes = _manual_warning_notes(search_id, _pinned_result_notes)
    if notes == list(_pinned_result_notes):
        return
    _pinned_result_notes = notes
    try:
        _restore_pinned_notes()
    except (NameError, tk.TclError):
        pass


def _replace_one_county(state, county, src=None, create=False):
    """Swap one finished update file over the current file.

    The results window is left as it is. Auto-update does not create a first
    current file. A manual update may, because the user asked for that county.
    The current file stays searchable until the swap. The swap is one atomic
    replace, so a search never reads a mix of two files.
    """
    if src:
        src = Path(src)
    else:
        src = county_file_path(update_data_dir(), state, county)
    dest = county_file_path(current_data_dir(), state, county)
    if not src.is_file():
        return False
    if not dest.is_file() and not create:
        return False
    header = peek_county_header(src)
    if not header or not header[1]:
        try:
            src.unlink()
        except OSError:
            pass
        return False
    try:
        con = _connect_county_db(src, readonly=True)
        try:
            row = con.execute("SELECT COUNT(*) FROM parcels").fetchone()
            nparcels = int(row[0] if row else 0)
        finally:
            con.close()
    except sqlite3.Error:
        nparcels = 0
    if nparcels < 1:
        try:
            src.unlink()
        except OSError:
            pass
        return "failed"
    if _county_search_held(state, county):
        return "deferred"
    # Copy first. If a file search starts before the swap, keep the old file
    # and let the caller try again after that search has displayed.
    copied = _copy_data_file(
        src,
        dest,
        before_replace=lambda: not _county_search_held(state, county),
    )
    if not copied:
        return "deferred"
    try:
        src.unlink()
    except OSError:
        pass
    try:
        root.after(0, lambda county=county: show_county_up_to_date(county))
    except (NameError, tk.TclError, RuntimeError):
        pass
    return "replaced"


def _remember_deferred_replace(state, county, src, create):
    item = (state, county, str(src) if src else "", bool(create))
    with _replace_lock:
        if item not in _deferred_replaces:
            _deferred_replaces.append(item)


def _commit_county_update(state, county, src=None, create=False):
    """Install a finished update file, waiting out a file search that is reading it.

    A search that already started keeps the file it is reading on screen. The
    new file is swapped in only after that search has finished displaying.
    Auto-update then replaces the file. A manual update also leaves the
    warning on those results until the user searches again.
    """
    outcome = _replace_one_county(state, county, src=src, create=create)
    if outcome == "deferred":
        _remember_deferred_replace(state, county, src, create)
        return "deferred"
    if outcome == "replaced":
        return "replaced"
    return "failed"


def _flush_deferred_replaces():
    with _replace_lock:
        pending = list(_deferred_replaces)
        _deferred_replaces.clear()
    still = []
    for state, county, src, create in pending:
        if _county_search_held(state, county):
            still.append((state, county, src, bool(create)))
            continue
        outcome = _replace_one_county(
            state, county, src=src or None, create=bool(create),
        )
        if outcome == "deferred":
            still.append((state, county, src, bool(create)))
    if not still:
        return
    with _replace_lock:
        existing = list(_deferred_replaces)
        _deferred_replaces[:] = still + [item for item in existing if item not in still]


def _manual_update_path(state, county):
    """A separate file so a paused auto-update download is not overwritten."""
    current = county_file_path(update_data_dir(), state, county)
    return current.with_name(current.name + ".manual")


def _wait_while_manual():
    while _manual_pending():
        time.sleep(0.05)


def request_manual_update(state, county):
    """Queue one county. This does not turn on auto-update."""
    if disableDownload:
        return
    if state not in CONFIG or county not in CONFIG.get(state, {}):
        return
    if county not in configured_counties(state):
        return
    pair = (state, county)
    already = False
    with _manual_lock:
        if pair == _manual_active or pair in _manual_queue:
            already = True
        else:
            _manual_queue.append(pair)
    _mark_manual_overlap(state, county)
    _call_on_ui(_refresh_manual_gold)
    if not already:
        _ensure_manual_thread()


def _call_on_ui(callback):
    """Schedule a Tk update. A closed window must not cancel the download."""
    try:
        root.after(0, callback)
    except (NameError, tk.TclError, RuntimeError):
        return


def _ensure_manual_thread():
    global _manual_thread_running
    with _manual_lock:
        if _manual_thread_running:
            return
        _manual_thread_running = True
    threading.Thread(target=_manual_worker, daemon=True).start()


def _manual_worker():
    """Download queued counties one at a time, ahead of auto-update."""
    global _manual_active, _manual_thread_id, _manual_thread_running
    _manual_thread_id = threading.get_ident()
    _set_thread_qos(True)
    try:
        while True:
            with _manual_lock:
                if not _manual_queue:
                    _manual_active = None
                    break
                state, county = _manual_queue.pop(0)
                _manual_active = (state, county)
            _call_on_ui(_refresh_manual_gold)
            path = _manual_update_path(state, county)
            try:
                download_county_file(CONFIG[state][county], path, polite=True)
                _commit_county_update(state, county, src=path, create=True)
            except Exception:
                try:
                    if path.exists():
                        path.unlink()
                except OSError:
                    pass
            finally:
                with _manual_lock:
                    if _manual_active == (state, county):
                        _manual_active = None
            _call_on_ui(_refresh_manual_gold)
    finally:
        _manual_thread_id = None
        with _manual_lock:
            _manual_thread_running = False
            leftover = bool(_manual_queue)
        if leftover:
            _ensure_manual_thread()
        else:
            _call_on_ui(_refresh_manual_gold)


def _finish_startup_check():
    global _holding_download_status, _startup_ready
    _startup_ready = True
    if disableDownload or not _storage_ready:
        _holding_download_status = False
        stop_loading()
        set_searches_allowed(True)
        note_offline_selection()
        return
    missing = [
        (state, county)
        for state, county in iter_implemented_counties()
        if not current_file_is_ready(state, county)
    ]
    if missing:
        _holding_download_status = True
        set_searches_allowed(False)
        threading.Thread(target=lambda: initial_download(missing), daemon=True).start()
        return
    _holding_download_status = False
    stop_loading()
    set_searches_allowed(True)
    note_offline_selection()
    _begin_session_refresh()
    if _refresh_started:
        return
    try:
        if not _gold_blinking:
            gold_label.config(text="")
    except (NameError, tk.TclError):
        pass


def _running_app_bundle():
    """The .app this frozen process is running from, or None in source."""
    if not getattr(sys, "frozen", False):
        return None
    return Path(sys.executable).resolve().parent.parent.parent


def _applications_bundle():
    return Path("/Applications/DataGrabber.app")


def _app_is_in_applications(bundle):
    if bundle is None:
        return False
    try:
        return Path(bundle).resolve() == _applications_bundle().resolve()
    except OSError:
        return False


def _same_path(a, b):
    try:
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return False


def _unique_trash_destination(name):
    trash = Path.home() / ".Trash"
    trash.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H%M%S")
    n = 0
    while True:
        suffix = "" if n == 0 else f"-{n}"
        dest = trash / f"{Path(name).stem} {stamp}-{os.getpid()}{suffix}{Path(name).suffix}"
        if not dest.exists():
            return dest
        n += 1
        if n > 50:
            return trash / f"{Path(name).stem} {stamp}-{os.getpid()}-{time.time_ns()}{Path(name).suffix}"


def _finder_trash(path):
    posix = str(Path(path))
    script = (
        "tell application \"Finder\"\n"
        "try\n"
        f"set p to POSIX file {json.dumps(posix)} as alias\n"
        "delete p\n"
        "end try\n"
        "end tell"
    )
    try:
        subprocess.run(
            ["/usr/bin/osascript", "-e", script],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    try:
        return not Path(path).exists()
    except OSError:
        return False


def _move_to_user_trash(path):
    """Put path in ~/.Trash. Never touches /Applications/DataGrabber.app."""
    path = Path(path)
    try:
        if not path.exists():
            return True
    except OSError:
        return False
    if _same_path(path, _applications_bundle()):
        return True
    try:
        dest = _unique_trash_destination(path.name)
        os.rename(str(path), str(dest))
        return not path.exists()
    except OSError:
        pass
    return _finder_trash(path)


def _detach_installer_volumes():
    for name in ("DataGrabber", "DataGrabber Installer", "Install DataGrabber"):
        volume = Path("/Volumes") / name
        if not volume.exists():
            continue
        try:
            subprocess.run(
                ["/usr/bin/hdiutil", "detach", str(volume), "-force"],
                capture_output=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass


def _cleanup_installer():
    """After the user drags the app into Applications, throw away the installer.

    The rebuild puts DataGrabber.dmg on the Desktop. Launching the Applications
    copy unmounts the disk image and moves the .dmg (and leftover Desktop or
    Downloads .app) to Trash.
    """
    if not getattr(sys, "frozen", False):
        return
    if not _app_is_in_applications(_running_app_bundle()):
        return
    _detach_installer_volumes()
    for path in (
        Path.home() / "Desktop" / "DataGrabber.dmg",
        Path.home() / "Downloads" / "DataGrabber.dmg",
        Path.home() / "Desktop" / "DataGrabber.app",
        Path.home() / "Downloads" / "DataGrabber.app",
    ):
        _move_to_user_trash(path)


def begin_data_services():
    """Fill county files, then search.

    Order: lock the UI, throw away the installer DMG when running from
    Applications, show Initializing, create folders, migrate/relocate/delete
    unfinished, adopt legacy .py files. A missing county is downloaded
    from that county's taxlot server, the same way an update is. An
    existing current file is left in place.
    """
    global _holding_download_status, _startup_ready, _storage_ready
    _cleanup_installer()
    if disableDownload:
        _holding_download_status = False
        _startup_ready = True
        _storage_ready = False
        _auto_update_on.clear()
        try:
            auto_update_var.set(False)
        except (NameError, tk.TclError):
            pass
        stop_loading()
        set_searches_allowed(True)
        _paint_mode_tabs()
        note_offline_selection()
        return
    _holding_download_status = True
    set_searches_allowed(False)
    start_loading_message("Initializing")
    if not prepare_storage_access():
        _holding_download_status = False
        _startup_ready = True
        _storage_ready = False
        stop_loading()
        set_searches_allowed(True)
        return
    try:
        current_data_dir().mkdir(parents=True, exist_ok=True)
        update_data_dir().mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        path = current_data_dir()
        if _is_permission_error(exc):
            _ask_for_saved_permission(path)
        else:
            _tell_storage_error(path, exc)
        _holding_download_status = False
        _startup_ready = True
        _storage_ready = False
        stop_loading()
        set_searches_allowed(True)
        return
    _storage_ready = True

    def prepare():
        global _storage_ready
        _set_thread_qos(True)
        try:
            bundle = _bundle_resources_dir()
            if bundle is not None:
                try:
                    migrate_bundled_taxlots(bundle, _app_support_dir())
                except OSError as exc:
                    if _is_permission_error(exc):
                        raise
            relocate_county_files(current_data_dir())
            delete_unconfigured_county_files(current_data_dir())
            delete_unfinished_files(current_data_dir())
            clear_directory(update_data_dir())
            for state, county in iter_implemented_counties():
                if current_file_is_ready(state, county):
                    continue
                legacy = county_file_path(current_data_dir(), state, county).with_suffix(".py")
                header = _peek_py_header(legacy) if legacy.is_file() else None
                if not header or not header[1]:
                    continue
                try:
                    root.after(0, lambda st=state, c=county: _show_prepare_status(st, c))
                except tk.TclError:
                    return
                try:
                    adopt_legacy_county_file(state, county)
                except Exception:
                    pass
        except OSError as exc:
            _storage_ready = False
            path = current_data_dir()
            try:
                root.after(
                    0,
                    lambda e=exc, p=path: (
                        _ask_for_saved_permission(p)
                        if _is_permission_error(e)
                        else _tell_storage_error(p, e)
                    ),
                )
            except tk.TclError:
                pass
        finally:
            try:
                root.after(0, _finish_startup_check)
            except tk.TclError:
                pass

    threading.Thread(target=prepare, daemon=True).start()


def _show_prepare_status(state, county):
    try:
        start_loading_message(
            f"Preparing {_county_in_state(state, county)} for search."
        )
    except (NameError, tk.TclError):
        pass

