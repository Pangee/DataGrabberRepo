"""Owner and address queries, including non-standard counties."""
# ───────────────────────────── Helpers ─────────────────────────────
def _count_noun(n, singular, plural=None):
    if plural is None:
        plural = singular + "s"
    return singular if n == 1 else plural


def get_cfg():
    state = state_var.get()
    county = county_var.get()
    if state == COUNTRYWIDE or county == "Statewide" or not county:
        return None
    if county not in configured_counties(state):
        return None
    return CONFIG[state][county]


def get_current_county():
    return county_var.get()


def update_county_dropdown(*_):
    global _shown_state, _shown_county
    selected = state_var.get()
    # Opening the state list and clicking off writes the same state again.
    # That must not clear a search or zero its result total.
    if selected == _shown_state:
        return
    _shown_state = selected
    if selected == COUNTRYWIDE:
        county_dropdown.close()
        county_dropdown.set_values([])
        _shown_county = None
        if county_var.get() == "":
            on_county_change()
        else:
            county_var.set("")
        return
    counties = configured_counties(selected) + ["Statewide"]
    county_dropdown.set_values(counties)
    first = counties[0]
    # The new state's first county can share a name with the old selection.
    _shown_county = None
    if county_var.get() == first:
        on_county_change()
    else:
        county_var.set(first)


def on_county_change(*_):
    global _search_id, _shown_county
    county = county_var.get()
    if county == _shown_county:
        return
    _shown_county = county
    # Cancel any in-flight search so its results cannot appear after a switch
    _search_id += 1
    stop_loading()
    reset_to_search_mode()
    clear_output()
    clear_entry_selections()
    root.after(20, position_loading)
    note_offline_selection()


def _combine_where(*parts):
    """AND ArcGIS WHERE pieces. Empty and 1=1 pieces are skipped."""
    clauses = []
    for part in parts:
        if part is None:
            continue
        text = str(part).strip()
        if not text or text == "1=1":
            continue
        if len(text) >= 2 and text[0] == "(" and text[-1] == ")":
            clauses.append(text)
        else:
            clauses.append(f"({text})")
    return " AND ".join(clauses) if clauses else "1=1"


def build_where_clause(name_input, address_input, cfg):
    """Build ArcGIS WHERE. Uses UPPER() for case-insensitive matching."""
    conditions = []
    name = " ".join(name_input.strip().upper().split()) if name_input else ""
    address = " ".join(address_input.strip().upper().split()) if address_input else ""

    if name:
        owner_fields = cfg.get("owner_field", "NAME")
        if not isinstance(owner_fields, list):
            owner_fields = [owner_fields]
        for word in _name_words(name_input):
            safe = word.replace("'", "''")
            conditions.append(
                "(" + " OR ".join(f"UPPER({f}) LIKE '%{safe}%'" for f in owner_fields) + ")"
            )

    if address and not cfg.get("is_two_step"):
        addr_field = cfg["address_field"]
        parts = address.split()
        if parts and parts[0].isdigit():
            hn = parts[0].replace("'", "''")
            conditions.append(f"UPPER({addr_field}) LIKE '{hn} %'")
            for part in parts[1:]:
                part = part.replace("'", "''")
                if part:
                    conditions.append(f"UPPER({addr_field}) LIKE '%{part}%'")
        else:
            for part in parts:
                part = part.replace("'", "''")
                if part:
                    conditions.append(f"UPPER({addr_field}) LIKE '%{part}%'")

    core = " AND ".join(conditions) if conditions else "1=1"
    return _combine_where((cfg or {}).get("where_filter"), core)


# ── Special handlers (only touch these when adding non-standard counties) ──

def build_deschutes_address_where(address_input):
    """Deschutes-specific address WHERE (uses house_number / street_name / street_type)."""
    if not address_input or not address_input.strip():
        return "1=1"
    addr = " ".join(address_input.strip().upper().split())
    parts = addr.split()
    conditions = []
    house_num = None
    remaining = parts[:]
    if parts and parts[0].isdigit():
        house_num = parts[0]
        remaining = parts[1:]

    common_types = {"ST", "AVE", "RD", "DR", "LN", "CT", "WAY", "BLVD", "PL", "TER", "CIR", "LOOP", "PKWY", "HWY"}
    street_type = remaining[-1] if remaining and remaining[-1] in common_types else None
    street_name_parts = remaining[:-1] if street_type else remaining
    street_name = " ".join(street_name_parts) if street_name_parts else None

    if house_num:
        conditions.append(f"house_number = '{house_num.replace(chr(39), chr(39)*2)}'")
    if street_name:
        conditions.append(f"street_name LIKE '%{street_name.replace(chr(39), chr(39)*2)}%'")
    if street_type:
        conditions.append(f"street_type = '{street_type}'")
    if not conditions:
        conditions.append(f"address LIKE '%{addr.replace(chr(39), chr(39)*2)}%'")
    return " AND ".join(conditions)


