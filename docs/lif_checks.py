"""Error/consistency checks for a LIF, one function per check.

Like ``lif_core`` this module must stay free of file-system / OS access so it
runs unchanged in the browser via Brython. Every check is read-only and returns
its findings; reporting them is up to the caller.
"""
from bisect import bisect_left, bisect_right
from collections import defaultdict

# Distance (m) within which a node counts as lying on an edge.
ON_EDGE_TOLERANCE = 0.01

# Decimals used to compare coordinates when looking for duplicate edges.
COORDINATE_DECIMALS = 3

# Edges of stacked racks legitimately repeat name and coordinates. They are recognised by this name part
# plus a node action with a stationType parameter in RACK_STATION_TYPES at one of their ends.
RACK_EDGE_MARKER = "rack-"
RACK_STATION_TYPES = ("Rack-Height", "Rack-Floor")


# True if any action of the node has a stationType parameter that is a rack type.
def _is_rack_node(node):
    for props in node.get("vehicleTypeNodeProperties") or []:
        for action in props.get("actions") or []:
            for param in action.get("actionParameters") or []:
                if param.get("key") == "stationType" and param.get("value") in RACK_STATION_TYPES:
                    return True
    return False


def _position(node):
    pos = node.get("nodePosition")
    if isinstance(pos, dict) and isinstance(pos.get("x"), (int, float)) and isinstance(pos.get("y"), (int, float)):
        return pos["x"], pos["y"]
    return None


def _distance_to_segment(px, py, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length_sq = dx * dx + dy * dy
    t = 0.0 if not length_sq else max(0.0, min(1.0, ((px - a[0]) * dx + (py - a[1]) * dy) / length_sq))
    return ((px - a[0] - t * dx) ** 2 + (py - a[1] - t * dy) ** 2) ** 0.5


# True if no vehicle type gives the edge a trajectory other than a single straight segment.
def _is_straight(edge):
    for props in edge.get("vehicleTypeEdgeProperties") or []:
        trajectory = props.get("trajectory")
        if isinstance(trajectory, dict) and (
                trajectory.get("degree") != 1 or len(trajectory.get("controlPoints") or []) > 2):
            return False
    return True


# Return a list of structural problems in the LIF (empty if valid).
def check_lif_structure(lif):
    if not isinstance(lif, dict):
        return ["LIF root must be a JSON object with a non-empty 'layouts' array; layouts[0] must contain 'nodes', 'edges', and 'stations' arrays."]
    layouts = lif.get("layouts")
    if not isinstance(layouts, list) or not layouts:
        return ["LIF must contain a non-empty 'layouts' array with 'nodes', 'edges', and 'stations' arrays in layouts[0]."]
    layout = layouts[0]
    if not isinstance(layout, dict):
        return ["'layouts[0]' must be an object containing 'nodes', 'edges', and 'stations' arrays."]
    return [
        "Required field 'layouts[0].{}' must be an array.".format(key)
        for key in ("nodes", "edges", "stations")
        if not isinstance(layout.get(key), list)
    ]


# Return the names of stations with no interaction nodes or any that don't exist in nodes[].
def check_unmapped_stations(layout):
    node_ids = {node.get("nodeId") for node in layout["nodes"]}
    return [
        str(station.get("stationName") or station.get("stationId"))
        for station in layout["stations"]
        if not station.get("interactionNodeIds")
        or any(node_id not in node_ids for node_id in station["interactionNodeIds"])
    ]


# Return (nodeName, edgeName) for each node without any edge that lies on a straight edge; curved edges are skipped.
# Nodes that already have an edge are ignored: stacked rack nodes legitimately share a line with other edges.
def check_nodes_on_unconnected_edges(layout):
    edges = layout["edges"]
    connected_ids = {node_id for edge in edges for node_id in (edge.get("startNodeId"), edge.get("endNodeId"))}
    positions = {}
    isolated = []
    for node in layout["nodes"]:
        pos = _position(node)
        if pos:
            positions[node.get("nodeId")] = pos
            if node.get("nodeId") not in connected_ids:
                isolated.append((pos[0], pos[1], node))
    # Sorted by x so each edge only checks the nodes inside its x-range.
    isolated.sort(key=lambda entry: entry[0])
    xs = [x for x, _, _ in isolated]

    found = []
    for edge in edges:
        a, b = positions.get(edge.get("startNodeId")), positions.get(edge.get("endNodeId"))
        if not a or not b or not _is_straight(edge):
            continue
        lo = bisect_left(xs, min(a[0], b[0]) - ON_EDGE_TOLERANCE)
        hi = bisect_right(xs, max(a[0], b[0]) + ON_EDGE_TOLERANCE)
        for x, y, node in isolated[lo:hi]:
            if _distance_to_segment(x, y, a, b) <= ON_EDGE_TOLERANCE:
                found.append((str(node.get("nodeName")), str(edge.get("edgeName"))))
    return found


# Return a message for each edge/node missing vehicleType properties.
def check_empty_vehicle_type_properties(lif):
    messages = []
    for edge in lif["layouts"][0]["edges"]:
        if not edge.get("vehicleTypeEdgeProperties"):
            messages.append("Empty vehicleTypeEdgeProperties: {}".format(edge.get("edgeName")))
    for node in lif["layouts"][0]["nodes"]:
        if not node.get("vehicleTypeNodeProperties"):
            messages.append("Empty vehicleTypeNodeProperties: {}".format(node.get("nodeName")))
    return messages


# Return (edgeName, count, (x1, y1), (x2, y2)) for each edgeName used by several edges that
# also run between the same start and end coordinates. Same name at different coordinates and rack edges are not reported.
def check_duplicate_edge_names(layout):
    nodes = {node.get("nodeId"): node for node in layout["nodes"]}
    positions = {node_id: _position(node) for node_id, node in nodes.items()}
    groups = defaultdict(int)
    for edge in layout["edges"]:
        name = edge.get("edgeName")
        start, end = positions.get(edge.get("startNodeId")), positions.get(edge.get("endNodeId"))
        if name is None or not start or not end:
            continue
        if RACK_EDGE_MARKER in str(name) and any(
                _is_rack_node(nodes[edge[key]]) for key in ("startNodeId", "endNodeId")):
            continue
        key = (name,
               tuple(round(v, COORDINATE_DECIMALS) for v in start),
               tuple(round(v, COORDINATE_DECIMALS) for v in end))
        groups[key] += 1
    return [(str(name), count, start, end)
            for (name, start, end), count in groups.items() if count > 1]
