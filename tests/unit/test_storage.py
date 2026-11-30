import gzip
from datetime import datetime, timezone

import pytest
from conftest import NOW, FakeS3

from geojobbot.storage import state as state_module
from geojobbot.storage.base import LocalStore, StorageError
from geojobbot.storage.r2 import R2Store
from geojobbot.storage.state import (BACKUP_DAILY_DAYS, SHRINK_GUARD_MIN_JOBS, ConcurrentModificationError,
                                     StateCorruptError, StateManager, StateShrinkError, decode_state, empty_state,
                                     encode_state)


@pytest.fixture(params=["r2", "local"])
def store(request, tmp_path):
    return R2Store("bucket", client=FakeS3()) if request.param == "r2" else LocalStore(str(tmp_path))


def test_store_contract(store):
    assert store.get_bytes("a/missing") is None and store.head("a/missing") is None
    etag = store.put_bytes("a/b.json", b"hello")
    assert etag and store.get_bytes("a/b.json") == b"hello" and store.head("a/b.json")["size"] == 5
    store.copy("a/b.json", "a/c.json")
    for i in range(5):
        store.put_bytes(f"a/x{i}", b"1")
    assert set(store.list_keys("a/")) >= {"a/b.json", "a/c.json", "a/x4"}  # pagination exercised on fake R2
    assert store.delete_keys(["a/b.json", "a/c.json"]) == 2
    assert store.get_bytes("a/b.json") is None


def test_conditional_put_is_refused_when_the_object_changed(store):
    assert store.get_tagged("prefs.json") == (None, None)
    store.put_bytes("prefs.json", b'{"v":1}')
    data, etag = store.get_tagged("prefs.json")
    assert data == b'{"v":1}' and etag == store.head("prefs.json")["etag"]
    newer = store.put_bytes("prefs.json", b'{"v":2}', if_match=etag)           # nobody wrote in between
    store.put_bytes("prefs.json", b'{"v":3,"worker":true}')                    # the Worker writes
    with pytest.raises(ConcurrentModificationError):
        store.put_bytes("prefs.json", b'{"v":4}', if_match=newer)              # our copy is stale now
    assert store.get_bytes("prefs.json") == b'{"v":3,"worker":true}'           # nothing was written over it
    with pytest.raises(ConcurrentModificationError):
        store.put_bytes("gone.json", b"{}", if_match=etag)                     # deleted meanwhile


def test_r2_sends_if_match_and_maps_412_to_a_conflict():
    """Against botocore's own request model (Stubber): IfMatch is a known PutObject parameter (botocore >= 1.35.69)."""
    from botocore.stub import Stubber

    from geojobbot.storage.r2 import build_r2_client

    client = build_r2_client("https://example.r2.cloudflarestorage.com", "id", "secret")
    store = R2Store("b", client=client)
    with Stubber(client) as stub:
        stub.add_response("put_object", {"ETag": '"new"'}, {"Bucket": "b", "Key": "state/prefs.json", "Body": b"{}",
                                                            "ContentType": "application/json", "IfMatch": '"old"'})
        stub.add_client_error("put_object", service_error_code="PreconditionFailed", http_status_code=412)
        stub.add_response("put_object", {"ETag": '"plain"'}, {"Bucket": "b", "Key": "runs/latest.json", "Body": b"{}",
                                                              "ContentType": "application/json"})
        assert store.put_bytes("state/prefs.json", b"{}", "application/json", if_match="old") == "new"
        with pytest.raises(ConcurrentModificationError):
            store.put_bytes("state/prefs.json", b"{}", "application/json", if_match="new")
        assert store.put_bytes("runs/latest.json", b"{}", "application/json") == "plain"  # no condition unless asked
        stub.assert_no_pending_responses()


def test_missing_state_with_previous_runs_refuses_to_start_fresh(store):
    store.put_bytes("runs/latest.json", b"{}")
    with pytest.raises(StateCorruptError, match="refusing to start fresh"):
        StateManager(store).load()
    manager = StateManager(store, allow_reset=True)
    assert manager.load()["jobs"] == {} and manager.first_run


