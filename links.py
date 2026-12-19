#!/usr/bin/env python3
"""
ARACHNID - BROKEN REFERENCES  (looks only, never changes anything)
==================================================================
    python links.py [folder]

A page that asks for a file that does not exist is broken for every visitor: a missing picture, a missing
script, a missing style sheet.  This tool reads every HTML and CSS file, collects every file it points to, and
checks that the file is really there.  It uses the same browser-correct path rules as the duplicate merger.

How sure it is
  CRITICAL  a path written relative to the page (images/a.png, ../css/site.css) that leads nowhere
  WARNING   a path starting with /  that leads nowhere in the project - it might be created by the build
Links to other sites, #anchors, mailto:, data: and template placeholders are ignored.
"""
import argparse
import json
import posixpath
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import dedupe  # noqa: E402
import ledger  # noqa: E402
import syntaxcheck  # noqa: E402

TEMPLATE = re.compile(r"\{\{|\{%|<%|<\?|\$\{|\[\[|#\{|%\{|\{\$")
HAS_EXT = re.compile(r"\.[A-Za-z0-9]{1,6}$")
NAME_BEFORE = re.compile(r"""\b(src|href|poster|data-src|data-poster|data-bg|xlink:href)\s*=\s*['"]?$""", re.I)
SKIP_SCHEME = re.compile(r"^(?:[a-z][a-z0-9+.\-]*:|//|#)", re.I)
NOT_A_PATH = re.compile(r"[\[\](){}`+;,\s]")      # songs[i].blob, url(x), a + b ... are code, not file names
SCRIPT_BLOCK = re.compile(r"<script\b[^>]*>(.*?)</script\s*>", re.I | re.S)


def script_ranges(text):
    return [(m.start(1), m.end(1)) for m in SCRIPT_BLOCK.finditer(text)]


def in_ranges(pos, ranges):
    return any(a <= pos < b for a, b in ranges)


def declared_packages(root):
    """Package names the project installs (package.json) - files inside node_modules/<package>/ come from there."""
    names = set()
    try:
        pj = json.loads((Path(root) / "package.json").read_text(encoding="utf-8-sig"))
        for k in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
            names.update((pj.get(k) or {}).keys())
    except (OSError, ValueError, AttributeError):
        pass
    return names


def package_of(path):
    """'node_modules/@fontsource/press-start-2p/index.css' -> '@fontsource/press-start-2p'"""
    i = path.find("node_modules/")
    if i < 0:
        return None
    parts = path[i + len("node_modules/"):].split("/")
    if not parts or not parts[0]:
        return None
    return "/".join(parts[:2]) if parts[0].startswith("@") and len(parts) > 1 else parts[0]


VITE_CONFIG = re.compile(r"^(?:.*/)?(?:electron\.)?vite(?:st)?\.config\.(?:js|ts|mjs|mts|cjs|cts)$")
_CFG_PATH = r"""(?:resolve\([^,()]*,\s*|join\([^,()]*,\s*)?['"]([^'"]*)['"]\)?"""
VITE_ROOT = re.compile(r"\broot\s*:\s*" + _CFG_PATH)
VITE_PUBLIC = re.compile(r"\bpublicDir\s*:\s*(?:false\b|" + _CFG_PATH + ")")


def _clean_dir(base, d):
    d = posixpath.normpath(posixpath.join(base, d.replace("\\", "/")))
    return "" if d in (".", "") else d.strip("/")


def vite_public_dirs(project):
    """Vite serves its public folder (default <root>/public, or publicDir in the config) at the site root:
    <img src="./icon.png"> on a page in <root> loads <publicDir>/icon.png.  Returns [(vite root, public dir)]."""
    pairs = []
    for rel in project.files:
        if not VITE_CONFIG.match(rel):
            continue
        try:
            text = (project.root / rel).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        base = posixpath.dirname(rel)
        roots = [_clean_dir(base, m.group(1)) for m in VITE_ROOT.finditer(text) if m.group(1) is not None]
        publics = [m for m in VITE_PUBLIC.finditer(text)]
        if not roots:
            roots = [base.strip("/")]
        for r in roots:
            if publics:
                for m in publics:
                    if m.group(1) is not None:                     # publicDir: false turns it off
                        pairs.append((r, _clean_dir(base, m.group(1))))
            else:
                pairs.append((r, (r + "/public").strip("/")))
    return pairs


