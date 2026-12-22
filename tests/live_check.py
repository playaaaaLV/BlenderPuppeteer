# SPDX-License-Identifier: GPL-3.0-or-later
"""Checks a connected Blender from outside: python tests/live_check.py <address>

It creates and deletes one object, so point it at a Blender with nothing to lose.
"""

import base64
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

ADDRESS = sys.argv[1]
OUTPUT = Path(sys.argv[2]) if len(sys.argv) > 2 else None
META = "io.modelcontextprotocol/"
failures = 0


def check(name, passed, detail=""):
    global failures
    failures += not passed
    print(f"{'ok  ' if passed else 'FAIL'} {name}{'' if passed else f': {detail}'}", flush=True)


def post(payload, address=ADDRESS, headers=None, timeout=120):
    """Status and decoded body of one POST."""
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    request = urllib.request.Request(address, body, {
        "Content-Type": "application/json", "Accept": "application/json, text/event-stream", **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            text = response.read().decode()
            if response.headers.get_content_type() == "text/event-stream":
                text = next(line[6:] for line in text.splitlines() if line.startswith("data: "))
            return response.status, json.loads(text) if text else None
    except urllib.error.HTTPError as exc:
        text = exc.read().decode()
        return exc.code, json.loads(text) if text else None


def rpc(method, params=None, **kwargs):
    return post({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}, **kwargs)


def modern(method, params=None, version="2026-07-28", headers=None):
    meta = {META + "protocolVersion": version, META + "clientCapabilities": {},
            META + "clientInfo": {"name": "live-check", "version": "1"}}
    named = {"Mcp-Name": params["name"]} if method == "tools/call" else {}
    return rpc(method, {**(params or {}), "_meta": meta},
               headers={"MCP-Protocol-Version": version, "Mcp-Method": method, **named, **(headers or {})})


def tool(name, /, **arguments):
    """(is_error, first text, content)"""
    _, reply = rpc("tools/call", {"name": name, "arguments": arguments})
    result = reply["result"]
    text = next((c["text"] for c in result["content"] if c["type"] == "text"), "")
    return result["isError"], text, result["content"]


def save_image(name, content):
    image = next(c for c in content if c["type"] == "image")
    data = base64.b64decode(image["data"])
    if OUTPUT:
        (OUTPUT / f"{name}.png").write_bytes(data)
    return data


def check_protocol():
    status, reply = rpc("initialize", {"protocolVersion": "2025-11-25", "clientInfo": {"name": "live-check"}})
    check("initialize", status == 200 and reply["result"]["protocolVersion"] == "2025-11-25", reply)
    status, reply = post({"jsonrpc": "2.0", "method": "notifications/initialized"})
    check("notification gets 202", status == 202 and reply is None, status)
    status, reply = rpc("tools/list")
    check("tools/list", status == 200 and len(reply["result"]["tools"]) == 7, reply)
    check("unknown method", rpc("nope")[1]["error"]["code"] == -32601)
    check("unknown tool", rpc("tools/call", {"name": "nope"})[1]["error"]["code"] == -32602)
    check("bad JSON", post(b"{")[0] == 400)

    status, reply = modern("server/discover")
    check("2026-07-28 discover", status == 200 and "2026-07-28" in reply["result"]["supportedVersions"], reply)
    status, reply = modern("tools/list")
    check("2026-07-28 tools/list", status == 200 and reply["result"]["resultType"] == "complete", reply)
    status, reply = modern("tools/call", {"name": "get_scene_info", "arguments": {}})
    check("2026-07-28 tools/call", status == 200 and not reply["result"]["isError"], reply)
    status, reply = modern("tools/list", version="2099-01-01")
    check("unsupported version", status == 400 and reply["error"]["code"] == -32022, reply)
    status, reply = modern("tools/list", headers={"Mcp-Method": "other"})
    check("header mismatch", status == 400 and reply["error"]["code"] == -32020, reply)


def check_access():
    parts = urlsplit(ADDRESS)
    check("foreign Origin refused", rpc("ping", headers={"Origin": "https://example.com"})[0] == 403)
    check("local page refused", rpc("ping", headers={"Origin": "http://localhost:3000"})[0] == 403)
    check("rebound Host refused", rpc("ping", headers={"Host": f"evil.example:{parts.port}"})[0] == 403)
    check("no key refused", rpc("ping", address=f"http://{parts.netloc}/mcp")[0] == 404)
    check("wrong key refused", rpc("ping", address=ADDRESS[:-1] + ("0" if ADDRESS[-1] != "0" else "1"))[0] == 404)
    check("form post refused", rpc("ping", headers={"Content-Type": "text/plain"})[0] == 415)
    try:
        urllib.request.urlopen(ADDRESS)
        status = 200
    except urllib.error.HTTPError as exc:
        status = exc.code
    check("GET gets 405", status == 405, status)


def check_tools():
    is_error, text, _ = tool("execute_blender_code", code=(
        "import bpy\n"
        "mesh = bpy.data.meshes.new('Puppeteer check')\n"
        "mesh.from_pydata([(0,0,0),(1,0,0),(1,1,0),(0,1,0)], [], [(0,1,2,3)])\n"
        "obj = bpy.data.objects.new('Puppeteer check', mesh)\n"
        "bpy.context.collection.objects.link(obj)\n"
        "print('created', obj.name, 'привет')"))
    check("code runs and prints", not is_error and text == "created Puppeteer check привет\n", text)
    is_error, text, _ = tool("execute_blender_code", code="print('before')\nx = 1\ny = x / 0")
    check("error has line and output", is_error and "y = x / 0" in text and "line 3" in text and "before" in text, text)
    is_error, text, _ = tool("execute_blender_code", code="def f(:")
    check("syntax error", is_error and "SyntaxError" in text, text)
    is_error, text, _ = tool("execute_blender_code", code="import sys; sys.exit()")
    check("sys.exit does not quit", not is_error and "sys.exit" in text, text)
    check("factory reset refused", tool("execute_blender_code", code="bpy.ops.wm.read_factory_settings()")[0])

    is_error, text, _ = tool("get_scene_info", query="Puppeteer check", fields=["size", "topology", "settings"])
    check("scene info", not is_error and "size 1.0x1.0x0.0" in text and "1 quads" in text, text)
    is_error, text, _ = tool("get_object_info", name="Puppeteer check")
    check("object info", not is_error and json.loads(text)["mesh"]["faces"] == 1, text)
    check("missing object", tool("get_object_info", name="nope")[0])
    is_error, text, _ = tool("get_object_info", nam="x")
    check("wrong argument", is_error and "nam" in text, text)

    for name, arguments in {
        "viewport": {},
        "angles": {"mode": "angles", "target": ["Puppeteer check"], "shading": "wireframe"},
        "frames": {"mode": "frames", "frame_count": 2, "shading": "solid", "view": [1, -1, 1]},
        "camera_rendered": {"mode": "camera", "shading": "rendered", "max_size": 400},
    }.items():
        is_error, text, content = tool("look", **arguments)
        check(f"look {name}", not is_error and save_image(name, content).startswith(b"\x89PNG"), text)
    check("look bad target", tool("look", mode="angles", target=["nope"])[0])

    is_error, text, _ = tool("bpy_api_lookup", query="Object")
    check(f"lookup type ({len(text)} chars)", not is_error and "ray_cast(" in text and len(text) < 20000, text[:300])
    is_error, text, _ = tool("bpy_api_lookup", query="bpy.ops.mesh.primitive_cube_add")
    check("lookup operator", not is_error and "size" in text, text)
    is_error, text, _ = tool("bpy_api_lookup", query="RenderSettings.engine")
    check("lookup property", not is_error and "ENUM" in text, text)
    check("lookup unknown", tool("bpy_api_lookup", query="bpy.ops.mesh.nope")[0])
    is_error, text, _ = tool("describe_node_type", bl_idname="ShaderNodeMix", properties={"data_type": "RGBA"})
    check("describe node", not is_error and "RGBA" in text, text)
    is_error, text, _ = tool("describe_node_type", bl_idname="GeometryNodeMeshCube")
    check("describe geometry node", not is_error and "Vertices X" in text, text)

    if OUTPUT:
        for extension in ("glb", "fbx", "stl", "obj"):
            is_error, text, _ = tool("export_scene", filepath=str(OUTPUT / f"check.{extension}"),
                                     object_names=["Puppeteer check"])
            check(f"export {extension}", not is_error, text)

    tool("execute_blender_code", code="bpy.data.meshes.remove(bpy.data.meshes['Puppeteer check'])")
    is_error, text, _ = tool("get_scene_info", query="Puppeteer check")
    check("cleaned up", "Showing 0 of 0" in text, text)


def check_waiting():
    """A long call must not block the protocol, and a dropped one must not run."""
    slow = threading.Thread(target=tool, args=("execute_blender_code",),
                            kwargs={"code": "import time; time.sleep(4)"})
    slow.start()
    time.sleep(0.5)
    started = time.monotonic()
    rpc("ping")
    check("ping during a long call", time.monotonic() - started < 1)
    try:
        rpc("tools/call", {"name": "execute_blender_code", "arguments": {
            "code": "bpy.context.scene['puppeteer_dropped'] = 1"}}, timeout=1)
    except OSError:
        pass
    slow.join()
    text = tool("execute_blender_code", code="print('puppeteer_dropped' in bpy.context.scene)")[1]
    check("a dropped call never runs", text == "False\n", text)


check_protocol()
check_access()
check_tools()
check_waiting()
print("All passed" if not failures else f"{failures} failed")
sys.exit(bool(failures))
