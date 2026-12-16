"""Brython glue for the LIF adjuster web UI.

Runs entirely in the browser: reads the uploaded LIF JSON, runs the shared
``lif_core.apply_transformations`` pipeline, streams the log to the page and
offers the adjusted JSON as a download. No data leaves the browser.
"""
from browser import document, html, window, ajax
import json
import logging

import lif_core
import lif_checks

log_area = document["log"]


# Fixed-width level tag, e.g. "[INFO ]" or "[WARN ]".
def level_tag(level):
    name = {"warning": "WARN", "important": "ALERT"}.get(level.lower(), level.upper())
    return "[{}]".format(name.ljust(5))


# Route the shared core's logging output into the on-page log panel.
class DomLogHandler(logging.Handler):
    def emit(self, record):
        line = html.DIV("{} {}".format(level_tag(record.levelname), self.format(record)))
        line.classList.add("log-" + record.levelname.lower())
        log_area <= line


logger = logging.getLogger("LIFadjuster")
logger.setLevel(logging.INFO)
logger.addHandler(DomLogHandler())

# Show the shared version in the title bar and page heading.
document["app-version"].text = "v" + lif_core.__version__
document.title = "StackDesigner LIF Export Adjuster v" + lif_core.__version__


# A plain attribute bag matching the argparse Namespace the core expects.
class Options:
    pass


# Split a free-text field into a list of keys (comma or whitespace separated).
def parse_keys(raw):
    if not raw:
        return []
    return [k.strip() for k in raw.replace(",", " ").split() if k.strip()]


def build_options():
    opts = Options()
    opts.force = document["force_transform"].checked
    opts.fix_control_points_order = document["fix_control_points_order"].checked
    opts.replace_node_names_by_station_names = document["replace_node_names_by_station_names"].checked
    opts.write_node_name_to_description = document["write_node_name_to_description"].checked
    opts.create_rack_offset = document["create_rack_offset"].checked
    opts.remove_whitespace = document["remove_whitespace"].checked
    opts.shorten_map_id = document["shorten_map_id"].checked
    opts.map_id_value = document["map_id_value"].value.strip()
    opts.create_stations_from_park_nodes = document["create_stations_from_park_nodes"].checked
    opts.replace_node_edge_ids_by_names = document["replace_node_edge_ids_by_names"].checked
    opts.replace_station_ids_by_names = document["replace_station_ids_by_names"].checked
    opts.remove_action_param = parse_keys(document["remove_action_param"].value)
    opts.remove_edge_prop = parse_keys(document["remove_edge_prop"].value)

    try:
        opts.park_theta = float(document["park_theta"].value)
    except (ValueError, TypeError):
        opts.park_theta = 1.5707963267948966

    return opts


def trigger_download(text, filename):
    blob = window.Blob.new([text], {"type": "application/json"})
    url = window.URL.createObjectURL(blob)
    link = html.A(href=url, download=filename)
    link.style.display = "none"
    document <= link
    link.click()
    link.remove()
    window.URL.revokeObjectURL(url)


progress_wrap = document["progress-wrap"]
progress_bar = document["progress-bar"]
progress_label = document["progress-label"]
process_btn = document["process-btn"]


def set_progress(done, total, label):
    pct = int(done * 100 / total) if total else 0
    progress_bar.style.width = str(pct) + "%"
    progress_label.text = "{} ({}/{})".format(label, done, total)


# Interpolate the bar within the current step for the heavy, chunked transforms.
def set_sub_progress(label, i, sub_total, done, total):
    step_frac = i / sub_total if sub_total else 1
    frac = (done - 1 + step_frac) / total if total else 0
    progress_bar.style.width = str(int(frac * 100)) + "%"
    progress_label.text = "{} - {}/{} ({}/{})".format(label, i, sub_total, done, total)


def show_progress():
    progress_wrap.removeAttribute("hidden")
    progress_bar.style.width = "0%"
    progress_label.text = ""
    process_btn.disabled = True


