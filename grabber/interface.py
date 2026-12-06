"""Results window, search tabs, and shared controls."""
# ───────────────────────────── UI helpers ─────────────────────────────
# tag name → url for clickable links in the results window
_link_urls = {}


def maps_url_for_query(loc_query, kind=None):
    """Browser URL for the current Map Link Type, using the result address."""
    if kind is None:
        try:
            kind = map_link_type_var.get()
        except (NameError, tk.TclError):
            kind = MAP_LINK_GOOGLE_MAPS
    query = loc_query if loc_query is not None else ""
    if kind == MAP_LINK_GOOGLE_EARTH:
        return f"https://earth.google.com/web/search/{quote(query, safe=',')}/"
    if kind == MAP_LINK_APPLE_MAPS:
        return f"https://maps.apple.com/?q={quote_plus(query)}"
    return f"https://www.google.com/maps?q={quote_plus(query)}"


def _clean_view_on():
    try:
        return bool(clean_view_var.get())
    except (NameError, tk.TclError):
        return False


def on_clean_view_toggle():
    """Redraw the cards already stored. A finished search is not run again."""
    if not _search_ui_enabled():
        return
    _replay_saved_results()


def _on_check_label(variable, command, event=None):
    if command is on_auto_update_toggle:
        if disableDownload or _ui_locked or not searches_allowed:
            return "break"
    elif _ui_locked and _search_mode != SEARCH_MODE_LIVE:
        return "break"
    try:
        variable.set(not bool(variable.get()))
    except (tk.TclError, NameError):
        return
    if command is not None:
        command()
    return "break"


def _check_same_click(click, event):
    """True for a second copy of the click already applied to this box."""
    stamp = getattr(event, "time", None)
    if stamp is None:
        return False
    stamp = int(stamp)
    for previous in (click.get("press_time"), click.get("up_time")):
        if previous is None:
            continue
        if abs(stamp - int(previous)) < 50:
            return True
    return False


def _pack_labeled_checkbutton(parent, text, variable, command, **pack_kwargs):
    """Native box + separate label. The box sits 2px lower so it meets the text midline."""
    row = tk.Frame(parent)
    box = tk.Checkbutton(
        row,
        variable=variable,
        command=command,
        highlightthickness=0,
        bd=0,
        padx=0,
        pady=0,
        takefocus=0,
    )
    box.pack(side="left", pady=(_CHECKBOX_Y_NUDGE, 0), anchor="n")
    label = tk.Label(
        row,
        text=text,
        font=("Arial", 12),
        fg="#ffffff",
        anchor="w",
        justify="left",
        padx=0,
        pady=0,
        bd=0,
        highlightthickness=0,
    )
    label.pack(side="left", anchor="n")
    # One click changes the box once. On this Mac the release is what flips a
    # checkbutton. A second copy of that click must not flip it back. The
    # seal lifts on idle, before a person can click again.
    click = {
        "phase": "up", "press_time": None, "up_time": None,
        "sealed": False, "token": 0,
    }

    def seal_click(click=click):
        click["sealed"] = True
        click["token"] += 1
        token = click["token"]
        waited = {"n": 0}

        def unseal(token=token, click=click, waited=waited):
            if click["token"] != token:
                return
            if click["phase"] == "down" and waited["n"] < 1:
                waited["n"] += 1
                try:
                    root.after(0, unseal)
                except (NameError, tk.TclError):
                    click["sealed"] = False
                return
            click["sealed"] = False

        try:
            root.after_idle(unseal)
        except (NameError, tk.TclError):
            click["sealed"] = False

    def on_box_press(event, click=click):
        if click["sealed"] or _check_same_click(click, event):
            return "break"
        # Phase "down" with the seal already lifted means the mouse-up was
        # lost. This press is the next click. Ignoring it made the box dead.
        click["phase"] = "down"
        click["press_time"] = getattr(event, "time", None)
        click["up_time"] = None
        return None

    def on_box_release(event, click=click, box=box):
        if click["phase"] == "down":
            click["phase"] = "settled"
            click["up_time"] = getattr(event, "time", None)
            seal_click()
            # The class binding flips the box on this release, and only once.
            return None
        if click["sealed"] or click["phase"] == "settled" or _check_same_click(click, event):
            return "break"
        try:
            if str(box.cget("state")) == tk.DISABLED:
                return "break"
        except tk.TclError:
            return "break"
        # The press never arrived. This release is the click.
        click["phase"] = "settled"
        stamp = getattr(event, "time", None)
        click["press_time"] = stamp
        click["up_time"] = stamp
        seal_click()
        try:
            box.invoke()
        except tk.TclError:
            pass
        return "break"

    def on_label(event, click=click, variable=variable, command=command):
        if click["sealed"] or click["phase"] == "down" or _check_same_click(click, event):
            return "break"
        click["phase"] = "down"
        click["press_time"] = getattr(event, "time", None)
        click["up_time"] = None
        seal_click()
        return _on_check_label(variable, command)

    def on_label_release(event, click=click):
        if click["phase"] == "down":
            click["phase"] = "settled"
            click["up_time"] = getattr(event, "time", None)
        return "break"

    box.bind("<Button-1>", on_box_press)
    box.bind("<ButtonRelease-1>", on_box_release)
    label.bind("<Button-1>", on_label)
    label.bind("<ButtonRelease-1>", on_label_release)
    row.pack(**pack_kwargs)
    return row, box, label


