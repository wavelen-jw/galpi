import asyncio
from base64 import b64decode, b64encode
from datetime import datetime
from io import BytesIO

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from galpi import card_preview as cards, card_nightly as night
from galpi.backend.store import Store


def stamp(hour, minute=0):
    return int(datetime(2027,1,2,hour,minute,tzinfo=night.SEOUL).timestamp())


def setup(tmp_path):
    app = FastAPI()
    app.state.store = Store(tmp_path / "work")
    app.state.onedit = type("Kit", (), {"assets": {}})()
    cards.install(app,app,Depends(lambda:"@account-alice"))
    with app.state.store.db() as db:
        for sid,owner,kind in [('v1','@account-alice','hwpx'),('v2','@account-alice','hwpx'),
                               ('note','@account-alice','txt'),('bob','@account-bob','pdf'),
                               ('other','guest','hwpx')]:
            db.execute("insert into sources values(?,?,?,?,?,?,?,?,?)",
                       (sid,owner,"a."+kind,"a"*64,1,1,"ok","[]",stamp(0)-300))
    return app


def test_window():
    assert [night.window(stamp(h,m)) for h,m in
            [(0,0),(2,44),(2,45),(3,29),(3,30),(5,59),(6,0),(23,59)]] == [
                True,True,False,False,True,True,False,False]


def test_durable_previews(tmp_path,monkeypatch):
    app = setup(tmp_path)
    store = app.state.store
    client = TestClient(app)
    def images():
        return client.post("/account/library/previews",json={"ids":["v1","v2","bob"]}).json()["images"]
    monkeypatch.setattr(night,"now",lambda:stamp(11))
    assert not images() and not asyncio.run(night.run_batch(app,3))[0]
    with store.db() as db:
        assert db.execute("select count(*) from galpi_card_previews").fetchone()[0]==0
    monkeypatch.setattr(night,"now",lambda:stamp(1))
    jobs,_ = night.claim(store,3,night.START)
    assert sorted(j[0] for j in jobs)==["bob","v1","v2"]
    assert not night.claim(store,3,night.START)[0]
    buf = BytesIO()
    Image.new("RGB",(480,240),"blue").save(buf,"PNG")
    body = dict(id="v1",sha256="a"*64,image=b64encode(buf.getvalue()).decode())
    for change,code in [({"id":"bob"},404),({"id":"note"},404),({"sha256":"0"*64},404),
                        ({"image":"broken"},422),({},204)]:
        assert client.post("/account/library/saved-preview",json={**body,**change}).status_code==code
    monkeypatch.setattr(night,"render",lambda *args:b"night")
    assert sorted(night.generate(store,{},j) for j in jobs)==["night","night","superseded"]
    assert set(images())=={"v1","v2"}
    assert b64decode(images()["v1"])[8:12]==b"WEBP"
    assert b64decode(images()["v2"])==b"night"
    assert not night.claim(store,3,night.START)[0]
    with store.db() as db:
        db.execute("delete from sources where id='v1'")
        db.execute("update sources set owner='trash' where id='v2'")
        assert not db.execute("select 1 from galpi_card_previews where source='v1'").fetchone()
    assert not images()


def test_retry_and_expiry(tmp_path,monkeypatch):
    app = setup(tmp_path)
    store = app.state.store
    clock = stamp(1)
    monkeypatch.setattr(night,"now",lambda:clock)
    def fail(*args):
        raise ValueError
    monkeypatch.setattr(night,"render",fail)
    stale,_ = night.claim(store,1,night.START)
    assert not night.claim(store,1,night.START)[0]
    clock += 181
    assert asyncio.run(night.run_batch(app,3))[0]==["failed"]*3
    assert night.generate(store,{},stale[0])=="superseded"
    assert not night.claim(store,3,night.START)[0]
    for expected in (3,2,0):
        clock += 601
        assert asyncio.run(night.run_batch(app,3))[0]==["failed"]*expected


def test_upgrade_keeps_existing_versions(tmp_path,schema_admin,monkeypatch):
    from pathlib import Path
    from galpi.pg_transfer import statement

    store = setup(tmp_path).state.store
    with store.db() as db:
        schema = db.execute("select current_schema()").fetchone()[0]
    upgrade = (Path(__file__).parents[2]/"scripts/galpi_card_previews_upgrade.sql").read_text()
    schema_admin.execute(statement("SET search_path TO {},pg_temp",schema))
    try:
        schema_admin.execute("DROP TABLE galpi_card_previews")
        schema_admin.execute(upgrade)
        monkeypatch.setattr(night,"now",lambda:stamp(1))
        assert len(night.claim(store,3,night.START)[0])==3
        schema_admin.execute(upgrade)
        assert schema_admin.execute("SELECT count(*) FROM sources").fetchone()[0]==5
        assert schema_admin.execute("SELECT count(*) FROM galpi_card_previews").fetchone()[0]==3
    finally:
        schema_admin.execute("RESET search_path")


def test_media_cards(tmp_path, monkeypatch):
    from hashlib import sha256
    app = setup(tmp_path)
    store = app.state.store
    names = ["image.PNG","phone.jpg","photo.jpeg","art.webp","pages.pdf"]
    with store.db() as db:
        db.execute("DELETE FROM sources")
        for i, name in enumerate(names):
            buf = BytesIO()
            im = Image.new("RGB", (1000, 600), "blue")
            if i == 1:
                exif = Image.Exif()
                exif[274] = 6
                im.save(buf, "JPEG", exif=exif)
            elif i == 4:
                im.save(buf, "PDF", save_all=True, append_images=[Image.new("RGB",im.size,"red")])
            elif i == 0:
                Image.new("RGBA", (1000,600), (255,0,0,0)).save(buf, "PNG")
            else:
                im.save(buf, ["PNG","JPEG","JPEG","WEBP","PDF"][i])
            data = buf.getvalue()
            key = sha256(data).hexdigest()
            (store.file_dir / key).write_bytes(data)
            db.execute("insert into sources values(?,?,?,?,?,?,?,?,?)",
                       (name,"@account-alice",name,key,1,1,"ok","[]",stamp(0)-300))
    monkeypatch.setattr(night,"now",lambda:stamp(12))
    assert not asyncio.run(night.run_batch(app,3))[0]
    monkeypatch.setattr(night,"now",lambda:stamp(1))
    for n in [3,2,0]:
        assert asyncio.run(night.run_batch(app,3))[0] == ["night"]*n
    with TestClient(app) as client:
        images = client.post("/account/library/previews",json={"ids":names}).json()["images"]
    for name in names:
        raw = b64decode(images[name])
        assert len(raw) <= 65536
        with Image.open(BytesIO(raw), formats=["WEBP"]) as card:
            assert card.size == ((288,480) if name=="phone.jpg" else (480,240) if name=="pages.pdf" else (480,288))
            r,g,b = card.getpixel((20,20))
            assert b > 240 and (r > 240 if name=="image.PNG" else r < 15)
