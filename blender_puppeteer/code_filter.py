# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs a client's Python with access to the Blender scene only.

Three layers:
- The code is parsed and rewritten: names that lead into Python's internals are refused, and
  attribute access that could reach files, preferences or other code goes through a check.
- It sees chosen parts of chosen modules, and operators from a list, never the real modules.
- While it runs, an audit hook stops writes outside the folder, new processes and connections.

Python was not made to be locked in, so this is a strong barrier, not a perfect one.
"""

import ast
import builtins
import importlib
import os
import re
import string
import sys
import tempfile
import threading
import traceback
import types
from pathlib import Path

import bpy
import mathutils

GUARD_FILE = __file__
_MAIN = "__main__"

_folder = None  # set by configure()
_write_roots = ()


class Refused(PermissionError):
    """The filter stopped the code."""


def _refuse(what, instead=""):
    raise Refused(f"The code filter does not allow {what}.{' ' + instead if instead else ''}")


# --- Files ----------------------------------------------------------------------------------------

def default_folder():
    return str(Path.home() / "Blender Puppeteer")


def configure(folder):
    """Choose the only folder code may use, and create it."""
    global _folder, _write_roots
    _folder = os.path.realpath(bpy.path.abspath(folder or default_folder()))
    os.makedirs(_folder, exist_ok=True)
    # Found here because the audit hook may run while tempfile holds its lock.
    _write_roots = (_folder, *(os.path.realpath(root) for root in (tempfile.gettempdir(), bpy.app.tempdir)))
    return _folder


def _exact(text, what="a path"):
    # A subclass of str could answer the checks differently than Blender reads it.
    if isinstance(text, os.PathLike) or not isinstance(text, str):
        raise TypeError(f"{what} must be a string")
    return str.__str__(text)


def _inside(path, root):
    try:
        return os.path.commonpath([os.path.normcase(path), os.path.normcase(root)]) == os.path.normcase(root)
    except ValueError:  # another drive
        return False


def check_path(path):
    """The absolute form of `path`, or Refused. Relative paths start in the folder."""
    path = _exact(path)
    if any(c in path for c in '\0\n\r"{}') or path.startswith(("\\\\?", "\\\\.", "//?", "//./")):
        _refuse(f"the path {path!r}")
    full = os.path.join(_folder, bpy.path.abspath(path))
    real = os.path.realpath(full)
    if ":" in os.path.splitdrive(real)[1] or not _inside(real, _folder):
        _refuse(f"files outside {_folder}, such as {path!r}",
                "Use a path in that folder; relative paths start there. The user can choose another folder "
                "in the Puppeteer panel.")
    return real + os.sep if path.endswith(("/", "\\")) else real


def _check_file_name(name):
    name = _exact(name, "a file name")
    if any(c in name for c in '/\\:\0{}') or name == "..":
        _refuse(f"the file name {name!r}", "Give a name without folders.")
    return name


class _File:
    """An open file without the way back to the class that opens any file."""
    __slots__ = ("close", "flush", "read", "readline", "readlines", "seek", "tell", "write", "writelines")

    def __init__(self, file):
        for name in self.__slots__:
            setattr(self, name, getattr(file, name))

    def __enter__(self):
        return self

    def __exit__(self, *_error):
        self.close()

    def __iter__(self):
        return iter(self.readline, type(self.read(0))())


def _open(file, mode="r", buffering=-1, encoding=None, errors=None, newline=None):
    if encoding is None and "b" not in mode:
        encoding = "utf-8"
    return _File(open(check_path(file), mode, buffering, encoding, errors, newline))


# --- What the code may import ---------------------------------------------------------------------

class _Module:
    """Chosen names of a module. Everything else in it stays out of reach."""
    __slots__ = ("_label", "_names", "_find")

    def __init__(self, label, names, find=None):
        self._label, self._names, self._find = label, names, find

    def __getattr__(self, name):
        if name == "__all__":
            return [n for n in self._names if not n.startswith("_")]
        if name in self._names:
            return self._names[name]
        if name.startswith("__"):
            raise AttributeError(name)
        if self._find:
            return self._find(name)
        _refuse(f"{self._label}.{name}")

    def __dir__(self):
        return list(self._names)

    def __repr__(self):
        return f"<{self._label}, filtered>"


def _pick(label, module, names, **more):
    names = names.split() if isinstance(names, str) else names
    return _Module(label, {**{n: getattr(module, n) for n in names if hasattr(module, n)}, **more})


def _public(module):
    """All public names except modules."""
    return [n for n in dir(module) if not n.startswith("_") and not isinstance(getattr(module, n), types.ModuleType)]


def _own(module):
    """Public functions and classes defined in this very module."""
    return [n for n in _public(module) if getattr(getattr(module, n), "__module__", None) == module.__name__]


_NUMPY = """
all allclose amax amin any append apply_along_axis arange argmax argmin argpartition argsort argwhere around array
array_equal array_split asarray ascontiguousarray atleast_1d atleast_2d atleast_3d average bincount block bool_
broadcast_arrays broadcast_to clip column_stack concatenate convolve copy corrcoef count_nonzero cov cross cumprod
cumsum deg2rad degrees delete diag diagonal diff digitize dot dstack dtype e ediff1d einsum empty empty_like expand_dims
eye fill_diagonal finfo flatnonzero flip fliplr flipud float16 float32 float64 frombuffer full full_like geomspace
gradient histogram histogram2d hsplit hstack identity iinfo in1d indices inf inner insert int8 int16 int32 int64
integer interp intersect1d isclose isin isscalar issubdtype kron lexsort linspace logspace mask_indices max mean median
meshgrid min moveaxis nan nan_to_num nanargmax nanargmin nanmax nanmean nanmin nanstd nansum ndarray ndenumerate ndim
ndindex newaxis nonzero number ones ones_like outer pad partition percentile pi piecewise place poly1d polyfit polyval
prod ptp putmask quantile rad2deg ravel ravel_multi_index repeat reshape resize roll rollaxis rot90 round searchsorted
select setdiff1d setxor1d shape sign sinc size sort split sqrt squeeze stack std sum swapaxes take take_along_axis
tensordot tile trace transpose trapezoid tri tril tril_indices triu triu_indices uint8 uint16 uint32 uint64 union1d
unique unravel_index unwrap vander var vdot vsplit vstack where zeros zeros_like
"""


def _numpy():
    import numpy
    ufuncs = [n for n in _public(numpy) if isinstance(getattr(numpy, n), numpy.ufunc)]
    return _pick("numpy", numpy, [*_NUMPY.split(), *ufuncs],
                 linalg=_pick("numpy.linalg", numpy.linalg,
                              "cholesky cond det eig eigh eigvals eigvalsh inv lstsq matrix_power matrix_rank norm pinv "
                              "qr slogdet solve svd"),
                 random=_pick("numpy.random", numpy.random,
                              "choice default_rng exponential gamma lognormal multivariate_normal normal permutation "
                              "poisson rand randint randn random random_sample seed shuffle standard_normal triangular "
                              "uniform vonmises"),
                 fft=_pick("numpy.fft", numpy.fft, "fft fft2 fftfreq fftshift ifft ifft2 irfft rfft rfftfreq"))


def _os():
    def listdir(path="."):
        return os.listdir(check_path(path))

    def makedirs(name, exist_ok=False):
        os.makedirs(check_path(name), exist_ok=exist_ok)

    def checked(function):
        return lambda path: function(check_path(path))

    pure = _pick("os.path", os.path, "basename commonprefix dirname isabs join normpath sep split splitdrive splitext",
                 abspath=check_path,
                 **{n: checked(getattr(os.path, n)) for n in ("exists", "getmtime", "getsize", "isdir", "isfile")})
    return _Module("os", {"path": pure, "sep": os.sep, "listdir": listdir, "makedirs": makedirs,
                          "mkdir": lambda path: os.mkdir(check_path(path)), "getcwd": lambda: _folder})


def _wraps(wrapped):
    def decorate(wrapper):
        if type(wrapper) is types.FunctionType and type(wrapped) is types.FunctionType:
            wrapper.__name__, wrapper.__doc__ = wrapped.__name__, wrapped.__doc__
        return wrapper
    return decorate


def _bmesh():
    import bmesh
    return _pick("bmesh", bmesh, "from_edit_mesh new update_edit_mesh ops",
                 types=_pick("bmesh.types", bmesh.types, _public(bmesh.types)),
                 utils=_pick("bmesh.utils", bmesh.utils, _public(bmesh.utils)),
                 geometry=_pick("bmesh.geometry", bmesh.geometry, _public(bmesh.geometry)))


def _mathutils():
    import mathutils
    import mathutils.bvhtree
    import mathutils.geometry
    import mathutils.interpolate
    import mathutils.kdtree
    import mathutils.noise
    parts = {n: _pick(f"mathutils.{n}", getattr(mathutils, n), _public(getattr(mathutils, n)))
             for n in ("bvhtree", "geometry", "interpolate", "kdtree", "noise")}
    return _pick("mathutils", mathutils, "Color Euler Matrix Quaternion Vector", **parts)


def _bpy_extras():
    from bpy_extras import anim_utils, mesh_utils, object_utils, view3d_utils
    parts = {"anim_utils": anim_utils, "mesh_utils": mesh_utils, "object_utils": object_utils,
             "view3d_utils": view3d_utils}
    return _Module("bpy_extras", {n: _pick(f"bpy_extras.{n}", module, [
        k for k in _own(module) if not (isinstance(getattr(module, k), type) and issubclass(
            getattr(module, k), bpy.types.Operator))]) for n, module in parts.items()})


def _load(name):
    """The filtered top-level module, or None if it is not on the list."""
    import __future__
    import base64
    import bisect
    import collections
    import colorsys
    import datetime
    import functools
    import heapq
    import itertools
    import json
    import math
    import operator
    import random
    import statistics
    import struct
    import time
    import typing
    simple = {
        "__future__": lambda: _pick(name, __future__, "annotations"),
        "ast": lambda: _pick(name, ast, "literal_eval"),
        "base64": lambda: _pick(name, base64, "b64decode b64encode"),
        "bisect": lambda: _pick(name, bisect, _public(bisect)),
        "collections": lambda: _pick(name, collections, "ChainMap Counter OrderedDict defaultdict deque namedtuple"),
        "colorsys": lambda: _pick(name, colorsys, _public(colorsys)),
        "datetime": lambda: _pick(name, datetime, "date datetime time timedelta timezone"),
        "functools": lambda: _pick(name, functools, "cache cmp_to_key lru_cache partial reduce", wraps=_wraps),
        "heapq": lambda: _pick(name, heapq, "heapify heappop heappush heappushpop heapreplace merge nlargest nsmallest"),
        "itertools": lambda: _pick(name, itertools, _public(itertools)),
        "json": lambda: _pick(name, json, "dump dumps load loads JSONDecodeError"),
        "math": lambda: _pick(name, math, _public(math)),
        "operator": lambda: _pick(name, operator, "add and_ eq floordiv ge gt itemgetter le lt mod mul ne neg not_ or_ "
                                                  "pow sub truediv xor"),
        "random": lambda: _pick(name, random, "Random betavariate choice choices expovariate gammavariate gauss "
                                              "lognormvariate normalvariate paretovariate randint random randrange "
                                              "sample seed shuffle triangular uniform vonmisesvariate weibullvariate"),
        "re": lambda: _pick(name, re, "A I IGNORECASE M MULTILINE S DOTALL VERBOSE X compile error escape findall "
                                      "finditer fullmatch match search split sub subn"),
        "statistics": lambda: _pick(name, statistics, "fmean mean median mode pstdev pvariance quantiles stdev variance"),
        "string": lambda: _pick(name, string, "ascii_letters ascii_lowercase ascii_uppercase digits hexdigits "
                                              "punctuation whitespace"),
        "struct": lambda: _pick(name, struct, "calcsize pack unpack unpack_from iter_unpack error"),
        "sys": lambda: _pick(name, sys, "exit float_info maxsize version version_info"),
        "time": lambda: _pick(name, time, "gmtime localtime monotonic perf_counter process_time sleep strftime time"),
        "traceback": lambda: _Module(name, {"print_exc": lambda: print(traceback.format_exc()),
                                            "format_exc": lambda: traceback.format_exc()}),
        "typing": lambda: _pick(name, typing, "Any Callable Dict Iterable Iterator List Literal Optional Sequence Set "
                                              "Tuple Union"),
        "bmesh": _bmesh, "bpy": _bpy, "bpy_extras": _bpy_extras, "mathutils": _mathutils, "numpy": _numpy, "os": _os,
    }
    return simple[name]() if name in simple else None


_modules = {}


def _import(name, _globals=None, _locals=None, fromlist=(), level=0):
    name = _exact(name, "a module name")
    if type(fromlist) is list:
        # Python's and Blender's own C code, for example before a warning. An import statement passes
        # a tuple. The caller takes the module from sys.modules, so nothing is returned here.
        return importlib.import_module(name) and None
    top, *rest = name.split(".")
    if top not in _modules:
        module = None if level else _load(top)
        if module is None:
            _refuse(f"importing {name}", "It covers the scene and common maths modules, not files, network or programs.")
        _modules[top] = module
    leaf = _modules[top]
    for part in rest:
        leaf = getattr(leaf, part)
    return leaf if fromlist else _modules[top]


# --- bpy ------------------------------------------------------------------------------------------

_NO_CLASSES = ("AddonPreferences", "AssetShelf", "FileHandler", "Gizmo", "GizmoGroup", "Header", "KeyingSetInfo",
               "Macro", "Menu", "Operator", "Panel", "Preferences", "RenderEngine", "UILayout", "UIList")


def _is_closed_class(cls):
    return issubclass(cls, tuple(getattr(bpy.types, n) for n in _NO_CLASSES if hasattr(bpy.types, n)))


def _bpy_type(name):
    cls = getattr(bpy.types, name)
    if isinstance(cls, type) and _is_closed_class(cls):
        _refuse(f"bpy.types.{name}", "Panels, operators and other add-on classes are outside the filter.")
    return cls


_timers = {}


def _timer_register(function, first_interval=0, persistent=False):
    def run():
        with active():
            interval = function()
        if interval is None:
            _timers.pop(id(function), None)
        return interval
    _timers[id(function)] = run, function
    bpy.app.timers.register(run, first_interval=first_interval, persistent=persistent)


def _timer_is_registered(function):
    return id(function) in _timers and bpy.app.timers.is_registered(_timers[id(function)][0])


def _timer_unregister(function):
    if not _timer_is_registered(function):
        raise ValueError("Error: function is not registered")
    bpy.app.timers.unregister(_timers.pop(id(function))[0])


def _bpy():
    timers = _Module("bpy.app.timers", {"register": _timer_register, "unregister": _timer_unregister,
                                        "is_registered": _timer_is_registered})
    return _Module("bpy", {
        "app": _pick("bpy.app", bpy.app, "background version version_string is_job_running", timers=timers),
        "context": bpy.context,
        "data": bpy.data,
        "ops": _Module("bpy.ops", {}, _operator_group),
        "path": _pick("bpy.path", bpy.path, "abspath basename clean_name display_name ensure_ext relpath"),
        "props": _pick("bpy.props", bpy.props, _public(bpy.props)),
        "types": _Module("bpy.types", {}, _bpy_type),
        "utils": _pick("bpy.utils", bpy.utils, "escape_identifier units"),
    })


# --- Operators ------------------------------------------------------------------------------------

# Groups whose operators written in C are allowed, minus the ones below.
_GROUPS = set("""
action anim armature boid cachefile camera clip cloth collection constraint curve curves dpaint fluid font geometry
gpencil graph grease_pencil image lattice marker mask material mball mesh nla node object paint paintcurve palette
particle pointcloud pose ptcache render rigidbody scene sculpt sculpt_curves sequencer sound surface texture transform uv
view3d world
""".split())
_REFUSED_OPERATORS = set("""
collection.export_all collection.exporter_add collection.exporter_export collection.exporter_move
collection.exporter_remove image.clipboard_copy image.clipboard_paste image.file_browse image.save
image.save_all_modified image.save_sequence node.add_import_node scene.freestyle_module_add
scene.freestyle_module_move scene.freestyle_module_remove sound.unpack image.unpack font.unlink
""".split())
_SINGLE_OPERATORS = set("""
ed.redo ed.undo ed.undo_push outliner.orphans_purge screen.animation_cancel screen.animation_play screen.frame_jump
screen.keyframe_jump screen.screenshot screen.screenshot_area wm.alembic_export wm.alembic_import wm.fbx_import
wm.grease_pencil_export_pdf wm.grease_pencil_export_svg wm.grease_pencil_import_svg wm.obj_export wm.obj_import
wm.ply_export wm.ply_import wm.read_homefile wm.redraw_timer wm.save_as_mainfile wm.save_mainfile wm.stl_export
wm.stl_import wm.usd_export wm.usd_import
""".split())
# Operators written in Python, by the module of Blender's own that defines them. Others, such as
# node.add_node and the presets, evaluate or write Python.
_PYTHON_OPERATORS = set("""
bl_operators.add_mesh_torus bl_operators.anim bl_operators.connect_to_output bl_operators.constraint
bl_operators.geometry_nodes bl_operators.grease_pencil bl_operators.image_as_planes bl_operators.mesh
bl_operators.object bl_operators.object_align bl_operators.object_quick_effects
bl_operators.object_randomize_transform bl_operators.rigidbody bl_operators.sequencer
bl_operators.uvcalc_follow_active bl_operators.uvcalc_lightmap bl_operators.uvcalc_transform
bl_operators.vertexpaint_dirt bl_operators.view3d bl_operators.world
io_anim_bvh io_curve_svg io_mesh_uv_layout io_scene_fbx io_scene_gltf2
""".split())
_REFUSED_PYTHON_OPERATORS = {"anim.keying_set_export"}

_PATH_SUBTYPES = {"FILE_PATH", "DIR_PATH"}
_PATH_NAMES = {"filepath", "directory", "relative_path", "output_filepath", "custom_directory"}
# They write files, read any file as text, or run code.
_REFUSED_NODES = re.compile(r"ShaderNodeScript|CompositorNodeOutputFile|GeometryNodeImport\w+")


def _check_node_type(value):
    if isinstance(value, str):
        value = str.__str__(value)
        if _REFUSED_NODES.fullmatch(value):
            _refuse(f"the node {value}", "It reads or writes files by itself.")
    return value


def _operator_allowed(path, operator):
    group = path.split(".")[0]
    cls = getattr(bpy.types, operator.idname(), None)
    module = getattr(cls, "__module__", "bpy.types")
    if module not in {"bpy.types", "bpy_types"}:
        source = getattr(sys.modules.get(module), "__file__", "") or ""
        own = any(_inside(source, os.path.realpath(root)) for root in bpy.utils.script_paths(user_pref=False)
                  if root.startswith(bpy.utils.resource_path("LOCAL")))
        return own and module in _PYTHON_OPERATORS and path not in _REFUSED_PYTHON_OPERATORS
    return path in _SINGLE_OPERATORS or (group in _GROUPS and path not in _REFUSED_OPERATORS)


def _check_operator_paths(path, properties, arguments):
    has_path = False
    for prop in properties:
        name = prop.identifier
        if prop.type == "STRING" and (prop.subtype in _PATH_SUBTYPES or name in _PATH_NAMES):
            has_path = True
            if name in arguments:
                arguments[name] = check_path(arguments[name])
        elif name == "filename" and name in arguments:
            arguments[name] = _check_file_name(arguments[name])
        elif name == "files" and name in arguments:
            arguments[name] = [{"name": _check_file_name(item["name"])} for item in arguments[name]]
    if path == "wm.save_mainfile" and "filepath" not in arguments:
        if not bpy.data.filepath or not _inside(os.path.realpath(bpy.data.filepath), _folder):
            _refuse("saving over the user's file", "Ask the user to press Ctrl+S, or save a copy with "
                    "bpy.ops.wm.save_as_mainfile(filepath='name.blend', copy=True).")
    elif path in {"render.render", "render.opengl"}:
        if arguments.get("write_still") or arguments.get("animation"):
            scene = bpy.data.scenes.get(arguments.get("scene", "")) or bpy.context.scene
            check_path(scene.render.filepath)
    elif path == "wm.read_homefile":
        if set(arguments) - {"use_empty"}:
            _refuse("bpy.ops.wm.read_homefile with these arguments", "Only use_empty is allowed.")
    elif has_path and not {"filepath", "directory"} & set(arguments) and path != "object.bake":
        # Without a path Blender reuses the last one, or opens a file browser.
        _refuse(f"bpy.ops.{path} without a path", "Pass filepath.")


class _Operator:
    __slots__ = ("_path", "_operator")

    def __init__(self, path, operator):
        self._path, self._operator = path, operator

    def __call__(self, *args, **kwargs):
        arguments = {_exact(name): _check_node_type(value) for name, value in kwargs.items()}
        _check_operator_paths(self._path, self._operator.get_rna_type().properties, arguments)
        return self._operator(*args, **arguments)

    def poll(self, *args):
        return self._operator.poll(*args)

    def idname(self):
        return self._operator.idname()

    def get_rna_type(self):
        return self._operator.get_rna_type()

    def __repr__(self):
        return f"<bpy.ops.{self._path}>"


def _operator_group(group):
    def find(name):
        path = f"{group}.{name}"
        operator = getattr(getattr(bpy.ops, group), name)
        try:
            operator.get_rna_type()
        except KeyError:
            raise AttributeError(f"bpy.ops.{path} does not exist") from None
        if not _operator_allowed(path, operator):
            _refuse(f"bpy.ops.{path}")
        return _Operator(path, operator)
    return _Module(f"bpy.ops.{group}", {}, find)


# --- Attributes -----------------------------------------------------------------------------------

_FRAME_NAMES = re.compile(r"(gi|cr|ag|tb|f|co)_(frame|code|yieldfrom|await|running|origin|suspended|next|back|globals|"
                          r"locals|builtins|lasti|lineno|trace|consts|names)|func_globals")
_READABLE_DUNDERS = {"__name__", "__qualname__", "__doc__", "__module__", "__class__", "__init__"}
_WRITABLE_DUNDERS = {"__slots__", "__doc__", "__hash__"}
_METHODS = {f"__{n}__" for n in """
abs add and bool call contains delitem divmod enter eq exit float floordiv format ge getitem gt hash iadd imul index init
int invert isub iter itruediv le len lshift lt matmul mod mul ne neg next or pos pow radd repr reversed rmul rshift
rsub rtruediv setitem str sub truediv xor
""".split()}

# On Blender's data: ways to preferences, the keymap, the clipboard, or code that runs unfiltered.
_CLOSED = {
    "active_operator", "as_module", "bl_rna_get_subclass", "bl_rna_get_subclass_py", "clipboard", "custom_bytecode",
    "custom_filepath", "custom_shader", "debug_relations_graphviz", "debug_stats_gnuplot", "event_simulate",
    "exporters", "file_output_items", "file_path_foreach", "file_path_map", "file_slots", "full_python", "keyconfigs",
    "keymaps", "layer_slots", "libraries", "modules", "operator_properties_last", "operators", "piemenu_begin__internal",
    "popmenu_begin__internal", "popover", "popover_begin__internal", "popup_menu", "popup_menu_pie", "preferences",
    "status_text_set", "status_text_set_internal", "temp_data", "unpack", "use_module",
}
_CLOSED_WRITES = {"bytecode", "script"}
_CLOSED_WORD = re.compile(rf"\b({'|'.join(sorted(_CLOSED))})\b|__")
_CLOSED_ARRAY = {"cffi", "ctypes", "dump", "tofile"}
_PATH_PROPERTIES = {"bake_directory", "cache_directory", "directory", "filepath", "filepath_raw", "image_output_path",
                    "proxy_dir"}
_NAME_PROPERTIES = {"file_name", "filename"}
_PATH_METHODS = {"append", "load", "load_from_file", "new", "new_image", "new_movie", "new_sound", "save", "save_render"}
_WATCHED = {*_CLOSED, *_CLOSED_ARRAY, *_PATH_METHODS, "__class__", "__init__", "copy", "format", "format_map", "obj",
            "path_resolve", "reload"}
_WATCHED_WRITES = {*_CLOSED, *_CLOSED_WRITES, *_PATH_PROPERTIES, *_NAME_PROPERTIES, "expression"}

_DRIVER_FUNCTIONS = set("""
abs acos asin atan atan2 bool ceil clamp cos cosh degrees exp fabs float floor fmod hypot int lerp log log10 max min pow
radians round sin sinh smoothstep sqrt tan tanh trunc
""".split())
_DRIVER_NODES = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp, ast.Call, ast.Name,
                 ast.Constant, ast.operator, ast.unaryop, ast.boolop, ast.cmpop, ast.expr_context)

_PREFERENCE_TYPES = re.compile(r"Preferences|Theme|UserExtension|UserAsset|Addon|KeyMap|KeyConfig|ScriptDirector|"
                               r"PathCompare|StudioLight")
_BASIC_TYPES = {bool, bytearray, bytes, complex, dict, float, frozenset, int, list, object, range, set, slice, str,
                tuple, type(None), enumerate, filter, map, reversed, zip}


_MATH_TYPES = (mathutils.Color, mathutils.Euler, mathutils.Matrix, mathutils.Quaternion, mathutils.Vector)


def _is_maths(cls):
    return (issubclass(cls, _MATH_TYPES) or cls.__name__.startswith("BM")
            or cls.__module__.split(".")[0] in {"mathutils", "bmesh", "numpy", "collections"})


def _is_own_class(cls):
    """Defined by filtered code, with nothing of Blender's or Python's behind it."""
    return cls.__module__ == _MAIN and all(base.__module__ in {_MAIN, "builtins"} for base in cls.__mro__)


def _is_blender(value):
    return isinstance(value, (bpy.types.bpy_struct, bpy.types.bpy_prop_collection))


def _check_name(name):
    if name.startswith("__") and name not in _READABLE_DUNDERS or _FRAME_NAMES.fullmatch(name):
        _refuse(f"the attribute {name}")


def _type(value, *more):
    if more:
        _refuse("type() with three arguments", "Use a class statement.")
    cls = type(value)
    if (cls in _BASIC_TYPES or cls.__module__ == _MAIN or issubclass(cls, BaseException)
            or _is_maths(cls) or _is_blender(value) and not _is_closed_class(cls)):
        return cls
    _refuse(f"the type of a {cls.__name__}")


def _checked_format(text, name):
    if re.search(r"[.\[]\s*_", text) or _FRAME_NAMES.search(text):
        _refuse("private attributes in a format string")
    return getattr(text, name)


def _path_method(owner, name):
    """The method, with its path arguments checked, or None if it takes no path."""
    rna = getattr(owner, "bl_rna", None)
    function = rna.functions.get(name) if rna else None
    if function is None:
        return None
    parameters = [p for p in function.parameters if not p.is_output]
    paths = {p.identifier for p in parameters if p.type == "STRING" and (
        p.subtype in _PATH_SUBTYPES or p.identifier in _PATH_NAMES)}
    names = {p.identifier for p in parameters if p.type == "STRING" and p.identifier == "filename"}
    is_nodes = rna.identifier.endswith("Nodes") and name == "new"
    if not (paths or names or is_nodes):
        return None
    order = [p.identifier for p in parameters]
    method = getattr(owner, name)

    def call(*args, **kwargs):
        arguments = {**dict(zip(order, args)), **{_exact(key): value for key, value in kwargs.items()}}
        if len(args) > len(order):
            return method(*args, **kwargs)  # raises Blender's own error
        for key in paths & set(arguments):
            arguments[key] = check_path(arguments[key])
        for key in names & set(arguments):
            arguments[key] = _check_file_name(arguments[key])
        if is_nodes:
            arguments = {key: _check_node_type(value) for key, value in arguments.items()}
        if rna.identifier == "Image" and name == "save" and "filepath" not in arguments and owner.filepath_raw:
            check_path(bpy.path.abspath(owner.filepath_raw, library=owner.library))
        # Blender wants required arguments by position.
        positional = []
        for key in order:
            if key not in arguments:
                break
            positional.append(arguments.pop(key))
        required = sum(p.is_required for p in parameters)
        rest = dict(zip(order[required:], positional[required:]))
        return method(*positional[:required], **rest, **arguments)
    return call


def _path_resolve(owner):
    def path_resolve(path, coerce=True):
        path = _exact(path)
        if _CLOSED_WORD.search(path):
            _refuse(f"the data path {path!r}")
        return owner.path_resolve(path, coerce)
    return path_resolve


def _get(owner, name):
    """Read a watched attribute."""
    cls = type(owner)
    if cls is _Module:
        if name.startswith("_"):
            _refuse(f"the attribute {name}")
        return getattr(owner, name)
    if name == "__class__":
        return _type(owner)
    if name == "obj" and isinstance(owner, BaseException):
        _refuse("the attribute obj of an exception")
    if isinstance(owner, str) and name in {"format", "format_map"}:
        return _checked_format(str.__str__(owner), name)
    if _is_own_class(cls):
        return getattr(owner, name)
    if cls is super:
        if name == "__init__" or name.startswith("_") is False and name not in _WATCHED:
            return getattr(owner, name)
        _refuse(f"super().{name}")
    if isinstance(owner, type):
        if not _is_own_class(owner) and (name in _WATCHED or name.startswith("_") and name not in _READABLE_DUNDERS):
            _refuse(f"{owner.__name__}.{name}")
        if name in {"format", "format_map"} and issubclass(owner, str):
            _refuse(f"{owner.__name__}.{name}")
        return getattr(owner, name)
    if name == "__init__":
        _refuse("the attribute __init__")
    if name.startswith("_") and name not in _READABLE_DUNDERS:
        if isinstance(owner, tuple) or _is_blender(owner) and not hasattr(cls, name):
            return getattr(owner, name)
        _refuse(f"the private attribute {name}")
    if _is_blender(owner):
        if name in _CLOSED:
            _refuse(f"{cls.__name__}.{name}")
        if name == "path_resolve":
            return _path_resolve(owner)
        if name == "copy" and isinstance(owner, bpy.types.Context):
            _refuse("Context.copy", "Use bpy.context.temp_override.")
        if name == "reload" and isinstance(owner, bpy.types.Library):
            _refuse("Library.reload")
        if name in _PATH_METHODS:
            return _path_method(owner, name) or getattr(owner, name)
    elif name in _CLOSED_ARRAY and cls.__module__.split(".")[0] == "numpy":
        _refuse(f"{cls.__name__}.{name}")
    return getattr(owner, name)


def _is_watched(name):
    return name in _WATCHED or name.startswith("_")


def _getattr(owner, name, *default):
    name = _exact(name, "attribute name")
    _check_name(name)
    try:
        return _get(owner, name) if _is_watched(name) else getattr(owner, name)
    except AttributeError:
        if default:
            return default[0]
        raise


def _hasattr(owner, name):
    try:
        _getattr(owner, name)
    except (AttributeError, Refused):
        return False
    return True


def _check_driver(expression):
    expression = _exact(expression, "expression")
    try:
        nodes = list(ast.walk(ast.parse(expression.strip(), mode="eval")))
    except SyntaxError:
        nodes = [None]
    for node in nodes:
        if (not isinstance(node, _DRIVER_NODES)
                or isinstance(node, ast.Name) and node.id.startswith("_")
                or isinstance(node, ast.Constant) and not isinstance(node.value, (int, float))
                or isinstance(node, ast.Call) and not (
                    isinstance(node.func, ast.Name) and node.func.id in _DRIVER_FUNCTIONS and not node.keywords)):
            _refuse(f"the driver expression {expression!r}", "Use variables, numbers and maths functions.")
    return expression


def _check_owner(owner, name):
    """Refuse to change anything but scene data and the code's own objects."""
    cls = type(owner)
    if cls is dict or _is_own_class(cls) or cls.__module__ == _MAIN:
        return
    if isinstance(owner, type):
        # New properties on Blender's types are fine, replacing what is there is not.
        if _is_own_class(owner) or isinstance(vars(owner).get(name), bpy.props._PropertyDeferred):
            return
        if (issubclass(owner, bpy.types.bpy_struct) and not _is_closed_class(owner) and not hasattr(owner, name)
                and name not in owner.bl_rna.properties and name not in owner.bl_rna.functions):
            return
        _refuse(f"changing {owner.__name__}.{name}")
    if _is_blender(owner):
        if _PREFERENCE_TYPES.match(cls.__name__) or _is_closed_class(cls):
            _refuse(f"changing {cls.__name__}.{name}")
        return
    if cls is types.FunctionType or _is_maths(cls) or isinstance(owner, BaseException):
        return
    _refuse(f"changing {cls.__name__}.{name}")


