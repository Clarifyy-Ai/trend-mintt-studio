"""Conversation switching must not mix messages, attachments, or queued work."""

import sqlite3

from tmi.chat_files import attach_chat_file, list_chat_files
from tmi.db import Database
from tmi.studio import Studio


def test_chat_job_keeps_original_conversation_when_user_switches(tmp_path):
    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False)
    try:
        agent_id = studio.active_agent()["id"]
        first = studio.db.active_conversation_id(agent_id)
        job_id = studio.enqueue_chat(agent_id, "Hello")
        second = studio.db.create_conversation(agent_id)["id"]
        payload = studio.db.get_job(job_id)["payload"]
        studio._chat_job(payload)
        assert studio.db.messages(agent_id) == []
        studio.db.select_conversation(agent_id, first)
        assert [row["role"] for row in studio.db.messages(agent_id)] == ["user", "assistant"]
        assert studio.db.messages(agent_id)[1]["mock"] == 1
        studio.db.set_conversation_project(agent_id, "episode-one")
        studio.db.select_conversation(agent_id, second)
        assert studio.db.messages(agent_id) == []
        assert studio.db.conversation_project(agent_id) == ""
        studio.db.select_conversation(agent_id, first)
        assert studio.db.conversation_project(agent_id) == "episode-one"
    finally:
        studio.close()


def test_attached_text_stays_in_its_conversation(tmp_path):
    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False)
    try:
        agent_id = studio.active_agent()["id"]
        first = studio.db.active_conversation_id(agent_id)
        source = tmp_path / "notes.txt"
        source.write_text("Reviewed notes for this project", encoding="utf-8")
        item = attach_chat_file(studio, agent_id, source)
        assert item["kind"] == "text"
        assert len(list_chat_files(studio, agent_id)) == 1
        studio.db.create_conversation(agent_id)
        assert list_chat_files(studio, agent_id) == []
        assert len(list_chat_files(studio, agent_id, first)) == 1
    finally:
        studio.close()


def test_conversation_rename_search_and_delete_are_scoped(tmp_path):
    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False)
    try:
        agent_id = studio.active_agent()["id"]
        first = studio.db.active_conversation_id(agent_id)
        studio.db.add_message(agent_id, "user", "Temple notes", mock=False)
        second = studio.db.create_conversation(agent_id, "Second chat")["id"]
        studio.db.add_message(agent_id, "user", "Ocean notes", mock=False)
        renamed = studio.db.rename_conversation(agent_id, first, "Temple project")
        assert renamed["title"] == "Temple project"
        assert [item["id"] for item in studio.db.search_conversations(agent_id, "Temple")] == [first]
        assert [item["id"] for item in studio.db.search_conversations(agent_id, "Ocean")] == [second]
        assert studio.db.delete_conversation(agent_id, second) == first
        assert studio.db.active_conversation_id(agent_id) == first
        assert [item["content"] for item in studio.db.messages(agent_id)] == ["Temple notes"]
        assert studio.db.delete_conversation(agent_id, first) != first
        assert studio.db.messages(agent_id) == []
    finally:
        studio.close()


def test_cannot_delete_conversation_with_active_job(tmp_path):
    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False)
    try:
        agent_id = studio.active_agent()["id"]
        conversation_id = studio.db.active_conversation_id(agent_id)
        studio.enqueue_chat(agent_id, "Hello")
        import pytest
        with pytest.raises(ValueError, match="active work"):
            studio.db.delete_conversation(agent_id, conversation_id)
        assert studio.db.active_conversation_id(agent_id) == conversation_id
    finally:
        studio.close()


def test_existing_agent_messages_migrate_to_previous_chat(tmp_path):
    path = tmp_path / "old.db"
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE agents (id TEXT PRIMARY KEY, name TEXT NOT NULL, provider TEXT NOT NULL, "
                       "model TEXT NOT NULL, context_label TEXT NOT NULL, system_prompt TEXT NOT NULL, "
                       "memory TEXT NOT NULL DEFAULT '', enabled_tools TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL)")
    connection.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, agent_id TEXT NOT NULL, "
                       "role TEXT NOT NULL, content TEXT NOT NULL, mock INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL)")
    connection.execute("INSERT INTO agents VALUES ('a1', 'Producer', 'openai', 'test', '', '', '', '', 'old')")
    connection.execute("INSERT INTO messages (agent_id, role, content, mock, created_at) "
                       "VALUES ('a1', 'user', 'Earlier project', 0, 'old')")
    connection.commit()
    connection.close()
    database = Database(path)
    try:
        assert database.conversations("a1")[0]["title"] == "Previous chat"
        assert database.messages("a1")[0]["content"] == "Earlier project"
    finally:
        database.close()
