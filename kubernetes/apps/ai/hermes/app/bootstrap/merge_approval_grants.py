"""Apply managed Hermes tool grants and track which grants bootstrap added."""

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError


def load_yaml(document):
    loader = YAML(typ="safe", pure=True)
    # Match the YAML version Hermes uses to read the config and legacy lists.
    loader.version = (1, 1)
    return loader.load(document)


def is_string_list(value):
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def read_config(path):
    document = load_yaml(path.read_text())
    if document is None:
        return {}
    if not isinstance(document, dict):
        raise ValueError("Expected a YAML configuration mapping")
    return document


def operator_grants(raw):
    if isinstance(raw, str):
        try:
            raw = load_yaml(raw)
        except YAMLError:
            return set()
    return set(raw) if is_string_list(raw) else set()


def atomic_write(path, data, mode=0o600):
    with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        temp_path = Path(temporary.name)
        try:
            os.fchmod(temporary.fileno(), mode)
            temporary.write(data)
            temporary.flush()
            os.fsync(temporary.fileno())
            temporary.close()
            temp_path.replace(path)
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            temp_path.unlink(missing_ok=True)


def merge_grants(config, managed, state):
    raw = read_config(config).get("command_allowlist")
    wanted = read_config(managed).get("command_allowlist", [])
    try:
        previous = json.loads(state.read_text())
    except FileNotFoundError:
        previous = []
    if not is_string_list(wanted) or not is_string_list(previous):
        raise ValueError("Expected a list of approval grants")

    previous = set(previous)
    retained = operator_grants(raw) - previous
    injected = set(wanted) - retained
    effective = sorted(retained | injected)

    # Journal newly injected grants before replacing the config. If setup stops
    # between writes, the next startup can still identify every injected grant.
    pending = previous | injected
    if pending != previous:
        atomic_write(state, json.dumps(sorted(pending)).encode())
    if raw != effective:
        result = subprocess.run(
            [
                "yq",
                '.command_allowlist = (strenv(HERMES_APPROVAL_GRANTS) | from_json) | .command_allowlist style = ""',
                str(config),
            ],
            env={**os.environ, "HERMES_APPROVAL_GRANTS": json.dumps(effective)},
            capture_output=True,
            check=True,
        )
        atomic_write(config, result.stdout, stat.S_IMODE(config.stat().st_mode))
    if pending != injected:
        atomic_write(state, json.dumps(sorted(injected)).encode())


if __name__ == "__main__":
    try:
        merge_grants(*(Path(arg) for arg in sys.argv[1:]))
    except (OSError, ValueError, YAMLError, subprocess.CalledProcessError) as error:
        sys.exit(f"hermes: could not merge approval grants ({type(error).__name__})")