class _Writer:
    """Stands in for `owner` on the left side of an assignment to a watched name."""
    __slots__ = ("_owner",)

    def __init__(self, owner):
        object.__setattr__(self, "_owner", owner)

    def __getattribute__(self, name):
        return _getattr(object.__getattribute__(self, "_owner"), name)

    def __setattr__(self, name, value):
        _setattr(object.__getattribute__(self, "_owner"), name, value)

    def __delattr__(self, name):
        _delattr(object.__getattribute__(self, "_owner"), name)


def _setattr(owner, name, value):
    name = _exact(name, "attribute name")
    if name.startswith("__") or _FRAME_NAMES.fullmatch(name):
        _refuse(f"setting the attribute {name}")
    _check_owner(owner, name)
    if _is_blender(owner):
        if name in _CLOSED or name in _CLOSED_WRITES:
            _refuse(f"changing {type(owner).__name__}.{name}")
        if name in _PATH_PROPERTIES and value:
            value = check_path(value)
        elif name in _NAME_PROPERTIES:
            value = _check_file_name(value)
        elif name == "expression":
            value = _check_driver(value)
    setattr(owner, name, value)


def _delattr(owner, name):
    name = _exact(name, "attribute name")
    if name.startswith("__"):
        _refuse(f"deleting the attribute {name}")
    _check_owner(owner, name)
    delattr(owner, name)


