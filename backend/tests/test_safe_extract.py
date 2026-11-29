import io
import tarfile

from app.pipeline import safe_extract


def _add(tf, name, data=b"x", kind=tarfile.REGTYPE, linkname=""):
    ti = tarfile.TarInfo(name)
    ti.type = kind
    ti.linkname = linkname
    ti.size = len(data) if kind == tarfile.REGTYPE else 0
    tf.addfile(ti, io.BytesIO(data) if kind == tarfile.REGTYPE else None)


def test_safe_extract_rejects_traversal_links_and_junk(tmp_path):
    arc = tmp_path / "evil.tar"
    with tarfile.open(arc, "w") as tf:
        _add(tf, "Task/ok.txt", b"hello")
        _add(tf, "../escape.txt")
        _add(tf, "/abs/escape.txt")
        _add(tf, "Task/../../escape2.txt")
        _add(tf, "Task/link", kind=tarfile.SYMTYPE, linkname="/etc/passwd")
        _add(tf, "Task/._ok.txt")
        _add(tf, "Task/.DS_Store")
    dest = tmp_path / "out"
    report: dict = {}
    safe_extract(arc, dest, report)
    files = sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file() or p.is_symlink())
    assert files == ["Task/ok.txt"]
    assert not (tmp_path / "escape.txt").exists() and not (tmp_path / "escape2.txt").exists()
    reasons = " ".join(s["reason"] for s in report["extraction"]["skipped"])
    assert report["extraction"]["skipped_count"] == 6
    assert "越界" in reasons and "链接" in reasons and "AppleDouble" in reasons and ".DS_Store" in reasons
