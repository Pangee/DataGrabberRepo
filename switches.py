# ───────────────────────────── Special rules ─────────────────────────────
# Compile-time switches. Change a value here and rebuild the .app.
# disableDownload: True locks the app to Network Search only. File Search is
# grayed out, auto-update is forced off, and no local county files are created
# or downloaded.
disableDownload = True



"""
County Property Lookup
======================
Searches public ArcGIS REST property/taxlot layers by owner name and/or situs
address.  Supports multiple state counties.  Results include
owner, address, city/state/zip and other parcel attributes plus one-click
Google Maps and Zillow links.

Where to edit
-------------
switches.py            this file: disableDownload, and these instructions
grabber/counties.py    add or change a county
DataGrabber.py         starts the app. The rebuild command below still uses it.

The other files, when you need to change how something works:

grabber/net.py          HTTPS
grabber/runtime.py      search mode, locks, download politeness
grabber/arcgis.py       owner/address queries and non-standard counties
grabber/storage.py      local county files
grabber/download.py     downloading a county file from that county's taxlot server
grabber/match.py        matching a search to parcels
grabber/search.py       running a search
grabber/display.py      drawing one result
grabber/interface.py    results window, tabs, buttons
grabber/services.py     auto-update and manual update
grabber/window.py       the main window and Settings
grabber/load.py         joins those files when the app starts

If any changes are made to the Python source it must be rebuilt using the Visual Studio terminal. Simply paste the following commands in and confirm the replace warnings:
source venv/bin/activate && pip install certifi && pyinstaller --noconfirm --windowed --name "DataGrabber" --osx-bundle-identifier "com.datagrabber.DataGrabber" --icon "DataGrabber.icns" --clean --collect-data certifi DataGrabber.py && xattr -cr dist/DataGrabber.app

Or just tell grok "rebuild" and it will throw an installer (DataGrabber.dmg) onto the Desktop, replacing any old Desktop installer or .app. Double-click the disk image and drag DataGrabber into Applications. Opening it from Applications throws the installer in the Trash.
Before an old Desktop app is moved to the Trash, its finished county databases are copied into ~/Library/Application Support/DataGrabber and checked so they stay finished. The running app keeps its databases there, so updates work wherever the .app is stored.

To commit a github repo update from this device paste the following into Visual Studio's terminal:
git add switches.py DataGrabber.py grabber
git commit -m "Simple update"
git push

County files, including the first download on a new computer, come from each county's taxlot server. The app does not download those files from Cloudflare.



────────────────────────────────────────────────────────────────────────────
HOW TO ADD A COUNTY  (all configuration lives in grabber/counties.py)
────────────────────────────────────────────────────────────────────────────

1. Open grabber/counties.py and edit the CONFIG dictionary.

2. Under the correct state key (create a new state key if needed) add:

   "Your County Name": {
       # ── Required for every county ──────────────────────────────────────
       "base_url":          "https://…/query",   # ArcGIS query endpoint
       "owner_field":       "OWNER_NAME",        # str  or  list of str
       "address_field":     "SITUS_ADDR",
       "city_field":        "CITY",
       "state_field":       "STATE",             # set to None if layer has none
       "zip_field":         "ZIP",               # set to None if layer has none
       "max_record_count":  2000,                # server page-size limit

       # ── Optional – only include when different from defaults ───────────
       # "object_id_field":      "OBJECTID",     # default is "OBJECTID"
       # "display_address_field": "SitusAddress",# better display field if needed
       # "display_csz_field":    "SitusCSZ",     # rarely needed
       # "supports_expanded":    True,           # auto-fill address from Address Points when situs is empty
       # "address_points_url":   "https://…",    # required when supports_expanded
       # "is_two_step":          True,           # owner layer + details layer pattern
       # "base_url_owners":      "https://…",    # required when is_two_step
       # "base_url_details":     "https://…",    # required when is_two_step
       # "fallback_address_field": "...",        # used only when address_field is empty
       # "fallback_city_field":    "...",        # used only when city_field is empty
       # "fallback_state_field":   "...",        # used only when state_field is empty
       # "fallback_zip_field":     "...",        # used only when zip_field is empty
       # "where_filter":          "CO_NO=17",    # AND'd into every query (statewide layers)
   },

3. Standard counties need ONLY the required keys.  Copy any existing standard
   county as a template and change the values.

4. Two-step counties (owner list lives in one layer, parcel details in another,
   joined on taxlot id) – example: Deschutes:
   • Set is_two_step = True and supply both base_url_owners / base_url_details.
   • The functions _fetch_deschutes() and build_deschutes_address_where() in grabber/arcgis.py contain
     Deschutes-specific field names (map_taxlot, house_number, street_name …).
     If a new two-step county uses different field names you must adapt those
     two functions (or add a parallel pair and wire them in fetch_all_results in grabber/match.py).

5. Expanded-address counties (cleaner address from a separate Address Points
   layer when the taxlot situs address is empty) – example: Jackson:
   • Set supports_expanded = True and supply address_points_url.
   • enrich_expanded_addresses() in grabber/arcgis.py runs when that county's data file is downloaded.
     It hard-codes Jackson field names (MAPLOT, Taxlot, St_FullAd …).
     Adapt it if you add another county with this pattern.

6. Statewide / multi-county layers (Florida FDOR Cadastral, etc.):
   • Set where_filter to the county predicate, e.g. "CO_NO=17".
   • Every download and live query ANDs that filter in. Without it the
     download walks every parcel on the layer.

After you save the new entry the State / County dropdowns update automatically.
The County menu lists CONFIG counties for that state, plus Statewide. Counties
in unavailableCounties are omitted even if a leftover data file is still on
disk; those files are deleted on the next launch.

Two tabs at the top of the window pick the search method. Network Download
File Search (the default) reads the local county files. Network Search queries
the same ArcGIS layers online, so a machine with no room for taxlot downloads
can still search. Switching tabs stops any search that is running and clears
the results window; the name and address fields stay as they are.

disableDownload at the top of switches.py, when True, locks the app to Network
Search: File Search cannot be selected, auto-update is off, and this launch
does not create or download local county files.

The next time the app opens, a county with no finished data file is downloaded
before file-mode searches are allowed. Network Search does not wait for those
files. If that county's server is down, the results window says so and that
county cannot be searched in the current mode. On a new computer the app
creates its Application Support folder itself and asks if macOS blocks it.

A search starts as soon as you run it. Statewide and Countrywide do not ask
you to confirm. While any search is running, file or network, the results
window counts down the estimated minutes and seconds left. The first number
comes from work the search can already measure: matching records and the size
of each network response, or the size of the local county file. If the work
runs slower or faster than that, the countdown moves with it.

No other code changes are required for ordinary counties.
"""
