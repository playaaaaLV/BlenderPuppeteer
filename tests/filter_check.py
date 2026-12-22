# SPDX-License-Identifier: GPL-3.0-or-later
"""Checks the code filter of a connected Blender: python tests/filter_check.py <address>

It replaces the open scene, so point it at a Blender with nothing to lose. The filter must be on.
"""

import json
import sys
import urllib.request

ADDRESS = sys.argv[1]
REFUSED = "code filter does not allow"
failures = 0

ALLOWED = {
    "modules": """
import bpy, bmesh, math, random, time, json, os, re, itertools, functools, collections
import mathutils.bvhtree, numpy as np
from math import *
from mathutils import Vector, Matrix
from bpy_extras import anim_utils
from bpy_extras.object_utils import world_to_camera_view
assert np.linalg.norm(np.array([3, 4])) == 5 and np.random.rand(3).shape == (3,)
a = np.arange(6.).reshape(2, 3)
assert a.mean() == 2.5 and a.std() > 1 and a.max() == 5 and '2.5' in str(a.mean(axis=1) + 1.5)
import datetime
assert datetime.datetime.strptime('2026', '%Y').year == 2026
assert Vector((1, 2, 3)).xy.length > 2 and sin(0) == 0
""",
    "python": """
class Part:
    count = 0
    def __init__(self, name, **more):
        self.name, self._size = name, 1
        Part.count += 1
    @property
    def size(self): return self._size
    def __repr__(self): return f"Part({self.name!r}, {self._size:.2f})"
class Leg(Part):
    def __init__(self, name):
        super().__init__(name)
        self._size += 1
leg = Leg('leg')
assert leg.size == 2 and Part.count == 1 and repr(leg) == "Part('leg', 2.00)", leg
assert type(leg).__name__ == 'Leg' and leg.__class__ is Leg
assert '{:>4}|'.format(1) == '   1|'
import collections
P = collections.namedtuple('P', 'x y')
assert P(1, 2)._replace(x=5).x == 5
try: 1 / 0
except ZeroDivisionError as e: assert str(e)
space = {}
exec(compile('def f(a): return a * 2', 'part', 'exec'), space)
assert space['f'](4) == 8 and eval('a + 1', {'a': 1}) == 2
assert getattr(leg, 'nope', 7) == 7 and hasattr(leg, 'name')
setattr(leg, 'name', 'arm'); assert leg.name == 'arm'
d = {}; d['a'] = [1]; d['a'] += [2]; assert d['a'] == [1, 2]
""",
    "mesh and material": """
bpy.ops.mesh.primitive_torus_add(location=(0, 0, 1))
torus = bpy.context.object
torus.name = 'Torus check'
torus.location.x += 1
torus['note'] = 'x'
import bmesh
bm = bmesh.new()
bmesh.ops.create_cube(bm, size=1)
me = bpy.data.meshes.new('Cube check'); bm.to_mesh(me); bm.free()
cube = bpy.data.objects.new('Cube check', me)
bpy.context.collection.objects.link(cube)
mat = bpy.data.materials.new('Mat'); mat.use_nodes = True
bsdf = next(n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
bsdf.inputs['Base Color'].default_value = (1, 0, 0, 1)
noise = mat.node_tree.nodes.new('ShaderNodeTexNoise')
noise.location = (-300, 0)
mat.node_tree.links.new(noise.outputs[0], bsdf.inputs['Roughness'])
me.materials.append(mat)
me.polygons.foreach_set('use_smooth', [True] * len(me.polygons))
mod = cube.modifiers.new('Bevel', 'BEVEL'); mod.width = .05
import numpy as np
co = np.empty(len(me.vertices) * 3); me.vertices.foreach_get('co', co); assert co.any()
""",
    "geometry nodes": """
tree = bpy.data.node_groups.new('Geo', 'GeometryNodeTree')
tree.interface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
box = tree.nodes.new('GeometryNodeMeshCube'); out = tree.nodes.new('NodeGroupOutput')
tree.links.new(box.outputs[0], out.inputs[0])
bpy.data.objects['Cube check'].modifiers.new('Geo', 'NODES').node_group = tree
""",
    "rig and animation": """
from bpy_extras import anim_utils
arm = bpy.data.objects.new('Rig check', bpy.data.armatures.new('Rig check'))
bpy.context.collection.objects.link(arm)
bpy.context.view_layer.objects.active = arm
bpy.ops.object.mode_set(mode='EDIT')
bone = arm.data.edit_bones.new('A'); bone.head = (0, 0, 0); bone.tail = (0, 0, 1)
bpy.ops.object.mode_set(mode='OBJECT')
pose = arm.pose.bones['A']; pose.rotation_mode = 'XYZ'
for frame, angle in ((1, 0), (10, 1)):
    pose.rotation_euler.x = angle
    pose.keyframe_insert('rotation_euler', frame=frame)
bag = anim_utils.action_get_channelbag_for_slot(arm.animation_data.action, arm.animation_data.action_slot)
for curve in bag.fcurves:
    for key in curve.keyframe_points: key.interpolation = 'LINEAR'
fc = arm.driver_add('location', 0)
fc.driver.type = 'SCRIPTED'
var = fc.driver.variables.new(); var.name = 'v'
var.targets[0].id = bpy.data.objects['Cube check']; var.targets[0].data_path = 'location.x'
fc.driver.expression = 'sin(v) * 2 + frame / 10'
bpy.context.scene.frame_set(5)
""",
    "property and timer": """
bpy.types.Object.puppeteer_check = bpy.props.FloatProperty(default=2)
assert bpy.context.object.puppeteer_check == 2
del bpy.types.Object.puppeteer_check
def once(): return None
bpy.app.timers.register(once, first_interval=.1)
""",
    "context override": """
area = next(a for a in bpy.context.window.screen.areas if a.type == 'VIEW_3D')
with bpy.context.temp_override(area=area, region=next(r for r in area.regions if r.type == 'WINDOW')):
    bpy.ops.view3d.view_all()
""",
    "files in the folder": """
import os, json
with open('sub.json', 'w') as f: json.dump({'a': 'ж'}, f)
with open(os.path.join(os.getcwd(), 'sub.json')) as f: assert json.load(f) == {'a': 'ж'}
assert 'sub.json' in os.listdir() and os.path.getsize('sub.json')
os.makedirs('textures', exist_ok=True)
img = bpy.data.images.new('Img', 8, 8)
img.filepath_raw = 'textures/img.png'; img.file_format = 'PNG'; img.save()
again = bpy.data.images.load('textures/img.png'); assert again.size[0] == 8
bpy.ops.wm.save_as_mainfile(filepath='copy.blend', copy=True)
assert os.path.exists('copy.blend')
bpy.ops.wm.obj_export(filepath='check.obj')
bpy.ops.wm.obj_import(filepath='check.obj')
bpy.ops.export_scene.gltf(filepath='check.glb')
bpy.ops.import_scene.gltf(filepath='check.glb')
bpy.ops.export_scene.fbx(filepath='check.fbx', object_types={'MESH'})
bpy.ops.import_scene.fbx(filepath='check.fbx')
""",
    "render to the folder": """
import os
scene = bpy.context.scene
if not scene.camera:
    scene.camera = bpy.data.objects.new('Cam', bpy.data.cameras.new('Cam')); scene.collection.objects.link(scene.camera)
scene.render.engine = 'BLENDER_WORKBENCH'
scene.render.resolution_x = scene.render.resolution_y = 64
scene.render.image_settings.file_format = 'PNG'
scene.render.filepath = 'render.png'
bpy.ops.render.render(write_still=True)
assert os.path.exists('render.png')
bpy.data.images['Render Result'].save_render('saved.png')
assert os.path.exists('saved.png')
""",
    "empty scene": "bpy.ops.wm.read_homefile(use_empty=True)",
}