def from_public_dir(pairs, page, raw, exists):
    raw = raw.replace("\\", "/")
    target = raw.lstrip("/") if raw.startswith("/") else posixpath.normpath(posixpath.join(posixpath.dirname(page), raw))
    for vroot, pub in pairs:
        if raw.startswith("/"):
            sub = target
        elif not vroot:
            sub = target
        elif target.startswith(vroot + "/"):
            sub = target[len(vroot) + 1:]
        else:
            continue
        if exists(posixpath.join(pub, sub) if pub else sub):
            return True
    return False


# A server route that hands out files under a prefix:  @app.get("/static/{path:path}"),  app.mount("/static", ...),
# app.use("/static", express.static(...)),  static_url_path="/static".  The page then asks for /static/x and the
# server answers from a folder of its own choosing - usually the page's own folder or one above it.
SERVE_ROUTE = re.compile(r"""@\w+(?:\.\w+)*\.(?:get|route|api_route)\(\s*['"](/[\w.-]+(?:/[\w.-]+)*)/[{<]"""
                         r"""|\.mount\(\s*['"](/[\w.-]+(?:/[\w.-]+)*)['"]"""
                         r"""|\.use\(\s*['"](/[\w.-]+(?:/[\w.-]+)*)['"]\s*,\s*(?:express|serve)[\w.]*[Ss]tatic"""
                         r"""|static_url_path\s*=\s*['"](/[\w.-]+(?:/[\w.-]+)*)['"]""")
SERVER_EXT = ("py", "js", "mjs", "cjs", "ts")


def served_prefixes(project):
    out = set()
    for rel in project.files:
        if rel.rsplit(".", 1)[-1].lower() not in SERVER_EXT or "node_modules/" in rel or project.files[rel] > 3_000_000:
            continue
        try:
            text = (project.root / rel).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for m in SERVE_ROUTE.finditer(text):
            p = next(g for g in m.groups() if g)
            if p.strip("/"):
                out.add(p.rstrip("/"))
    return out


def from_served_route(prefixes, page, raw, exists):
    """/static/fonts/a.woff2 on web/app.css, with a server route for /static: the file is web/fonts/a.woff2."""
    raw = raw.replace("\\", "/")
    if not raw.startswith("/"):
        return False
    for p in prefixes:
        if not raw.startswith(p + "/"):
            continue
        rest = raw[len(p) + 1:]
        d = posixpath.dirname(page)
        while True:
            if exists(posixpath.join(d, rest) if d else rest):
                return True
            if not d:
                break
            d = posixpath.dirname(d)
    return False


def tag_before(text, pos):
    i = text.rfind("<", 0, pos)
    if i < 0:
        return ""
    m = re.match(r"<\s*/?\s*([A-Za-z][\w:-]*)", text[i:i + 40])
    return m.group(1).lower() if m else ""


