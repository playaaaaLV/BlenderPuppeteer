# SPDX-License-Identifier: GPL-3.0-or-later
"""Turns a folder with the released zip into the website, which is also a Blender extension repository.

python site/build.py <folder> <blender_ext.py> <address of the website>
"""

import json
import shutil
import string
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlencode

folder, generator, address = Path(sys.argv[1]), sys.argv[2], sys.argv[3].rstrip("/") + "/"
here = Path(__file__).parent

subprocess.run([sys.executable, generator, "server-generate", "--repo-dir", folder], check=True)
packages = json.loads((folder / "index.json").read_text(encoding="utf-8"))["data"]
if len(packages) != 1:
    sys.exit(f"Expected one zip in {folder}, found {len(packages)}")
package = packages[0]

# Blender reads these arguments when the link is dropped on its window.
arguments = urlencode({"repository": "./index.json", "blender_version_min": package["blender_version_min"]})
page = string.Template((here / "index.html").read_text(encoding="utf-8"))
(folder / "index.html").write_text(page.substitute(
    address=address,
    download=f"{package['archive_url']}?{arguments}".replace("&", "&amp;"),
    version=package["version"],
    blender=package["blender_version_min"].removesuffix(".0"),
), encoding="utf-8")
shutil.copy(here.parent / "docs/cover.png", folder)
shutil.copy(here / "marionette.mp4", folder)
