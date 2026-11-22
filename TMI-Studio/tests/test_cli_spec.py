from argparse import Namespace

from tmi.cli import estimate_cmd, episode_cmd, list_episodes, report_cmd, status_cmd
from tmi.paths import project_root
from tmi.pipeline import create_episode
from tmi.studio import Studio


def desk(tmp_path):
    return Studio.open(
        project_root(),
        data_path=tmp_path,
        env_file=tmp_path / "missing.env",
        environ={"TMI_PROVIDER_MODE": "mock", "TMI_BUDGET_INR": "5000"},
        use_process_env=False,
        start_workers=False,
    )


def test_estimate_is_provisional_and_does_not_spend(tmp_path, capsys):
    studio = desk(tmp_path)
    try:
        args = Namespace(topic="test", format="both", duration=10)
        assert estimate_cmd(studio, args) == 0
        output = capsys.readouterr().out
        assert '"provisional": true' in output
        assert '"spend_started": false' in output
        assert studio.db.ledger() == []
    finally:
        studio.close()


def test_list_status_and_report_are_read_only(tmp_path, capsys):
    studio = desk(tmp_path)
    try:
        create_episode(studio, "EP002", "Offline planning fixture")
        assert list_episodes(studio) == 0
        assert "EP002" in capsys.readouterr().out
        assert status_cmd(studio, "EP002") == 0
        assert "No stages recorded" in capsys.readouterr().out
        assert report_cmd(studio, "EP002") == 0
        assert "exists=False" in capsys.readouterr().out
    finally:
        studio.close()


def test_episode_dry_run_writes_nothing(tmp_path, capsys):
    studio = desk(tmp_path)
    try:
        args = Namespace(
            episode_cmd="run",
            episode_id="EP999",
            topic="No-write topic",
            mode="mock",
            approve_visuals=False,
            background=False,
            dry_run=True,
            format="both",
            duration=10,
            until="complete",
            auto=False,
        )
        assert episode_cmd(studio, args) == 0
        assert '"files_written": 0' in capsys.readouterr().out
        assert not (tmp_path / "episodes" / "EP999").exists()
    finally:
        studio.close()
