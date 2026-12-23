# Blender Puppeteer

Lets Claude Code or Codex work in the Blender window you have open: run Python, read the scene and see the viewport.

**By default, the AI can only touch your scene and one folder you choose, not the rest of your files.** See [Security](#security).

![A hand controls a wooden marionette inside Blender](docs/cover.png)

The add-on is the MCP server itself. There is nothing to install on the client's side, only an address to save once,
and a button does that.

## Install

Blender Puppeteer needs Blender 5.1 or newer. It is tested on Windows 11.

1. Open the [Blender Puppeteer website](https://playaaaalv.github.io/BlenderPuppeteer/).
2. Drag the **Drag into Blender** button into an open Blender window. Click **Add Repository**, tick **Check for Updates on
   Startup** and click **Create**. Blender may ask you to allow online access first.
3. Drag the button in again and click **OK**. The first drag only adds the repository, this one installs the add-on.
4. In the 3D viewport, press **N**, open the **Puppeteer** tab and click **Connect**.
5. Click **Add** next to Claude Code or Codex, then start a new session there. Restart the Codex app if it is open.

For another MCP client that supports Streamable HTTP, click **Copy Address** and paste the address there. **Remove** takes
Blender out of a client's settings again.

After that, **Connect** is all you need. Tick **Connect on Startup** to skip it too.

Blender checks for new versions when it starts if you ticked that box. Install them in **Preferences > Get Extensions**, then
click **Connect** again.

To install without the website, download the zip from the [latest release](https://github.com/playaaaaLV/BlenderPuppeteer/releases/latest)
and choose **Install from Disk** in **Preferences > Add-ons**. Blender does not find updates for a copy installed this way, so
uninstall it before you install from the website.

## Tools

| Tool | What it does |
|---|---|
| `execute_blender_code` | Runs Python in the scene and returns what it prints, or the traceback. One undo step per call |
| `get_scene_info` | Lists objects with sizes, positions, topology and more |
| `get_object_info` | Describes one object |
| `look` | Returns an image of the viewport, the camera view, several angles or animation frames |
| `bpy_api_lookup` | Looks up types, properties and operators in this Blender |
| `describe_node_type` | Lists a node's properties and sockets |
| `export_scene` | Exports to GLB, FBX, STL or OBJ |

## Security

By default, code from a client can only change the scene and use files in one folder. Everything else is refused: other
files, the network, other programs, Blender's preferences.

- The folder is shown in the panel under **Files the AI Can Use**. Put textures and models for the AI there; its renders,
  exports and copies of your file appear there too. It starts as `Blender Puppeteer` in your user folder.
- Untick **Only This Folder** to turn the filter off, for example to use another add-on. Then a client can run any Python,
  with your user's access to files. Only you can change this, not the client.
- The filter prevents accidents and makes attacks much harder, but Python has no perfect lock. It covers what a client does
  through Blender, not what Claude Code or Codex can do on their own. Your scene is not protected from changes, so save it.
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
python tests\live_check.py <address> <the folder set in the panel>
python tests\filter_check.py <address>
```

The server speaks MCP 2026-07-28 and the earlier versions 2025-11-25 and 2025-06-18.

Publishing a release with the zip attached also updates the website, which is built from `site`.

## License

GPL-3.0-or-later, see [LICENSE](LICENSE).

Based on [MCP for Blender](https://github.com/ahujasid/mcp-for-blender) by Siddharth Ahuja, changed in December 2026: the
separate server, telemetry, paid services, asset libraries and model generators are gone, and the add-on serves MCP itself.
