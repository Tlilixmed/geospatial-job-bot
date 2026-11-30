"""Authoritative persistent state stored as one gzipped JSON document.

Layout (keys are relative to STATE_PREFIX):
  state/state.json.gz                     authoritative state (jobs, boards, sources, cursors)
  state/backups/<timestamp>-<run>.json.gz previous versions (last N kept, plus the first of each of the last 14 days)
  state/conflicts/<run>.json.gz           state that could not be saved because another writer won
  state/shrunk/<run>.json.gz              state that was not saved because it lost more than half of its jobs
  state/damaged/<timestamp>-<run>.json.gz an unreadable state object, set aside when a backup replaced it
  <any key>.damaged                       the damaged bytes of a derived file (descriptions, sponsors), kept once
  runs/<YYYY-MM-DD>/<run>.json.gz         run report + match diagnostics
  runs/latest.json                        latest run summary (small, uncompressed)
  raw/<YYYY-MM-DD>/<run>/<source>.jsonl.gz raw normalised snapshots (retention: RAW_RETENTION_DAYS)
  mail-alerts/<received>-<id>.json        job-alert mail left by the Worker, links without parameters (kept 7 days)

Integrity strategy:
* A single PUT is atomic in R2, so the state object is always a complete document.
* The serialised document is round-trip verified before upload.
* Before the first overwrite in a run the previous version is copied to state/backups/ (an object that could
  not be decoded goes to state/damaged/ instead: it must not push a good backup out).
* Optimistic concurrency: the ETag comes from the same GET as the decoded bytes and the PUT carries it as
  If-Match, so the store itself refuses the write when another writer saved in between; the write is then
  diverted to state/conflicts/ and the run fails loudly instead of clobbering data. Only the very first write
  (no object yet) is check-then-put: R2 does not document If-None-Match on PutObject.
* A state that lost more than half of its jobs since it was loaded is not saved (ALLOW_STATE_SHRINK=true permits it).
* The read-back after the write must find the object with the size that was sent.
* A missing state object with existing backups is treated as suspicious and the newest valid
  backup is restored rather than silently starting from empty.
"""
from __future__ import annotations

import gzip
import json
import logging
import re
import zlib
from datetime import timedelta

from ..config import env_bool
from ..utils.dates import parse_datetime, utcnow
from .base import ConcurrentModificationError, ObjectStore, StorageError  # noqa: F401 - re-exported

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1
REQUIRED_KEYS = ("schema_version", "jobs", "boards", "sources", "page_cache", "cursors")

# Shrink guard: a state of a valid shape that lost most of its jobs (a pruning bug, a reset flag left on) would save
# normally, and the per-run backups rotate away in under two days. Small states are left alone: they halve honestly.
SHRINK_GUARD_MIN_JOBS = 500   # the guard applies when the loaded state had at least this many jobs...
SHRINK_GUARD_MIN_RATIO = 0.5  # ...and the state to save has fewer than this share of them
BACKUP_DAILY_DAYS = 14        # beyond the newest N backups: the first backup of each of the last 14 days that have one
BACKUP_DAY = re.compile(r"/(\d{8})T\d{6}Z-[^/]*$")
# What read_json raises when the bytes arrived but are not the gzip or JSON they should be (a StorageError means
# they did not arrive at all, which says nothing about the stored object).
DAMAGED_ERRORS = (ValueError, gzip.BadGzipFile, EOFError, zlib.error)


class StateCorruptError(Exception):
    pass


class StateShrinkError(StateCorruptError):
    """The state to save has lost most of the jobs it was loaded with. A StateCorruptError, so every caller that
    already stops a run over an unusable state stops over this one too."""


def empty_state() -> dict:
    now = utcnow().isoformat()
    return {
        "schema_version": SCHEMA_VERSION,
        "created_at": now,
        "updated_at": now,
        "last_run_id": None,
        "jobs": {},
        "boards": {},
        "sources": {},
        "page_cache": {},
        "cursors": {},
        "maintenance": {},
        "stats": {"runs": 0},
    }