def check(root):
    project = dedupe.Project(root)
    files = project.files
    by_name = {}
    for rel in files:
        by_name.setdefault(posixpath.basename(rel).lower(), []).append(rel)
    exists = lambda p: p in files
    lower = {}
    for f in files:
        lower.setdefault(f.lower(), f)
    exists_ci = lambda p: p.lower() in lower
    packages = declared_packages(root)
    public = vite_public_dirs(project)
    served = served_prefixes(project)
    out = []
    pages = 0
    for rel, size in files.items():
        ext = rel.rsplit(".", 1)[-1].lower() if "." in rel else ""
        if ext not in ("html", "htm", "css") or size > 3_000_000:
            continue
        try:
            text = (project.root / rel).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if syntaxcheck.is_server_template(rel, text):
            continue                       # href="{contextRoot}favicon.ico": the server decides where the files are
        pages += 1
        scripts = script_ranges(text) if ext in ("html", "htm") else []
        # <base href="..."> moves every relative path of the page somewhere else - only paths from the root are checked
        has_base = ext in ("html", "htm") and re.search(r"<base\s[^>]*href", text, re.I)
        for r in dedupe.find_refs(rel, text):
            raw, _s = dedupe.split_suffix(r.raw)
            if r.kind not in ("attr", "url", "srcset") or not raw or SKIP_SCHEME.match(raw) or TEMPLATE.search(raw):
                continue
            if not HAS_EXT.search(raw) or NOT_A_PATH.search(raw):
                continue
            if r.kind == "attr":
                if not NAME_BEFORE.search(text[max(0, r.start - 24):r.start]):
                    continue
                # inside a <script>: "audio.src = track.url" is code; only a quoted text ('img/a.png') can be a file name
                if in_ranges(r.start, scripts) and text[r.start - 1:r.start] not in ("'", '"'):
                    continue
                if tag_before(text, r.start) in ("a", "area", "form", "meta", "base"):
                    continue                               # links to other pages may be served by routes
            if has_base and not raw.startswith("/"):
                continue
            if dedupe.resolve(project, r, exists):
                continue
            if public and from_public_dir(public, rel, raw, exists):
                continue                                   # served from the Vite public folder at the site root
            if served and from_served_route(served, rel, raw, exists):
                continue                                   # a server route hands out this folder under that prefix
            ci = dedupe.resolve(project, r, exists_ci)
            if ci:
                real = lower[ci[0][0].lower()]
                out.append({"file": rel, "line": text.count("\n", 0, r.start) + 1, "ref": r.raw, "severity": "warning", "kind": "wrong-case",
                            "note": "only the capital letters differ - the file is called %s. It works on Windows and Mac, but "
                                    "a Linux web server (where most websites live) treats them as different names and "
                                    "answers 404 (Not found)" % real})
                continue
            pkg = package_of(raw.replace("\\", "/"))
            if pkg and pkg in packages:
                continue                                   # comes from an installed package (npm install) - not missing
            line = text.count("\n", 0, r.start) + 1
            name = posixpath.basename(raw).lower()
            elsewhere = [p for p in by_name.get(name, []) if p != rel][:2]
            if pkg and pkg not in packages:
                sev, note = "critical", "the file is not there, and the package %s is not listed in package.json" % pkg
            elif raw.startswith("/") and not elsewhere:
                sev, note = "warning", "starts with / and matches nothing in the project (it may be created when the site is built)"
            else:
                sev, note = "critical", "the file is not there"
            hint = (" - a file with that name exists at %s (was it moved?)" % ", ".join(elsewhere)) if elsewhere else ""
            out.append({"file": rel, "line": line, "ref": r.raw, "severity": sev, "note": note + hint})
    return pages, out


def main():
    ap = argparse.ArgumentParser(description="Arachnid broken-reference finder (looks only)")
    ap.add_argument("root", nargs="?", default=str(HERE.parent))
    ap.add_argument("--out", default=str(HERE / "reports" / "links-report.json"))
    a = ap.parse_args()
    print("Arachnid broken-reference finder - looking at:", Path(a.root).resolve())
    pages, found = check(a.root)
    ledger.reset("links")
    for f in found:
        print("\n  %s  line %d   [%s]" % (f["file"], f["line"], f["severity"].upper()))
        print("     points to : %s" % f["ref"])
        print("     problem   : %s" % f["note"])
        if f.get("kind") == "wrong-case":
            ledger.record("links", "found", f["severity"], f["file"], f["line"], "points to %s, but %s" % (f["ref"], f["note"]),
                          "the page works on your computer and breaks once it is online", "write the name exactly as the file is named",
                          "wrong-case")
            continue
        ledger.record("links", "found", f["severity"], f["file"], f["line"], "points to %s, but %s" % (f["ref"], f["note"]),
                      "visitors get a missing picture, script or style sheet on this page",
                      "restore the file, or correct the path in the page", "missing-file")
    crit = sum(1 for f in found if f["severity"] == "critical")
    print("\n---------------- Summary ----------------")
    print("HTML/CSS files read: %d    References to missing files: %d   (critical %d, warning %d)" % (pages, len(found), crit, len(found) - crit))
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps({"root": str(Path(a.root).resolve()), "findings": found}, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
