from tmi.config import Settings
from tmi.config import load_settings
from tmi.readiness import readiness


def test_readiness_never_claims_automatic_pipeline_from_keys(tmp_path, monkeypatch):
    import tmi.readiness as module

    (tmp_path / "assets" / "fonts").mkdir(parents=True)
    (tmp_path / "assets" / "fonts" / "NotoSansTelugu-Regular.ttf").write_bytes(b"font")
    (tmp_path / "brand").mkdir()
    (tmp_path / "brand" / "TMi_logo_original.png").write_bytes(b"logo")
    monkeypatch.setattr(module.shutil, "which", lambda _: "present")
    monkeypatch.setattr(module, "raqm_available", lambda: True)
    settings = Settings(tmp_path, tmp_path / "data", provider_mode="live", allow_live_run=True,
                        keys={"OPENAI_API_KEY": "secret", "ELEVENLABS_API_KEY": "secret", "TAVILY_API_KEY": "secret"})
    report = readiness(settings)
    assert report["local_publish_render_ready"] is True
    assert report["checks"]["automatic_live_episode"] is False
    assert report["automatic_episode_ready"] is False
    assert report["network_tests_performed"] is False


def test_stable_desktop_env_path_can_be_selected_without_moving_assets(tmp_path, monkeypatch):
    install = tmp_path / "install"
    install.mkdir()
    private = tmp_path / "profile" / ".env"
    private.parent.mkdir()
    private.write_text("OPENAI_API_KEY=local-test-value\n", encoding="utf-8")
    monkeypatch.setenv("TMI_ENV_FILE", str(private))
    monkeypatch.setenv("TMI_DATA_DIR", str(tmp_path / "profile" / "data"))
    settings = load_settings(install)
    assert settings.project_root == install
    assert settings.env_file == private
    assert settings.data_dir == private.parent / "data"
    assert settings.key_set("OPENAI_API_KEY")
