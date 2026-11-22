from tmi.agents import create_agent, delete_agent, update_agent
from tmi.studio import Studio


def test_agent_memory_tools_and_history(tmp_path):
    desk = Studio.open(data_path=tmp_path, env_file=tmp_path / "missing.env", use_process_env=False)
    try:
        agent = create_agent(desk.db, name="Other channel", provider="gemini", model="",
                             context_label="history", system_prompt="Cite sources", enabled_tools="status,produce")
        edited = update_agent(desk.db, agent["id"], memory="Speak standard Telugu", model="gemini-test")
        assert edited["memory"] == "Speak standard Telugu"
        assert edited["model"] == "gemini-test"
        denied = desk.chat_now(agent["id"], "/approve ep1 visuals")
        assert "not allowed" in denied["reply"]
        assert desk.db.messages(agent["id"])[-1]["content"] == denied["reply"]
        queued = desk.chat_now(agent["id"], "/produce ep1 | Konark Sun Temple")
        assert "Queued production job" in queued["reply"]
        assert desk.db.jobs()[0]["payload"]["topic"] == "Konark Sun Temple"
        delete_agent(desk.db, agent["id"])
        assert desk.db.get_agent(agent["id"]) is None
        assert desk.db.messages(agent["id"]) == []
    finally:
        desk.close()
