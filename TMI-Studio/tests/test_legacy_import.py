import hashlib
import sqlite3

import pytest

from tmi.db import SCHEMA
from tmi.library import Library
from tmi.memory.store import MemoryStore
from tmi.store import legacy_import as li


@pytest.fixture
def legacy_dir(tmp_path):
    d = tmp_path / "old"
    d.mkdir()
    conn = sqlite3.connect(d / "studio.db")
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO agents (id,name,provider,model,context_label,system_prompt,memory,created_at) "
                 "VALUES ('a1','Writer','openai','gpt','ctx','be nice','- likes short intros\n- uses dark theme','2025-01-01')")
    conn.execute("INSERT INTO conversations VALUES ('c1','a1','Episode ideas','', '2025-01-02','2025-01-02')")
    conn.execute("INSERT INTO messages (agent_id,role,content,mock,created_at,conversation_id) "
                 "VALUES ('a1','user','pitch me ideas',0,'2025-01-02','c1')")
    conn.execute("INSERT INTO messages (agent_id,role,content,mock,created_at,conversation_id) "
                 "VALUES ('a1','assistant','idea one',0,'2025-01-02','c1')")
    conn.execute("INSERT INTO ledger (ts,provider,operation,actual_usd,mock,note) VALUES ('t','openai','chat',0.25,0,'')")
    conn.execute("INSERT INTO ledger (ts,provider,operation,actual_usd,mock,note) VALUES ('t','mock','chat',9,1,'')")
    conn.execute("INSERT INTO app_state VALUES ('active_agent_id','a1')")
    conn.commit()
    conn.close()
    m = sqlite3.connect(d / "memory.db")
    m.execute("CREATE TABLE memories (id INTEGER PRIMARY KEY, text TEXT, norm TEXT, category TEXT, "
              "created_at TEXT, updated_at TEXT)")
    m.execute("INSERT INTO memories (text,norm,category,created_at,updated_at) "
              "VALUES ('Owner lives in Pune','owner lives in pune','person','x','x')")
    m.commit()
    m.close()
    return d


def _digest(d):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(d.iterdir())}


@pytest.fixture
def sinks(tmp_path):
    mem = MemoryStore(tmp_path / "mem")
    yield mem, Library(tmp_path / "lib")
    mem.close()


def test_no_legacy_data(tmp_path):
    assert li.run_import(dry_run=False, legacy_dir=tmp_path)["status"] == "no_legacy_data"


def test_dry_run_writes_nothing(legacy_dir, sinks):
    mem, lib = sinks
    before = _digest(legacy_dir)
    r = li.run_import(dry_run=True, legacy_dir=legacy_dir, memory_store=mem, library=lib)
    assert r["status"] == "dry_run"
    assert r["planned"] == {"meta_keys": 4, "memory_facts": 3, "library_transcripts": 1}
    assert r["source_counts"]["messages"] == 2
    assert li._meta_get(li.MARKER_KEY, None) is None
    assert lib.list(recursive=True) == []
    assert _digest(legacy_dir) == before


def test_import_copies_and_is_idempotent(legacy_dir, sinks):
    mem, lib = sinks
    before = _digest(legacy_dir)
    r = li.run_import(dry_run=False, legacy_dir=legacy_dir, memory_store=mem, library=lib)
    assert r["status"] == "imported", r
    assert r["imported"] == {"meta_keys": 4, "memory_facts": 3, "library_transcripts": 1}

    import json
    agents = json.loads(li._meta_get(li.META_PREFIX + "agents", None))
    assert agents[0]["name"] == "Writer"
    assert json.loads(li._meta_get(li.META_PREFIX + "ledger_summary", None))["actual_usd_total"] == 0.25
    assert li._meta_get(li.MARKER_KEY, None)

    items = lib.list(folder=li.LIBRARY_FOLDER)
    assert len(items) == 1 and "legacy" in items[0]["tags"]
    assert lib.search("pitch")

    # second run is a no-op
    r2 = li.run_import(dry_run=False, legacy_dir=legacy_dir, memory_store=mem, library=lib)
    assert r2["status"] == "already_imported"
    assert len(lib.list(recursive=True)) == 1

    # old files untouched, no -wal/-shm created
    assert _digest(legacy_dir) == before


def test_find_legacy_dir(legacy_dir, tmp_path):
    assert li.find_legacy_dir([tmp_path / "nope", legacy_dir]) == legacy_dir
    assert li.find_legacy_dir([tmp_path / "nope"]) is None
