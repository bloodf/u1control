"""Build the OrcaSlicer plugin as a pure-Python wheel: dist/u1control_any.whl.

Layout inside the wheel: u1control/__init__.py (plugin.py), one module per helper, _assets.py (the PNG tab
icon as a constant) and app.html, app.js, app.css (the compiled page's shell, script and styles as plain files, read with pkgutil.get_data). The sources keep plain imports (`import u1`) so
they run and test in place; the build rewrites them to package-relative form in the wheel copies.
Nothing is executed or compiled at load time; the wheel is plain importable source. Zip timestamps
are fixed so equal sources give equal bytes.
"""

import ast
import argparse
import base64
import hashlib
import io
import re
import sys
import tokenize
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "u1control"
FOUNDATION = ROOT / "ui" / "node_modules" / "@orca-plugins" / "ui-foundation"   # the pinned tag, after npm ci
MODULES = ("locks", "filmatch", "projectsync", "pagehost", "mesh", "wizard", "trays", "i18n_text_pl", "i18n_text_cs", "i18n_text_wave7", "i18n_text_towerless", "i18n_text_ru", "i18n_text_fr", "i18n_text_cloud", "i18n_text_multiace", "i18n_text", "i18n", "bridge", "moonraker", "wave7", "discover", "u1", "standby", "wave7_ops", "gcode", "towerless", "swapless", "striptest", "extended", "spoolman", "settings", "guide", "spooler_bridge", "peers", "usage", "files", "towerless_ops", "multiace_preflight", "preview", "agent", "stockview", "requirements", "copies", "snapcloud", "mqtt", "snapid", "cloudlink", "camera", "service", "fleet", "mcp_ops", "plugin_globals", "plugin_bridge", "plugin_agent", "plugin_scripts")  # dependency order (the plugin_* parts import the plugin itself)
ART = ("toolhead-light-256.webp", "toolhead-dark-256.webp", "toolhead-filament-mask-256.webp")   # plugin.ART
PAGE_ASSETS = ("app.js", "app.css")   # plugin.ASSETS: no WebView cap applies, they come over the page's messages
PY_LIMIT = 150_000   # Orca Cloud's review rejects files over 150 kB: every .py the wheel carries stays under it (U1-003)
PAGE_LIMIT = int(1_572_864 * 0.9)   # 90% of what OrcaSlicer's WebView2 on Windows shows (plugin.WEBVIEW_PAGE_LIMIT)


def page_html(name):
    """ui/<name> as shipped: the compiled page draws its icons from the shared foundation (no icon map to inject)."""
    text = (SRC / "ui" / name).read_text("utf-8")
    if len(text.encode("utf-8")) > PAGE_LIMIT:   # the boot data still has to fit, or Windows shows a blank window
        raise SystemExit("ui/%s is %d bytes, over the %d-byte page limit" % (name, len(text.encode("utf-8")), PAGE_LIMIT))
    return text


def check_py_size(path, data):
    if len(data) >= PY_LIMIT:
        raise SystemExit("%s is %d bytes, over Orca Cloud's %d-byte review limit: split it" % (path, len(data), PY_LIMIT))


def relative_imports(source):
    """`import X` -> `from . import X`, `from X import` -> `from .X import` for our modules."""
    names = "|".join(MODULES)
    source = re.sub(r"^(\s*)import (%s)(?: as (\w+))?\s*$" % names,
                    lambda m: "%sfrom . import %s%s" % (m[1], m[2], " as " + m[3] if m[3] else ""), source, flags=re.M)
    return re.sub(r"^(\s*)from (%s) import " % names, r"\1from .\2 import ", source, flags=re.M)


def strip_comments(text):
    """Drop comments (whole-line ones blanked, trailing ones cut) and blank docstrings to "" (tokenize and ast, so a
    '#' inside a string stays): the wheel stays within its budget, and every line keeps its number, so a traceback
    from OrcaSlicer still points at the source line."""
    lines = text.split("\n")
    for tok in tokenize.generate_tokens(io.StringIO(text).readline):
        row, col = tok.start[0] - 1, tok.start[1]
        if tok.type == tokenize.COMMENT:   # one token per line; a comment is the line's last token
            lines[row] = "" if lines[row].lstrip().startswith("#") else lines[row][:col].rstrip()
    lines = "\n".join(lines).split("\n")
    for node in ast.walk(ast.parse("\n".join(lines))):
        body = getattr(node, "body", None)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and body \
                and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                and isinstance(body[0].value.value, str):
            doc = body[0].value
            first, last = doc.lineno - 1, doc.end_lineno - 1
            head, tail = lines[first][:doc.col_offset], lines[last][doc.end_col_offset:]
            lines[first:last + 1] = [head + '""' + tail] + [""] * (last - first)
    return "\n".join(lines)


def compact_translations(sources):
    """Like the Vue build, keep one set of shared English keys in the wheel. Preserve later additions."""
    def catalog(name, lang):
        return next(node for node in ast.parse(sources[name]).body
                    if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict)
                    and isinstance(node.targets[0], ast.Name) and node.targets[0].id == lang)

    # PL, CS, RU and FR start with the same base texts, in different orders. PL.update adds more later.
    keys = tuple(ast.literal_eval(catalog("i18n_text_pl", "PL").value))
    for lang in ("CS", "RU", "FR"):
        name = "i18n_text_" + lang.lower()
        node = catalog(name, lang)
        texts = ast.literal_eval(node.value)
        values = tuple(texts.pop(key) for key in keys)
        packed = ["from i18n_text_pl import PL",
                  f"{lang} = dict(zip(tuple(PL)[:{len(keys)}], {values!r}, strict=True))"]
        if texts:
            packed.append(f"{lang}.update({texts!r})")
        lines = sources[name].split("\n")
        lines[node.lineno - 1:node.end_lineno] = packed + [""] * (node.end_lineno - node.lineno + 1 - len(packed))
        sources[name] = "\n".join(lines)