def _target(owner, name):
    if name in _WATCHED_WRITES:
        return _Writer(owner)
    _check_owner(owner, name)
    return owner


# --- Rewriting ------------------------------------------------------------------------------------

_GET, _TARGET = "__puppeteer_get__", "__puppeteer_target__"


class _Rewriter(ast.NodeTransformer):
    def __init__(self):
        self.problems = []

    def _refuse(self, node, what):
        self.problems.append(f"line {getattr(node, 'lineno', '?')}: {what}")

    def _call(self, node, function, owner):
        return ast.copy_location(ast.Call(ast.Name(function, ast.Load()), [owner, ast.Constant(node.attr)], []), node)

    def visit(self, node):
        # Every place where Python keeps an identifier.
        for field, value in ast.iter_fields(node):
            if isinstance(node, ast.Constant) or field in {"type_comment", "kind", "attr"}:
                continue
            for name in value if isinstance(value, list) else [value]:
                if isinstance(name, str) and name.startswith("__") and not self._allowed(node, field, name):
                    self._refuse(node, f"the name {name}")
        return super().visit(node)

    @staticmethod
    def _allowed(node, field, name):
        if isinstance(node, ast.Name):
            return name in _WRITABLE_DUNDERS or name == "__name__" and isinstance(node.ctx, ast.Load)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return field == "name" and name in _METHODS
        return isinstance(node, ast.ImportFrom) and field == "module" and name == "__future__"

    def visit_MatchClass(self, node):
        for name in node.kwd_attrs:
            if name.startswith("_") or name in _WATCHED or _FRAME_NAMES.fullmatch(name):
                self._refuse(node, f"the attribute {name} in a pattern")
        return self.generic_visit(node)

    def visit_Attribute(self, node):
        name = node.attr
        reading = isinstance(node.ctx, ast.Load)
        if name.startswith("__") and not (reading and name in _READABLE_DUNDERS) or _FRAME_NAMES.fullmatch(name):
            self._refuse(node, f"the attribute {name}")
        owner = self.visit(node.value)
        if reading:
            if _is_watched(name) and name not in {"__name__", "__doc__", "__qualname__", "__module__"}:
                return self._call(node, _GET, owner)
            node.value = owner
            return node
        node.value = self._call(node, _TARGET, owner)
        return node


