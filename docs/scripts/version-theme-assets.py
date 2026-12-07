"""Give each published theme file a stable URL for its exact contents."""
from hashlib import sha256
from pathlib import Path
from subprocess import check_output
from sys import argv
import tomllib

docs = Path(__file__).resolve().parents[1]
book = Path(argv[1])


def git(*args):
    return check_output(["git", *args], cwd=docs.parent)


def assets(config):
    html = config.get("output", {}).get("html", {})
    return html.get("additional-css", []) + html.get("additional-js", [])


def write_version(name, data):
    asset = Path(name)
    if asset.is_absolute() or ".." in asset.parts:
        raise ValueError(f"Expected a relative book asset path: {name}")
    digest = sha256(data).hexdigest()[:12]
    versioned = asset.with_name(f"{asset.stem}.{digest}{asset.suffix}")
    target = book / versioned
    if target.exists():
        if target.read_bytes() != data:
            raise ValueError(f"Different files share the versioned URL {versioned}")
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return versioned.as_posix()


def retain_previous_versions():
    if git("rev-parse", "--is-shallow-repository").strip() == b"true":
        raise RuntimeError("A full checkout is required to retain published assets.")

    additions = git("log", "--first-parent", "--diff-filter=A", "--format=%H",
                    "--", "docs/scripts/version-theme-assets.py").decode().splitlines()
    if not additions:
        return
    first = additions[-1]
    # The last unversioned pages still request plain URLs from the parent revision.
    legacy = git("rev-list", "--parents", "-n1", first).decode().split()[1:2]
    changes = git("log", "--first-parent", "--format=%H", f"{first}..HEAD", "--",
                  "docs/book.toml", ":(glob)docs/**/*.css", ":(glob)docs/**/*.js")
    seen = set()
    for revision in [*legacy, first, *changes.decode().splitlines()]:
        files = {}
        for entry in git("ls-tree", "-rz", revision, "--", "docs").split(b"\0"):
            if entry:
                header, path = entry.split(b"\t", 1)
                files[path.decode()] = header.split()[2].decode()
        if revision in legacy:
            rack = "assets/rack-map.svg"
            blob = files.get(f"docs/src/{rack}")
            if blob and not (book / rack).exists():
                (book / rack).parent.mkdir(parents=True, exist_ok=True)
                (book / rack).write_bytes(git("cat-file", "blob", blob))
        config_id = files.get("docs/book.toml")
        if not config_id:
            continue
        try:
            config = tomllib.loads(git("cat-file", "blob", config_id).decode())
        except tomllib.TOMLDecodeError:
            continue  # mdBook could not publish this revision.
        for name in assets(config):
            blob = files.get(f"docs/{name}")
            if not blob:
                continue
            if revision in legacy:
                target = book / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(git("cat-file", "blob", blob))
            elif (name, blob) not in seen:
                write_version(name, git("cat-file", "blob", blob))
                seen.add((name, blob))


replacements = {}
for name in assets(tomllib.loads((docs / "book.toml").read_text())):
    versioned = write_version(name, (book / name).read_bytes())
    replacements[name + '"'] = versioned + '"'

for page in book.rglob("*.html"):
    html = page.read_text()
    for original, versioned in replacements.items():
        html = html.replace(original, versioned)
    page.write_text(html)

# Reserve the old plain URLs only after current pages point to their hashed files.
retain_previous_versions()
