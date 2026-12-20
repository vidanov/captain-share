"""Folder libraries (ADR 019): a shared folder with a record kept by Captain Share
instead of Git history. Uses only `config` and `engine`."""

from __future__ import annotations

import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from . import config as c
from . import engine as e

MARK = ".captain-library"
LAYOUTS = ("flat", "ip")
# OneDrive and similar sync clients keep both sides of a clash as "name-COMPUTER.ext".
# A heuristic: the suffix holds a capital letter (computer names usually do, asset
# names may not), and the sibling has no record of its own.
CONFLICT_COPY = re.compile(r"-(?=[A-Za-z0-9-]*[A-Z])[A-Za-z0-9][A-Za-z0-9-]+")


def info_path(root: Path) -> Path:
    return c.safe_path(root, f"{MARK}/library.json")


def load(root) -> Optional[dict]:
    """The folder library description at `root`, or None when it is not one."""
    root = Path(root)
    try:
        data = c.read_json(info_path(root))
    except c.ShareError:
        return None
    if not isinstance(data, dict) or data.get("version") != 1 or data.get("kind") != "folder":
        return None
    if not isinstance(data.get("name"), str) or data.get("layout") not in LAYOUTS:
        return None
    if not isinstance(data.get("maintainers", []), list):
        return None
    return data


def identity_path() -> Path:
    return c.safe_path(c.global_dir(), "identity.json")


def identity() -> Optional[str]:
    """Who shares: the saved identity, else Git's user name and email when Git is
    there. A label for records only; folder permissions decide who can write."""
    data = c.read_json(identity_path(), {}) or {}
    name, email = data.get("name"), data.get("email")
    if not name:
        try:
            got = [
                subprocess.run(
                    ["git", "config", "--global", key], capture_output=True, text=True, timeout=10
                ).stdout.strip()
                for key in ("user.name", "user.email")
            ]
        except (OSError, subprocess.TimeoutExpired):
            got = ["", ""]
        name, email = got
    if not name:
        return None
    return f"{name} <{email}>" if email else name


def set_identity(name: str, email: str = "") -> dict:
    name, email = name.strip(), email.strip()
    if not name or "\n" in name or "\n" in email:
        raise c.ShareError("Give a name on one line (and optionally an email)")
    c.atomic_json(identity_path(), {"version": 1, "name": name, "email": email})
    return {"identity": f"{name} <{email}>" if email else name}


def create_plan(path, name, layout="flat", maintainers=None) -> dict:
    """Preview turning a folder into a folder library."""
    root = Path(path).expanduser()
    c.name(name)
    if layout not in LAYOUTS:
        raise c.ShareError(f"Layout must be one of {', '.join(LAYOUTS)}")
    me = identity()
    people = [x for x in (maintainers or ([me] if me else [])) if x]
    problems = []
    if not root.is_dir():
        problems.append(f"Folder not found: {root}")
    elif root.is_symlink():
        problems.append(f"Choose the folder itself, not a link: {root}")
    elif load(root) is not None:
        problems.append(f"{root} is already a folder library")
    elif e.git_root(root) is not None:
        problems.append(f"{root} is inside a Git repository; connect it as a Git library instead")
    if not people:
        problems.append("Set who you are first: captain-share library identity --name 'Your Name'")
    info = {"version": 1, "kind": "folder", "name": name, "layout": layout, "maintainers": people}
    return {
        "path": str(root),
        "library": info,
        "writes": [str(root / MARK / "library.json")],
        "can_apply": not problems,
        "errors": problems,
        "fingerprint": e.digest([str(root), info, problems]),
    }


def create_apply(saved: dict) -> dict:
    current = create_plan(
        saved["path"],
        saved["library"]["name"],
        saved["library"]["layout"],
        saved["library"]["maintainers"],
    )
    if current["fingerprint"] != saved.get("fingerprint"):
        raise c.ShareError("Preview is stale. Preview again.")
    if not current["can_apply"]:
        raise c.ShareError("; ".join(current["errors"]))
    root = Path(current["path"])
    with c.locks([root]):
        c.atomic_json(info_path(root), current["library"])
    return {"created": str(root), "library": current["library"]}


