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
