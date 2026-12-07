from __future__ import annotations

from cv_app import cli


def test_main_runs_on_loopback_without_browser(monkeypatch, tmp_path):
    monkeypatch.setenv("CV_APP_DATA_DIR", str(tmp_path / "data"))
    calls = {}

    def fake_run(app, host, port, **kwargs):
        calls.update(host=host, port=port)

    opened = []
    monkeypatch.setattr(cli.uvicorn, "run", fake_run)
    monkeypatch.setattr(cli.webbrowser, "open", opened.append)

    cli.main(["--no-browser", "--port", "8899"])

    assert calls == {"host": "127.0.0.1", "port": 8899}
    assert opened == []


def test_ctrl_c_shuts_down_quickly(monkeypatch, tmp_path):
    """uvicorn po zamknięciu ponawia Ctrl+C; main kończy się bez wyjątku i z limitem."""
    monkeypatch.setenv("CV_APP_DATA_DIR", str(tmp_path / "data"))
    seen = {}

    def fake_run(app, host, port, **kwargs):
        seen.update(kwargs)
        raise KeyboardInterrupt

    monkeypatch.setattr(cli.uvicorn, "run", fake_run)
    cli.main(["--no-browser"])
    assert seen["timeout_graceful_shutdown"] == cli.GRACEFUL_SHUTDOWN_SECONDS


def test_browser_opener_does_not_block_exit(monkeypatch):
    """Zawieszone webbrowser.open (np. BROWSER=komenda) nie może trzymać procesu."""
    import threading

    release = threading.Event()
    monkeypatch.setattr(cli.webbrowser, "open", lambda url: release.wait(5))
    thread = cli.open_browser_later("http://127.0.0.1:1/", delay=0)
    try:
        assert thread.daemon
    finally:
        release.set()
        thread.join(5)


def test_lingering_threads_force_exit(monkeypatch):
    import threading

    exits = []
    monkeypatch.setattr(cli.os, "_exit", exits.append)
    cli.exit_if_threads_linger()
    assert exits == []

    release = threading.Event()
    worker = threading.Thread(target=release.wait, args=(5,), name="stuck")
    worker.start()
    try:
        cli.exit_if_threads_linger()
    finally:
        release.set()
        worker.join(5)
    assert exits == [0]


def test_reload_runs_factory_with_watch(monkeypatch, tmp_path):
    monkeypatch.setenv("CV_APP_DATA_DIR", str(tmp_path / "data"))
    seen = {}

    def fake_run(app, host, port, **kwargs):
        seen.update(app=app, port=port, **kwargs)

    monkeypatch.setenv("CV_APP_PORT", "8765")  # monkeypatch przywróci zmienną po teście
    monkeypatch.setattr(cli.uvicorn, "run", fake_run)
    cli.main(["--no-browser", "--reload", "--port", "8898"])
    assert seen["app"] == "cv_app.app:create_panel_app"
    assert seen["factory"] is True and seen["reload"] is True
    assert seen["port"] == 8898
    assert cli.os.environ["CV_APP_PORT"] == "8898"  # proces potomny zna port


def test_busy_port_gives_clear_message(monkeypatch, tmp_path, capsys):
    import socket

    import pytest

    monkeypatch.setenv("CV_APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(cli.uvicorn, "run", lambda *a, **k: pytest.fail("nie startuj"))
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        assert not cli.port_is_free("127.0.0.1", port)
        with pytest.raises(SystemExit) as exc:
            cli.main(["--no-browser", "--port", str(port)])
    assert exc.value.code == 1
    assert f"Port {port} jest zajęty" in capsys.readouterr().out


def test_exit_watchdog_ends_stuck_process(monkeypatch):
    from cv_app import app as app_module

    exits = []
    monkeypatch.setattr(app_module.os, "_exit", exits.append)
    app_module.exit_watchdog(0).join(5)
    assert exits == [0]


class _FakeTerminal:
    def __init__(self, lines: list[str], tty: bool = True) -> None:
        self.lines = lines
        self.tty = tty

    def isatty(self) -> bool:
        return self.tty

    def __iter__(self):
        return iter(self.lines)


def test_q_and_enter_stops_panel(capsys):
    stops = []
    thread = cli.listen_for_quit(
        _FakeTerminal(["hej\n", "q\n", "nie czytane\n"]), lambda: stops.append(True)
    )
    thread.join(5)
    assert stops == [True]
    assert "wpisz q i Enter" in capsys.readouterr().out  # podpowiedź po nieznanym poleceniu


def test_ctrl_d_stops_panel():
    stops = []
    cli.listen_for_quit(_FakeTerminal([]), lambda: stops.append(True)).join(5)
    assert stops == [True]


def test_no_terminal_no_listener():
    """Bez terminala (np. wejście z /dev/null) koniec wejścia nie może zamykać panelu."""
    stops = []
    assert cli.listen_for_quit(_FakeTerminal([], tty=False), lambda: stops.append(True)) is None
    assert stops == []
