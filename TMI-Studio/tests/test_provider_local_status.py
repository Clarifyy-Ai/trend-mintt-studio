from tmi.studio import Studio


def test_local_provider_status_never_claims_connection(tmp_path):
    def forbidden_transport(*_args, **_kwargs):
        raise AssertionError("network called")

    desk = Studio.open(data_path=tmp_path, env_file=tmp_path / "missing.env",
                       environ={"OPENAI_API_KEY": "test-only"}, use_process_env=False,
                       transport=forbidden_transport)
    try:
        status = desk.provider_status()
        assert status["connected"] is False
        assert status["network_test_performed"] is False
        assert any(item["key_configured"] for item in status["agents"])
    finally:
        desk.close()