def _parse_arcgis_json(raw_bytes):
    """Parse ArcGIS JSON. strict=False tolerates control characters that some
    county servers (e.g. San Diego) embed in text fields — otherwise json.loads
    raises and the search appears to return zero results."""
    text = raw_bytes.decode("utf-8", errors="replace")
    return json.loads(text, strict=False)


def _unseen_features(batch, object_id_field, seen):
    """Keep the first copy of each object id. A later page can contain a listing
    that already arrived, after the county layer shifts under an offset query."""
    fresh = []
    for feature in batch or []:
        number = _feature_object_id(feature, object_id_field)
        if number is not None:
            if number in seen:
                continue
            seen.add(number)
        fresh.append(feature)
    return fresh


def fetch_paginated(
    base_url, where, page_size=2000, object_id_field="OBJECTID", out_fields="*",
    max_features=None,
):
    features = []
    seen = set()
    offset = 0
    # The caller reads this after the return. It is true only when max_features
    # cut the result short, so a parallel count can supply the real total.
    fetch_paginated.hit_cap = False
    while True:
        params = {
            "where": where,
            "outFields": out_fields,
            "returnGeometry": "false",
            "f": "pjson",
            "resultOffset": offset,
            "resultRecordCount": page_size,
            "orderByFields": f"{object_id_field} ASC",
        }
        # quote (not quote_plus) so spaces are %20 — some ArcGIS hosts reject "+"
        query = urlencode(params, quote_via=quote)
        full_url = f"{base_url}?{query}"
        req = urllib.request.Request(full_url, headers={"User-Agent": "Mozilla/5.0"})
        t0 = time.perf_counter()
        try:
            with _urlopen(req, timeout=60) as response:
                raw = response.read()
            data = _parse_arcgis_json(raw)
        except Exception as e:
            # Remember last failure so the UI can show a real error instead of
            # a silent "No matching properties found." (common when SSL certs
            # are missing inside a frozen .app).
            fetch_paginated.last_error = str(e)
            _eta_emit("_eta_live_page", time.perf_counter() - t0, 0, 0, False, True)
            break
        if data.get("error"):
            err = data["error"]
            fetch_paginated.last_error = (
                err.get("message") if isinstance(err, dict) else str(err)
            )
            _eta_emit("_eta_live_page", time.perf_counter() - t0, len(raw), 0, False, True)
            break
        batch = data.get("features", [])
        fresh = _unseen_features(batch, object_id_field, seen)
        features.extend(fresh)
        hit_cap = max_features is not None and len(features) >= max_features
        if hit_cap:
            features = features[:max_features]
            fetch_paginated.hit_cap = True
            _eta_emit(
                "_eta_live_page",
                time.perf_counter() - t0,
                len(raw),
                len(fresh),
                False,
                False,
            )
            break
        _polite_pause()
        # The page repeated listings we already have. Walking the next
        # offset would keep asking for records that only moved.
        more = bool(data.get("exceededTransferLimit", False)) and not (batch and not fresh)
        _eta_emit(
            "_eta_live_page",
            time.perf_counter() - t0,
            len(raw),
            len(fresh),
            more,
            False,
        )
        if not more:
            break
        offset += page_size
    return features

fetch_paginated.last_error = None
fetch_paginated.hit_cap = False