def open_link(url, event=None):
    """Open url in the user's default browser (Safari, Chrome, Firefox, etc.)."""
    # new=2 → open in a new tab if the browser supports it
    webbrowser.open(url, new=2)


def set_hand_cursor(w):
    w.config(cursor="pointinghand")


def set_arrow_cursor(w):
    w.config(cursor="arrow")


def _insert_clickable_text(text, url, tag):
    """Insert *text* as a clickable link. Only the text characters are tagged
    (linestart → lineend), not empty space after the line.
    Caller is responsible for output state (NORMAL while inserting)."""
    output.insert(tk.END, text + "\n")
    output.tag_add(tag, "end-2l linestart", "end-2l lineend")
    output.tag_config(tag, foreground="#7EC8E3", underline=1)
    _link_urls[tag] = url
    output.tag_bind(tag, "<Enter>", lambda e: set_hand_cursor(output))
    output.tag_bind(tag, "<Leave>", lambda e: set_arrow_cursor(output))


def _on_output_click(event):
    """Central click handler for links — works even when the Text widget is
    DISABLED (tag_bind alone is unreliable on some macOS Tk builds)."""
    if _open_choice is not None:
        try:
            if _open_choice._suppress_close(event):
                return
        except AttributeError:
            pass
        _open_choice.close()
    try:
        idx = output.index(f"@{event.x},{event.y}")
    except tk.TclError:
        return
    for tag in output.tag_names(idx):
        target = _link_urls.get(tag)
        if not target:
            continue
        if isinstance(target, tuple) and len(target) == 2 and target[0] == "maps":
            open_link(maps_url_for_query(target[1]))
        else:
            open_link(target)
        return "break"


def reset_to_search_mode():
    global current_search_name, current_search_county, all_matching_taxlots
    global taxlot_to_owner_map, displayed_results, total_results
    current_search_name = ""
    current_search_county = ""
    all_matching_taxlots = []
    taxlot_to_owner_map = {}
    displayed_results = 0
    total_results = 0
    try:
        search_button.config(text="Search", command=search_name)
        root.after(10, position_loading)
    except NameError:
        # Called during early GUI construction before widgets exist
        pass


def _search_ui_enabled():
    """Network Search stays usable while first-launch file downloads lock file mode."""
    if _search_mode == SEARCH_MODE_LIVE:
        return True
    return bool(searches_allowed)


def _sync_search_controls():
    """Enable search fields from the current mode and download lock."""
    enabled = _search_ui_enabled()
    state = tk.NORMAL if enabled else tk.DISABLED
    for widget_name in ("search_button", "name_entry", "address_entry", "links_button"):
        try:
            globals()[widget_name].config(state=state)
        except (KeyError, NameError, tk.TclError):
            pass
    for menu_name in ("state_dropdown", "county_dropdown", "map_link_dropdown"):
        try:
            globals()[menu_name].set_enabled(enabled)
        except (KeyError, NameError, AttributeError, tk.TclError):
            pass
    try:
        clean_view_box.config(state=state)
    except (NameError, tk.TclError):
        pass
    manual_locked = disableDownload or not searches_allowed
    manual_state = tk.DISABLED if manual_locked else tk.NORMAL
    try:
        manual_update_button.config(state=manual_state)
    except (NameError, tk.TclError):
        pass
    for menu_name in ("manual_state_dropdown", "manual_county_dropdown"):
        try:
            globals()[menu_name].set_enabled(not manual_locked)
        except (KeyError, NameError, AttributeError, tk.TclError):
            pass
    auto_locked = disableDownload or not searches_allowed
    auto_state = tk.DISABLED if auto_locked else tk.NORMAL
    if disableDownload:
        _auto_update_on.clear()
        try:
            auto_update_var.set(False)
        except (NameError, tk.TclError):
            pass
    try:
        auto_update_box.config(state=auto_state)
    except (NameError, tk.TclError):
        pass
    try:
        auto_update_label.config(
            fg=_AUTO_UPDATE_DISABLED_FG if disableDownload else _AUTO_UPDATE_LABEL_FG
        )
    except (NameError, tk.TclError):
        pass
    for label_name in ("manual_state_label", "manual_county_label"):
        try:
            label = globals()[label_name]
            normal = getattr(label, "_normal_fg", None)
            if normal is None:
                normal = label.cget("fg")
                label._normal_fg = normal
            label.config(fg=_AUTO_UPDATE_DISABLED_FG if disableDownload else normal)
        except (KeyError, NameError, tk.TclError):
            pass
    try:
        _enforce_underlay_block()
    except (NameError, tk.TclError):
        pass


