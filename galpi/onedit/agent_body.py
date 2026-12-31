"""Build a fresh inline drawing for a selected appendix image."""
import lxml.etree as et
from .body_tables import _HP, _HC


def _insert_picture(run, obj, width, key, ident):
    scale = min(1, width / obj.width, 32000 / obj.height)
    w, h = str(max(1, round(obj.width * scale))), str(max(1, round(obj.height * scale)))
    pic = et.SubElement(
        run,
        _HP + "pic",
        id=ident,
        instid=ident,
        zOrder="0",
        numberingType="NONE",
        textWrap="TOP_AND_BOTTOM",
        textFlow="BOTH_SIDES",
        lock="0",
        groupLevel="0",
        dropcapstyle="None",
        reverse="0",
    )
    et.SubElement(pic, _HP + "offset", x="0", y="0")
    for name in ("orgSz", "curSz"):
        et.SubElement(pic, _HP + name, width=w, height=h)
    et.SubElement(pic, _HP + "flip", horizontal="0", vertical="0")
    et.SubElement(pic, _HP + "rotationInfo", angle="0", centerX="0", centerY="0", rotateimage="0")
    rendering = et.SubElement(pic, _HP + "renderingInfo")
    for name in ("transMatrix", "scaMatrix", "rotMatrix"):
        et.SubElement(rendering, _HC + name, e1="1", e2="0", e3="0", e4="0", e5="1", e6="0")
    rect = et.SubElement(pic, _HP + "imgRect")
    for i, (x, y) in enumerate([("0", "0"), (w, "0"), (w, h), ("0", h)]):
        et.SubElement(rect, _HC + f"pt{i}", x=x, y=y)
    et.SubElement(pic, _HP + "imgClip", left="0", top="0", right=w, bottom=h)
    et.SubElement(pic, _HP + "inMargin", left="0", right="0", top="0", bottom="0")
    et.SubElement(pic, _HP + "imgDim", dimwidth=w, dimheight=h)
    et.SubElement(
        pic, _HC + "img", binaryItemIDRef=key, bright="0", contrast="0", effect="REAL_PIC", alpha="0"
    )
    et.SubElement(pic, _HP + "effects")
    et.SubElement(
        pic, _HP + "sz", width=w, height=h, widthRelTo="ABSOLUTE", heightRelTo="ABSOLUTE", protect="0"
    )
    et.SubElement(
        pic,
        _HP + "pos",
        treatAsChar="1",
        affectLSpacing="1",
        flowWithText="1",
        allowOverlap="0",
        holdAnchorAndSO="0",
        vertRelTo="PARA",
        horzRelTo="PARA",
        vertAlign="TOP",
        horzAlign="LEFT",
        vertOffset="0",
        horzOffset="0",
    )
    et.SubElement(pic, _HP + "outMargin", left="0", right="0", top="0", bottom="0")
    return int(h)
