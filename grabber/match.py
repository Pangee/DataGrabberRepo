"""Decide which parcels match a name or address."""


def _field_text(attrs, field):
    if not field:
        return ""
    return _clean_field(attrs.get(field)) or ""


def _fallback_address_fields(cfg):
    raw = (cfg or {}).get("fallback_address_field")
    if not raw:
        return []
    if isinstance(raw, (list, tuple)):
        return [name for name in raw if name]
    return [raw]


def _pick_street_value(candidates):
    """Prefer a value that looks like a street (has a digit)."""
    found = [(field, val) for field, val in candidates if val]
    if not found:
        return "", None
    for field, val in found:
        if re.search(r"\d", val):
            return val, field
    return found[0][1], found[0][0]


def _deschutes_address_match(attrs, address):
    """Same rules as build_deschutes_address_where. The SQL does not wrap fields in UPPER()."""
    parts = address.split()
    house_num = None
    remaining = parts[:]
    if parts and parts[0].isdigit():
        house_num = parts[0]
        remaining = parts[1:]
    common_types = {"ST", "AVE", "RD", "DR", "LN", "CT", "WAY", "BLVD", "PL", "TER", "CIR", "LOOP", "PKWY", "HWY"}
    street_type = remaining[-1] if remaining and remaining[-1] in common_types else None
    street_name_parts = remaining[:-1] if street_type else remaining
    street_name = " ".join(street_name_parts) if street_name_parts else None
    if house_num is None and street_name is None and street_type is None:
        return address in _field_text(attrs, "address")
    if house_num is not None and str(attrs.get("house_number")).strip() != house_num:
        return False
    if street_name is not None and street_name not in _field_text(attrs, "street_name"):
        return False
    if street_type is not None and _field_text(attrs, "street_type") != street_type:
        return False
    return True


def record_matches(attrs, name_input, address_input, cfg):
    """Local equivalent of the ArcGIS WHERE the live search used to send."""
    name = " ".join(name_input.strip().upper().split()) if name_input else ""
    address = " ".join(address_input.strip().upper().split()) if address_input else ""
    if name:
        owner_fields = cfg.get("owner_field", "NAME")
        if not isinstance(owner_fields, list):
            owner_fields = [owner_fields]
        for word in _name_words(name_input):
            if not any(word in _field_text(attrs, field).upper() for field in owner_fields):
                return False
    if address and cfg.get("is_two_step"):
        return _deschutes_address_match(attrs, address)
    if address:
        haystack = _field_text(attrs, cfg.get("address_field")).upper()
        parts = address.split()
        if parts and parts[0].isdigit():
            if not haystack.startswith(parts[0] + " "):
                return False
            rest = parts[1:]
        else:
            rest = parts
        for part in rest:
            if part and part not in haystack:
                return False
    return True


def filter_county_features(features, name_input, address_input, cfg):
    matched = []
    for feature in features:
        attrs = feature.get("attributes") or {}
        if record_matches(attrs, name_input, address_input, cfg):
            matched.append(feature)
    return matched


_STREET_TYPES = {
    "ST", "AVE", "RD", "DR", "LN", "CT", "WAY", "BLVD", "PL", "TER", "CIR", "LOOP", "PKWY", "HWY",
}


def _name_words(name_input):
    """Skip one-letter initials when a longer name word is also present."""
    name = " ".join(name_input.strip().upper().split()) if name_input else ""
    words = []
    seen = set()
    for word in re.split(r"\s+", name):
        word = word.strip(",.")
        if not word or word in seen:
            continue
        seen.add(word)
        words.append(word)
    long_words = [word for word in words if len(word) > 1]
    return long_words if long_words else words


def _prefix_upper_bound(prefix):
    """First string that does not start with prefix."""
    return prefix[:-1] + chr(ord(prefix[-1]) + 1)


