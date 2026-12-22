# SPDX-License-Identifier: GPL-3.0-or-later
# Based on MCP for Blender, Copyright (C) 2025 Siddharth Ahuja
"""Facts about the scene as short text lines."""

import math

import bmesh
import bpy
from mathutils import Vector

# In the order they appear on a line.
FIELDS = ("location", "rotation", "scale", "size", "ground", "parent", "details", "materials",
          "modifiers", "animation", "hidden", "children", "topology", "weights", "settings")
DEFAULT_FIELDS = ("location", "size", "children", "hidden")


def _collect(args):
    scene = bpy.context.scene
    F = set(args.get("fields") or ())
    depsgraph = bpy.context.evaluated_depsgraph_get() if F & {"size", "ground"} else None
    limit = max(1, min(int(args.get("limit") or 20), 500))
    query = (args.get("query") or "").strip().lower()
    root_name = args.get("root")

    def r(v):
        return round(float(v), 2)

    def bounds(obj):
        if obj.type in {"EMPTY", "LIGHT", "CAMERA"}:
            return None
        try:
            ev = obj.evaluated_get(depsgraph)
            pts = [ev.matrix_world @ Vector(c) for c in ev.bound_box]
        except Exception:
            return None
        lo = [min(p[i] for p in pts) for i in range(3)]
        hi = [max(p[i] for p in pts) for i in range(3)]
        return lo, hi

    def line(obj, depth=0):
        parts = [("  " * depth) + obj.name, obj.type.lower()]
        if "location" in F:
            loc = obj.matrix_world.translation
            parts.append(f"at ({r(loc.x)}, {r(loc.y)}, {r(loc.z)})")
        if "rotation" in F:
            e = obj.matrix_world.to_euler()
            parts.append(f"rot ({round(math.degrees(e.x))}, {round(math.degrees(e.y))}, {round(math.degrees(e.z))})")
        if "scale" in F:
            s = obj.matrix_world.to_scale()
            parts.append(f"scale ({r(s.x)}, {r(s.y)}, {r(s.z)})")
        b = bounds(obj) if F & {"size", "ground"} else None
        if b and "size" in F:
            parts.append(f"size {r(b[1][0] - b[0][0])}x{r(b[1][1] - b[0][1])}x{r(b[1][2] - b[0][2])}")
        if b and "ground" in F:
            if abs(b[0][2]) < 0.005:
                parts.append("on ground")
            elif b[0][2] < -0.005:
                parts.append(f"below ground by {r(-b[0][2])}")
            else:
                parts.append(f"floating {r(b[0][2])}")
        if "parent" in F and obj.parent:
            parts.append(f"parent {obj.parent.name}")
        if "details" in F:
            if obj.type == "MESH":
                parts.append(f"{len(obj.data.polygons)} faces")
            elif obj.type == "ARMATURE":
                parts.append(f"{len(obj.data.bones)} bones")
            elif obj.type == "LIGHT":
                parts.append(f"{obj.data.type.lower()} {r(obj.data.energy)}W")
        if "materials" in F:
            mats = [s.material.name for s in getattr(obj, "material_slots", []) if s.material]
            if mats:
                parts.append("mat " + ", ".join(mats[:3]) + ("..." if len(mats) > 3 else ""))
        if "modifiers" in F and obj.modifiers:
            parts.append("mods " + ", ".join(m.type.lower() for m in obj.modifiers))
        if "animation" in F and obj.animation_data and obj.animation_data.action:
            parts.append(f"anim {obj.animation_data.action.name}")
        if "hidden" in F and (obj.hide_get() or obj.hide_render):
            parts.append("hidden")
        if "children" in F and obj.children:
            parts.append(f"{len(obj.children)} children")
        if "topology" in F and obj.type == "MESH":
            parts.append(topology(obj))
        if "weights" in F and obj.type == "MESH":
            w = weights(obj)
            if w:
                parts.append(w)
        return " | ".join(parts)

    def topology(obj):
        if obj.mode == "EDIT":
            obj.update_from_editmode()
        bm = bmesh.new()
        try:
            bm.from_mesh(obj.data)
            sides = [len(f.verts) for f in bm.faces]
            non_manifold = sum(1 for e in bm.edges if not e.is_manifold and not e.is_boundary)
            boundary = sum(1 for e in bm.edges if e.is_boundary)
            loose = sum(1 for v in bm.verts if not v.link_edges)
            poles = sum(1 for v in bm.verts if len(v.link_edges) not in (0, 2, 4) and not v.is_boundary)
        finally:
            bm.free()
        return (f"{sides.count(4)} quads, {sides.count(3)} tris, {sum(1 for n in sides if n > 4)} ngons; "
                f"{non_manifold} non-manifold, {boundary} boundary edges, {loose} loose verts, {poles} poles")

    def weights(obj):
        arm = next((m.object for m in obj.modifiers if m.type == "ARMATURE" and m.object), None)
        if arm is None:
            return None
        deform = {b.name for b in arm.data.bones if b.use_deform}
        groups = {g.index for g in obj.vertex_groups if g.name in deform}
        unweighted = sum(1 for v in obj.data.vertices if not any(g.group in groups and g.weight > 0 for g in v.groups))
        missing = sorted(deform - {g.name for g in obj.vertex_groups})
        return (f"{unweighted} of {len(obj.data.vertices)} verts unweighted by {arm.name}"
                + (f"; deform bones with no group: {', '.join(missing[:10])}" + ("..." if len(missing) > 10 else "") if missing else ""))

    lines = []
    total = 0
    if root_name:
        root = bpy.data.objects.get(root_name)
        if root is None:
            return {"error": f"No object named {root_name!r}"}
        def walk(obj, depth):
            nonlocal total
            total += 1
            if len(lines) < limit:
                lines.append(line(obj, depth))
            for child in obj.children:
                walk(child, depth + 1)
        walk(root, 0)
    else:
        if query:
            objs = [o for o in scene.objects if query in o.name.lower()]
        else:
            objs = [o for o in scene.objects if o.parent is None]
        total = len(objs)
        lines = [line(o) for o in objs[:limit]]

    counts = {}
    for o in scene.objects:
        counts[o.type.lower()] = counts.get(o.type.lower(), 0) + 1

    active = bpy.context.view_layer.objects.active
    selected = [o.name for o in bpy.context.selected_objects]
    header = {
        "scene": scene.name,
        "object_counts": counts,
        "selected": selected[:5],
        "selected_count": len(selected),
        "active": active.name if active else None,
        "mode": bpy.context.mode,
    }
    if "settings" in F:
        world = scene.world
        hdri = None
        if world and world.use_nodes:
            for n in world.node_tree.nodes:
                if n.type == "TEX_ENVIRONMENT" and n.image:
                    hdri = n.image.name
        header["settings"] = {
            "file": bpy.data.filepath or "(unsaved)",
            "engine": scene.render.engine,
            "frames": [scene.frame_start, scene.frame_end, scene.frame_current],
            "fps": scene.render.fps,
            "resolution": [scene.render.resolution_x, scene.render.resolution_y],
            "camera": scene.camera.name if scene.camera else None,
            "world_hdri": hdri,
            "unit_scale": scene.unit_settings.scale_length,
        }
    return {"header": header, "lines": lines, "total": total, "shown": len(lines)}


