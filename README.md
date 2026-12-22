# Blender Puppeteer

Lets Claude Code or Codex work in the Blender window you have open: run Python, read the scene and see the viewport.

![A hand controls a wooden marionette inside Blender](docs/cover.png)

The add-on is the MCP server itself. There is nothing to install on the client's side, only an address to save once,
and a button does that.

## Install

Blender Puppeteer needs Blender 5.1 or newer. It is tested on Windows 11.

1. Download **blender_puppeteer-1.0.0.zip** from the [latest release](https://github.com/playaaaaLV/BlenderPuppeteer/releases/latest).
2. In Blender, open **Edit > Preferences > Add-ons**, choose **Install from Disk** in the menu at the top right and pick the zip.
3. In the 3D viewport, press **N**, open the **Puppeteer** tab and click **Connect**.
4. Click **Add to Claude Code** or **Add to Codex**, then start a new session there. Restart the Codex app if it is open.

For another MCP client that supports Streamable HTTP, click **Copy Address** and paste the address there.

After that, **Connect** is all you need. Tick **Connect on Startup** to skip it too.

## Tools

| Tool | What it does |
|---|---|
| `execute_blender_code` | Runs Python and returns what it prints, or the traceback. One undo step per call |
| `get_scene_info` | Lists objects with sizes, positions, topology and more |
| `get_object_info` | Describes one object |
| `look` | Returns an image of the viewport, the camera view, several angles or animation frames |
| `bpy_api_lookup` | Looks up types, properties and operators in this Blender |
| `describe_node_type` | Lists a node's properties and sockets |
| `export_scene` | Exports to GLB, FBX, STL or OBJ |

## Security

A connected client can run any Python in Blender, with your user's access to files. Connect only when you want that.

- The server listens on `127.0.0.1` only, so other computers cannot reach it.
- The address contains a random key. Treat it like a password.
- Requests from web pages are refused.

## Troubleshooting

- **Port is in use**: another Blender is connected, or another program has the port. Disconnect it, or change **Port** and
  add the address to your clients again.
- **The client does not see Blender**: clients look for their servers when a session starts. Connect in Blender first, then
  start a new session. In Claude Code you can also reconnect `blender-puppeteer` from `/mcp`.
- **A call waits**: Blender runs one call at a time, and none while it renders.

## Development

`build.ps1` builds the zip into `dist`. To run the checks, connect a Blender that has nothing to lose, click
**Copy Address** and run:

```powershell
python tests\live_check.py <address> <folder for images>
```

The server speaks MCP 2026-07-28 and the earlier versions 2025-11-25 and 2025-06-18.

## License

GPL-3.0-or-later, see [LICENSE](LICENSE).

Based on [MCP for Blender](https://github.com/ahujasid/mcp-for-blender) by Siddharth Ahuja, changed in December 2026: the
separate server, telemetry, paid services, asset libraries and model generators are gone, and the add-on serves MCP itself.