def _match_query(name_input, address_input, cfg):
    """SQL for the same match record_matches uses. Parameters stay literal."""
    address = " ".join(address_input.strip().upper().split()) if address_input else ""
    clauses = []
    params = []
    for word in _name_words(name_input):
        clauses.append("instr(owner, ?) > 0")
        params.append(word)
    if address and cfg.get("is_two_step"):
        parts = address.split()
        house_num = None
        remaining = parts[:]
        if parts and parts[0].isdigit():
            house_num = parts[0]
            remaining = parts[1:]
        street_type = remaining[-1] if remaining and remaining[-1] in _STREET_TYPES else None
        street_name_parts = remaining[:-1] if street_type else remaining
        street_name = " ".join(street_name_parts) if street_name_parts else None
        if house_num is None and street_name is None and street_type is None:
            clauses.append("instr(address, ?) > 0")
            params.append(address)
        else:
            if house_num is not None:
                clauses.append("house_number = ?")
                params.append(house_num)
            if street_name is not None:
                clauses.append("instr(street_name, ?) > 0")
                params.append(street_name)
            if street_type is not None:
                clauses.append("street_type = ?")
                params.append(street_type)
    elif address:
        parts = address.split()
        if parts and parts[0].isdigit():
            prefix = parts[0] + " "
            clauses.append("address >= ? AND address < ?")
            params.append(prefix)
            params.append(_prefix_upper_bound(prefix))
            parts = parts[1:]
        for part in parts:
            if part:
                clauses.append("instr(address, ?) > 0")
                params.append(part)
    where = " AND ".join(clauses) if clauses else "1"
    return where, params


def _open_county_query(path, name_input, address_input, cfg):
    header = peek_county_header(path)
    if header is None or not header[1]:
        raise CountyDownloadError(f"{Path(path).name} is not a finished county file")
    where, params = _match_query(name_input, address_input, cfg)
    con = _connect_county_db(path, readonly=True)

    def yield_to_ui():
        time.sleep(0)
        return 0

    con.set_progress_handler(yield_to_ui, 200_000)
    return con, where, params


def query_county_match(path, name_input, address_input, cfg, limit=None):
    """True match count, plus at most *limit* attribute rows for display."""
    con, where, params = _open_county_query(path, name_input, address_input, cfg)
    try:
        t0 = time.perf_counter()
        row = con.execute(f"SELECT COUNT(*) FROM parcels WHERE {where}", params).fetchone()
        nmatch = int(row[0] if row else 0)
        fetch_limit = 0 if limit == 0 else (nmatch if limit is None else max(int(limit), 0))
        _eta_emit("_eta_file_counted", time.perf_counter() - t0, nmatch, fetch_limit)
        if not nmatch or limit == 0:
            return nmatch, []
        max_rows = nmatch if limit is None else max(int(limit), 0)
        features = []
        cursor = con.execute(
            f"SELECT attributes FROM parcels WHERE {where} ORDER BY id", params,
        )
        t1 = time.perf_counter()
        while True:
            chunk = cursor.fetchmany(50)
            if not chunk:
                break
            for (raw,) in chunk:
                try:
                    attrs = json.loads(raw)
                except json.JSONDecodeError as exc:
                    raise CountyDownloadError(
                        f"{Path(path).name} has a damaged record"
                    ) from exc
                features.append({"attributes": attrs})
                if len(features) >= max_rows:
                    _eta_emit("_eta_file_scanned", time.perf_counter() - t1)
                    return nmatch, features
            time.sleep(0)
        _eta_emit("_eta_file_scanned", time.perf_counter() - t1)
        return nmatch, features
    finally:
        con.close()


def query_county_count(path, name_input, address_input, cfg):
    """How many parcels match. Does not load attribute blobs."""
    nmatch, _features = query_county_match(
        path, name_input, address_input, cfg, limit=0,
    )
    return nmatch


def query_county_features(path, name_input, address_input, cfg, limit=None):
    """Matching parcels only. The whole county file is not loaded."""
    _nmatch, features = query_county_match(
        path, name_input, address_input, cfg, limit=limit,
    )
    return features


def _county_in_state(state, county):
    return f"{_county_sentence_name(county)} county in {state}"


def offline_county_message(county, state=None):
    name = _county_sentence_name(county)
    return (
        f"{name} county could not be downloaded, its ArcGIS taxlot database "
        "is currently down.\n"
    )


