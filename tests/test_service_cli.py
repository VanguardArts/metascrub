import json
import os
import plistlib
import subprocess
import sys

import pytest
from helpers import jpeg_bytes, leaks

from metascrub import cli
from metascrub.core import origin, report, service
from metascrub.core.watch import FolderWatcher
from metascrub.engines import image

posix = pytest.mark.skipif(os.name != "posix", reason="POSIX only")


@pytest.fixture
def photo(tmp_path):
    p = tmp_path / "in" / "sub" / "a.jpg"
    p.parent.mkdir(parents=True)
    p.write_bytes(jpeg_bytes())
    return p


def no_temp_files(root):
    return not list(root.rglob(".metascrub-*"))


def test_dry_run_changes_nothing(photo, capsys):
    before = photo.read_bytes()
    assert cli.main(["clean", str(photo)]) == 0
    assert photo.read_bytes() == before and "DRY RUN" in capsys.readouterr().out


def test_clean_then_verify_exit_codes(photo, tmp_path):
    root = str(tmp_path / "in")
    assert cli.main(["verify", root]) == 1
    assert cli.main(["clean", root, "--apply"]) == 0
    assert not leaks(photo)
    assert cli.main(["verify", root]) == 0


def test_verify_never_passes_what_it_could_not_check(tmp_path):
    assert cli.main(["verify", str(tmp_path / "missing")]) == 2
    assert cli.main(["verify", str(tmp_path)]) == 2
    (tmp_path / "bad.pdf").write_bytes(b"not a pdf")
    assert cli.main(["verify", str(tmp_path)]) == 2


def test_one_bad_file_does_not_stop_the_batch(photo, tmp_path):
    for name in ("a.pdf", "a.docx", "a.mp3", "a.flac", "a.ogg", "a.m4a", "a.mp4", "a.wav", "a.rtf", "a.heic"):
        (photo.parent / name).write_bytes(b"garbage" * 50)
    assert cli.main(["clean", str(tmp_path / "in"), "--apply"]) == 2
    assert not leaks(photo)
    assert (photo.parent / "a.mp4").read_bytes() == b"garbage" * 50
    assert no_temp_files(tmp_path)


def test_output_dir_mirrors_tree(photo, tmp_path):
    out, before = tmp_path / "out", photo.read_bytes()
    args = ["clean", str(tmp_path / "in"), "--apply", "-o", str(out)]
    assert cli.main(args) == 0
    assert photo.read_bytes() == before and not leaks(out / "sub" / "a.jpg")
    assert cli.main(args) == 2                        # refuses to overwrite
    assert cli.main(args + ["--overwrite"]) == 0


def test_output_name_collisions(tmp_path):
    for d in ("x", "y"):
        (tmp_path / d).mkdir()
        (tmp_path / d / "a.jpg").write_bytes(jpeg_bytes())
    out = tmp_path / "out"
    cli.main(["clean", str(tmp_path / "x/a.jpg"), str(tmp_path / "y/a.jpg"), "--apply", "-o", str(out)])
    assert sorted(p.name for p in out.iterdir()) == ["a (2).jpg", "a.jpg"]


def test_backup(photo):
    before = photo.read_bytes()
    rep = service.sanitize(photo, backup=True)
    assert open(rep.backup, "rb").read() == before