def finish_progress(done, total, aborted):
    process_btn.disabled = False
    if aborted:
        progress_label.text = "Aborted."
    else:
        progress_bar.style.width = "100%"
        progress_label.text = "Done ({}/{})".format(done, total)


def run(text, source_name):
    options = build_options()
    # Phases: parse (1) + each enabled transformation + serialize/download (1).
    total = lif_core.count_enabled_steps(options) + 2
    state = {"data": None, "done": 0, "label": "", "aborted": False}

    show_progress()

    # Yields a label before each phase runs (and ("sub", i, n) tuples within the
    # heavy steps) so the bar repaints between phases.
    def phases():
        yield "Parsing JSON"
        try:
            state["data"] = json.loads(text)
        except Exception as exc:
            logger.error("Could not parse JSON: %s", exc)
            state["aborted"] = True
            return

        problems = lif_checks.check_lif_structure(state["data"])
        if problems:
            for problem in problems:
                logger.error("Invalid LIF: %s", problem)
            state["aborted"] = True
            return

        for item in lif_core.iter_transformations(state["data"], options):
            if item is lif_core.ABORT:
                state["aborted"] = True
                return
            yield item

        yield "Serializing & downloading"
        out_text = json.dumps(state["data"], separators=(",", ":"), ensure_ascii=False)
        out_name = source_name.rsplit(".", 1)[0] + ".adjusted.json"
        trigger_download(out_text, out_name)
        logger.info("Done. Downloaded: %s", out_name)

    gen = phases()

    # Advance one phase per event-loop turn so the browser can repaint the bar.
    def pump(*_):
        try:
            item = next(gen)
        except StopIteration:
            finish_progress(state["done"], total, state["aborted"])
            return
        if isinstance(item, tuple):
            _, i, sub_total = item
            set_sub_progress(state["label"], i, sub_total, state["done"], total)
        else:
            state["done"] += 1
            state["label"] = item
            set_progress(state["done"], total, item)
        window.setTimeout(pump, 0)

    pump()


def on_process(evt):
    files = document["lif-file"].files
    if not files.length:
        logger.error("Please choose a LIF .json file first.")
        return

    log_area.clear()
    file = files[0]
    reader = window.FileReader.new()

    def on_loaded(e):
        run(reader.result, file.name)

    reader.onload = on_loaded
    reader.readAsText(file)


import_log = document["import-log"]


def import_log_line(level, message):
    line = html.DIV("{} {}".format(level_tag(level), message))
    line.classList.add("log-" + level)
    import_log <= line


# Log one check: an OK line if it passed, else the failure, its details (all if cap is None) and a hint.
# Returns False only when a failed check is an error.
def report_check(ok_text, fail_text, level, details, hint=None, cap=None):
    if not details:
        import_log_line("ok", ok_text)
        return True
    import_log_line(level, fail_text.format(len(details)))
    shown = details if cap is None else details[:cap]
    for detail in shown:
        import_log_line(level, detail)
    if len(shown) < len(details):
        import_log_line(level, "(+{} more)".format(len(details) - len(shown)))
    if hint:
        import_log_line(level, hint)
    return level != "error"