def statewide_preface_lines(stale_lines, missing_counties):
    """Offline-file notices sit at the top, then last-updated lines.

    One blank line separates the two groups.
    """
    offline = [offline_county_message(cname).rstrip("\n") for cname in missing_counties]
    lines = list(offline)
    if offline and stale_lines:
        lines.append("")
    lines.extend(stale_lines)
    return lines


def _cap_display_list(items):
    """Keep the first 10000 display rows. True when more existed."""
    overflow = len(items) > RESULT_DISPLAY_CAP
    if overflow:
        items = items[:RESULT_DISPLAY_CAP]
    return items, overflow


def _overflow_header_lines(overflow, total=None):
    if overflow:
        return [overflow_warning_line(total), ""]
    return []


def _pin_overflow_notes(overflow, extra_lines=None, total=None):
    notes = []
    if overflow:
        notes.append(overflow_warning_line(total))
    extra = []
    for line in extra_lines or []:
        text = str(line).rstrip("\n")
        if text.strip():
            extra.append(text)
    if notes and extra:
        notes.append("")
    notes.extend(extra)
    return notes


def statewide_result_header_lines(
    preface_lines, unavail, zero_counties, county_counts, all_county_names, state,
    overflow=False, total=None,
):
    """Statewide results header.

    Offline-file notices sit at the top, then last-updated, then not-searchable.
    One blank line separates those groups. An overflow warning, when present,
    is the first line.
    """
    if total is None:
        total = sum(county_counts.values())
    lines = []
    lines.extend(_overflow_header_lines(overflow, total))
    if preface_lines:
        lines.extend(preface_lines)
        lines.append("")
    n_unavail = len(unavail)
    if n_unavail:
        lines.append(
            f"The following {n_unavail} {_count_noun(n_unavail, 'county', 'counties')} "
            f"in {state} {_count_noun(n_unavail, 'is', 'are')} not searchable:"
        )
        lines.extend(unavail)
        lines.append("")
    n_zero = len(zero_counties)
    if n_zero:
        lines.append(
            f"The following {n_zero} {_count_noun(n_zero, 'county', 'counties')} "
            f"did not return any results:"
        )
        lines.extend(zero_counties)
        lines.append("")
    hit_counties = len(county_counts)
    if total:
        lines.append(
            f"{total} {_count_noun(total, 'result')} found in {hit_counties} "
            f"{_count_noun(hit_counties, 'county', 'counties')}:"
        )
        for cname in all_county_names:
            if cname in county_counts:
                cnt = county_counts[cname]
                lines.append(f"{cnt} {_count_noun(cnt, 'result')} found in {cname}")
    else:
        lines.append("No matching properties found.")
    return lines


def selection_needs_offline_notice(state, county):
    """The selected county has no finished file the search can use."""
    if _search_mode == SEARCH_MODE_LIVE:
        return False
    if not county or county == "Statewide":
        return False
    if county not in CONFIG.get(state, {}):
        return False
    if current_file_is_ready(state, county):
        return False
    if not searches_allowed and (state, county) not in _counties_download_failed:
        return False
    return True


def note_offline_selection():
    """Show the offline sentence when the dropdown lands on that county."""
    try:
        widget = output
        state = state_var.get()
        county = county_var.get()
    except (NameError, tk.TclError):
        return
    if not selection_needs_offline_notice(state, county):
        return
    message = offline_county_message(county)
    try:
        current = widget.get("1.0", "end-1c")
    except tk.TclError:
        return
    if message.strip() in current:
        return
    append_output(message)


def _county_sentence_name(county):
    if county.endswith(" County"):
        return county[: -len(" County")]
    return county


def stale_notice_line(state, county):
    """Top-of-results line when this launch has not replaced the county file."""
    if not county or county == "Statewide":
        return None
    if county not in CONFIG.get(state, {}):
        return None
    if not current_file_is_ready(state, county):
        return None
    if _current_file_is_from_this_session(state, county):
        return None
    path = county_file_path(current_data_dir(), state, county)
    header = peek_county_header(path) if path.is_file() else None
    if not header:
        return None
    name = _county_sentence_name(county)
    return f"Data for {name} county was last updated {format_updated_for_user(header[0])}."


