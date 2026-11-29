from web_auth import authorize
import pytest

from tmi import budgets
from tmi.errors import BudgetExceeded
from tmi.paths import project_root
from tmi.studio import Studio


def _desk(tmp_path, **env):
    base = {"TMI_PROVIDER_MODE": "live", "TMI_BUDGET_USD": "10"}
    base.update(env)
    return Studio.open(project_root(), data_path=tmp_path, env_file=tmp_path / "missing.env",
                       environ=base, use_process_env=False)


def _approve(desk, amount, episode="", note="t", provider="openai", op="chat"):
    a = desk.gate.request_spend(provider=provider, operation=op, amount_usd=amount, episode_id=episode, note=note)
    desk.gate.grant(a["id"])
    return a["id"]


class Spy:
    def __init__(self):
        self.n = 0

    def __call__(self):
        self.n += 1
        return {"ok": True}


def _paid(desk, aid, est, episode="", provider="openai"):
    spy = Spy()
    desk.gate.run_paid(provider=provider, operation="chat", estimate_usd=est, approval_id=aid,
                       episode_id=episode, call=spy)
    return spy


def test_existing_approval_still_works_and_ledgers(tmp_path):
    desk = _desk(tmp_path)
    spy = _paid(desk, _approve(desk, 0.5, "ep1"), 0.5, "ep1")
    assert spy.n == 1 and desk.db.spent_usd() == pytest.approx(0.5)


@pytest.mark.parametrize("level,setup,episode", [
    ("application", {"application_usd": 0.2}, ""),
    ("project", {"project": {"p1": 0.2}, "episode_projects": {"ep1": "p1"}}, "ep1"),
    ("episode", {"episode": {"ep1": 0.2}}, "ep1"),
    ("provider", {"provider": {"openai": 0.2}}, ""),
])
def test_each_level_blocks_without_transport(tmp_path, level, setup, episode):
    desk = _desk(tmp_path)
    budgets.save(desk.settings, setup)
    aid = _approve(desk, 0.5, episode)
    spy = Spy()
    with pytest.raises(BudgetExceeded) as exc:
        desk.gate.run_paid(provider="openai", operation="chat", estimate_usd=0.5, approval_id=aid,
                           episode_id=episode, call=spy)
    assert f"{level} budget exceeded" in str(exc.value) and "No request was sent" in str(exc.value)
    assert spy.n == 0 and desk.db.spent_usd() == 0


def test_episode_default_is_5000_inr(tmp_path):
    desk = _desk(tmp_path, TMI_BUDGET_USD="1000", TMI_INR_PER_USD="100")
    aid = _approve(desk, 60, "ep9")
    spy = Spy()
    with pytest.raises(BudgetExceeded, match="episode budget exceeded"):
        desk.gate.run_paid(provider="openai", operation="chat", estimate_usd=60, approval_id=aid,
                           episode_id="ep9", call=spy)
    assert spy.n == 0
    assert budgets.load(desk.settings)["episode_default_inr"] == 5000


def test_task_level_prevents_splitting(tmp_path):
    desk = _desk(tmp_path)
    budgets.save(desk.settings, {"task": {"job7": 1.0}})
    first = _approve(desk, 0.6, note="part 1 [task:job7]")
    second = _approve(desk, 0.6, note="part 2 [task:job7]")
    spy = Spy()
    with pytest.raises(BudgetExceeded, match="task budget exceeded"):
        desk.gate.run_paid(provider="openai", operation="chat", estimate_usd=0.6, approval_id=first,
                           episode_id="", call=spy)
    assert spy.n == 0
    desk.gate.deny(second)
    assert _paid(desk, first, 0.6).n == 1


def test_metered_checks_levels(tmp_path):
    desk = _desk(tmp_path)
    budgets.save(desk.settings, {"provider": {"openai": 0.1}})
    aid = _approve(desk, 1.0)
    spy = Spy()
    with pytest.raises(BudgetExceeded, match="provider budget exceeded"):
        desk.gate.run_metered(provider="openai", operation="chat", estimate_usd=0.2, approval_id=aid,
                              used_usd=0, run_id="r1", call=spy)
    assert spy.n == 0


def test_save_validates_and_never_auto_raises(tmp_path):
    desk = _desk(tmp_path)
    with pytest.raises(ValueError):
        budgets.save(desk.settings, {"application_usd": -1})
    budgets.save(desk.settings, {"provider": {"openai": 0.1}})
    aid = _approve(desk, 0.5)
    with pytest.raises(BudgetExceeded):
        desk.gate.run_paid(provider="openai", operation="chat", estimate_usd=0.5, approval_id=aid,
                           episode_id="", call=Spy())
    assert budgets.load(desk.settings)["provider"] == {"openai": 0.1}


def test_budget_endpoints(tmp_path):
    from fastapi.testclient import TestClient
    from tmi.web.server import create_app

    desk = _desk(tmp_path, TMI_PROVIDER_MODE="mock")
    c = TestClient(create_app(desk))
    authorize(c)
    r = c.post("/api/budgets", json={"provider": {"openai": 2}, "episode": {"ep1": 3}}).json()
    assert r["limits"]["provider"] == {"openai": 2.0} and r["spend"]["provider"]["openai"]["remaining_usd"] == 2.0
    assert c.get("/api/budgets").json()["spend"]["episode"]["ep1"]["limit_usd"] == 3.0
    assert c.post("/api/budgets", json={"task": {"x": "abc"}}).status_code == 400