def _paint_mode_tabs():
    tabs = (
        (SEARCH_MODE_FILE, "file_mode_tab"),
        (SEARCH_MODE_LIVE, "live_mode_tab"),
    )
    for mode, name in tabs:
        try:
            tab = globals()[name]
        except KeyError:
            continue
        file_locked = disableDownload and mode == SEARCH_MODE_FILE
        selected = (not file_locked) and _search_mode == mode
        try:
            if file_locked:
                tab.config(
                    bg=_MODE_TAB_DISABLED_BG,
                    fg=_MODE_TAB_DISABLED_FG,
                    cursor="arrow",
                )
            else:
                tab.config(
                    bg=_MODE_TAB_ON_BG if selected else _MODE_TAB_OFF_BG,
                    fg=_MODE_TAB_ON_FG if selected else _MODE_TAB_OFF_FG,
                    cursor="pointinghand",
                )
        except (NameError, tk.TclError):
            pass


def select_search_mode(mode):
    """Switch search method. Stops a running search and clears the results window."""
    global _search_mode, _search_id
    if mode not in (SEARCH_MODE_FILE, SEARCH_MODE_LIVE):
        return
    if disableDownload and mode == SEARCH_MODE_FILE:
        return
    if mode == _search_mode:
        return
    _search_mode = mode
    _search_id += 1
    reset_to_search_mode()
    try:
        clear_output()
    except (NameError, tk.TclError):
        pass
    if not _holding_download_status:
        stop_loading()
    _paint_mode_tabs()
    _sync_search_controls()
    try:
        root.after(20, position_loading)
    except (NameError, tk.TclError):
        pass
    note_offline_selection()


def _space_after_warnings(lines):
    """One blank line between a WARNING line and whatever is under it."""
    spaced = []
    for raw in lines or []:
        text = "" if raw is None else str(raw).strip()
        if not text:
            continue
        if spaced and str(spaced[-1]).startswith("WARNING:"):
            spaced.append("")
        spaced.append(text)
    return spaced


def _restore_pinned_notes():
    """Put the last-updated lines back at the top if a redraw removed them."""
    notes = _space_after_warnings(_pinned_result_notes)
    if not notes:
        return
    leading = []
    for index in range(1, len(notes) + 1):
        start = f"{index}.0"
        if output.index(start) == output.index(tk.END):
            break
        leading.append(output.get(start, f"{index}.0 lineend").rstrip("\n"))
    if leading == notes:
        return
    found_at = []
    nonempty = {line for line in notes if line.strip()}
    line_no = 1
    while line_no <= 80:
        start = f"{line_no}.0"
        if output.index(start) == output.index(tk.END):
            break
        text = output.get(start, f"{line_no}.0 lineend").rstrip("\n")
        if text in nonempty:
            found_at.append(line_no)
        line_no += 1
    for line_no in reversed(found_at):
        output.delete(f"{line_no}.0", f"{line_no + 1}.0")
    output.insert("1.0", "\n".join(notes) + "\n\n")


def _matching_properties_line():
    if current_search_county in ("Statewide", COUNTRYWIDE):
        return f"Displaying {displayed_results}/{total_results} matching properties:"
    return (
        f"Displaying {displayed_results}/{total_results} matching properties "
        f"in {current_search_county}:"
    )


def _snapshot_yview():
    """First visible character. Stays on the same text after later inserts."""
    try:
        return output.index("@0,0")
    except (tk.TclError, NameError):
        return None


