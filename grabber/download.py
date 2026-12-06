"""Download one county layer into a sqlite file."""

class CountyDownloadError(Exception):
    pass


class CountyQueryError(CountyDownloadError):
    """The server answered, but the query itself was rejected."""


def _read_query(req, timeout):
    try:
        with _urlopen(req, timeout=timeout) as response:
            payload = _parse_arcgis_json(response.read())
    except Exception as exc:
        raise CountyDownloadError(str(exc)) from exc
    if isinstance(payload, dict) and payload.get("error"):
        err = payload["error"]
        message = err.get("message") if isinstance(err, dict) else str(err)
        raise CountyQueryError(message or "The county database returned an error")
    return payload


def _query_json(base_url, params, timeout=60):
    """POST a layer query. Esri documents returnIdsOnly as the way to list every
    object id, then objectIds to fetch those records in maxRecordCount-sized groups.
    POST keeps a large id list from overflowing the URL. GET is the fallback for
    servers that reject POST, which is how the old search called these layers.
    Statewide layers (Florida FDOR) sometimes time out once, then succeed."""
    body = urlencode(params, quote_via=quote).encode("utf-8")
    post = urllib.request.Request(base_url, data=body, headers={"User-Agent": "Mozilla/5.0"})
    last_error = None
    for attempt in range(2):
        try:
            try:
                return _read_query(post, timeout)
            except CountyQueryError:
                raise
            except CountyDownloadError:
                query = urlencode(params, quote_via=quote)
                get = urllib.request.Request(
                    f"{base_url}?{query}", headers={"User-Agent": "Mozilla/5.0"}
                )
                return _read_query(get, timeout)
        except CountyQueryError:
            raise
        except CountyDownloadError as exc:
            last_error = exc
            if attempt == 0:
                time.sleep(0.75)
                continue
            raise
        finally:
            _polite_pause()
    raise last_error


_omit_result_record_count = set()


def _paged_query_json(base_url, params, page_size, timeout=60):
    """Same as _query_json, with resultRecordCount unless the layer rejects it.

    El Dorado TRAKIT answers "Pagination is not supported" when that parameter
    is present. After one such error, later pages for that URL omit it and
    walk by object id instead.
    """
    payload = dict(params)
    if base_url not in _omit_result_record_count:
        payload["resultRecordCount"] = page_size
    try:
        return _query_json(base_url, payload, timeout)
    except CountyQueryError as exc:
        if (
            base_url not in _omit_result_record_count
            and "pagination is not supported" in str(exc).lower()
        ):
            _omit_result_record_count.add(base_url)
            payload.pop("resultRecordCount", None)
            return _query_json(base_url, payload, timeout)
        raise


