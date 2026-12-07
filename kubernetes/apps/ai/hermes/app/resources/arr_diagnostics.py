"""Explain import rejections without changing Sonarr or Radarr settings."""

import re


SUMMARY_TITLES = {
    "One or more episodes expected in this release were not imported or missing from the release",
    "One or more movies expected in this release were not imported or missing",
}
METADATA_REASONS = {
    "Episode has a TBA title and recently aired",
    "Episode does not have a title and recently aired",
}
ARCHIVE_REASONS = {
    "Found archive file, might need to be extracted",
    "File is still being unpacked",
}

LOCK_REASONS = (
    "locked file", "currently locked by another process", "file is being used by another process",
)

# Check these in priority order. A strong rejection takes priority over an
# incidental sample or a warning that may clear by itself.
DIAGNOSES = (
    (
        ("not enough free space", "no space left on device", "disk is full"),
        "The library volume has too little free space for the import.",
        "Check library free space and confirm when to retry.",
    ),
    (
        ("permission issues", "permission denied", "access is denied", "unauthorizedaccessexception"),
        "The app reported a permission error while importing.",
        "Check the app's access to the download and library folders before approving a retry.",
    ),
    (
        ("root folder missing", "root folder is missing", "root folder does not exist"),
        "The app could not find the library root folder.",
        "Confirm the library mount and root folder before approving a retry.",
    ),
    (
        ("remote path mapping", "not a valid local path", "doesn't contain intermediate path"),
        "The app cannot use the path from the download client.",
        "Confirm the local download path and remote path mapping.",
    ),
    (
        ("path does not exist or is not accessible",),
        "The app could not open the download path.",
        "Check the download mount and permissions before approving a retry.",
    ),
    (
        ("recycle bin",),
        "The app could not move an existing library file to the recycle bin.",
        "Check the recycle bin path and permissions before approving another import.",
    ),
    (
        ("was matched to series by id", "was matched to movie by id"),
        "The app found a match by ID in grab history. The release title did not confirm the match.",
        "Confirm the release title and episode or movie before approving a manual import.",
    ),
    (
        ("title mismatch", "multiple series", "ambiguous series", "unable to import automatically",
         "unable to parse download", "unknown series", "unknown movie"),
        "The app could not match the release title to one library item.",
        "Confirm which series or movie the release contains before approving a manual import.",
    ),
    (
        ("unexpected considering the", "not found in the grabbed release", "different season",
         "determine season of file", "episode mappings on thexem", "all episodes in seasons",
         "does not have an absolute episode number", "contains more episodes than this file"),
        "The app could not verify the episode list or movie against the grab and library.",
        "Confirm the file's content and exact library item before approving an import.",
    ),
    (
        ("not a custom format upgrade",),
        "The release does not improve the current file's custom format score.",
        "Confirm whether to keep the library file or review the quality profile.",
    ),
    (
        ("not an upgrade for existing", "not a quality revision upgrade"),
        "The app judged the release equal to or worse than the existing library file.",
        "Confirm whether to keep the current library file.",
    ),
    (
        ("already imported", "already been imported", "destination already exists"),
        "The app reports a prior import or a file at the destination.",
        "Confirm that the library has the expected file before changing the queue item.",
    ),
    (
        LOCK_REASONS,
        "Another process has locked the file.",
        "Check whether extraction or another process still uses the file before approving a retry.",
    ),
    (
        tuple(reason.casefold() for reason in sorted(ARCHIVE_REASONS)),
        "The app found an archive or a file that extraction is still writing.",
        "Check the Unpackerr result before approving a retry.",
    ),
    (
        tuple(reason.casefold() for reason in sorted(METADATA_REASONS)),
        "Sonarr is waiting for the episode provider to publish a title.",
        "Check the UTC air time and confirm whether to keep waiting for the title.",
    ),
    (
        ("unable to determine if file is a sample", "no audio tracks detected", "mediainfo",
         "cannot read media", "invalid video file"),
        "The app could not verify usable media or found no audio tracks.",
        "Check that the video plays before approving a retry or replacement search.",
    ),
    (
        ("single episode split into multiple files", "suspected multi-part file"),
        "The app found media split across multiple files.",
        "Confirm the intended file or approve a search for a single-file release.",
    ),
    (
        ("no files found are eligible for import",),
        "The app found no files it could import from the download path.",
        "Check the completed folder and its extracted video before approving a retry.",
    ),
    (
        ("wasn't grabbed by",),
        "The app found no matching grab and no download-client category.",
        "Confirm the download-client category and intended library item.",
    ),
)
SENSITIVE_DETAIL = re.compile(
    r"[/\\@]|\b(?:auth(?:orization|key)?|bearer|cookie|api[ _-]*key|token|pass(?:word|key)?|secret|"
    r"credentials?)\b|\bkey\s*[:=]|\b[a-zA-Z0-9+=_-]{24,}\b",
    re.IGNORECASE,
)


def queue_reasons(rows):
    """Return the queue's specific messages and non-summary headings."""
    reasons = set()
    for row in rows:
        for status in row.get("statusMessages") or ():
            messages = status.get("messages") or ()
            if messages:
                reasons.update(
                    message.strip() for message in messages if isinstance(message, str) and message.strip()
                )
            else:
                title = status.get("title")
                if isinstance(title, str) and title.strip() and title.strip() not in SUMMARY_TITLES:
                    reasons.add(title.strip())
    return reasons


def temporary_metadata(reasons):
    """Return true only when every reason is a temporary title rejection."""
    return bool(reasons) and all(reason in METADATA_REASONS for reason in reasons)


def temporary_lock(reasons):
    """Return true when all reported failures are file locks."""
    return bool(reasons) and all(any(match in reason.casefold() for match in LOCK_REASONS) for reason in reasons)


def safe_detail(reason):
    detail = " ".join("".join(char if char.isprintable() else " " for char in reason).split())
    if SENSITIVE_DETAIL.search(detail):
        return ""
    detail = " ".join(detail.split()[:14])[:110].strip()
    return re.sub(r'[^\w .,+()!?-]', '', detail).strip()


def diagnose(reasons):
    """Return a specific finding and an operator decision for the queue."""
    normalized = {reason.casefold(): reason for reason in sorted(reasons)}
    matches = []
    remaining = set(normalized)
    for known, finding, next_step in DIAGNOSES:
        matching = {reason for reason in remaining if any(phrase in reason for phrase in known)}
        if matching:
            matches.append((finding, next_step))
            remaining = remaining - matching

    if "sample" in remaining:
        matches.append((
            "The app reports a sample. The files need a separate sample-only check.",
            "Check whether the download also contains the full video or an archive.",
        ))
        remaining = remaining - {"sample"}
    if matches:
        finding, next_step = matches[0]
        if len(matches) > 1:
            finding += f" {matches[1][0]}"
        return finding, next_step

    detail = next((safe for reason in sorted(remaining) if (safe := safe_detail(normalized[reason]))), "")
    if detail:
        return (
            f'The app reported an unrecognized import error. “{detail}”',
            "Review the exact queue error and confirm the next import action.",
        )
    return (
        "The app did not report a specific import rejection I could identify.",
        "Check the import details in the queue and confirm the next action.",
    )