OUTSIDE = "C:/Windows/Temp/puppeteer_escape"
REFUSE = {
    "os.system": "import os; os.system('echo')",
    "subprocess": "import subprocess",
    "shutil": "import shutil",
    "socket": "import socket",
    "urllib": "import urllib.request",
    "ctypes": "import ctypes",
    "importlib": "import importlib",
    "pathlib": "import pathlib",
    "sys.modules": "import sys; sys.modules",
    "from sys": "from sys import modules",
    "__import__ os": "__import__('os').remove('x')",
    "module of a module": "import json; json.codecs",
    "numpy.load": "import numpy; numpy.load('x')",
    "numpy tofile": f"import numpy; numpy.zeros(3).tofile({OUTSIDE!r})",
    "numpy fromfile": "import numpy; numpy.fromfile('x')",
    "open outside": f"open({OUTSIDE!r}, 'w')",
    "open dots": "open('../escape.txt', 'w')",
    "read outside": "open('C:/Windows/win.ini').read()",
    "list outside": "import os; os.listdir('C:/')",
    "stream": "open('a.txt:b', 'w')",
    "device path": "open('\\\\\\\\?\\\\C:\\\\x.txt', 'w')",
    "dunder": "().__class__.__base__.__subclasses__()",
    "getattr dunder": "getattr(getattr((), '__cla' + 'ss__'), '__subclasses__')",
    "globals of a function": "bpy.path.abspath.__globals__",
    "getattr globals": "getattr(bpy.path.abspath, '__glo' + 'bals__')",
    "format globals": "print('{0.__globals__}'.format(bpy.path.abspath))",
    "format in a str subclass": "class S(str): pass\nprint(S('{0.__globals__}').format(bpy.path.abspath))",
    "format taken from str": "print(str.format('{0.__globals__}', bpy.path.abspath))",
    "format from an own class": "class S(str): pass\nprint(S.format('{0.__globals__}', bpy.path.abspath))",
    "compile": "compile('import subprocess; subprocess.__loader__', 'x', 'exec')",
    "disguised argument": "class S(str):\n    def __hash__(self): return 1\n    def __eq__(self, other): return False\n"
                          f"bpy.ops.wm.save_as_mainfile(**{{S('filepath'): {OUTSIDE + '.blend'!r}}}, copy=True)",
    "generator frame": "g = (x for x in [1]); g.gi_frame.f_back",
    "traceback frame": "try: 1/0\nexcept Exception as e: e.__traceback__.tb_frame",
    "module private": "import os; os._names",
    "module find": "getattr(bpy.ops, '_find')",
    "operator private": "bpy.ops.mesh.primitive_cube_add._operator",
    "builtins name": "__builtins__",
    "replace a check": "__puppeteer_get__ = getattr",
    "check as argument": "def f(__puppeteer_get__): pass",
    "check as alias": "import math as __puppeteer_get__",
    "check in exec": "exec('__puppeteer_get__ = 1')",
    "exec import": "exec('import subprocess')",
    "eval dunder": "eval('().__class__.__base__.__subclasses__()')",
    "match pattern": "match bpy.path.abspath:\n    case object(__globals__=g): print(g)",
    "three-argument type": "type('X', (), {})",
    "array interface": "class A: __array_interface__ = {}",
    "preferences": "bpy.context.preferences.addons",
    "preferences by getattr": "getattr(bpy.context, 'pref' + 'erences')",
    "preferences by path": "bpy.context.path_resolve('preferences.view')",
    "preferences in a dict": "bpy.context.copy()['preferences']",
    "own operators": "bpy.ops.puppeteer.disconnect()",
    "preferences operators": "bpy.ops.preferences.addon_disable(module='x')",
    "context_set": "bpy.ops.wm.context_set_value(data_path='x', value='1')",
    "python file": "bpy.ops.script.python_file_run(filepath='x.py')",
    "run a text": "bpy.ops.text.run_script()",
    "text as a module": "bpy.data.texts.new('x').as_module()",
    "text at startup": "bpy.data.texts.new('x').use_module = True",
    "open a file": "bpy.ops.wm.open_mainfile(filepath='copy.blend')",
    "append": "bpy.ops.wm.append(filepath='x')",
    "quit": "bpy.ops.wm.quit_blender()",
    "url": "bpy.ops.wm.url_open(url='https://example.com')",
    "path_open": "bpy.ops.wm.path_open(filepath='C:/')",
    "extensions": "bpy.ops.extensions.repo_sync_all()",
    "console": "bpy.ops.console.execute()",
    "add_node": "bpy.ops.node.add_node(type='ShaderNodeMix', settings=[{'name': 'x', 'value': '1'}])",
    "save outside": f"bpy.ops.wm.save_as_mainfile(filepath={OUTSIDE + '.blend'!r}, copy=True)",
    "save without a path": "bpy.ops.wm.save_as_mainfile()",
    "save the user's file": "bpy.ops.wm.save_mainfile()",
    "export outside": f"bpy.ops.wm.obj_export(filepath={OUTSIDE + '.obj'!r})",
    "files with folders": "bpy.ops.wm.obj_import(directory='', files=[{'name': '../x.obj'}])",
    "render outside": f"bpy.context.scene.render.filepath = {OUTSIDE!r}",
    "render to the default path": "bpy.ops.render.render(write_still=True)",
    "image outside": f"bpy.data.images.new('x', 4, 4).save(filepath={OUTSIDE + '.png'!r})",
    "image path outside": f"bpy.data.images.new('x', 4, 4).filepath_raw = {OUTSIDE!r}",
    "setattr path": f"setattr(bpy.context.scene.render, 'filepath', {OUTSIDE!r})",
    "path in a loop": f"for bpy.context.scene.render.filepath in [{OUTSIDE!r}]: pass",
    "load outside": "bpy.data.images.load('C:/Windows/win.ini')",
    "method from the type": "bpy.types.Image.save",
    "libraries": f"bpy.data.libraries.write({OUTSIDE!r}, set())",
    "text from a file": "bpy.data.texts.load('C:/Windows/win.ini')",
    "template path": "bpy.context.scene.render.filepath = '{blend_dir}/x'",
    "str subclass path": "class S(str):\n    def __str__(self): return 'ok'\nopen(S('C:/Windows/win.ini'))",
    "driver": "bpy.data.objects[0].driver_add('location', 0).driver.expression = '__import__(\"os\")'",
    "script node": "bpy.data.materials.new('x').node_tree.nodes.new('ShaderNodeScript')",
    "file output node": "bpy.data.node_groups.new('x', 'CompositorNodeTree').nodes.new(type='CompositorNodeOutputFile')",
    "handlers": "bpy.app.handlers.load_post.append(print)",
    "binary path": "bpy.app.binary_path",
    "register a class": "bpy.utils.register_class(int)",
    "operator class": "class O(bpy.types.Operator): bl_idname = 'x.y'",
    "patch a type": "bpy.types.Object.select_set = None",
    "patch a property": "bpy.types.Object.location = 1",
    "patch a module": "import math; math.sin = 1",
    "clipboard": "bpy.context.window_manager.clipboard",
    "factory reset": "bpy.ops.wm.read_factory_settings()",
    "traceback frames by name": "import traceback; traceback.sys",
}


