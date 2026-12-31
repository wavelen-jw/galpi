"""HWPX source rectangle in image coordinates, independent of the display size."""

from dataclasses import dataclass
from io import BytesIO

from PIL import Image

from .body_tables import _integer


@dataclass(frozen=True)
class Clip:
    left: int
    top: int
    right: int
    bottom: int
    width: int
    height: int

    def pixels(self, size):
        # Keep only pixels wholly inside the visible rectangle. Pillow's
        # nearest rounding can otherwise bring a sliver of hidden text back.
        w, h = size
        box = (
            (w * self.left + self.width - 1) // self.width,
            (h * self.top + self.height - 1) // self.height,
            w * self.right // self.width,
            h * self.bottom // self.height,
        )
        if box[0] >= box[2] or box[1] >= box[3]:
            raise ValueError("empty crop")
        return box


class LegacyClip(Clip):
    """With no imgDim, Onedit maps imgClip to the raster at 96 dpi.

    orgSz and imgRect describe placement, not the native pixel dimensions.
    Check the geometry separately and defer bounds to the decoded file.
    """

    @property
    def alternate_order(self):
        return self.right == 0

    def matches_placement(self, pic):
        """Require independent whole-image geometry before suggesting this view.

        This check only allows a decode. pixels() still checks the actual
        embedded dimensions and rounds both edges inward, just as for opt-in.
        """
        if not self.alternate_order or self.top % 60 or self.bottom % 60:
            return False
        if (
            pic.get("groupLevel", "0") != "0"
            or pic.get("reverse", "0") != "0"
            or pic.find("{*}effects/*") is not None
            or any(o.get(k, "0") != "0" for o in pic.findall("{*}offset") for k in ("x", "y"))
            or any(
                n.tag.rsplit("}", 1)[-1] not in ("run", "p", "subList", "tc", "tr", "tbl", "sec", "section")
                for n in pic.iterancestors()
            )
        ):
            return False
        try:
            (image,) = pic.findall("{*}img")
            (display,) = pic.findall("{*}sz")
            (current,) = pic.findall("{*}curSz")
            (render,) = pic.findall("{*}renderingInfo")
            (scale,) = render.findall("{*}scaMatrix")
            w, h = (_integer(display.get(k)) for k in ("width", "height"))
            if (
                not w
                or not h
                or any(display.get(k) != current.get(k) for k in ("width", "height"))
                or any(display.get(k) != "ABSOLUTE" for k in ("widthRelTo", "heightRelTo"))
                or image.get("effect", "REAL_PIC") != "REAL_PIC"
                or any(image.get(k, "0") != "0" for k in ("bright", "contrast", "alpha"))
            ):
                return False
            # The raster size implied by the two quantized edges is unique.
            # Both placement sizes must agree to within half a raster pixel.
            x, y = (round(v / 75) for v in (self.top, self.bottom))
            if any(2 * abs(a * y - b * x) > min(a, b) for a, b in ((self.width, self.height), (w, h))):
                return False
            # A pure resize cannot move hidden pixels into the visible frame.
            if len(render) != 3 or any(
                len(render.findall("{*}" + tag)) != 1 for tag in ("transMatrix", "rotMatrix")
            ):
                return False
            for matrix in render:
                if any(float(matrix.get(k, "")) != 0 for k in ("e2", "e3", "e4", "e6")):
                    return False
                sx, sy = (float(matrix.get(k, "")) for k in ("e1", "e5"))
                if matrix is scale:
                    if not (
                        sx > 0
                        and sy > 0
                        and abs(sx * self.width - w) <= 0.5
                        and abs(sy * self.height - h) <= 0.5
                    ):
                        return False
                elif (sx, sy) != (1, 1):
                    return False
        except ValueError:
            return False
        return True

    def pixels(self, size):
        # 7,200 HWP units per inch. A legacy whole-image edge can be
        # quantized to 1/120 inch. Never extend an edge inside the raster.
        width, height = (n * 75 for n in size)
        top, right = self.top, self.right
        if self.alternate_order:
            # Accept the alternate origin/origin/width/height order only
            # for a full extent verified against the actual embedded file.
            if top % 60 or self.bottom % 60 or abs(top - width) > 30 or abs(self.bottom - height) > 30:
                raise ValueError("unconfirmed legacy extent")
            top, right = 0, top
        if right > width + 30 or self.bottom > height + 30:
            raise ValueError("out of bounds legacy crop")
        return Clip(self.left, top, min(right, width), min(self.bottom, height), width, height).pixels(size)


def _legacy(pic, left, top, right, bottom, review):
    (original,) = pic.findall("{*}orgSz")
    w, h = (_integer(original.get(k)) for k in ("width", "height"))
    (rect,) = pic.findall("{*}imgRect")
    corners = [(0, 0), (w, 0), (w, h), (0, h)]
    if not w or not h or len(rect) != 4:
        raise ValueError("unknown image geometry")
    for i, point in enumerate(corners):
        (pt,) = rect.findall("{*}pt" + str(i))
        if tuple(_integer(pt.get(k), -1) for k in ("x", "y")) != point:
            raise ValueError("transformed image")
    if (
        any(r.get("angle", "0") != "0" for r in pic.findall("{*}rotationInfo"))
        or any(f.get(k, "0") != "0" for f in pic.findall("{*}flip") for k in ("horizontal", "vertical"))
        or any(
            m.get(k, "0") != "0"
            for m in pic.findall("{*}inMargin")
            for k in ("left", "top", "right", "bottom")
        )
    ):
        raise ValueError("unsupported legacy geometry")
    if not (0 <= left < right and 0 <= top < bottom):
        if not (review and left == right == 0 and top > 0 and bottom > 0):
            raise ValueError("invalid legacy crop")
    return LegacyClip(left, top, right, bottom, w, h)


def clip(pic, *, review=False) -> Clip | None:
    clips = pic.findall("{*}imgClip")
    if not clips:
        return None
    (rect,) = clips
    left, top, right, bottom = (_integer(rect.get(k), -1) for k in ("left", "top", "right", "bottom"))
    dims = pic.findall("{*}imgDim")
    if not dims:
        return _legacy(pic, left, top, right, bottom, review)
    (dims,) = dims
    w, h = (_integer(dims.get(k)) for k in ("dimwidth", "dimheight"))
    if not (0 <= left < right <= w and 0 <= top < bottom <= h):
        raise ValueError("invalid crop")
    return None if (left, top, right, bottom) == (0, 0, w, h) else Clip(left, top, right, bottom, w, h)


def has_crops(root):
    """Warn before carrying a private template's original assets into a copy."""
    try:
        return any(clip(pic) is not None for pic in root.iter("{*}pic"))
    except ValueError:
        return True


def clean(image: Image.Image, box=None):
    """Rebuild pixels without camera metadata, profiles or transparent RGB."""
    alpha = "A" in image.getbands() or "transparency" in image.info
    region = image.crop(box) if box else image
    result = region.convert("RGBA" if alpha else "RGB")
    result.info.clear()
    if alpha:
        blank = result.getchannel("A").point(lambda a: 0 if a else 255)
        result.paste((0, 0, 0, 0), mask=blank)
    return result


def png(image):
    out = BytesIO()
    image.save(out, format="PNG", compress_level=3)
    return out.getvalue()
