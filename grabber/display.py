"""Turn one parcel into the text shown in the results."""

def _state_abbrev(val):
    if val is None:
        return None
    text = str(val).strip().upper()
    if not text:
        return None
    if len(text) == 2 and text.isalpha():
        return text
    text = text.replace(" STATE", "").strip()
    return _US_STATES.get(text)


def _norm_field_name(name):
    return (name or "").upper().replace(" ", "").replace("_", "")


def _field_kind(name):
    """situs, mail, or generic — from the field name, not the value."""
    u = _norm_field_name(name)
    if "MAIL" in u:
        return "mail"
    if "OWNER" in u and any(tok in u for tok in ("CITY", "ST", "ZIP", "ADDR", "PRV")):
        return "mail"
    if u.startswith(("MCITY", "MSTATE", "MZIP", "MADDRESS", "MADDR")):
        return "mail"
    if "SITUS" in u or "SITE" in u or u.startswith("EXPANDED"):
        return "situs"
    return "generic"


def _looks_city_name(name):
    u = _norm_field_name(name)
    if any(tok in u for tok in ("ZIP", "STATE", "STREET", "NUMBER")):
        return False
    if u.endswith("CITY") or u.endswith("CTY") or "COMMUNITY" in u:
        return True
    return "CITY" in u


def _looks_zip_name(name):
    return "ZIP" in _norm_field_name(name)


def _clean_field(val):
    if val is None:
        return None
    text = str(val).strip()
    if not text or text.upper() in {"NONE", "UN-ASSIGNED"}:
        return None
    return text


def _clean_zip(val):
    text = _clean_field(val)
    if not text:
        return None
    digits = re.sub(r"[^\d]", "", text.split("-")[0])
    if not digits or int(digits) == 0:
        return None
    return text


def _city_in_street(city, street):
    if not city or not street:
        return False
    return re.search(rf"\b{re.escape(str(city).strip())}\b", str(street), re.I) is not None


def _split_csz(val):
    """Pull city / ST / zip out of a combined CSZ string."""
    text = _clean_field(val)
    if not text:
        return None, None, None
    match = re.match(
        r"^(?P<city>[A-Za-z][A-Za-z .'-]*?)\s*,\s*(?P<st>[A-Za-z]{2})"
        r"\s*,?\s*(?P<zip>\d{5}(?:-\d{4})?)?\s*$",
        text,
    )
    if match and match.group("st").upper() in _US_ABBREVS:
        return (
            match.group("city").strip(" ,"),
            match.group("st").upper(),
            match.group("zip"),
        )
    return text, None, None


def _parse_situs_blob(text):
    """City/state/zip already sitting on the situs street line."""
    raw = _clean_field(text)
    if not raw:
        return None
    match = re.match(
        r"^(?P<street>.+?)\s+(?P<city>[A-Za-z][A-Za-z .'-]*?)\s+"
        r"(?P<st>[A-Za-z]{2})\s+(?P<zip>\d{5}(?:-\d{4})?)\s*$",
        raw,
    )
    if match and match.group("st").upper() in _US_ABBREVS:
        return {
            "street": match.group("street").strip(" ,"),
            "city": match.group("city").strip(" ,"),
            "state": match.group("st").upper(),
            "zip": match.group("zip"),
        }
    match = re.match(
        r"^(?P<street>.+),\s*(?P<city>[A-Za-z][A-Za-z .'-]+)\s*$",
        raw,
    )
    if match:
        city = match.group("city").strip(" ,")
        if len(city) >= 3:
            return {
                "street": match.group("street").strip(" ,"),
                "city": city,
                "state": None,
                "zip": None,
            }
    return None