# Parse and validate the chosen file, reporting the outcome in the import log.
# Returns (usable, ok): usable = parsed with valid structure, ok = usable and no check errors.
def report_import(text, filename):
    try:
        data = json.loads(text)
    except Exception as exc:
        import_log_line("error", "Could not parse JSON: {}".format(exc))
        return False, False
    problems = lif_checks.check_lif_structure(data)
    if problems:
        for problem in problems:
            import_log_line("error", "Invalid LIF: " + problem)
        return False, False
    layout = data["layouts"][0]
    shortened_map_ids = {
        lif_core.shortenMapId(node["mapId"])
        for node in layout["nodes"]
        if isinstance(node.get("mapId"), str)
    }
    document["map_id_value"].value = (
        next(iter(shortened_map_ids)) if len(shortened_map_ids) == 1 else ""
    )
    import_log_line("info", "Successfully imported " + filename)
    import_log_line("ok", "File structure: layouts[0] has nodes, edges and stations")
    layout_version = layout.get("layoutVersion")
    import_log_line("info", "layoutVersion: {}".format(layout_version))
    if isinstance(layout_version, str) and layout_version.startswith("0.0."):
        import_log_line("important", "Unversioned LIF: conversion sets mapId/layoutVersion to '00'. Download a versioned LIF from StackDesigner for a non-00 mapId; distribute only versioned LIFs to customers or 3rd-party fleet managers.")
    vehicle_type_ids = sorted(lif_core.collect_vehicle_type_ids(layout))
    import_log_line("info", "vehicleTypeIds: {}".format(", ".join(vehicle_type_ids) or "-"))
    import_log_line("info", "nodes: {}, edges: {}, stations: {}".format(
        len(layout["nodes"]), len(layout["edges"]), len(layout["stations"])))

    max_listed = 5
    for type_id, kinds in sorted(lif_core.vehicle_type_usage(layout).items()):
        node_total, node_have, _ = kinds["node"]
        edge_total, edge_have, _ = kinds["edge"]
        station_total, station_have, _ = kinds["station"]
        import_log_line("info", "vehicleType {}: nodes {}/{}, edges {}/{}, stations {}/{}".format(
            type_id, node_have, node_total, edge_have, edge_total, station_have, station_total))

    unmapped = lif_checks.check_unmapped_stations(layout)
    report_check("All stations are mapped to existing nodes",
                 "Stations not mapped to existing nodes (count: {})", "warning", unmapped, cap=max_listed)

    on_edge = ["Node '{}' has no edges but lies on edge '{}'.".format(node_name, edge_name)
               for node_name, edge_name in lif_checks.check_nodes_on_unconnected_edges(layout)]
    on_edge_ok = report_check(
        "No node without edges lies on a straight edge", "Nodes without edges lying on an edge (count: {})",
        "error", on_edge,
        "Split these edges at the nodes in the Designer so the nodes connect to them, then re-export the LIF.",
        cap=max_listed)

    empty_props = lif_checks.check_empty_vehicle_type_properties(data)
    empty_ok = report_check(
        "Every node and edge has at least one vehicleType property",
        "Nodes/edges without vehicleType properties (count: {})", "error", empty_props,
        "Define the vehicle types for these nodes/edges in the Designer and re-export the LIF.")

    duplicates = ["Edge '{}' exists {}x between ({}, {}) and ({}, {}).".format(name, count, *start, *end)
                  for name, count, start, end in lif_checks.check_duplicate_edge_names(layout)]
    duplicates_ok = report_check(
        "No duplicate edgeNames at the same coordinates", "Duplicate edgeNames at the same coordinates (count: {})",
        "error", duplicates,
        "Remove or rename the duplicate edges in the Designer and re-export the LIF.",
        cap=max_listed)
    return True, on_edge_ok and empty_ok and duplicates_ok


import_state = {"usable": False, "ok": False}


# Profile selection needs an error-free import, or a usable one with "force" ticked.
def update_profile_lock():
    force_box = document["force-box"]
    if import_state["usable"] and not import_state["ok"]:
        force_box.removeAttribute("hidden")
    else:
        force_box.setAttribute("hidden", "")
        document["force_transform"].checked = False
    allowed = import_state["ok"] or (import_state["usable"] and document["force_transform"].checked)
    document["profile-select"].disabled = not allowed


def on_force_change(evt):
    update_profile_lock()


def on_file_change(evt):
    import_state["usable"] = import_state["ok"] = False
    files = document["lif-file"].files
    document["file-name"].text = files[0].name if files.length else "No file selected"
    document["map_id_value"].value = ""

    # Profile stays locked until the new file has been imported without errors.
    select = document["profile-select"]
    update_profile_lock()
    select.value = "__none__"
    update_process_enabled()

    import_log.clear()
    if not files.length:
        import_log.setAttribute("hidden", "")
        return
    import_log.removeAttribute("hidden")
    file = files[0]
    reader = window.FileReader.new()

    def on_loaded(e):
        import_state["usable"], import_state["ok"] = report_import(reader.result, file.name)
        update_profile_lock()

    reader.onload = on_loaded
    reader.readAsText(file)


