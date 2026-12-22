# SPDX-License-Identifier: GPL-3.0-or-later
# Based on MCP for Blender, Copyright (C) 2025 Siddharth Ahuja
"""The tools a client sees, and what each one does. Handlers run on the main thread."""

import base64
import contextlib
import inspect
import io
import json
import linecache
import os
import re
import tempfile
import traceback

import bpy

from . import bpy_reference, code_filter, look, main_thread, scene_info
from .server import text_result

INSTRUCTIONS = """\
Blender Puppeteer drives the Blender window the user has open. execute_blender_code runs Python there;
look shows the result. Start with get_scene_info.

Unless the user turned it off in the Puppeteer panel, a filter limits the code to the scene (bpy, bmesh,
mathutils, bpy_extras), numpy and common standard modules. Files can be read and written only in one
folder: relative paths start there, os.getcwd() returns it. Set scene.render.filepath before rendering to
a file. When something is refused, do it another way or tell the user; do not try to get around the filter.

The user is working in this scene: keep their objects, name what you create, and work in small steps.
Every execute_blender_code call is one undo step for them.

bpy 5.x:
- Units are metres. Prefer bpy.data and object properties over bpy.ops.
- Find shader nodes by type, never by name (names are localized):
  next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"). Material colours belong on
  shader inputs; material.diffuse_color only affects solid shading.
- Action.fcurves is gone. Insert keys with obj.keyframe_insert, reach curves through
  bpy_extras.anim_utils.action_get_channelbag_for_slot(action, animation_data.action_slot).
- Look up enum values, operator arguments and node sockets with bpy_api_lookup and
  describe_node_type instead of guessing.
"""

_CODE_NAME = "<puppeteer>"

LOOK_MODES = ("viewport", "camera", "angles", "frames")
LOOK_SHADING = ("solid", "material", "rendered", "wireframe", "xray")
LOOK_ANGLES = ("front", "back", "left", "right", "top", "three_quarter")

# Resetting preferences disables this add-on, which would end the connection.
_FACTORY_RESET = re.compile(r"\bread_factory_settings\b")
_FACTORY_RESET_MESSAGE = (
    "bpy.ops.wm.read_factory_settings() is refused: it resets Blender's preferences, which disables "
    "this add-on and closes the connection. For an empty scene use "
    "bpy.ops.wm.read_homefile(use_empty=True)."
)


class ToolError(Exception):
    """A problem to report to the client as it is, without a traceback."""


def _text(text):
    return {"type": "text", "text": text}


def _report(result):
    """Pass on text, turn facts into JSON, and raise {"error": ...}."""
    if isinstance(result, str):
        return [_text(result)]
    if "error" in result:
        raise ToolError(json.dumps(result, indent=1) if len(result) > 1 else result["error"])
    return [_text(json.dumps(result, indent=1, default=str))]


@contextlib.contextmanager
def _viewport_context():
    """The context a script has when run from the 3D viewport. Timers run without one."""
    windows = bpy.context.window_manager.windows
    window = bpy.context.window or (windows[0] if windows else None)
    if window is None:
        yield
        return
    override = {"window": window}
    area = next((a for a in window.screen.areas if a.type == "VIEW_3D"), None)
    if area is not None:
        override["area"] = area
        override["region"] = next(r for r in area.regions if r.type == "WINDOW")
    with bpy.context.temp_override(**override):
        yield


def _filter_settings():
    """The user's folder if the filter is on, otherwise None."""
    preferences = bpy.context.preferences.addons[__package__].preferences
    return code_filter.configure(preferences.folder) if preferences.use_filter else None


def _get_scene_info(query=None, root=None, fields=None, limit=20):
    return _report(scene_info.summary(query, root, fields, limit))


def _get_object_info(name):
    return _report(scene_info.object_info(name))


