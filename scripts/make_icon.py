"""Convert the Q-version Scarlet T10 badge JPEG into:
1. assets/app_icon.ico (multi-resolution: 256, 128, 64, 48, 32, 16)
2. ui_ark/assets/logo.png (256x256 transparent PNG)
3. ui/assets/logo.png (256x256 transparent PNG copy)

Preserves the entire metallic outer ring, top rim/hat, and bottom T10 nameplate
by stopping precisely at the badge's outer dark outline and removing the 4 dark-blue
corner backgrounds + glowing particles cleanly with smooth anti-aliased edges.
"""

from __future__ import annotations
from collections import deque
from pathlib import Path
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "dist" / "Gemini_Generated_Image.jpeg"
ICO_OUT = ROOT / "assets" / "app_icon.ico"
LOGO_ARK_OUT = ROOT / "ui_ark" / "assets" / "logo.png"
LOGO_CLASSIC_OUT = ROOT / "ui" / "assets" / "logo.png"


def make_transparent_badge(img: Image.Image) -> Image.Image:
    rgba = img.convert("RGBA")
    w, h = rgba.size
    px = rgba.load()

    # Exact badge geometry check + outer dark-blue corner flood fill:
    # The badge is centered around (w/2, h/2) with its outer ink outline around radius ~0.492*w
    # plus the bottom T10 trapezoid extending down to ~0.99*h.
    # Every corner background pixel (dark navy, hex lines, cyan sparks) is strongly bluish
    # (b > r + 10) OR very dark bluish-black outside the inner core.
    cx, cy = w / 2.0, h / 2.0
    # Safe inner guard radius: flood fill can NEVER enter inside the inner metal ring
    inner_guard_r2 = (min(w, h) * 0.445) ** 2

    def is_bg_pixel(x: int, y: int) -> bool:
        dx = x - cx
        dy = y - cy
        r2 = dx * dx + dy * dy
        if r2 < inner_guard_r2:
            return False
        r, g, b, _ = px[x, y]
        # 1. Dark navy corner background & faint hex lines: very low red (<38) and distinctly blue
        if r < 38 and g < 68 and (b - r) >= 12:
            return True
        # 2. Bright glowing cyan particles in the 4 corners (high blue excess >= 42)
        if (b - r) >= 42 and b > 85:
            return True
        # 3. Very dark outer corner shadow strictly outside the metal ring circle
        if r2 > (min(w, h) * 0.502) ** 2 and max(r, g, b) < 40 and (b - r) >= 4:
            return True
        return False

    bg = bytearray(w * h)
    q = deque()

    # Seed from all 4 image edges wherever pixel matches corner background
    for x in range(w):
        for y in (0, h - 1):
            if is_bg_pixel(x, y) and not bg[y * w + x]:
                bg[y * w + x] = 1
                q.append((x, y))
    for y in range(h):
        for x in (0, w - 1):
            if is_bg_pixel(x, y) and not bg[y * w + x]:
                bg[y * w + x] = 1
                q.append((x, y))

    # 4-connected BFS flood fill across all corner background + cyan particles
    while q:
        x, y = q.popleft()
        if x > 0:
            ni = y * w + (x - 1)
            if not bg[ni] and is_bg_pixel(x - 1, y):
                bg[ni] = 1
                q.append((x - 1, y))
        if x + 1 < w:
            ni = y * w + (x + 1)
            if not bg[ni] and is_bg_pixel(x + 1, y):
                bg[ni] = 1
                q.append((x + 1, y))
        if y > 0:
            ni = (y - 1) * w + x
            if not bg[ni] and is_bg_pixel(x, y - 1):
                bg[ni] = 1
                q.append((x, y - 1))
        if y + 1 < h:
            ni = (y + 1) * w + x
            if not bg[ni] and is_bg_pixel(x, y + 1):
                bg[ni] = 1
                q.append((x, y + 1))

    # Remove any tiny isolated speck islands completely surrounded by bg in the 4 corners
    # by finding the single largest foreground connected component (the badge itself!)
    fg_vis = bytearray(w * h)
    best_comp = []
    # Start directly from center of the badge (guaranteed foreground)
    sx, sy = w // 2, h // 2
    fg_vis[sy * w + sx] = 1
    fq = deque([(sx, sy)])
    while fq:
        x, y = fq.popleft()
        if x > 0:
            ni = y * w + (x - 1)
            if not bg[ni] and not fg_vis[ni]:
                fg_vis[ni] = 1
                fq.append((x - 1, y))
        if x + 1 < w:
            ni = y * w + (x + 1)
            if not bg[ni] and not fg_vis[ni]:
                fg_vis[ni] = 1
                fq.append((x + 1, y))
        if y > 0:
            ni = (y - 1) * w + x
            if not bg[ni] and not fg_vis[ni]:
                fg_vis[ni] = 1
                fq.append((x, y - 1))
        if y + 1 < h:
            ni = (y + 1) * w + x
            if not bg[ni] and not fg_vis[ni]:
                fg_vis[ni] = 1
                fq.append((x, y + 1))

    # Build crisp alpha mask from main foreground component, with subtle 1px anti-alias feather
    mask = Image.new("L", (w, h), 0)
    mpx = mask.load()
    for y in range(h):
        row = y * w
        for x in range(w):
            if fg_vis[row + x]:
                mpx[x, y] = 255

    # Slight shrink + gentle blur to remove any 1px bluish halo along the outer black border
    mask_shrunk = mask.filter(ImageFilter.MinFilter(3))
    mask_smooth = mask_shrunk.filter(ImageFilter.GaussianBlur(radius=1.0))

    rgba.putalpha(mask_smooth)

    # Trim transparent margins and center neatly onto a square canvas with tiny 2% breathing room
    bbox = rgba.getbbox()
    if bbox:
        cropped = rgba.crop(bbox)
        cw, ch = cropped.size
        side = int(max(cw, ch) * 1.03)
        canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        canvas.paste(cropped, ((side - cw) // 2, (side - ch) // 2), cropped)
        return canvas
    return rgba


def main() -> None:
    if not SRC.exists():
        raise FileNotFoundError(f"Source icon not found: {SRC}")

    src_img = Image.open(SRC)
    print(f"Loaded source icon: {SRC.name} ({src_img.size[0]}x{src_img.size[1]})")

    badge = make_transparent_badge(src_img)

    # Save 256x256 transparent PNG for UI & favicon
    logo_256 = badge.resize((256, 256), Image.Resampling.LANCZOS)
    for out in (LOGO_ARK_OUT, LOGO_CLASSIC_OUT):
        out.parent.mkdir(parents=True, exist_ok=True)
        logo_256.save(out, format="PNG", optimize=True)
        print(f"Saved PNG: {out} ({out.stat().st_size / 1024:.1f} KB)")

    # Save multi-resolution Windows .ico (256, 128, 64, 48, 32, 16)
    ICO_OUT.parent.mkdir(parents=True, exist_ok=True)
    sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)]
    badge.save(ICO_OUT, format="ICO", sizes=sizes)
    print(f"Saved ICO: {ICO_OUT} ({ICO_OUT.stat().st_size / 1024:.1f} KB, sizes={[s[0] for s in sizes]})")


if __name__ == "__main__":
    main()