def _restore_yview(mark):
    if mark is None:
        return
    try:
        output.yview(mark)
    except (tk.TclError, NameError):
        pass


def _block_output_edit(event=None):
    return "break"


def _note_user_scrolled(event=None):
    global _user_scrolled
    _user_scrolled = True


def _bind_results_scroll():
    """Let Tk/Cocoa scroll the results. Python only records that the user moved.

    DISABLED text drops wheel events on macOS, and intercepting the wheel in
    Python (or via objc) both felt wrong and crashed on a fast spin.
    """
    output.config(state=tk.NORMAL, insertwidth=0, takefocus=0)
    for sequence in ("<Key>", "<<Paste>>", "<<Cut>>", "<<Clear>>", "<Button-2>"):
        output.bind(sequence, _block_output_edit)
    for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
        output.bind(sequence, _note_user_scrolled, add="+")
    vbar = getattr(output, "vbar", None)
    if vbar is not None:
        def _on_vbar_wheel(event):
            _note_user_scrolled()
            delta = int(getattr(event, "delta", 0) or 0)
            if abs(delta) >= 120:
                units = -(delta // 120)
            elif delta:
                units = -delta
            elif getattr(event, "num", None) == 4:
                units = -1
            elif getattr(event, "num", None) == 5:
                units = 1
            else:
                return "break"
            try:
                output.yview_scroll(int(units), "units")
            except tk.TclError:
                pass
            return "break"
        for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            vbar.bind(sequence, _on_vbar_wheel)
    try:
        output.bind("<TouchpadScroll>", _note_user_scrolled, add="+")
    except tk.TclError:
        pass


def update_header():
    header = _matching_properties_line()
    pos = None if _user_scrolled else _snapshot_yview()
    output.config(state=tk.NORMAL)
    try:
        if not _user_scrolled:
            _restore_pinned_notes()
        start = None
        try:
            if "hdr_displaying" in output.mark_names():
                start = output.index("hdr_displaying")
                line = output.get(start, f"{start} lineend")
                if line.startswith("Displaying"):
                    output.delete(start, f"{start} lineend")
                    output.insert(start, header)
                    return
        except tk.TclError:
            start = None
        line_no = 1
        found = False
        while True:
            start = f"{line_no}.0"
            end = f"{line_no + 1}.0"
            if output.index(start) == output.index(tk.END):
                break
            text = output.get(start, end).strip()
            if text.startswith("Displaying"):
                output.delete(start, end)
                output.insert(start, header + "\n")
                found = True
                break
            if text.startswith("─── Result"):
                output.insert(start, header + "\n\n")
                found = True
                break
            line_no += 1
            if line_no > 400:
                break
        if not found:
            output.insert(tk.END, header + "\n\n")
            start = output.index("end-2l linestart")
        output.mark_set("hdr_displaying", start)
        output.mark_gravity("hdr_displaying", tk.LEFT)
    finally:
        output.config(state=tk.NORMAL)
        if not _user_scrolled:
            _restore_yview(pos)


def clear_output():
    global _pinned_result_notes, _user_scrolled, _result_replay
    _pinned_result_notes = []
    _result_replay = None
    _user_scrolled = False
    output.config(state=tk.NORMAL)
    output.delete(1.0, tk.END)
    output.config(state=tk.NORMAL)
    _link_urls.clear()


def append_output(text):
    output.config(state=tk.NORMAL)
    output.insert(tk.END, text)
    output.config(state=tk.NORMAL)
    output.see(tk.END)


def _show_pinned_message(text, notes, search_id):
    """Show a short result message and keep its last-updated lines."""
    global _pinned_result_notes
    if search_id != _search_id:
        _close_file_search(search_id)
        return
    notes = _manual_warning_notes(search_id, notes)
    _pinned_result_notes = _space_after_warnings(notes)
    output.config(state=tk.NORMAL)
    output.delete("1.0", tk.END)
    if _pinned_result_notes and _pinned_result_notes[0] == MANUAL_UPDATE_WARNING:
        if not text.startswith(MANUAL_UPDATE_WARNING):
            text = MANUAL_UPDATE_WARNING + "\n\n" + text
    append_output(text)
    stop_loading(search_id)
    _close_file_search(search_id)


def _build_name_search_url(base_url, owner_field, where_filter=None):
    """ArcGIS query URL for a name-only search with INSERTNAME placeholder.

    Encoding matches the form browsers/ArcGIS expect: spaces as %20 (not +),
    and outFields=* left unencoded.  Some county servers (e.g. San Diego)
    reject the default urllib quote_plus style.
    """
    fields = owner_field if isinstance(owner_field, list) else [owner_field]
    # Match the manual form: FIELD LIKE '%INSERTNAME%'  (optionally OR'd)
    conditions = " OR ".join(f"{f} LIKE '%INSERTNAME%'" for f in fields)
    where_enc = quote(_combine_where(where_filter, conditions), safe="")
    return (
        f"{base_url}?where={where_enc}"
        f"&outFields=*&returnGeometry=false&f=pjson"
    )


def _build_details_browse_url(base_url):
    """Generic details-layer query URL (no owner field on two-step details)."""
    return f"{base_url}?where=1%3D1&outFields=*&returnGeometry=false&f=pjson"


def _insert_clickable_url(url, tag_prefix, index):
    """Insert a clickable URL line into the output widget."""
    output.config(state=tk.NORMAL)
    _insert_clickable_text(url, url, f"{tag_prefix}_{index}")
    output.config(state=tk.NORMAL)


def _state_implementation_lines(state, include_state_name=True):
    """Implemented-count and unavailable-county lines for a state's link list."""
    searchable = configured_counties(state)
    unavail = [c for c in unavailableCounties.get(state, []) if c]
    n_implemented = len(searchable) + len(unavail)
    n_max = maxCountyCount.get(state)
    where = f" in {state}" if include_state_name else ""
    if n_max is not None and n_implemented == n_max:
        total_line = (
            f"All {n_implemented} {_count_noun(n_implemented, 'county', 'counties')}"
            f"{where} have been implemented."
        )
    elif n_max is not None:
        total_line = (
            f"A total of {n_implemented}/{n_max} "
            f"{_count_noun(n_max, 'county', 'counties')}{where} "
            f"have been implemented so far."
        )
    else:
        total_line = (
            f"A total of {n_implemented} "
            f"{_count_noun(n_implemented, 'county', 'counties')}{where} "
            f"have been implemented so far."
        )
    lines = [total_line, ""]
    n_unavail = len(unavail)
    if n_unavail:
        lines.append(
            f"The following {n_unavail} {_count_noun(n_unavail, 'county', 'counties')}"
            f"{where} {_count_noun(n_unavail, 'is', 'are')} not searchable because "
            f"they do not display the owner name field in the taxlot database:"
        )
        lines.extend(unavail)
        lines.append("")
    return lines, searchable


def _append_county_search_links(state, counties, link_index):
    for cname in counties:
        cfg = CONFIG[state][cname]
        if cfg.get("is_two_step"):
            append_output(f"{cname} — Owners layer:\n")
            url = _build_name_search_url(
                cfg["base_url_owners"], cfg["owner_field"], cfg.get("where_filter")
            )
            _insert_clickable_url(url, "link_owners", link_index)
            link_index += 1
            append_output(f"\n{cname} — Details layer:\n")
            url = _build_details_browse_url(cfg["base_url_details"])
            _insert_clickable_url(url, "link_details", link_index)
            link_index += 1
            append_output("\n")
        else:
            append_output(f"{cname}:\n")
            url = _build_name_search_url(
                cfg["base_url"], cfg["owner_field"], cfg.get("where_filter")
            )
            _insert_clickable_url(url, "link", link_index)
            link_index += 1
            append_output("\n")
    return link_index


def show_county_search_links():
    """Clear results and show manual ArcGIS name-search links for the
    selected county (or every county when Statewide is selected)."""
    global _search_id
    # Cancel any live search so its results cannot overwrite these links
    _search_id += 1
    stop_loading()
    reset_to_search_mode()
    clear_output()

    state = state_var.get()
    county = county_var.get()

    if state == COUNTRYWIDE:
        link_index = 0
        states = list(CONFIG.keys())
        for i, st in enumerate(states):
            append_output(f"{st.upper()}:\n")
            intro, searchable = _state_implementation_lines(st, include_state_name=False)
            append_output("\n".join(intro) + "\n")
            link_index = _append_county_search_links(st, searchable, link_index)
            if i < len(states) - 1:
                # Last county already ends with one blank line; two more make three.
                append_output("\n\n")
        output.see("1.0")
        return

    if county == "Statewide":
        intro, searchable = _state_implementation_lines(state, include_state_name=True)
        append_output("\n".join(intro) + "\n")
        counties_to_show = searchable
    else:
        counties_to_show = [county]

    _append_county_search_links(state, counties_to_show, 0)
    output.see("1.0")


def _widget_is_under(widget, ancestor):
    while widget is not None:
        if widget == ancestor:
            return True
        widget = getattr(widget, "master", None)
    return False


def _click_is_in_open_choice(widget):
    choice = _open_choice
    if choice is None or widget is None:
        return False
    if _widget_is_under(widget, choice.button):
        return True
    panel = choice.panel
    return panel is not None and _widget_is_under(widget, panel)


def _keep_focus_off_root():
    """A field cannot take a click while the window itself holds focus."""
    try:
        if _settings_is_open():
            return
    except NameError:
        pass
    try:
        current = root.focus_get()
    except (NameError, tk.TclError):
        return
    if current is not None and current is not root:
        try:
            inside_settings = current is settings or _widget_is_under(current, settings)
        except NameError:
            inside_settings = False
        # The card's hidden field must not keep focus after settings closes,
        # or the main menus start ignoring their first click too.
        if not inside_settings:
            try:
                if current.winfo_exists():
                    return
            except tk.TclError:
                pass
    try:
        name_entry.focus_force()
    except (NameError, tk.TclError, AttributeError):
        pass


def _focus_entry(event):
    """Put the caret in the field on the click, including after a county change."""
    try:
        if _settings_is_open():
            return "break"
    except NameError:
        pass
    widget = event.widget
    try:
        widget.focus_force()
    except tk.TclError:
        try:
            widget.focus_set()
        except tk.TclError:
            pass


def clear_entry_selections(event=None):
    try:
        settings_up = _settings_is_open()
    except NameError:
        settings_up = False
    if settings_up:
        if event is not None and _click_is_in_open_choice(event.widget):
            return
        return
    if event is None:
        if _open_choice is not None:
            _open_choice.close()
        _keep_focus_off_root()
        return
    # A click on the open list belongs to that list. Any other click closes
    # it and leaves it closed.
    if _click_is_in_open_choice(event.widget):
        return
    if _open_choice is not None:
        try:
            if _open_choice._suppress_close(event):
                return
            if _widget_is_choice_button(event.widget):
                return
        except (AttributeError, NameError, tk.TclError):
            pass
        _open_choice.close()
    w = event.widget
    if w == output or w in (name_entry, address_entry):
        return
    for entry in (name_entry, address_entry):
        try:
            entry.selection_clear()
        except tk.TclError:
            pass
    try:
        output.tag_remove("sel", "1.0", tk.END)
    except tk.TclError:
        pass


def _show_loading_status(text):
    """Set the red loading line from any thread."""
    def go(t=text):
        try:
            start_loading_message(t)
        except (NameError, tk.TclError):
            pass
    try:
        root.after(0, go)
    except (NameError, tk.TclError):
        go()


def start_loading_message(text):
    global is_loading, blink_job
    loading_label.config(text=text)
    if is_loading:
        # Already blinking — only the text changes (Statewide county switches).
        # Do NOT cancel/restart the timer or the blink becomes erratic.
        return
    is_loading = True
    loading_dot.config(fg="#cc0000")
    # Ensure no leftover timer from a previous cycle
    if blink_job:
        try:
            root.after_cancel(blink_job)
        except Exception:
            pass
        blink_job = None
    blink_loading_dot()


def start_loading(county_name):
    start_loading_message(f"Loading results for {county_name}")


def stop_loading(expected_id=None):
    """Stop the loading indicator. If expected_id is given, only stop when it
    still matches the current _search_id (so a superseded search cannot kill
    the indicator of a newer search)."""
    global is_loading, blink_job
    if _holding_download_status:
        return
    if expected_id is not None and expected_id != _search_id:
        return
    is_loading = False
    if blink_job:
        try:
            root.after_cancel(blink_job)
        except Exception:
            pass
        blink_job = None
    loading_dot.config(fg="#660000")
    loading_label.config(text="")


def blink_loading_dot():
    global blink_job, is_loading
    if not is_loading:
        blink_job = None
        return
    cur = loading_dot.cget("fg")
    loading_dot.config(fg="#660000" if cur == "#cc0000" else "#cc0000")
    blink_job = root.after(250, blink_loading_dot)


def trigger_action(event=None):
    try:
        if _settings_is_open():
            return "break"
    except NameError:
        pass
    if not _search_ui_enabled():
        return
    if search_button["text"].startswith("Load More"):
        load_more_results()
    else:
        search_name()


def on_key_release(event):
    if event.keysym not in ("Return", "KP_Enter"):
        reset_to_search_mode()