def test_save_reads_back_the_object(store):
    manager = StateManager(store)
    state = manager.load()
    assert manager.save(state, "run1")
    assert store.head("state/state.json.gz")["size"] > 0


def test_r2_unreachable_is_error_not_missing():
    s3 = FakeS3()
    s3.fail = ConnectionError("network down")
    store = R2Store("bucket", client=s3)
    with pytest.raises(StorageError):
        store.get_bytes("state/state.json.gz")


def test_first_run_then_recovery_on_new_runner():
    s3 = FakeS3()
    m1 = StateManager(R2Store("b", client=s3))
    state = m1.load()
    assert m1.first_run
    state["jobs"]["greenhouse:1"] = {"canonical_id": "greenhouse:1", "notified": True}
    m1.save(state, "run1")
    # brand-new runner, no local files at all
    m2 = StateManager(R2Store("b", client=s3))
    restored = m2.load()
    assert not m2.first_run and restored["jobs"]["greenhouse:1"]["notified"] is True


def test_backup_created_and_pruned(monkeypatch):
    monkeypatch.setattr(state_module, "utcnow", lambda: NOW)  # one day, whatever the clock says while this runs
    s3 = FakeS3()
    m = StateManager(R2Store("b", client=s3), backups_keep=2)
    state = m.load()
    m.save(state, "r0")
    for i in range(4):
        m = StateManager(R2Store("b", client=s3), backups_keep=2)
        st = m.load()
        m.save(st, f"r{i + 1}")
    # the newest two, and the first of the day (see test_old_backups_keep_the_first_of_each_of_the_last_days)
    assert sorted(k for k in s3.objects if k.startswith("state/backups/")) == [
        f"state/backups/20260916T120000Z-{run}.json.gz" for run in ("r1", "r3", "r4")]


def test_corrupt_state_restores_backup():
    s3 = FakeS3()
    good = empty_state()
    good["jobs"]["x"] = {"canonical_id": "x"}
    s3.objects["state/backups/20260915T000000Z-r.json.gz"] = encode_state(good)
    s3.objects["state/state.json.gz"] = b"garbage"
    m = StateManager(R2Store("b", client=s3))
    assert "x" in m.load()["jobs"] and m.restored_from_backup


def test_missing_state_with_backups_is_not_silently_empty():
    s3 = FakeS3()
    good = empty_state()
    good["jobs"]["kept"] = {}
    s3.objects["state/backups/20260915T000000Z-r.json.gz"] = encode_state(good)
    m = StateManager(R2Store("b", client=s3))
    assert "kept" in m.load()["jobs"] and not m.first_run


def test_all_corrupt_raises_unless_reset_allowed():
    s3 = FakeS3()
    s3.objects["state/state.json.gz"] = gzip.compress(b'{"schema_version": 99}')
    with pytest.raises(StateCorruptError):
        StateManager(R2Store("b", client=s3)).load()
    m = StateManager(R2Store("b", client=s3), allow_reset=True)
    assert m.load()["jobs"] == {}


def test_concurrent_modification_detected():
    s3 = FakeS3()
    StateManager(R2Store("b", client=s3)).save(empty_state(), "seed")
    a = StateManager(R2Store("b", client=s3))
    b = StateManager(R2Store("b", client=s3))
    sa, sb = a.load(), b.load()
    sa["jobs"]["a"] = {}
    a.save(sa, "runA")
    sb["jobs"]["b"] = {}
    with pytest.raises(ConcurrentModificationError):
        b.save(sb, "runB")
    assert "state/conflicts/runB.json.gz" in s3.objects
    assert "a" in StateManager(R2Store("b", client=s3)).load()["jobs"]


def test_invalid_state_never_uploaded():
    s3 = FakeS3()
    m = StateManager(R2Store("b", client=s3))
    m.load()
    with pytest.raises(StateCorruptError):
        m.save({"jobs": {}}, "bad")
    assert "state/state.json.gz" not in s3.objects