@posix
def test_permissions_and_symlink(photo, tmp_path):
    photo.chmod(0o600)
    link = tmp_path / "link.jpg"
    link.symlink_to(photo)
    assert service.sanitize(link).sanitized
    assert link.is_symlink() and not leaks(photo)
    assert photo.stat().st_mode & 0o777 == 0o600


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux only")
def test_download_origin_xattr(photo):
    service.sanitize(photo)
    try:
        os.setxattr(photo, "user.xdg.origin.url", b"https://example.com/SECRET")
    except OSError:
        pytest.skip("filesystem has no user xattrs")
    assert service.verify(photo).findings
    assert service.sanitize(photo).sanitized
    assert service.verify(photo).findings == []


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")
def test_download_origin_macos(photo):
    service.sanitize(photo)
    raw = plistlib.dumps(["https://example.com/SECRET"], fmt=plistlib.FMT_BINARY)
    subprocess.run(["xattr", "-wx", "com.apple.metadata:kMDItemWhereFroms", raw.hex(), photo],
                   check=True)
    assert [f.value for f in service.verify(photo).findings] == ["https://example.com/SECRET"]
    assert service.sanitize(photo).sanitized
    assert service.verify(photo).findings == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_download_origin_windows(photo):
    service.sanitize(photo)
    stream = f"{photo}:Zone.Identifier"
    with open(stream, "w") as fh:
        fh.write("[ZoneTransfer]\nZoneId=3\nReferrerUrl=https://example.com/SECRET\n"
                 "HostUrl=https://example.com/SECRET.jpg\n")
    assert len(service.verify(photo).findings) == 2
    assert service.sanitize(photo).sanitized
    assert service.verify(photo).findings == []
    text = open(stream).read()                  # Windows still warns about the file
    assert "ZoneId=3" in text and "SECRET" not in text


def test_download_origin_parsing():
    raw = plistlib.dumps(["https://a.example/x", ""], fmt=plistlib.FMT_BINARY)
    assert origin._where_froms(raw) == [("file:WhereFroms", "https://a.example/x")]
    assert origin._where_froms(b"junk") == [("file:WhereFroms", "4 bytes")]
    assert origin._zone_urls("[ZoneTransfer]\r\nZoneId=3\r\n") == []
    assert origin._zone_urls("HostUrl=https://a.example/?x=1\r\n") == [
        ("file:HostUrl", "https://a.example/?x=1")]


def test_engine_that_misses_something_is_never_committed(photo, monkeypatch):
    before = photo.read_bytes()
    real = image.process
    monkeypatch.setattr(image, "process", lambda p, write=False, **kw: real(p, False))
    rep = service.sanitize(photo)
    assert "still present" in rep.error and not rep.sanitized
    assert photo.read_bytes() == before and no_temp_files(photo.parent)


def test_exclude_and_unsupported_are_visible(photo, tmp_path, capsys):
    (photo.parent / "x.mkv").write_bytes(b"x")
    assert cli.main(["clean", str(tmp_path / "in"), "--apply", "--exclude", "^sub/a"]) == 0
    assert leaks(photo)
    assert "NOT CHECKED: 1" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["scan", str(photo), "--exclude", "("])


def test_json_and_reports(photo, tmp_path, capsys):
    out = tmp_path / "r.html"
    assert cli.main(["scan", str(photo), "--json", "--report", str(out)]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["files"][0]["status"] == "has metadata"
    assert "SECRET Cam" in out.read_text()


def test_reports_neutralise_hostile_metadata():
    rep = service.FileReport(path="a", format="jpg", findings=[
        service.Finding("k", "=cmd|'/c calc'!A1", "strip"), service.Finding("k", "<script>x</script>", "strip")])
    assert "'=cmd" in report.to_csv([rep])
    assert "<script>" not in report.to_html([rep])


def test_compare_is_real_and_leaves_file_alone(photo):
    before = photo.read_bytes()
    result = service.compare_file(photo)
    assert result.before.unclean() and not result.after.unclean() and result.removed()
    assert photo.read_bytes() == before


def test_watcher_waits_for_stable_files(photo, tmp_path):
    w = FolderWatcher(tmp_path / "in")
    assert w.poll() == []
    new = photo.with_name("new.jpg")
    new.write_bytes(jpeg_bytes()[:500])
    assert w.poll() == []
    new.write_bytes(jpeg_bytes())                     # still growing
    assert w.poll() == []
    assert w.poll() == [new]
    service.sanitize(new)
    w.mark_seen(new)
    assert w.poll() == [] and w.poll() == []
