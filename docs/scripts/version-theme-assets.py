"""Give published theme files content-specific URLs so cached files match the page."""
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from sys import argv
import tomllib

docs = Path(__file__).resolve().parents[1]
book = Path(argv[1])
config = tomllib.loads((docs / "book.toml").read_text())["output"]["html"]
replacements = {}
for name in config["additional-css"] + config["additional-js"]:
    asset = book / name
    digest = sha256(asset.read_bytes()).hexdigest()[:12]
    versioned = asset.with_name(f"{asset.stem}.{digest}{asset.suffix}")
    # Older pages can still request the original filename.
    copyfile(asset, versioned)
    replacements[name + '"'] = versioned.relative_to(book).as_posix() + '"'

for page in book.rglob("*.html"):
    html = page.read_text()
    for original, versioned in replacements.items():
        html = html.replace(original, versioned)
    page.write_text(html)