def test_retention_cleanup():
    s3 = FakeS3()
    m = StateManager(R2Store("b", client=s3), prefix="bot")
    for key in ("bot/raw/2026-08-01/r/x.jsonl.gz", "bot/raw/2026-09-15/r/x.jsonl.gz",
                "bot/runs/2026-01-01/r.json.gz", "bot/runs/latest.json"):
        s3.objects[key] = b"1"
    deleted = m.cleanup_retention(raw_days=14, run_days=90, now=NOW)
    assert deleted == {"raw/": 1, "runs/": 1}
    assert "bot/raw/2026-09-15/r/x.jsonl.gz" in s3.objects and "bot/runs/latest.json" in s3.objects


def test_selftest_r2_reports_a_refused_conditional_put_and_still_cleans_up(monkeypatch, capsys):
    from conftest import FakeClientError, make_settings

    from geojobbot import main

    class NoQuotedEtags(FakeS3):  # a bucket that refuses every If-Match, even the right one
        def put_object(self, Bucket, Key, Body, ContentType=None, IfMatch=None):
            if IfMatch is not None:
                raise FakeClientError("PreconditionFailed", 412)
            return super().put_object(Bucket, Key, Body, ContentType)

    for client, code in ((FakeS3(), 0), (NoQuotedEtags(), 1)):
        monkeypatch.setattr(main, "build_store", lambda settings, client=client: R2Store("b", client=client))
        settings = make_settings(r2_endpoint_url="https://r2.example", r2_access_key_id="k", r2_secret_access_key="s",
                                 r2_bucket_name="b")
        assert main.cmd_selftest_r2(settings, None) == code
        out = capsys.readouterr().out
        assert ("FAIL  conditional put" in out) == bool(code) and "PASS  delete" in out
        assert client.objects == {}  # nothing left behind in the bucket


# ---------------------------------------------------------------------------- hardening of the state document
def with_jobs(n: int) -> dict:
    state = empty_state()
    state["jobs"] = {f"x:{i}": {"canonical_id": f"x:{i}"} for i in range(n)}
    return state


def jobs_stored(store, key="state/state.json.gz") -> dict:
    return decode_state(store.get_bytes(key))["jobs"]


def test_a_writer_that_saves_between_the_check_and_the_put_is_not_overwritten(store):
    """The window the HEAD comparison left open: the object is still the loaded one when save() looks, and another
    writer replaces it before the PUT. Only the If-Match on the PUT itself can refuse that."""
    StateManager(store).save(empty_state(), "seed")
    a = StateManager(store)
    sa = a.load()
    sa["jobs"]["a"] = {}
    real_head, pending = store.head, [True]

    def head_then_the_other_writer(key):
        found = real_head(key)
        if key == "state/state.json.gz" and pending:
            pending.clear()
            b = StateManager(store)
            sb = b.load()
            sb["jobs"]["b"] = {}
            b.save(sb, "runB")
        return found

    store.head = head_then_the_other_writer
    with pytest.raises(ConcurrentModificationError, match="state/conflicts/runA.json.gz"):
        a.save(sa, "runA")
    assert set(jobs_stored(store)) == {"b"}                                   # the other writer's state is intact
    assert set(jobs_stored(store, "state/conflicts/runA.json.gz")) == {"a"}   # and ours is not lost either


def test_the_etag_is_the_one_of_the_bytes_that_were_decoded(store):
    """A writer that saves right after our GET: an ETag asked for afterwards would be the newer object's, and our save
    would then pass every check and put this run's older view over it."""
    StateManager(store).save(empty_state(), "seed")
    seen = store.head("state/state.json.gz")["etag"]
    real_get = store.get_tagged

    def get_then_the_other_writer(key):
        result = real_get(key)
        store.get_tagged = real_get
        b = StateManager(store)
        sb = b.load()
        sb["jobs"]["b"] = {}
        b.save(sb, "runB")
        return result

    store.get_tagged = get_then_the_other_writer
    a = StateManager(store)
    sa = a.load()
    assert a.etag == seen != store.head("state/state.json.gz")["etag"]
    sa["jobs"]["a"] = {}
    with pytest.raises(ConcurrentModificationError):
        a.save(sa, "runA")
    assert set(jobs_stored(store)) == {"b"}