def summary(query=None, root=None, fields=None, limit=20):
    """The scene as text, or {"error": ...}."""
    fields = DEFAULT_FIELDS if fields is None else fields
    unknown = [f for f in fields if f not in FIELDS]
    if unknown:
        return {"error": f"Unknown fields {', '.join(unknown)}. Pick from: {', '.join(FIELDS)}"}
    data = _collect({"query": query, "root": root, "limit": limit, "fields": fields})
    if "error" in data:
        return data

    head = data["header"]
    counts = ", ".join(f"{n} {kind}" for kind, n in sorted(head["object_counts"].items())) or "empty"
    selected = ", ".join(head["selected"]) or "none"
    if head["selected_count"] > len(head["selected"]):
        selected += f" +{head['selected_count'] - len(head['selected'])} more"
    lines = [f"Scene '{head['scene']}' | {counts} | active {head['active'] or 'none'} | "
             f"selected {selected} | mode {head['mode']}"]
    settings = head.get("settings")
    if settings:
        start, end, now = settings["frames"]
        width, height = settings["resolution"]
        lines.append(
            f"{settings['file']} | engine {settings['engine']} | frames {start}-{end} (now {now}) at "
            f"{settings['fps']} fps | {width}x{height} | camera {settings['camera'] or 'none'} | "
            f"HDRI {settings['world_hdri'] or 'none'} | unit scale {settings['unit_scale']}")
    columns = " | ".join(["name", "type", *(f for f in FIELDS if f in fields and f != "settings")])
    lines += ["", f"Showing {data['shown']} of {data['total']} ({columns}):", *data["lines"]]
    if data["shown"] < data["total"]:
        lines.append(f"... {data['total'] - data['shown']} more. Narrow with query or root, or raise limit.")
    return "\n".join(lines)


def object_info(name):
    """Details of one object, or {"error": ...}."""
    obj = bpy.data.objects.get(name)
    if obj is None:
        return {"error": f"No object named {name!r}"}
    info = {
        "name": obj.name,
        "type": obj.type,
        "location": list(obj.location),
        "rotation_mode": obj.rotation_mode,
        "rotation_degrees": [math.degrees(a) for a in obj.matrix_basis.to_euler()],
        "scale": list(obj.scale),
        "dimensions": list(obj.dimensions),
        "visible": obj.visible_get(),
        "parent": obj.parent.name if obj.parent else None,
        "children": [child.name for child in obj.children],
        "collections": [collection.name for collection in obj.users_collection],
        "materials": [slot.material.name for slot in obj.material_slots if slot.material],
        "modifiers": [{"name": m.name, "type": m.type, "show_viewport": m.show_viewport} for m in obj.modifiers],
    }
    if obj.type == "MESH":
        corners = [obj.matrix_world @ Vector(corner) for corner in obj.bound_box]
        info["world_bounding_box"] = [[f(c[i] for c in corners) for i in range(3)] for f in (min, max)]
        info["mesh"] = {"vertices": len(obj.data.vertices), "edges": len(obj.data.edges),
                        "faces": len(obj.data.polygons)}
    return info
