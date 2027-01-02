"""Isolated thumbnail worker. Load dependencies before restricting file access."""
import io
import runpy
import sys

from PIL import Image, ImageOps


def main():
    Image.init()
    policy = runpy.run_path(sys.argv[1])
    policy["restrict_network"]()
    policy["restrict_files"]()
    with Image.open(io.BytesIO(sys.stdin.buffer.read()), formats=["JPEG", "PNG", "WEBP"]) as im:
        if im.width * im.height > 24_000_000:
            return
        # Reduce first so orientation correction and alpha conversion stay small.
        im.thumbnail((480, 480), Image.Resampling.LANCZOS)
        image = ImageOps.exif_transpose(im).convert("RGBA")
        page = Image.new("RGB", image.size, "white")
        page.paste(image, mask=image.getchannel("A"))
        for quality in (82, 65, 45):
            buf = io.BytesIO()
            page.save(buf, "WEBP", quality=quality, method=3)
            if buf.tell() <= 65536:
                sys.stdout.buffer.write(buf.getvalue())
                return


if __name__ == "__main__":
    main()
