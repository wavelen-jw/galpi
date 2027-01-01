import subprocess
import sys

import pytest

from galpi.backend import extraction, pdf_guard
from galpi.onedit.template_xml import parse_xml


def test_template_xml_keeps_prefixes_and_comments():
    doc = parse_xml('<a:p xmlns:a="urn:test"><!--memo--><a:t>문서</a:t></a:p>'.encode())
    assert doc.prefix == "a" and doc[0].text == "memo" and doc[1].text == "문서"


def test_template_xml_rejects_declarations_before_editing(monkeypatch):
    from galpi.onedit import template_xml

    def unexpected(*args):
        pytest.fail("unvalidated template reached the editor parser")

    monkeypatch.setattr(template_xml.etree, "fromstring", unexpected)
    for raw in (b'<!DOCTYPE p><p/>', b'<p>', b'<p>' * 82 + b'</p>' * 82):
        with pytest.raises(ValueError):
            parse_xml(raw)
    monkeypatch.setattr(extraction, "MAX_XML_ATTRIBUTES", 1)
    with pytest.raises(ValueError):
        parse_xml(b'<p a="1" b="2"/>')
    monkeypatch.setattr(extraction, "MAX_XML", 3)
    with pytest.raises(ValueError):
        parse_xml(b'<p/>')


def test_poppler_child_cannot_create_sockets():
    # No connection attempt. Never load the filter in the pytest process.
    test = """
import errno, runpy, socket, sys
runpy.run_path(sys.argv[1])['restrict_network']()
try:
    socket.socket()
except PermissionError as exc:
    sys.exit(0 if exc.errno == errno.EPERM else 1)
sys.exit(1)
"""
    subprocess.run([sys.executable, "-I", "-S", "-c", test, pdf_guard.__file__],
                   timeout=10, check=True)


@pytest.mark.parametrize("kind", ["pdf", "hwpx"])
def test_card_converters_use_socket_guard(tmp_path, monkeypatch, kind):
    from hashlib import sha256
    from pathlib import Path
    from types import SimpleNamespace
    from galpi import card_preview

    sample = Path(card_preview.weekly.__file__).with_name("blank-1.8.0.hwpx").read_bytes()
    key = sha256(sample).hexdigest()
    (tmp_path / key).write_bytes(sample)
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"/>'
    monkeypatch.setattr(card_preview.weekly, "_engine", lambda *_: None)
    monkeypatch.setattr(card_preview.weekly, "_worker", lambda folder, _: (folder / "page.svg").write_bytes(svg))

    def guarded(command, **kwargs):
        index = command.index(pdf_guard.__file__)
        assert command[index-3:index] == [sys.executable, "-I", "-S"]
        assert command[index+1] == "/usr/bin/prlimit"
        assert kwargs["input"] == (svg if kind == "hwpx" else None)
        raise subprocess.CalledProcessError(1, "guard")

    monkeypatch.setattr(subprocess, "run", guarded)
    store = SimpleNamespace(file_dir=tmp_path)
    with pytest.raises(subprocess.CalledProcessError):
        card_preview.render(store, {}, key, kind)
    if kind == "hwpx":
        svg = b'<!DOCTYPE svg><svg/>'
        with pytest.raises(ValueError, match="invalid_document_xml"):
            card_preview.render(store, {}, key, kind)
