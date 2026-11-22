from tmi.paths import project_root
from tmi.pipeline import run_episode
from tmi.studio import Studio


def test_jagannath_mock_package_passes_twenty_checks(tmp_path):
    desk = Studio.open(
        project_root(),
        data_path=tmp_path,
        env_file=tmp_path / "missing.env",
        environ={"TMI_PROVIDER_MODE": "mock", "TMI_BUDGET_USD": "10"},
        use_process_env=False,
    )
    result = run_episode(
        desk,
        "jagannath-temple",
        topic="Jagannath Temple, Puri",
        approve_visuals=True,
        mode="mock",
    )
    report = result["qc"]
    failed = [item for item in report["checks"] if not item["passed"]]
    assert report["total"] == 20
    assert failed == [], failed
    assert result["publish_ready"] is False
    desk.close()
