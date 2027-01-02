"""Owner-checked card images. No original, SVG or renderer output sent to the client."""
from base64 import b64encode, b64decode
from io import BytesIO
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from time import time
from typing import Annotated
from zipfile import ZipFile

from fastapi import Response, HTTPException
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field

from .backend import pdf_guard
from .backend.extraction import validate_xml
from .backend.objects import open_verified
from .onedit import weekly
from .onedit.template_fill import checked_entries

class Batch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    ids: list[Annotated[str, Field(pattern=r"^[A-Za-z0-9_:.-]{1,128}$")]] = Field(min_length=1, max_length=16)


class SavedPreview(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(pattern=r"^[A-Za-z0-9_:.-]{1,128}$")
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    image: str = Field(max_length=349528)


def webp(im):
    crop = im.crop((0, 0, 480, min(im.height, 240))).convert("RGBA")
    page = Image.new("RGB", crop.size, "white")
    page.paste(crop, mask=crop.getchannel("A"))
    buf = BytesIO()
    page.save(buf, "WEBP", quality=82, method=3)
    return buf.getvalue() if buf.tell() <= 65536 else None


def render(store, assets, key, kind):
    path = store.file_dir / key
    if path.stat().st_size > 24 * 1024**2:
        return None
    with open_verified(path, key) as stream:
        data = stream.read()
    if kind in {"png", "jpg", "jpeg", "webp"}:
        with TemporaryFile() as output:
            subprocess.run(
                ["/usr/bin/nice", "-n", "10", "/usr/bin/prlimit", "--as=536870912", "--cpu=5",
                 "--fsize=65536", "--core=0", "--", sys.executable, "-I",
                 str(Path(__file__).with_name("card_image.py")), pdf_guard.__file__],
                cwd="/", check=True, timeout=8, input=data,
                env={"MALLOC_ARENA_MAX": "2", "LANG": "C.UTF-8", "HOME": "/nonexistent"},
                stdout=output, stderr=subprocess.DEVNULL,
            )
            output.seek(0)
            return output.read(65536) or None
    with TemporaryDirectory(prefix="galpi-card-") as folder:
        root = Path(folder)
        svg = None
        if kind == "hwpx":
            with ZipFile(BytesIO(data)) as archive:
                list(checked_entries(archive))
            (root / "input.hwpx").write_bytes(data)
            weekly._engine(assets, root)
            (root / "card.mjs").write_bytes(Path(__file__).with_suffix(".mjs").read_bytes())
            weekly._worker(root, "card.mjs")
            # Apply the same XML budget as templates before invoking librsvg.
            with (root / "page.svg").open("rb") as stream:
                svg = stream.read(12 * 1024**2 + 1)
            if len(svg) > 12 * 1024**2:
                return None
            validate_xml(svg)
            # No base URI. librsvg cannot resolve filesystem or network references.
            command = ["/usr/bin/python3", "-I", "-c", """
import gi, sys
gi.require_version("Rsvg", "2.0")
from gi.repository import Rsvg
doc = Rsvg.Handle.new_from_data(sys.stdin.buffer.read())
ok,w,h = doc.get_intrinsic_size_in_pixels()
if not ok or not (0 < w <= 4096 and 0 < h <= 4*w): raise ValueError()
doc.set_size_callback(lambda *args:(480, max(1,round(h*480/w))))
ok, png = doc.get_pixbuf().save_to_bufferv('png', [], [])
if not ok: raise ValueError()
sys.stdout.buffer.write(png)
"""]
        else:
            command = ["/usr/bin/pdftoppm", "-singlefile", "-scale-to-x", "480", "-scale-to-y", "-1",
                       "-W", "480", "-H", "240", "-png", "-"]
        # An inherited regular file keeps RLIMIT_FSIZE effective without granting path access.
        with TemporaryFile(dir=root) as output:
            subprocess.run(
                ["/usr/bin/nice", "-n", "10", sys.executable, "-I", "-S", pdf_guard.__file__,
                 "/usr/bin/prlimit", "--as=536870912", "--cpu=5", "--fsize=8388608", "--core=0", "--", *command],
                cwd="/", check=True, timeout=8, input=svg if svg is not None else data,
                env={"MALLOC_ARENA_MAX": "2", "LANG": "C.UTF-8", "HOME": "/nonexistent"},
                stdout=output, stderr=subprocess.DEVNULL,
            )
            output.seek(0)
            with Image.open(output, formats=["PNG"]) as im:
                if im.width != 480 or im.height > 1920:
                    return None
                return webp(im)


def install(app, routes, authenticated):
    store = app.state.store

    @routes.post("/account/library/previews")
    def previews(batch: Batch, response: Response, owner: Annotated[str,authenticated]):
        response.headers["Cache-Control"] = "private, no-store"
        # This route is read-only even on a miss. Recheck current ownership on every read.
        with store.file_db() as db:
            rows = db.execute("""SELECT s.id,p.image FROM sources s
                JOIN galpi_card_previews p ON p.source=s.id AND p.owner=s.owner AND p.digest=s.hash
                WHERE s.owner=? AND p.image IS NOT NULL AND s.id IN ("""+
                ",".join("?" for _ in batch.ids)+")", (owner,*batch.ids)).fetchall()
        return dict(images={sid:b64encode(image).decode("ascii") for sid,image in rows}, pending=[])

    @routes.post("/account/library/saved-preview", status_code=204)
    def save_card(data: SavedPreview, owner: Annotated[str,authenticated]):
        # Browser images are private to the saving owner and this exact immutable edition.
        with app.state.store.file_db() as db:
            row = db.execute("SELECT name FROM sources WHERE owner=? AND id=? AND hash=?",
                             (owner, data.id, data.sha256)).fetchone()
        if not row or not row[0].lower().endswith(".hwpx"):
            raise HTTPException(404, "file_unavailable")
        try:
            raw = b64decode(data.image, validate=True)
            if len(raw) > 262144 or raw[:16] != b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR":
                raise ValueError
            if int.from_bytes(raw[16:20],"big") != 480 or not 0 < int.from_bytes(raw[20:24],"big") <= 240:
                raise ValueError
            with Image.open(BytesIO(raw), formats=["PNG"]) as im:
                value = webp(im)
        except (ValueError, OSError, SyntaxError):
            raise HTTPException(422, "preview_image") from None
        if not value:
            raise HTTPException(422, "preview_image")
        # Lock only for publication. Browser saves supersede any in-flight night render.
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            saved = db.execute("""INSERT INTO galpi_card_previews(source,owner,digest,image,updated,origin)
                SELECT id,owner,hash,?,?,'browser' FROM sources
                WHERE id=? AND owner=? AND hash=? AND lower(name) LIKE '%.hwpx'
                ON CONFLICT(source) DO UPDATE SET image=excluded.image, owner=excluded.owner,
                digest=excluded.digest,updated=excluded.updated,origin='browser',lease=NULL,retry_at=0,attempts=0
                RETURNING source""",(value,int(time()),data.id,owner,data.sha256)).fetchone()
            if not saved:
                raise HTTPException(404, "file_unavailable")
        return Response(status_code=204)
