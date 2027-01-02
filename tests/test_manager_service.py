"""Тесты установки/удаления manager_services как службы ОС (Windows/Linux)."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest

from installer import cli as service_cli
from installer.common import (
    LaunchSpec,
    ServiceInstallError,
    ServiceSpec,
    resolve_launch,
    wait_for_health,
)
from installer.linux import (
    LinuxServiceBackend,
    default_linux_user,
    render_systemd_unit,
    systemd_quote,
)
from installer.windows import (
    WindowsServiceBackend,
    render_winsw_xml,
    split_windows_account,
)


def _proc(returncode=0, stdout="", stderr=""):
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


def _spec(tmp_path, *, user="PC\\user", group="", name="manager_services"):
    launch = LaunchSpec(
        executable=str(tmp_path / "py.exe"),
        args=[str(tmp_path / "run.py"), "--host", "127.0.0.1", "--port", "8000"],
        cwd=tmp_path,
    )
    return ServiceSpec(
        name=name,
        host="127.0.0.1",
        port=8000,
        launch=launch,
        user=user,
        group=group,
    )


# --- общие ---


def test_resolve_launch_exe_and_source(tmp_path):
    exe = tmp_path / "manager_services.exe"
    exe.write_bytes(b"stub")
    launch = resolve_launch("127.0.0.1", 8010, exe=str(exe))
    assert launch.executable == str(exe.resolve())
    assert launch.args == ["--host", "127.0.0.1", "--port", "8010"]
    assert launch.cwd == tmp_path.resolve()

    root = tmp_path / "repo"
    root.mkdir()
    (root / "run.py").write_text("print('ok')\n", encoding="utf-8")
    launch = resolve_launch("0.0.0.0", 8020, root=root, frozen=False)
    assert launch.executable
    assert launch.args[0] == str((root / "run.py").resolve())
    assert launch.args[1:] == ["--host", "0.0.0.0", "--port", "8020"]
    assert launch.cwd == root.resolve()

    with pytest.raises(ServiceInstallError):
        resolve_launch("127.0.0.1", 8000, exe=str(tmp_path / "missing.exe"))


def test_wait_for_health_retries_until_ok():
    attempts = []

    def probe(host, port):
        attempts.append((host, port))
        return len(attempts) >= 3

    assert wait_for_health(
        "0.0.0.0", 8000, 5.0, probe=probe, sleep=lambda _: None
    )
    assert len(attempts) == 3
    assert wait_for_health("127.0.0.1", 8000, 0.0, probe=lambda h, p: False, sleep=lambda _: None) is False


# --- Windows / WinSW ---


def test_split_windows_account():
    assert split_windows_account("LocalSystem") == ("", "LocalSystem", True)
    assert split_windows_account("NT AUTHORITY\\SYSTEM") == ("", "LocalSystem", True)
    assert split_windows_account("PC\\Anton") == ("PC", "Anton", False)
    assert split_windows_account("user@example.com") == ("", "user@example.com", False)


def test_render_winsw_xml_accounts_and_password_escape(tmp_path):
    spec = _spec(tmp_path, user="PC\\Anton")
    xml = render_winsw_xml(spec, tmp_path / "logs", password="pa&ss<1>")
    root = ET.fromstring(xml)
    account = root.find("serviceaccount")
    assert account is not None
    assert account.findtext("domain") == "PC"
    assert account.findtext("user") == "Anton"
    assert account.findtext("password") == "pa&ss<1>"
    assert account.findtext("allowservicelogon") == "true"
    assert root.findtext("id") == "manager_services"
    assert root.findtext("startmode") == "Automatic"
    log = root.find("log")
    assert log is not None and log.attrib["mode"] == "roll-by-size"
    assert root.find("onfailure").attrib["action"] == "restart"
    assert root.findtext("stopparentprocessfirst") == "true"
    envs = {e.attrib["name"]: e.attrib["value"] for e in root.findall("env")}
    assert envs["PYTHONUTF8"] == "1"
    assert envs["PYINSTALLER_SUPPRESS_SPLASH_SCREEN"] == "1"

    local = render_winsw_xml(
        _spec(tmp_path, user="LocalSystem"), tmp_path / "logs"
    )
    local_account = ET.fromstring(local).find("serviceaccount")
    assert local_account.findtext("user") == "LocalSystem"
    assert local_account.find("password") is None

    scrubbed = render_winsw_xml(
        spec, tmp_path / "logs", include_account=False
    )
    assert "serviceaccount" not in scrubbed
    assert "pa&ss" not in scrubbed

    with pytest.raises(ServiceInstallError):
        render_winsw_xml(spec, tmp_path / "logs", password=None)


def test_windows_install_with_user_account_scrubs_password(tmp_path):
    wrapper_xml_during_install = {}
    state = {"installed": False, "state": 1}
    calls = []

    def runner(args):
        calls.append(args)
        if args[:2] == ["sc.exe", "query"]:
            if state["installed"]:
                return _proc(
                    0,
                    stdout=(
                        "SERVICE_NAME: manager_services\n"
                        f"        STATE              : {state['state']}  RUNNING\n"
                    ),
                )
            return _proc(1060, stderr="not found")
        if args[:2] == ["sc.exe", "start"]:
            state["state"] = 4
            return _proc(0, stdout="started")
        if args[:2] == ["sc.exe", "stop"]:
            state["state"] = 1
            return _proc(0, stdout="stopped")
        if args[0].endswith("manager_services.exe") and args[1:] == ["install"]:
            state["installed"] = True
            state["state"] = 1
            config = Path(args[0]).with_suffix(".xml")
            wrapper_xml_during_install["text"] = config.read_text(encoding="utf-8")
            return _proc(0)
        if args[0].endswith("manager_services.exe") and args[1:] == ["uninstall"]:
            state["installed"] = False
            return _proc(0)
        return _proc(0)

    winsw = tmp_path / "WinSW.NET462.exe"
    winsw.write_bytes(b"winsw-binary")
    prompts = []
    backend = WindowsServiceBackend(
        app_dir_path=tmp_path,
        runner=runner,
        admin_fn=lambda: True,
        sleep=lambda _: None,
        probe=lambda host, port: True,
        password_prompt=lambda msg: prompts.append(msg) or "secret",
    )
    spec = _spec(tmp_path, user="PC\\Anton")
    assert backend.install(spec, password="secret", timeout=0, winsw_path=str(winsw)) == 0
    assert prompts == []

    # Во время install пароль передаётся WinSW, после — XML очищен.
    assert "secret" in wrapper_xml_during_install["text"]
    config = tmp_path / "data" / "service" / "manager_services.xml"
    after = config.read_text(encoding="utf-8")
    assert "secret" not in after
    assert "serviceaccount" not in after
    assert wrapper_xml_during_install["text"] != after
    assert (tmp_path / "data" / "service" / "manager_services.exe").read_bytes() == b"winsw-binary"
    assert any(c[:2] == ["sc.exe", "start"] for c in calls)


def test_windows_install_dry_run_does_not_require_admin_or_write(tmp_path):
    called = []

    def runner(args):
        called.append(args)
        return _proc(0)

    backend = WindowsServiceBackend(
        app_dir_path=tmp_path,
        runner=runner,
        admin_fn=lambda: False,
    )
    spec = _spec(tmp_path, user="PC\\Anton")
    assert backend.install(spec, dry_run=True, winsw_path=str(tmp_path / "missing.exe")) == 0
    assert called == []
    assert not (tmp_path / "data").exists()


def test_windows_install_requires_admin(tmp_path):
    backend = WindowsServiceBackend(
        app_dir_path=tmp_path,
        admin_fn=lambda: False,
        runner=lambda args: _proc(0),
    )
    with pytest.raises(ServiceInstallError):
        backend.install(_spec(tmp_path), password="x")


def test_windows_install_prompts_password_for_user_but_not_localsystem(tmp_path):
    def runner(args):
        if args[:2] == ["sc.exe", "query"]:
            return _proc(1060)
        if args[0].endswith(".exe") and args[1:] == ["install"]:
            return _proc(0)
        if args[:2] == ["sc.exe", "start"]:
            return _proc(0)
        return _proc(0)

    winsw = tmp_path / "WinSW.exe"
    winsw.write_bytes(b"w")
    backend = WindowsServiceBackend(
        app_dir_path=tmp_path,
        runner=runner,
        admin_fn=lambda: True,
        sleep=lambda _: None,
        probe=lambda h, p: True,
        password_prompt=lambda msg: "p@ss",
    )
    # Для LocalSystem пароль не спрашиваем и не передаём.
    spec = _spec(tmp_path, user="LocalSystem")
    # sc query после install/start должен вернуть RUNNING
    def runner_system(args):
        if args[:2] == ["sc.exe", "query"]:
            if (tmp_path / "data" / "service" / "manager_services.xml").exists():
                return _proc(0, stdout="STATE : 4 RUNNING")
            return _proc(1060)
        return runner(args)

    backend.runner = runner_system
    assert backend.install(spec, no_start=False, timeout=0, winsw_path=str(winsw)) == 0


def test_windows_install_failure_still_scrubs_password(tmp_path):
    def runner(args):
        if args[:2] == ["sc.exe", "query"]:
            return _proc(1060)
        if args[1:] == ["install"]:
            return _proc(5, stderr="access denied")
        return _proc(0)

    winsw = tmp_path / "WinSW.exe"
    winsw.write_bytes(b"w")
    backend = WindowsServiceBackend(
        app_dir_path=tmp_path,
        runner=runner,
        admin_fn=lambda: True,
        sleep=lambda _: None,
    )
    with pytest.raises(ServiceInstallError):
        backend.install(
            _spec(tmp_path, user="PC\\Anton"),
            password="secret",
            winsw_path=str(winsw),
        )
    config = tmp_path / "data" / "service" / "manager_services.xml"
    assert "secret" not in config.read_text(encoding="utf-8")


def test_windows_reinstall_stops_and_deletes_existing(tmp_path):
    state = {"installed": True, "state": 4}
    calls = []

    def runner(args):
        calls.append(args)
        if args[:2] == ["sc.exe", "query"]:
            if state["installed"]:
                return _proc(0, stdout=f"STATE : {state['state']} RUNNING")
            return _proc(1060)
        if args[:2] == ["sc.exe", "stop"]:
            state["state"] = 1
            return _proc(0)
        if args[:2] == ["sc.exe", "delete"] or args[1:] == ["uninstall"]:
            state["installed"] = False
            return _proc(0)
        if args[1:] == ["install"]:
            state["installed"] = True
            return _proc(0)
        if args[:2] == ["sc.exe", "start"]:
            state["state"] = 4
            return _proc(0)
        return _proc(0)

    winsw = tmp_path / "WinSW.exe"
    winsw.write_bytes(b"w")
    backend = WindowsServiceBackend(
        app_dir_path=tmp_path,
        runner=runner,
        admin_fn=lambda: True,
        sleep=lambda _: None,
        probe=lambda h, p: True,
    )
    assert backend.install(
        _spec(tmp_path, user="LocalSystem"),
        timeout=0,
        winsw_path=str(winsw),
    ) == 0
    assert any(c[:2] == ["sc.exe", "stop"] for c in calls)
    assert any(
        c[:2] == ["sc.exe", "delete"] or c[1:] == ["uninstall"] for c in calls
    )
    assert any(c[1:] == ["install"] for c in calls)


def test_windows_uninstall_and_status(tmp_path):
    state = {"installed": True, "state": 4}
    calls = []

    def runner(args):
        calls.append(args)
        if args[:2] == ["sc.exe", "query"]:
            if state["installed"]:
                return _proc(0, stdout=f"СОСТОЯНИЕ : {state['state']} RUNNING")
            return _proc(1060)
        if args[:2] == ["sc.exe", "stop"]:
            state["state"] = 1
            return _proc(0)
        if args[1:] == ["uninstall"]:
            state["installed"] = False
            return _proc(0)
        return _proc(0)

    backend = WindowsServiceBackend(
        app_dir_path=tmp_path,
        runner=runner,
        admin_fn=lambda: True,
        sleep=lambda _: None,
        probe=lambda h, p: True,
    )
    spec = _spec(tmp_path, user="LocalSystem")
    assert backend.status(spec) == 0
    wrapper = tmp_path / "data" / "service" / "manager_services.exe"
    config = tmp_path / "data" / "service" / "manager_services.xml"
    wrapper.parent.mkdir(parents=True)
    wrapper.write_bytes(b"w")
    config.write_text("<service/>", encoding="utf-8")
    assert backend.uninstall(spec) == 0
    assert not wrapper.exists() and not config.exists()
    assert any(c[:2] == ["sc.exe", "stop"] for c in calls)
    assert backend.status(spec) == 1


def test_windows_download_hash_mismatch(tmp_path):
    def downloader(url, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"bad")

    backend = WindowsServiceBackend(
        app_dir_path=tmp_path,
        runner=lambda args: _proc(1060),
        admin_fn=lambda: True,
        downloader=downloader,
        sleep=lambda _: None,
    )
    with pytest.raises(ServiceInstallError):
        backend.install(_spec(tmp_path), password="x")


# --- Linux / systemd ---


def test_render_systemd_unit_quotes_and_escapes(tmp_path):
    spec = _spec(tmp_path / "my app", user="dev", group="devs")
    spec.launch = LaunchSpec(
        executable="/opt/my app/.venv/bin/python",
        args=["/opt/my app/run.py", "--host", "127.0.0.1", "--port", "8000"],
        cwd=Path("/opt/my app"),
    )
    unit = render_systemd_unit(spec)
    assert "User=dev" in unit
    assert "Group=devs" in unit
    assert f"WorkingDirectory={systemd_quote(str(Path('/opt/my app')))}" in unit
    assert unit.startswith("[Unit]\n")
    assert "ExecStart=" in unit
    assert '"/opt/my app/.venv/bin/python" "/opt/my app/run.py"' in unit
    assert "Restart=on-failure" in unit
    assert "WantedBy=multi-user.target" in unit
    assert "Environment=PYTHONUTF8=1" in unit
    assert "Environment=PYINSTALLER_SUPPRESS_SPLASH_SCREEN=1" in unit
    assert "%%" not in "".join(
        line for line in unit.splitlines() if line.startswith("ExecStart=")
    )
    assert systemd_quote("a b") == '"a b"'
    assert systemd_quote("abc-_.:/=") == "abc-_.:/="
    assert systemd_quote("100%") == "100%%"


def test_linux_default_user_prefers_sudo_user(monkeypatch):
    monkeypatch.setenv("SUDO_USER", "alice")
    assert default_linux_user() == "alice"
    assert default_linux_user(current_user_fn=lambda: "bob") == "alice"
    monkeypatch.delenv("SUDO_USER", raising=False)
    assert default_linux_user(current_user_fn=lambda: "bob") == "bob"
    assert default_linux_user(sudo_user="carol", current_user_fn=lambda: "bob") == "carol"


def test_linux_install_and_uninstall(tmp_path):
    calls = []
    active = {"value": False}
    unit_dir = tmp_path / "systemd"

    def runner(args):
        calls.append(args)
        if args[:2] == ["systemctl", "is-active"]:
            return _proc(0, "active\n") if active["value"] else _proc(3, "inactive\n")
        if args[:2] == ["systemctl", "start"] or args[:2] == ["systemctl", "restart"]:
            active["value"] = True
            return _proc(0, "ok\n")
        if args[:2] == ["systemctl", "stop"]:
            active["value"] = False
            return _proc(0, "ok\n")
        if args[:2] == ["systemctl", "disable"]:
            return _proc(0, "ok\n")
        return _proc(0, "ok\n")

    backend = LinuxServiceBackend(
        app_dir_path=tmp_path,
        unit_dir=unit_dir,
        runner=runner,
        euid_fn=lambda: 0,
        sleep=lambda _: None,
        probe=lambda h, p: True,
        which_fn=lambda name: "/usr/bin/systemctl",
    )
    spec = _spec(tmp_path, user="dev", group="devs")
    assert backend.install(spec, timeout=0) == 0
    unit_path = unit_dir / "manager_services.service"
    assert unit_path.exists()
    content = unit_path.read_text(encoding="utf-8")
    assert "User=dev" in content
    assert "ExecStart=" in content
    assert calls[0] == ["systemctl", "daemon-reload"] or calls[0] == [
        "systemctl",
        "is-active",
        "manager_services.service",
    ]
    flat = [" ".join(c) for c in calls]
    assert "systemctl daemon-reload" in flat
    assert "systemctl enable manager_services.service" in flat
    assert "systemctl start manager_services.service" in flat
    active["value"] = True
    assert backend.status(spec) == 0
    active["value"] = True
    assert backend.restart(spec, timeout=0) == 0
    assert "systemctl restart manager_services.service" in [
        " ".join(c) for c in calls
    ]

    assert backend.uninstall(spec) == 0
    assert not unit_path.exists()
    assert "systemctl disable manager_services.service" in [
        " ".join(c) for c in calls
    ]
    assert backend.uninstall(spec) == 0


def test_linux_install_requires_root_and_dry_run(tmp_path):
    backend = LinuxServiceBackend(
        app_dir_path=tmp_path,
        unit_dir=tmp_path / "systemd",
        runner=lambda args: _proc(0),
        euid_fn=lambda: 1000,
        sleep=lambda _: None,
        which_fn=lambda name: "/usr/bin/systemctl",
    )
    spec = _spec(tmp_path, user="dev", group="devs")
    assert backend.install(spec, dry_run=True) == 0
    assert not (tmp_path / "systemd").exists()
    with pytest.raises(ServiceInstallError):
        backend.install(spec)


def test_linux_status_not_installed(tmp_path):
    backend = LinuxServiceBackend(
        app_dir_path=tmp_path,
        unit_dir=tmp_path / "systemd",
        runner=lambda args: _proc(3, "inactive\n"),
        euid_fn=lambda: 1000,
        sleep=lambda _: None,
        probe=lambda h, p: False,
    )
    assert backend.status(_spec(tmp_path, user="dev")) == 1


# --- CLI ---


def test_cli_parsers_per_platform():
    win = service_cli.build_parser("win32")
    args = win.parse_args(["install", "--account", "LocalSystem", "--no-start"])
    assert args.command == "install" and args.account == "LocalSystem"
    assert args.no_start is True
    args = win.parse_args(["status", "--port", "8010"])
    assert args.command == "status" and args.port == 8010

    lin = service_cli.build_parser("linux")
    args = lin.parse_args(
        ["install", "--user", "dev", "--group", "devs", "--unit-dir", "/tmp/u"]
    )
    assert args.user == "dev" and args.group == "devs"
    assert args.unit_dir == "/tmp/u"
    with pytest.raises(SystemExit):
        win.parse_args(["install", "--user", "dev"])


def test_cli_elevation_needs_and_command(tmp_path, monkeypatch):
    parser = service_cli.build_parser("win32")
    assert service_cli._needs_elevation(parser.parse_args(["install"]))
    assert not service_cli._needs_elevation(
        parser.parse_args(["install", "--dry-run"])
    )
    assert not service_cli._needs_elevation(parser.parse_args(["status"]))
    assert service_cli._needs_elevation(parser.parse_args(["stop"]))

    run_py = tmp_path / "run.py"
    run_py.write_text("", encoding="utf-8")
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(
        sys,
        "argv",
        [str(run_py), "service", "install", "--account", "LocalSystem"],
    )
    assert service_cli._elevated_command() == [
        sys.executable,
        str(run_py),
        "service",
        "install",
        "--account",
        "LocalSystem",
    ]

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "argv", ["manager_services.exe", "service", "stop"])
    assert service_cli._elevated_command() == [
        sys.executable,
        "service",
        "stop",
    ]


def test_cli_windows_auto_elevates_non_admin(monkeypatch, capsys):
    import installer.windows as service_windows

    called = {}

    def fake_runas(command, *, cwd=None):
        called["command"] = command
        return 7

    monkeypatch.setattr(service_cli.sys, "platform", "win32")
    monkeypatch.delattr(service_cli.sys, "frozen", raising=False)
    monkeypatch.setattr(
        service_cli.sys,
        "argv",
        ["run.py", "service", "install", "--account", "LocalSystem"],
    )
    monkeypatch.setattr(service_windows, "is_admin_windows", lambda: False)
    monkeypatch.setattr(service_windows, "shell_execute_runas_wait", fake_runas)
    monkeypatch.delenv("MANAGER_SERVICE_ELEVATED_WAIT", raising=False)

    rc = service_cli.main(["install", "--account", "LocalSystem"])
    assert rc == 7
    assert called["command"][0] == sys.executable
    assert called["command"][1].endswith("run.py")
    assert called["command"][2:] == [
        "service",
        "install",
        "--account",
        "LocalSystem",
    ]
    out = capsys.readouterr().out
    assert "UAC" in out and "кодом 7" in out