# Option element ids, grouped by control type. Profile keys use these same ids.
BOOL_OPTION_IDS = [
    "fix_control_points_order",
    "replace_node_names_by_station_names",
    "write_node_name_to_description",
    "create_rack_offset",
    "remove_whitespace",
    "shorten_map_id",
    "create_stations_from_park_nodes",
    "replace_node_edge_ids_by_names",
    "replace_station_ids_by_names",
]
TEXT_OPTION_IDS = ["remove_action_param", "remove_edge_prop"]
DEFAULT_PARK_THETA = "1.5707963267948966"

profiles_by_id = {}


# Reset every control to its default so a profile applies deterministically.
def reset_options():
    for oid in BOOL_OPTION_IDS:
        document[oid].checked = False
    for oid in TEXT_OPTION_IDS:
        document[oid].value = ""
    document["park_theta"].value = DEFAULT_PARK_THETA


# Apply a profile's option dict to the controls (unknown keys are ignored).
def apply_profile(options):
    reset_options()
    for oid in BOOL_OPTION_IDS:
        if oid in options:
            document[oid].checked = bool(options[oid])
    for oid in TEXT_OPTION_IDS:
        if oid in options:
            document[oid].value = str(options[oid])
    if "park_theta" in options:
        document["park_theta"].value = str(options["park_theta"])


def on_profile_change(evt):
    update_process_enabled()
    pid = document["profile-select"].value
    if pid in ("__custom__", "__none__"):
        return
    profile = profiles_by_id.get(pid)
    if not profile:
        return
    apply_profile(profile.get("options", {}))


# The Adjust & Download button stays disabled until a real profile is chosen;
# option controls are editable only in CUSTOM.
def update_process_enabled():
    profile = document["profile-select"].value
    process_btn.disabled = profile == "__none__"
    locked = profile != "__custom__"
    for oid in BOOL_OPTION_IDS + TEXT_OPTION_IDS + ["park_theta", "map_id_value"]:
        document[oid].disabled = locked


def on_profiles_loaded(req):
    if req.status not in (200, 0):
        logger.warning("Could not load profiles.json (status %s).", req.status)
        return
    try:
        data = json.loads(req.text)
    except Exception as exc:
        logger.warning("Could not parse profiles.json: %s", exc)
        return
    select = document["profile-select"]
    for profile in data.get("profiles", []):
        pid = profile.get("id")
        if not pid:
            continue
        profiles_by_id[pid] = profile
        select <= html.OPTION(profile.get("name", pid), value=pid)
    select <= html.OPTION("CUSTOM", value="__custom__")


def load_profiles():
    ajax.get("profiles.json", oncomplete=on_profiles_loaded)


changelog_dialog = document["changelog-dialog"]
changelog_body = document["changelog-body"]


def on_changelog_loaded(req):
    changelog_body.clear()
    try:
        entries = json.loads(req.text)["entries"]
    except Exception:
        changelog_body.text = "Could not load the changelog."
        return
    for entry in entries:
        changelog_body <= html.H3(entry.get("version", ""))
        items = html.UL()
        for text in entry.get("items", []):
            items <= html.LI(text)
        changelog_body <= items


def on_changelog_open(evt):
    ajax.get("changelog.json", oncomplete=on_changelog_loaded)
    changelog_dialog.showModal()


document["profile-select"].bind("change", on_profile_change)
document["changelog-btn"].bind("click", on_changelog_open)
document["changelog-close"].bind("click", lambda evt: changelog_dialog.close())
document["lif-file"].bind("change", on_file_change)
document["force_transform"].bind("change", on_force_change)
document["process-btn"].bind("click", on_process)
document["profile-select"].disabled = True
update_process_enabled()
load_profiles()
