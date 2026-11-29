"""Test helper: authenticate a Starlette TestClient against the local web API."""


def authorize(client):
    """Attach the per-launch API token as a Bearer header, then load the shell page."""
    client.headers["Authorization"] = f"Bearer {client.app.state.local_session}"
    return client.get("/")
