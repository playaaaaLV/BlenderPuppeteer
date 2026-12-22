# SPDX-License-Identifier: GPL-3.0-or-later
# Based on MCP for Blender, Copyright (C) 2025 Siddharth Ahuja
"""Pictures of the scene: the viewport, the camera, chosen angles, an animation strip."""

import math
import os
import time

import bpy
import gpu
import numpy as np
from mathutils import Matrix, Vector


def capture(args):
    """Save one PNG to args["filepath"] and return facts about it, or {"error": ...}.

    Views are drawn offscreen, so it works with the Blender window in the
    background. Every setting it changes is restored.
    """
    scene = bpy.context.scene
    depsgraph = bpy.context.evaluated_depsgraph_get()
    mode = args["mode"]
    max_size = int(args.get("max_size") or 768)

    if mode == "image":
        # An image in the file ("Render Result", a texture) or on disk. Float images and
        # render results go through save_render so the scene's view transform applies,
        # as it would to the final render; byte images are shown as they are.
        ref = args.get("image") or ""
        src = bpy.data.images.get(ref)
        temp = []  # images this look created, removed at the end
        if src is None:
            path = bpy.path.abspath(ref)
            if not os.path.isfile(path):
                return {"error": f"No image named {ref!r} in the file and no file at {path!r}"}
            try:
                src = bpy.data.images.load(path, check_existing=False)
            except Exception as e:
                return {"error": f"Couldn't load {path!r} as an image: {e}"}
            temp.append(src)
        out = args["filepath"]
        settings = scene.render.image_settings
        saved_settings = [(a, getattr(settings, a)) for a in ("file_format", "color_mode", "color_depth")]
        try:
            if src.type == "RENDER_RESULT" or src.is_float:
                settings.file_format = "PNG"
                settings.color_mode = "RGBA"
                settings.color_depth = "8"
                try:
                    src.save_render(out, scene=scene)
                except Exception as e:
                    return {"error": f"Couldn't read {src.name!r}" + (" (nothing rendered yet?)" if src.type == "RENDER_RESULT" else "") + f": {e}"}
                img = bpy.data.images.load(out, check_existing=False)
                temp.append(img)
            elif src in temp:
                img = src
            else:
                img = src.copy()  # never resize the user's own image
                temp.append(img)
            w0, h0 = img.size
            if not w0 or not h0:
                return {"error": f"{src.name!r} has no pixels"}
            s = min(1.0, max_size / max(w0, h0))
            if s < 1.0:
                img.scale(max(1, int(w0 * s)), max(1, int(h0 * s)))
            img.filepath_raw = out
            img.file_format = "PNG"
            img.save()
            w, h = img.size
        finally:
            for attr, value in saved_settings:
                try:
                    setattr(settings, attr, value)
                except Exception:
                    pass
            for im in temp:
                try:
                    bpy.data.images.remove(im)
                except Exception:
                    pass
        return {"mode": "image", "image": ref, "original_size": [w0, h0], "width": w, "height": h}

    area = space = region = None
    for a in bpy.context.screen.areas:
        if a.type == "VIEW_3D":
            area, space = a, a.spaces.active
            region = next((rg for rg in a.regions if rg.type == "WINDOW"), None)
            break
    if region is None:
        return {"error": "No 3D viewport is open in Blender"}

    names = args.get("target") or []
    if names:
        missing = [n for n in names if n not in bpy.data.objects]
        if missing:
            return {"error": "No object named " + ", ".join(repr(m) for m in missing)}
        targets = []
        def add(o):
            if o not in targets:
                targets.append(o)
                for c in o.children:
                    add(c)
        for n in names:
            add(bpy.data.objects[n])
    else:
        targets = [o for o in scene.objects if o.visible_get() and o.type not in {"CAMERA", "LIGHT"}]

    def world_points(objs):
        pts = []
        for o in objs:
            if o.type in {"EMPTY"} and not o.children:
                pts.append(o.matrix_world.translation.copy())
                continue
            try:
                ev = o.evaluated_get(depsgraph)
                pts.extend(ev.matrix_world @ Vector(c) for c in ev.bound_box)
            except Exception:
                pts.append(o.matrix_world.translation.copy())
        return pts

    pts = world_points(targets) or [Vector((0, 0, 0))]
    lo = Vector([min(p[i] for p in pts) for i in range(3)])
    hi = Vector([max(p[i] for p in pts) for i in range(3)])
    center = (lo + hi) / 2
    radius = max((hi - lo).length / 2, 0.05)

    FOV = math.radians(35)

    def perspective(aspect, near, far):
        f = 1 / math.tan(FOV / 2)
        return Matrix((
            (f / aspect, 0, 0, 0),
            (0, f, 0, 0),
            (0, 0, (far + near) / (near - far), 2 * far * near / (near - far)),
            (0, 0, -1, 0),
        ))

    def orbit(direction, aspect):
        direction = Vector(direction).normalized()
        fit = FOV / 2 if aspect >= 1 else math.atan(math.tan(FOV / 2) * aspect)
        dist = float(args.get("distance") or 0) or radius / math.sin(fit) * 1.1
        eye = center + direction * dist
        # The camera looks down its local -Z with local Y up; to_track_quat keeps
        # that Y as close to world Z as the direction allows, so the horizon stays level.
        rot = (center - eye).to_track_quat("-Z", "Y").to_matrix().to_4x4()
        view = (Matrix.Translation(eye) @ rot).inverted()
        return view, perspective(aspect, max(dist - radius * 3, dist * 0.01), dist + radius * 3)

    ANGLES = {
        "front": (0, -1, 0), "back": (0, 1, 0), "right": (1, 0, 0), "left": (-1, 0, 0),
        # Top is tilted a hair toward -Y so "up" in the image is +Y, as in Blender's top view.
        "top": (0, -0.001, 1), "three_quarter": (1, -1, 0.7),
    }

    def direction_of(v):
        """A named angle, or any [x, y, z] direction from the target towards the eye."""
        if isinstance(v, str):
            return ANGLES.get(v)
        if isinstance(v, (list, tuple)) and len(v) == 3 and any(v):
            return tuple(float(c) for c in v)
        return None

    def label(v):
        return v if isinstance(v, str) else "(" + ", ".join(f"{float(c):g}" for c in v) + ")"

    def current_view():
        r3d = space.region_3d
        return r3d.view_matrix.copy(), r3d.window_matrix.copy()

    def camera_view(w, h):
        cam = scene.camera
        if cam is None:
            return None
        win = cam.calc_matrix_camera(depsgraph, x=w, y=h,
                                     scale_x=scene.render.pixel_aspect_x, scale_y=scene.render.pixel_aspect_y)
        return cam.matrix_world.inverted(), win

    def draw(view, win, w, h):
        off = gpu.types.GPUOffScreen(w, h)
        try:
            off.draw_view3d(scene, bpy.context.view_layer, space, region, view, win,
                            do_color_management=True)
            buf = off.texture_color.read()
        finally:
            off.free()
        buf.dimensions = w * h * 4
        return np.asarray(buf, dtype=np.float32).reshape(h, w, 4) / 255.0

    def sheet(tiles, cols):
        h, w = tiles[0].shape[:2]
        rows = math.ceil(len(tiles) / cols)
        gap = 4
        out = np.ones((rows * h + (rows - 1) * gap, cols * w + (cols - 1) * gap, 4), dtype=np.float32)
        out[..., :3] = 0.08
        # Blender images are stored bottom row first, so the first tile goes top-left.
        for i, t in enumerate(tiles):
            r, c = divmod(i, cols)
            y = (rows - 1 - r) * (h + gap)
            x = c * (w + gap)
            out[y:y + h, x:x + w] = t
        return out

    # Settings each mode changes, restored afterwards.
    shading, overlay = space.shading, space.overlay
    saved = []
    def set_attr(obj, attr, value):
        if not hasattr(obj, attr):
            return
        saved.append((obj, attr, getattr(obj, attr)))
        try:
            setattr(obj, attr, value)
        except Exception:
            saved.pop()

    # None keeps the viewport's own shading.
    requested = args.get("shading")
    if requested is None and shading.type == "RENDERED" and "EEVEE" not in scene.render.engine:
        # Progressive engines like Cycles draw nothing into an offscreen view.
        requested = "rendered"
    # Rendered is a real render with the scene's engine, cut down to a quick one;
    # the other shadings draw the viewport.
    render = requested == "rendered"
    shading_types = {"solid": "SOLID", "material": "MATERIAL", "wireframe": "SOLID", "xray": "SOLID"}
    if requested in shading_types:
        set_attr(shading, "type", shading_types[requested])

    # Samples per render: enough for denoising to give a clean picture. Angles and
    # frames render once per tile, so each gets fewer.
    QUICK_SAMPLES = 16 if mode in {"viewport", "camera"} else 8
    QUICK_SECONDS = 8 if mode in {"viewport", "camera"} else 3
    temp = {}  # the camera a render looks through, removed at the end

    def setup_render():
        r = scene.render
        set_attr(r, "resolution_percentage", 100)
        set_attr(r, "use_border", False)
        set_attr(r, "use_motion_blur", False)
        # With strips in the sequencer, a render shows those instead of the scene.
        set_attr(r, "use_sequencer", False)
        for attr, value in (("file_format", "PNG"), ("color_mode", "RGBA"), ("color_depth", "8")):
            set_attr(r.image_settings, attr, value)
        samples = None
        if r.engine == "CYCLES":
            c = scene.cycles
            set_attr(c, "samples", min(c.samples, QUICK_SAMPLES))
            set_attr(c, "use_adaptive_sampling", True)
            set_attr(c, "use_denoising", True)
            set_attr(c, "time_limit", min(c.time_limit or QUICK_SECONDS, QUICK_SECONDS))
            samples = c.samples
        elif hasattr(scene, "eevee") and "EEVEE" in r.engine:
            set_attr(scene.eevee, "taa_render_samples", min(scene.eevee.taa_render_samples, QUICK_SAMPLES))
            samples = scene.eevee.taa_render_samples
        # Render into a slot of its own, so the user's last render survives.
        result = next((i for i in bpy.data.images if i.type == "RENDER_RESULT"), None)
        if result is not None:
            slots = result.render_slots
            if not any(s.name == "Puppeteer look" for s in slots):
                slots.new(name="Puppeteer look")
            index = next((i for i, s in enumerate(slots) if s.name == "Puppeteer look"), None)
            if index is not None:
                set_attr(slots, "active_index", index)
        info["render"] = {"engine": r.engine, "samples": samples, "seconds": 0.0}

    def view_camera(view, win, w, h):
        """A temporary camera that sees what view and win see."""
        if "camera" not in temp:
            obj = bpy.data.objects.new("Puppeteer look", bpy.data.cameras.new("Puppeteer look"))
            scene.collection.objects.link(obj)
            temp["camera"] = obj
        obj = temp["camera"]
        cam, m, big = obj.data, win, max(w, h)
        eye = view.inverted()
        cam.sensor_fit = "AUTO"  # the angle spans the longer side
        if m[3][3] == 0:
            cam.type = "PERSP"
            cam.angle = 2 * math.atan(1 / (m[0][0] if w >= h else m[1][1]))
            cam.clip_start = m[2][3] / (m[2][2] - 1)
            cam.clip_end = m[2][3] / (m[2][2] + 1)
            cam.shift_x = m[0][2] * w / (2 * big)
            cam.shift_y = m[1][2] * h / (2 * big)
        else:
            cam.type = "ORTHO"
            cam.ortho_scale = 2 / (m[0][0] if w >= h else m[1][1])
            near, far = (m[2][3] + 1) / m[2][2], (m[2][3] - 1) / m[2][2]
            # An orthographic viewport sees behind its eye and a camera can't, so step back.
            back = max(0.0, 0.001 - near)
            eye = eye @ Matrix.Translation((0, 0, back))
            cam.clip_start, cam.clip_end = near + back, far + back
            cam.shift_x = -m[0][3] * w / (2 * big)
            cam.shift_y = -m[1][3] * h / (2 * big)
        obj.matrix_world = eye
        return obj

    def render_through(cam, w, h):
        r = scene.render
        set_attr(scene, "camera", cam)
        set_attr(r, "resolution_x", w)
        set_attr(r, "resolution_y", h)
        if cam is temp.get("camera"):
            set_attr(r, "pixel_aspect_x", 1.0)
            set_attr(r, "pixel_aspect_y", 1.0)
        start = time.perf_counter()
        if "FINISHED" not in bpy.ops.render.render(write_still=False):
            raise RuntimeError("the render was cancelled")
        info["render"]["seconds"] += time.perf_counter() - start
        result = next(i for i in bpy.data.images if i.type == "RENDER_RESULT")
        path = args["filepath"] + ".tile.png"
        result.save_render(path, scene=scene)
        img = bpy.data.images.load(path, check_existing=False)
        try:
            iw, ih = img.size
            buf = np.empty(iw * ih * 4, dtype=np.float32)
            img.pixels.foreach_get(buf)
        finally:
            bpy.data.images.remove(img)
            os.remove(path)
        return buf.reshape(ih, iw, 4)

    def draw_or_render(view, win, w, h, cam=None):
        if not render:
            return draw(view, win, w, h)
        return render_through(cam or view_camera(view, win, w, h), w, h)

    info = {"mode": mode, "targets": len(targets), "center": [round(v, 2) for v in center],
            "size": [round(v, 2) for v in (hi - lo)]}

    if mode != "viewport":
        # The 3D cursor, light and camera gizmos and parent lines sit across generated views
        # and read as part of the scene.
        set_attr(overlay, "show_cursor", False)
        set_attr(overlay, "show_extras", False)
        set_attr(overlay, "show_relationship_lines", False)
        if mode == "camera" or args.get("view") == "camera" or shading.type in {"RENDERED", "MATERIAL"}:
            # Grid, light and camera gizmos aren't part of what's being judged.
            set_attr(overlay, "show_overlays", False)
    frame_before = scene.frame_current

    try:
        if render:
            setup_render()
        if requested == "wireframe":
            # Edges over a plain matcap surface: topology and form in one picture.
            set_attr(shading, "light", "MATCAP")
            set_attr(shading, "color_type", "SINGLE")
            set_attr(overlay, "show_overlays", True)
            set_attr(overlay, "show_wireframes", True)
            set_attr(overlay, "wireframe_threshold", 1.0)
        elif requested == "xray":
            set_attr(shading, "show_xray", True)
            set_attr(shading, "xray_alpha", 0.35)
            set_attr(overlay, "show_overlays", True)
            set_attr(overlay, "show_bones", True)
            rigs = {o for o in targets if o.type == "ARMATURE"}
            rigs |= {m.object for o in targets for m in getattr(o, "modifiers", [])
                     if m.type == "ARMATURE" and m.object}
            for o in rigs:
                set_attr(o, "show_in_front", True)

        if mode == "viewport":
            w, h = region.width, region.height
            s = min(1.0, max_size / max(w, h))
            w, h = max(1, int(w * s)), max(1, int(h * s))
            if render and space.region_3d.view_perspective == "CAMERA" and scene.camera:
                # Looking through the camera: render it, at the render's shape.
                rx, ry = scene.render.resolution_x, scene.render.resolution_y
                s = max_size / max(rx, ry)
                w, h = max(1, int(rx * s)), max(1, int(ry * s))
                image = draw_or_render(None, None, w, h, cam=scene.camera)
            else:
                image = draw_or_render(*current_view(), w, h)
        elif mode == "camera":
            rx, ry = scene.render.resolution_x, scene.render.resolution_y
            s = max_size / max(rx, ry)
            w, h = max(1, int(rx * s)), max(1, int(ry * s))
            cv = camera_view(w, h)
            if cv is None:
                return {"error": "The scene has no camera. Add one or use mode='angles'."}
            info["camera"] = scene.camera.name
            image = draw_or_render(cv[0], cv[1], w, h, cam=scene.camera)
        elif mode == "frames":
            start, end = scene.frame_start, scene.frame_end
            frames = args.get("frames") or []
            if not frames:
                n = max(2, min(int(args.get("frame_count") or 6), 12))
                frames = sorted({round(start + (end - start) * i / (n - 1)) for i in range(n)})
            frames = frames[:12]
            cols = 3 if len(frames) > 4 else 2
            w = max(64, max_size // cols)
            h = int(w * 0.75)
            use_camera = scene.camera is not None and args.get("view") == "camera"
            tiles = []
            for f in frames:
                scene.frame_set(int(f))
                if use_camera:
                    view, win = camera_view(w, h)
                elif direction_of(args.get("view")):
                    view, win = orbit(direction_of(args["view"]), w / h)
                else:
                    view, win = current_view()
                tiles.append(draw_or_render(view, win, w, h, cam=scene.camera if use_camera else None))
            info["frames"] = [int(f) for f in frames]
            image = sheet(tiles, cols)
        else:
            views = args.get("views") or ["front", "right", "top", "three_quarter"]
            views = [v for v in views if direction_of(v)][:6] or ["three_quarter"]
            cols = 1 if len(views) == 1 else (3 if len(views) > 4 else 2)
            w = max(64, max_size // cols)
            h = w
            tiles = [draw_or_render(*orbit(direction_of(v), 1.0), w, h) for v in views]
            info["views"] = [label(v) for v in views]
            image = sheet(tiles, cols)
    finally:
        if scene.frame_current != frame_before:
            scene.frame_set(frame_before)
        for obj, attr, value in reversed(saved):
            try:
                setattr(obj, attr, value)
            except Exception:
                pass
        if "camera" in temp:
            data = temp["camera"].data
            bpy.data.objects.remove(temp["camera"])
            bpy.data.cameras.remove(data)

    h, w = image.shape[:2]
    img = bpy.data.images.new("puppeteer_look", w, h, alpha=True)
    try:
        img.pixels.foreach_set(image.ravel())
        img.filepath_raw = args["filepath"]
        img.file_format = "PNG"
        img.save()
    finally:
        bpy.data.images.remove(img)
    info["width"], info["height"] = w, h
    return info