def countrywide_summary_lines(
    n_missing, n_unavail, n_zero, total, hit_states, county_hits, live=False,
):
    """Compact countrywide notices, then the results-by-state list.

    county_hits is [(state, county, count), ...] in CONFIG order.
    """
    if live:
        missing_line = (
            f"{n_missing} implemented {_count_noun(n_missing, 'county', 'counties')} "
            "could not be reached."
        )
    else:
        missing_line = (
            f"{n_missing} implemented {_count_noun(n_missing, 'county', 'counties')} "
            f"{_count_noun(n_missing, 'is', 'are')} not downloaded to file."
        )
    lines = [
        missing_line,
        (
            f"{n_unavail} {_count_noun(n_unavail, 'county', 'counties')} "
            f"{_count_noun(n_unavail, 'is', 'are')} not searchable."
        ),
        (
            f"{n_zero} implemented {_count_noun(n_zero, 'county', 'counties')} "
            f"did not return any results."
        ),
        "",
    ]
    if total:
        lines.append(
            f"{total} {_count_noun(total, 'result')} found in "
            f"{hit_states} {_count_noun(hit_states, 'state')} and "
            f"{len(county_hits)} {_count_noun(len(county_hits), 'county', 'counties')}:"
        )
        for state, county, count in county_hits:
            name = _county_sentence_name(county)
            lines.append(
                f"{state}: {count} {_count_noun(count, 'result')} found in {name} county."
            )
    else:
        lines.append("No matching properties found.")
    return lines


def fetch_all_results(name_input, address_input, cfg=None):
    if cfg is None:
        cfg = get_cfg()
    fetch_paginated.last_error = None
    if cfg.get("is_two_step"):
        return _fetch_deschutes(name_input, address_input, cfg)
    where = build_where_clause(name_input, address_input, cfg)
    oid = cfg.get("object_id_field", "OBJECTID")
    features = fetch_paginated(cfg["base_url"], where, cfg.get("max_record_count", 2000), oid)
    return features, {}


def _empty_search_message():
    """Prefer a network/SSL error message over a misleading 'no results'."""
    err = getattr(fetch_paginated, "last_error", None)
    if err:
        return (
            f"Network error (no data received):\n{err}\n\n"
            "If this is a freshly copied .app, rebuild with certifi included:\n"
            "  pip install certifi\n"
            "  pyinstaller --noconfirm --windowed --name DataGrabber "
            "--clean --collect-data certifi DataGrabber.py\n"
        )
    return "No matching properties found.\n"


def _attach_deschutes_owner(feature, taxlot, taxlot_map):
    attrs = feature.setdefault("attributes", {})
    owner = taxlot_map.get(taxlot, "Unknown Owner")
    if "," in owner and ", " not in owner:
        owner = owner.replace(",", ", ")
    attrs["name"] = owner
    attrs["state"] = "OR"
    return feature


def _resolve_deschutes_features(taxlots, taxlot_map, cfg, limit=None, should_abort=None):
    """Turn Deschutes taxlot ids into detail features, in chunks."""
    if limit == 0:
        return []
    wanted = list(taxlots[:limit] if limit is not None else taxlots)
    if not wanted:
        return []
    features = []
    page = cfg.get("max_record_count", 2000)
    chunk_size = 50
    for start in range(0, len(wanted), chunk_size):
        if should_abort and should_abort():
            break
        chunk = wanted[start:start + chunk_size]
        safe = [str(item).replace("'", "''") for item in chunk]
        where = " OR ".join(f"taxlot = '{item}'" for item in safe)
        fetch_paginated.last_error = None
        batch = fetch_paginated(cfg["base_url_details"], where, page, "objectid")
        by_taxlot = {}
        for feature in batch:
            tl = (feature.get("attributes") or {}).get("taxlot")
            if tl is None:
                continue
            by_taxlot[str(tl).strip()] = feature
        for taxlot in chunk:
            feature = by_taxlot.get(str(taxlot).strip())
            if feature is None:
                continue
            features.append(_attach_deschutes_owner(feature, taxlot, taxlot_map))
            if limit is not None and len(features) >= limit:
                return features
        time.sleep(0.05)
    return features


