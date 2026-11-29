"""Launch the Trend Mintt Studio web UI in a desktop window.

Usage: python -m tmi.webapp [--browser] [--port N]
Starts uvicorn on 127.0.0.1 (random free port) and opens a pywebview window.
Falls back to the default browser when pywebview is unavailable.
"""

from __future__ import annotations

import argparse
import socket
import threading
import time
import urllib.request
import webbrowser

HOST = "127.0.0.1"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((HOST, 0))
        return sock.getsockname()[1]


def start_server(port: int):
    import os
    import sys

    import uvicorn

    from tmi.web.server import create_app

    # A windowed (no-console) exe has no stdout/stderr; uvicorn's log setup needs them.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    app = create_app()
    app.state.allowed_port = port  # DNS-rebinding guard: Host must name this exact port
    config = uvicorn.Config(app, host=HOST, port=port, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    url = f"http://{HOST}:{port}/"
    for _ in range(100):
        try:
            urllib.request.urlopen(url + "api/health", timeout=0.5)
            break
        except Exception:
            time.sleep(0.1)
    # One-time link: the server swaps it for an HttpOnly SameSite=Strict cookie, then redirects to "/".
    launch_url = f"{url}?tmi_bootstrap={app.state.bootstrap_token}"
    return server, thread, launch_url


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tmi-web")
    parser.add_argument("--browser", action="store_true", help="Open in the default browser instead of a window")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--headless", action="store_true", help="Serve only; open no window or browser (testing)")
    args = parser.parse_args(argv)
    server, thread, url = start_server(args.port or free_port())
    webview = None
    if args.headless:
        # Install verification / tools: open this link once, or use `Authorization: Bearer $TMI_WEB_TOKEN`.
        print(f"TMI_WEB_BOOTSTRAP_URL={url}", flush=True)
        try:
            while thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        server.should_exit = True
        thread.join(timeout=3)
        return 0
    if not args.browser:
        try:
            import webview  # type: ignore
        except ImportError:
            webview = None
    if webview is not None:
        webview.create_window("Trend Mintt Studio", url, width=1360, height=880, min_size=(420, 560),
                              background_color="#0b0f0d")
        webview.start()
    else:
        print(f"Trend Mintt Studio running at {url.split('?', 1)[0]} (Ctrl+C to stop)")
        webbrowser.open(url)
        try:
            while thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
    server.should_exit = True
    thread.join(timeout=3)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