def _compile(source, name, mode):
    tree = ast.parse(source, name, mode)
    rewriter = _Rewriter()
    tree = rewriter.visit(tree)
    if rewriter.problems:
        raise Refused("The code filter does not allow:\n" + "\n".join(dict.fromkeys(rewriter.problems)))
    return compile(ast.fix_missing_locations(tree), name, mode, dont_inherit=True)


def _run(source, values, mode):
    """Run source that filtered code made itself, with the same limits."""
    source = _exact(source, "code")
    # The namespace stays hidden: with it, the code could replace the checks.
    namespace = _namespace({k: v for k, v in (values or {}).items() if type(k) is str and not k.startswith("__")})
    result = (exec if mode == "exec" else eval)(_compile(source, "<string>", mode), namespace)
    if values is not None:
        values.update({k: v for k, v in namespace.items() if not k.startswith("__")})
    return result


def _check_source(source, _filename="", mode="exec", *_options, **_more):
    """compile(): exec and eval take the checked source."""
    source = _exact(source, "code")
    _compile(source, "<string>", mode)
    return source


def _exec(source, values=None):
    _run(source, values, "exec")


def _eval(source, values=None):
    return _run(source, values, "eval")


_BUILTINS = {n: getattr(builtins, n) for n in """
abs all any ascii bin bool bytearray bytes callable chr classmethod complex dict dir divmod enumerate filter float format
frozenset hash hex id int isinstance issubclass iter len list map max min next object oct ord pow print property range
repr reversed round set slice sorted staticmethod str sum super tuple zip
True False None Ellipsis NotImplemented __build_class__
""".split()}
_BUILTINS |= {n: v for n, v in vars(builtins).items() if isinstance(v, type) and issubclass(v, BaseException)}
_BUILTINS |= {
    "__import__": _import, "compile": _check_source, "delattr": _delattr, "eval": _eval, "exec": _exec, "getattr": _getattr, "hasattr": _hasattr,
    "open": _open, "setattr": _setattr, "type": _type, _GET: _get, _TARGET: _target,
}