def resolve_deschutes_full(name_input, address_input, cfg):
    """Fully resolve matching Deschutes taxlots into feature dicts."""
    taxlots, taxlot_map = _fetch_deschutes(name_input, address_input, cfg)
    return _resolve_deschutes_features(taxlots, taxlot_map, cfg)


def _live_county_match(name_input, address_input, cfg, limit=None, should_abort=None):
    """Query one county's ArcGIS layer. Returns (nmatch, features, failed)."""
    fetch_paginated.last_error = None
    if should_abort and should_abort():
        return 0, [], False
    if cfg.get("is_two_step"):
        taxlots, taxlot_map = _fetch_deschutes(name_input, address_input, cfg)
        err = getattr(fetch_paginated, "last_error", None)
        if err and not taxlots:
            return 0, [], True
        nmatch = len(taxlots)
        if not nmatch or limit == 0:
            return nmatch, [], False
        _eta_emit("_eta_add_records", nmatch, limit, 50)
        features = _resolve_deschutes_features(
            taxlots, taxlot_map, cfg, limit=limit, should_abort=should_abort,
        )
        return nmatch, features, False

    where = build_where_clause(name_input, address_input, cfg)
    base = cfg["base_url"]
    oid = cfg.get("object_id_field", "OBJECTID")
    page = cfg.get("max_record_count", 2000)
    # Nothing left to show. The count is the whole answer. There is no row scan.
    if limit == 0:
        t_count = time.perf_counter()
        nmatch = _layer_count(base, where)
        _eta_emit("_eta_live_counted", time.perf_counter() - t_count, nmatch)
        if nmatch is not None:
            return nmatch, [], False
        features = fetch_paginated(base, where, page, oid)
        err = getattr(fetch_paginated, "last_error", None)
        if err and not features:
            return 0, [], True
        return len(features), [], False

    # The count and the rows use the same WHERE. Waiting for the count and
    # then asking for the rows made a new search scan the county twice.
    # They run together. The count must not touch the countdown: the opening
    # allowance stays up until the first page arrives, and a counted total
    # would queue those pages a second time. The rows are the total unless
    # the display cap cut them off.
    import threading
    count_box = {}

    def _count_matches():
        try:
            count_box["n"] = _layer_count(base, where)
        except Exception:
            count_box["n"] = None

    counter = threading.Thread(target=_count_matches, daemon=True)
    counter.start()
    features = fetch_paginated(base, where, page, oid, max_features=limit)
    err = getattr(fetch_paginated, "last_error", None)
    truncated = bool(getattr(fetch_paginated, "hit_cap", False))
    if err and not features:
        return 0, [], True
    if cfg.get("supports_expanded") and features:
        features = enrich_expanded_addresses(features, cfg)
    if truncated:
        counter.join()
        nmatch = count_box.get("n")
        if not isinstance(nmatch, int) or nmatch < len(features):
            nmatch = len(features)
    else:
        nmatch = len(features)
    if limit is not None:
        features = features[:limit]
    return nmatch, features, False


def _query_county_for_search(
    state, county, name_input, address_input, cfg, room, live, should_abort=None,
):
    """File or live match for one county. blocked means skip this county."""
    _eta_emit("_eta_county_begin", state, county, room, cfg)
    try:
        if disableDownload and not live:
            return 0, [], True
        if live:
            try:
                return _live_county_match(
                    name_input, address_input, cfg, limit=room, should_abort=should_abort,
                )
            except Exception:
                return 0, [], True
        if not current_file_is_ready(state, county):
            return 0, [], True
        path = county_file_path(current_data_dir(), state, county)
        nmatch, features = query_county_match(
            path, name_input, address_input, cfg, limit=room,
        )
        return nmatch, features, False
    finally:
        _eta_emit("_eta_county_end")


