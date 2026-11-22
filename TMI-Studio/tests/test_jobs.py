import time

from tmi.paths import project_root
from tmi.studio import Studio


def test_chat_returns_while_production_job_runs(tmp_path):
    desk = Studio.open(
        project_root(),
        data_path=tmp_path,
        env_file=tmp_path / "missing.env",
        environ={"TMI_PROVIDER_MODE": "mock", "TMI_BUDGET_USD": "10"},
        use_process_env=False,
        start_workers=True,
    )
    started = {"ok": False}
    finished = {"ok": False}

    def slow(_payload):
        started["ok"] = True
        time.sleep(0.7)
        finished["ok"] = True
        return {"ok": True}

    desk.jobs.register("slow", slow)
    desk.jobs.enqueue("slow", {}, lane="production")
    for _ in range(50):
        if started["ok"]:
            break
        time.sleep(0.02)
    assert started["ok"]
    agent = desk.db.agents()[0]
    chat_job = desk.enqueue_chat(agent["id"], "సమాచారం ఉందా?")
    done = desk.jobs.wait(chat_job, timeout=2)
    assert done["status"] == "done"
    assert finished["ok"] is False
    for _ in range(40):
        if finished["ok"]:
            break
        time.sleep(0.05)
    desk.close()


def test_produce_command_returns_without_rendering(tmp_path):
    desk = Studio.open(
        project_root(),
        data_path=tmp_path,
        env_file=tmp_path / "missing.env",
        environ={"TMI_PROVIDER_MODE": "mock"},
        use_process_env=False,
        start_workers=False,
    )
    agent = desk.db.agents()[0]
    t0 = time.perf_counter()
    result = desk.chat_now(agent["id"], "/produce jagannath-temple")
    assert time.perf_counter() - t0 < 0.4
    assert "Queued production job" in result["reply"]
    assert any(job["kind"] == "episode" and job["status"] == "queued" for job in desk.db.jobs())
    desk.close()


def test_cli_providers_and_doctor():
    from tmi.cli import main

    assert main(["providers"]) == 0
    assert main(["doctor"]) == 0
    assert main(["agents", "list"]) == 0
