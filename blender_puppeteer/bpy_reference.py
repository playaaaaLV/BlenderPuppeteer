# SPDX-License-Identifier: GPL-3.0-or-later
# Based on MCP for Blender, Copyright (C) 2025 Siddharth Ahuja
"""Answers about bpy itself, read from Blender's own RNA. The scene is not touched."""

import bpy

NODE_TREES = ("ShaderNodeTree", "GeometryNodeTree", "CompositorNodeTree", "TextureNodeTree")
MAX_SUGGESTIONS = 15


def _plain(value):
    if hasattr(value, "__len__") and not isinstance(value, (str, set)):
        return list(value)
    return sorted(value) if isinstance(value, set) else value


def _default(prop):
    if prop.type in {"POINTER", "COLLECTION"}:
        return None
    if getattr(prop, "is_array", False):
        return list(prop.default_array)
    if prop.type == "ENUM" and prop.is_enum_flag:
        return sorted(prop.default_flag)
    return prop.default


def _describe(prop):
    """Everything about one property."""
    entry = {"identifier": prop.identifier, "type": prop.type, "description": prop.description}
    if prop.type == "ENUM":
        entry["enum_items"] = [item.identifier for item in prop.enum_items]
    elif prop.type in {"POINTER", "COLLECTION"}:
        entry["of_type"] = prop.fixed_type.identifier
    elif prop.type in {"FLOAT", "INT"}:
        entry["range"] = [prop.hard_min, prop.hard_max]
        entry["unit"] = prop.unit
    if getattr(prop, "is_array", False):
        entry["array_length"] = prop.array_length
    entry["default"] = _default(prop)
    entry["read_only"] = prop.is_readonly
    entry["required"] = prop.is_required
    return {key: value for key, value in entry.items() if value not in (None, "", "NONE")}


def _brief(prop):
    """One property on one line, for listing a whole type."""
    kind = prop.type.lower()
    if prop.type in {"POINTER", "COLLECTION"}:
        kind += f" of {prop.fixed_type.identifier}"
    if getattr(prop, "is_array", False):
        kind += f"[{prop.array_length}]"
    if prop.is_readonly:
        kind += ", read-only"
    return f"{prop.identifier}: {kind}"


def _describe_function(function):
    return {
        "identifier": function.identifier,
        "description": function.description,
        "parameters": [_describe(p) for p in function.parameters if not p.is_output],
        "returns": [_describe(p) for p in function.parameters if p.is_output],
    }


def _properties(rna):
    return [p for p in rna.properties if p.identifier != "rna_type"]


def _similar(name, names):
    return sorted(n for n in names if name.lower() in n.lower())[:MAX_SUGGESTIONS]


def lookup(query):
    """Describe an operator, a type, or one member of a type."""
    path = query.strip().split("(")[0].removeprefix("bpy.")
    parts = [part for part in path.split(".") if part]
    if parts[:1] == ["ops"]:
        return _lookup_operator(parts[1:])
    if parts[:1] == ["types"]:
        parts = parts[1:]
    if not parts:
        return {"error": "Name a type, a type member or an operator, e.g. Object.ray_cast"}

    type_name = parts[0]
    rna = getattr(getattr(bpy.types, type_name, None), "bl_rna", None)
    if rna is None:
        return {"error": f"Unknown type: {type_name}", "did_you_mean": _similar(type_name, dir(bpy.types))}
    if len(parts) == 1:
        return {
            "type": type_name,
            "description": rna.description,
            "properties": [_brief(p) for p in _properties(rna)],
            "functions": [f"{f.identifier}({', '.join(p.identifier for p in f.parameters if not p.is_output)})"
                          for f in rna.functions],
        }

    member = parts[1]
    if member in rna.properties:
        return {"owner": type_name, **_describe(rna.properties[member])}
    if member in rna.functions:
        return {"owner": type_name, **_describe_function(rna.functions[member])}
    return {"error": f"{type_name} has no property or function named {member}",
            "did_you_mean": _similar(member, [*rna.properties.keys(), *rna.functions.keys()])}


def _lookup_operator(parts):
    if len(parts) < 2:
        return {"error": "Give the whole operator path, e.g. bpy.ops.mesh.primitive_cube_add"}
    category, name = parts[:2]
    names = dir(getattr(bpy.ops, category))
    if name not in names:
        return {"error": f"Unknown operator: bpy.ops.{category}.{name}", "did_you_mean": _similar(name, names)}
    rna = getattr(getattr(bpy.ops, category), name).get_rna_type()
    return {
        "operator": f"bpy.ops.{category}.{name}",
        "description": rna.description,
        "parameters": [_describe(p) for p in _properties(rna)],
    }


def describe_node(bl_idname, properties=None):
    """A node's properties and sockets, read from a throwaway instance.

    Sockets exist only on an instance and depend on its mode properties.
    """
    node_type = getattr(bpy.types, bl_idname, None)
    if not (isinstance(node_type, type) and issubclass(node_type, bpy.types.Node)):
        nodes = [name for name in dir(bpy.types) if "Node" in name]
        return {"error": f"Unknown node type: {bl_idname}", "did_you_mean": _similar(bl_idname, nodes)}

    for tree_type in NODE_TREES:
        tree = bpy.data.node_groups.new("Puppeteer probe", tree_type)
        try:
            try:
                node = tree.nodes.new(bl_idname)
            except RuntimeError:
                continue  # belongs to another kind of tree
            for name, value in (properties or {}).items():
                try:
                    setattr(node, name, value)
                except (AttributeError, TypeError, ValueError) as exc:
                    return {"error": f"Cannot set {name} to {value!r}: {exc}"}
            common = set(bpy.types.Node.bl_rna.properties.keys())
            return {
                "node": bl_idname,
                "tree": tree_type,
                "properties": [_describe(p) for p in node.bl_rna.properties if p.identifier not in common],
                "inputs": _sockets(node.inputs),
                "outputs": _sockets(node.outputs),
            }
        finally:
            bpy.data.node_groups.remove(tree)
    return {"error": f"{bl_idname} cannot be added to a shader, geometry, compositor or texture tree"}


def _sockets(sockets):
    found = []
    for index, socket in enumerate(sockets):
        entry = {"index": index, "name": socket.name, "identifier": socket.identifier, "type": socket.type}
        if not socket.enabled:
            entry["enabled"] = False
        if hasattr(socket, "default_value") and not isinstance(socket.default_value, bpy.types.ID):
            entry["default"] = _plain(socket.default_value)
        found.append(entry)
    return found