def _namespace(values):
    return {**values, "__name__": _MAIN, "__builtins__": dict(_BUILTINS)}


def run(code, name):
    """Run a client's code. Raises Refused, or whatever the code raises."""
    compiled = _compile(code, name, "exec")
    with active():
        exec(compiled, {**_namespace({}), "bpy": _import("bpy")})


# --- Second layer ---------------------------------------------------------------------------------

class active:
    """While entered, the audit hook watches the main thread."""
    depth = 0

    def __enter__(self):
        _install_hook()
        active.depth += 1

    def __exit__(self, *_error):
        active.depth -= 1


_FORBIDDEN_EVENTS = {"subprocess.Popen", "os.system", "os.exec", "os.spawn", "os.posix_spawn", "os.startfile",
                     "os.startfile/2", "_winapi.CreateProcess", "socket.connect", "socket.bind", "socket.sendto",
                     "urllib.Request", "winreg.SetValue", "winreg.CreateKey", "winreg.DeleteKey", "winreg.DeleteValue"}
_FILE_EVENTS = {"os.link", "os.mkdir", "os.remove", "os.rename", "os.rmdir", "os.symlink", "os.truncate",
                "shutil.copyfile", "shutil.move", "shutil.rmtree"}
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND


def _may_write(path):
    if not isinstance(path, (str, bytes)):
        return True  # an open file descriptor
    path = os.path.realpath(os.fsdecode(path))
    return (any(_inside(path, root) for root in _write_roots)
            or ".pyc" in path or os.path.basename(path) == "__pycache__")  # Python caches the modules it loads


def _audit(event, arguments):
    if not active.depth or threading.current_thread() is not threading.main_thread():
        return
    if event in _FORBIDDEN_EVENTS:
        _refuse(event)
    if event == "open":
        path, mode, flags = arguments
        writing = any(c in mode for c in "wax+") if isinstance(mode, str) else bool((flags or 0) & _WRITE_FLAGS)
        if writing and not _may_write(path):
            _refuse(f"writing {path!r}")
    elif event in _FILE_EVENTS:
        for path in arguments[:1 if event == "shutil.rmtree" else 2]:
            if isinstance(path, (str, bytes)) and not _may_write(path):
                _refuse(f"{event} on {path!r}")


_hook_installed = False


def _install_hook():
    global _hook_installed
    if not _hook_installed:
        _hook_installed = True
        sys.addaudithook(_audit)  # Python has no way to remove it; it does nothing while depth is 0