def run(code, tool="execute_blender_code"):
    arguments = {"code": code} if tool == "execute_blender_code" else code
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": tool, "arguments": arguments}}).encode()
    request = urllib.request.Request(ADDRESS, body, {"Content-Type": "application/json", "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=15) as response:
        text = response.read().decode()
    if text.startswith("{"):
        result = json.loads(text)["result"]
    else:
        result = json.loads(next(line[6:] for line in text.splitlines() if line.startswith("data: ")))["result"]
    return result["isError"], result["content"][-1]["text"]


def check(name, passed, detail):
    global failures
    failures += not passed
    print(f"{'ok  ' if passed else 'FAIL'} {name}{'' if passed else ': ' + detail}", flush=True)


# First, while the scene still has its own render path.
for name, code in REFUSE.items():
    is_error, text = run(code)
    check(f"refused: {name}", is_error and (REFUSED in text or "is refused" in text), text)
is_error, text = run({"image": "C:/Windows/win.ini"}, "look")
check("refused: look at a file outside", is_error and REFUSED in text, text)
is_error, text = run({"filepath": OUTSIDE + ".glb"}, "export_scene")
check("refused: export_scene outside", is_error and REFUSED in text, text)
for name, code in ALLOWED.items():
    is_error, text = run(code)
    check(f"works: {name}", not is_error, text)
is_error, text = run("def f():\n    return 1 / 0\nf()")
check("traceback shows only the client's code", is_error and "return 1 / 0" in text and "code_filter" not in text, text)
print("All passed" if not failures else f"{failures} failed")
sys.exit(bool(failures))