def _fetch_deschutes(name_input, address_input, cfg):
    """Two-step fetcher used when is_two_step=True (Deschutes field names)."""
    taxlot_to_owner = {}
    owner_taxlots = set()
    address_taxlots = set()
    name_input = (name_input or "").strip()
    address_input = (address_input or "").strip()
    page = cfg.get("max_record_count", 2000)

    if name_input:
        where = build_where_clause(name_input, "", cfg)
        owners = fetch_paginated(cfg["base_url_owners"], where, page, "objectid")
        for o in owners:
            attrs = o.get("attributes", {})
            tl = attrs.get("map_taxlot")
            nm = attrs.get("name")
            if tl and nm:
                if "," in nm and ", " not in nm:
                    nm = nm.replace(",", ", ")
                taxlot_to_owner[tl] = nm
                owner_taxlots.add(tl)

    if address_input:
        where = build_deschutes_address_where(address_input)
        feats = fetch_paginated(cfg["base_url_details"], where, page, "objectid", "taxlot")
        for f in feats:
            tl = f.get("attributes", {}).get("taxlot")
            if tl:
                address_taxlots.add(str(tl).strip())

    if name_input and address_input:
        final = list(owner_taxlots & address_taxlots)
    elif name_input:
        final = list(owner_taxlots)
    elif address_input:
        final = list(address_taxlots)
        # fill owners for address-only hits
        _eta_emit("_eta_add_requests", (len(final) + 399) // 400, 1)
        for i in range(0, len(final), 400):
            chunk = final[i:i + 400]
            safe = [str(t).replace("'", "''") for t in chunk]
            where = f"map_taxlot IN ({','.join(repr(t) for t in safe)})"
            try:
                owners = fetch_paginated(cfg["base_url_owners"], where, len(chunk) + 10, "objectid", "map_taxlot,name")
                for o in owners:
                    attrs = o.get("attributes", {})
                    tl, nm = attrs.get("map_taxlot"), attrs.get("name")
                    if tl and nm:
                        if "," in nm and ", " not in nm:
                            nm = nm.replace(",", ", ")
                        taxlot_to_owner[tl] = nm
            except Exception as e:
                root.after(0, lambda err=e: append_output(f"Warning: owner lookup failed for some taxlots: {err}\n"))
    else:
        final = []

    return (final, taxlot_to_owner) if final else ([], {})


def enrich_expanded_addresses(features, cfg):
    """For supports_expanded counties (e.g. Jackson): when the primary situs
    address is empty, look up the Address Points layer by taxlot and fill
    EXPANDED_* fields.  Display prefers those over any mailing-address fallback.
    Field names are Jackson-specific; adapt if adding another expanded county.
    """
    if not features or not cfg or not cfg.get("supports_expanded"):
        return features
    points_url = cfg.get("address_points_url")
    if not points_url:
        return features

    addr_field = cfg.get("address_field")
    # Collect taxlots that need an address fill-in
    need_maplots = []
    seen = set()
    for f in features:
        attrs = f.get("attributes", {})
        raw = attrs.get(addr_field)
        if raw is not None and str(raw).strip():
            continue
        maplot = attrs.get("MAPLOT")
        if maplot is None:
            continue
        key = str(maplot).strip()
        if not key or key in seen:
            continue
        seen.add(key)
        need_maplots.append(key)

    if not need_maplots:
        return features

    address_map = {}
    chunk_size = 50
    _eta_emit("_eta_add_requests", (len(need_maplots) + chunk_size - 1) // chunk_size, chunk_size)
    for i in range(0, len(need_maplots), chunk_size):
        chunk = need_maplots[i:i + chunk_size]
        where = " OR ".join(
            f"Taxlot = '{m.replace(chr(39), chr(39) + chr(39))}'" for m in chunk
        )
        try:
            pts = fetch_paginated(points_url, where, object_id_field="OBJECTID")
        except Exception:
            pts = []
        for p in pts:
            a = p.get("attributes", {})
            taxlot = a.get("Taxlot")
            if taxlot is None:
                continue
            key = str(taxlot).strip()
            if not key:
                continue
            address_map[key] = {
                "address": a.get("St_FullAd"),
                "city": a.get("Post_Comm"),
                "state": a.get("State"),
                "zip": a.get("Post_Code"),
            }

    for f in features:
        attrs = f.get("attributes", {})
        maplot = attrs.get("MAPLOT")
        if maplot is None:
            continue
        key = str(maplot).strip()
        addr = address_map.get(key)
        if not addr:
            continue
        attrs["EXPANDED_ADDRESS"] = addr["address"]
        attrs["EXPANDED_CITY"] = addr["city"]
        attrs["EXPANDED_STATE"] = addr["state"]
        attrs["EXPANDED_ZIP"] = addr["zip"]

    return features


