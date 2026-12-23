"""Pure ``.xob.meta`` inspector and tag injector (Tier A candidate).

This module has no ``bpy`` dependency so meta inspection and tag injection can
be tested in plain Python and reused across tools.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

META_SUFFIX = ".xob.meta"

TAG_SIMPLYGON = "simplygon"
TAG_HIERARCHY = "export_scene_hierarchy"

TAG_LINES: dict[str, str] = {
    TAG_SIMPLYGON: 'Tags "simplygon"',
    TAG_HIERARCHY: "ExportSceneHierarchy 1",
}

_TAG_PATTERNS: dict[str, re.Pattern[str]] = {
    TAG_SIMPLYGON: re.compile(r'Tags\s+"[^"]*\bsimplygon\b[^"]*"', re.IGNORECASE),
    TAG_HIERARCHY: re.compile(r"\bExportSceneHierarchy\s+1\b", re.IGNORECASE),
}


@dataclass(frozen=True)
class MetaFileStatus:
    """Inspection result for one ``<collection>.xob.meta`` file."""

    collection_name: str
    meta_path: str
    exists: bool
    has_simplygon: bool
    has_hierarchy: bool
    missing_tags: tuple[str, ...]
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.exists and not self.error and not self.missing_tags

    def to_dict(self) -> dict:
        return {
            "collection": self.collection_name,
            "path": self.meta_path,
            "exists": bool(self.exists),
            "has_simplygon": bool(self.has_simplygon),
            "has_hierarchy": bool(self.has_hierarchy),
            "missing_tags": list(self.missing_tags),
            "error": self.error,
        }


def has_tag(text: str, tag_key: str) -> bool:
    """Return True when ``text`` already contains the requested tag."""
    pattern = _TAG_PATTERNS.get(tag_key)
    if pattern is None:
        raise ValueError(f"Unknown meta tag key: {tag_key}")
    return bool(pattern.search(text or ""))


def inject_tag_text(text: str, tag_key: str) -> tuple[str, bool]:
    """Insert ``tag_key`` line before the final closing brace if missing."""
    tag_line = TAG_LINES.get(tag_key)
    if tag_line is None:
        raise ValueError(f"Unknown meta tag key: {tag_key}")
    if has_tag(text, tag_key):
        return text, False
    lines = (text or "").splitlines(keepends=True)
    for idx in range(len(lines) - 1, -1, -1):
        if "}" in lines[idx]:
            if idx > 0 and not lines[idx - 1].endswith("\n"):
                lines[idx - 1] += "\n"
            lines.insert(idx, f" {tag_line}\n")
            return "".join(lines), True
    prefix = text or ""
    if prefix and not prefix.endswith("\n"):
        prefix += "\n"
    return f"{prefix}{tag_line}\n", True


def inject_tag_file(file_path: str, tag_key: str) -> bool:
    """Tag one ``.xob.meta`` file on disk. Returns True only if modified."""
    if not os.path.isfile(file_path):
        raise FileNotFoundError(f"Meta file not found: {file_path}")
    with open(file_path, "r", encoding="utf-8") as handle:
        content = handle.read()
    updated, changed = inject_tag_text(content, tag_key)
    if not changed:
        return False
    with open(file_path, "w", encoding="utf-8") as handle:
        handle.write(updated)
    return True


def expected_meta_path(collection_name: str, export_dir: str) -> str:
    """Build ``<export_dir>/<collection_name>.xob.meta``."""
    return os.path.join(export_dir, f"{collection_name}{META_SUFFIX}")


def inspect_meta_file(
    collection_name: str,
    export_dir: str,
    required_tags: tuple[str, ...] = (TAG_SIMPLYGON, TAG_HIERARCHY),
) -> MetaFileStatus:
    """Check one collection's ``.xob.meta`` file and report missing tags."""
    path = expected_meta_path(collection_name, export_dir)
    if not os.path.isfile(path):
        return MetaFileStatus(
            collection_name=collection_name,
            meta_path=path,
            exists=False,
            has_simplygon=False,
            has_hierarchy=False,
            missing_tags=tuple(required_tags),
        )
    try:
        with open(path, "r", encoding="utf-8") as handle:
            content = handle.read()
    except OSError as exc:
        return MetaFileStatus(
            collection_name=collection_name,
            meta_path=path,
            exists=True,
            has_simplygon=False,
            has_hierarchy=False,
            missing_tags=tuple(required_tags),
            error=f"{type(exc).__name__}: {exc}",
        )
    has_sg = has_tag(content, TAG_SIMPLYGON)
    has_hi = has_tag(content, TAG_HIERARCHY)
    missing = tuple(tag for tag in required_tags if not has_tag(content, tag))
    return MetaFileStatus(
        collection_name=collection_name,
        meta_path=path,
        exists=True,
        has_simplygon=has_sg,
        has_hierarchy=has_hi,
        missing_tags=missing,
    )


def inspect_collections(
    collection_names: list[str],
    export_dir: str,
    required_tags: tuple[str, ...] = (TAG_SIMPLYGON, TAG_HIERARCHY),
) -> list[MetaFileStatus]:
    """Inspect ``.xob.meta`` files for all given collection names."""
    seen: set[str] = set()
    out: list[MetaFileStatus] = []
    for name in collection_names:
        clean = str(name or "").strip()
        if not clean or clean in seen:
            continue
        seen.add(clean)
        out.append(inspect_meta_file(clean, export_dir, required_tags))
    return out


def tag_missing(
    statuses: list[MetaFileStatus],
    tag_keys: tuple[str, ...] | None = None,
) -> dict:
    """Apply missing tags only to existing ``.xob.meta`` files."""
    checked = 0
    tagged = 0
    skipped = 0
    errors: list[str] = []
    for item in statuses:
        checked += 1
        if not item.exists or item.error:
            skipped += 1
            continue
        targets = tuple(
            tag for tag in item.missing_tags if tag_keys is None or tag in tag_keys
        )
        if not targets:
            skipped += 1
            continue
        modified = False
        for tag_key in targets:
            try:
                if inject_tag_file(item.meta_path, tag_key):
                    modified = True
            except (OSError, ValueError) as exc:
                errors.append(f"{item.collection_name} ({tag_key}): {exc}")
        if modified:
            tagged += 1
        else:
            skipped += 1
    return {
        "checked": checked,
        "tagged": tagged,
        "skipped": skipped,
        "errors": errors,
    }
