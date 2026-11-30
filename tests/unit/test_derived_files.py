"""Derived files beside the state (descriptions, sponsor registers): an empty start is acceptable, a silent loss is not."""
import gzip
import json

import pytest
from conftest import FakeS3

from geojobbot.core.descriptions import SUFFIX, DescriptionStore
from geojobbot.insights.sponsors import STORE_SUFFIX, SponsorRegistry
from geojobbot.storage.base import StorageError
from geojobbot.storage.r2 import R2Store
from geojobbot.storage.state import StateManager

TEXT = "The full text of a posting that was worth keeping. " * 10
DAMAGE = {
    "not gzip, not JSON": b"{\"a:1\": \"cut off",
    "a gzip header, then garbage": gzip.compress(b"{}")[:10] + b"not a deflate stream at all" * 4,
    "a failed checksum": gzip.compress(b'{"a:1": "text"}')[:-8] + b"\x00" * 8,
    "a list where the mapping was": gzip.compress(b'["a:1", "text"]'),
}


def gz(obj) -> bytes:
    return gzip.compress(json.dumps(obj).encode())


def stored(s3, key):
    return json.loads(gzip.decompress(s3.objects[key]))


@pytest.mark.parametrize("damage", DAMAGE.values(), ids=DAMAGE.keys())
def test_damaged_descriptions_are_set_aside_before_they_are_written_over(damage, caplog):
    s3 = FakeS3()
    s3.objects["bot/" + SUFFIX] = damage
    manager = StateManager(R2Store("b", client=s3), prefix="bot")
    with caplog.at_level("WARNING"):
        store = DescriptionStore.load(manager)
    assert store.damaged and not store.unreadable and store.data == {}
    assert "descriptions damaged" in caplog.text
    assert set(s3.objects) == {"bot/" + SUFFIX}  # reading writes nothing: commands load this file too
    assert store.save(manager) is False and set(s3.objects) == {"bot/" + SUFFIX}  # nothing to save: nothing copied
    store.put("a:1", TEXT)
    assert store.save(manager) is True and not store.damaged
    assert s3.objects["bot/" + SUFFIX + ".damaged"] == damage  # the bytes that could not be read are still there
    assert stored(s3, "bot/" + SUFFIX) == {"a:1": TEXT.strip()}
    assert DescriptionStore.load(manager).get("a:1") and not DescriptionStore.load(manager).damaged


def test_the_damaged_copy_is_made_once_and_never_for_a_healthy_file():
    s3 = FakeS3()
    manager = StateManager(R2Store("b", client=s3))
    store = DescriptionStore.load(manager)  # no file yet: an ordinary first run
    assert not store.damaged and not store.unreadable
    store.put("a:1", TEXT)
    store.save(manager)
    store = DescriptionStore.load(manager)
    store.put("a:2", TEXT)
    store.save(manager)
    assert set(s3.objects) == {SUFFIX}  # a readable file is simply written again

    s3.objects[SUFFIX] = b"first damage"
    store = DescriptionStore.load(manager)
    store.put("a:1", TEXT)
    store.save(manager)
    store.put("a:2", TEXT)
    store.save(manager)  # the same store saving again: the file is ours now
    s3.objects[SUFFIX] = b"second damage"
    store = DescriptionStore.load(manager)
    store.put("a:3", TEXT)
    store.save(manager)
    assert s3.objects[SUFFIX + ".damaged"] == b"first damage"  # one copy, the first; not one per run
    assert set(s3.objects) == {SUFFIX, SUFFIX + ".damaged"} and set(stored(s3, SUFFIX)) == {"a:3"}


def test_damaged_descriptions_are_not_written_over_when_the_copy_cannot_be_made():
    class NoCopies(FakeS3):
        def copy_object(self, Bucket, Key, CopySource):
            raise ConnectionError("network down")

    s3 = NoCopies()
    s3.objects[SUFFIX] = b"damaged"
    manager = StateManager(R2Store("b", client=s3))
    store = DescriptionStore.load(manager)
    store.put("a:1", TEXT)
    with pytest.raises(StorageError):  # the pipeline logs it and goes on: descriptions are optional
        store.save(manager)
    assert s3.objects == {SUFFIX: b"damaged"} and store.damaged and store.dirty  # the next run tries again


def test_a_missing_sponsor_file_is_an_empty_register_that_is_saved():
    s3 = FakeS3()
    manager = StateManager(R2Store("b", client=s3))
    registry = SponsorRegistry.load(manager)
    assert not registry.unreadable and not registry.damaged and registry.data == {"registers": {}}
    registry.data["registers"]["uk"] = {"esri uk": {"n": "Esri (UK) Ltd"}}
    registry.save(manager)
    assert stored(s3, STORE_SUFFIX)["registers"]["uk"] and set(s3.objects) == {STORE_SUFFIX}
    assert SponsorRegistry.load(manager).data["registers"]["uk"] == {"esri uk": {"n": "Esri (UK) Ltd"}}


def test_a_sponsor_file_that_could_not_be_fetched_is_not_written_over_on_this_run(caplog):
    s3 = FakeS3()
    kept = gz({"checked_at": "2026-09-10T00:00:00+00:00", "registers": {"uk": {"esri uk": {"n": "Esri (UK) Ltd"}},
                                                                           "ca": {"pomerleau": {"n": "Pomerleau inc."}}}})
    s3.objects[STORE_SUFFIX] = kept
    manager = StateManager(R2Store("b", client=s3))
    s3.fail = ConnectionError("network down")
    registry = SponsorRegistry.load(manager)  # never stops a run
    s3.fail = None
    assert registry.unreadable and registry.data == {"registers": {}}
    registry.data["registers"]["uk"] = {"only this one downloaded today": {"n": "x"}}  # what a refresh would leave
    with caplog.at_level("WARNING"):
        registry.save(manager)
    assert s3.objects == {STORE_SUFFIX: kept} and "not saved" in caplog.text  # five registers are not traded for one
    assert set(SponsorRegistry.load(manager).data["registers"]) == {"uk", "ca"}  # the next run reads them again


@pytest.mark.parametrize("damage", DAMAGE.values(), ids=DAMAGE.keys())
def test_a_damaged_sponsor_file_is_set_aside_and_downloaded_again(damage):
    s3 = FakeS3()
    s3.objects[STORE_SUFFIX] = damage
    manager = StateManager(R2Store("b", client=s3))
    registry = SponsorRegistry.load(manager)
    assert registry.damaged and not registry.unreadable and registry.data == {"registers": {}}
    assert registry.stale(None)  # nothing checked: the pipeline downloads the registers on this run
    registry.data["registers"]["uk"] = {"esri uk": {"n": "Esri (UK) Ltd"}}
    registry.save(manager)
    assert s3.objects[STORE_SUFFIX + ".damaged"] == damage and stored(s3, STORE_SUFFIX)["registers"]["uk"]
    assert not SponsorRegistry.load(manager).damaged  # it does not stay stuck on a file nobody can read