def _execute_blender_code(code):
    if _FACTORY_RESET.search(code):
        raise ToolError(_FACTORY_RESET_MESSAGE)
    # Lets tracebacks quote the failing line.
    linecache.cache[_CODE_NAME] = (len(code), None, code.splitlines(keepends=True), _CODE_NAME)
    output = io.StringIO()
    error = None
    filtered = _filter_settings() is not None
    try:
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            if filtered:
                code_filter.run(code, _CODE_NAME)
            else:
                exec(compile(code, _CODE_NAME, "exec"), {"__name__": "__main__", "bpy": bpy})
    except SystemExit:
        output.write("\n[The script called sys.exit(); it stopped there.]")  # must not quit Blender
    except BaseException as exc:
        error = _traceback(exc)
    text = output.getvalue()
    if error:
        raise ToolError(f"{error}\nPrinted before the error:\n{text}" if text else error)
    return [_text(text or "Done, nothing was printed.")]


def _traceback(error):
    """The traceback without the add-on's own frames."""
    summary = traceback.TracebackException.from_exception(error)
    part = summary
    while part:
        part.stack = traceback.StackSummary.from_list(
            [f for f in part.stack if f.filename not in {__file__, code_filter.GUARD_FILE}])
        part = part.__cause__ or part.__context__
    return "".join(summary.format())


def _push_undo():
    # Refused in some modes, where Blender keeps its own undo.
    with contextlib.suppress(RuntimeError), _viewport_context():
        bpy.ops.ed.undo_push(message="Puppeteer")


def _check_view(view):
    if isinstance(view, str):
        if view not in LOOK_ANGLES:
            raise ToolError(f"Unknown view {view!r}. Use {', '.join(LOOK_ANGLES)} or an [x, y, z] direction.")
    elif len(view) != 3 or not any(view):
        raise ToolError(f"A view direction is three numbers, not all zero; got {view!r}.")


def _look(mode="viewport", shading=None, target=None, views=None, distance=None, frames=None,
          frame_count=6, view=None, image=None, max_size=768):
    if mode not in LOOK_MODES:
        raise ToolError(f"Unknown mode {mode!r}. Use {', '.join(LOOK_MODES)}.")
    if shading is not None and shading not in LOOK_SHADING:
        raise ToolError(f"Unknown shading {shading!r}. Use {', '.join(LOOK_SHADING)}.")
    for item in [*(views or []), *([view] if view not in (None, "camera") else [])]:
        _check_view(item)

    if image is not None and image not in bpy.data.images and _filter_settings():
        image = code_filter.check_path(image)
    handle, path = tempfile.mkstemp(suffix=".png", prefix="blender_puppeteer_")
    os.close(handle)
    try:
        info = look.capture({
            "mode": "image" if image is not None else mode, "shading": shading, "target": target,
            "views": views, "distance": distance, "frames": frames, "frame_count": frame_count,
            "view": view, "image": image, "max_size": max(200, min(int(max_size), 2000)), "filepath": path,
        })
        if "error" in info:
            raise ToolError(info["error"])
        with open(path, "rb") as file:
            data = file.read()
    finally:
        os.remove(path)
    return [
        {"type": "image", "data": base64.b64encode(data).decode("ascii"), "mimeType": "image/png"},
        _text(_caption(info)),
    ]


def _caption(info):
    mode = info["mode"]
    if mode == "image":
        width, height = info["original_size"]
        return f"Image '{info['image']}', {width}x{height}, shown at {info['width']}x{info['height']}."
    parts = []
    if mode == "viewport":
        parts.append("The user's viewport.")
    if mode == "camera":
        parts.append(f"Through camera '{info['camera']}'.")
    if mode == "angles":
        parts.append(f"Left to right, top to bottom: {', '.join(info['views'])}.")
    if mode == "frames":
        parts.append(f"Frames, left to right, top to bottom: {', '.join(map(str, info['frames']))}.")
    if mode != "viewport":
        size = " x ".join(f"{side:g}" for side in info["size"])
        parts.append(f"{info['targets']} objects, {size} m, centred at {info['center']}.")
    if "render" in info:
        parts.append(f"Quick {info['render']['engine']} render, {info['render']['seconds']:.1f} s.")
    return " ".join(parts)