def test_state_put_carries_if_match_except_for_the_very_first_write():
    class Recording(FakeS3):
        def __init__(self):
            super().__init__()
            self.conditions = []

        def put_object(self, Bucket, Key, Body, ContentType=None, IfMatch=None):
            if Key == "state/state.json.gz":
                self.conditions.append(IfMatch)
            return super().put_object(Bucket, Key, Body, ContentType, IfMatch)

    s3 = Recording()
    m = StateManager(R2Store("b", client=s3))
    state = m.load()
    first = m.save(state, "run1")            # no object yet: nothing to match (R2 documents no If-None-Match on PUT)
    state["jobs"]["x"] = {}
    second = m.save(state, "run1")           # the checkpoint and the final save of one run: against our own write
    m2 = StateManager(R2Store("b", client=s3))
    m2.save(m2.load(), "run2")               # the next runner: against what it read
    assert s3.conditions == [None, f'"{first}"', f'"{second}"']


def test_a_state_that_lost_most_of_its_jobs_is_not_saved_unless_allowed(store, monkeypatch):
    n = SHRINK_GUARD_MIN_JOBS + 100
    StateManager(store).save(with_jobs(n), "seed")
    m = StateManager(store)
    state = m.load()
    assert m.jobs_at_load == n and m.allow_shrink is False
    state["jobs"] = dict(list(state["jobs"].items())[: n // 2 - 1])           # a pruning bug: one fewer than half is left
    with pytest.raises(StateShrinkError, match="ALLOW_STATE_SHRINK=true") as refused:
        m.save(state, "gutted")
    assert isinstance(refused.value, StateCorruptError)                       # the pipeline already stops a run over these
    assert len(jobs_stored(store)) == n and store.list_keys("state/backups/") == []   # nothing was touched
    assert len(jobs_stored(store, "state/shrunk/gutted.json.gz")) == n // 2 - 1       # what the run had is kept apart
    with pytest.raises(StateShrinkError):
        m.save(state, "gutted")                                               # asking again changes nothing

    allowed = StateManager(store, allow_shrink=True)
    allowed.load()
    allowed.save(state, "meant")
    assert len(jobs_stored(store)) == n // 2 - 1

    monkeypatch.setenv("ALLOW_STATE_SHRINK", "true")                          # how it reaches the scraper today
    assert StateManager(store).allow_shrink is True and StateManager(store, allow_shrink=False).allow_shrink is False
    from geojobbot.config import Settings, load_settings
    assert load_settings().allow_state_shrink is True and Settings().allow_state_shrink is False


def test_the_shrink_guard_leaves_honest_changes_alone(store):
    n = SHRINK_GUARD_MIN_JOBS
    StateManager(store).save(with_jobs(n), "seed")
    m = StateManager(store)
    state = m.load()
    state["jobs"] = dict(list(state["jobs"].items())[: n // 2])               # exactly half: the retention at work
    m.save(state, "half")
    state["jobs"] = dict(list(state["jobs"].items())[: n // 2 - 1])           # judged against the load, not the last save
    with pytest.raises(StateShrinkError):
        m.save(state, "half")

    small = StateManager(store)
    state = small.load()                                                      # 250 jobs: below the guard's floor
    state["jobs"] = {}
    small.save(state, "small")
    assert jobs_stored(store) == {}
    never_loaded = StateManager(store)                                        # nothing to compare with
    never_loaded.etag = store.head("state/state.json.gz")["etag"]
    never_loaded.save(empty_state(), "seed-again")


def test_old_backups_keep_the_first_of_each_of_the_last_days(monkeypatch):
    monkeypatch.setattr(state_module, "utcnow", lambda: datetime(2026, 9, 21, 6, 0, tzinfo=timezone.utc))
    s3 = FakeS3()
    for day in range(1, 21):                                                  # 20 days, three runs a day
        for hour in ("01", "09", "17"):
            s3.objects[f"state/backups/202609{day:02d}T{hour}0000Z-r.json.gz"] = encode_state(empty_state())
    s3.objects["state/state.json.gz"] = encode_state(empty_state())
    m = StateManager(R2Store("b", client=s3), backups_keep=5)
    m.save(m.load(), "now")
    kept = sorted(k[len("state/backups/"):-len(".json.gz")] for k in s3.objects if k.startswith("state/backups/"))
    newest = ["20260919T170000Z-r", "20260920T010000Z-r", "20260920T090000Z-r", "20260920T170000Z-r", "20260921T060000Z-now"]
    first_of_day = [f"202609{day:02d}T010000Z-r" for day in range(22 - BACKUP_DAILY_DAYS, 20)]  # the 8th to the 19th
    assert kept == sorted(newest + first_of_day)                              # the 20th and 21st have theirs among the newest
    assert len({name[:8] for name in kept}) == BACKUP_DAILY_DAYS


def test_an_empty_object_fails_the_read_back():
    class WritesNothing(FakeS3):  # the PUT is acknowledged, the object is there, and it is empty
        def put_object(self, Bucket, Key, Body, ContentType=None, IfMatch=None):
            response = super().put_object(Bucket, Key, Body, ContentType, IfMatch)
            if Key == "state/state.json.gz":
                self.objects[Key] = b""
            return response

    m = StateManager(R2Store("b", client=WritesNothing()))
    state = m.load()
    with pytest.raises(StateCorruptError, match="read back with 0 bytes"):
        m.save(state, "run1")

    class SaysNoSize(FakeS3):  # a size that is not given is not a size of zero
        def head_object(self, Bucket, Key):
            response = super().head_object(Bucket, Key)
            del response["ContentLength"]
            return response

    store = R2Store("b", client=SaysNoSize())
    m = StateManager(store)
    assert m.save(m.load(), "run1") and store.head("state/state.json.gz")["size"] is None


def test_a_damaged_state_object_does_not_take_a_backup_slot(monkeypatch):
    monkeypatch.setattr(state_module, "utcnow", lambda: NOW)
    s3 = FakeS3()
    s3.objects["state/backups/20260915T000000Z-r.json.gz"] = encode_state(with_jobs(3))
    s3.objects["state/state.json.gz"] = b"garbage"
    m = StateManager(R2Store("b", client=s3), backups_keep=1)
    state = m.load()
    assert m.damaged_at_load and m.restored_from_backup and len(state["jobs"]) == 3
    m.save(state, "fix")
    assert [k for k in s3.objects if k.startswith("state/backups/")] == ["state/backups/20260915T000000Z-r.json.gz"]
    assert s3.objects["state/damaged/20260916T120000Z-fix.json.gz"] == b"garbage"   # set aside, not thrown away
    healthy = StateManager(R2Store("b", client=s3), backups_keep=2)
    state = healthy.load()
    assert not healthy.damaged_at_load and len(state["jobs"]) == 3
    healthy.save(state, "next")                                               # a readable previous version: a backup again
    backups = sorted(k for k in s3.objects if k.startswith("state/backups/"))
    assert backups[-1] == "state/backups/20260916T120000Z-next.json.gz" and len(backups) == 2
    assert all(len(decode_state(s3.objects[k])["jobs"]) == 3 for k in backups)


def test_a_gzip_header_followed_by_garbage_is_a_corrupt_state_not_a_crash():
    s3 = FakeS3()
    s3.objects["state/backups/20260915T000000Z-r.json.gz"] = encode_state(with_jobs(2))
    s3.objects["state/state.json.gz"] = encode_state(with_jobs(2))[:10] + b"not a deflate stream at all" * 4  # zlib.error
    m = StateManager(R2Store("b", client=s3))
    assert len(m.load()["jobs"]) == 2 and m.restored_from_backup and m.damaged_at_load