def resolve_display_location(attr, cfg, display_addr, addr_val, is_mailing, home_state):
    """City/state/zip that belong with the displayed street.

    Situs streets are never paired with a mailing city (Jackson SITEADD +
    CITY Tucson AZ). When the situs city is unknown, the city is Unincorporated.
    """
    home_ab = _state_abbrev(home_state) or _clean_field(home_state)
    if home_ab:
        home_ab = home_ab.upper() if len(str(home_ab)) == 2 else (
            _state_abbrev(home_ab) or home_ab
        )

    def take(field):
        return _clean_field(attr.get(field)) if field else None

    def take_zip(field):
        return _clean_zip(attr.get(field)) if field else None

    if is_mailing:
        city = take("EXPANDED_CITY")
        used_city = "EXPANDED_CITY" if city else None
        if not city and cfg.get("fallback_city_field"):
            city = take(cfg["fallback_city_field"])
            if city:
                used_city = cfg["fallback_city_field"]
        if not city and cfg.get("city_field"):
            city = take(cfg["city_field"])
            if city:
                used_city = cfg["city_field"]
        if city:
            csz_city, _csz_st, csz_zip = _split_csz(city)
            if csz_city:
                city = csz_city
        else:
            csz_zip = None
        zip_val = take("EXPANDED_ZIP")
        used_zip = "EXPANDED_ZIP" if zip_val else None
        if not zip_val and csz_zip:
            zip_val = csz_zip
            used_zip = used_city
        if not zip_val and cfg.get("fallback_zip_field"):
            zip_val = take_zip(cfg["fallback_zip_field"])
            if zip_val:
                used_zip = cfg["fallback_zip_field"]
        if not zip_val and cfg.get("zip_field"):
            zip_val = take_zip(cfg["zip_field"])
            if zip_val:
                used_zip = cfg["zip_field"]
        state_val = take("EXPANDED_STATE")
        showed_db_state = bool(state_val)
        if not state_val and cfg.get("state_field"):
            state_val = take(cfg["state_field"])
            showed_db_state = bool(state_val)
        if not state_val and cfg.get("fallback_state_field"):
            state_val = take(cfg["fallback_state_field"])
            showed_db_state = bool(state_val)
        if not state_val:
            state_val = home_ab
            showed_db_state = False
        return city, state_val, zip_val, used_city, used_zip, showed_db_state, False

    city = take("EXPANDED_CITY")
    used_city = "EXPANDED_CITY" if city else None
    zip_val = take("EXPANDED_ZIP")
    used_zip = "EXPANDED_ZIP" if zip_val else None

    if not city:
        for key, val in attr.items():
            if _field_kind(key) != "situs" or not _looks_city_name(key):
                continue
            cand = _clean_field(val)
            if not cand:
                continue
            csz_city, _csz_st, csz_zip = _split_csz(cand)
            city = csz_city or cand
            used_city = key
            if csz_zip and not zip_val:
                zip_val = csz_zip
                used_zip = key
            break

    if not city:
        city_field = cfg.get("city_field")
        kind = _field_kind(city_field) if city_field else None
        cand = take(city_field)
        if cand and kind == "situs":
            csz_city, _csz_st, csz_zip = _split_csz(cand)
            city = csz_city or cand
            used_city = city_field
            if csz_zip and not zip_val:
                zip_val = csz_zip
                used_zip = city_field
        elif cand and kind == "generic":
            st_field = cfg.get("state_field")
            st_val = _state_abbrev(take(st_field)) if st_field else None
            if st_field and _field_kind(st_field) == "mail":
                st_val = None
            out_of_state = bool(st_val and home_ab and st_val != home_ab)
            if not out_of_state and _city_in_street(cand, addr_val):
                city = cand
                used_city = city_field
                zip_field = cfg.get("zip_field")
                if not zip_val and zip_field and _field_kind(zip_field) != "mail":
                    zip_val = take_zip(zip_field)
                    if zip_val:
                        used_zip = zip_field

    if not city:
        parsed = _parse_situs_blob(addr_val)
        if parsed and parsed.get("city"):
            p_st = parsed.get("state")
            if not p_st or not home_ab or p_st == home_ab:
                city = parsed["city"]
                used_city = None
                if parsed.get("zip") and not zip_val:
                    zip_val = parsed["zip"]

    if not zip_val:
        zip_field = cfg.get("zip_field")
        if zip_field and _field_kind(zip_field) == "situs":
            zip_val = take_zip(zip_field)
            if zip_val:
                used_zip = zip_field
        if not zip_val:
            for key, val in attr.items():
                if _field_kind(key) != "situs" or not _looks_zip_name(key):
                    continue
                zval = _clean_zip(val)
                if zval:
                    zip_val = zval
                    used_zip = key
                    break

    unincorporated = not bool(city)
    if unincorporated:
        city = UNINCORPORATED_CITY
        used_city = None
        zip_val = None
        used_zip = None
    return city, home_ab, zip_val, used_city, used_zip, False, unincorporated


def _maps_location_query(street, city_val, state_val, zip_val, unincorporated, county_name):
    loc_parts = []
    if street:
        loc_parts.append(street)
    if unincorporated:
        if county_name:
            loc_parts.append(county_name)
    elif city_val:
        loc_parts.append(city_val)
    if state_val and zip_val and not unincorporated:
        loc_parts.append(f"{state_val} {zip_val}")
    elif state_val:
        loc_parts.append(state_val)
    elif zip_val and not unincorporated:
        loc_parts.append(str(zip_val))
    return ", ".join(loc_parts)


