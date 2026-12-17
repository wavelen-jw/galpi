"""Offsets are measured in the transmitted, already rendered Unicode body."""
import io
import json
import struct
import zipfile
import olefile
import pytest

from galpi.backend.extraction import extract
from galpi.backend.materials import ingest, attachment, parsed_blocks
from galpi.backend.runtime import Evidence
from galpi.backend.store import Store
from tests.backend.test_hangul_attachments import (sample_hwp, hwp_record, hwp_paragraph,
                                      hwp_table, hwp_cell)


def xml_runs(runs):
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as z:
        z.writestr("Contents/header.xml", '<header><charPr id="0"><underline type="NONE"/></charPr>'
                   '<charPr id="1"><underline type="BOTTOM"/></charPr>'
                   '<charPr id="2"><bold/><underline type="BOTTOM"/></charPr>'
                   '<charPr id="3"><bold/></charPr><charPr id="4"><underline type="TOP"/></charPr></header>')
        z.writestr("Contents/section0.xml", '<section><p>' + ''.join(
            f'<run charPrIDRef="{style}"><t>{text}</t></run>'
            for style, text in runs) + '</p></section>')
    return package.getvalue()


def binary_runs(runs, nested=False):
    raw = io.BytesIO(sample_hwp('sample-5017.hwp'))
    styles = b''.join(hwp_record(21, 0, bytes(46)+struct.pack('<I', word)+bytes(18))
                      for word in (0, 4, 6, 2, 12))
    shape, text = b'', ''
    for style, t in runs:
        shape += struct.pack("<II", len(text.encode("utf-16-le"))//2, style)
        text += t.replace("<tab/>", "\t" + "\0"*6 + "\t").replace("<lineBreak/>", "\n")
    depth = 4 if nested else 0
    section = (hwp_table(1, 2, 2) + hwp_cell(2, 0, 0, 2, 2)
               + hwp_paragraph(2, "상위") + hwp_table(3, 1, 1)
               + hwp_cell(4, 0, 0)) if nested else b''
    section += hwp_paragraph(depth, text) + hwp_record(68, depth + 1, shape)
    with olefile.OleFileIO(raw, write_mode=True) as ole:
        header = ole.openstream("FileHeader").read()
        flags = struct.unpack_from("<I", header, 36)[0] & ~1
        ole.write_stream("FileHeader", header[:36]+struct.pack("<I", flags)+header[40:])
        for name, content in (("DocInfo", styles), ("BodyText/Section0", section)):
            n = ole.get_size(name) - len(content)
            ole.write_stream(name, content+hwp_record(0, 0, bytes(n - (4 if n <= 4098 else 8))))
    return raw.getvalue()


def segments(b):
    body = b.get('gfm', b.get('text', b.get('body')))
    assert all(0 <= m['start'] < m['end'] <= len(body) and m['kind']=='underline'
               for m in b.get('marks', []))
    return [body[m['start']:m['end']] for m in b.get('marks', [])]


@pytest.mark.parametrize('runs,expected', [
    ([(0,'  ① ② '),(1,'③'),(4,' ④ ⑤  ')], ['③']),
    ([(0,'앞😀<tab/>'),(1,'빈칸'),(0,'<lineBreak/>'),(1,'뒤  ')], ['빈칸','뒤']),
    ([(1,'   '),(0,'제목  '),(1,'  ')], []),
    ([(3,'가'),(2,'나*다\\'),(3,'라'),(0,' 마')], ['나','*다','\\']),
    ([(2,'  😀가<lineBreak/>나 '),(1,'다  ')], ['😀가','나',' 다']),
    ([(4,'위'),(0,'와'),(1,'아'),(1,'래')], ['아래']),
])
def test_hangul_marks_preserve_rendered_text_and_utf16_offsets(runs, expected):
    base = [(3 if s in (2,3) else 0, t) for s,t in runs]
    old, = extract('old.hwpx', xml_runs(base))['blocks']
    xml, = extract('form.hwpx', xml_runs(runs))['blocks']
    binary, = extract('form.hwp', binary_runs(runs))['blocks']
    for b in [xml, binary]:
        assert segments(b) == expected
        assert b['text']==old['text'] and b.get('gfm')==old.get('gfm')
        assert b.get('marks')==xml.get('marks')
        assert ('marks' in b)==bool(expected)


def test_underlined_nested_cell():
    _, blocks = parsed_blocks('nested.hwp',binary_runs([(1,'추가'),(0,' 항목')], nested=True))
    assert blocks[0]['cell']['rowSpan'] == '2'
    assert blocks[1]['cell']['parentCell']['table']==blocks[0]['cell']['table']
    assert segments(blocks[1])==['추가'] and 'marks' not in blocks[0]


def test_store_preview_split_read_and_revoke(tmp_path, monkeypatch):
    monkeypatch.setenv('CHATNEXT_EMBEDDING', 'lexical')
    st = Store(tmp_path/'st')
    with st.db() as db:
        db.execute("insert into users(id,org,token)values('u','org','test')")
    raw = xml_runs([(0,'표식 '+'가'*1595),(1,'보존구간'),(0,'나'*8396),(1,'일이삼사')])
    sid = ingest(st,'u','note.hwpx',raw)
    with st.db() as db:
        db.execute('update sources set approved=1')
        info,_ = attachment(st, db, 'u',sid)
    a,b = info['passages']
    assert segments(a)==['보존구간','일이'] and segments(b)==['삼사']
    ev = Evidence(st,'u',0,False,False,'test')
    hits = ev.tool('search',dict(source=sid,collection='documents',query='표식'),dense=False)
    x, = hits['passages'] if isinstance(hits,dict) else hits
    assert x['preview'] and segments(x)==['보존']
    result = ev.tool('read',dict(source=sid,start=1,count=2))
    assert [r['marks'] for r in result]==[a['marks'],b['marks']]
    assert x['ref']==result[0]['ref'] and not json.loads(result[0]['structure'])
    with st.db() as db:
        db.execute("update sources set approved=0")
    with pytest.raises((ValueError,PermissionError)):
        ev.tool('read',dict(source=sid,start=1,count=2))


def test_fragmented_formatting_never_loses_text_or_addresses(monkeypatch):
    # Bold escapes force separate code-point ranges for adjacent literal stars.
    data = xml_runs([(2, '*'*4700), (0, ' 끝')])
    result, (block,) = parsed_blocks('dense.hwpx', data)
    assert result['status'] == 'partial' and 'underline_metadata_incomplete' in result['warnings']
    assert 'marks' not in block
    assert block['gfm'] == '**' + '\\*'*4700 + '** 끝'
    monkeypatch.setattr('galpi.backend.extraction.MAX_BLOCKS', 3)
    data = xml_runs([(2, '*****'), (0, ' 끝')])
    result = extract('dense.hwpx', data)
    assert 'underline_metadata_incomplete' in result['warnings']
    assert 'marks' not in result['blocks'][0]
    assert result['blocks'][0]['text'] == '***** 끝'


def test_dense_search_preserves_hits_and_full_read(tmp_path, monkeypatch):
    from galpi.backend.runtime import limits

    monkeypatch.setenv('CHATNEXT_EMBEDDING', 'lexical')
    st = Store(tmp_path / 'st')
    with st.db() as db:
        db.execute("insert into users(id,org,token)values('u','org','test')")
    data = xml_runs([(0, '표식 '), (2, '*' * 750)])
    ids = [ingest(st, 'u', f'note{i}.hwpx', data) for i in range(16)]
    with st.db() as db:
        db.execute('update sources set approved=1')
    ev = Evidence(st, 'u', 0, False, False, 'test')
    hits = ev.tool('search', dict(source=None, collection='documents', query='표식'), dense=False)
    assert limits(hits) <= 125_000
    passages = hits['passages'] if isinstance(hits, dict) else hits
    assert {p['source'] for p in passages} == set(ids)
    assert all('marks' not in p and 'omitted' in p['preview'] for p in passages)
    hit = passages[0]
    target, = ev.tool('read', dict(source=hit['source'], start=1, count=1))
    assert target['ref'] == hit['ref'] and target['body'] == hit['body']
    assert segments(target) == ['*'] * 750
