"""Local, bounded preview of a single authorized WORKS attachment."""
import base64
from pathlib import PurePath
from .backend.extraction import extract, ExtractionBusy
from fastapi import HTTPException

DOWNLOADS={"download","post_download","big_download"}


def analyze(result, options=None):
    filename=result["filename"]
    raw=base64.b64decode(result["data"],validate=True)
    ext=PurePath(filename).suffix.lower()
    if len(raw)>8*1024*1024 or ext not in {
            ".xlsx",
            ".txt",".csv",".tsv",".md",".json",".hwp",".hwpx",".docx",".pptx",".pdf"}:
        raise HTTPException(422,"unsupported_attachment")
    if ext in (".csv",".xlsx"):
        from .connector_table_analysis import analyze as analyze_table
        body=analyze_table(raw,ext[1:],options or {},lambda:None)
        return dict(filename=filename,partial=len(body)>16000,
                    excerpts=[dict(location="표 집계",text=body[:16000])])
    if options:
        raise HTTPException(422,"not_a_table")
    try:
        document=extract(filename,raw)
    except ExtractionBusy:
        raise HTTPException(503,"extract_busy") from None
    if not document["blocks"]:
        raise HTTPException(422,"unreadable_attachment")
    remaining=16000
    excerpts=[]
    for block in document["blocks"]:
        if not remaining or len(excerpts)>=160:
            break
        text=block["text"][:remaining]
        excerpts.append(dict(location=block["locator"],text=text))
        remaining-=len(text)
    partial=(document["status"]!="extracted" or len(excerpts)<len(document["blocks"])
             or len(excerpts[-1]["text"])<len(document["blocks"][len(excerpts)-1]["text"]))
    return dict(filename=filename,partial=partial,excerpts=excerpts)