def record_path(root: Path, kind: str, name: str) -> Path:
    return c.safe_path(root, f"{MARK}/records/{kind}/{name}.json")


def record(root: Path, kind: str, name: str) -> Optional[dict]:
    data = c.read_json(record_path(root, kind, name))
    if data is None:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("history"), list):
        raise c.ShareError(f"The record of {kind}/{name} is damaged; check {MARK}/records")
    return data


def content_hash(path: Path) -> Optional[str]:
    found = e.snapshot(path, modes=False)
    return None if found is None else e.digest(found)


def conflict_copies(dest: Path) -> list:
    """Sync-client copies of `dest` (name-COMPUTER, name-COMPUTER.md)."""
    if not dest.parent.is_dir():
        return []
    stem, suffix = (dest.stem, dest.suffix) if dest.suffix else (dest.name, "")
    found = []
    for item in sorted(dest.parent.iterdir()):
        if item == dest or item.suffix != suffix:
            continue
        base = item.stem if suffix else item.name
        if not base.startswith(stem) or not CONFLICT_COPY.fullmatch(base[len(stem) :]):
            continue
        kind_folder = dest.parent.name
        root = next((p for p in dest.parents if (p / MARK).is_dir()), None)
        if root is not None and record(root, kind_folder, item.name) is not None:
            continue
        found.append(str(item))
    return found


def share_problems(root: Path, info: dict, kind: str, name: str, dest: Path) -> list:
    """Why a direct share into this folder library cannot go ahead (empty: it can)."""
    problems = []
    me = identity()
    if me is None:
        problems.append("Set who you are first: captain-share library identity --name 'Your Name'")
    rec = record(root, kind, name)
    if rec is not None and me is not None:
        owner = rec.get("owner")
        if me != owner and me not in info.get("maintainers", []):
            problems.append(
                f"{name} belongs to {owner}; only its owner or a library maintainer shares "
                "new versions directly"
            )
    if rec is not None and dest.exists() and content_hash(dest) != rec.get("hash"):
        problems.append(
            f"The library copy of {name} differs from its record: someone changed it, or "
            "the folder is still syncing. Wait for the sync and preview again."
        )
    if rec is None and dest.exists():
        problems.append(
            f"{name} is in the folder but has no record; it was not shared with "
            "Captain Share. Move it aside or choose another name."
        )
    copies = conflict_copies(dest)
    if copies:
        problems.append("Sync conflict copies need sorting out first: " + ", ".join(copies))
    lock = lock_path(root, kind, name)
    if lock.exists():
        problems.append(f"Someone is sharing {name} right now ({lock}); try again shortly")
    return problems


def lock_path(root: Path, kind: str, name: str) -> Path:
    return c.safe_path(root, f"{MARK}/locks/{kind}-{name}.lock")


def keep_version(root: Path, kind: str, name: str, dest: Path) -> Optional[Path]:
    """Copy the current library version aside before it is replaced."""
    rec = record(root, kind, name)
    if rec is None or not dest.exists():
        return None
    kept = c.safe_path(root, f"{MARK}/versions/{kind}/{name}/v{rec['version']}/{dest.name}")
    if kept.exists():
        return kept
    kept.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_dir():
        shutil.copytree(dest, kept, symlinks=True)
    else:
        shutil.copy2(dest, kept)
    return kept


def restore_version(kept: Optional[Path], dest: Path) -> None:
    """Put a kept version back after a failed share (best effort)."""
    if kept is None or not kept.exists():
        return
    if dest.is_dir() and not dest.is_symlink():
        shutil.rmtree(dest)
    elif dest.exists():
        dest.unlink()
    if kept.is_dir():
        shutil.copytree(kept, dest, symlinks=True)
    else:
        shutil.copy2(kept, dest)


