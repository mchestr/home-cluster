"""Find completed downloads whose path warning does not emit a webhook."""

from re import fullmatch
from uuid import NAMESPACE_URL, uuid5


PAGE_SIZE = 50
MAX_PAGES = 2


def path_warning(reasons, path):
    return bool(path) and len(reasons) == 1 and next(iter(reasons)).rstrip("/") == (
        f"No files found are eligible for import in {path}"
    )


def discover_paths(arr, admit, blocked, valid_path, queue_reasons, start_page=1):
    """Register path warnings for the worker to recheck against the full queue."""
    params = {
        "status": "completed",
        "pageSize": PAGE_SIZE,
        "sortKey": "added",
        "sortDirection": "descending",
        ("includeUnknownSeriesItems" if arr.name == "sonarr" else "includeUnknownMovieItems"): "true",
    }
    by_download = {}
    next_page = 1
    for page in range(start_page, start_page + MAX_PAGES):
        result = arr.call("queue", {**params, "page": page})
        for row in result["records"][:PAGE_SIZE]:
            download_id = row.get("downloadId") or ""
            if fullmatch(r"[a-zA-Z0-9_-]{1,128}", download_id):
                by_download.setdefault(download_id.casefold(), []).append(row)
        if page * PAGE_SIZE >= result["totalRecords"]:
            next_page = 1
            break
        next_page = page + 1

    for download_id, rows in by_download.items():
        if not blocked(rows) or not path_warning(queue_reasons(rows), valid_path(rows)):
            continue
        # The app can return one record per episode. Its download time stays
        # the same across scans and distinguishes a later grab of the same release.
        row = rows[0]
        added = row.get("added") or ""
        event = uuid5(NAMESPACE_URL, f"hermes-arr-path:{arr.name}:{download_id}:{added}")
        if not admit(arr.name, row["downloadId"], str(event)):
            break
    return next_page