def _bpy_api_lookup(query):
    return _report(bpy_reference.lookup(query))


def _describe_node_type(bl_idname, properties=None):
    return _report(bpy_reference.describe_node(bl_idname, properties))


def _export_scene(filepath, object_names=None, apply_modifiers=True):
    if _filter_settings():
        filepath = code_filter.check_path(filepath)
    if not os.path.isabs(filepath):
        raise ToolError("filepath must be an absolute path")
    extension = os.path.splitext(filepath)[1].lower()
    if extension not in {".glb", ".fbx", ".stl", ".obj"}:
        raise ToolError("filepath must end in .glb, .fbx, .stl or .obj")
    missing = [name for name in object_names or [] if name not in bpy.data.objects]
    if missing:
        raise ToolError("No object named " + ", ".join(missing))
    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")

    layer = bpy.context.view_layer
    selected, active = list(bpy.context.selected_objects), layer.objects.active
    only_named = bool(object_names)
    try:
        if only_named:
            for obj in selected:
                obj.select_set(False)
            for name in object_names:
                obj = bpy.data.objects[name]
                for part in (obj, *obj.children_recursive):
                    part.select_set(True)
        os.makedirs(os.path.dirname(filepath), exist_ok=True)
        if extension == ".glb":
            bpy.ops.export_scene.gltf(filepath=filepath, export_format="GLB", use_selection=only_named,
                                      use_active_scene=True, export_apply=apply_modifiers)
        elif extension == ".fbx":
            bpy.ops.export_scene.fbx(filepath=filepath, use_selection=only_named,
                                     use_mesh_modifiers=apply_modifiers, path_mode="COPY", embed_textures=True)
        elif extension == ".stl":
            bpy.ops.wm.stl_export(filepath=filepath, export_selected_objects=only_named,
                                  apply_modifiers=apply_modifiers)
        else:
            bpy.ops.wm.obj_export(filepath=filepath, export_selected_objects=only_named,
                                  apply_modifiers=apply_modifiers)
    finally:
        if only_named:
            for obj in list(bpy.context.selected_objects):
                obj.select_set(False)
            for obj in selected:
                obj.select_set(True)
            layer.objects.active = active
    return [_text(f"Exported {filepath}, {os.path.getsize(filepath)} bytes")]


def _string(description, **extra):
    return {"type": "string", "description": description, **extra}


def _strings(description, **extra):
    return {"type": "array", "items": {"type": "string", **extra}, "description": description}


_DIRECTION = {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}


def _tool(handler, title, description, properties, required=(), read_only=True):
    return handler, {
        "name": handler.__name__.removeprefix("_"),
        "title": title,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": properties,
            "required": list(required),
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": read_only, "destructiveHint": not read_only, "openWorldHint": False},
    }


