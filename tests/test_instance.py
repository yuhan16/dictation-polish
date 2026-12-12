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