def set_aside(root: Path, kind: str, name: str, dest: Path) -> Path:
    """Move a new asset whose share failed out of the library, recoverably."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    aside = c.safe_path(root, f"{MARK}/failed/{stamp}/{kind}/{dest.name}")
    aside.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(dest), str(aside))
    return aside


def write_record(root: Path, kind: str, name: str, dest: Path, note: str, how="direct") -> dict:
    rec = record(root, kind, name) or {"version": 0, "owner": identity(), "history": []}
    version = int(rec.get("version", 0)) + 1
    digest = content_hash(dest)
    entry = {
        "version": version,
        "hash": digest,
        "by": identity(),
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "note": note,
        "from": how,
    }
    data = {
        "version": version,
        "hash": digest,
        "owner": rec.get("owner") or identity(),
        "history": [entry] + list(rec.get("history", [])),
    }
    c.atomic_json(record_path(root, kind, name), data)
    return data


def share(root: Path, kind: str, name: str, dest: Path, note: str, copy) -> dict:
    """Keep the current version, run `copy()` (the engine's previewed apply), then
    record the new version. A failure after the copy puts the kept version back."""
    lock = lock_path(root, kind, name)
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(lock, "x", encoding="utf-8") as handle:
            handle.write(f"{identity()} {datetime.now(timezone.utc).isoformat()}\n")
    except FileExistsError as exc:
        raise c.ShareError(f"Someone is sharing {name} right now; try again shortly") from exc
    try:
        kept = keep_version(root, kind, name, dest)
        try:
            copy()
            data = write_record(root, kind, name, dest, note)
        except Exception:
            if kept is not None:
                restore_version(kept, dest)
            elif dest.exists() and record(root, kind, name) is None:
                set_aside(root, kind, name, dest)
            raise
    finally:
        lock.unlink(missing_ok=True)
    return {"version": data["version"], "owner": data["owner"], "kept": str(kept) if kept else None}


def history(root: Path, kind: str, name: str) -> dict:
    rec = record(root, kind, name)
    if rec is None:
        raise c.ShareError(f"{kind}/{name} has no record in this folder library")
    kept = c.safe_path(root, f"{MARK}/versions/{kind}/{name}")
    versions = (
        sorted(
            (p.name for p in kept.iterdir() if re.fullmatch(r"v\d+", p.name)),
            key=lambda x: int(x[1:]),
        )
        if kept.is_dir()
        else []
    )
    out: dict[str, Any] = {"kind": kind, "name": name, **rec, "kept_versions": versions}
    return out


# ---------------------------------------------------------------- proposals


def proposals_dir(root: Path, kind: str, name: str) -> Path:
    return c.safe_path(root, f"{MARK}/proposed/{kind}/{name}")


def may_decide(info: dict, rec: Optional[dict]) -> bool:
    """The asset's owner or a library maintainer approves and declines."""
    me = identity()
    if me is None:
        return False
    return me in info.get("maintainers", []) or (rec is not None and rec.get("owner") == me)


def propose(root: Path, kind: str, name: str, src: Path, note: str) -> dict:
    """Copy a local asset into the library as a proposal for its owner to decide."""
    me = identity()
    if me is None:
        raise c.ShareError(
            "Set who you are first: captain-share library identity --name 'Your Name'"
        )
    rec = record(root, kind, name)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    who = re.sub(r"[^a-z0-9]+", "-", me.split("<")[0].strip().lower()).strip("-") or "someone"
    pid = f"{stamp}-{who}"
    folder = c.safe_path(proposals_dir(root, kind, name), pid)
    if folder.exists():
        raise c.ShareError("A proposal with this id exists; try again in a second")
    folder.mkdir(parents=True)
    dest = folder / src.name
    if src.is_dir():
        shutil.copytree(src, dest, symlinks=True)
    else:
        shutil.copy2(src, dest)
    meta = {
        "version": 1,
        "id": pid,
        "kind": kind,
        "name": name,
        "by": me,
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "note": note,
        "base_version": rec["version"] if rec else 0,
        "hash": content_hash(dest),
    }
    c.atomic_json(folder / "proposal.json", meta)
    return meta


def proposal(root: Path, kind: str, name: str, pid: str) -> tuple[dict, Path]:
    c.name(pid)
    folder = c.safe_path(proposals_dir(root, kind, name), pid)
    meta = c.read_json(folder / "proposal.json")
    if not isinstance(meta, dict) or meta.get("id") != pid:
        raise c.ShareError(f"No open proposal {pid} for {kind}/{name}")
    content = folder / name
    if not content.exists():
        raise c.ShareError(f"Proposal {pid} has no files for {name}")
    return meta, content


def proposals(root: Path, dest_of=None) -> list:
    """Open proposals in the library, oldest first. With `dest_of(kind, name)`, the
    library asset's path, each row carries a diff from the current version."""
    base = c.safe_path(root, f"{MARK}/proposed")
    rows: list[dict] = []
    if not base.is_dir():
        return rows
    for meta_file in sorted(base.glob("*/*/*/proposal.json")):
        meta = c.read_json(meta_file)
        if not isinstance(meta, dict):
            continue
        kind, name = str(meta.get("kind")), str(meta.get("name"))
        c.asset_name(kind, name)
        rec = record(root, kind, name)
        row = {**meta, "current_version": rec["version"] if rec else 0}
        row["stale"] = row["current_version"] != meta.get("base_version")
        if dest_of is not None:
            _, content = proposal(root, kind, name, meta["id"])
            current = dest_of(kind, name)
            old = e.asset_files(current, name) if current.exists() else {}
            row["diff"] = e.compare(old, e.asset_files(content, name), "library", "proposed")
        rows.append(row)
    return sorted(rows, key=lambda x: x.get("at", ""))


def decide(
    root: Path,
    info: dict,
    kind: str,
    name: str,
    dest: Path,
    pid: str,
    approve: bool,
    anyway: bool = False,
) -> dict:
    """Approve (becomes the new version) or decline (archived) one proposal."""
    meta, content = proposal(root, kind, name, pid)
    rec = record(root, kind, name)
    if not may_decide(info, rec):
        owner = rec.get("owner") if rec else "a maintainer"
        raise c.ShareError(f"Only {owner} or a library maintainer decides on {name}")
    folder = content.parent
    if not approve:
        out = c.safe_path(root, f"{MARK}/versions/{kind}/{name}/declined/{pid}")
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(folder), str(out))
        return {"declined": pid, "kept": str(out)}
    current = rec["version"] if rec else 0
    if current != meta.get("base_version") and not anyway:
        raise c.ShareError(
            f"The proposal was made on version {meta.get('base_version')}; the library is at "
            f"version {current}. Compare first (library proposals --diff), then approve with "
            "--anyway, or ask for a new proposal."
        )
    if content_hash(content) != meta.get("hash"):
        raise c.ShareError(f"Proposal {pid} changed after it was sent; ask for a new one")
    if rec is not None and dest.exists() and content_hash(dest) != rec.get("hash"):
        raise c.ShareError(
            f"The library copy of {name} differs from its record; wait for the sync, then retry"
        )
    if rec is None and dest.exists():
        raise c.ShareError(f"{name} is in the folder without a record; move it aside first")

    def copy():
        if dest.is_dir() and not dest.is_symlink():
            shutil.rmtree(dest)
        elif dest.exists():
            dest.unlink()
        dest.parent.mkdir(parents=True, exist_ok=True)
        if content.is_dir():
            shutil.copytree(content, dest, symlinks=True)
        else:
            shutil.copy2(content, dest)

    note = f"{meta.get('note', '')} (proposed by {meta.get('by')})".strip()
    lock = lock_path(root, kind, name)
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(lock, "x", encoding="utf-8") as handle:
            handle.write(f"{identity()} {datetime.now(timezone.utc).isoformat()}\n")
    except FileExistsError as exc:
        raise c.ShareError(f"Someone is sharing {name} right now; try again shortly") from exc
    try:
        kept = keep_version(root, kind, name, dest)
        try:
            copy()
            data = write_record(root, kind, name, dest, note, how="proposal")
        except Exception:
            if kept is not None:
                restore_version(kept, dest)
            raise
    finally:
        lock.unlink(missing_ok=True)
    out = c.safe_path(root, f"{MARK}/versions/{kind}/{name}/approved/{pid}")
    out.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(folder), str(out))
    return {"approved": pid, "version": data["version"], "proposed_by": meta.get("by")}