_TOOLS = [
    _tool(
        _execute_blender_code, "Run Python in Blender",
        "Run Python in the user's open Blender (bpy, bmesh, mathutils, numpy). By default limited to the "
        "scene and files in one folder. Returns what it prints; on an error, the traceback. Each call is one undo step. Variables do not carry over between calls.",
        {"code": _string("The Python code")}, ["code"], read_only=False),
    _tool(
        _get_scene_info, "Scene info",
        "Facts about the scene as text: object counts, selection and mode, then one line per object. "
        "Top-level objects by default; root lists one object's hierarchy, query filters all objects by name.",
        {
            "query": _string("Only objects whose name contains this"),
            "root": _string("List this object and everything under it"),
            "fields": _strings(
                "What to show per object. Default: location, size, children, hidden. size is the world "
                "bounding box, ground says whether it touches z=0, details counts faces or bones, topology "
                "reports quads, tris, ngons and non-manifold edges, weights checks skinning, settings adds "
                "a line on engine, frames, resolution and camera.",
                enum=list(scene_info.FIELDS)),
            "limit": {"type": "integer", "description": "Most objects to list", "default": 20},
        }),
    _tool(
        _get_object_info, "Object info",
        "One object in detail: transform, dimensions, world bounding box, parent, collections, materials, "
        "modifiers, mesh counts.",
        {"name": _string("Exact object name")}, ["name"]),
    _tool(
        _look, "Look at the scene",
        "See the scene as one image. mode: viewport (what the user sees), camera (through the scene "
        "camera), angles (the target from several sides, framed automatically), frames (a strip over the "
        "animation). shading defaults to the viewport's own; rendered makes a quick real render with the "
        "scene's engine, the others are instant. Everything changed for the picture is restored.",
        {
            "mode": _string("Where to look from", enum=list(LOOK_MODES), default="viewport"),
            "shading": _string("wireframe shows edges over the surface, xray shows bones through it",
                               enum=list(LOOK_SHADING)),
            "target": _strings("angles, frames: objects to frame, with their children. Default: all visible"),
            "views": {
                "type": "array", "maxItems": 6,
                "items": {"anyOf": [{"type": "string", "enum": list(LOOK_ANGLES)}, _DIRECTION]},
                "description": "angles: named sides or [x, y, z] directions from the target to the eye. "
                               "Default: front, right, top, three_quarter",
            },
            "distance": {"type": "number", "description": "angles, frames: metres from the target to the eye"},
            "frames": {"type": "array", "items": {"type": "integer"}, "maxItems": 12,
                       "description": "frames: exact frame numbers"},
            "frame_count": {"type": "integer", "minimum": 2, "maximum": 12, "default": 6,
                            "description": "frames: how many to sample"},
            "view": {"anyOf": [{"type": "string", "enum": ["camera", *LOOK_ANGLES]}, _DIRECTION],
                     "description": "frames: where to look from. Default: the viewport"},
            "image": _string('Show this image instead of the scene: "Render Result", an image in the file, '
                             "or a file path"),
            "max_size": {"type": "integer", "minimum": 200, "maximum": 2000, "default": 768,
                         "description": "Longest side in pixels"},
        }),
    _tool(
        _bpy_api_lookup, "Look up bpy",
        "What this Blender's Python API really has. Accepts a type (Object), a member (Object.ray_cast, "
        "RenderSettings.engine) or an operator (bpy.ops.mesh.primitive_cube_add). A type lists its members; "
        "a member or operator gives types, enum values, defaults and descriptions.",
        {"query": _string("What to look up")}, ["query"]),
    _tool(
        _describe_node_type, "Describe a node",
        "A node type's properties and its sockets with their indexes and names, for the mode you will use.",
        {
            "bl_idname": _string("For example ShaderNodeMix"),
            "properties": {"type": "object",
                           "description": 'Set these first, since modes change sockets, e.g. {"data_type": "RGBA"}'},
        }, ["bl_idname"]),
    _tool(
        _export_scene, "Export",
        "Export the scene, or the named objects with their children, to a .glb, .fbx, .stl or .obj file.",
        {
            "filepath": _string("Path in the user's folder; the extension picks the format"),
            "object_names": _strings("Only these objects. Default: the whole scene"),
            "apply_modifiers": {"type": "boolean", "default": True},
        }, ["filepath"], read_only=False),
]

_HANDLERS = {definition["name"]: handler for handler, definition in _TOOLS}
DEFINITIONS = [definition for _, definition in _TOOLS]


def _run(name, arguments):
    handler = _HANDLERS[name]
    try:
        inspect.signature(handler).bind(**arguments)
    except TypeError as exc:
        return text_result(f"Wrong arguments for {name}: {exc}", is_error=True)
    try:
        with _viewport_context():
            content = handler(**arguments)
        return {"content": content, "isError": False}
    except (ToolError, code_filter.Refused) as exc:
        return text_result(str(exc), is_error=True)
    except Exception:
        return text_result(traceback.format_exc(), is_error=True)
    finally:
        if handler is _execute_blender_code:
            _push_undo()


def call(name, arguments):
    """Queue a tool call; safe from any thread."""
    return main_thread.submit(lambda: _run(name, arguments))
