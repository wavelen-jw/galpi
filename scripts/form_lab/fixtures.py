from io import BytesIO
from zipfile import ZipFile

from lxml import etree


def package(body, *, refs="", other=None, manifest=""):
    out = BytesIO()
    with ZipFile(out, "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        z.writestr("Contents/header.xml", '<head secCnt="1"><refList><charPr id="0" height="1400" textColor="#000000"/>'
                   '<charPr id="1" height="2400"/><paraPr id="5"><align horizontal="CENTER"/></paraPr>'
                   + refs + '</refList></head>')
        z.writestr("Contents/section0.xml", "<section>" + body + "</section>")
        z.writestr("Contents/content.hpf", '<package><manifest><item id="s" href="Contents/section0.xml"/>'
                   + manifest + '</manifest></package>')
        for name, data in (other or {}).items():
            z.writestr(name, data)
    return out.getvalue()


def line(text, style=0, *, controls="", attrs=""):
    return f'<p {attrs}><run charPrIDRef="{style}">{controls}<t>{text}</t></run></p>'


def section(data):
    with ZipFile(BytesIO(data)) as z:
        return etree.fromstring(z.read("Contents/section0.xml"))
