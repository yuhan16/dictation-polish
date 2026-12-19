import pytest

from dictation_polish import instance


def test_single_instance_and_commands():
    received = []

    def handler(cmd):
        received.append(cmd)
        return "pong" if cmd == "ping" else "ok"

    assert instance.send_command("ping") is None
    server = instance.InstanceServer(handler)
    server.start()
    try:
        assert instance.is_running()
        assert instance.send_command("show") == "ok"
        assert instance.send_command("bogus") == "unknown command 'bogus'"
        with pytest.raises(instance.AlreadyRunning):
            instance.InstanceServer(handler).start()
    finally:
        server.close()
    assert received == ["ping", "show"]
    assert not instance.is_running()
    # A new instance can start after the old one closed.
    again = instance.InstanceServer(handler)
    again.start()
    again.close()


def test_wrong_key_means_not_running():
    """Another copy's key file: treat it as not ours instead of crashing."""
    server = instance.InstanceServer(lambda cmd: "pong")
    server.start()
    try:
        instance._key_path().write_bytes(b"x" * 32)
        assert instance.send_command("ping") is None
    finally:
        server.close()


def test_windows_pipe_name_depends_on_the_config_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(instance.sys, "platform", "win32")
    names = set()
    for home in (tmp_path / "a", tmp_path / "b"):
        monkeypatch.setenv("DICTATION_POLISH_HOME", str(home))
        names.add(instance._address()[0])
    monkeypatch.delenv("DICTATION_POLISH_HOME")
    names.add(instance._address()[0])
    assert len(names) == 3


def test_started_copy_ignores_files_in_the_current_folder(tmp_path, monkeypatch):
    from dictation_polish import launch

    (tmp_path / "argparse.py").write_text("open('imported', 'w')", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert launch.spawn("config").wait(30) == 0
    assert not (tmp_path / "imported").exists()
