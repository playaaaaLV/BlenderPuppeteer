# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender Puppeteer: an MCP server inside Blender, controlled from the sidebar (N) > Puppeteer."""

import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty, StringProperty

from . import clients, code_filter, connection
from .server import HOST

DEFAULT_PORT = 9877
STATUS_INTERVAL = 0.5


def _preferences(context=None):
    return (context or bpy.context).preferences.addons[__package__].preferences


def _mark_dirty(_self, context):
    context.preferences.is_dirty = True  # so Blender saves them on exit


class PUPPETEER_Preferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    port: IntProperty(
        name="Port", description="Port on 127.0.0.1. After changing it, add the address to your clients again",
        default=DEFAULT_PORT, min=1024, max=65535, options=set(), update=_mark_dirty)
    connect_on_start: BoolProperty(
        name="Connect on Startup", description="Connect whenever Blender starts",
        default=False, options=set(), update=_mark_dirty)
    use_filter: BoolProperty(
        name="Limit Code to the Scene",
        description="Code from clients can change the scene and use files in the folder below, nothing else. "
                    "Without it, code can do anything you can do on this computer",
        default=True, options=set(), update=_mark_dirty)
    folder: StringProperty(
        name="Folder", description="The only folder code can read and write: textures, renders, exports",
        default=code_filter.default_folder(), subtype="DIR_PATH", options=set(), update=_mark_dirty)

    def draw(self, _context):
        _draw_settings(self.layout, self)


class PUPPETEER_OT_connect(bpy.types.Operator):
    bl_idname = "puppeteer.connect"
    bl_label = "Connect"
    bl_description = "Let Claude or Codex work in this Blender window"

    def execute(self, context):
        if not connection.connect(_preferences(context).port):
            self.report({"ERROR"}, connection.error)
            return {"CANCELLED"}
        return {"FINISHED"}


class PUPPETEER_OT_disconnect(bpy.types.Operator):
    bl_idname = "puppeteer.disconnect"
    bl_label = "Disconnect"
    bl_description = "Stop accepting calls"

    def execute(self, _context):
        connection.disconnect()
        return {"FINISHED"}


class PUPPETEER_OT_copy_address(bpy.types.Operator):
    bl_idname = "puppeteer.copy_address"
    bl_label = "Copy Address"
    bl_description = "Copy the server address for any MCP client. It contains your access key"

    def execute(self, context):
        context.window_manager.clipboard = connection.address(_preferences(context).port)
        self.report({"INFO"}, "Address copied")
        return {"FINISHED"}


class PUPPETEER_OT_add_to_client(bpy.types.Operator):
    bl_idname = "puppeteer.add_to_client"
    bl_label = "Add to Client"
    bl_description = "Save the address in this client. Needed once; its new sessions will see Blender"

    client: EnumProperty(items=[(key, client[0], "") for key, client in clients.CLIENTS.items()])

    def execute(self, context):
        problem = clients.add(self.client, connection.address(_preferences(context).port))
        if problem:
            self.report({"ERROR"}, problem)
            return {"CANCELLED"}
        name = clients.CLIENTS[self.client][0]
        self.report({"INFO"}, f"Added. Start a new {name} session to use Blender")
        return {"FINISHED"}


class PUPPETEER_PT_panel(bpy.types.Panel):
    bl_idname = "PUPPETEER_PT_panel"
    bl_label = "Blender Puppeteer"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Puppeteer"

    def draw(self, context):
        layout = self.layout
        connected = connection.is_connected()

        button = layout.row()
        button.scale_y = 1.5
        if connected:
            button.operator(PUPPETEER_OT_disconnect.bl_idname, icon="UNLINKED")
        else:
            button.operator(PUPPETEER_OT_connect.bl_idname, icon="LINKED")

        status = layout.column(align=True)
        if connection.error:
            status.alert = True
            status.label(text=connection.error, icon="ERROR")
        elif connected:
            status.label(text=f"Connected, {HOST}:{_preferences(context).port}", icon="CHECKMARK")
            status.label(text=connection.client() or "Waiting for a client", icon="BLANK1")
        else:
            status.label(text="Not connected", icon="RADIOBUT_OFF")

        setup = layout.column(align=True)
        for key, client in clients.CLIENTS.items():
            setup.operator(PUPPETEER_OT_add_to_client.bl_idname, text=f"Add to {client[0]}", icon="ADD").client = key
        setup.operator(PUPPETEER_OT_copy_address.bl_idname, icon="COPYDOWN")

        _draw_settings(layout, _preferences(context))


def _draw_settings(layout, preferences):
    column = layout.column()
    row = column.row()
    row.enabled = not connection.is_connected()
    row.prop(preferences, "port")
    column.prop(preferences, "connect_on_start")
    column.prop(preferences, "use_filter")
    if preferences.use_filter:
        column.prop(preferences, "folder", text="")
    else:
        warning = column.row()
        warning.alert = True
        warning.label(text="Code can reach all your files", icon="ERROR")


_shown = None


def _refresh_status():
    """Redraw the sidebar when a client appears; its calls arrive on other threads."""
    global _shown
    status = (connection.is_connected(), connection.client(), connection.error)
    if status != _shown:
        _shown = status
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()
    return STATUS_INTERVAL


def _connect_on_start():
    if _preferences().connect_on_start:
        connection.connect(_preferences().port)


_CLASSES = (
    PUPPETEER_Preferences,
    PUPPETEER_OT_connect,
    PUPPETEER_OT_disconnect,
    PUPPETEER_OT_copy_address,
    PUPPETEER_OT_add_to_client,
    PUPPETEER_PT_panel,
)


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    if not bpy.app.background:  # without a window, timers never run and calls would hang
        bpy.app.timers.register(_refresh_status, persistent=True)
        bpy.app.timers.register(_connect_on_start, first_interval=0.5, persistent=True)


def unregister():
    connection.disconnect()
    for timer in (_refresh_status, _connect_on_start):
        if bpy.app.timers.is_registered(timer):
            bpy.app.timers.unregister(timer)
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
