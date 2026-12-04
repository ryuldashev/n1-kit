import subprocess

from n1 import migrate


class Fake:
    """Mocked wsl.exe: distro list is UTF-16 like the real thing; `alive` controls whether pkill works."""

    def __init__(self, tmp, stops=True):
        self.calls, self.stops, self.alive = [], stops, True

    def __call__(self, args):
        self.calls.append(args)
        script = args[-1]
        cp = lambda out="", rc=0: subprocess.CompletedProcess(args, rc, out.encode("utf-8"), b"")  # noqa: E731
        if args[:3] == ["wsl.exe", "-l", "-q"]:
            return subprocess.CompletedProcess(args, 0, "Ubuntu\r\ndocker-desktop\r\n".encode("utf-16"), b"")
        if "test -d ~/.n1" in script:
            return cp("yes\n")
        if "systemctl --user stop n1" in script:
            self.alive = not self.stops
            return cp()
        if script.startswith("pgrep"):
            return cp("alive\n" if self.alive else "stopped\n")
        return cp()


def make_src(tmp):
    src = tmp / "wsl" / ".n1"
    src.mkdir(parents=True)
    (src / "n1.session").write_text("SESSION")
    (src / "config.json").write_text("{}")
    return src


def test_distro_list_utf16():
    assert migrate.list_distros(Fake(None)) == ["Ubuntu"]


def test_refuses_when_daemon_still_running(tmp_path):
    src = make_src(tmp_path)
    dest = tmp_path / "win" / ".n1"
    msgs = []
    r = migrate.migrate(dest, Fake(tmp_path, stops=False), msgs.append, lambda s: None, lambda d: src)
    assert r == "refused" and not (dest / "n1.session").exists()
    assert any("отменён" in m for m in msgs)


def test_copies_when_stopped_and_backs_up(tmp_path):
    src = make_src(tmp_path)
    dest = tmp_path / "win" / ".n1"
    dest.mkdir(parents=True)
    (dest / "config.json").write_text("OLD")
    f = Fake(tmp_path, stops=True)
    r = migrate.migrate(dest, f, lambda m: None, lambda s: None, lambda d: src)
    assert r == "migrated"
    assert (dest / "n1.session").read_text() == "SESSION"
    assert any((b / "config.json").read_text() == "OLD" for b in dest.glob("backup-*"))
    stop_idx = next(i for i, c in enumerate(f.calls) if "systemctl --user stop n1" in c[-1])
    assert stop_idx < len(f.calls) - 1  # nothing copied before stop (copy happens after all wsl calls)
    assert "disable n1" in f.calls[stop_idx][-1]


def test_no_wsl_n1(tmp_path):
    def run(args):
        raise FileNotFoundError("wsl.exe")
    assert migrate.migrate(tmp_path / "x", run, lambda m: None) == "none"


def test_existing_native_session_not_overwritten(tmp_path):
    src = make_src(tmp_path)
    dest = tmp_path / "win"
    dest.mkdir()
    (dest / "n1.session").write_text("NATIVE")
    r = migrate.migrate(dest, Fake(tmp_path), lambda m: None, lambda s: None, lambda d: src)
    assert r == "skipped" and (dest / "n1.session").read_text() == "NATIVE"