def wheel_files(project):
    """{path inside the wheel: bytes}, without the dist-info."""
    version = project["version"]
    plugin = (SRC / "plugin.py").read_text("utf-8")
    if plugin.count('VERSION = "0.0.0-dev"') != 1:
        raise SystemExit("plugin.py must contain exactly one VERSION placeholder")
    plugin = plugin.replace('VERSION = "0.0.0-dev"', "VERSION = %r" % version)
    sources = {"__init__": plugin, **{m: (SRC / (m + ".py")).read_text("utf-8") for m in MODULES}}
    compact_translations(sources)
    icon = (SRC / "ui" / "icon.png").read_bytes()   # tab icon, 40x40 from the brand tile
    # Base64 deflates closer to the PNG size than a Python literal with escaped bytes.
    assets = "import base64\nICON_PNG = base64.b64decode(%r)\n" % base64.b64encode(icon)
    sources["_assets"] = "# Generated by scripts/build.py from src/u1control/ui.\n" + assets
    files = {}
    for name, text in sources.items():
        text = strip_comments(relative_imports(text)) if name != "_assets" else text
        ast.parse(text, name + ".py")   # syntax check only
        files["u1control/%s.py" % name] = text.encode("utf-8")
        check_py_size("u1control/%s.py" % name, files["u1control/%s.py" % name])
    files["u1control/app.html"] = page_html("app.html").encode("utf-8")   # the compiled Vue page's shell (ui/, npm run build), as a plain file
    for name in PAGE_ASSETS:   # its script and styles, which the shell asks the plugin for (plugin.asset_reply)
        files["u1control/" + name] = (SRC / "ui" / name).read_bytes()
    for name in ART:   # the start wizard's toolhead art (ui-foundation assets/toolhead), read with pkgutil like the page
        files["u1control/" + name] = (SRC / "ui" / name).read_bytes()
    return files


def dist_info(project, files):
    di = "%s-%s.dist-info/" % (project["name"], project["version"])
    meta = {
        di + "METADATA": "\n".join([
            "Metadata-Version: 2.1",
            "Name: " + project["name"],
            "Version: " + project["version"],
            "Summary: " + project["description"],
            "Author: " + project["authors"][0]["name"],
            "License: " + project["license"],
            "Requires-Python: " + project["requires-python"],
            "",
        ]),
        di + "WHEEL": "Wheel-Version: 1.0\nGenerator: u1control scripts/build.py\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        di + "top_level.txt": "u1control\n",
    }
    meta = {k: v.encode("utf-8") for k, v in meta.items()}
    # the Vue page bundles Vue, Reka UI, Floating UI, VueUse, TanStack Virtual, aria-hidden, ohash, Tailwind CSS, clsx, tailwind-merge, Lucide icons and the Manrope font (OFL): their notices travel with the wheel, next to our LICENSE
    meta[di + "licenses/LICENSE"] = (ROOT / "LICENSE").read_bytes()
    # the Dashboard's printer photo is Snapmaker's product image: its credit travels too
    meta[di + "licenses/NOTICE.md"] = (ROOT / "NOTICE.md").read_bytes()
    bundled = sorted((FOUNDATION / "licenses").glob("*.txt"))
    if len(bundled) < 12 or not (FOUNDATION / "LICENSE").is_file():
        sys.exit("ui/node_modules has no complete ui-foundation licences: run npm ci in ui/ first")
    for lic in bundled:
        meta[di + "licenses/" + lic.name] = lic.read_bytes()
    # mesh.py, wizard.py, filmatch.py (generated from its python/) and the page's shared parts come from Orca UI Foundation
    # (MIT, the version pinned in ui/package.json): its own licence travels too, as in the other plugins' wheels
    meta[di + "licenses/Orca-UI-Foundation.txt"] = (FOUNDATION / "LICENSE").read_bytes()
    record = []
    for path, data in {**files, **meta}.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        record.append("%s,sha256=%s,%d" % (path, digest, len(data)))
    record.append(di + "RECORD,,")
    meta[di + "RECORD"] = ("\n".join(record) + "\n").encode("utf-8")
    return meta


def build(out_dir=ROOT / "dist", release_tag=None):
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
    if release_tag is not None and release_tag.lstrip("v") != project["version"]:
        raise SystemExit("tag %s does not match version %s" % (release_tag, project["version"]))
    files = wheel_files(project)
    files.update(dist_info(project, files))
    out_dir.mkdir(parents=True, exist_ok=True)
    artifact = out_dir / "u1control_any.whl"
    with zipfile.ZipFile(artifact, "w", zipfile.ZIP_DEFLATED) as z:
        for path, data in files.items():
            info = zipfile.ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, data, compresslevel=9)   # smallest deflate; still byte-for-byte reproducible
    digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
    (out_dir / "SHA256SUMS").write_text("%s  %s\n" % (digest, artifact.name), "utf-8")
    return artifact


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-tag")
    print(build(release_tag=parser.parse_args().release_tag))