def encode_state(state: dict) -> bytes:
    raw = json.dumps(state, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")
    return gzip.compress(raw, compresslevel=6, mtime=0)


def decode_state(data: bytes) -> dict:
    try:
        state = json.loads(gzip.decompress(data).decode("utf-8"))
    except (OSError, EOFError, ValueError, UnicodeDecodeError, zlib.error) as exc:  # zlib: a gzip header, then garbage
        raise StateCorruptError(f"cannot decode state: {type(exc).__name__}") from exc
    validate_state(state)
    return state


def validate_state(state) -> None:
    if not isinstance(state, dict):
        raise StateCorruptError("state is not an object")
    missing = [k for k in REQUIRED_KEYS if k not in state]
    if missing:
        raise StateCorruptError(f"state missing keys: {missing}")
    if state.get("schema_version") != SCHEMA_VERSION:
        raise StateCorruptError(f"unsupported schema_version {state.get('schema_version')}")
    for key in ("jobs", "boards", "sources", "page_cache", "cursors"):
        if not isinstance(state[key], dict):
            raise StateCorruptError(f"state.{key} is not an object")


class StateManager:
    def __init__(self, store: ObjectStore, prefix: str = "", *, backups_keep: int = 20, allow_reset: bool = False,
                 allow_shrink: bool | None = None):
        self.store = store
        self.prefix = (prefix.strip("/") + "/") if prefix.strip("/") else ""
        self.backups_keep = backups_keep
        self.allow_reset = allow_reset
        # None: not said by the caller, so ALLOW_STATE_SHRINK is read here (the pipeline does not pass it yet)
        self.allow_shrink = env_bool("ALLOW_STATE_SHRINK", False) if allow_shrink is None else allow_shrink
        self.jobs_at_load: int | None = None  # None until load(): a manager that never loaded has nothing to compare
        self.damaged_at_load = False  # the state object was there but could not be decoded (a backup was used)
        self.etag: str | None = None
        self.loaded = False
        self.first_run = False
        self.restored_from_backup: str | None = None
        self._backed_up_this_run = False
        self.sizes: dict[str, int] = {}  # bytes of the last write per key: the run summary reports state and index sizes

    def key(self, suffix: str) -> str:
        return f"{self.prefix}{suffix}"

    @property
    def state_key(self) -> str:
        return self.key("state/state.json.gz")

    # ------------------------------------------------------------------ load
    def _backup_keys(self) -> list[str]:
        return sorted(self.store.list_keys(self.key("state/backups/")), reverse=True)

    def load(self) -> dict:
        """Load state. Raises StorageError if storage is unreachable (never silently starts empty)."""
        state = self._read()
        self.jobs_at_load = len(state["jobs"])
        return state

    def _read(self) -> dict:
        # The ETag of the very GET that returned the bytes: a HEAD afterwards could describe a newer object, and a
        # save conditional on that one would write this run's older view over it.
        data, etag = self.store.get_tagged(self.state_key)
        if data is None:
            # Diagnose before deciding: a HEAD that succeeds where GET reported "missing" is a storage/client
            # problem, not a first run, and must never be answered by starting empty.
            head = self.store.head(self.state_key)
            siblings = self.store.list_keys(self.key("state/"))
            log.warning("GET %s returned nothing; HEAD=%s; %d objects under %s: %s", self.state_key, head,
                        len(siblings), self.key("state/"), siblings[:10])
            if head is not None:
                raise StateCorruptError(
                    f"GET {self.state_key} reported the object missing but HEAD finds it ({head}); "
                    f"store={self.store.name}. This is a storage or client fault, not a first run"
                )
            backups = self._backup_keys()
            if backups:
                log.warning("state object missing but %d backups exist; restoring newest valid backup", len(backups))
                state = self._load_from_backups(backups)
                self.etag = None
                self.loaded = True
                return state
            previous_runs = self.store.list_keys(self.key("runs/"))
            if previous_runs and not self.allow_reset:
                # Earlier runs wrote reports here, so starting empty would re-alert every job they saw.
                raise StateCorruptError(
                    f"{self.state_key} is missing although {len(previous_runs)} objects exist under "
                    f"{self.key('runs/')} (store={self.store.name}, objects under {self.key('state/')}: "
                    f"{siblings[:10]}); refusing to start fresh. Check the bucket, restore a backup, or set "
                    f"ALLOW_STATE_RESET=true to start over deliberately"
                )
            log.info("no existing state found at %s (store=%s): starting fresh (first run)", self.state_key,
                     self.store.name)
            self.first_run = True
            self.loaded = True
            self.etag = None
            return empty_state()
        if not etag:  # a store that hands out no ETag with the bytes: ask for it, as before
            head = self.store.head(self.state_key)
            etag = head["etag"] if head else None
        try:
            state = decode_state(data)
        except StateCorruptError as exc:
            log.error("state is corrupt (%s); trying backups", exc)
            state = self._load_from_backups(self._backup_keys())
            self.damaged_at_load = True
        self.etag = etag
        self.loaded = True
        return state

    def _load_from_backups(self, backups: list[str]) -> dict:
        for key in backups:
            data = self.store.get_bytes(key)
            if data is None:
                continue
            try:
                state = decode_state(data)
            except StateCorruptError:
                log.error("backup %s is corrupt", key)
                continue
            self.restored_from_backup = key
            return state
        if self.allow_reset:
            log.error("no valid state or backup; ALLOW_STATE_RESET=true so starting empty")
            self.first_run = True
            return empty_state()
        raise StateCorruptError("state and all backups are unreadable; set ALLOW_STATE_RESET=true to start over")

    def peek(self) -> dict:
        """Read-only view of the state for commands: no ETag tracking, no backups, empty when absent."""
        data = self.store.get_bytes(self.state_key)
        return decode_state(data) if data else empty_state()

    # ------------------------------------------------------------------ save
    def save(self, state: dict, run_id: str) -> str | None:
        validate_state(state)
        state["updated_at"] = utcnow().isoformat()
        payload = encode_state(state)
        decode_state(payload)  # round-trip verification before touching storage
        self._refuse_shrunk(state, payload, run_id)

        # This HEAD only says early, and with the ETag found, what the conditional PUT below would refuse anyway; it
        # also tells whether there is an object to back up. The guarantee is the If-Match on the PUT.
        current = self.store.head(self.state_key)
        current_etag = current["etag"] if current else None
        if current_etag != self.etag and not (current_etag is None and self.etag is None):
            raise self._conflict(payload, run_id, f"found {current_etag}")
        if current is not None and not self._backed_up_this_run:
            stamp = utcnow().strftime("%Y%m%dT%H%M%SZ")
            if self.damaged_at_load:
                # Not a previous version anybody could restore: as the newest backup it would be tried first at the
                # next restore and would push a good one out. Kept apart, for whoever wants to know what happened.
                damaged_key = self.key(f"state/damaged/{stamp}-{run_id}.json.gz")
                self.store.copy(self.state_key, damaged_key)
                log.warning("the unreadable state object was set aside as %s, not as a backup", damaged_key)
            else:
                self.store.copy(self.state_key, self.key(f"state/backups/{stamp}-{run_id}.json.gz"))
            self._backed_up_this_run = True
            self._prune_backups()
        try:
            # If-Match: R2 writes only while the object is still the one this manager loaded (or last wrote). Without
            # an ETag there was no object at load and the HEAD above still found none: the first write is plain.
            etag = self.store.put_bytes(self.state_key, payload, "application/gzip", if_match=self.etag or None)
        except ConcurrentModificationError:
            raise self._conflict(payload, run_id, "another writer saved it between this run's check and its write") from None
        head = self.store.head(self.state_key)  # read back: the object must be there for the next runner
        if head is None:
            raise StateCorruptError(f"{self.state_key} could not be read back after writing it (store={self.store.name})")
        if head.get("size") not in (None, len(payload)):  # None: the store did not say; 0 is an empty object, never ours
            raise StateCorruptError(f"{self.state_key} read back with {head['size']} bytes, wrote {len(payload)}")
        self.etag = etag or head["etag"]
        self.sizes[self.state_key] = len(payload)
        log.info("state saved: %s (%d bytes, %d jobs)", self.state_key, len(payload), len(state.get("jobs", {})))
        return self.etag

    def _conflict(self, payload: bytes, run_id: str, found: str) -> ConcurrentModificationError:
        """Keep this run's state beside the one that won, and say where: nothing is written over the winner."""
        conflict_key = self.key(f"state/conflicts/{run_id}.json.gz")
        self.store.put_bytes(conflict_key, payload, "application/gzip")
        return ConcurrentModificationError(
            f"state changed since load (expected etag {self.etag}, {found}); "
            f"this run's state was written to {conflict_key}"
        )

    def _refuse_shrunk(self, state: dict, payload: bytes, run_id: str) -> None:
        """Shrink guard: compared with the count at load, not with the last save, so a run cannot get there in steps."""
        before, after = self.jobs_at_load, len(state["jobs"])
        if before is None or before < SHRINK_GUARD_MIN_JOBS or after >= before * SHRINK_GUARD_MIN_RATIO:
            return
        if self.allow_shrink:
            log.warning("state shrinks from %d to %d jobs; saved because ALLOW_STATE_SHRINK=true", before, after)
            return
        shrunk_key = self.key(f"state/shrunk/{run_id}.json.gz")
        self.store.put_bytes(shrunk_key, payload, "application/gzip")
        raise StateShrinkError(
            f"refusing to save a state of {after} jobs over the {before} that were loaded (fewer than "
            f"{SHRINK_GUARD_MIN_RATIO:.0%} of them); {self.state_key} was left as it is and this run's state was "
            f"written to {shrunk_key}. Set ALLOW_STATE_SHRINK=true for one run if the loss is intended"
        )

    def _prune_backups(self) -> None:
        """Keep the newest `backups_keep` (one per run: under two days of history at the production rhythm) and, beyond
        them, the first backup of each of the last BACKUP_DAILY_DAYS days that have one, so a corruption noticed late
        can still be rolled back. Days are counted among the backups, not on the calendar: a bot that was stopped for
        a month keeps its fortnight."""
        try:
            backups = self._backup_keys()
            first_of_day: dict[str, str] = {}
            for key in reversed(backups):  # oldest first; names that carry no timestamp belong to no day
                match = BACKUP_DAY.search(key)
                if match:
                    first_of_day.setdefault(match.group(1), key)
            daily = {first_of_day[day] for day in sorted(first_of_day)[-BACKUP_DAILY_DAYS:]}
            stale = [key for key in backups[self.backups_keep:] if key not in daily]
            if stale:
                self.store.delete_keys(stale)
        except StorageError as exc:
            log.warning("backup pruning failed: %s", exc)

    # ------------------------------------------------------------------ artifacts
    def write_json(self, suffix: str, obj, *, compress: bool, compact: bool = False, if_match: str | None = None) -> str | None:
        """Write an artifact and return its new ETag. compact: no whitespace at all (the index the Worker parses on
        every message); if_match: refuse with ConcurrentModificationError when the object changed since it was read."""
        key = self.key(suffix)
        body = json.dumps(obj, ensure_ascii=False, indent=None if compress or compact else 2,
                          separators=(",", ":") if compact else None, default=str).encode("utf-8")
        if compress:
            body = gzip.compress(body, mtime=0)
        etag = self.store.put_bytes(key, body, "application/gzip" if compress else "application/json", if_match=if_match)
        self.sizes[key] = len(body)
        return etag

    def write_jsonl_gz(self, suffix: str, rows: list[dict]) -> str:
        key = self.key(suffix)
        body = "\n".join(json.dumps(r, ensure_ascii=False, default=str) for r in rows).encode("utf-8")
        self.store.put_bytes(key, gzip.compress(body, mtime=0), "application/gzip")
        return key

    def keep_damaged(self, suffix: str) -> str | None:
        """Before a damaged derived file (descriptions, sponsor registers) is written over: copy its bytes to
        `<key>.damaged`, once. A copy already there is the first damage seen and is left alone (delete it once it has
        been looked at). Returns the key when a copy was made. A StorageError is the caller's reason not to overwrite."""
        key = self.key(suffix)
        if self.store.head(key + ".damaged") is not None or self.store.head(key) is None:
            return None
        self.store.copy(key, key + ".damaged")
        log.warning("%s was damaged; its bytes are kept as %s before it is written again", key, key + ".damaged")
        return key + ".damaged"

    def read_json(self, suffix: str):
        return self.read_json_tagged(suffix)[0]

    def read_json_tagged(self, suffix: str) -> tuple[object, str | None]:
        """The document and the ETag it was read at (None, None when it does not exist)."""
        data, etag = self.store.get_tagged(self.key(suffix))
        if data is None:
            return None, None
        if data[:2] == b"\x1f\x8b":
            data = gzip.decompress(data)
        return json.loads(data.decode("utf-8")), etag

    def cleanup_retention(self, raw_days: int, run_days: int, now=None) -> dict:
        """Delete dated objects older than the retention windows."""
        now = now or utcnow()
        result = {}
        for folder, days in (("raw/", raw_days), ("runs/", run_days)):
            cutoff = (now - timedelta(days=days)).date()
            keys = self.store.list_keys(self.key(folder))
            old = []
            for key in keys:
                match = re.search(r"/(\d{4}-\d{2}-\d{2})/", key[len(self.prefix):])
                if match:
                    parsed = parse_datetime(match.group(1))
                    if parsed and parsed.date() < cutoff:
                        old.append(key)
            result[folder] = self.store.delete_keys(old) if old else 0
        return result
