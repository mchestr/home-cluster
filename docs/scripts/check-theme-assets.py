"""Check the theme URLs in the Pages artifact against the original builds."""
from hashlib import sha256
from html.parser import HTMLParser
from os.path import relpath
from pathlib import Path
from subprocess import check_output
from sys import argv
import tomllib

original, site = map(Path, argv[1:])
# This is the last main revision whose pages loaded unversioned theme files.
legacy = "54f09bea9f3119c657d3963cf501177382d23269"


def theme_files(config):
    html = tomllib.loads(config)["output"]["html"]
    return html.get("additional-css", []) + html.get("additional-js", [])


def historical(path):
    return check_output(["git", "show", f"{legacy}:docs/{path}"])


def check_bytes(path, expected):
    if path.read_bytes() != expected:
        raise ValueError(f"Incorrect asset contents: {path}")


class ThemeReferences(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.urls = {".js": set(), ".css": set()}
        self.feed(page.read_text())
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script" and attrs.get("src"):
            self.urls[".js"].add(attrs["src"])
        elif tag == "link" and attrs.get("href"):
            if "stylesheet" in (attrs.get("rel") or "").lower().split():
                self.urls[".css"].add(attrs["href"])


for name in theme_files(historical("book.toml").decode()):
    check_bytes(site / name, historical(name))

rack = Path("assets/rack-map.svg")
check_bytes(site / rack, historical(f"src/{rack}"))

current = {}
for name in theme_files(Path("docs/book.toml").read_text()):
    path = Path(name)
    data = (original / path).read_bytes()
    digest = sha256(data).hexdigest()[:12]
    versioned = path.with_name(f"{path.stem}.{digest}{path.suffix}")
    check_bytes(site / versioned, data)
    current[path] = versioned

unreferenced = set(current)
for page in original.rglob("*.html"):
    relative = page.relative_to(original)
    before = ThemeReferences(page)
    after = ThemeReferences(site / relative)
    for path, versioned in current.items():
        plain = relpath(path, relative.parent)
        hashed = relpath(versioned, relative.parent)
        if plain not in before.urls[path.suffix]:
            continue
        unreferenced.discard(path)
        if plain in after.urls[path.suffix] or hashed not in after.urls[path.suffix]:
            raise ValueError(f"{relative} must load {versioned}")

if unreferenced:
    raise ValueError(f"No page loads these configured theme files: {sorted(unreferenced)}")