def _as_int_id(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if text.isdigit():
            return int(text)
    return None


def _dedupe_ids(raw_ids):
    collected = []
    seen = set()
    for item in raw_ids:
        number = _as_int_id(item)
        if number is None:
            raise CountyDownloadError("The county database returned a non-numeric object id")
        if number in seen:
            continue
        seen.add(number)
        collected.append(number)
    return collected


# Servers often advertise maxRecordCount far above what a single objectIds
# query will actually return. Clay and Leon list 100k+ then reject the page.
_MAX_FEATURE_PAGE = 2000


def _feature_object_id(feature, field):
    attrs = feature.get("attributes") or {}
    if field in attrs:
        return _as_int_id(attrs.get(field))
    for key, value in attrs.items():
        if str(key).lower() == str(field).lower():
            return _as_int_id(value)
    return None


def _layer_count(base_url, where="1=1"):
    """Esri's returnCountOnly count. None when this service does not provide one."""
    try:
        payload = _query_json(base_url, {
            "where": where or "1=1",
            "returnCountOnly": "true",
            "f": "pjson",
        })
    except CountyDownloadError:
        return None
    count = payload.get("count") if isinstance(payload, dict) else None
    return count if isinstance(count, int) and count >= 0 else None


def _transfer_limit(payload):
    """True when Esri says this page is incomplete, False when it says this page
    is the end, None when the server left the flag off."""
    if not isinstance(payload, dict) or "exceededTransferLimit" not in payload:
        return None
    flag = payload.get("exceededTransferLimit")
    if flag is True or flag == 1:
        return True
    if flag is False or flag == 0:
        return False
    if isinstance(flag, str):
        lowered = flag.strip().lower()
        if lowered == "true":
            return True
        if lowered == "false":
            return False
    return None


def _page_is_last(payload, received, page_size):
    """A short page ends the walk only when the server is not saying more remain.

    exceededTransferLimit true means keep going, even when this page is shorter
    than requested. An explicit false means this response is the end, even when
    the page is full. A missing flag ends the walk only on a short or empty page.
    """
    limit = _transfer_limit(payload)
    if limit is True:
        return False
    if limit is False:
        return True
    return received < page_size


def _require_forward_ids(numbers, last, what):
    """The next page must be strictly ascending and start after the previous max.

    Taking max() of an unsorted page would skip every id that was left out below
    that max. Fail instead of saving a file with those records missing.
    """
    for index in range(1, len(numbers)):
        if numbers[index] <= numbers[index - 1]:
            raise CountyDownloadError(f"{what} pagination was not in ascending order")
    if last is not None and numbers[0] <= last:
        raise CountyDownloadError(f"{what} pagination did not advance")


def _fields_including_oid(out_fields, object_id_field):
    text = out_fields or "*"
    if text.strip() == "*":
        return text
    names = [part.strip() for part in text.split(",") if part.strip()]
    if any(name.lower() == str(object_id_field).lower() for name in names):
        return text
    return text + "," + str(object_id_field)


def _page_object_ids(base_url, page_size, field, expected=None, where="1=1"):
    """Read every object id in object-id order.

    The next page is `{field} > lastMax`, not resultOffset. A short page therefore
    cannot jump past the ids that follow the ones actually returned.
    """
    collected = []
    seen = set()
    last = None
    while True:
        page_where = _combine_where(where, None if last is None else f"{field} > {last}")
        payload = _paged_query_json(base_url, {
            "where": page_where,
            "returnIdsOnly": "true",
            "returnGeometry": "false",
            "orderByFields": f"{field} ASC",
            "f": "pjson",
        }, page_size)
        raw = payload.get("objectIds") if isinstance(payload, dict) else None
        if not isinstance(raw, list):
            raise CountyDownloadError("The county database did not return an object id list")
        if not raw:
            if _transfer_limit(payload) is True:
                raise CountyDownloadError("The county database paged an empty object id list")
            break
        numbers = []
        for item in raw:
            number = _as_int_id(item)
            if number is None:
                raise CountyDownloadError("The county database returned a non-numeric object id")
            if number in seen:
                raise CountyDownloadError("Object id pagination repeated an id")
            seen.add(number)
            numbers.append(number)
        _require_forward_ids(numbers, last, "Object id")
        collected.extend(numbers)
        if expected is not None and len(collected) > expected:
            raise CountyDownloadError(
                f"Object id pagination returned more than the service count of {expected}"
            )
        last = numbers[-1]
        if _page_is_last(payload, len(numbers), page_size):
            break
    return collected


def _collect_object_ids(base_url, page_size, object_id_field, where="1=1"):
    """Esri documents returnIdsOnly as the complete id list. A capped list is
    discarded and read again in order so the cap cannot drop ids in the middle."""
    layer_where = where or "1=1"
    expected = _layer_count(base_url, layer_where)
    payload = _query_json(base_url, {
        "where": layer_where,
        "returnIdsOnly": "true",
        "returnGeometry": "false",
        "f": "pjson",
    })
    field = object_id_field
    if isinstance(payload, dict) and payload.get("objectIdFieldName"):
        field = payload["objectIdFieldName"]
    raw = payload.get("objectIds") if isinstance(payload, dict) else None
    if not isinstance(raw, list):
        raise CountyDownloadError("The county database did not return an object id list")
    if _transfer_limit(payload) is True:
        ids = _page_object_ids(base_url, page_size, field, expected, layer_where)
    else:
        ids = _dedupe_ids(raw)
        # Joined address/parcel layers repeat the parcel OID. Unique ids then
        # cannot match the service count, so feature pagination must be used
        # with a per-row field instead of this list.
        if len(ids) != len(raw):
            raise CountyDownloadError("Object id list contained duplicates")
    if expected is not None and len(ids) != expected:
        raise CountyDownloadError(
            f"Object id list has {len(ids)} ids but the service count is {expected}"
        )
    return ids, field


def _features_for_ids(base_url, ids, out_fields, object_id_field):
    """Fetch one feature per object id. A short page is requested again in smaller
    pieces instead of being saved with the missing records left out."""
    if not ids:
        return []
    fields = _fields_including_oid(out_fields, object_id_field)
    try:
        payload = _query_json(base_url, {
            "objectIds": ",".join(str(item) for item in ids),
            "outFields": fields,
            "returnGeometry": "false",
            "f": "pjson",
        })
    except CountyQueryError:
        raise
    except CountyDownloadError:
        if len(ids) == 1:
            raise
        mid = len(ids) // 2
        return (
            _features_for_ids(base_url, ids[:mid], out_fields, object_id_field)
            + _features_for_ids(base_url, ids[mid:], out_fields, object_id_field)
        )
    batch = payload.get("features") or []
    found = {}
    unlabeled = []
    for feature in batch:
        number = _feature_object_id(feature, object_id_field)
        if number is None:
            unlabeled.append(feature)
        else:
            found[number] = feature
    # Some layers omit the object id from outFields. A full unlabeled page is
    # accepted only when every requested id has a record.
    if unlabeled and not found and len(unlabeled) == len(ids):
        return unlabeled
    missing = [item for item in ids if item not in found]
    if missing or len(batch) != len(ids):
        if len(ids) == 1:
            raise CountyDownloadError("The county database omitted a requested record")
        mid = len(ids) // 2
        return (
            _features_for_ids(base_url, ids[:mid], out_fields, object_id_field)
            + _features_for_ids(base_url, ids[mid:], out_fields, object_id_field)
        )
    return [found[item] for item in ids]


def _iter_feature_keyset(base_url, page_size, object_id_field, out_fields, where="1=1"):
    """Page features with `objectId > last` when the id list itself is unavailable.

    resultOffset is not used. A short page is continued when exceededTransferLimit
    is true, so the records after the ones actually returned are not skipped.
    """
    fields = _fields_including_oid(out_fields, object_id_field)
    seen = set()
    last = None
    total = 0
    layer_where = where or "1=1"
    expected = _layer_count(base_url, layer_where)
    while True:
        page_where = _combine_where(
            layer_where, None if last is None else f"{object_id_field} > {last}"
        )
        payload = _paged_query_json(base_url, {
            "where": page_where,
            "outFields": fields,
            "returnGeometry": "false",
            "orderByFields": f"{object_id_field} ASC",
            "f": "pjson",
        }, page_size)
        batch = payload.get("features") or []
        if not batch:
            if _transfer_limit(payload) is True:
                raise CountyDownloadError("The county database paged an empty feature list")
            break
        numbers = []
        fresh = []
        for feature in batch:
            number = _feature_object_id(feature, object_id_field)
            if number is None:
                raise CountyDownloadError("A downloaded record is missing its object id")
            if number in seen:
                raise CountyDownloadError("Feature pagination repeated an id")
            seen.add(number)
            numbers.append(number)
            fresh.append(feature)
        _require_forward_ids(numbers, last, "Feature")
        yield fresh
        total += len(fresh)
        if expected is not None and total > expected:
            raise CountyDownloadError(
                f"Downloaded more than the service count of {expected}"
            )
        last = numbers[-1]
        if _page_is_last(payload, len(batch), page_size):
            break
    if expected is not None and total != expected:
        raise CountyDownloadError(
            f"Downloaded {total} records but the service count is {expected}"
        )


def iter_layer_batches(base_url, page_size, object_id_field, out_fields="*", where="1=1"):
    """Yield every feature matching where. Every object id is fetched. A download
    that cannot account for each id raises instead of saving a short file."""
    page_size = max(1, min(int(page_size or 2000), _MAX_FEATURE_PAGE))
    layer_where = where or "1=1"
    try:
        ids, field = _collect_object_ids(base_url, page_size, object_id_field, layer_where)
    except CountyQueryError:
        raise
    except CountyDownloadError:
        yield from _iter_feature_keyset(
            base_url, page_size, object_id_field, out_fields, layer_where
        )
        return

    if not ids:
        raise CountyDownloadError("The county database returned no records")
    fetched = 0
    for start in range(0, len(ids), page_size):
        chunk = ids[start:start + page_size]
        features = _features_for_ids(base_url, chunk, out_fields, field)
        if len(features) != len(chunk):
            raise CountyDownloadError(
                f"Expected {len(chunk)} records for this page and received {len(features)}"
            )
        fetched += len(features)
        yield features
    if fetched != len(ids):
        raise CountyDownloadError(
            f"Fetched {fetched} records from an id list of {len(ids)}"
        )


def _attach_deschutes_owners(owners, details):
    """Same owner/taxlot join the live Deschutes search uses."""
    taxlot_to_owner = {}
    for owner_feature in owners:
        attrs = owner_feature.get("attributes") or {}
        taxlot = attrs.get("map_taxlot")
        name = attrs.get("name")
        if taxlot is None or not name:
            continue
        if "," in name and ", " not in name:
            name = name.replace(",", ", ")
        taxlot_to_owner[str(taxlot).strip()] = name
    joined = []
    for detail in details:
        attrs = detail.setdefault("attributes", {})
        taxlot = attrs.get("taxlot")
        owner = taxlot_to_owner.get(str(taxlot).strip()) if taxlot is not None else None
        if owner:
            attrs["name"] = owner
        attrs["state"] = "OR"
        joined.append(detail)
    return joined


def iter_county_batches(cfg):
    page = cfg.get("max_record_count", 2000)
    layer_where = _combine_where((cfg or {}).get("where_filter"))
    if cfg.get("is_two_step"):
        owners = []
        for batch in iter_layer_batches(cfg["base_url_owners"], page, "objectid", "map_taxlot,name"):
            owners.extend(batch)
        details = []
        for batch in iter_layer_batches(cfg["base_url_details"], page, "objectid", "*"):
            details.extend(batch)
        yield _attach_deschutes_owners(owners, details)
        return
    oid = cfg.get("object_id_field", "OBJECTID")
    if cfg.get("supports_expanded"):
        features = []
        for batch in iter_layer_batches(cfg["base_url"], page, oid, "*", layer_where):
            features.extend(batch)
        yield enrich_expanded_addresses(features, cfg)
        return
    yield from iter_layer_batches(cfg["base_url"], page, oid, "*", layer_where)


def download_county_file(cfg, path, polite=False):
    """Download one county. On failure the file is left with finished = False
    so the next launch can see it, delete it, and try again.

    polite=True is the background refresh: it yields so clicks and searches
    stay ahead of it. A first download of a missing county stays at full speed.
    """
    if disableDownload:
        raise CountyDownloadError("Local county downloads are disabled")
    path = Path(path)
    previous = bool(getattr(_polite_local, "on", False))
    _polite_local.on = bool(polite)
    try:
        write_feature_batches(path, iter_county_batches(cfg), cfg)
    finally:
        _polite_local.on = previous


def leave_download_unfinished(path):
    """A county that could not be downloaded stays finished = 0.

    A file that already has a readable header is left alone, including one
    that already finished. Only a missing or unreadable file gets a stub.
    """
    if disableDownload:
        return
    path = Path(path)
    if path.is_file() and peek_county_header(path) is not None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    con = _connect_county_db(path)
    try:
        con.executescript(_COUNTY_SCHEMA)
        con.execute(
            "INSERT INTO meta(key, value) VALUES ('updated', ?), ('finished', '0')",
            (_now_stamp(),),
        )
        con.commit()
    finally:
        con.close()
    _fsync_dir(path.parent)