def display_result(feature, index, cfg, county_label=None, hold_state=False, result_state=None):
    if not hold_state:
        output.config(state=tk.NORMAL)
    try:
        attr = feature.get("attributes", {})
        output.insert(tk.END, f"─── Result {index} ───\n")
        if result_state:
            output.insert(tk.END, f"State: {result_state}\n")
        if county_label:
            output.insert(tk.END, f"County: {county_label}\n")

        owner_fields = cfg.get("owner_field")
        if isinstance(owner_fields, list):
            owners = [attr.get(f) for f in owner_fields if attr.get(f)]
            if owners:
                output.insert(tk.END, f"Owner: {' / '.join(owners)}\n")
        else:
            val = attr.get(owner_fields)
            if val:
                output.insert(tk.END, f"Owner: {val}\n")

        home_source = result_state if result_state else state_var.get()

        display_addr = cfg.get("display_address_field") or cfg.get("address_field")
        addr_val = _clean_field(attr.get(display_addr))
        used_fallback_address = False
        if not addr_val and attr.get("EXPANDED_ADDRESS"):
            display_addr = "SITEADD"
            addr_val = _clean_field(attr.get("EXPANDED_ADDRESS"))
        if not addr_val:
            fallback, fb_field = _pick_street_value(
                (field, _clean_field(attr.get(field)))
                for field in _fallback_address_fields(cfg)
            )
            if fallback:
                addr_val = fallback
                display_addr = fb_field
                used_fallback_address = True

        is_mailing_address = used_fallback_address or ("MAIL" in (display_addr or "").upper())

        if addr_val:
            output.insert(tk.END, f"{display_addr}: {addr_val}\n")

        (
            city_val, state_val, zip_val, used_city_field, used_zip_field,
            showed_db_state, city_unincorporated,
        ) = resolve_display_location(
            attr, cfg, display_addr, addr_val, is_mailing_address, home_source,
        )

        if city_val:
            output.insert(tk.END, f"City: {city_val}\n")
        if state_val:
            output.insert(tk.END, f"State: {state_val}\n")
        if zip_val:
            output.insert(tk.END, f"Zip: {zip_val}\n")

        if addr_val:
            # Build a structured "street, city, ST zip" query for reliable geocoding.
            # Some counties (e.g. Gilliam) store the full address in one field with no
            # commas ("51748 RAMSAY CANYON RD CONDON OR 97823").  Google often fails
            # on that blob and only matches the road name.  Strip trailing city /
            # state / zip out of the street portion, then reassemble with commas.
            street = addr_val.strip()
            if city_val:
                idx = street.upper().rfind(city_val.upper())
                if idx > 0:
                    street = street[:idx].strip(" ,")
            if state_val:
                street = re.sub(
                    rf"\b{re.escape(state_val)}\b\s*$", "", street, flags=re.IGNORECASE
                ).strip(" ,")
            if zip_val:
                street = re.sub(
                    rf"\b{re.escape(str(zip_val))}\b\s*$", "", street, flags=re.IGNORECASE
                ).strip(" ,")
            # Collapse leftover double spaces
            street = re.sub(r"\s{2,}", " ", street).strip(" ,")

            map_county = county_label
            if not map_county:
                cname = current_search_county
                if cname and cname not in ("Statewide", COUNTRYWIDE):
                    map_county = cname
            loc_query = _maps_location_query(
                street, city_val, state_val, zip_val, city_unincorporated, map_county,
            ) or addr_val

            # Address is stored on the tag. The URL is built at click time from
            # the Map Link Type dropdown so changing it does not need a re-search.
            _insert_clickable_text("🔗 Open in Maps", ("maps", loc_query), f"maps_{index}")

            zillow_slug = loc_query.replace(",", "").replace("  ", " ").strip().replace(" ", "-")
            zillow = f"https://www.zillow.com/homes/{zillow_slug}_rb/"
            _insert_clickable_text("🔗 Open in Zillow", zillow, f"zillow_{index}")

        if not _clean_view_on():
            if attr.get("taxlot"):
                output.insert(tk.END, f"taxlot: {attr['taxlot']}\n")

            if not addr_val:
                if attr.get("subdivision"):
                    output.insert(tk.END, f"subdivision: {attr['subdivision']}\n")
                if attr.get("lot"):
                    output.insert(tk.END, f"lot: {attr['lot']}\n")

            skip = set()
            of = cfg.get("owner_field")
            skip.update(of if isinstance(of, list) else [of])
            skip.update([
                display_addr,
                cfg.get("display_csz_field"),
                "EXPANDED_ADDRESS", "EXPANDED_CITY", "EXPANDED_STATE", "EXPANDED_ZIP",
                "taxlot", "subdivision", "lot",
            ])
            # Only hide the specific fields whose values were shown at the top
            if used_city_field:
                skip.add(used_city_field)
            if used_zip_field:
                skip.add(used_zip_field)
            if showed_db_state and cfg.get("state_field"):
                skip.add(cfg["state_field"])
            if not is_mailing_address:
                for fld in (cfg.get("city_field"), cfg.get("zip_field"), cfg.get("state_field")):
                    if fld and fld not in (used_city_field, used_zip_field):
                        skip.add(fld)
            # Remove None that can sneak in from missing optional keys
            skip.discard(None)

            for key, value in attr.items():
                if key in skip or value is None or not str(value).strip():
                    continue
                if isinstance(value, (int, float)) and key not in ("OBJECTID", "ACCOUNT", "TAXLOT", "ZIPCODE", "ZIP"):
                    value = f"{value:,}"
                output.insert(tk.END, f"{key}: {value}\n")

        output.insert(tk.END, "-" * 60 + "\n\n")
    finally:
        if not hold_state:
            output.config(state=tk.NORMAL)


