"""Premium animated brand visuals rendered with Pillow.

Every scene is a real animation, not a static slide: kinetic typography
(words slide/fade/scale in with ease-out cubic and an accent highlight
sweep), bullet/checklist cards that pop in one-by-one across the scene
with checkmarks drawn on, diagrams whose boxes pop and arrows grow,
code revealed line-by-line with a moving highlight sweep and blinking
cursor, count-up stat widgets with glowing bars, a living background
(drifting gradient orbs, drifting pattern, twinkling particles), push /
wipe scene transitions, karaoke caption pills and a progress bar with a
glowing head.

Layout is strict: all content lives inside a safe-zone content box, the
caption pill is pinned below it and the footer below the pill. Text is
measured and auto-fit (wrapped, then shrunk) so it never overflows and
is never truncated with "...".

Flagship cinematic layer (docs/ENGINE.md section 11): depth-stacked
glass code cards (far/mid/near parallax + foreground chips cropped by
the frame edge), a deterministic beat every 2.8s (Shorts) / 3.6s
(long) firing a light sweep + expanding ring so a new visual event
lands every 2-4s even in settled holds, slam kinetic type with motion
ghosts, glass-material cards (gradient + specular + rim light + baked
shadow), typed code with a beat scanline, and push/wipe transitions
with a zoom punch and glowing seam. All resolution-agnostic: every
size derives from spec_scale / frame fractions, so a future 4K spec
inherits the same motion with no code change.

Performance: each animated element is pre-rendered once as a sprite;
per-frame work is compositing sprites plus a few dynamic accents, so
both Shorts (2160x3840@30) and long-form (3840x2160@24, rendered as
parallel per-scene segments in render.py) stay fast on free CPU runners.
A deterministic per-video variant (config.Variant) rotates palette,
glow placement, pattern, card accent and progress style by seed.
"""

from __future__ import annotations

import hashlib
import math
import re
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .config import (BRAND_HANDLE, BRAND_NAME, CAPTION_BOTTOM_FRACTIONS,
                     CAPTION_MARGIN_FRACTION, COLORS, CONTENT_BOTTOM_FRACTION,
                     CONTENT_MARGIN_FRACTION, CONTENT_RIGHT_FRACTION,
                     CONTENT_TOP_FRACTION, DEFAULT_VARIANT,
                     FOOTER_CENTER_FRACTION, HEADER_CENTER_FRACTION,
                     IG_BOTTOM_FRACTION, IG_RIGHT_RAIL_FRACTION,
                     REVEAL_SPAN_BY_FORMAT, THUMBNAIL_SIZES,
                     INSTAGRAM_HANDLE, REVEAL_SPAN_FRACTION, FormatSpec,
                     Variant, cover_key_box, transition_direction)
from . import scene3d, storyboard, visual_plan
from .models import Scene, Topic

_ACTIVE_VARIANT: Variant = DEFAULT_VARIANT

# Website shown ON SCREEN (sample22 review): scalewithtech.pages.dev
# everywhere — narration, metadata, and burned frames agree.
DISPLAY_WEBSITE = "scalewithtech.pages.dev"

# Standard house greeting chip on hook + outro (visible even when the
# narration does not say it; wording mirrors the narration when it does).
GREETING_HOOK = "Hi precious viewers"
GREETING_OUTRO = "Thank you precious viewers"


def set_active_variant(variant: Variant) -> Variant:
    """Set the variant for this process (one video per CLI run)."""
    global _ACTIVE_VARIANT
    _ACTIVE_VARIANT = variant
    return variant


def active_variant() -> Variant:
    return _ACTIVE_VARIANT


def _resolve(variant: Variant | None) -> Variant:
    return variant or _ACTIVE_VARIANT


def _c(variant: Variant | None = None) -> dict:
    """Brand colours with the variant palette applied to accent slots."""
    v = _resolve(variant)
    colors = dict(COLORS)
    colors.update({
        "cyan": v.palette.accent,
        "violet": v.palette.accent2,
        "bg_top": v.palette.bg_top,
        "bg_bottom": v.palette.bg_bottom,
        "panel_edge": v.palette.panel_edge,
    })
    return colors


# ---------------------------------------------------------------------------
# Easing / small helpers

def clamp01(value: float) -> float:
    return min(max(value, 0.0), 1.0)


def ease_out_cubic(p: float) -> float:
    p = clamp01(p)
    return 1.0 - (1.0 - p) ** 3


def ease_in_out_cubic(p: float) -> float:
    p = clamp01(p)
    return 4 * p ** 3 if p < 0.5 else 1 - ((-2 * p + 2) ** 3) / 2


def ease_out_back(p: float, overshoot: float = 1.35) -> float:
    p = clamp01(p)
    return 1 + (overshoot + 1) * (p - 1) ** 3 + overshoot * (p - 1) ** 2


# ---------------------------------------------------------------------------
# Cinematic beat: a new visual event every 2-4 seconds, both formats.
# Deterministic in scene-local t (chunk-parallel renders stay stable):
# beats fire at 0.15s (syncs with the hook slam / first reveal) and
# then every interval. Long-form beats slower (calm pacing invariant).

# Shared flagship contract: renderer + QA read the same cadence.
BEAT_INTERVAL = dict(visual_plan.FLAGSHIP_BEAT_INTERVAL)
BEAT_OFFSET = visual_plan.FLAGSHIP_BEAT_OFFSET


def beat_interval(is_short: bool) -> float:
    return BEAT_INTERVAL["short" if is_short else "long"]


def beat_events(duration: float, is_short: bool) -> list[float]:
    """Beat times inside a scene of `duration` seconds."""
    interval = beat_interval(is_short)
    events, t = [], BEAT_OFFSET
    while t < max(duration, 0.0):
        events.append(round(t, 3))
        t += interval
    return events


def beat_phase(t: float, is_short: bool) -> tuple[int, float]:
    """(beat index, seconds since that beat) for scene-local t."""
    if t < BEAT_OFFSET:
        return -1, t - BEAT_OFFSET
    rel = t - BEAT_OFFSET
    index = int(rel // beat_interval(is_short))
    return index, rel - index * beat_interval(is_short)


def _lerp(a: tuple, b: tuple, t: float) -> tuple:
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _rgba(color: tuple, alpha: int) -> tuple:
    return (color[0], color[1], color[2], max(0, min(255, int(alpha))))


def spec_scale(spec: FormatSpec) -> float:
    """Design scale: Shorts are designed at 1080 wide, long at 1080 tall.

    Exactly 2.0 for both 4K masters (2160/1080, 2160/1080) and 1.0
    for half-size previews (1080x1920 / 1920x1080), so every pixel
    constant multiplied by this factor keeps its relative size at
    both resolutions. Never derive a long-form scale from width:
    3840/1080 = 3.56 would blow text up ~1.78x relative to design.
    """
    return spec.width / 1080.0 if spec.is_short else spec.height / 1080.0


def safe_zone(spec: FormatSpec) -> dict:
    """Strict layout zones. Content, caption pill and footer never overlap.

    Shorts geometry is the YouTube+Instagram union safe area (see
    config.py): content right edge at 80% width (clear of both right
    rails), caption pill bottom at 76.5% height (above Instagram's
    bottom caption/profile zone). Long-form keeps symmetric margins.
    """
    name = "short" if spec.is_short else "long"
    margin = int(spec.width * CONTENT_MARGIN_FRACTION[name])
    content = (margin, int(spec.height * CONTENT_TOP_FRACTION[name]),
               int(spec.width * CONTENT_RIGHT_FRACTION[name]),
               int(spec.height * CONTENT_BOTTOM_FRACTION[name]))
    caption_bottom = int(spec.height * CAPTION_BOTTOM_FRACTIONS[name])
    zone = {
        "margin": margin,
        "content": content,
        "header_cy": int(spec.height * HEADER_CENTER_FRACTION[name]),
        "footer_y": int(spec.height * FOOTER_CENTER_FRACTION[name]),
        "caption_bottom": caption_bottom,
        # Caption pill horizontal extent (Shorts: left margin to the
        # union-safe right edge; long-form: symmetric 8% margins).
        "caption_left": margin if spec.is_short
        else int(spec.width * CAPTION_MARGIN_FRACTION),
        "caption_right": content[2] if spec.is_short
        else spec.width - int(spec.width * CAPTION_MARGIN_FRACTION),
        "scale": spec_scale(spec),
    }
    if spec.is_short:
        # Union-safe key-content bounds + the platform UI edges they clear.
        zone["union_safe"] = (content[0], content[1], content[2],
                              caption_bottom)
        zone["ig_right_rail_x"] = int(
            spec.width * (1 - IG_RIGHT_RAIL_FRACTION))
        zone["ig_bottom_y"] = int(spec.height * (1 - IG_BOTTOM_FRACTION))
    return zone


# Words that can never end a complete on-screen label. Defence in
# depth for scripts generated before script._complete_phrase existed
# (e.g. sample3): chips/bullets/headings are cleaned at render time so
# "useMemo caches a" can never reach a frame.
_DANGLING_ENDINGS = frozenset({
    "a", "an", "the", "on", "in", "at", "to", "of", "for", "with",
    "when", "while", "and", "but", "or", "between", "into", "from",
    "by", "as", "if", "than", "then", "that", "which", "who", "is",
    "are", "was", "were", "be", "been", "it", "its", "this", "these",
    "those", "much", "more", "most", "very", "so", "such",
    "per", "via", "over", "under", "after", "before", "during",
    "without", "within", "about", "against", "through", "your",
    "their", "our", "each", "every", "any", "all", "no", "not",
    "one", "two", "three", "single", "first", "second", "third",
    "can", "could", "will", "would", "should", "may", "might",
    "must", "has", "have", "had", "do", "does", "did", "being",
})


def complete_label(text: str) -> str:
    """Return text with trailing dangling words stripped, so a label
    always ends on a content word. Numbering prefixes are preserved
    ("1 · useMemo caches a" -> "1 · useMemo caches")."""
    words = " ".join(str(text or "").split()).split()
    while len(words) > 1 and words[-1].strip(".,;:!?()[]").lower() \
            in _DANGLING_ENDINGS:
        words.pop()
    return " ".join(words).rstrip(",;:")


# ---------------------------------------------------------------------------
# Fonts + measured text fitting (never overflow, never truncate)

_FONT_CANDIDATES = {
    "bold": [
        "/usr/share/fonts/truetype/inter/Inter-Bold.otf",
        "/usr/share/fonts/opentype/inter/Inter-Bold.otf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    ],
    "regular": [
        "/usr/share/fonts/truetype/inter/Inter-Regular.otf",
        "/usr/share/fonts/opentype/inter/Inter-Regular.otf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    ],
    "mono": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansMono-Regular.ttf",
    ],
    "mono_bold": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansMono-Bold.ttf",
    ],
}


@lru_cache(maxsize=256)
def font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    size = max(int(size), 8)
    for candidate in _FONT_CANDIDATES.get(kind, _FONT_CANDIDATES["regular"]):
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default(size=size)


def _text_w(text: str, fnt) -> float:
    return fnt.getlength(text)


def _break_word(word: str, fnt, max_width: float) -> list[str]:
    """Split an over-long word by characters so it can never overflow."""
    chunks, current = [], ""
    for ch in word:
        if current and _text_w(current + ch, fnt) > max_width:
            chunks.append(current)
            current = ch
        else:
            current += ch
    if current:
        chunks.append(current)
    return chunks or [word]


def wrap(draw, text: str, fnt, max_width: int) -> list[str]:
    """Word-wrap measured with the real font; long words are broken, and
    no ellipsis/truncation is ever added."""
    lines: list[str] = []
    for paragraph in str(text).split("\n"):
        words = paragraph.split()
        if not words:
            lines.append("")
            continue
        current = ""
        for word in words:
            pieces = [word] if _text_w(word, fnt) <= max_width \
                else _break_word(word, fnt, max_width)
            for piece in pieces:
                trial = f"{current} {piece}".strip()
                if current and _text_w(trial, fnt) > max_width:
                    lines.append(current)
                    current = piece
                else:
                    current = trial
        if current:
            lines.append(current)
    return lines or [""]


def fit_text(text: str, max_width: float, max_height: float, start_size: int,
             min_size: int = 18, kind: str = "bold",
             line_spacing: float = 1.18, max_lines: int | None = None) -> dict:
    """Auto-fit: wrap, then shrink the font until the whole text fits the
    box (width AND height). Returns font/size/lines/line_h/height/width.
    The full text is always present — shrinking, never truncating."""
    size = max(int(start_size), 10)
    floor = max(int(min_size), 10)
    while True:
        fnt = font(kind, size)
        lines = wrap(None, text, fnt, max_width)
        line_h = int(size * line_spacing) + 2
        height = line_h * len(lines)
        width = max((_text_w(ln, fnt) for ln in lines), default=0)
        fits = (height <= max_height and width <= max_width + 1
                and (max_lines is None or len(lines) <= max_lines))
        if fits or size <= 10:
            return {"font": fnt, "size": size, "lines": lines,
                    "line_h": line_h, "height": height, "width": width}
        # Shrink faster when far from fitting, gently near the floor.
        size -= 4 if size > floor + 16 else 2
        size = max(size, 10)


def fit_single_line(text: str, max_width: float, start_size: int,
                    min_size: int = 16, kind: str = "bold") -> dict:
    size = max(int(start_size), 10)
    while size > 10 and _text_w(text, font(kind, size)) > max_width:
        size -= 2
    fnt = font(kind, size)
    return {"font": fnt, "size": size, "width": _text_w(text, fnt),
            "lines": [text], "line_h": int(size * 1.18) + 2,
            "height": int(size * 1.18) + 2}


# ---------------------------------------------------------------------------
# Animated background: gradient base + drifting orbs + pattern + particles

_BG_CACHE: dict = {}
_ORB_CACHE: dict = {}


def _background_base(width: int, height: int, variant: Variant) -> Image.Image:
    key = (width, height, variant.seed)
    cached = _BG_CACHE.get(key)
    if cached is not None:
        return cached
    colors = _c(variant)
    top, bottom = colors["bg_top"], colors["bg_bottom"]
    img = Image.new("RGB", (width, height), top)
    draw = ImageDraw.Draw(img)
    steps = 96
    for i in range(steps):
        y0 = height * i // steps
        y1 = height * (i + 1) // steps + 1
        draw.rectangle([0, y0, width, y1], fill=_lerp(top, bottom, i / steps))
    # Soft vignette for depth (built small, upscaled).
    vig = Image.new("L", (128, 128), 0)
    vdraw = ImageDraw.Draw(vig)
    vdraw.ellipse([-30, -30, 158, 158], fill=255)
    vig = vig.filter(ImageFilter.GaussianBlur(28)).resize((width, height))
    dark = Image.new("RGB", (width, height),
                     tuple(max(c - 14, 0) for c in bottom))
    img = Image.composite(img, dark, vig)
    if len(_BG_CACHE) > 8:
        _BG_CACHE.clear()
    _BG_CACHE[key] = img
    return img


def _orb_sprite(color: tuple, diameter: int, alpha: int = 105) -> Image.Image:
    key = (color, diameter, alpha)
    cached = _ORB_CACHE.get(key)
    if cached is not None:
        return cached
    small = 160
    orb = Image.new("RGBA", (small, small), (0, 0, 0, 0))
    draw = ImageDraw.Draw(orb)
    for i in range(24, 0, -1):
        r = small / 2 * i / 24
        a = int(alpha * max(1 - (i / 24) ** 2, 0) ** 2.0)
        draw.ellipse([small / 2 - r, small / 2 - r, small / 2 + r, small / 2 + r],
                     fill=_rgba(color, a))
    orb = orb.filter(ImageFilter.GaussianBlur(10))
    orb = orb.resize((diameter, diameter), Image.BILINEAR)
    if len(_ORB_CACHE) > 16:
        _ORB_CACHE.clear()
    _ORB_CACHE[key] = orb
    return orb


_PARTICLE_CACHE: dict = {}


def _particles(variant: Variant, count: int) -> list[dict]:
    cached = _PARTICLE_CACHE.get((variant.seed, count))
    if cached is not None:
        return cached
    digest = hashlib.sha256((variant.seed + "|particles").encode()).digest()
    parts = []
    for i in range(count):
        b = digest[(i * 4) % 28:(i * 4) % 28 + 4]
        parts.append({
            "x": b[0] / 255.0, "y": b[1] / 255.0,
            "speed": 0.014 + (b[2] / 255.0) * 0.034,   # fraction of height / s
            "size": 2 + b[3] % 3, "phase": (b[0] + b[1]) / 40.0,
        })
    _PARTICLE_CACHE[(variant.seed, count)] = parts
    return parts


_GLASS_CACHE: dict = {}


def _glass_cards(variant: Variant, width: int, height: int) -> list[dict]:
    """Floating 3D-tilted glass code cards (abstract syntax bars), as in
    the channel's reference Short: depth-stacked far/mid/near layers,
    rim-lit top edge, baked drop shadow, window dots. Pre-rendered
    rotated sprites; they drift/bob/rock behind the content, near
    layers moving more than far ones (parallax depth)."""
    key = (variant.seed, width, height)
    cached = _GLASS_CACHE.get(key)
    if cached is not None:
        return cached
    scale = min(width, height) / 1080.0
    bar_colors = [(255, 214, 0), (86, 200, 255), (190, 140, 255),
                  (74, 222, 160), (240, 240, 235)]
    digest = hashlib.sha256((variant.seed + "|glass").encode()).digest()
    cards = []
    # (fx, fy, fw, angle, depth) depth 0=far .. 1=near: near cards are
    # larger, brighter, drift further; far cards dimmer and slower.
    specs = [(-0.16, 0.05, 0.30, -7, 0.35), (0.84, 0.02, 0.26, 6, 0.3),
             (0.70, 0.30, 0.20, -5, 0.15), (-0.20, 0.58, 0.34, 5, 0.65),
             (0.86, 0.66, 0.30, -6, 0.8), (-0.10, 0.86, 0.38, -4, 1.0)]
    for ci, (fx, fy, fw, angle, depth) in enumerate(specs):
        w, h = int(width * fw), int(width * fw * 0.52)
        pad = int(26 * scale) + 6
        card = Image.new("RGBA", (w + pad, h + pad), (0, 0, 0, 0))
        draw = ImageDraw.Draw(card, "RGBA")
        body_alpha = int(52 + 62 * depth)
        # Baked drop shadow (offset silhouette) sells the float.
        _rounded(draw, [pad // 2 + int(10 * scale), pad // 2 + int(16 * scale),
                        pad // 2 + w - 3, pad // 2 + h - 3],
                 int(26 * scale), fill=(0, 0, 0, int(70 + 60 * depth)))
        _rounded(draw, [pad // 2 + 2, pad // 2 + 2,
                        pad // 2 + w - 3, pad // 2 + h - 3],
                 int(26 * scale), fill=(18, 18, 24, body_alpha),
                 outline=_rgba(variant.palette.accent,
                               int(70 + 90 * depth)),
                 width=max(int(2 * scale), 1))
        # Rim light along the top edge (reference: yellow card rims).
        draw.line([(pad // 2 + int(26 * scale), pad // 2 + 3),
                   (pad // 2 + w - int(26 * scale), pad // 2 + 3)],
                  fill=_rgba(variant.palette.accent,
                             int(120 + 110 * depth)),
                  width=max(int(3 * scale), 1))
        # Window dots.
        for di, dc in enumerate(bar_colors[:3]):
            cx = pad // 2 + int((26 + di * 26) * scale)
            cy = pad // 2 + int(24 * scale)
            r = max(int(6 * scale), 2)
            draw.ellipse([cx - r, cy - r, cx + r, cy + r],
                         fill=_rgba(dc, int(90 + 90 * depth)))
        rows = 4
        for r in range(rows):
            y = pad // 2 + int(h * (0.24 + r * 0.18))
            x = pad // 2 + int(w * 0.09) + (int(w * 0.08) if r % 2 else 0)
            for seg in range(3):
                bw = int(w * (0.10 + digest[(ci * 7 + r * 3 + seg) % 32] / 255 * 0.20))
                if x + bw > pad // 2 + w * 0.92:
                    break
                color = bar_colors[(ci + r + seg) % len(bar_colors)]
                _rounded(draw, [x, y, x + bw, y + int(13 * scale)],
                                       radius=int(6 * scale),
                                       fill=_rgba(color,
                                                  int(46 + 62 * depth)))
                x += bw + int(16 * scale)
        draw.text((pad // 2 + w - int(64 * scale),
                   pad // 2 + h - int(52 * scale)), "{ }",
                  font=font("mono_bold", int(34 * scale)),
                  fill=(220, 220, 210, int(60 + 60 * depth)))
        # Pre-rendered rotation variants: cards slowly rock ±2.5deg
        # while drifting (per-frame rotate would be too slow).
        sprites = [card.rotate(angle + d, expand=True,
                               resample=Image.BILINEAR)
                   for d in (-2.5, -1.25, 0.0, 1.25, 2.5)]
        cards.append({"sprite": sprites[2], "sprites": sprites,
                      "x": width * fx, "y": height * fy, "depth": depth,
                      "phase": ci * 1.7,
                      "amp": (14 + 30 * depth) * scale})
    if len(_GLASS_CACHE) > 6:
        _GLASS_CACHE.clear()
    _GLASS_CACHE[key] = cards
    return cards


def draw_background(img: Image.Image, variant: Variant, t: float) -> None:
    """Paint the living background onto img (already a copy of the base):
    orbs drift, pattern drifts, depth-stacked glass cards parallax
    against a slow camera pan, narrow light streaks sweep, a floor
    glow breathes, particles rise at depth-scaled speeds. Something
    moves in every single frame (freeze QA)."""
    width, height = img.size
    colors = _c(variant)
    scale = min(width, height) / 1080.0
    # Slow camera pan: layers offset by depth against this, so the
    # frame feels dollied rather than flat (content stays registered).
    pan_x = math.sin(t * 0.16) * width * 0.018
    pan_y = math.cos(t * 0.13) * height * 0.010
    diameter = int(min(width, height) * 0.9)
    for (fx, fy), color, phase in (
            (variant.orb1, variant.palette.glow1, 0.0),
            (variant.orb2, variant.palette.glow2, 2.1)):
        lifted = _lerp(color, colors["cyan"] if phase == 0 else colors["violet"], 0.45)
        orb = _orb_sprite(lifted, diameter)
        cx = width * fx + math.sin(t * 0.23 + phase) * width * 0.09 - pan_x * 0.3
        cy = height * fy + math.cos(t * 0.19 + phase) * height * 0.06 - pan_y * 0.3
        img.paste(orb, (int(cx - orb.width / 2), int(cy - orb.height / 2)), orb)
    draw = ImageDraw.Draw(img, "RGBA")
    # Floor glow: horizon light pool breathing at the frame bottom
    # (reference Short's yellow floor reflection).
    glow_w, glow_h = width * 1.15, height * 0.20
    breathe = 0.75 + 0.25 * math.sin(t * 0.9)
    for i, frac in enumerate((1.0, 0.72, 0.45)):
        draw.ellipse([width / 2 - glow_w * frac / 2 + pan_x,
                      height - glow_h * frac + pan_y,
                      width / 2 + glow_w * frac / 2 + pan_x,
                      height + glow_h * frac * 0.55],
                     fill=_rgba(colors["cyan"],
                                int((5 + i * 5) * breathe)))
    grid = max(width // variant.grid_divisor, 36)
    drift = int(t * 17 - pan_x * 0.4) % grid
    if variant.pattern == "dots":
        dot = max(width // 300, 2)
        for x in range(-grid + drift, width, grid):
            for y in range(-grid + drift // 2, height, grid):
                draw.ellipse([x - dot, y - dot, x + dot, y + dot],
                             fill=(255, 255, 255, 26))
    elif variant.pattern == "diagonal":
        for x in range(-height - grid + drift, width, grid):
            draw.line([(x, height), (x + height, 0)],
                      fill=(255, 255, 255, 16), width=1)
    else:  # grid
        for x in range(-grid + drift, width, grid):
            draw.line([(x, 0), (x, height)], fill=(255, 255, 255, 18), width=1)
        for y in range(-grid + drift // 2, height, grid):
            draw.line([(0, y), (width, y)], fill=(255, 255, 255, 18), width=1)
    for card in _glass_cards(variant, width, height):
        depth = card.get("depth", 0.5)
        dx = math.sin(t * (0.32 + 0.25 * depth) + card["phase"]) * card["amp"] \
            - pan_x * (0.4 + depth)
        dy = math.cos(t * (0.28 + 0.22 * depth) + card["phase"]) * card["amp"] * 0.85 \
            - pan_y * (0.4 + depth)
        rock = int(round(2 + 2 * math.sin(t * 0.30 + card["phase"])))
        sprite = card["sprites"][max(0, min(4, rock))]
        img.paste(sprite, (int(card["x"] + dx), int(card["y"] + dy)),
                  sprite)
    draw = ImageDraw.Draw(img, "RGBA")
    # Narrow bright light streaks (not broad washes): a hot core with
    # a soft shoulder, sweeping diagonally across the depth stack.
    for i in range(3):
        span = width + height
        sx = (t * (150 + i * 55) * max(scale, 0.4) + i * span / 3) % span - height
        band = int(min(width, height) * (0.020 + i * 0.008))
        for grow, alpha in ((3.0, 4), (1.7, 8), (1.0, 18)):
            b = band * grow
            draw.polygon([(sx - b / 2, height), (sx + b / 2, height),
                          (sx + b / 2 + height * 0.45, 0),
                          (sx - b / 2 + height * 0.45, 0)],
                         fill=_rgba(colors["cyan"] if i % 2 == 0
                                    else colors["violet"], alpha))
    count = 84 if height > width else 104
    for p in _particles(variant, count):
        depth = 0.35 + (p["size"] - 2) * 0.32  # bigger = nearer = faster
        y = ((p["y"] - t * p["speed"] * (0.6 + depth)) % 1.0) * height
        x = p["x"] * width + math.sin(t * 0.6 + p["phase"]) * 28 * depth \
            - pan_x * depth
        twinkle = 0.45 + 0.55 * (0.5 + 0.5 * math.sin(t * 1.7 + p["phase"] * 3))
        r = p["size"] * (0.7 + depth * 0.6) * max(scale, 0.45)
        draw.ellipse([x - r, y - r, x + r, y + r],
                     fill=_rgba(_lerp(colors["cyan"], (255, 255, 255), 0.45),
                                int((70 + 80 * depth) * twinkle)))
        if depth > 0.9:  # near particles leave a short motion streak
            draw.line([(x, y + r), (x - 3 * scale, y + r + 16 * scale)],
                      fill=_rgba(colors["cyan"], int(46 * twinkle)),
                      width=max(int(2 * scale), 1))


def background(width: int, height: int, variant: Variant | None = None) -> Image.Image:
    """Static background (base + orbs + pattern at t=0) for thumbnails."""
    v = _resolve(variant)
    img = _background_base(width, height, v).copy()
    draw_background(img, v, 0.0)
    return img


# ---------------------------------------------------------------------------
# Chrome: header / footer / accent bar (sprites, auto-fit)

def _rounded(draw, box, radius=None, **kwargs):
    """Guarded rounded_rectangle: never raise on degenerate geometry.

    Layout math can produce inverted/tiny boxes (e.g. the long-form
    exercise scene, where a 430px reserve inside a 643px content box
    left a 37px panel and an accent bar of [1, 24, 10, 13] — the
    y1 >= y0 crash in GitHub run 53026603432). Normalise corner order,
    skip boxes too small to see, and clamp the radius to the box.
    """
    radius = kwargs.pop('radius', radius) or 1
    x0, y0, x1, y1 = (float(v) for v in box)
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0
    if x1 - x0 < 2 or y1 - y0 < 2:
        return
    radius = min(int(radius), int((x1 - x0 - 2) // 2),
                 int((y1 - y0 - 2) // 2))
    if radius < 1:
        draw.rectangle([x0, y0, x1, y1], **kwargs)
        return
    draw.rounded_rectangle([x0, y0, x1, y1], radius=radius, **kwargs)


def glass_panel_sprite(width: int, height: int, scale: float,
                       variant: Variant, accent: tuple | None = None,
                       radius: int | None = None,
                       fill_alpha: int = 238) -> Image.Image:
    """Glass-material card base at exact (width, height): vertical
    gradient, diagonal specular sheen, accent rim light on the top
    edge, inner hairline, baked drop shadow bottom-right. Callers draw
    text/markers on top at their existing coordinates (the panel face
    is inset only by the shadow, bottom/right). Pre-rendered once per
    card, so per-frame cost is a single paste."""
    colors = _c(variant)
    accent = accent or colors["cyan"]
    w, h = max(int(width), 4), max(int(height), 4)
    radius = int(28 * scale) if radius is None else radius
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img, "RGBA")
    sx, sy = int(9 * scale) + 2, int(13 * scale) + 2
    _rounded(draw, [sx, sy, w - 1, h - 1], radius, fill=(0, 0, 0, 130))
    face = (1, 1, w - 1 - sx, h - 1 - sy)
    # Gradient face via a 1px column stretched, masked to the radius.
    grad = Image.new("RGBA", (1, max(face[3] - face[1], 2)))
    top_c, bot_c = (30, 30, 38), (10, 10, 15)
    gdraw = ImageDraw.Draw(grad)
    for yy in range(grad.height):
        c = _lerp(top_c, bot_c, yy / max(grad.height - 1, 1))
        gdraw.point((0, yy), fill=_rgba(c, fill_alpha))
    grad = grad.resize((max(face[2] - face[0], 2), grad.height))
    mask = Image.new("L", grad.size, 0)
    _rounded(ImageDraw.Draw(mask), [0, 0, grad.width - 1, grad.height - 1],
             radius, fill=255)
    img.paste(grad, (face[0], face[1]), mask)
    draw = ImageDraw.Draw(img, "RGBA")
    # Diagonal specular sheen across the upper-left of the face.
    sheen = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(sheen, "RGBA")
    sdraw.polygon([(face[0], face[3]), (face[0] + (face[2] - face[0]) * 0.42, face[1]),
                   (face[0] + (face[2] - face[0]) * 0.68, face[1]),
                   (face[0] + (face[2] - face[0]) * 0.20, face[3])],
                  fill=(255, 255, 255, 13))
    # Clip sheen to the face with an offset face mask.
    face_mask = Image.new("L", (w, h), 0)
    _rounded(ImageDraw.Draw(face_mask), list(face), radius, fill=255)
    img.paste(sheen, (0, 0),
              Image.composite(sheen.getchannel("A"),
                              Image.new("L", (w, h), 0), face_mask))
    draw = ImageDraw.Draw(img, "RGBA")
    _rounded(draw, list(face), radius,
             outline=_rgba(colors["panel_edge"], 255),
             width=max(int(2 * scale), 1))
    inset = max(int(3 * scale), 1)
    _rounded(draw, [face[0] + inset, face[1] + inset,
                    face[2] - inset, face[3] - inset],
             max(radius - inset, 2), outline=(255, 255, 255, 20),
             width=1)
    # Rim light: hot top edge fading toward the corners.
    rim_y = face[1] + max(int(2 * scale), 1)
    draw.line([(face[0] + radius, rim_y), (face[2] - radius, rim_y)],
              fill=_rgba(accent, 235), width=max(int(3 * scale), 1))
    img.info["glass_face"] = face
    return img


def header_sprite(spec: FormatSpec, topic: Topic, variant: Variant) -> Image.Image:
    zone = safe_zone(spec)
    scale, margin = zone["scale"], zone["margin"]
    colors = _c(variant)
    height = int(122 * scale) + 8
    img = Image.new("RGBA", (spec.width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img, "RGBA")
    cy = zone["header_cy"]
    logo_r = int(26 * scale)
    cx = margin + logo_r
    draw.ellipse([cx - logo_r, cy - logo_r, cx + logo_r, cy + logo_r],
                 outline=colors["cyan"], width=max(int(5 * scale), 2))
    draw.polygon([(cx - logo_r * 0.35, cy - logo_r * 0.45),
                  (cx - logo_r * 0.35, cy + logo_r * 0.45),
                  (cx + logo_r * 0.55, cy)], fill=colors["cyan"])
    brand_x = cx + logo_r + int(18 * scale)
    brand = fit_single_line(BRAND_NAME, spec.width * 0.45, int(40 * scale),
                            int(24 * scale))
    draw.text((brand_x, cy), BRAND_NAME, font=brand["font"],
              fill=colors["ink"], anchor="lm")
    brand_end = brand_x + brand["width"]
    img.info["brand_end"] = int(brand_end + 24 * scale)
    img.info["chip_x"] = spec.width
    category = topic.category.upper()
    # Shorts: chip stops at the union-safe right edge (clear of the
    # platforms' top-right icons / right rail), not the frame edge.
    chip_right = zone["content"][2] if spec.is_short else spec.width - margin
    max_chip = chip_right - brand_end - int(28 * scale)
    if max_chip > 90 * scale:
        fit = fit_single_line(category, max_chip - int(48 * scale),
                              int(31 * scale), int(22 * scale))
        pad = int(24 * scale)
        chip_w = fit["width"] + pad * 2
        x1 = chip_right
        _rounded(draw, [x1 - chip_w, cy - int(36 * scale), x1, cy + int(36 * scale)],
                 int(36 * scale), fill=(10, 16, 36, 170),
                 outline=colors["panel_edge"], width=max(int(2 * scale), 1))
        draw.text((x1 - pad, cy), category, font=fit["font"],
                  fill=colors["cyan"], anchor="rm")
        img.info["chip_x"] = int(x1 - chip_w - 12 * scale)
    return img


def footer_sprite(spec: FormatSpec, variant: Variant) -> Image.Image:
    if spec.is_short:
        # Dual-platform: the frame bottom is Instagram caption/profile UI
        # and YouTube title/channel UI; both platforms already show the
        # handle there. A burned footer would clash/be covered, so Shorts
        # carry no footer chrome (header lockup + CTA chip carry brand).
        img = Image.new("RGBA", (spec.width, 1), (0, 0, 0, 0))
        img.info["top"] = spec.height - 1
        img.info["handle_end"] = 0
        img.info["tag_x"] = spec.width
        return img
    zone = safe_zone(spec)
    scale, margin = zone["scale"], zone["margin"]
    colors = _c(variant)
    top = zone["footer_y"] - int(34 * scale)
    img = Image.new("RGBA", (spec.width, spec.height - top), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img, "RGBA")
    cy = zone["footer_y"] - top
    size = int(28 * scale)
    while size > 14:
        fnt = font("regular", size)
        if (_text_w(BRAND_HANDLE, fnt) + _text_w("Tech, explained clearly.", fnt)
                + int(60 * scale) <= spec.width - margin * 2):
            break
        size -= 2
    fnt = font("regular", size)
    draw.text((margin, cy), BRAND_HANDLE, font=fnt, fill=colors["muted"], anchor="lm")
    draw.text((spec.width - margin, cy), "Tech, explained clearly.", font=fnt,
              fill=colors["muted"], anchor="rm")
    img.info["top"] = top
    img.info["handle_end"] = int(margin + _text_w(BRAND_HANDLE, fnt) + 24 * scale)
    img.info["tag_x"] = int(spec.width - margin
                            - _text_w("Tech, explained clearly.", fnt) - 24 * scale)
    return img


def accent_bar_sprite(length: int, scale: float, variant: Variant) -> Image.Image:
    colors = _c(variant)
    height = max(int(10 * scale), 4)
    img = Image.new("RGBA", (max(length, 2), height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img, "RGBA")
    steps = 32
    for i in range(steps):
        color = _lerp(colors["cyan"], colors["violet"], i / steps)
        x0 = length * i // steps
        x1 = length * (i + 1) // steps + 1
        draw.rectangle([x0, 0, x1, height], fill=_rgba(color, 255))
    r = height // 2
    draw.ellipse([0, 0, height, height], fill=_rgba(colors["cyan"], 255))
    draw.ellipse([length - height, 0, length, height],
                 fill=_rgba(colors["violet"], 255))
    return img


def _paste_alpha(img: Image.Image, sprite: Image.Image, x: int, y: int,
                 alpha: float) -> None:
    if alpha >= 0.999:
        img.paste(sprite, (int(x), int(y)), sprite)
    elif alpha > 0.01:
        faded = sprite.copy()
        lut = [int(v * alpha) for v in range(256)]
        faded.putalpha(faded.getchannel("A").point(lut))
        img.paste(faded, (int(x), int(y)), faded)


def draw_element(img: Image.Image, el: dict, t: float) -> None:
    """One animated element: slide + fade (+ scale-pop / slam for word
    modes) with ease-out cubic / ease-out back, a motion ghost trailing
    fast entrances, and a depth-scaled parallax float after landing."""
    raw = clamp01((t - el["start"]) / max(el["dur"], 0.01))
    if raw <= 0:
        return
    mode = el.get("mode", "up")
    sprite = el["sprite"]
    if raw >= 1.0:
        # Continuous parallax float after landing — no static holds.
        # Large cards move less (markers/sweeps stay registered);
        # el["depth"] (0 far .. 1 near) scales the float.
        depth = el.get("depth", 0.5)
        amp = (2.0 if sprite.width > 600 else 4.5) * (0.5 + depth)
        phase = (el["x"] + el["y"]) * 0.011 + el["start"]
        fx = math.cos(t * 1.15 + phase) * amp * 0.6
        fy = math.sin(t * 1.45 + phase) * amp
        img.paste(sprite, (int(el["x"] + fx), int(el["y"] + fy)), sprite)
        return
    p = ease_out_cubic(raw)
    dist = el.get("dist", 46)
    dx = dy = 0.0
    if mode == "up":
        dy = (1 - p) * dist
    elif mode == "left":
        dx = -(1 - p) * dist
    elif mode == "right":
        dx = (1 - p) * dist
    if mode in ("word", "pop", "slam"):
        if mode == "slam":
            # Oversize -> settle with a hard ease: the hook word hits
            # the frame like the reference STOP, then breathes.
            pop = ease_out_back(raw, 0.9)
            factor = 1.38 - 0.38 * pop
        else:
            pop = ease_out_back(raw, 1.2 if mode == "word" else 1.5)
            factor = 0.82 + 0.18 * pop
        w = max(int(sprite.width * factor), 2)
        h = max(int(sprite.height * factor), 2)
        scaled = sprite.resize((w, h), Image.BILINEAR)
        x = el["x"] + (sprite.width - w) / 2
        y = el["y"] + (sprite.height - h) / 2 + (1 - p) * dist * 0.55
        if raw < 0.75:  # motion ghost trailing the entrance
            _paste_alpha(img, scaled, int(x), int(y + dist * 0.22),
                         p * 0.28)
        _paste_alpha(img, scaled, int(x), int(y), p if mode != "slam"
                     else clamp01(raw * 3))
    else:
        if raw < 0.8:  # ghost offset opposite the travel direction
            _paste_alpha(img, sprite,
                         int(el["x"] + dx * 1.35), int(el["y"] + dy * 1.35),
                         p * 0.22)
        _paste_alpha(img, sprite, int(el["x"] + dx), int(el["y"] + dy), p)


def glow_text_sprite(text: str, fnt, color: tuple, scale: float,
                     glow_alpha: int = 150) -> Image.Image:
    """Text with a neon glow halo (blurred accent silhouette behind)."""
    pad = int(46 * scale) + 8
    w = int(_text_w(text, fnt)) + pad * 2
    h = int(fnt.size * 1.32) + pad
    sprite = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(glow).text((pad, pad // 2), text, font=fnt,
                              fill=_rgba(color, glow_alpha))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=max(int(16 * scale), 4)))
    sprite.paste(glow, (0, 0), glow)
    sprite.paste(glow, (0, 0), glow)
    draw = ImageDraw.Draw(sprite, "RGBA")
    draw.text((pad + 3, pad // 2 + 4), text, font=fnt, fill=(0, 0, 0, 180))
    draw.text((pad, pad // 2), text, font=fnt, fill=_rgba(color, 255))
    sprite.info["pad"] = pad
    return sprite


# ---------------------------------------------------------------------------
# Kinetic typography

_ACCENT_STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "is", "it",
                "that", "this", "with", "for", "on", "are", "be", "as", "at"}


def _accent_word_indexes(words: list[str]) -> set[int]:
    """Pick up to two accent words: numbers / tech terms / the longest word."""
    scored = []
    for i, word in enumerate(words):
        clean = re.sub(r"[^A-Za-z0-9]", "", word)
        if clean.lower() in _ACCENT_STOP or len(clean) < 4:
            continue
        score = len(clean)
        if any(ch.isdigit() for ch in word):
            score += 30
        if re.search(r"[a-z][A-Z]|[A-Z]{2,}|\.|/", word):
            score += 18
        scored.append((score, i))
    scored.sort(reverse=True)
    return {i for _, i in scored[:2]}


def kinetic_elements(text: str, box: tuple, start_size: int, min_size: int,
                     scale: float, variant: Variant, start: float, span: float,
                     align: str = "left", kind: str = "bold",
                     color: tuple | None = None, accent: bool = True) -> tuple[list[dict], dict]:
    """Words reveal sequentially: slide-up + fade + scale, accent words get
    a highlight sweep. Text auto-fits the box; returns (elements, fit)."""
    colors = _c(variant)
    x0, y0, x1, y1 = box
    # Reserve ~6% width for the widened inter-word gap below so lines
    # still fit the box (tight gaps made words read as joined, e.g.
    # "and queueMicrotask" at preview size).
    fit = fit_text(text, (x1 - x0) * 0.94, y1 - y0, start_size, min_size,
                   kind=kind, line_spacing=1.16)
    fnt, line_h = fit["font"], fit["line_h"]
    pad = int(10 * scale) + 4
    all_words = [w for line in fit["lines"] for w in line.split()]
    accent_idx = _accent_word_indexes(all_words) if accent and len(all_words) > 2 else set()
    elements: list[dict] = []
    word_no = 0
    total = max(len(all_words), 1)
    for li, line in enumerate(fit["lines"]):
        words = line.split()
        widths = [_text_w(w, fnt) for w in words]
        space = max(_text_w(" ", fnt), fit["size"] * 0.42)
        line_w = sum(widths) + space * max(len(words) - 1, 0)
        x = x0 + ((x1 - x0) - line_w) / 2 if align == "center" else x0
        y = y0 + li * line_h
        for word, w in zip(words, widths):
            is_accent = word_no in accent_idx
            sprite = Image.new("RGBA", (int(w) + pad * 2, line_h + pad),
                               (0, 0, 0, 0))
            fill = colors["cyan"] if is_accent else (color or colors["ink"])
            if is_accent:
                # Baked neon halo so accent words glow like the
                # reference key phrases (pre-rendered, zero frame cost).
                glow = Image.new("RGBA", sprite.size, (0, 0, 0, 0))
                ImageDraw.Draw(glow).text((pad, pad // 2), word, font=fnt,
                                          fill=_rgba(fill, 165))
                glow = glow.filter(ImageFilter.GaussianBlur(
                    radius=max(int(9 * scale), 3)))
                sprite.paste(glow, (0, 0), glow)
                sprite.paste(glow, (0, 0), glow)
            sdraw = ImageDraw.Draw(sprite, "RGBA")
            sdraw.text((pad + 2, pad // 2 + 3), word, font=fnt,
                       fill=(0, 0, 0, 150))
            sdraw.text((pad, pad // 2), word, font=fnt, fill=_rgba(fill, 255))
            elements.append({
                "sprite": sprite, "x": x - pad, "y": y - pad // 2,
                "start": start + span * word_no / total, "dur": 0.5,
                "mode": "word", "dist": int(40 * scale),
                "accent": is_accent, "word_w": w, "word_h": fit["size"],
                "word_x": x, "word_y": y,
            })
            x += w + space
            word_no += 1
    return elements, fit


def draw_accent_sweeps(img: Image.Image, elements: list[dict], t: float,
                       variant: Variant, scale: float) -> None:
    """Highlight pill sweeps in behind accent words just after they land."""
    colors = _c(variant)
    draw = ImageDraw.Draw(img, "RGBA")
    for el in elements:
        if not el.get("accent"):
            continue
        p = ease_out_cubic(clamp01((t - el["start"] - 0.38) / 0.45))
        if p <= 0:
            continue
        pad_x, pad_y = int(12 * scale), int(6 * scale)
        x0 = el["word_x"] - pad_x
        x1 = el["word_x"] + el["word_w"] * p + pad_x
        y0 = el["word_y"] + el["word_h"] * 1.04
        y1 = y0 + max(int(9 * scale), 4)
        _rounded(draw, [x0, y0, x1, y1], int(5 * scale),
                 fill=_rgba(colors["violet"], int(185 + 70 * (0.5 + 0.5 * math.sin(t * 3.2)))))
        if p >= 1.0:
            # Glow head re-traces the underline each beat cycle, so
            # settled headings keep a travelling accent event.
            head_f = (t % 2.8) / 2.8
            hx = x0 + (el["word_w"] + pad_x * 2) * head_f
            r = max(int(11 * scale), 4)
            draw.ellipse([hx - r, (y0 + y1) / 2 - r,
                          hx + r, (y0 + y1) / 2 + r],
                         fill=_rgba(colors["cyan"], 70))
            r2 = max(int(5 * scale), 2)
            draw.ellipse([hx - r2, (y0 + y1) / 2 - r2,
                          hx + r2, (y0 + y1) / 2 + r2],
                         fill=(255, 255, 255, 220))


# ---------------------------------------------------------------------------
# Bullets / checklist cards (full text, auto-fit, no truncation)

def layout_bullets(bullets, box: tuple, scale: float, check: bool = False,
                   start_size: int | None = None, fill: bool = True) -> list[dict]:
    """Lay out bullet cards inside box. Font shrinks until every bullet's
    full text fits; cards then stretch to fill the box evenly."""
    items = [complete_label(b) for b in bullets if str(b).strip()]
    if not items:
        return []
    x0, y0, x1, y1 = box
    box_w, box_h = x1 - x0, y1 - y0
    gap = int(18 * scale)
    text_w = box_w - int(176 * scale)  # 108 left marker + 68 right pad
    size = start_size or int(44 * scale)
    while True:
        fnt = font("regular", size)
        line_h = int(size * 1.32) + 2
        laid = []
        for item in items:
            lines = wrap(None, item, fnt, text_w)
            card_h = max(int(52 * scale),
                         min(int(84 * scale),
                             len(lines) * line_h + int(40 * scale)))
            laid.append({"text": item, "lines": lines, "font_size": size,
                         "text_w": text_w, "text_x": int(108 * scale),
                         "line_h": line_h, "h": card_h})
        total = sum(c["h"] for c in laid) + gap * (len(laid) - 1)
        if total <= box_h or size <= 14:
            break
        size -= 3 if size > 30 * scale else 2
        size = max(size, 14)
    if total > box_h and laid:
        shrink = box_h / total
        for card in laid:
            card["h"] = max(int(44 * scale), card["h"] * shrink)
    elif fill and total < box_h and laid:
        extra = (box_h - total) / len(laid)
        for card in laid:
            card["h"] += extra
    y = y0
    for i, card in enumerate(laid):
        card.update({"x": x0, "y": y, "w": box_w, "index": i, "check": check})
        y += card["h"] + gap
    return laid


def bullet_card_sprite(card: dict, scale: float, variant: Variant) -> Image.Image:
    colors = _c(variant)
    w, h = int(card["w"]), int(card["h"])
    accent = colors["cyan"] if card["index"] % 2 == 0 else colors["violet"]
    img = glass_panel_sprite(w, h, scale, variant, accent=accent,
                             radius=int(26 * scale))
    draw = ImageDraw.Draw(img, "RGBA")
    _rounded(draw, [1, int(18 * scale), int(9 * scale), h - int(18 * scale)],
                           radius=int(4 * scale), fill=_rgba(accent, 255))
    # Marker ring (check / number / dot drawn dynamically, animated).
    cx, cy, r = int(58 * scale), h // 2, int(24 * scale)
    draw.ellipse([cx - r, cy - r, cx + r, cy + r],
                 outline=_rgba(colors["green"] if card["check"] else accent, 255),
                 width=max(int(3 * scale), 2))
    card["marker"] = (cx, cy, r)
    fnt = font("regular", card["font_size"])
    text_h = len(card["lines"]) * card["line_h"]
    ty = (h - text_h) / 2
    for line in card["lines"]:
        draw.text((int(108 * scale), ty), line, font=fnt,
                  fill=_rgba(colors["ink"], 255))
        ty += card["line_h"]
    return img


def draw_bullet_marker(img: Image.Image, card: dict, scale: float,
                       variant: Variant, p: float, numbered: bool) -> None:
    """Checkmark draws on / number pops / dot scales in, p in [0, 1]."""
    if p <= 0:
        return
    colors = _c(variant)
    draw = ImageDraw.Draw(img, "RGBA")
    cx = card["x"] + card["marker"][0]
    cy = card["y"] + card["marker"][1]
    r = card["marker"][2]
    if card["check"]:
        # Two-segment check drawn proportionally to p.
        pts = [(cx - r * 0.45, cy + r * 0.02), (cx - r * 0.12, cy + r * 0.42),
               (cx + r * 0.52, cy - r * 0.45)]
        seg1 = math.dist(pts[0], pts[1])
        seg2 = math.dist(pts[1], pts[2])
        travelled = ease_out_cubic(p) * (seg1 + seg2)
        width = max(int(5 * scale), 2)
        if travelled <= seg1:
            f = travelled / seg1
            end = (pts[0][0] + (pts[1][0] - pts[0][0]) * f,
                   pts[0][1] + (pts[1][1] - pts[0][1]) * f)
            draw.line([pts[0], end], fill=_rgba(colors["green"], 255), width=width)
        else:
            f = (travelled - seg1) / seg2
            end = (pts[1][0] + (pts[2][0] - pts[1][0]) * f,
                   pts[1][1] + (pts[2][1] - pts[1][1]) * f)
            draw.line([pts[0], pts[1], end], fill=_rgba(colors["green"], 255),
                      width=width)
    elif numbered:
        fnt = font("bold", int(30 * scale * (0.6 + 0.4 * ease_out_back(p))))
        draw.text((cx, cy), str(card["index"] + 1), font=fnt,
                  fill=_rgba(colors["cyan"], int(255 * clamp01(p))), anchor="mm")
    else:
        rr = r * 0.42 * ease_out_back(p)
        draw.ellipse([cx - rr, cy - rr, cx + rr, cy + rr],
                     fill=_rgba(colors["cyan"], 255))


def draw_pitfall_x(img: Image.Image, card: dict, scale: float, p: float) -> None:
    """Red X draws on in the marker ring + red strikethrough grows across
    the card (reference: bad code struck through with a red X)."""
    if p <= 0:
        return
    draw = ImageDraw.Draw(img, "RGBA")
    red = (255, 64, 64)
    cx = card["x"] + card["marker"][0]
    cy = card["y"] + card["marker"][1]
    r = card["marker"][2] * 0.62
    width = max(int(7 * scale), 3)
    first = clamp01(p * 2)
    second = clamp01(p * 2 - 1)
    if first > 0:
        draw.line([(cx - r, cy - r),
                   (cx - r + 2 * r * first, cy - r + 2 * r * first)],
                  fill=_rgba(red, 255), width=width)
    if second > 0:
        draw.line([(cx + r, cy - r),
                   (cx + r - 2 * r * second, cy - r + 2 * r * second)],
                  fill=_rgba(red, 255), width=width)
    strike = ease_out_cubic(clamp01((p - 0.35) / 0.65))
    if strike > 0:
        sx0 = card["x"] + int(96 * scale)
        sx1 = sx0 + (card["x"] + card["w"] - int(36 * scale) - sx0) * strike
        sy = card["y"] + card["h"] / 2
        draw.line([(sx0, sy), (sx1, sy)], fill=_rgba(red, 190),
                  width=max(int(5 * scale), 2))


# ---------------------------------------------------------------------------
# Diagram: boxes pop in sequence, arrows grow, flow dot travels

def layout_diagram(items, box: tuple, scale: float,
                   horizontal: bool) -> tuple[list[dict], list[dict]]:
    labels = [str(b).strip() for b in items if str(b).strip()] or \
        ["Input", "Mechanism", "Output"]
    labels = labels[:6]
    x0, y0, x1, y1 = box
    n = len(labels)
    gap = int((88 if horizontal else 60) * scale)
    boxes, arrows = [], []
    if horizontal:
        box_w = (x1 - x0 - gap * (n - 1)) / n
        box_h = min((y1 - y0) * 0.62, 330 * scale)
        y = y0 + ((y1 - y0) - box_h) / 2
        for i, label in enumerate(labels):
            bx = x0 + i * (box_w + gap)
            boxes.append({"label": label, "x": bx, "y": y, "w": box_w,
                          "h": box_h, "index": i})
            if i < n - 1:
                arrows.append({"x0": bx + box_w + 6 * scale, "y0": y + box_h / 2,
                               "x1": bx + box_w + gap - 6 * scale,
                               "y1": y + box_h / 2, "vertical": False})
    else:
        box_h = (y1 - y0 - gap * (n - 1)) / n
        box_w = min(x1 - x0, 860 * scale)
        x = x0 + ((x1 - x0) - box_w) / 2
        for i, label in enumerate(labels):
            by = y0 + i * (box_h + gap)
            boxes.append({"label": label, "x": x, "y": by, "w": box_w,
                          "h": box_h, "index": i})
            if i < n - 1:
                arrows.append({"x0": x + box_w / 2, "y0": by + box_h + 4 * scale,
                               "x1": x + box_w / 2,
                               "y1": by + box_h + gap - 4 * scale,
                               "vertical": True})
    return boxes, arrows


def diagram_box_sprite(box: dict, scale: float, variant: Variant) -> Image.Image:
    colors = _c(variant)
    w, h = int(box["w"]), int(box["h"])
    accent = colors["cyan"] if box["index"] % 2 == 0 else colors["violet"]
    img = glass_panel_sprite(w, h, scale, variant, accent=accent,
                             radius=int(28 * scale))
    draw = ImageDraw.Draw(img, "RGBA")
    _rounded(draw, [2, 2, w - 12, h - 16], int(28 * scale),
             outline=_rgba(accent, 200), width=max(int(3 * scale), 2))
    _rounded(draw, [int(24 * scale), 2, w - int(24 * scale),
                            int(12 * scale)], radius=int(5 * scale),
                           fill=_rgba(accent, 255))
    # Step number chip.
    r = int(23 * scale)
    cx, cy = int(46 * scale), int(52 * scale)
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=_rgba(accent, 255))
    draw.text((cx, cy), str(box["index"] + 1),
              font=font("bold", int(28 * scale)), fill=(8, 12, 26, 255),
              anchor="mm")
    fit = fit_text(box["label"], w - int(64 * scale), h - int(110 * scale),
                   int(42 * scale), int(22 * scale), line_spacing=1.15)
    ty = (h - fit["height"]) / 2 + int(18 * scale)
    for line in fit["lines"]:
        draw.text((w / 2, ty), line, font=fit["font"],
                  fill=_rgba(colors["ink"], 255), anchor="ma")
        ty += fit["line_h"]
    return img


def draw_arrow(img: Image.Image, arrow: dict, scale: float, variant: Variant,
               p: float, t: float) -> None:
    """Arrow line grows with p; once complete a flow dot travels along it."""
    if p <= 0:
        return
    colors = _c(variant)
    draw = ImageDraw.Draw(img, "RGBA")
    grow = ease_out_cubic(p)
    ex = arrow["x0"] + (arrow["x1"] - arrow["x0"]) * grow
    ey = arrow["y0"] + (arrow["y1"] - arrow["y0"]) * grow
    width = max(int(6 * scale), 2)
    draw.line([(arrow["x0"], arrow["y0"]), (ex, ey)],
              fill=_rgba(colors["cyan"], 255), width=width)
    head = int(20 * scale) * clamp01((p - 0.65) / 0.35)
    if head > 2:
        if arrow["vertical"]:
            draw.polygon([(ex - head * 0.7, ey - head), (ex + head * 0.7, ey - head),
                          (ex, ey)], fill=_rgba(colors["cyan"], 255))
        else:
            draw.polygon([(ex - head, ey - head * 0.7), (ex - head, ey + head * 0.7),
                          (ex, ey)], fill=_rgba(colors["cyan"], 255))
    if p >= 1.0:  # travelling flow dot, looping
        f = (t * 0.55) % 1.0
        dx = arrow["x0"] + (arrow["x1"] - arrow["x0"]) * f
        dy = arrow["y0"] + (arrow["y1"] - arrow["y0"]) * f
        r = int(9 * scale)
        draw.ellipse([dx - r * 2, dy - r * 2, dx + r * 2, dy + r * 2],
                     fill=_rgba(colors["cyan"], 60))
        draw.ellipse([dx - r, dy - r, dx + r, dy + r],
                     fill=_rgba((255, 255, 255), 235))


# ---------------------------------------------------------------------------
# Code: line-by-line reveal, highlight sweep, dimmed history, cursor

_KEYWORDS = {"const", "let", "var", "function", "return", "if", "else", "for",
             "while", "await", "async", "new", "class", "extends", "import",
             "from", "export", "try", "catch", "throw", "typeof", "instanceof",
             "of", "in", "switch", "case", "break", "default", "this", "null",
             "undefined", "true", "false", "interface", "type", "enum",
             "SELECT", "FROM", "WHERE", "JOIN", "GROUP", "ORDER", "BY",
             "LIMIT", "INSERT", "UPDATE", "DELETE", "CREATE", "TABLE", "def",
             "print", "None", "True", "False"}
_TOKEN_RE = re.compile(
    r"(//.*$|#.*$)|('(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|`(?:[^`\\]|\\.)*`)"
    r"|\b(\d+(?:\.\d+)?)\b|([A-Za-z_$][\w$]*)"
    r"|([-+*/%=<>!&|]+)", re.MULTILINE)


def _code_line_sprite(line: str, number: int, width: int, fnt, line_h: int,
                      scale: float, variant: Variant) -> Image.Image:
    colors = _c(variant)
    img = Image.new("RGBA", (width, line_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img, "RGBA")
    draw.text((int(24 * scale), line_h / 2), f"{number:>2}" if number else "",
              font=font("mono", max(int(fnt.size * 0.78), 10)),
              fill=(96, 112, 150, 255), anchor="lm")
    x = int(78 * scale)
    pos = 0
    for match in _TOKEN_RE.finditer(line):
        if match.start() > pos:
            segment = line[pos:match.start()]
            draw.text((x, line_h / 2), segment, font=fnt,
                      fill=(198, 210, 235, 255), anchor="lm")
            x += _text_w(segment, fnt)
        token = match.group(0)
        if match.group(1):
            color = (112, 128, 158)
        elif match.group(2):
            color = colors["green"]
        elif match.group(3):
            color = colors["amber"]
        elif match.group(5):
            # Operators (minus above all) in bright amber: a thin grey
            # hyphen in "balance - 100" read as missing at phone size.
            color = colors["amber"]
        elif token in _KEYWORDS:
            color = colors["pink"]
        elif line[match.end():match.end() + 1] == "(":
            color = colors["cyan"]
        else:
            color = (228, 236, 252)
        draw.text((x, line_h / 2), token, font=fnt, fill=_rgba(color, 255),
                  anchor="lm")
        if token.strip("-") == "" and token:
            # Double-strike minus signs so they survive downscaling.
            draw.text((x, line_h / 2 + max(int(scale), 1)), token,
                      font=fnt, fill=_rgba(color, 255), anchor="lm")
        x += _text_w(token, fnt)
        pos = match.end()
    if pos < len(line):
        draw.text((x, line_h / 2), line[pos:], font=fnt,
                  fill=(198, 210, 235, 255), anchor="lm")
    img.info["text_end_x"] = int(x)
    return img.crop((0, 0, min(int(x) + 18, width), line_h))


def prepare_code(code: str, box: tuple, scale: float,
                 variant: Variant, filename: str = "main.js",
                 line_offset: int = 0) -> dict:
    """Panel + per-line sprites. Font shrinks so every line fits the panel
    width and height; over-long lines wrap with a continuation indent."""
    colors = _c(variant)
    x0, y0, x1, y1 = box
    w, h = int(x1 - x0), int(y1 - y0)
    raw_lines = [ln.expandtabs(2)
                 for ln in code.strip("\n").splitlines()] or ["// code"]
    chrome_h = int(84 * scale)
    # Text geometry inside the panel: line sprites are pasted at
    # x0 + 12*scale and glyphs start 78*scale into the sprite, so text
    # starts 90*scale from the panel's left edge. Reserve a real right
    # pad (48*scale) for the typing cursor + panel border: the previous
    # fit (inner width w-120) let a line end ~30px from the panel edge,
    # and the entrance slide + cursor then clipped its last characters
    # (observed: "ORDER BY ... id DES|" cut at the editor-card edge).
    text_offset = int(90 * scale)
    right_pad = int(48 * scale)
    inner_w = w - text_offset - right_pad
    inner_h = h - chrome_h - int(36 * scale)
    size = int(40 * scale)
    # First pass: shrink until the longest line fits unwrapped (down to a
    # readable floor); only then allow wrapping. Measure real glyph
    # widths, not len * char width.
    while size > int(26 * scale):
        fnt = font("mono", size)
        if max((_text_w(ln, fnt) for ln in raw_lines), default=0) <= inner_w:
            break
        size -= 2
    wrapped = []
    while True:
        fnt = font("mono", size)
        char_w = _text_w("M", fnt)
        max_chars = max(int(inner_w / max(char_w, 1)), 12)
        wrapped: list[tuple[int, str]] = []
        for i, line in enumerate(raw_lines):
            if len(line) <= max_chars:
                wrapped.append((i + 1 + line_offset, line))
            else:
                indent = line[:len(line) - len(line.lstrip())]
                rest = line
                first = True
                while len(rest) > max_chars:
                    cut = rest.rfind(" ", 0, max_chars)
                    cut = cut if cut > max_chars * 0.5 else max_chars
                    wrapped.append((i + 1 + line_offset if first else 0, rest[:cut]))
                    rest = indent + "  " + rest[cut:].lstrip()
                    first = False
                wrapped.append((i + 1 + line_offset if first else 0, rest))
        line_h = int(size * 1.5)
        # Every wrapped line must also fit by measured width (a long
        # unbreakable token can pass the char count yet overflow).
        fits_w = all(_text_w(text, fnt) <= inner_w for _n, text in wrapped)
        if (len(wrapped) * line_h <= inner_h and fits_w) or size <= 12:
            break
        size -= 2
    fnt = font("mono", size)
    line_h = int(size * 1.5)
    # Distribute spare height into line spacing (capped) so few-line
    # snippets still fill the panel gracefully.
    if wrapped and len(wrapped) * line_h < inner_h:
        line_h = min(int(inner_h / len(wrapped)), int(size * 2.1))
    # Panel hugs the code (no cavernous empty box), centered in its area.
    panel_h = min(h, chrome_h + len(wrapped) * line_h + int(40 * scale))
    y0 = y0 + (h - panel_h) // 2
    h = panel_h
    panel = glass_panel_sprite(w, h, scale, variant,
                               radius=int(28 * scale), fill_alpha=246)
    draw = ImageDraw.Draw(panel, "RGBA")
    for i, color in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
        cx = int((44 + i * 44) * scale)
        cy = int(42 * scale)
        r = int(13 * scale)
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=_rgba(color, 255))
    # Editor filename tab (reference: naming.js / api.js tabs).
    tab_fit = fit_single_line(filename, w * 0.42, int(27 * scale), int(19 * scale),
                              kind="mono")
    tab_w = int(tab_fit["width"] + int(110 * scale))
    tab_x = int(190 * scale)
    _rounded(draw, [tab_x, int(14 * scale), tab_x + tab_w, int(70 * scale)],
             int(14 * scale), fill=(26, 26, 32, 255),
             outline=_rgba(colors["cyan"], 200), width=max(int(2 * scale), 1))
    draw.text((tab_x + int(24 * scale), int(42 * scale)), "</>",
              font=font("mono_bold", int(25 * scale)),
              fill=_rgba(colors["cyan"], 255), anchor="lm")
    draw.text((tab_x + int(88 * scale), int(42 * scale)), filename,
              font=tab_fit["font"], fill=(240, 240, 235, 255), anchor="lm")
    draw.text((w - int(36 * scale), int(42 * scale)), "● ● ●",
              font=font("bold", int(20 * scale)),
              fill=_rgba(colors["muted"], 160), anchor="rm")
    lines = []
    ly = y0 + chrome_h
    for number, text in wrapped:
        sprite = _code_line_sprite(text, number, w - int(24 * scale), fnt,
                                   line_h, scale, variant)
        dim = sprite.copy()
        dim.putalpha(dim.getchannel("A").point([int(v * 0.80) for v in range(256)]))
        lines.append({"sprite": sprite, "dim": dim, "x": x0 + int(12 * scale),
                      "y": ly, "h": line_h, "text": text,
                      "text_end_x": x0 + int(12 * scale) + sprite.info["text_end_x"]})
        ly += line_h
    # Floor reflection: flipped, faded panel foot (reference cards sit
    # on a reflective dark floor). Pre-rendered; pasted when space.
    refl_h = max(int(h * 0.16), 8)
    reflection = panel.crop((0, h - refl_h, w, h)).transpose(
        Image.FLIP_TOP_BOTTOM)
    fade = Image.new("L", (1, refl_h))
    for yy in range(refl_h):
        fade.putpixel((0, yy), int(72 * (1 - yy / refl_h) ** 1.6))
    reflection.putalpha(Image.composite(
        fade.resize((w, refl_h)), Image.new("L", (w, refl_h), 0),
        reflection.getchannel("A").point(lambda a: 255 if a > 24 else 0)))
    reflection = reflection.filter(ImageFilter.GaussianBlur(
        radius=max(int(3 * scale), 1)))
    return {"panel": panel, "panel_x": x0, "panel_y": y0, "panel_h": h,
            "lines": lines, "inner_w": inner_w, "right_pad": right_pad,
            "font_size": size, "line_h": line_h, "box": box,
            "reflection": reflection}


# ---------------------------------------------------------------------------
# Animated counters / stat bars

_STAT_RE = re.compile(
    r"(?<![\w/])(\d+(?:\.\d+)?)\s*(%|ms|seconds?|secs?|s\b|x\b|k\b|M\b|B\b|\+)?",
    re.IGNORECASE)


def extract_stat(text: str) -> dict | None:
    """First meaningful number in scene text (skips years and '1 / 3')."""
    best = None
    for match in _STAT_RE.finditer(text or ""):
        value = float(match.group(1))
        suffix = (match.group(2) or "").strip()
        if 1900 <= value <= 2099 and not suffix:
            continue  # a year, not a stat
        if value < 2 and not suffix:
            continue
        if value == 0:
            continue  # "0 ms" is a trap, not a stat worth counting
        if text[:match.start()].rstrip().endswith("/") or \
                text[match.end():].lstrip().startswith("/"):
            continue  # part of a fraction like "1 / 3"
        tail = text[match.end():].strip(" .,:;")
        label_words = tail.split()[:4]
        while label_words and label_words[-1].strip(".,:;").lower() in _ACCENT_STOP:
            label_words.pop()
        label = " ".join(label_words).strip(" .,:;")
        candidate = {"value": value, "suffix": suffix, "label": label,
                     "raw": match.group(0).strip(),
                     "decimals": 1 if "." in match.group(1) else 0}
        if suffix:  # unit stats win immediately
            return candidate
        best = best or candidate
    return best


def count_up_value(stat: dict, p: float) -> float:
    return stat["value"] * ease_out_cubic(p)


_STAT_FIT_CACHE: dict = {}


def draw_stat(img: Image.Image, stat: dict, box: tuple, scale: float,
              variant: Variant, p: float) -> None:
    """Count-up number + label + bar with glowing head. p = reveal 0..1."""
    if p <= 0:
        return
    colors = _c(variant)
    draw = ImageDraw.Draw(img, "RGBA")
    x0, y0, x1, y1 = box
    alpha = int(255 * clamp01(p * 2))
    value = count_up_value(stat, p)
    text = f"{value:,.{stat['decimals']}f}{stat['suffix']}"
    cache_key = (stat["value"], stat["suffix"], stat["label"], x1 - x0, scale)
    cached = _STAT_FIT_CACHE.get(cache_key)
    if cached is None:
        final_text = f"{stat['value']:,.{stat['decimals']}f}{stat['suffix']}"
        fit = fit_single_line(final_text, (x1 - x0) * 0.52, int(92 * scale),
                              int(40 * scale))
        label_fit = fit_text(stat["label"], (x1 - x0) * 0.44,
                             int(110 * scale), int(36 * scale),
                             int(22 * scale), kind="regular",
                             line_spacing=1.15) if stat["label"] else None
        cached = (fit, label_fit)
        if len(_STAT_FIT_CACHE) > 64:
            _STAT_FIT_CACHE.clear()
        _STAT_FIT_CACHE[cache_key] = cached
    fit, label_fit = cached
    slide = int((1 - ease_out_cubic(p)) * 30 * scale)
    draw.text((x0, y0 + slide), text, font=fit["font"],
              fill=_rgba(colors["cyan"], alpha))
    if stat["label"] and label_fit:
        ly = y0 + int(14 * scale) + slide
        for line in label_fit["lines"][:3]:
            draw.text((x0 + (x1 - x0) * 0.55, ly), line, font=label_fit["font"],
                      fill=_rgba(colors["muted"], alpha))
            ly += label_fit["line_h"]
    bar_y = y1 - int(26 * scale)
    bar_h = max(int(14 * scale), 6)
    _rounded(draw, [x0, bar_y, x1, bar_y + bar_h], bar_h // 2,
             fill=(32, 44, 84, alpha))
    fill_frac = (value / 100.0 if stat["suffix"] == "%"
                 else ease_out_cubic(p))
    fill_w = (x1 - x0) * clamp01(fill_frac)
    if fill_w > bar_h:
        steps = 24
        for i in range(steps):
            sx0 = x0 + fill_w * i / steps
            sx1 = x0 + fill_w * (i + 1) / steps + 1
            draw.rectangle([sx0, bar_y, sx1, bar_y + bar_h],
                           fill=_rgba(_lerp(colors["cyan"], colors["violet"],
                                            i / steps), alpha))
        head_x, head_y = x0 + fill_w, bar_y + bar_h / 2
        for r, a in ((int(26 * scale), 55), (int(15 * scale), 110)):
            draw.ellipse([head_x - r, head_y - r, head_x + r, head_y + r],
                         fill=_rgba(colors["cyan"], int(a * alpha / 255)))
        r = int(9 * scale)
        draw.ellipse([head_x - r, head_y - r, head_x + r, head_y + r],
                     fill=(255, 255, 255, alpha))


# ---------------------------------------------------------------------------
# Caption pill: semi-transparent, above footer, karaoke word highlight

_CAPTION_CACHE: dict = {}


def caption_layout(spec: FormatSpec, text: str, scale: float,
                   variant: Variant | None = None) -> dict:
    """Measured caption pill geometry; font shrinks so the phrase fits at
    most two lines inside the pill.

    Shorts (dual-platform): pill spans the union-safe width (left margin
    to 80% width, clear of both right rails) and its bottom edge is
    pinned at 76.5% height, above Instagram's bottom caption/profile
    zone (78%) and YouTube's bottom title zone. Long-form: symmetric 8%
    margins, bottom edge at 90% height.
    """
    v = _resolve(variant)
    key = (spec.width, spec.height, text, round(scale, 3), v.palette.accent)
    cached = _CAPTION_CACHE.get(key)
    if cached is not None:
        return cached
    zone = safe_zone(spec)
    max_pill_w = zone["caption_right"] - zone["caption_left"]
    pad_x = int(32 * scale)
    # Large bold karaoke, but not a full-width wall (sample22: caption
    # + card + title crowded the frame). Slightly smaller start size
    # and a pill that hugs the phrase inside the safe zone.
    start = int((60 if spec.is_short else 46) * scale)
    fit = fit_text(text, (max_pill_w - pad_x * 2) * 0.95, int(200 * scale), start,
                   int((36 if spec.is_short else 30) * scale), line_spacing=1.22, max_lines=2)
    line_h = fit["line_h"]
    pill_h = line_h * len(fit["lines"]) + int(34 * scale)
    pill_w = int(min(max(fit["width"] + pad_x * 2, 340 * scale), max_pill_w))
    if spec.is_short:
        # Centre inside the union-safe caption span (never the frame:
        # the right rail starts at 82% width).
        x = zone["caption_left"] + (max_pill_w - pill_w) // 2
    else:
        x = (spec.width - pill_w) // 2
    bottom = zone["caption_bottom"]
    y = bottom - pill_h
    # Word positions per line (centered), for karaoke highlighting.
    fnt = fit["font"]
    space = max(_text_w(" ", fnt), fit["size"] * 0.42)
    lines_words = []
    word_index = 0
    for li, line in enumerate(fit["lines"]):
        words = line.split()
        widths = [_text_w(w, fnt) for w in words]
        line_w = sum(widths) + space * max(len(words) - 1, 0)
        wx = x + (pill_w - line_w) / 2
        wy = y + int(17 * scale) + li * line_h
        placed = []
        for word, w in zip(words, widths):
            placed.append({"word": word, "x": wx, "y": wy, "w": w,
                           "index": word_index})
            wx += w + space
            word_index += 1
        lines_words.append(placed)
    layout = {"x": x, "y": y, "w": pill_w, "h": pill_h, "bottom": bottom,
              "font": fnt, "font_size": fit["size"], "lines": fit["lines"],
              "words": [w for line in lines_words for w in line],
              "accent": _c(v)["cyan"]}
    if len(_CAPTION_CACHE) > 256:
        _CAPTION_CACHE.clear()
    _CAPTION_CACHE[key] = layout
    return layout


def caption_bounds(spec: FormatSpec, text: str, scale: float,
                   variant: Variant | None = None) -> tuple[int, int, int, int]:
    lay = caption_layout(spec, text, scale, variant)
    return lay["x"], lay["y"], lay["w"], lay["h"]


def _draw_caption_on(draw, lay: dict, scale: float, progress: float,
                     alpha: int = 255) -> None:
    x, y, w, h = lay["x"], lay["y"], lay["w"], lay["h"]
    _rounded(draw, [x, y, x + w - 1, y + h - 1], int(30 * scale),
             fill=(2, 2, 4, int(208 * alpha / 255)),
             outline=_rgba(lay["accent"], int(220 * alpha / 255)),
             width=max(int(3 * scale), 1))
    # Weighted by spoken word length so long words hold the highlight
    # longer (equal slices made karaoke run ahead then lag).
    weights = [2.2 + len(re.sub(r"[^A-Za-z0-9]", "", w["word"])) * 0.62
               for w in lay["words"]]
    total_w = sum(weights) or 1.0
    spoken_w = clamp01(progress) * total_w
    bounds, acc = [], 0.0
    for wgt in weights:
        bounds.append((acc, acc + wgt))
        acc += wgt
    current_i = next((i for i, (a, b) in enumerate(bounds)
                      if a <= spoken_w < b), len(bounds) - 1)
    for word in lay["words"]:
        i = word["index"]
        if i < current_i or progress >= 1.0:
            fill = (255, 255, 255, alpha)
        elif i == current_i:
            fill = _rgba(lay["accent"], alpha)
        else:
            fill = (205, 216, 240, int(alpha * 0.92))
        current = i == current_i and progress < 1.0
        draw.text((word["x"], word["y"]), word["word"], font=lay["font"],
                  fill=fill,
                  stroke_width=max(int(2 * scale), 1) if current else 0,
                  stroke_fill=(2, 2, 4, alpha))
        if current:
            a, b = bounds[i]
            frac = (spoken_w - a) / max(b - a, 0.01)
            uy = word["y"] + lay["font_size"] * 1.08
            underline_w = max(word["w"] * frac, 10 * scale)
            _rounded(draw, 
                [word["x"], uy, word["x"] + underline_w,
                 uy + max(int(6 * scale), 3)],
                radius=max(int(3 * scale), 1),
                fill=_rgba(lay["accent"], alpha))


def draw_caption_animated(img: Image.Image, spec: FormatSpec, text: str,
                          progress: float, scale: float,
                          variant: Variant | None = None,
                          age: float = 9.0) -> tuple[int, int, int, int] | None:
    """Karaoke caption pill; slides up + fades in over its first 0.08s
    (a 0.2s entrance read as caption lag against the voice)."""
    if not text:
        return None
    lay = caption_layout(spec, text, scale, variant)
    if age < 0.08:
        p = ease_out_cubic(clamp01(age / 0.08))
        rise = int((1 - p) * 26 * scale)
        overlay = Image.new("RGBA", (lay["w"], lay["h"]), (0, 0, 0, 0))
        odraw = ImageDraw.Draw(overlay, "RGBA")
        shifted = dict(lay, x=0, y=0,
                       words=[dict(w, x=w["x"] - lay["x"],
                                   y=w["y"] - lay["y"]) for w in lay["words"]])
        _draw_caption_on(odraw, shifted, scale, progress, int(255 * p))
        img.paste(overlay, (lay["x"], lay["y"] + rise), overlay)
    else:
        draw = ImageDraw.Draw(img, "RGBA")
        _draw_caption_on(draw, lay, scale, progress)
    return lay["x"], lay["y"], lay["w"], lay["h"]


def caption_overlay(spec: FormatSpec, text: str, scale: float,
                    variant: Variant | None = None):
    """Caption pill as a cropped RGBA overlay + paste position (cacheable)."""
    if not text:
        return None
    lay = caption_layout(spec, text, scale, variant)
    overlay = Image.new("RGBA", (lay["w"], lay["h"]), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")
    shifted = dict(lay, x=0, y=0,
                   words=[dict(w, x=w["x"] - lay["x"], y=w["y"] - lay["y"])
                          for w in lay["words"]])
    _draw_caption_on(draw, shifted, scale, 1.0)
    return overlay, (lay["x"], lay["y"])


def draw_caption(draw: ImageDraw.ImageDraw, spec: FormatSpec, text: str,
                 scale: float) -> None:
    """Burned caption pill in the safe zone (legacy helper)."""
    result = caption_overlay(spec, text, scale)
    if result is None:
        return
    overlay, (x, y) = result
    draw._image.paste(overlay, (x, y), overlay)  # noqa: SLF001


# ---------------------------------------------------------------------------
# Progress bar with glowing head

def progress_strip_height(spec: FormatSpec) -> int:
    """Progress strip height in master pixels (8 design units).

    Bare 8px rendered at half its intended relative size on the 4K
    master; through spec_scale it is 16px at 4K, 8px at preview.
    """
    return max(int(8 * spec_scale(spec)), 2)


def progress_strip(spec: FormatSpec, variant: Variant | None = None) -> Image.Image:
    """Full-width progress fill, pre-rendered once per video."""
    v = _resolve(variant)
    colors = _c(v)
    height = progress_strip_height(spec)
    gap = max(int(6 * spec_scale(spec)), 1)
    strip = Image.new("RGB", (spec.width, height), colors["cyan"])
    draw = ImageDraw.Draw(strip)
    if v.progress_style == "segmented":
        segment = max(spec.width // 24, 24)
        x, i = 0, 0
        while x < spec.width:
            color = colors["cyan"] if i % 2 == 0 else colors["violet"]
            draw.rectangle([x, 0, min(x + segment - gap, spec.width), height],
                           fill=color)
            if x + segment - gap < spec.width:
                draw.rectangle([x + segment - gap, 0,
                                min(x + segment, spec.width), height],
                               fill=(30, 42, 80))
            x += segment
            i += 1
    elif v.progress_style != "solid":  # gradient
        steps = 64
        for i in range(steps):
            x0 = spec.width * i // steps
            x1 = spec.width * (i + 1) // steps + 1
            draw.rectangle([x0, 0, x1, height],
                           fill=_lerp(colors["cyan"], colors["violet"], i / steps))
    return strip


def draw_progress(draw: ImageDraw.ImageDraw, spec: FormatSpec, fraction: float,
                  variant: Variant | None = None,
                  strip: Image.Image | None = None) -> None:
    fraction = clamp01(fraction)
    img = draw._image  # noqa: SLF001 - same-package helper
    scale = spec_scale(spec)
    height = progress_strip_height(spec)
    cy = height // 2
    draw.rectangle([0, 0, spec.width, height], fill=(30, 42, 80))
    filled = int(spec.width * fraction)
    if filled > 0:
        strip = strip or progress_strip(spec, variant)
        img.paste(strip.crop((0, 0, filled, height)), (0, 0))
        # Glowing head riding the fill edge (radii in design units).
        glow = ImageDraw.Draw(img, "RGBA")
        accent = _c(variant)["cyan"]
        for r_design, a in ((20, 42), (12, 90)):
            r = int(r_design * scale)
            glow.ellipse([filled - r, cy - r, filled + r, cy + r],
                         fill=_rgba(accent, a))
        r = max(int(6 * scale), 2)
        glow.ellipse([filled - r, cy - r, filled + r, cy + r],
                     fill=(255, 255, 255, 235))


# ---------------------------------------------------------------------------
# Scene transitions: push / wipe with an accent seam

def _zoom_strip(img: Image.Image, p: float, box: tuple) -> Image.Image:
    """Visible strip of the incoming frame with a punch-in parallax.

    A true zoom resize measured 92-199ms/frame at 1440x2560 — too
    much for a 0.45s transition on free CPU. Instead the revealed
    strip is sampled from a window offset toward frame centre that
    settles to zero: the incoming scene visibly pushes in against
    the outgoing one for the cost of one crop."""
    x0, y0, x1, y1 = box
    if x1 <= x0 or y1 <= y0:
        return img.crop(box)
    w, h = img.size
    settle = 1.0 - ease_out_cubic(p)
    dx = int((w / 2 - (x0 + x1) / 2) * 0.045 * settle)
    dy = int((h / 2 - (y0 + y1) / 2) * 0.045 * settle)
    dx = max(-x0, min(dx, w - x1))
    dy = max(-y0, min(dy, h - y1))
    return img.crop((x0 + dx, y0 + dy, x1 + dx, y1 + dy))


def transition_frame(prev: Image.Image, curr: Image.Image, p: float,
                     direction: str = "push-left",
                     variant: Variant | None = None,
                     spec: FormatSpec | None = None) -> Image.Image:
    """Blend two scene frames with a push/wipe (never a plain fade).

    Cinematic treatment: the incoming scene punches in with centre parallax,
    the seam carries a layered light glow with motion streaks, and
    header/footer chrome is NOT pushed (whole-frame pushes showed two
    brand headers side by side mid-transition; the current frame's
    chrome bands are composited back, so exactly one header exists).
    Endpoints are exact: p=0 is prev, p=1 is curr."""
    if p <= 0:
        return prev.copy()
    if p >= 1:
        return curr.copy()
    eased = ease_in_out_cubic(p)
    width, height = curr.size
    accent = _c(variant)["cyan"]
    seam_glow = math.sin(p * math.pi)
    if direction == "push-up":
        offset = int(eased * height)
        out = Image.new("RGB", (width, height))
        out.paste(prev.crop((0, offset, width, height)), (0, 0))
        out.paste(_zoom_strip(curr, p, (0, 0, width, offset)),
                  (0, height - offset))
        draw = ImageDraw.Draw(out, "RGBA")
        seam = height - offset
        for grow, alpha in ((16, 36), (8, 80), (3, 210)):
            draw.rectangle([0, seam - grow, width, seam + grow],
                           fill=_rgba(accent, int(alpha * seam_glow)))
        return _restore_chrome(out, curr, spec)
    if direction == "wipe":
        edge = int(eased * width)
        out = prev.copy()
        if edge > 0:
            out.paste(_zoom_strip(curr, p, (0, 0, edge, height)), (0, 0))
        draw = ImageDraw.Draw(out, "RGBA")
        for grow, alpha in ((18, 34), (9, 78), (3, 225)):
            draw.rectangle([edge - grow, 0, edge + grow, height],
                           fill=_rgba(accent, int(alpha * seam_glow)))
        for r in (30, 16):
            draw.ellipse([edge - r, height // 2 - r, edge + r,
                          height // 2 + r],
                         fill=_rgba(accent, int(64 * seam_glow)))
        return _restore_chrome(out, curr, spec)
    # push-left (default) / push-right
    offset = int(eased * width)
    out = Image.new("RGB", (width, height))
    if direction == "push-right":
        out.paste(prev.crop((0, 0, width - offset, height)), (offset, 0))
        out.paste(_zoom_strip(curr, p, (width - offset, 0, width, height)),
                  (0, 0))
        seam = offset
    else:
        out.paste(prev.crop((offset, 0, width, height)), (0, 0))
        out.paste(_zoom_strip(curr, p, (0, 0, offset, height)),
                  (width - offset, 0))
        seam = width - offset
    draw = ImageDraw.Draw(out, "RGBA")
    for grow, alpha in ((16, 36), (8, 80), (3, 210)):
        draw.rectangle([seam - grow, 0, seam + grow, height],
                       fill=_rgba(accent, int(alpha * seam_glow)))
    # Motion streaks trailing the seam.
    trail = -1 if direction == "push-right" else 1
    for i in range(5):
        y = height * (0.16 + i * 0.17)
        length = width * 0.10 * seam_glow * (1 - i * 0.12)
        draw.line([(seam, y), (seam + trail * length, y)],
                  fill=_rgba(accent, int(90 * seam_glow)),
                  width=max(height // 360, 2))
    return _restore_chrome(out, curr, spec)


def _restore_chrome(out: Image.Image, curr: Image.Image,
                    spec: FormatSpec | None) -> Image.Image:
    """Paste current header/footer bands over a transition blend."""
    if spec is None:
        return out
    scale = spec_scale(spec)
    header_h = min(int(132 * scale) + 8, curr.height)
    out.paste(curr.crop((0, 0, curr.width, header_h)), (0, 0))
    if not spec.is_short:
        footer_h = min(int(96 * scale), curr.height)
        out.paste(curr.crop((0, curr.height - footer_h,
                             curr.width, curr.height)),
                  (0, curr.height - footer_h))
    return out


# ---------------------------------------------------------------------------
# Scene animator

def _chip_sprite(text: str, max_w: int, height: int, scale: float,
                 variant: Variant, accent_edge: bool = False) -> Image.Image:
    """Readable chip: wraps inside tall chip at a large floor size instead
    of shrinking complete labels to tiny single-line text."""
    text = complete_label(text)
    colors = _c(variant)
    fit = fit_text(text, max_w - int(44 * scale), height - int(24 * scale),
                   int(36 * scale), int(27 * scale), line_spacing=1.12,
                   max_lines=3)
    w = min(int(max_w), int(fit["width"] + int(52 * scale)))
    img = glass_panel_sprite(
        w, height, scale, variant,
        accent=colors["cyan"] if accent_edge else colors["panel_edge"],
        radius=int(28 * scale), fill_alpha=232)
    img.info["font_size"] = fit["size"]
    img.info["lines"] = fit["lines"]
    draw = ImageDraw.Draw(img, "RGBA")
    ty = (height - fit["height"]) / 2
    for line in fit["lines"]:
        draw.text((w / 2, ty), line, font=fit["font"],
                  fill=_rgba(colors["ink"], 255), anchor="ma")
        ty += fit["line_h"]
    return img


_SCRIM_CACHE: dict = {}


def _readability_scrim(spec: FormatSpec, dim: float) -> Image.Image:
    """Dark gradient over the 3D world so text always wins: strongest
    at the left (hook type) and bottom (captions), lightest top-right
    where the hero world shows. Built small, upscaled, cached."""
    key = (spec.width, spec.height, round(dim, 2))
    cached = _SCRIM_CACHE.get(key)
    if cached is not None:
        return cached
    small_w, small_h = 72, 72
    alpha = Image.new("L", (small_w, small_h), 0)
    px = alpha.load()
    for y in range(small_h):
        for x in range(small_w):
            left = 1.0 - x / small_w
            bottom = y / small_h
            centre = 1.0 - abs(x / small_w - 0.42)
            a = dim * (0.72 + 0.55 * left ** 1.5
                       + 0.45 * bottom ** 2 + 0.35 * centre)
            px[x, y] = int(min(a, 0.88) * 255)
    scrim = Image.new("RGBA", (spec.width, spec.height), (2, 2, 6, 0))
    scrim.putalpha(alpha.resize((spec.width, spec.height),
                                Image.BILINEAR))
    if len(_SCRIM_CACHE) > 12:
        _SCRIM_CACHE.clear()
    _SCRIM_CACHE[key] = scrim
    return scrim


_CAPTION_STOP = frozenset(
    "a an the and or of to in on for with is are was were be it its "
    "this that you your we our they their as at by from into".split())


def caption_duplicates_card(caption_text: str, scene,
                            extra_visible: str = "") -> bool:
    """True when the burned caption merely repeats on-screen text.

    SRT/upload captions stay complete; only the burned pill is
    suppressed so a Short frame is not a wall of the same words twice
    (sample22: lesson title + duplicate body + caption of the title).
    `extra_visible` carries text the scene object does not: topic
    title, website, greeting chip, recap takeaway, CTA labels.

    Strengthened rules: a caption whose content words are mostly
    (>=55%) already on screen, a caption that is a contiguous slice
    of the visible text, or a short caption fully contained in it,
    is a duplicate. A caption carrying new information still shows.
    """
    def content(text):
        return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower())
                if w not in _CAPTION_STOP and len(w) > 2}
    cap = content(caption_text)
    if not cap:
        return False
    visible_text = " ".join([
        getattr(scene, "heading", "") or "",
        getattr(scene, "body", "") or "",
        getattr(scene, "chapter", "") or "",
        " ".join(getattr(scene, "bullets", ()) or ()),
        extra_visible or ""])
    visible = content(visible_text)
    if not visible:
        return False
    if cap <= visible:
        return True
    if len(cap) >= 3 and len(cap & visible) / len(cap) >= 0.55:
        return True
    cap_norm = _norm_text(caption_text)
    return len(cap_norm.split()) >= 3 and cap_norm in _norm_text(visible_text)



# ---------------------------------------------------------------------------
# Text de-duplication (sample22: title burned three times on frame one)

def _norm_words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def _norm_text(text: str) -> str:
    return " ".join(_norm_words(text))


def text_duplicates(a: str, b: str) -> bool:
    """True when two on-screen strings say the same thing: equal after
    normalising, or one contains the other (min 3 words, so a one-word
    heading like "WHY?" never swallows a full title by accident in
    body checks — the hook handles that case explicitly)."""
    na, nb = _norm_text(a), _norm_text(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    short, long = (na, nb) if len(na) <= len(nb) else (nb, na)
    return len(short.split()) >= 3 and short in long


def greeting_text(scene, outro: bool = False) -> str:
    """Precious-viewers greeting for the hook/outro chip. Mirrors the
    narration wording when the script says it (standard hook is
    "Hi precious viewers", outro "Thank you precious viewers");
    otherwise the house chip still shows (sample22 review)."""
    narration = getattr(scene, "narration", "") or ""
    # Prefer the phrase that belongs to this end of the video, so a
    # narration mentioning both greetings chips the right one.
    patterns = (
        r"\bthank(?:s| you)\b[^.!?;]{0,24}?\bprecious viewers\b",
        r"\b(?:hi|hello|hey|welcome(?: back)?)\b[^.!?;]{0,24}?"
        r"\bprecious viewers\b",
    )
    if not outro:
        patterns = patterns[::-1]
    for pattern in patterns:
        match = re.search(pattern, narration, flags=re.IGNORECASE)
        if match:
            phrase = " ".join(match.group(0).split()).strip(" ,.!?")
            phrase = re.sub(r",\s*(precious viewers)", r" \1", phrase,
                            flags=re.IGNORECASE)
            if 2 <= len(phrase.split()) <= 6:
                return phrase[:1].upper() + phrase[1:]
    match = re.search(r"[^.!?]*precious viewers[^.!?]*", narration,
                      flags=re.IGNORECASE)
    if match:
        phrase = " ".join(match.group(0).split()).strip(" ,.!?")
        if 2 <= len(phrase.split()) <= 6:
            return phrase[:1].upper() + phrase[1:]
    return GREETING_OUTRO if outro else GREETING_HOOK


def cta_choice_labels(scene) -> list[str]:
    """Comment 1/2/3 meanings from scene.bullets ("1 · Millions
    registered" -> "Millions registered"), complete-labelled, max 3.
    No new Scene field needed: bullets already carry the labels."""
    labels = []
    for bullet in getattr(scene, "bullets", ()) or ():
        label = complete_label(re.sub(r"^\d+\s*[·.)]\s*", "",
                                      str(bullet).strip()))
        if label and not re.fullmatch(r"\d+\s*/\s*\d+", label):
            labels.append(label)
    return labels[:3]


def recap_takeaway(scene) -> str:
    """The single compact recap takeaway: explicit body first, then a
    "Remember:" narration sentence, then the first narration sentence.
    Never the three point cards repeated in full."""
    body = (getattr(scene, "body", "") or "").strip()
    if body:
        return complete_label(body)
    narration = (getattr(scene, "narration", "") or "").strip()
    sentences = [s.strip() for s in
                 re.split(r"(?<=[.!?])\s+", narration) if s.strip()]
    for i, sentence in enumerate(sentences):
        if re.match(r"(remember|key takeaway|takeaway)\b", sentence,
                    flags=re.IGNORECASE):
            stripped = re.sub(
                r"^(remember|key takeaway|takeaway)\s*[:,-]?\s*", "",
                sentence, flags=re.IGNORECASE)
            # "Remember: millions registered." is a fragment; the
            # sentence before it carries the actual takeaway.
            if len(stripped.split()) < 6 and i > 0:
                stripped = sentences[i - 1]
            text = complete_label(stripped)
            return text[:1].upper() + text[1:]
    if sentences:
        return complete_label(sentences[0])
    labels = cta_choice_labels(scene)[:3]
    return labels[0] if labels else "The key idea"


# ---------------------------------------------------------------------------
# Animated UI mocks: the visual story, not a text slide (sample22).
#
# One generic system for curiosity + coding topics. The mock kind is
# picked by keywords over topic + scene text; labels come from the
# scene bullets/heading so the mock teaches this lesson, not a stock
# picture. Every mock animates across the scene (typing, rows landing,
# bars growing, toggles flipping, bubbles arriving) and then keeps a
# live pulse/cursor — motion with meaning, no filler equalizer holds.
# All geometry is inside the caller's box (the safe-zone content box),
# in scale-multiplied design units, so 4K and previews match.

# Type-transformation scenes (mapped types, Partial, Readonly,
# generics, compiler checks) get the animated transform mock, with
# priority over database/browser/chart: a mapped-type lesson that
# mentions a database example is still a type story. Strong terms
# alone decide it; medium terms (type/key/property/...) compete on
# score so "database primary key" stays a database scene.
_TRANSFORM_STRONG = (
    "partial", "readonly", "read-only", "mapped", "keyof",
    "typescript", "remap", "remapping", "remapped", "utility type",
    "utility types", "generic type", "generic types", "generics",
    "type transform", "type transformation", "transforming types",
    "rename keys", "renaming keys", "key remapping", "compiler",
)
_TRANSFORM_KEYWORDS = (
    "type", "types", "key", "keys", "property", "properties",
    "generic", "interface", "optional", "rename", "renamed",
    "renaming", "transform", "transformation",
)

# Mechanism mocks for the Short defaults: a timer/countdown ring, a
# debounce coalescing keystrokes into one call, and assert rows
# passing/failing. Strong terms decide outright (a debounce scene
# that mentions its internal timer is still a debounce story);
# medium terms compete on score below.
_AUTOSCALE_STRONG = (
    "autoscaling", "autoscaler", "auto scaling", "scale-out",
    "scale out", "scale-in", "scale in", "queue depth",
    "desired capacity", "scaling policy", "scaling signal",
    "backlog per instance", "cooldown delays")
_CACHE_STRONG = (
    "cache", "caching", "cached", "cache-aside", "cache aside",
    "cdn", "cdns", "edge cache", "edge caching", "invalidation",
    "invalidate", "invalidates", "invalidating", "ttl", "etags",
    "etag", "stale-while-revalidate", "cache-control",
    "cache stampede", "stampede", "hit rate", "cache hit",
    "cache miss")
_MECHANISM_STRONG = (
    ("debounce", ("debounce", "debounced", "debouncing")),
    ("timer", ("settimeout", "set timeout", "setinterval",
               "set interval", "countdown", "timer", "timers")),
    ("test", ("assert", "asserts", "assertion", "assertions",
              "unit test", "unit tests", "jest", "vitest", "test suite",
              "run the tests")),
)

_UI_MOCK_KEYWORDS = (
    ("transform", _TRANSFORM_KEYWORDS),
    ("debounce", ("keystroke", "keystrokes", "typing pause",
                  "wait for typing")),
    ("timer", ("timeout", "interval", "delay", "delayed", "clock",
               "deadline", "callback later", "milliseconds")),
    ("test", ("pass or fail", "tests pass", "test case",
              "test cases", "assert", "expect(")),
    ("signup", ("username", "sign up", "signup", "log in", "login",
                "password", "register", "already taken", "account")),
    ("database", ("database", "sql", "table", "query", "index",
                  "transaction", "record", "storage", "unique",
                  "constraint", "rows", "identity",
                  "identities", "reserved")),
    ("browser", ("browser", "search", "google", "website", "url",
                 "http", "dns", "captcha", "loading", "web page",
                 "webpage", "internet")),
    ("chat", ("chat", "message", "comment", "email",
              "social", "inbox", "reply")),
    # No bare "mode"/"option"/"enable": React StrictMode and
    # generic coding options are not a settings screen.
    ("settings", ("settings", "toggle", "permission", "privacy",
                  "dark mode", "preference")),
    # No "chart" keyword entry: generic speed/performance/data/traffic
    # words must never invent a chart. Chart is gated separately on
    # explicit measured percentages plus metric context (below).
    ("phone", ("phone", "camera", "screen", "mobile",
               "instagram", "photo", "video")),
)

UI_MOCK_KINDS = ("camera_ocr", "spam_filter",
                 "notification_system", "deleted_files", "storage",
                 "physical",
                 "autoscale", "cache",
                 "diagram", "transform", "timer",
                 "debounce", "test", "signup", "database", "browser",
                 "chart", "chat", "settings", "phone")

_PERCENT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|percent\b)",
                         re.IGNORECASE)
_METRIC_CONTEXT = (
    "measured", "measurement", "result", "results", "benchmark",
    "percent", "percentage", "rate", "faster", "slower", "speed",
    "performance", "latency", "throughput", "traffic", "growth",
    "usage", "cpu", "memory", "battery", "conversion", "accuracy",
    "hit rate", "load", "compared", "comparison", "versus", "vs",
    "increase", "increased", "decrease", "decreased", "drop",
    "dropped", "improvement", "improved", "share", "ratio", "score",
)


def _keyword_hits(keywords, text):
    # Word boundaries: "rate" must not fire on "deliberately",
    # "app" must not fire on "happy", "key" not on "keyboard".
    return sum(1 for kw in keywords
               if re.search(r"\b" + re.escape(kw) + r"\b", text))


def _percent_name(text, match):
    """Short bar name for one measured percentage, from its own
    clause: "Cache hit rate: 38%" -> "Cache hit rate",
    "38% faster" -> "Faster". Empty when the text names nothing."""
    before = re.split(r"%|\bpercent\b|[.;,!?|\n]|->|\u2192",
                      text[:match.start()], flags=re.IGNORECASE)[-1]
    before = re.sub(r"^\s*\d+\s*[\u00b7.)]\s*", "", before)
    words = [w.strip(" ,:()[]{}\"'") for w in before.split()]
    words = [w for w in words if w and not re.fullmatch(r"[\d./]+", w)]
    while words and words[0].lower() in ("and", "the", "a", "an", "by",
                                         "to", "of", "at", "was", "is"):
        words.pop(0)
    name = complete_label(" ".join(words[-3:]))
    if not name:
        after = re.split(r"[.;,!?|\n]", text[match.end():])[0]
        words = [w.strip(" ,:()[]{}\"'") for w in after.split()]
        words = [w for w in words
                 if w and not re.fullmatch(r"[\d./%]+", w)]
        while words and words[0].lower() in ("and", "the", "a", "an",
                                             "of", "in", "on"):
            words.pop(0)
        name = complete_label(" ".join(words[:3]))
    return name[:1].upper() + name[1:] if name else ""


def _measured_percentages(labels=(), scene_text=""):
    """Real measured percentages parsed from labels, else scene text.

    Returns [(value, name, display)] with only values actually
    present in the text — a chart must never invent numbers. Labels
    win over scene text so the same value is not charted twice under
    two names."""
    def parse(texts):
        found, seen = [], set()
        for text in texts:
            text = str(text or "")
            for match in _PERCENT_RE.finditer(text):
                value = float(match.group(1))
                name = _percent_name(text, match)
                key = (value, name.lower())
                if key in seen:
                    continue
                seen.add(key)
                found.append((value, name, f"{value:g}%"))
        return found
    if isinstance(labels, str):
        labels = (labels,)
    values = parse(labels or ())
    if not values and scene_text:
        values = parse((scene_text,))
    return [(value, name or f"Result {i + 1}", display)
            for i, (value, name, display) in enumerate(values[:6])]


def _chart_eligible(text):
    """Chart only for explicit measured percentages in a metric
    context — never from generic speed/data/traffic words alone."""
    return bool(_PERCENT_RE.search(text)) and \
        _keyword_hits(_METRIC_CONTEXT, text) > 0


def ui_mock_kind(scene, topic=None) -> str:
    """Relevant generic UI mock for a scene, by keyword score.

    Scene text outweighs topic text (a database point inside a
    username lesson shows identity cards); signup wins ties so the
    username story opens on the phone, not a generic table.
    Mechanism scenes (timer/debounce/test) and type-transformation
    scenes win over database/browser/chart, and
    chart requires explicit measured percentages (see
    _chart_eligible) — generic performance words fall through to a
    transform/phone/etc. mock instead of a fake chart."""
    scene_text = " ".join([
        getattr(scene, "heading", "") or "",
        getattr(scene, "body", "") or "",
        getattr(scene, "chapter", "") or "",
        " ".join(getattr(scene, "bullets", ()) or ()),
    ]).lower()
    topic_text = ""
    if topic is not None:
        topic_text = " ".join([
            getattr(topic, "title", "") or "",
            getattr(topic, "category", "") or "",
            getattr(topic, "domain", "") or "",
            " ".join(getattr(topic, "tags", ()) or ()),
            " ".join(getattr(topic, "diagram", ()) or ()),
        ]).lower()
    # Narration counts for the strong gates (Partial/Readonly or a
    # measured percentage said aloud) but not for general scoring,
    # where its length would drown the scene's own heading/bullets.
    full_text = " ".join([
        scene_text, getattr(scene, "narration", "") or "", topic_text,
    ]).lower()
    # Physical mechanism storyboard wins over every generic mock:
    # camera translation shows phone+sign+OCR boxes+morph, never
    # the "Today 99%" dashboard (4/10 review). Named physical
    # families (face/GPS/battery/camera...) storyboard likewise.
    board = storyboard.storyboard_for(topic) if topic is not None \
        else None
    if board is not None and board["kind"] in (
            "camera_ocr", "spam_filter", "notification_system",
            "deleted_files", "physical"):
        return board["kind"]
    if topic is None and storyboard.is_spam_filter(
            {"title": scene_text, "tags": (), "diagram": ()}):
        return "spam_filter"
    if topic is None and storyboard.is_camera_ocr(
            {"title": scene_text, "tags": (), "diagram": ()}):
        return "camera_ocr"
    if topic is None and storyboard.is_notification_system(
            {"title": scene_text, "tags": (), "diagram": ()}):
        return "notification_system"
    if topic is None and storyboard.is_deleted_files(
            {"title": scene_text, "tags": (), "diagram": ()}):
        return "deleted_files"
    # Autoscaling mechanism wins over timer/chart/phone: a cooldown
    # scene mentions delay, CPU % satisfies chart eligibility, and
    # queue/instances matched nothing (fake Tests/App, 4.5/10).
    # Scene+topic only: narration-only mentions (pooling lesson)
    # must not hijack another mechanism.
    scene_primary = " ".join([
        getattr(scene, "heading", "") or "",
        getattr(scene, "body", "") or "",
        getattr(scene, "chapter", "") or ""]).lower()
    topic_title = (getattr(topic, "title", "") or "").lower() \
        if topic is not None else ""
    topic_tags = " ".join(getattr(topic, "tags", ()) or ()).lower() \
        if topic is not None else ""
    scene_kind = getattr(scene, "kind", "") or ""
    # Storage lifetime mechanism (Long18): sessionStorage /
    # localStorage / cookies never render the generic browser
    # search mock ("how does this work / First result").
    if re.search(r"sessionstorage|localstorage|web storage|"
                 r"cookies? (?:the )?server|cookie jar",
                 scene_primary + " " + topic_title):
        return "storage"
    if _keyword_hits(_AUTOSCALE_STRONG, scene_primary) or (
            _keyword_hits(_AUTOSCALE_STRONG, topic_title + " " + topic_tags)
            and _keyword_hits(_AUTOSCALE_STRONG, scene_text)):
        return "autoscale"
    # Caching mechanism wins over database/timer/debounce/app: the
    # opening frame must show hit/miss/TTL/invalidation, never a
    # UNIQUE table, a debounce funnel, or a phone (7/10 review).
    # Primary-topic gate: a secondary cache checklist item inside a
    # GraphQL/URL-shortener/DNS lesson must not hijack its opening;
    # a later scene whose own heading/body is caching still can.
    if _keyword_hits(_CACHE_STRONG, topic_title) or (
            scene_kind != "hook"
            and _keyword_hits(_CACHE_STRONG, scene_primary)):
        return "cache"
    for kind, keywords in _MECHANISM_STRONG:
        # Mechanism identity from scene/topic, not a passing word in
        # long narration (cache stampede "coalescing", generic test
        # advice) — irrelevant debounce/app mocks are a named defect.
        if _keyword_hits(keywords, scene_primary + " " + topic_title
                         + " " + topic_tags):
            return kind
    if _keyword_hits(_TRANSFORM_STRONG, full_text):
        return "transform"
    transform_score = 3 * _keyword_hits(_TRANSFORM_KEYWORDS, scene_text) \
        + _keyword_hits(_TRANSFORM_KEYWORDS, topic_text)
    if transform_score >= 6:
        # Two type/key/property signals: a TS scene even if it also
        # mentions a database, a browser, or a measured percentage.
        return "transform"
    if _chart_eligible(full_text):
        return "chart"
    # No keyword match: animated mechanism diagram, never a fake
    # App/phone mock under a coding lesson.
    # Database mock only for a database lesson (sample39): a file
    # "index entry", "storage" or "identity" mention in another
    # lesson must not summon the users/Saved table. A scene whose
    # own heading is a database/unique-constraint story still can.
    database_ok = storyboard.is_database_topic(topic) or \
        _keyword_hits(storyboard._DATABASE_TOPIC_SIGNALS,
                      scene_primary) > 0
    best_kind, best_score = "diagram", 0
    for kind, keywords in _UI_MOCK_KEYWORDS:
        if kind == "database" and not database_ok:
            continue
        score = 3 * _keyword_hits(keywords, scene_text) \
            + _keyword_hits(keywords, topic_text)
        if score > best_score:
            best_kind, best_score = kind, score
    return best_kind


def _mock_labels(labels, defaults, count):
    cleaned = []
    for label in labels or ():
        text = complete_label(re.sub(r"^\d+\s*[·.)]\s*", "",
                                     str(label).strip()))
        if text and not re.fullmatch(r"\d+\s*/\s*\d+", text):
            cleaned.append(text)
    out = cleaned[:count]
    for default in defaults:
        if len(out) >= count:
            break
        out.append(default)
    return out[:count]


def _mock_text(draw, xy, text, max_w, size, scale, color,
               anchor="lm", kind="bold"):
    fit = fit_single_line(str(text), max(max_w, 20), int(size),
                          int(20 * scale), kind=kind)
    draw.text(xy, str(text), font=fit["font"], fill=_rgba(color, 255),
              anchor=anchor)
    return fit


def _mock_label(draw, xy, text, max_w, max_h, size, scale, color,
                kind="regular"):
    """Card label wrapped to at most two readable lines (never shrunk
    to tiny single-line text). xy is the left-centre anchor."""
    fit = fit_text(str(text), max(max_w, 20), max(max_h, 20), int(size),
                   int(24 * scale), kind=kind, line_spacing=1.12,
                   max_lines=2)
    ty = xy[1] - fit["height"] / 2
    for line in fit["lines"]:
        draw.text((xy[0], ty), line, font=fit["font"],
                  fill=_rgba(color, 255))
        ty += fit["line_h"]
    return fit


def _mock_pill(draw, box, text, scale, fill, text_color):
    x0, y0, x1, y1 = box
    _rounded(draw, [x0, y0, x1, y1], int((y1 - y0) / 2),
             fill=_rgba(fill, 255))
    _mock_text(draw, ((x0 + x1) / 2, (y0 + y1) / 2), text,
               (x1 - x0) - int(24 * scale), int(36 * scale), scale,
               text_color, anchor="mm")


def _mock_avatar(draw, cx, cy, r, color, letter, scale):
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=_rgba(color, 255))
    draw.text((cx, cy), letter, font=font("bold", int(r * 1.05)),
              fill=(10, 10, 12, 255), anchor="mm")


def _mock_check(draw, cx, cy, r, color, scale, p=1.0):
    pts = [(cx - r * 0.55, cy + r * 0.05), (cx - r * 0.15, cy + r * 0.5),
           (cx + r * 0.6, cy - r * 0.5)]
    if p >= 1.0:
        draw.line(pts, fill=_rgba(color, 255),
                  width=max(int(6 * scale), 3))
    elif p > 0.5:
        draw.line([pts[0], pts[1]], fill=_rgba(color, 255),
                  width=max(int(6 * scale), 3))


def _mock_x(draw, cx, cy, r, color, scale, p=1.0):
    width = max(int(7 * scale), 3)
    first, second = clamp01(p * 2), clamp01(p * 2 - 1)
    if first > 0:
        draw.line([(cx - r, cy - r),
                   (cx - r + 2 * r * first, cy - r + 2 * r * first)],
                  fill=_rgba(color, 255), width=width)
    if second > 0:
        draw.line([(cx + r, cy - r),
                   (cx + r - 2 * r * second, cy - r + 2 * r * second)],
                  fill=_rgba(color, 255), width=width)


def _mock_panel(draw, box, scale, colors, title, accent=None):
    """App-window panel: shadow, glass face, rim light, header row."""
    x0, y0, x1, y1 = box
    accent = accent or colors["cyan"]
    _rounded(draw, [x0 + int(9 * scale), y0 + int(13 * scale), x1, y1],
             int(30 * scale), fill=(0, 0, 0, 130))
    _rounded(draw, [x0, y0, x1 - int(9 * scale), y1 - int(13 * scale)],
             int(30 * scale), fill=(16, 16, 22, 242),
             outline=_rgba(colors["panel_edge"], 255),
             width=max(int(2 * scale), 1))
    draw.line([(x0 + int(30 * scale), y0 + 2),
               (x1 - int(40 * scale), y0 + 2)],
              fill=_rgba(accent, 235), width=max(int(3 * scale), 1))
    header_h = min(int(78 * scale), int((y1 - y0) * 0.24))
    for i, color in enumerate([(255, 95, 86), (255, 189, 46),
                               (39, 201, 63)]):
        cx = x0 + int((40 + i * 40) * scale)
        cy = y0 + header_h / 2
        r = min(int(11 * scale), header_h * 0.22)
        draw.ellipse([cx - r, cy - r, cx + r, cy + r],
                     fill=_rgba(color, 255))
    _mock_text(draw, (x1 - int(36 * scale), y0 + header_h / 2), title,
               (x1 - x0) * 0.62, int(30 * scale), scale, colors["muted"],
               anchor="rm")
    return (x0 + int(30 * scale), y0 + header_h + int(10 * scale),
            x1 - int(40 * scale),
            y1 - min(int(40 * scale), int((y1 - y0) * 0.09)))


def _row_reveal(p, i, count):
    """Staggered row entrance: (alpha 0..1, slide fraction)."""
    start = 0.12 + 0.55 * (i / max(count, 1))
    local = ease_out_cubic(clamp01((p - start) / 0.22))
    return local, (1 - local)


def _mock_signup(draw, box, p, t, scale, colors, labels, stage):
    """Phone typing a username -> Taken X, identity cards beside it."""
    x0, y0, x1, y1 = box
    inner = _mock_panel(draw, box, scale, colors, "Create account")
    ix0, iy0, ix1, iy1 = inner
    phone_w = min((ix1 - ix0) * 0.50, 370 * scale)
    px0, py0, px1, py1 = ix0, iy0, ix0 + phone_w, iy1
    shake = 0.0
    if 0.60 < p < 0.78:  # rejection shake, then settles
        shake = math.sin((p - 0.60) * 90) * 7 * scale * (1 - (p - 0.60) / 0.18)
    px0, px1 = px0 + shake, px1 + shake
    _rounded(draw, [px0, py0, px1, py1], int(34 * scale),
             fill=(24, 24, 32, 255), outline=_rgba(colors["muted"], 170),
             width=max(int(3 * scale), 2))
    notch_w = int(90 * scale)
    _rounded(draw, [(px0 + px1) / 2 - notch_w / 2, py0 + int(12 * scale),
                    (px0 + px1) / 2 + notch_w / 2, py0 + int(30 * scale)],
             int(9 * scale), fill=(8, 8, 12, 255))
    phone_h = py1 - py0
    _mock_avatar(draw, (px0 + px1) / 2, py0 + phone_h * 0.17,
                 int(34 * scale), colors["cyan"], "@", scale)
    _mock_text(draw, ((px0 + px1) / 2, py0 + phone_h * 0.31),
               "Pick a username", phone_w - int(40 * scale),
               int(31 * scale), scale, colors["ink"], anchor="mm")
    field = (px0 + int(24 * scale), py0 + phone_h * 0.38,
             px1 - int(24 * scale), py0 + phone_h * 0.53)
    taken = p >= 0.62
    _rounded(draw, list(field), int(16 * scale), fill=(10, 10, 15, 255),
             outline=_rgba(colors["red"] if taken else colors["cyan"], 255),
             width=max(int(3 * scale), 2))
    typed_full = "alex.codes"
    typed = typed_full[:int(clamp01(p / 0.58) * len(typed_full))]
    shown = "@" + typed
    fit = _mock_text(draw, (field[0] + int(20 * scale),
                            (field[1] + field[3]) / 2), shown,
                     (field[2] - field[0]) - int(70 * scale),
                     int(48 * scale), scale, colors["ink"], kind="mono")
    if not taken and int(t / 0.45) % 2 == 0:  # blinking cursor
        cx = field[0] + int(20 * scale) + fit["width"] + int(8 * scale)
        inset = min(int(16 * scale), (field[3] - field[1]) * 0.28)
        draw.rectangle([cx, field[1] + inset,
                        cx + max(int(5 * scale), 2),
                        field[3] - inset],
                       fill=_rgba(colors["cyan"], 255))
    status_y = py0 + phone_h * 0.63
    if taken:
        pop = ease_out_back(clamp01((p - 0.62) / 0.16))
        r = int(24 * scale) * max(pop, 0.01)
        cx = px0 + int(52 * scale)
        draw.ellipse([cx - r, status_y - r, cx + r, status_y + r],
                     fill=_rgba(colors["red"], 255))
        _mock_x(draw, cx, status_y, r * 0.52, (255, 255, 255), scale,
                clamp01((p - 0.66) / 0.18))
        _mock_text(draw, (cx + int(40 * scale), status_y), "Username taken",
                   phone_w - int(120 * scale), int(32 * scale), scale,
                   colors["red"])
    else:
        dots = "." * (1 + int(t / 0.4) % 3)
        _mock_text(draw, (px0 + int(28 * scale), status_y),
                   f"Checking{dots}", phone_w - int(56 * scale),
                   int(29 * scale), scale, colors["muted"])
    if stage >= 3:  # the way out: a distinctive phrase (point 3+)
        chip = (px0 + int(24 * scale), py0 + phone_h * 0.76,
                px1 - int(24 * scale), py0 + phone_h * 0.93)
        _rounded(draw, list(chip), int(16 * scale), fill=(12, 26, 20, 255),
                 outline=_rgba(colors["green"], 255),
                 width=max(int(3 * scale), 2))
        _mock_check(draw, chip[0] + int(34 * scale),
                    (chip[1] + chip[3]) / 2, int(17 * scale),
                    colors["green"], scale)
        _mock_text(draw, (chip[0] + int(66 * scale),
                          (chip[1] + chip[3]) / 2), "@alex.codes.dev",
                   (chip[2] - chip[0]) - int(84 * scale),
                   int(29 * scale), scale, colors["green"], kind="mono")
    # Identity cards: who already owns names like this.
    cards_x0 = ix0 + phone_w + int(28 * scale)
    if ix1 - cards_x0 < 200 * scale:
        return
    handles = (("@alex.codes", "Taken"), ("@alex", "Reserved"),
               ("@codes.alex", "Taken"))
    row_h = (iy1 - iy0 - int(24 * scale)) / 3
    for i, (handle, status) in enumerate(handles):
        alpha, slide = _row_reveal(p, i, 3)
        if alpha <= 0:
            continue
        ry0 = iy0 + i * (row_h + int(12 * scale)) + slide * 36 * scale
        ry1 = ry0 + row_h
        highlight = stage == 2 and i == 1
        pulse = 0.5 + 0.5 * math.sin(t * 4.0) if highlight else 0
        _rounded(draw, [cards_x0, ry0, ix1, ry1], int(20 * scale),
                 fill=(26, 26, 34, int(255 * alpha)),
                 outline=_rgba(colors["amber"] if highlight
                               else colors["panel_edge"],
                               int((150 + 105 * pulse) * alpha)),
                 width=max(int(3 * scale), 2))
        cy = (ry0 + ry1) / 2
        _mock_avatar(draw, cards_x0 + int(44 * scale), cy, int(27 * scale),
                     colors["violet"] if i % 2 else colors["cyan"],
                     handle[1].upper(), scale)
        _mock_text(draw, (cards_x0 + int(88 * scale), cy - int(20 * scale)),
                   handle, (ix1 - cards_x0) - int(110 * scale),
                   int(30 * scale), scale, colors["ink"], kind="mono")
        badge_w = int(150 * scale)
        _mock_pill(draw, (cards_x0 + int(88 * scale), cy + int(12 * scale),
                          cards_x0 + int(88 * scale) + badge_w,
                          cy + int(52 * scale)), status, scale,
                   colors["red"] if status == "Taken" else colors["amber"],
                   (12, 10, 8))


def _mock_cache(draw, box, p, t, scale, colors, labels, stage,
                scene_text=""):
    """Cache mechanism: request -> cache/edge -> origin.

    Stage story: fresh hit returns fast; miss reaches origin and
    fills the cache; TTL drains, then invalidation/stale is shown
    explicitly. Continuous request dots, TTL pulse and status LED
    keep settled holds cinematic. Labels stay lesson-specific.
    """
    text = (scene_text + " " + " ".join(labels or ())).lower()
    edge = bool(re.search(r"\b(cdn|edge|origin|cache-control|etag)\b", text))
    inner = _mock_panel(
        draw, box, scale, colors,
        "CDN edge · hit / miss / revalidate" if edge
        else "Cache · hit / miss / invalidate",
        accent=colors["cyan"])
    ix0, iy0, ix1, iy1 = inner
    width, height = ix1 - ix0, iy1 - iy0
    # Three mechanism nodes.
    node_h = min(int(150 * scale), height * 0.34)
    node_y0 = iy0 + int(18 * scale)
    node_y1 = node_y0 + node_h
    gap = width * 0.055
    node_w = (width - gap * 2) / 3
    nodes = [
        ("USER", "request", colors["violet"]),
        ("EDGE" if edge else "CACHE",
         "fresh copy" if edge else "key + TTL", colors["cyan"]),
        ("ORIGIN" if edge else "DATABASE",
         "source of truth", colors["amber"]),
    ]
    centres = []
    phase = (t * 0.42) % 3.0
    active = int(phase)
    for i, (title, sub, color) in enumerate(nodes):
        x0 = ix0 + i * (node_w + gap)
        x1 = x0 + node_w
        reveal = ease_out_back(clamp01((p - i * 0.10) / 0.22))
        if reveal <= 0:
            centres.append(((x0 + x1) / 2, (node_y0 + node_y1) / 2))
            continue
        bob = math.sin(t * 2.0 + i * 1.4) * 3 * scale
        pulse = 0.5 + 0.5 * math.sin(t * 4.2) if i == active else 0
        _rounded(draw, [x0, node_y0 + bob, x1, node_y1 + bob],
                 int(24 * scale), fill=(24, 25, 34, 245),
                 outline=_rgba(color, int((150 + 105 * pulse) * reveal)),
                 width=max(int(3 * scale), 2))
        cx, cy = (x0 + x1) / 2, (node_y0 + node_y1) / 2 + bob
        centres.append((cx, cy))
        _mock_text(draw, (cx, cy - int(28 * scale)), title,
                   node_w - int(28 * scale), int(36 * scale), scale,
                   color, anchor="mm")
        _mock_text(draw, (cx, cy + int(24 * scale)), sub,
                   node_w - int(28 * scale), int(27 * scale), scale,
                   colors["muted"], anchor="mm", kind="regular")
        led_r = max(int(8 * scale), 3)
        draw.ellipse([x1 - int(28 * scale) - led_r,
                      node_y0 + bob + int(24 * scale) - led_r,
                      x1 - int(28 * scale) + led_r,
                      node_y0 + bob + int(24 * scale) + led_r],
                     fill=_rgba(colors["green"] if i == active
                                else colors["muted"], 255))
    # Arrows + travelling request/response dots.
    for i in range(2):
        ax0 = ix0 + (i + 1) * node_w + i * gap + int(4 * scale)
        ax1 = ax0 + gap - int(8 * scale)
        ay = (node_y0 + node_y1) / 2
        draw.line([(ax0, ay), (ax1, ay)], fill=_rgba(colors["muted"], 210),
                  width=max(int(5 * scale), 2))
        draw.polygon([(ax1, ay), (ax1 - int(15 * scale), ay - int(10 * scale)),
                      (ax1 - int(15 * scale), ay + int(10 * scale))],
                     fill=_rgba(colors["amber"] if i else colors["cyan"], 255))
        travel = (t * 0.55 + i * 0.45) % 1.0
        dx = ax0 + (ax1 - ax0) * travel
        r = max(int(8 * scale), 3)
        draw.ellipse([dx - r, ay - r, dx + r, ay + r],
                     fill=_rgba(colors["cyan"] if i == 0
                                else colors["amber"], 240))
    # Status strip: HIT -> MISS -> INVALIDATE/STALE cycle.
    status_top = node_y1 + int(24 * scale)
    status_h = min(int(76 * scale), height * 0.18)
    states = [("HIT · fresh copy returns", colors["green"]),
              ("MISS · origin fills cache", colors["amber"]),
              ("INVALIDATE · stale copy removed", colors["red"])]
    state_i = int((p * 2.999) if p < 0.98 else phase) % 3
    if stage in (1, 2, 3):
        state_i = stage - 1
    label, color = states[state_i]
    _rounded(draw, [ix0, status_top, ix1, status_top + status_h],
             int(20 * scale), fill=(22, 23, 32, 245),
             outline=_rgba(color, 235), width=max(int(3 * scale), 2))
    _mock_text(draw, ((ix0 + ix1) / 2, status_top + status_h / 2),
               label, width - int(48 * scale), int(32 * scale), scale,
               color, anchor="mm")
    # TTL bar drains continuously and refills on invalidation.
    ttl_top = status_top + status_h + int(22 * scale)
    ttl_h = max(int(22 * scale), 8)
    _mock_text(draw, (ix0, ttl_top + ttl_h / 2), "TTL",
               int(76 * scale), int(26 * scale), scale,
               colors["muted"])
    bar_x0 = ix0 + int(86 * scale)
    _rounded(draw, [bar_x0, ttl_top, ix1, ttl_top + ttl_h],
             int(ttl_h / 2), fill=(52, 54, 66, 255))
    ttl_frac = 1.0 - ((t * 0.16 + p * 0.55) % 1.0)
    if ttl_frac > 0.02:
        _rounded(draw, [bar_x0, ttl_top,
                        bar_x0 + (ix1 - bar_x0) * ttl_frac,
                        ttl_top + ttl_h], int(ttl_h / 2),
                 fill=_rgba(colors["green"] if ttl_frac > 0.35
                            else colors["amber"], 255))
    # Lesson labels as compact mechanism chips (never UNIQUE etc.).
    label_top = ttl_top + ttl_h + int(24 * scale)
    chips = _mock_labels(labels, ("Check cache first",
                                  "Fill on miss",
                                  "Invalidate on write"), 3)
    avail = iy1 - label_top
    if avail > int(54 * scale):
        row_h = min(int(64 * scale), avail / max(len(chips), 1))
        for i, chip in enumerate(chips):
            if row_h < int(38 * scale):
                break
            ry0 = label_top + i * row_h
            alpha, slide = _row_reveal(p, i, len(chips))
            if alpha <= 0:
                continue
            _rounded(draw, [ix0 + slide * 30 * scale, ry0,
                            ix1, ry0 + row_h - int(10 * scale)],
                     int(18 * scale), fill=(26, 26, 34, int(245 * alpha)),
                     outline=_rgba(colors["panel_edge"], int(255 * alpha)),
                     width=max(int(2 * scale), 1))
            _mock_label(draw, (ix0 + int(28 * scale), ry0 + row_h / 2),
                        chip, width - int(56 * scale), row_h,
                        int(min(30 * scale, row_h * 0.44)), scale,
                        colors["ink"])


def _mock_database(draw, box, p, t, scale, colors, labels, stage,
                   scene_text=""):
    """Table cards: rows land, one highlighted. UNIQUE/duplicate
    language appears ONLY for a unique/constraint/identity scene —
    a generic database visual must not invent that lesson."""
    inner = _mock_panel(draw, box, scale, colors, "users · database")
    ix0, iy0, ix1, iy1 = inner
    unique_story = bool(re.search(
        r"\b(unique|constraint|duplicate|duplicates|username|"
        r"identity|identities|already taken|reserved)\b",
        (scene_text + " " + " ".join(labels or ())).lower()))
    rows = _mock_labels(labels, ("First record saved",
                                 "Second record saved",
                                 "Duplicate rejected" if unique_story
                                 else "Third record saved"), 3)
    chip_h = int(62 * scale)
    rows_h = (iy1 - iy0) - chip_h - int(28 * scale)
    row_h = rows_h / max(len(rows), 1)
    active = int(t / 1.5) % max(len(rows), 1) if p > 0.7 else -1
    for i, label in enumerate(rows):
        alpha, slide = _row_reveal(p, i, len(rows))
        if alpha <= 0:
            continue
        ry0 = iy0 + i * row_h + slide * 34 * scale
        ry1 = ry0 + row_h - int(14 * scale)
        cy = (ry0 + ry1) / 2
        _rounded(draw, [ix0, ry0, ix1, ry1], int(20 * scale),
                 fill=(26, 26, 34, int(255 * alpha)),
                 outline=_rgba(colors["cyan"] if i == active
                               else colors["panel_edge"],
                               int(255 * alpha)),
                 width=max(int(3 * scale), 2))
        _mock_avatar(draw, ix0 + int(48 * scale), cy, int(28 * scale),
                     colors["cyan"] if i % 2 == 0 else colors["violet"],
                     str(i + 1), scale)
        _mock_label(draw, (ix0 + int(96 * scale), cy), label,
                    (ix1 - ix0) - int(300 * scale), ry1 - ry0,
                    int(33 * scale), scale, colors["ink"])
        badge_w = int(170 * scale)
        _mock_pill(draw, (ix1 - badge_w, cy - int(24 * scale), ix1,
                          cy + int(24 * scale)),
                   "Saved" if i < 2 or not unique_story else "Unique",
                   scale,
                   colors["green"] if i < 2 or not unique_story
                   else colors["amber"],
                   (10, 14, 10))
    chip_y = iy1 - chip_h
    _rounded(draw, [ix0, chip_y, ix1, iy1], int(18 * scale),
             fill=(30, 24, 8, 255), outline=_rgba(colors["amber"], 255),
             width=max(int(3 * scale), 2))
    _mock_text(draw, (ix0 + int(28 * scale), (chip_y + iy1) / 2),
               "UNIQUE constraint · duplicates rejected"
               if unique_story else "Rows written · reads stay consistent",
               (ix1 - ix0) - int(120 * scale), int(30 * scale), scale,
               colors["amber"], kind="mono")
    if unique_story and p > 0.72:  # duplicate bounces off constraint
        cx = ix1 - int(48 * scale)
        cy = (chip_y + iy1) / 2
        r = int(24 * scale) * ease_out_back(clamp01((p - 0.72) / 0.16))
        draw.ellipse([cx - r, cy - r, cx + r, cy + r],
                     fill=_rgba(colors["red"], 255))
        _mock_x(draw, cx, cy, r * 0.52, (255, 255, 255), scale,
                clamp01((p - 0.78) / 0.18))


def _mock_browser(draw, box, p, t, scale, colors, labels, stage):
    inner = _mock_panel(draw, box, scale, colors, "Browser")
    ix0, iy0, ix1, iy1 = inner
    query = _mock_labels(labels, ("how does this work",), 1)[0]
    bar = (ix0, iy0, ix1, iy0 + int(72 * scale))
    _rounded(draw, list(bar), int(36 * scale), fill=(10, 10, 15, 255),
             outline=_rgba(colors["cyan"], 255),
             width=max(int(3 * scale), 2))
    typed = query[:int(clamp01(p / 0.45) * len(query))]
    fit = _mock_text(draw, (bar[0] + int(34 * scale),
                            (bar[1] + bar[3]) / 2), typed or "Search",
                     (bar[2] - bar[0]) - int(90 * scale), int(32 * scale),
                     scale, colors["ink"], kind="regular")
    if p < 0.5 and int(t / 0.45) % 2 == 0:
        cx = bar[0] + int(34 * scale) + fit["width"] + int(8 * scale)
        inset = min(int(18 * scale), (bar[3] - bar[1]) * 0.28)
        draw.rectangle([cx, bar[1] + inset,
                        cx + max(int(5 * scale), 2),
                        bar[3] - inset],
                       fill=_rgba(colors["cyan"], 255))
    results = _mock_labels(labels, ("First result", "Second result",
                                    "Third result"), 3)
    top = bar[3] + int(26 * scale)
    row_h = (iy1 - top) / max(len(results), 1)
    for i, label in enumerate(results):
        alpha, slide = _row_reveal(max(p - 0.25, 0) / 0.75, i,
                                   len(results))
        if alpha <= 0:
            continue
        ry0 = top + i * row_h + slide * 30 * scale
        cy = ry0 + row_h / 2
        _mock_avatar(draw, ix0 + int(34 * scale), cy, int(24 * scale),
                     colors["cyan"] if i % 2 == 0 else colors["violet"],
                     label[:1].upper(), scale)
        _mock_label(draw, (ix0 + int(80 * scale), cy - int(18 * scale)),
                    label, (ix1 - ix0) - int(110 * scale),
                    int(64 * scale), int(32 * scale), scale,
                    colors["cyan"])
        bar_w = (ix1 - ix0 - int(80 * scale)) * (0.72 - i * 0.14)
        _rounded(draw, [ix0 + int(80 * scale), cy + int(16 * scale),
                        ix0 + int(80 * scale) + bar_w * alpha,
                        cy + int(34 * scale)], int(9 * scale),
                 fill=(90, 92, 104, int(255 * alpha)))


def _transform_rows(labels):
    """Key rows for the transform mock: (before, after, type).

    Defaults teach the canonical rename (name -> userName, age
    stays); an explicit arrow pair in the labels ("title -> headline")
    replaces the first row when it names real identifiers."""
    rows = [("name", "userName", "string"), ("age", "age", "number")]
    text = " ".join(str(label or "") for label in labels or ())
    match = re.search(
        r"\b([A-Za-z_$][\w$]*)\s*(?:->|\u2192|=>|becomes|renamed to)"
        r"\s*([A-Za-z_$][\w$]*)", text)
    if not match:
        match = re.search(
            r"\brename\s+([A-Za-z_$][\w$]*)\s+to\s+"
            r"([A-Za-z_$][\w$]*)", text, flags=re.IGNORECASE)
    stop = {"partial", "readonly", "mapped", "type", "types", "key",
            "keys", "property", "properties", "generic", "compiler"}
    if match:
        before, after = match.group(1), match.group(2)
        if before != after and before.lower() not in stop \
                and after.lower() not in stop:
            kind = "number" if before.lower() in (
                "age", "count", "total", "size", "length") else "string"
            rows[0] = (before, after, kind)
            if rows[1][0] == before:
                rows[1] = ("email", "email", "string")
    return rows


def _transform_mode(labels, stage):
    """(panel title, emphasis) from labels, else stage rotation so
    repeated transform scenes emphasise rename / Partial / Readonly
    in turn instead of replaying one identical hold."""
    text = " ".join(str(label or "") for label in labels or ()).lower()
    if "readonly" in text or "read-only" in text:
        return "Readonly<T>", "readonly"
    if "partial" in text or "optional" in text:
        return "Partial<T>", "partial"
    if any(word in text for word in ("mapped", "remap", "rename",
                                     "keyof")):
        return "Mapped type", "mapped"
    if "generic" in text:
        return "Generic<T>", "generic"
    if "compiler" in text:
        return "Compiler check", "compiler"
    emphasis = {2: "partial", 3: "readonly"}.get(stage % 4, "mapped") \
        if stage != 9 else "mapped"
    return "Type transform", emphasis


def _mock_transform(draw, box, p, t, scale, colors, labels, stage,
                    scene_text=""):
    """Animated type transformation: key cards morph name -> userName
    (typed, with cursor), age stays put, a "?" chip lands for
    Partial and a readonly chip locks on. Arrows carry travelling
    pulses and every card floats, so motion is continuous in both
    story progress p and wall time t — never a static slide."""
    title, mode = _transform_mode(list(labels or ()) + [scene_text],
                                  stage)
    inner = _mock_panel(draw, box, scale, colors, title,
                        accent=colors["violet"])
    ix0, iy0, ix1, iy1 = inner
    width, height = ix1 - ix0, iy1 - iy0
    rows = _transform_rows(labels)
    left_w = width * 0.35
    arrow_w = width * 0.17
    right_x = ix0 + left_w + arrow_w
    right_w = ix1 - right_x
    head_h = int(36 * scale) if height > 230 * scale else 0
    if head_h:
        _mock_text(draw, (ix0 + int(6 * scale), iy0 + head_h / 2),
                   "BEFORE", left_w, int(26 * scale), scale,
                   colors["muted"])
        _mock_text(draw, (right_x + int(6 * scale), iy0 + head_h / 2),
                   "AFTER", right_w, int(26 * scale), scale,
                   colors["cyan"])
    top = iy0 + head_h
    row_gap = int(18 * scale)
    row_h = (iy1 - top - row_gap) / len(rows)
    text_size = int(min(37 * scale, max(row_h * 0.36, 20 * scale)))
    morph_p = clamp01((p - 0.28) / 0.34)
    for i, (before, after, kind) in enumerate(rows):
        ry0 = top + i * (row_h + row_gap)
        ry1 = ry0 + row_h
        cy = (ry0 + ry1) / 2
        bob = math.sin(t * 1.6 + i * 1.7) * 3 * scale
        reveal = ease_out_cubic(clamp01((p - 0.04 - i * 0.12) / 0.30))
        slide = (1 - reveal) * 34 * scale
        alpha = int(255 * reveal)
        # Before card.
        _rounded(draw, [ix0 - slide, ry0 + bob, ix0 + left_w - slide,
                        ry1 + bob], int(20 * scale),
                 fill=(26, 26, 34, alpha),
                 outline=_rgba(colors["cyan"] if i == 0 and morph_p < 1
                               else colors["panel_edge"], alpha),
                 width=max(int(3 * scale), 2))
        _rounded(draw, [ix0 - slide + 1, ry0 + bob + int(16 * scale),
                        ix0 - slide + int(9 * scale),
                        ry1 + bob - int(16 * scale)],
                 int(4 * scale), fill=_rgba(colors["violet"], alpha))
        if reveal > 0.25:
            _mock_text(draw, (ix0 - slide + int(28 * scale), cy + bob),
                       f"{before}: {kind}",
                       left_w - int(44 * scale), text_size, scale,
                       colors["ink"], kind="mono")
        # Arrow with travelling dashes + pulse dot (t-based, so it
        # keeps flowing after the story progress settles).
        ax0, ax1 = ix0 + left_w + int(10 * scale), right_x - int(14 * scale)
        arrow_p = ease_out_cubic(clamp01((p - 0.16 - i * 0.10) / 0.35))
        if arrow_p > 0 and ax1 > ax0:
            reach = ax0 + (ax1 - ax0) * arrow_p
            dash = int(16 * scale)
            offset = int(t * 46 * scale) % (dash * 2)
            x = ax0 - offset
            while x < reach:
                draw.line([(max(x, ax0), cy + bob),
                           (min(x + dash, reach), cy + bob)],
                          fill=_rgba(colors["cyan"], 210),
                          width=max(int(5 * scale), 3))
                x += dash * 2
            head = int(15 * scale) * arrow_p
            draw.polygon([(reach, cy + bob),
                          (reach - head, cy + bob - head * 0.62),
                          (reach - head, cy + bob + head * 0.62)],
                         fill=_rgba(colors["cyan"], 255))
            travel = (t * 0.45 + i * 0.5) % 1.0
            px = ax0 + (ax1 - ax0) * travel
            r = int(9 * scale) * (1 + 0.3 * math.sin(t * 5 + i))
            draw.ellipse([px - r, cy + bob - r, px + r, cy + bob + r],
                         fill=_rgba(colors["amber"], 235))
        # After card.
        rbob = math.sin(t * 1.6 + i * 1.7 + 0.9) * 3 * scale
        rreveal = ease_out_cubic(clamp01((p - 0.14 - i * 0.12) / 0.30))
        rslide = (1 - rreveal) * 34 * scale
        ralpha = int(255 * rreveal)
        pulse = 0.5 + 0.5 * math.sin(t * 3.4 + i * 2.0)
        _rounded(draw, [right_x + rslide, ry0 + rbob,
                        ix1 + rslide, ry1 + rbob], int(20 * scale),
                 fill=(22, 26, 36, ralpha),
                 outline=_rgba(colors["cyan"] if i == 0
                               else colors["violet"],
                               int((170 + 85 * pulse) * rreveal)),
                 width=max(int(3 * scale), 2))
        if rreveal <= 0.25:
            continue
        text_x = right_x + rslide + int(28 * scale)
        reserve = int(96 * scale)  # room for the ? / check chip
        if i == 0 and morph_p < 1:
            chars = int(ease_out_cubic(morph_p) * len(after))
            shown = after[:chars] if chars else before
            if chars >= len(after):
                shown = f"{after}: {kind}"
        else:
            shown = f"{after}: {kind}"
        text_y = cy + rbob - (int(16 * scale) if i == 1 else 0)
        fit = _mock_text(draw, (text_x, text_y), shown,
                         right_w - reserve - int(28 * scale), text_size,
                         scale, colors["ink"], kind="mono")
        if i == 0 and int(t / 0.45) % 2 == 0:
            # Typing cursor: blinks through the morph and after it.
            cx = text_x + fit["width"] + int(8 * scale)
            inset = min(int(18 * scale), row_h * 0.30)
            draw.rectangle([cx, text_y - inset,
                            cx + max(int(5 * scale), 2),
                            text_y + inset],
                           fill=_rgba(colors["cyan"], 255))
        if i == 0 and 0 < morph_p < 1:
            # Rename sweep under the morphing key.
            uy = text_y + text_size * 0.72
            _rounded(draw, [text_x, uy,
                            text_x + fit["width"] * morph_p,
                            uy + max(int(7 * scale), 3)],
                     int(4 * scale), fill=_rgba(colors["amber"], 230))
    # Operator pill between the arrows.
    op_label = {"mapped": "keyof T", "partial": "Partial",
                "readonly": "Readonly", "generic": "<T>",
                "compiler": "check"}.get(mode, "keyof T")
    op_w = min(arrow_w - int(8 * scale), int(170 * scale))
    if op_w > 54 * scale:
        op_cx = ix0 + left_w + arrow_w / 2
        op_cy = top + row_h + row_gap / 2 + math.sin(t * 2.0) * 2 * scale
        op_h = int(46 * scale)
        _mock_pill(draw, (op_cx - op_w / 2, op_cy - op_h / 2,
                          op_cx + op_w / 2, op_cy + op_h / 2),
                   op_label, scale, colors["violet"], (14, 10, 20))
    # "?" chip lands on the renamed key (Partial: now optional).
    land = ease_out_back(clamp01((p - 0.58) / 0.22))
    if land > 0:
        bob = math.sin(t * 2.2) * 2.5 * scale
        cx = ix1 - int(40 * scale)
        cy = top + int(40 * scale) - (1 - land) * 48 * scale + bob
        r = max(int(25 * scale) * min(land, 1.15), 2)
        if mode == "partial" or p > 0.8:
            ring = (t * 0.8) % 1.0
            rr = r + ring * 20 * scale
            draw.ellipse([cx - rr, cy - rr, cx + rr, cy + rr],
                         outline=_rgba(colors["amber"],
                                       int(170 * (1 - ring))),
                         width=max(int(3 * scale), 2))
        draw.ellipse([cx - r, cy - r, cx + r, cy + r],
                     fill=_rgba(colors["amber"], 255))
        draw.text((cx, cy), "?", font=font("bold", int(r * 1.15)),
                  fill=(16, 12, 6, 255), anchor="mm")
    # Age stays: green check pops on the unchanged key.
    stay = ease_out_back(clamp01((p - 0.48) / 0.20))
    if stay > 0:
        cy = top + row_h + row_gap + int(40 * scale) \
            + math.sin(t * 2.2 + 1.0) * 2.5 * scale
        cx = ix1 - int(40 * scale)
        r = max(int(23 * scale) * min(stay, 1.15), 2)
        draw.ellipse([cx - r, cy - r, cx + r, cy + r],
                     fill=_rgba(colors["green"], 255))
        _mock_check(draw, cx, cy, r * 0.55, (10, 16, 10), scale)
    # Readonly chip slides in and locks on the second card.
    lock_p = ease_out_cubic(clamp01((p - 0.68) / 0.24))
    if lock_p > 0:
        chip_w = min(int(206 * scale), right_w * 0.56)
        chip_h = int(54 * scale)
        chip_x1 = ix1 - int(16 * scale) + (1 - lock_p) * 44 * scale
        chip_y1 = iy1 - int(16 * scale) \
            + math.sin(t * 2.0 + 0.6) * 2 * scale
        chip = (chip_x1 - chip_w, chip_y1 - chip_h, chip_x1, chip_y1)
        if mode == "readonly":
            glow = 0.5 + 0.5 * math.sin(t * 4.0)
            _rounded(draw, [chip[0] - int(6 * scale),
                            chip[1] - int(6 * scale),
                            chip[2] + int(6 * scale),
                            chip[3] + int(6 * scale)],
                     int(chip_h / 2) + int(6 * scale),
                     outline=_rgba(colors["violet"],
                                   int(90 + 120 * glow)),
                     width=max(int(3 * scale), 2))
        _rounded(draw, list(chip), int(chip_h / 2),
                 fill=_rgba(colors["violet"], 255))
        _mock_text(draw, ((chip[0] + chip[2]) / 2 + int(20 * scale),
                          (chip[1] + chip[3]) / 2), "readonly",
                   chip_w - int(84 * scale), int(27 * scale), scale,
                   (16, 12, 24), anchor="mm")
        # Padlock: shackle swings shut as the chip lands.
        lx = chip[0] + int(34 * scale)
        ly = (chip[1] + chip[3]) / 2 + int(4 * scale)
        bw, bh = int(26 * scale), int(22 * scale)
        _rounded(draw, [lx - bw / 2, ly - bh / 2, lx + bw / 2,
                        ly + bh / 2], int(6 * scale),
                 fill=(16, 12, 24, 255))
        shackle_r = int(10 * scale)
        draw.arc([lx - shackle_r, ly - bh / 2 - shackle_r * 1.5,
                  lx + shackle_r, ly - bh / 2 + shackle_r * 0.5],
                 start=180, end=180 + 180 * lock_p,
                 fill=(16, 12, 24, 255), width=max(int(5 * scale), 3))
    # Scanline keeps sweeping the after column in settled holds.
    if p > 0.3:
        sx = right_x + ((t * 0.16) % 1.0) * right_w
        draw.line([(sx, top + int(8 * scale)), (sx, iy1 - int(8 * scale))],
                  fill=_rgba(colors["cyan"], 34),
                  width=max(int(6 * scale), 3))


def _mock_timer(draw, box, p, t, scale, colors, labels, stage,
                scene_text=""):
    """Countdown / setTimeout ring: the ring drains, the remaining
    time counts down, queued callback rows light up in turn, and the
    callback fires with a pulse when the timer lands. Tick hand and
    travelling dots keep it alive in settled holds (p + t motion)."""
    text = " ".join([str(label or "") for label in labels or ()]
                    + [scene_text]).lower()
    title = ("setInterval" if "interval" in text else
             "setTimeout" if "timeout" in text else "Countdown")
    inner = _mock_panel(draw, box, scale, colors, title)
    ix0, iy0, ix1, iy1 = inner
    width, height = ix1 - ix0, iy1 - iy0
    # Duration from the lesson text when stated (500ms, 3 seconds,
    # setTimeout(fn, 2000)); canonical 3s illustration otherwise.
    total_ms = 3000.0
    match = re.search(r"(\d+(?:\.\d+)?)\s*(ms|milliseconds?)\b", text)
    if match:
        total_ms = float(match.group(1))
    else:
        match = re.search(r"(\d+(?:\.\d+)?)\s*(?:s|sec|seconds?)\b",
                          text)
        if match:
            total_ms = float(match.group(1)) * 1000
        else:
            match = re.search(r"set\s?timeout[^)]*,\s*(\d+)", text)
            if match:
                total_ms = float(match.group(1))
    total_ms = min(max(total_ms, 100.0), 60000.0)
    fired = p >= 0.97
    remaining = total_ms * (1 - ease_in_out_cubic(p))
    # Ring on the left.
    ring_w = width * 0.42
    cx, cy = ix0 + ring_w / 2, iy0 + height / 2
    radius = min(ring_w, height) * 0.44
    bob = math.sin(t * 1.8) * 3 * scale
    cy += bob
    ring_box = [cx - radius, cy - radius, cx + radius, cy + radius]
    track_w = max(int(16 * scale), 5)
    draw.arc(ring_box, start=0, end=360, fill=(52, 54, 66, 255),
             width=track_w)
    sweep = 360 * (1 - ease_in_out_cubic(p))
    if sweep > 1:
        draw.arc(ring_box, start=-90, end=-90 + sweep,
                 fill=_rgba(colors["green"] if fired else colors["cyan"],
                            255), width=track_w)
    # Tick marks + a hand that keeps ticking with wall time.
    for i in range(12):
        angle = math.radians(i * 30 - 90)
        inner_r = radius - track_w * 0.9
        draw.line([(cx + math.cos(angle) * inner_r,
                    cy + math.sin(angle) * inner_r),
                   (cx + math.cos(angle) * (inner_r - int(10 * scale)),
                    cy + math.sin(angle) * (inner_r - int(10 * scale)))],
                  fill=(255, 255, 255, 90), width=max(int(3 * scale), 1))
    hand = math.radians(-90 + (t * 60) % 360)
    draw.line([(cx, cy),
               (cx + math.cos(hand) * radius * 0.62,
                cy + math.sin(hand) * radius * 0.62)],
              fill=_rgba(colors["amber"], 220),
              width=max(int(5 * scale), 3))
    draw.ellipse([cx - int(9 * scale), cy - int(9 * scale),
                  cx + int(9 * scale), cy + int(9 * scale)],
                 fill=_rgba(colors["amber"], 255))
    if fired:
        ring = (t * 0.9) % 1.0
        rr = radius + ring * 22 * scale
        draw.ellipse([cx - rr, cy - rr, cx + rr, cy + rr],
                     outline=_rgba(colors["green"],
                                   int(180 * (1 - ring))),
                     width=max(int(4 * scale), 2))
        _mock_check(draw, cx, cy - radius * 0.42, int(26 * scale),
                    colors["green"], scale)
        centre = "0.0s" if total_ms >= 1000 else "0ms"
    elif total_ms >= 1000:
        centre = f"{remaining / 1000:.1f}s"
    else:
        centre = f"{int(round(remaining))}ms"
    _mock_text(draw, (cx, cy + radius * 0.38), centre,
               radius * 1.7, int(min(52 * scale, radius * 0.42)), scale,
               colors["green"] if fired else colors["ink"],
               anchor="mm", kind="mono")
    # Callback queue rows on the right.
    rows = _mock_labels(labels, ("Timer starts", "Callback queued",
                                 "Callback runs"), 3)
    rows_x = ix0 + ring_w + int(26 * scale)
    rows_w = ix1 - rows_x
    if rows_w < 160 * scale:
        return
    row_gap = int(14 * scale)
    row_h = (height - row_gap * (len(rows) - 1)) / len(rows)
    active = 2 if fired else 1 if p > 0.18 else 0
    for i, label in enumerate(rows):
        alpha, slide = _row_reveal(p, i, len(rows))
        if alpha <= 0:
            continue
        ry0 = iy0 + i * (row_h + row_gap) + slide * 30 * scale
        ry1 = ry0 + row_h
        rcy = (ry0 + ry1) / 2
        is_active = i == active
        pulse = 0.5 + 0.5 * math.sin(t * 4.0) if is_active else 0
        _rounded(draw, [rows_x, ry0, ix1, ry1], int(20 * scale),
                 fill=(26, 26, 34, int(255 * alpha)),
                 outline=_rgba(colors["green"] if i == 2 and fired else
                               colors["cyan"] if is_active else
                               colors["panel_edge"],
                               int((150 + 105 * pulse) * alpha)),
                 width=max(int(3 * scale), 2))
        badge_r = min(int(27 * scale), row_h * 0.34)
        bcx = rows_x + int(48 * scale)
        if i == 2 and fired:
            pop = ease_out_back(clamp01((p - 0.97) / 0.03 + 0.6))
            r = badge_r * min(pop, 1.1)
            draw.ellipse([bcx - r, rcy - r, bcx + r, rcy + r],
                         fill=_rgba(colors["green"], 255))
            _mock_check(draw, bcx, rcy, r * 0.55, (10, 16, 10), scale)
        elif is_active and i == 1:
            # Waiting spinner: arc rotates with t while queued.
            start = (t * 240) % 360
            draw.arc([bcx - badge_r, rcy - badge_r, bcx + badge_r,
                      rcy + badge_r], start=start, end=start + 250,
                     fill=_rgba(colors["cyan"], 255),
                     width=max(int(6 * scale), 3))
        else:
            draw.ellipse([bcx - badge_r, rcy - badge_r, bcx + badge_r,
                          rcy + badge_r],
                         outline=_rgba(colors["cyan"], int(255 * alpha)),
                         width=max(int(3 * scale), 2))
            draw.text((bcx, rcy), str(i + 1),
                      font=font("bold", int(badge_r * 1.05)),
                      fill=_rgba(colors["cyan"], int(255 * alpha)),
                      anchor="mm")
        _mock_label(draw, (rows_x + int(96 * scale), rcy), label,
                    rows_w - int(120 * scale), row_h,
                    int(min(33 * scale, row_h * 0.42)), scale,
                    colors["ink"])
    # Progress thread under the queue: dots travel toward firing.
    if p > 0.1:
        travel = (t * 0.35) % 1.0
        px = rows_x + rows_w * travel
        r = int(8 * scale)
        draw.ellipse([px - r, iy1 - r, px + r, iy1 + r],
                     fill=_rgba(colors["amber"], 190))


def _mock_debounce(draw, box, p, t, scale, colors, labels, stage,
                   scene_text=""):
    """Debounce: keystrokes land one by one, each resetting the wait
    bar; the burst coalesces through a funnel into exactly one call.
    Cursor, chip bob and the call pulse run on t after p settles."""
    text = " ".join([str(label or "") for label in labels or ()]
                    + [scene_text])
    inner = _mock_panel(draw, box, scale, colors, "Debounce",
                        accent=colors["violet"])
    ix0, iy0, ix1, iy1 = inner
    width, height = ix1 - ix0, iy1 - iy0
    call_match = re.search(r"\b([A-Za-z_$][\w$]*)\s*\(\s*\)", text)
    call_name = call_match.group(1) if call_match else "search"
    if call_name.lower() in ("debounce", "settimeout", "function"):
        call_name = "search"
    word = "hello"
    keys = len(word)
    # Input field with the typed query + blinking cursor.
    field_h = min(int(76 * scale), height * 0.24)
    field = (ix0, iy0, ix1, iy0 + field_h)
    _rounded(draw, list(field), int(20 * scale), fill=(10, 10, 15, 255),
             outline=_rgba(colors["cyan"], 255),
             width=max(int(3 * scale), 2))
    typed_count = int(clamp01(p / 0.48) * keys)
    typed = word[:typed_count]
    fit = _mock_text(draw, (ix0 + int(30 * scale),
                            (field[1] + field[3]) / 2),
                     typed or "Type to search", width * 0.55,
                     int(min(36 * scale, field_h * 0.5)), scale,
                     colors["ink"] if typed else colors["muted"],
                     kind="mono")
    if int(t / 0.45) % 2 == 0:
        cx = ix0 + int(30 * scale) + fit["width"] + int(8 * scale)
        inset = field_h * 0.28
        draw.rectangle([cx, field[1] + inset,
                        cx + max(int(5 * scale), 2), field[3] - inset],
                       fill=_rgba(colors["cyan"], 255))
    # Wait bar inside the field's right side: fills after each
    # keystroke, resets on the next, completes once typing stops.
    bar_w = width * 0.30
    bar_x1 = ix1 - int(28 * scale)
    bar_x0 = bar_x1 - bar_w
    bar_cy = (field[1] + field[3]) / 2
    bar_h = max(int(16 * scale), 6)
    _rounded(draw, [bar_x0, bar_cy - bar_h / 2, bar_x1,
                    bar_cy + bar_h / 2], int(bar_h / 2),
             fill=(52, 54, 66, 255))
    if p < 0.48:  # resetting between keystrokes
        cycle = (p / 0.48 * keys) % 1.0
        fill_frac = cycle * 0.85
    else:  # final wait runs to completion
        fill_frac = ease_out_cubic(clamp01((p - 0.48) / 0.34))
    if fill_frac > 0.02:
        _rounded(draw, [bar_x0, bar_cy - bar_h / 2,
                        bar_x0 + bar_w * fill_frac, bar_cy + bar_h / 2],
                 int(bar_h / 2),
                 fill=_rgba(colors["green"] if fill_frac >= 1
                            else colors["amber"], 255))
    _mock_text(draw, (bar_x0, bar_cy + int(27 * scale)), "wait",
               bar_w, int(24 * scale), scale, colors["muted"])
    # Keystroke chips drop in, then coalesce to the centre funnel.
    mid_top = field[3] + int(18 * scale)
    call_h = min(int(84 * scale), height * 0.27)
    call_y0 = iy1 - call_h
    mid_h = call_y0 - mid_top - int(14 * scale)
    chip_r = min(int(34 * scale), mid_h * 0.34, width / (keys * 2.6))
    coalesce = ease_in_out_cubic(clamp01((p - 0.55) / 0.27))
    centre_x = (ix0 + ix1) / 2
    funnel_y = mid_top + mid_h * 0.82
    for i, letter in enumerate(word):
        land = ease_out_back(clamp01((p - 0.06 - i * 0.085) / 0.16))
        if land <= 0:
            continue
        slot_x = ix0 + width * (i + 0.5) / keys
        start_y = mid_top + mid_h * 0.34
        drop = (1 - min(land, 1.0)) * mid_h * 0.4
        bob = math.sin(t * 2.4 + i * 1.3) * 3 * scale * (1 - coalesce)
        x = slot_x + (centre_x - slot_x) * coalesce
        y = start_y - drop + bob + (funnel_y - start_y) * coalesce
        r = chip_r * min(land, 1.12) * (1 - 0.45 * coalesce)
        if coalesce > 0.05:  # trail into the funnel
            draw.line([(slot_x, start_y), (x, y)],
                      fill=_rgba(colors["violet"],
                                 int(120 * (1 - coalesce))),
                      width=max(int(3 * scale), 2))
        draw.ellipse([x - r, y - r, x + r, y + r],
                     fill=_rgba(colors["cyan"] if i % 2 == 0
                                else colors["violet"], 255))
        draw.text((x, y), letter, font=font("bold", int(r * 1.05)),
                  fill=(10, 10, 14, 255), anchor="mm")
    # Funnel mouth + one travelling dot into the call card.
    if p > 0.5:
        fw = int(90 * scale)
        draw.polygon([(centre_x - fw, funnel_y - int(6 * scale)),
                      (centre_x + fw, funnel_y - int(6 * scale)),
                      (centre_x + int(16 * scale), call_y0),
                      (centre_x - int(16 * scale), call_y0)],
                     outline=_rgba(colors["amber"], 200),
                     width=max(int(3 * scale), 2))
        travel = (t * 0.5) % 1.0
        dy = funnel_y + (call_y0 - funnel_y) * travel
        r = int(9 * scale)
        draw.ellipse([centre_x - r, dy - r, centre_x + r, dy + r],
                     fill=_rgba(colors["amber"], 230))
    # Exactly one call lands.
    call_p = ease_out_back(clamp01((p - 0.82) / 0.16))
    card_w = min(width * 0.72, int(620 * scale))
    card_x0 = centre_x - card_w / 2
    slide = (1 - clamp01(call_p)) * 26 * scale
    glow = 0.5 + 0.5 * math.sin(t * 3.6)
    _rounded(draw, [card_x0, call_y0 + slide, card_x0 + card_w,
                    iy1 + slide], int(22 * scale),
             fill=(14, 28, 20, 255),
             outline=_rgba(colors["green"],
                           int(140 + 115 * glow) if call_p > 0 else 90),
             width=max(int(3 * scale), 2))
    ccy = (call_y0 + iy1) / 2 + slide
    if call_p > 0.2:
        r = min(int(28 * scale), call_h * 0.34) * min(call_p, 1.1)
        bcx = card_x0 + int(52 * scale)
        draw.ellipse([bcx - r, ccy - r, bcx + r, ccy + r],
                     fill=_rgba(colors["green"], 255))
        _mock_check(draw, bcx, ccy, r * 0.55, (10, 16, 10), scale)
        _mock_text(draw, (card_x0 + int(100 * scale), ccy),
                   f"{call_name}() called once",
                   card_w - int(220 * scale),
                   int(min(36 * scale, call_h * 0.44)), scale,
                   colors["ink"], kind="mono")
        _mock_pill(draw, (card_x0 + card_w - int(118 * scale),
                          ccy - int(27 * scale),
                          card_x0 + card_w - int(18 * scale),
                          ccy + int(27 * scale)),
                   f"{keys} \u2192 1", scale, colors["amber"],
                   (16, 12, 6))
    else:
        _mock_text(draw, (centre_x, ccy), "waiting for typing to stop",
                   card_w - int(60 * scale),
                   int(min(30 * scale, call_h * 0.4)), scale,
                   colors["muted"], anchor="mm")


def _mock_test(draw, box, p, t, scale, colors, labels, stage,
               scene_text=""):
    """Assert rows run one by one: spinner, then a drawn check for a
    pass and a red X (with a small shake) for the failing row, and a
    passed/failed summary pill. The active row pulses on t."""
    text = " ".join([str(label or "") for label in labels or ()]
                    + [scene_text]).lower()
    inner = _mock_panel(draw, box, scale, colors, "Tests",
                        accent=colors["green"])
    ix0, iy0, ix1, iy1 = inner
    width, height = ix1 - ix0, iy1 - iy0
    cleaned = _mock_labels(labels, (), 3)
    rows = []
    for label in cleaned:
        if re.match(r"(assert|expect)\b", label, flags=re.IGNORECASE):
            rows.append(label)
        else:
            rows.append("assert " + label[:1].lower() + label[1:])
    for default in ("expect(total).toBe(3)", "assert user is saved",
                    "expect(error).toBeNull()"):
        if len(rows) >= 3:
            break
        rows.append(default)
    all_pass = "all pass" in text or "all passing" in text
    fail_index = -1 if all_pass else len(rows) - 1
    summary_h = min(int(64 * scale), height * 0.20)
    rows_h = height - summary_h - int(18 * scale)
    row_gap = int(14 * scale)
    row_h = (rows_h - row_gap * (len(rows) - 1)) / len(rows)
    passed = failed = 0
    for i, label in enumerate(rows):
        alpha, slide = _row_reveal(p, i, len(rows))
        if alpha <= 0:
            continue
        # Each row runs, then resolves: pass check / fail X.
        resolve = clamp01((p - 0.22 - i * 0.20) / 0.20)
        is_fail = i == fail_index
        if resolve >= 1:
            if is_fail:
                failed += 1
            else:
                passed += 1
        shake = 0.0
        if is_fail and 0.9 < resolve < 1.0:
            shake = math.sin(resolve * 60) * 4 * scale
        ry0 = iy0 + i * (row_h + row_gap) + slide * 30 * scale
        ry1 = ry0 + row_h
        rcy = (ry0 + ry1) / 2
        running = 0 < resolve < 1
        pulse = 0.5 + 0.5 * math.sin(t * 4.5) if running else 0
        outline = (colors["red"] if is_fail and resolve >= 1 else
                   colors["green"] if resolve >= 1 else
                   colors["cyan"] if running else colors["panel_edge"])
        _rounded(draw, [ix0 + shake, ry0, ix1 + shake, ry1],
                 int(20 * scale), fill=(26, 26, 34, int(255 * alpha)),
                 outline=_rgba(outline,
                               int((150 + 105 * pulse) * alpha)),
                 width=max(int(3 * scale), 2))
        badge_r = min(int(27 * scale), row_h * 0.34)
        bcx = ix0 + shake + int(48 * scale)
        if resolve >= 1 and is_fail:
            draw.ellipse([bcx - badge_r, rcy - badge_r, bcx + badge_r,
                          rcy + badge_r],
                         fill=_rgba(colors["red"], 255))
            _mock_x(draw, bcx, rcy, badge_r * 0.5, (255, 255, 255),
                    scale)
        elif resolve >= 1:
            draw.ellipse([bcx - badge_r, rcy - badge_r, bcx + badge_r,
                          rcy + badge_r],
                         fill=_rgba(colors["green"], 255))
            _mock_check(draw, bcx, rcy, badge_r * 0.55, (10, 16, 10),
                        scale)
        elif running:
            start = (t * 300) % 360
            draw.arc([bcx - badge_r, rcy - badge_r, bcx + badge_r,
                      rcy + badge_r], start=start, end=start + 250,
                     fill=_rgba(colors["cyan"], 255),
                     width=max(int(6 * scale), 3))
        else:
            draw.ellipse([bcx - badge_r, rcy - badge_r, bcx + badge_r,
                          rcy + badge_r],
                         outline=_rgba(colors["muted"],
                                       int(200 * alpha)),
                         width=max(int(3 * scale), 2))
        status = ("FAIL" if is_fail else "PASS") if resolve >= 1 else \
            "RUN" if running else "QUEUED"
        status_color = (colors["red"] if status == "FAIL" else
                        colors["green"] if status == "PASS" else
                        colors["muted"])
        pill_w = int(150 * scale)
        _mock_text(draw, (ix0 + shake + int(96 * scale), rcy), label,
                   width - pill_w - int(140 * scale),
                   int(min(32 * scale, row_h * 0.42)), scale,
                   colors["ink"], kind="mono")
        _mock_pill(draw, (ix1 + shake - pill_w, rcy - int(26 * scale),
                          ix1 + shake - int(14 * scale),
                          rcy + int(26 * scale)),
                   status, scale, status_color, (10, 12, 10))
    # Summary pill + progress thread.
    summary_y0 = iy1 - summary_h
    done_p = ease_out_cubic(clamp01((p - 0.78) / 0.18))
    _rounded(draw, [ix0, summary_y0, ix1, iy1], int(20 * scale),
             fill=(18, 20, 28, 255),
             outline=_rgba(colors["panel_edge"], 255),
             width=max(int(2 * scale), 1))
    bar_x0, bar_x1 = ix0 + int(28 * scale), ix1 - int(28 * scale)
    bar_y = iy1 - int(13 * scale)
    _rounded(draw, [bar_x0, bar_y - int(6 * scale), bar_x1,
                    bar_y + int(6 * scale)], int(6 * scale),
             fill=(52, 54, 66, 255))
    if p > 0.02:
        _rounded(draw, [bar_x0, bar_y - int(6 * scale),
                        bar_x0 + (bar_x1 - bar_x0) * ease_out_cubic(p),
                        bar_y + int(6 * scale)], int(6 * scale),
                 fill=_rgba(colors["green"] if not failed
                            else colors["amber"], 255))
    if done_p > 0:
        summary = f"{passed} passed" + (f" \u00b7 {failed} failed"
                                         if failed else " \u00b7 all green")
        _mock_text(draw, (ix0 + int(28 * scale),
                          summary_y0 + summary_h * 0.34), summary,
                   width - int(240 * scale),
                   int(min(34 * scale, summary_h * 0.5)), scale,
                   colors["green"] if not failed else colors["amber"])
        travel = (t * 0.4) % 1.0
        px = bar_x0 + (bar_x1 - bar_x0) * travel
        r = int(8 * scale)
        draw.ellipse([px - r, bar_y - r, px + r, bar_y + r],
                     fill=_rgba(colors["cyan"], 210))


def _mock_chart(draw, box, p, t, scale, colors, labels, stage,
                scene_text=""):
    """Measured-results bars from real percentages in the labels /
    scene text only. With no real values this never invents a chart:
    it falls back to the transform mock for type scenes, else the
    phone mock."""
    values = _measured_percentages(labels, scene_text)
    if not values:
        text = " ".join([str(label or "") for label in labels or ()]
                        + [scene_text]).lower()
        if _keyword_hits(_TRANSFORM_STRONG, text) or \
                _keyword_hits(_TRANSFORM_KEYWORDS, text) >= 2:
            _mock_transform(draw, box, p, t, scale, colors, labels, stage)
        else:
            _mock_diagram(draw, box, p, t, scale, colors, labels,
                          stage, scene_text=scene_text)
        return
    inner = _mock_panel(draw, box, scale, colors, "Measured results")
    ix0, iy0, ix1, iy1 = inner
    base_y = iy1 - int(58 * scale)
    top_y = iy0 + int(54 * scale)
    draw.line([(ix0, base_y), (ix1, base_y)],
              fill=_rgba(colors["muted"], 160),
              width=max(int(3 * scale), 2))
    # Faint gridlines (unlabelled: the only numbers shown are real).
    for frac in (0.25, 0.5, 0.75, 1.0):
        gy = base_y - (base_y - top_y) * frac
        draw.line([(ix0, gy), (ix1, gy)], fill=(255, 255, 255, 22),
                  width=1)
    # Travelling pulse along the baseline keeps settled bars alive
    # without moving their (truthful) heights.
    travel = (t * 0.22) % 1.0
    px = ix0 + (ix1 - ix0) * travel
    r = int(8 * scale) * (1 + 0.3 * math.sin(t * 5))
    draw.ellipse([px - r, base_y - r, px + r, base_y + r],
                 fill=_rgba(colors["amber"], 200))
    ceiling = max(100.0, max(value for value, _, _ in values))
    slot = (ix1 - ix0) / len(values)
    points = []
    for i, (value, name, display) in enumerate(values):
        grow = ease_out_cubic(clamp01((p - i * 0.12) / 0.5))
        bar_w = min(slot * 0.52, 132 * scale)
        bx0 = ix0 + i * slot + (slot - bar_w) / 2
        by0 = base_y - (base_y - top_y) * (value / ceiling) * grow
        color = colors["cyan"] if i % 2 == 0 else colors["violet"]
        _rounded(draw, [bx0, by0, bx0 + bar_w, base_y], int(14 * scale),
                 fill=_rgba(color, 235))
        points.append((bx0 + bar_w / 2, by0))
        if grow > 0.12:
            # The real measured value, shown whole — no count-up
            # through numbers that were never measured.
            _mock_text(draw, (bx0 + bar_w / 2, by0 - int(28 * scale)),
                       display, slot - int(12 * scale),
                       int(32 * scale), scale, color, anchor="mm")
            ring_r = int(10 * scale) * (1 + 0.35 * math.sin(t * 4 + i * 1.3))
            draw.ellipse([bx0 + bar_w / 2 - ring_r, by0 - ring_r,
                          bx0 + bar_w / 2 + ring_r, by0 + ring_r],
                         outline=_rgba(colors["amber"], 170),
                         width=max(int(3 * scale), 2))
        _mock_text(draw, (bx0 + bar_w / 2, base_y + int(32 * scale)), name,
                   slot - int(12 * scale), int(27 * scale), scale,
                   colors["muted"], anchor="mm", kind="regular")
    if len(points) > 1 and p > 0.35:  # trend line across bar tops
        line_p = clamp01((p - 0.35) / 0.55)
        total = len(points) - 1
        upto = line_p * total
        drawn = points[:int(upto) + 1]
        if int(upto) < total:
            a, b = points[int(upto)], points[int(upto) + 1]
            f = upto - int(upto)
            drawn = drawn + [(a[0] + (b[0] - a[0]) * f,
                              a[1] + (b[1] - a[1]) * f)]
        if len(drawn) > 1:
            draw.line(drawn, fill=(255, 255, 255, 235),
                      width=max(int(5 * scale), 3))
            hx, hy = drawn[-1]
            r = int(11 * scale) * (1 + 0.25 * math.sin(t * 5))
            draw.ellipse([hx - r, hy - r, hx + r, hy + r],
                         fill=_rgba(colors["amber"], 255))


def _mock_chat(draw, box, p, t, scale, colors, labels, stage):
    inner = _mock_panel(draw, box, scale, colors, "Messages")
    ix0, iy0, ix1, iy1 = inner
    lines = _mock_labels(labels, ("Did you see this?",
                                  "Yes — checking now",
                                  "Done, it worked"), 3)
    row_h = (iy1 - iy0) / (len(lines) + 0.7)
    for i, label in enumerate(lines):
        alpha, slide = _row_reveal(p, i, len(lines))
        if alpha <= 0:
            continue
        mine = i % 2 == 1
        bubble_w = (ix1 - ix0) * 0.74
        bx0 = ix1 - bubble_w if mine else ix0
        bx0 += (slide * 60 * scale) * (1 if mine else -1)
        by0 = iy0 + i * row_h
        by1 = by0 + row_h - int(18 * scale)
        _rounded(draw, [bx0, by0, bx0 + bubble_w, by1], int(24 * scale),
                 fill=_rgba(colors["cyan"] if mine else (38, 38, 48),
                            int(255 * alpha)))
        _mock_label(draw, (bx0 + int(28 * scale), (by0 + by1) / 2), label,
                    bubble_w - int(56 * scale), by1 - by0,
                    int(31 * scale), scale,
                    (12, 12, 10) if mine else colors["ink"])
    if p > 0.75:  # typing dots: the conversation is alive
        cy = iy1 - row_h * 0.35
        for i in range(3):
            r = int(10 * scale) * (1 + 0.45 * max(
                math.sin(t * 6 - i * 0.9), 0))
            cx = ix0 + int((40 + i * 44) * scale)
            draw.ellipse([cx - r, cy - r, cx + r, cy + r],
                         fill=_rgba(colors["muted"], 255))


def _mock_settings(draw, box, p, t, scale, colors, labels, stage):
    inner = _mock_panel(draw, box, scale, colors, "Settings")
    ix0, iy0, ix1, iy1 = inner
    rows = _mock_labels(labels, ("Notifications", "Privacy",
                                 "Dark mode"), 3)
    row_h = (iy1 - iy0) / max(len(rows), 1)
    for i, label in enumerate(rows):
        alpha, slide = _row_reveal(p, i, len(rows))
        if alpha <= 0:
            continue
        ry0 = iy0 + i * row_h + slide * 30 * scale
        ry1 = ry0 + row_h - int(14 * scale)
        cy = (ry0 + ry1) / 2
        _rounded(draw, [ix0, ry0, ix1, ry1], int(20 * scale),
                 fill=(26, 26, 34, int(255 * alpha)),
                 outline=_rgba(colors["panel_edge"], int(255 * alpha)),
                 width=max(int(2 * scale), 1))
        _mock_avatar(draw, ix0 + int(48 * scale), cy, int(27 * scale),
                     colors["violet"] if i % 2 else colors["cyan"],
                     label[:1].upper(), scale)
        _mock_label(draw, (ix0 + int(96 * scale), cy), label,
                    (ix1 - ix0) - int(320 * scale), ry1 - ry0,
                    int(33 * scale), scale, colors["ink"])
        # Toggle flips on, staggered; knob travels, track recolours.
        flip = ease_in_out_cubic(clamp01((p - 0.3 - i * 0.18) / 0.3))
        on = flip if i % 2 == 0 else 1 - flip
        track_w, track_h = int(118 * scale), int(58 * scale)
        tx1, tx0 = ix1 - int(10 * scale), ix1 - int(10 * scale) - track_w
        track = _lerp((70, 72, 84), colors["green"], on)
        _rounded(draw, [tx0, cy - track_h / 2, tx1, cy + track_h / 2],
                 int(track_h / 2), fill=_rgba(track, 255))
        knob_r = track_h / 2 - int(7 * scale)
        kx = tx0 + track_h / 2 + on * (track_w - track_h)
        draw.ellipse([kx - knob_r, cy - knob_r, kx + knob_r, cy + knob_r],
                     fill=(248, 248, 244, 255))


def _mock_phone(draw, box, p, t, scale, colors, labels, stage):
    """Generic phone/app card: notifications + progress ring."""
    inner = _mock_panel(draw, box, scale, colors, "App")
    ix0, iy0, ix1, iy1 = inner
    phone_w = min((ix1 - ix0) * 0.44, 340 * scale)
    px0, py0, px1, py1 = ix0, iy0, ix0 + phone_w, iy1
    _rounded(draw, [px0, py0, px1, py1], int(34 * scale),
             fill=(24, 24, 32, 255), outline=_rgba(colors["muted"], 170),
             width=max(int(3 * scale), 2))
    phone_h = py1 - py0
    _mock_text(draw, ((px0 + px1) / 2, py0 + phone_h * 0.16), "Today",
               phone_w - int(40 * scale), int(34 * scale), scale,
               colors["ink"], anchor="mm")
    ring_c = ((px0 + px1) / 2, py0 + phone_h * 0.58)
    ring_r = min(int(74 * scale), phone_h * 0.26, phone_w * 0.34)
    draw.arc([ring_c[0] - ring_r, ring_c[1] - ring_r,
              ring_c[0] + ring_r, ring_c[1] + ring_r], start=0, end=360,
             fill=(52, 54, 66, 255), width=max(int(14 * scale), 4))
    draw.arc([ring_c[0] - ring_r, ring_c[1] - ring_r,
              ring_c[0] + ring_r, ring_c[1] + ring_r], start=-90,
             end=-90 + 360 * ease_out_cubic(p),
             fill=_rgba(colors["cyan"], 255),
             width=max(int(14 * scale), 4))
    _mock_text(draw, ring_c, f"{int(100 * ease_out_cubic(p))}%",
               phone_w - int(60 * scale), int(40 * scale), scale,
               colors["cyan"], anchor="mm")
    cards_x0 = ix0 + phone_w + int(28 * scale)
    if ix1 - cards_x0 < 200 * scale:
        return
    rows = _mock_labels(labels, ("New update ready", "Sync complete",
                                 "Tip of the day"), 3)
    row_h = (iy1 - iy0 - int(24 * scale)) / 3
    for i, label in enumerate(rows):
        alpha, slide = _row_reveal(p, i, 3)
        if alpha <= 0:
            continue
        ry0 = iy0 + i * (row_h + int(12 * scale)) + slide * 36 * scale
        ry1 = ry0 + row_h
        cy = (ry0 + ry1) / 2
        _rounded(draw, [cards_x0, ry0, ix1, ry1], int(20 * scale),
                 fill=(26, 26, 34, int(255 * alpha)),
                 outline=_rgba(colors["panel_edge"], int(255 * alpha)),
                 width=max(int(2 * scale), 1))
        _mock_avatar(draw, cards_x0 + int(46 * scale), cy, int(28 * scale),
                     colors["cyan"] if i % 2 == 0 else colors["violet"],
                     label[:1].upper(), scale)
        _mock_label(draw, (cards_x0 + int(94 * scale), cy), label,
                    (ix1 - cards_x0) - int(120 * scale), ry1 - ry0,
                    int(31 * scale), scale, colors["ink"])


def _dashed_line(draw, a, b, color, scale, dash=14, gap=10):
    ax, ay = a
    bx, by = b
    length = math.hypot(bx - ax, by - ay)
    if length <= 0:
        return
    ux, uy = (bx - ax) / length, (by - ay) / length
    pos = 0.0
    while pos < length:
        end = min(pos + dash * scale, length)
        draw.line([(ax + ux * pos, ay + uy * pos),
                   (ax + ux * end, ay + uy * end)],
                  fill=color, width=max(int(3 * scale), 2))
        pos = end + gap * scale


def _mock_server_chip(draw, box, state, boot_p, t, scale, colors,
                      index):
    x0, y0, x1, y1 = box
    if x1 - x0 < 24 * scale or y1 - y0 < 24 * scale:
        return
    bob = math.sin(t * 2.0 + index * 1.3) * 2 * scale
    y0, y1 = y0 + bob, y1 + bob
    ready = state == "ready"
    held = state == "held"
    ghost = state == "ghost"
    outline = (colors["green"] if ready else colors["violet"]
               if held else colors["amber"] if state == "booting"
               else colors["muted"])
    fill = (18, 30, 22, 255) if ready else (24, 20, 38, 255) \
        if held else (22, 22, 30, 255)
    if ghost:
        _dashed_line(draw, (x0, y0), (x1, y0),
                     _rgba(colors["muted"], 170), scale)
        _dashed_line(draw, (x0, y1), (x1, y1),
                     _rgba(colors["muted"], 170), scale)
        _dashed_line(draw, (x0, y0), (x0, y1),
                     _rgba(colors["muted"], 170), scale)
        _dashed_line(draw, (x1, y0), (x1, y1),
                     _rgba(colors["muted"], 170), scale)
        _mock_text(draw, ((x0 + x1) / 2, (y0 + y1) / 2), "+",
                   x1 - x0, int(min(44 * scale, (y1 - y0) * 0.5)),
                   scale, colors["muted"], anchor="mm")
        return
    pop = ease_out_back(clamp01(boot_p)) if state == "booting" else 1.0
    inset = (1 - min(pop, 1.0)) * (x1 - x0) * 0.12
    _rounded(draw, [x0 + inset, y0 + inset * 0.5, x1 - inset,
                    y1 - inset * 0.5], int(18 * scale), fill=fill,
             outline=_rgba(outline, 255),
             width=max(int(3 * scale), 2))
    led_r = max(min(int(11 * scale), (y1 - y0) * 0.14), 1)
    pulse = 0.55 + 0.45 * math.sin(t * 4.0 + index * 1.7)
    led = colors["green"] if ready else colors["violet"] if held \
        else colors["amber"]
    draw.ellipse([x0 + int(22 * scale) - led_r,
                  (y0 + y1) / 2 - led_r,
                  x0 + int(22 * scale) + led_r,
                  (y0 + y1) / 2 + led_r],
                 fill=_rgba(led, int(160 + 95 * pulse)))
    if state == "booting":
        start = (t * 260 + index * 60) % 360
        r = led_r * 2.1
        draw.arc([x0 + int(22 * scale) - r, (y0 + y1) / 2 - r,
                  x0 + int(22 * scale) + r, (y0 + y1) / 2 + r],
                 start=start, end=start + 240,
                 fill=_rgba(colors["amber"], 255),
                 width=max(int(5 * scale), 2))
    if (y1 - y0) > 64 * scale:
        _mock_text(draw, (x0 + int(48 * scale), (y0 + y1) / 2),
                   f"i-{index + 1}", (x1 - x0) - int(90 * scale),
                   int(min(30 * scale, (y1 - y0) * 0.36)), scale,
                   colors["ink"], kind="mono")
        for slot in range(2):
            sy = y0 + (y1 - y0) * (0.30 + slot * 0.34)
            draw.line([(x1 - int(58 * scale), sy),
                       (x1 - int(22 * scale), sy)],
                      fill=_rgba(colors["muted"], 150),
                      width=max(int(5 * scale), 2))
    if ready:
        _mock_check(draw, x1 - int(34 * scale), y0 + int(24 * scale),
                    int(13 * scale), colors["green"], scale)


def _autoscale_mode(labels, stage, scene_text):
    text = " ".join([str(label or "") for label in labels or ()]
                    + [scene_text or ""]).lower()
    if any(k in text for k in ("cooldown", "scale-in", "scale in",
                                "flapping", "flap")) and stage >= 3:
        return "cooldown"
    if stage == 1:
        return "signals"
    if stage == 2:
        return "scaleout"
    if stage >= 3:
        return "cooldown"
    return "arc"


def _mock_autoscale(draw, box, p, t, scale, colors, labels, stage,
                    scene_text=""):
    """Autoscaling mechanism simulation (4.5/10 review): CPU flat
    at 20%, queue climbing to 5,000, instances scaling 2 -> 6 on
    backlog, scale-in held by cooldown. Fixed simulation labels —
    illustrative scenario, not invented measured data. Stage 1
    signals, 2 scale-out, 3 cooldown, 0/9 full arc."""
    mode = _autoscale_mode(labels, stage, scene_text)
    inner = _mock_panel(draw, box, scale, colors,
                        "Autoscaler · simulation",
                        accent=colors["amber"])
    ix0, iy0, ix1, iy1 = inner
    width, height = ix1 - ix0, iy1 - iy0
    status_h = max(min(height * 0.18, 64 * scale), 38 * scale)
    main_y1 = iy1 - status_h - int(14 * scale)
    wide = width / max(height, 1) >= 2.6
    if wide:
        cpu_box = (ix0, iy0, ix0 + width * 0.23, main_y1)
        queue_box = (ix0 + width * 0.25, iy0,
                     ix0 + width * 0.52, main_y1)
        fleet_box = (ix0 + width * 0.54, iy0, ix1, main_y1)
    else:
        left_w = width * 0.38
        mid = iy0 + (main_y1 - iy0) * 0.48
        cpu_box = (ix0, iy0, ix0 + left_w, mid - int(8 * scale))
        queue_box = (ix0, mid + int(8 * scale), ix0 + left_w,
                     main_y1)
        fleet_box = (ix0 + left_w + int(20 * scale), iy0, ix1,
                     main_y1)
    # Timeline values by mode.
    if mode == "signals":
        queue = 200 + 4800 * ease_out_cubic(clamp01(p / 0.8))
        instances = 2
        boot = [1.0, 1.0, 0, 0, 0, 0]
        status = "CPU calm · queue says scale"
    elif mode == "scaleout":
        queue = 5000 - 4400 * ease_in_out_cubic(
            clamp01((p - 0.25) / 0.65))
        instances = 2 + int(clamp01((p - 0.15) / 0.6) * 4.999)
        boot = [1.0, 1.0] + [clamp01((p - 0.18 - i * 0.13) / 0.18)
                             for i in range(4)]
        status = "backlog per instance → scale-out"
    elif mode == "cooldown":
        queue = 600 - 350 * ease_out_cubic(clamp01(p / 0.4)) \
            + 500 * ease_out_cubic(clamp01((p - 0.72) / 0.28))
        instances = 6
        boot = [1.0] * 6
        status = "scale-in delayed — cooldown holds capacity"
    else:  # full arc
        if p < 0.42:
            queue = 200 + 4800 * ease_out_cubic(clamp01(p / 0.42))
            instances, boot = 2, [1.0, 1.0, 0, 0, 0, 0]
            status = "CPU calm · queue says scale"
        elif p < 0.72:
            queue = 5000 - 4400 * ease_in_out_cubic(
                clamp01((p - 0.42) / 0.30))
            instances = 2 + int(clamp01((p - 0.42) / 0.28) * 4.999)
            boot = [1.0, 1.0] + [
                clamp01((p - 0.44 - i * 0.06) / 0.12)
                for i in range(4)]
            status = "backlog per instance → scale-out 2 → 6"
        else:
            queue = 600 - 300 * ease_out_cubic(
                clamp01((p - 0.72) / 0.14)) + 450 * ease_out_cubic(
                clamp01((p - 0.88) / 0.12))
            instances, boot = 6, [1.0] * 6
            status = "cooldown prevents flapping"
    # CPU card: flat line at 20%, dashed 70% target far above.
    for card, title, value, accent in (
            (cpu_box, "CPU", "20%", colors["cyan"]),
            (queue_box, "QUEUE", f"{int(round(queue)):,}",
             colors["red"] if queue > 1000 else colors["amber"])):
        x0, y0, x1, y1 = card
        _rounded(draw, [x0, y0, x1, y1], int(20 * scale),
                 fill=(22, 22, 30, 255),
                 outline=_rgba(accent, 220),
                 width=max(int(3 * scale), 2))
        narrow = (x1 - x0) < int(340 * scale)
        _mock_text(draw, (x0 + int(24 * scale), y0 + int(28 * scale)),
                   title, (x1 - x0) * (0.42 if narrow else 0.5),
                   int(min(26 * scale, (y1 - y0) * 0.16)), scale,
                   colors["muted"])
        _mock_text(draw, (x1 - int(24 * scale),
                          y0 + int((58 if narrow else 30) * scale)),
                   value, (x1 - x0) * 0.58,
                   int(min(38 * scale, (y1 - y0) * 0.22)), scale,
                   accent, anchor="rm", kind="mono")
    x0, y0, x1, y1 = cpu_box
    plot = (x0 + int(24 * scale), y0 + (y1 - y0) * 0.42,
            x1 - int(24 * scale), y1 - int(22 * scale))
    target_y = plot[3] - (plot[3] - plot[1]) * 0.70
    _dashed_line(draw, (plot[0], target_y), (plot[2], target_y),
                 _rgba(colors["muted"], 170), scale)
    _mock_text(draw, (plot[0], target_y - int(16 * scale)),
               "target 70%", int(180 * scale), int(22 * scale),
               scale, colors["muted"], kind="mono")
    flat_y = plot[3] - (plot[3] - plot[1]) * 0.20
    points = [(plot[0] + (plot[2] - plot[0]) * i / 24,
               flat_y + math.sin(i * 1.7) * 2 * scale)
              for i in range(25)]
    draw.line(points, fill=_rgba(colors["cyan"], 255),
              width=max(int(5 * scale), 2))
    travel = (t * 0.22) % 1.0
    px = plot[0] + (plot[2] - plot[0]) * travel
    draw.ellipse([px - 8 * scale, flat_y - 8 * scale,
                  px + 8 * scale, flat_y + 8 * scale],
                 fill=_rgba(colors["amber"], 230))
    _mock_pill(draw, (x0 + int(20 * scale),
                      y1 - int(52 * scale),
                      x0 + int(190 * scale), y1 - int(14 * scale)),
               "no signal", scale, colors["panel_edge"],
               colors["muted"])
    # Queue card: climbing area to 5,000, threshold at 1,000.
    x0, y0, x1, y1 = queue_box
    plot = (x0 + int(24 * scale), y0 + (y1 - y0) * 0.42,
            x1 - int(24 * scale), y1 - int(22 * scale))
    thresh_y = plot[3] - (plot[3] - plot[1]) * 0.20
    _dashed_line(draw, (plot[0], thresh_y), (plot[2], thresh_y),
                 _rgba(colors["amber"], 200), scale)
    _mock_text(draw, (plot[0], thresh_y - int(16 * scale)),
               "scale-out > 1,000", (plot[2] - plot[0]) * 0.8,
               int(22 * scale), scale, colors["amber"], kind="mono")
    frac = clamp01(queue / 5000)
    curve = []
    for i in range(25):
        fx = i / 24
        fy = frac * ease_out_cubic(clamp01(fx / max(p, 0.15))) \
            if mode in ("signals", "arc") and p < 0.72 else frac
        curve.append((plot[0] + (plot[2] - plot[0]) * fx,
                      plot[3] - (plot[3] - plot[1]) * clamp01(fy)))
    fill_color = _lerp(colors["amber"], colors["red"], frac)
    draw.polygon(curve + [(plot[2], plot[3]), (plot[0], plot[3])],
                 fill=_rgba(fill_color, 70))
    draw.line(curve, fill=_rgba(fill_color, 255),
              width=max(int(5 * scale), 2))
    for i in range(5):  # job dots streaming in
        travel = (t * 0.35 + i * 0.2) % 1.0
        dx = plot[0] + (plot[2] - plot[0]) * travel
        dy = plot[1] + (plot[3] - plot[1]) * (
            0.15 + 0.12 * math.sin(t * 3 + i * 2.1))
        draw.ellipse([dx - 7 * scale, dy - 7 * scale,
                      dx + 7 * scale, dy + 7 * scale],
                     fill=_rgba(colors["amber"], 200))
    # Fleet: 3x2 server chips, ghost slots, held scale-in.
    fx0, fy0, fx1, fy1 = fleet_box
    _rounded(draw, [fx0, fy0, fx1, fy1], int(20 * scale),
             fill=(20, 20, 28, 255),
             outline=_rgba(colors["green"], 200),
             width=max(int(3 * scale), 2))
    _mock_text(draw, (fx0 + int(24 * scale), fy0 + int(30 * scale)),
               "INSTANCES", (fx1 - fx0) * 0.42,
               int(min(28 * scale, (fy1 - fy0) * 0.16)), scale,
               colors["muted"])
    _mock_pill(draw, (fx1 - int(210 * scale), fy0 + int(12 * scale),
                      fx1 - int(20 * scale), fy0 + int(52 * scale)),
               f"{instances} ready" if mode != "signals"
               else "2 → 6", scale, colors["green"], (10, 18, 12))
    grid_y0 = fy0 + int(66 * scale)
    cols, rows = 3, 2
    gap = int(16 * scale)
    chip_w = (fx1 - fx0 - int(48 * scale) - gap * (cols - 1)) / cols
    chip_h = (fy1 - grid_y0 - int(24 * scale)
              - gap * (rows - 1)) / rows
    for i in range(6):
        cx = fx0 + int(24 * scale) + (i % cols) * (chip_w + gap)
        cy = grid_y0 + (i // cols) * (chip_h + gap)
        if i < instances and boot[i] >= 1:
            state = "held" if (mode == "cooldown" and i == 5
                               and p > 0.45) else "ready"
        elif i < instances or boot[i] > 0:
            state = "booting"
        else:
            state = "ghost"
        _mock_server_chip(draw, (cx, cy, cx + chip_w, cy + chip_h),
                          state, boot[i], t, scale, colors, i)
    if mode == "cooldown" and p > 0.45:
        _mock_text(draw, (fx1 - int(24 * scale), fy1 - int(34 * scale)),
                   "remove? held", int(240 * scale),
                   int(24 * scale), scale, colors["violet"],
                   anchor="rm", kind="mono")
    # Status / cooldown bar.
    sy0 = iy1 - status_h
    _rounded(draw, [ix0, sy0, ix1, iy1], int(18 * scale),
             fill=(18, 20, 28, 255),
             outline=_rgba(colors["panel_edge"], 255),
             width=max(int(2 * scale), 1))
    bar_frac = clamp01(p) if mode == "cooldown" else clamp01(
        queue / 5000)
    bar_color = colors["violet"] if mode == "cooldown" \
        else colors["amber"]
    _rounded(draw, [ix0 + int(16 * scale), iy1 - int(16 * scale),
                    ix0 + int(16 * scale)
                    + (width - int(32 * scale)) * bar_frac,
                    iy1 - int(7 * scale)], int(5 * scale),
             fill=_rgba(bar_color, 230))
    _mock_text(draw, (ix0 + int(28 * scale),
                      sy0 + status_h * 0.38), status,
               width - int(120 * scale),
               int(min(32 * scale, status_h * 0.44)), scale,
               colors["ink"])
    if p > 0.85:
        _mock_check(draw, ix1 - int(44 * scale),
                    sy0 + status_h * 0.38, int(20 * scale),
                    colors["green"], scale)


def _mock_diagram(draw, box, p, t, scale, colors, labels, stage,
                  scene_text=""):
    """Generic mechanism diagram: input -> mechanism -> result glass
    nodes with travelling flow dots. The no-keyword default — never
    a fake App/phone mock under a coding lesson (4.5/10 review)."""
    inner = _mock_panel(draw, box, scale, colors, "Mechanism",
                        accent=colors["cyan"])
    ix0, iy0, ix1, iy1 = inner
    width, height = ix1 - ix0, iy1 - iy0
    rows = _mock_labels(labels, ("Input arrives", "Mechanism runs",
                                 "Result lands"), 3)
    cols = 3
    gap = int(56 * scale)
    node_w = (width - gap * (cols - 1)) / cols
    node_h = min(height * 0.62, 300 * scale)
    ny0 = iy0 + (height - node_h) / 2
    accents = (colors["cyan"], colors["violet"], colors["green"])
    centres = []
    for i, label in enumerate(rows):
        alpha, slide = _row_reveal(p, i, cols)
        if alpha <= 0:
            continue
        nx0 = ix0 + i * (node_w + gap)
        bob = math.sin(t * 1.8 + i * 1.4) * 4 * scale
        ny = ny0 + bob + slide * 24 * scale
        _rounded(draw, [nx0, ny, nx0 + node_w, ny + node_h],
                 int(24 * scale), fill=(24, 24, 34, int(255 * alpha)),
                 outline=_rgba(accents[i], int(255 * alpha)),
                 width=max(int(3 * scale), 2))
        badge_r = min(int(30 * scale), node_h * 0.16)
        bcx, bcy = nx0 + node_w / 2, ny + node_h * 0.26
        pulse = 0.5 + 0.5 * math.sin(t * 4 + i * 1.6)
        draw.ellipse([bcx - badge_r, bcy - badge_r, bcx + badge_r,
                      bcy + badge_r],
                     fill=_rgba(accents[i],
                                int((170 + 85 * pulse) * alpha)))
        draw.text((bcx, bcy), str(i + 1),
                  font=font("bold", int(badge_r * 1.05)),
                  fill=(10, 12, 14, 255), anchor="mm")
        _mock_label(draw, (nx0 + int(24 * scale), ny + node_h * 0.62),
                    label, node_w - int(48 * scale), node_h * 0.5,
                    int(min(32 * scale, node_h * 0.16)), scale,
                    colors["ink"])
        centres.append((nx0 + node_w, ny + node_h / 2))
        if i < cols - 1:
            ax0 = nx0 + node_w + int(8 * scale)
            ax1 = nx0 + node_w + gap - int(8 * scale)
            ay = ny + node_h / 2
            draw.line([(ax0, ay), (ax1, ay)],
                      fill=_rgba(colors["muted"], 200),
                      width=max(int(5 * scale), 2))
            draw.polygon([(ax1, ay), (ax1 - int(16 * scale),
                                       ay - int(10 * scale)),
                          (ax1 - int(16 * scale),
                           ay + int(10 * scale))],
                         fill=_rgba(colors["amber"], 255))
            travel = (t * 0.45 + i * 0.33) % 1.0
            dx = ax0 + (ax1 - ax0) * travel
            draw.ellipse([dx - 8 * scale, ay - 8 * scale,
                          dx + 8 * scale, ay + 8 * scale],
                         fill=_rgba(colors["amber"], 235))
    # Scanline sweep keeps settled holds cinematic.
    sx = ix0 + ((t * 0.14) % 1.0) * width
    draw.line([(sx, iy0 + int(10 * scale)),
               (sx, iy1 - int(10 * scale))],
              fill=_rgba(colors["cyan"], 36),
              width=max(int(7 * scale), 3))


def _mock_camera_ocr(draw, box, p, t, scale, colors, labels, stage,
                     scene_text=""):
    """Camera translation, step by step in real time (4/10 review).

    Phone camera scans a foreign sign -> OCR boxes lock onto each
    word -> letter shapes become characters -> meaning translates
    -> English morphs over the sign in place -> offline pack pill.
    Stage 1/2/3 (point scenes) emphasises its pair of steps; stage
    0 (hook/diagram) plays the whole chain. Never a dashboard."""
    inner = _mock_panel(draw, box, scale, colors,
                        "Camera · OCR → translate",
                        accent=colors["cyan"])
    ix0, iy0, ix1, iy1 = inner
    width, height = ix1 - ix0, iy1 - iy0
    # Story progress: point stages start part-way through the chain
    # so point 3 opens near the morph/offline beats.
    base = {1: 0.0, 2: 0.38, 3: 0.68}.get(stage, 0.0)
    q = clamp01(base + p * (1.0 - base))
    if p >= 0.98:  # settled hold: keep cycling the scan/morph
        q = clamp01(0.25 + 0.75 * ((t * 0.14) % 1.0))
    compact = height < 460 * scale
    # Phone frame (left) holding the sign; step rail (right).
    phone_w = min(width * (0.60 if compact else 0.56), 460 * scale)
    px0, py0, px1, py1 = ix0, iy0, ix0 + phone_w, iy1
    _rounded(draw, [px0, py0, px1, py1], int(36 * scale),
             fill=(18, 20, 28, 255),
             outline=_rgba(colors["muted"], 200),
             width=max(int(3 * scale), 2))
    # Camera notch + REC-style scan dot.
    _mock_text(draw, ((px0 + px1) / 2, py0 + int(30 * scale)),
               "● CAMERA", phone_w - int(40 * scale),
               int(26 * scale), scale, colors["red"], anchor="mm")
    # The foreign sign inside the phone viewfinder.
    sx0 = px0 + int((18 if compact else 28) * scale)
    sy0 = py0 + int((52 if compact else 74) * scale)
    sx1 = px1 - int((18 if compact else 28) * scale)
    sy1 = py1 - int((72 if compact else 96) * scale)
    _rounded(draw, [sx0, sy0, sx1, sy1], int(18 * scale),
             fill=(245, 240, 224, 255),
             outline=_rgba(colors["amber"], 255),
             width=max(int(4 * scale), 2))
    words = [("SALIDA", "EXIT"), ("CAFÉ", "COFFEE"),
             ("ABIERTO", "OPEN")]
    row_h = (sy1 - sy0) / 3
    morph = clamp01((q - 0.62) / 0.22)  # translation morph beat
    for i, (foreign, english) in enumerate(words):
        cy = sy0 + row_h * (i + 0.5)
        # OCR box locks on, one word at a time.
        lock = clamp01((q - 0.16 - i * 0.11) / 0.10)
        bw = (sx1 - sx0) * 0.78
        bx0, bx1 = (sx0 + sx1 - bw) / 2, (sx0 + sx1 + bw) / 2
        by0, by1 = cy - row_h * 0.36, cy + row_h * 0.36
        if lock > 0:
            shrink = (1 - ease_out_cubic(lock)) * int(26 * scale)
            pulse = 0.5 + 0.5 * math.sin(t * 4.4 + i * 1.7)
            _rounded(draw, [bx0 - shrink, by0 - shrink,
                            bx1 + shrink, by1 + shrink],
                     int(12 * scale),
                     outline=_rgba(colors["cyan"],
                                   int(150 + 105 * pulse)),
                     width=max(int(4 * scale), 2))
            # Corner ticks = detected text box.
            tick = int(18 * scale)
            for cx_, cy_, dx, dy in (
                    (bx0 - shrink, by0 - shrink, 1, 1),
                    (bx1 + shrink, by0 - shrink, -1, 1),
                    (bx0 - shrink, by1 + shrink, 1, -1),
                    (bx1 + shrink, by1 + shrink, -1, -1)):
                draw.line([(cx_, cy_), (cx_ + dx * tick, cy_)],
                          fill=_rgba(colors["green"], 255),
                          width=max(int(5 * scale), 2))
                draw.line([(cx_, cy_), (cx_, cy_ + dy * tick)],
                          fill=_rgba(colors["green"], 255),
                          width=max(int(5 * scale), 2))
        # Foreign word crossfades/morphs into English in place.
        size = int(min(56 * scale, row_h * 0.64))
        if morph < 0.35:
            _mock_text(draw, ((sx0 + sx1) / 2, cy), foreign,
                       bw - int(20 * scale), size, scale,
                       (30, 30, 36), anchor="mm")
        if morph > 0:
            lift = (1 - ease_out_cubic(morph)) * int(16 * scale)
            _rounded(draw, [sx0 + int(14 * scale),
                            by0 + int(6 * scale),
                            sx1 - int(14 * scale),
                            by1 - int(6 * scale)],
                     int(10 * scale),
                     fill=(16, 22, 30, int(235 * morph)))
            _mock_text(draw, ((sx0 + sx1) / 2, cy - lift), english,
                       bw - int(28 * scale), size, scale,
                       colors["amber"], anchor="mm")
    # Scan line sweeping the sign (real-time scanning beat).
    scan_p = (t * 0.30) % 1.0
    scan_y = sy0 + (sy1 - sy0) * scan_p
    draw.line([(sx0 + int(10 * scale), scan_y),
               (sx1 - int(10 * scale), scan_y)],
              fill=_rgba(colors["cyan"], 200),
              width=max(int(5 * scale), 2))
    band_y1 = min(scan_y + int(46 * scale), sy1)
    if band_y1 > scan_y:
        draw.rectangle([sx0 + int(10 * scale), scan_y,
                        sx1 - int(10 * scale), band_y1],
                       fill=_rgba(colors["cyan"], 36))
    # Offline pack pill lands as the final beat.
    off = clamp01((q - 0.86) / 0.12)
    pill_y0 = py1 - int((60 if compact else 78) * scale)
    if off > 0:
        _mock_pill(draw, [px0 + int(24 * scale), pill_y0,
                          px1 - int(24 * scale),
                          pill_y0 + int((46 if compact else 54)
                                        * scale)],
                   "OFFLINE PACK ✓", scale,
                   colors["green"], (8, 18, 12))
    else:
        _mock_text(draw, ((px0 + px1) / 2,
                          pill_y0 + int(27 * scale)),
                   "scanning sign…", phone_w - int(48 * scale),
                   int(27 * scale), scale, colors["muted"],
                   anchor="mm", kind="regular")
    # Step rail: six storyboard beats light up in order.
    rail_x0 = px1 + int(30 * scale)
    if ix1 - rail_x0 < 190 * scale:
        return
    steps = [label for _sid, label, _kw
             in storyboard.CAMERA_OCR_STEPS]
    short_steps = ("1 Scan sign", "2 OCR boxes", "3 Read letters",
                   "4 Translate", "5 Morph in place",
                   "6 Offline pack")
    row_h = height / len(steps)
    active = min(int(q * len(steps)), len(steps) - 1)
    for i, label in enumerate(short_steps):
        ry0 = iy0 + i * row_h
        done = i < active or q >= 0.98
        is_active = i == active
        color = colors["green"] if done else (
            colors["cyan"] if is_active else colors["muted"])
        pulse = 0.5 + 0.5 * math.sin(t * 4.6) if is_active else 0
        _rounded(draw, [rail_x0, ry0 + int(6 * scale), ix1,
                        ry0 + row_h - int(6 * scale)],
                 int(16 * scale),
                 fill=(24, 26, 36, 245),
                 outline=_rgba(color, int(120 + 135 * pulse)
                               if is_active else 200),
                 width=max(int(3 * scale), 2))
        _mock_label(draw, (rail_x0 + int(22 * scale),
                           ry0 + row_h / 2), label,
                    (ix1 - rail_x0) - int(40 * scale), row_h,
                    int(min(30 * scale, row_h * 0.42)), scale,
                    colors["ink"] if (done or is_active)
                    else colors["muted"])


def _mock_physical(draw, box, p, t, scale, colors, labels, stage,
                   scene_text=""):
    """Physical mechanism storyboard: real input -> steps -> result.

    A device/object card on the left feeds the authored diagram
    chain on the right, each step lighting in order with travelling
    flow dots. Replaces the generic App/dashboard mock for face
    unlock, GPS, battery, camera, radio and similar mechanisms."""
    inner = _mock_panel(draw, box, scale, colors,
                        "Mechanism · step by step",
                        accent=colors["cyan"])
    ix0, iy0, ix1, iy1 = inner
    width, height = ix1 - ix0, iy1 - iy0
    rows = _mock_labels(labels, ("Input arrives", "Mechanism runs",
                                 "Result lands"), 3)
    # Device/object card with a live sensing pulse.
    dev_w = min(width * 0.34, 300 * scale)
    dx0, dy0, dx1, dy1 = ix0, iy0, ix0 + dev_w, iy1
    _rounded(draw, [dx0, dy0, dx1, dy1], int(30 * scale),
             fill=(20, 22, 32, 255),
             outline=_rgba(colors["cyan"], 220),
             width=max(int(3 * scale), 2))
    cx, cy = (dx0 + dx1) / 2, (dy0 + dy1) / 2
    for ring in range(3):
        rp = ((t * 0.45 + ring / 3) % 1.0)
        r = (0.12 + 0.34 * rp) * min(dev_w, height)
        draw.ellipse([cx - r, cy - r, cx + r, cy + r],
                     outline=_rgba(colors["cyan"],
                                   int(190 * (1 - rp))),
                     width=max(int(4 * scale), 2))
    core_r = min(int(34 * scale), dev_w * 0.16)
    pulse = 0.5 + 0.5 * math.sin(t * 4.4)
    draw.ellipse([cx - core_r, cy - core_r, cx + core_r, cy + core_r],
                 fill=_rgba(colors["amber"],
                            int(190 + 65 * pulse)))
    _mock_text(draw, (cx, dy0 + int(42 * scale)), "REAL INPUT",
               dev_w - int(32 * scale), int(28 * scale), scale,
               colors["ink"], anchor="mm")
    _mock_text(draw, (cx, dy1 - int(42 * scale)),
               rows[0], dev_w - int(32 * scale), int(26 * scale),
               scale, colors["muted"], anchor="mm", kind="regular")
    # Ordered step cards with flow arrows from the device.
    rail_x0 = dx1 + int(64 * scale)
    if ix1 - rail_x0 < 200 * scale:
        return
    row_h = height / len(rows)
    active = min(int(clamp01(p) * len(rows)), len(rows) - 1)
    if stage in (1, 2, 3):
        active = stage - 1
    accents = (colors["cyan"], colors["violet"], colors["green"])
    for i, label in enumerate(rows):
        ry0 = iy0 + i * row_h
        alpha, slide = _row_reveal(p, i, len(rows))
        if alpha <= 0:
            continue
        is_active = i == active
        glow = 0.5 + 0.5 * math.sin(t * 4.4 + i) if is_active else 0
        _rounded(draw, [rail_x0 + slide * 30 * scale,
                        ry0 + int(8 * scale), ix1,
                        ry0 + row_h - int(8 * scale)],
                 int(20 * scale),
                 fill=(24, 26, 36, int(245 * alpha)),
                 outline=_rgba(accents[i % 3],
                               int((150 + 105 * glow) * alpha)),
                 width=max(int(3 * scale), 2))
        badge_r = min(int(28 * scale), row_h * 0.30)
        bcx = rail_x0 + int(52 * scale)
        bcy = ry0 + row_h / 2
        draw.ellipse([bcx - badge_r, bcy - badge_r,
                      bcx + badge_r, bcy + badge_r],
                     fill=_rgba(accents[i % 3], int(255 * alpha)))
        draw.text((bcx, bcy), str(i + 1),
                  font=font("bold", int(badge_r * 1.05)),
                  fill=(10, 12, 14, 255), anchor="mm")
        _mock_label(draw, (rail_x0 + int(104 * scale), bcy), label,
                    (ix1 - rail_x0) - int(130 * scale), row_h,
                    int(min(31 * scale, row_h * 0.40)), scale,
                    colors["ink"])
        # Flow dot device -> active step.
        if is_active:
            travel = (t * 0.6) % 1.0
            fx = dx1 + (rail_x0 - dx1) * travel
            fy = cy + (bcy - cy) * travel
            r = max(int(9 * scale), 3)
            draw.ellipse([fx - r, fy - r, fx + r, fy + r],
                         fill=_rgba(colors["amber"], 245))



def _spam_group_weights(q):
    """Visibility weight (0..1) of each spam-mechanism label group
    at story position q. Single source of truth for the renderer
    and its tests: a group is on screen only while its beat needs
    it — no persistent header, chip row, folders, buttons or
    numbered strip repeating at full strength in every stage
    (flagship review: repeated labels / crowded dashboard)."""
    def fade(start, end):
        return clamp01((q - start) / max(end - start, 1e-6))
    return {
        # The email itself is the hero from the first frame.
        "email": 1.0,
        # Signal chips exist only while they light / drive the score.
        "signals": fade(0.09, 0.16) * (1.0 - fade(0.46, 0.54)),
        # EXAMPLE meter arrives with the score beat and stays as
        # the reason the mail is in Junk (dimmed at rescue, below).
        "score": fade(0.345, 0.40),
        # Inbox/Junk split appears just before the flight.
        "folders": fade(0.44, 0.51),
        "otp": fade(0.66, 0.70),
        # Not spam / retrain only at the rescue beat.
        "rescue": fade(0.845, 0.885),
    }


def _spam_visible_groups(q):
    """Label groups actually readable at story position q."""
    return tuple(name for name, w in _spam_group_weights(q).items()
                 if w > 0.05)


def _spam_text(draw, xy, text, max_w, size, scale, color,
               alpha=255, anchor="lm", kind="bold"):
    fit = fit_single_line(str(text), max(max_w, 20), int(size),
                          int(16 * scale), kind=kind)
    draw.text(xy, str(text), font=fit["font"],
              fill=_rgba(color, alpha), anchor=anchor)
    return fit


def _spam_email_card(draw, card, scale, colors, otp=False, stamp="",
                     alpha=255, scan=False, t=0.0):
    """One real email/envelope card. Hero size shows sender +
    subject + link/OTP detail; bin size shows a readable mini
    card. `alpha` fades flight ghosts (fill/text blend)."""
    ex0, ey0, ex1, ey1 = (float(v) for v in card)
    ew, eh = ex1 - ex0, ey1 - ey0
    if ew < 36 * scale or eh < 18 * scale or alpha <= 4:
        return
    accent = colors["green"] if otp else colors["red"]
    if alpha > 200:  # solid card casts a shadow; ghosts do not
        _rounded(draw, [ex0 + int(8 * scale), ey0 + int(10 * scale),
                        ex1, ey1], int(20 * scale),
                 fill=(0, 0, 0, 130))
    _rounded(draw, [ex0, ey0, ex1 - int(8 * scale),
                    ey1 - int(10 * scale)], int(20 * scale),
             fill=(248, 245, 238, alpha),
             outline=_rgba(accent, alpha),
             width=max(int(4 * scale), 2))
    ex1 -= int(8 * scale)
    ey1 -= int(10 * scale)
    ew, eh = ex1 - ex0, ey1 - ey0
    flap_h = min(eh * 0.30, int(64 * scale))
    draw.line([(ex0 + int(12 * scale), ey0 + int(10 * scale)),
               ((ex0 + ex1) / 2, ey0 + flap_h),
               (ex1 - int(12 * scale), ey0 + int(10 * scale))],
              fill=_rgba(accent, int(alpha * 0.85)),
              width=max(int(4 * scale), 2))
    ink = (24, 24, 30)
    if eh < 118 * scale or ew < 300 * scale:
        # Mini card inside a folder tray: name first, sender second.
        tall = eh > 92 * scale and ew > 200 * scale
        page = eh > ew * 0.9
        draw.text(((ex0 + ex1) / 2,
                   ey0 + eh * (0.44 if page else
                               0.50 if tall else 0.60)),
                  "OTP mail" if otp else "Spam mail",
                  font=font("bold", int(max(
                      17 * scale, min(32 * scale, eh * 0.40)))),
                  fill=_rgba(ink, alpha), anchor="mm")
        if tall:
            draw.text(((ex0 + ex1) / 2,
                       ey0 + eh * (0.60 if page else 0.72)),
                      "Account alerts" if otp else "Unknown sender",
                      font=font("regular", int(max(
                          15 * scale, min(24 * scale, eh * 0.26)))),
                      fill=_rgba((100, 100, 108), alpha),
                      anchor="mm")
            for frac in ((0.74, 0.84, 0.93) if page
                         else (0.86, 0.94)):
                ly = ey0 + eh * frac
                draw.line([(ex0 + ew * 0.24, ly),
                           (ex1 - ew * 0.24, ly)],
                          fill=(182, 178, 168, alpha),
                          width=max(int(6 * scale), 3))
        return
    avatar_r = min(int(34 * scale), eh * 0.16)
    acx = ex0 + int(30 * scale) + avatar_r
    lift = max(0.0, (eh - 330 * scale) / 2)
    acy = ey0 + flap_h + avatar_r + int(14 * scale) + lift
    draw.ellipse([acx - avatar_r, acy - avatar_r,
                  acx + avatar_r, acy + avatar_r],
                 fill=_rgba(accent, alpha))
    draw.text((acx, acy), "✓" if otp else "!",
              font=font("bold", int(avatar_r * 1.1)),
              fill=(255, 255, 255, alpha), anchor="mm")
    text_x = acx + avatar_r + int(22 * scale)
    text_w = ex1 - text_x - int(24 * scale)
    _spam_text(draw, (text_x, acy - eh * 0.075),
               "Account alerts" if otp else "Unknown sender",
               text_w, int(min(34 * scale, eh * 0.15)), scale,
               (52, 52, 60), alpha=alpha)
    _spam_text(draw, (text_x, acy + eh * 0.11),
               "Your OTP code" if otp else "You won!! Claim now",
               text_w, int(min(42 * scale, eh * 0.19)), scale,
               ink, alpha=alpha)
    detail_y = min(ey1 - eh * 0.16, acy + eh * 0.36)
    if otp:
        _spam_text(draw, (text_x, detail_y), "482 913",
                   ew * 0.52, int(min(54 * scale, eh * 0.24)),
                   scale, ink, alpha=alpha, kind="mono")
        if ew > 540 * scale:
            _spam_text(draw, (ex1 - int(26 * scale), detail_y),
                       "expires soon", ew * 0.30,
                       int(min(28 * scale, eh * 0.13)), scale,
                       (100, 100, 108), alpha=alpha, anchor="rm",
                       kind="regular")
    else:
        pill_w = min(ew * 0.56, int(380 * scale))
        pill_h = min(int(54 * scale), eh * 0.22)
        _rounded(draw, [text_x, detail_y - pill_h / 2,
                        text_x + pill_w, detail_y + pill_h / 2],
                 int(pill_h / 2), outline=_rgba(accent, alpha),
                 width=max(int(3 * scale), 2))
        _spam_text(draw, (text_x + pill_w / 2, detail_y),
                   "claim-prize.example", pill_w - int(24 * scale),
                   int(min(30 * scale, pill_h * 0.58)), scale,
                   accent, alpha=alpha, anchor="mm", kind="mono")
        for row in range(4):  # body skeleton, stops before the edge
            ly = detail_y + pill_h * (0.95 + row * 0.62)
            if ly > ey1 - int(20 * scale):
                break
            draw.line([(text_x, ly),
                       (ex1 - int((80 + row * 70) * scale), ly)],
                      fill=(182, 178, 168, alpha),
                      width=max(int(8 * scale), 3))
    if stamp:
        stamp_w = min(ew * 0.42, int(210 * scale))
        # Stamp sits bottom-right, clear of the envelope flap line.
        _rounded(draw, [ex1 - stamp_w - int(18 * scale),
                        ey1 - int(68 * scale),
                        ex1 - int(18 * scale),
                        ey1 - int(16 * scale)],
                 int(12 * scale), outline=_rgba(accent, alpha),
                 width=max(int(4 * scale), 2))
        _spam_text(draw, (ex1 - stamp_w / 2 - int(18 * scale),
                          ey1 - int(42 * scale)), stamp,
                   stamp_w - int(20 * scale), int(34 * scale),
                   scale, accent, alpha=alpha, anchor="mm")
    if scan:  # signal scan sweeping the hero mail
        scan_x = ex0 + ew * ((t * 0.32) % 1.0)
        draw.line([(scan_x, ey0 + int(10 * scale)),
                   (scan_x, ey1 - int(10 * scale))],
                  fill=_rgba(colors["amber"], int(alpha * 0.75)),
                  width=max(int(6 * scale), 2))


def _mock_spam_filter(draw, box, p, t, scale, colors, labels, stage,
                      scene_text=""):
    """Spam filter as staged cinema, not a dashboard.

    One hero email fills the stage; each beat brings in ONLY the
    labels that beat needs and lets the rest leave: signal chips
    light under the mail -> EXAMPLE score meter climbs to 92%
    past the threshold tick -> Inbox/Junk trays appear and the
    mail flies into Junk -> a hero OTP mail is misclassified into
    Junk -> Not spam / retrain appear and rescue it to Inbox.
    Stage 0 plays the whole chain; point stages 1/2/3 hold their
    pair of beats. Settled holds keep subtle continuous motion
    (scan sweep, meter shimmer, folder pulse, drifting particles,
    rotating retrain loop) without freezing or jitter. No header,
    no numbered beat strip, no repeated label set."""
    del labels, scene_text  # concise authored labels, never repeats
    x0, y0, x1, y1 = (float(v) for v in box)
    pad = int(10 * scale)
    ix0, iy0, ix1, iy1 = x0 + pad, y0 + pad, x1 - pad, y1 - pad
    width, height = ix1 - ix0, iy1 - iy0
    lo, hi = {1: (0.0, 0.335), 2: (0.33, 0.66),
              3: (0.66, 1.0)}.get(stage, (0.0, 1.0))
    q = lo + (hi - lo) * clamp01(p)
    weights = _spam_group_weights(q)
    compact = height < 270 * scale
    wide = width > 2.2 * height
    gap = int(26 * scale)

    # --- beat progress (storyboard sequence, unchanged) ---------------
    fly = ease_in_out_cubic(clamp01((q - 0.52) / 0.14))
    otp_in = ease_out_cubic(clamp01((q - 0.67) / 0.07))
    otp_fly = ease_in_out_cubic(clamp01((q - 0.76) / 0.08))
    rescue = ease_in_out_cubic(clamp01((q - 0.885) / 0.09))
    score_p = ease_out_cubic(clamp01((q - 0.34) / 0.16))
    pct = int(round(92 * score_p))

    def lerp(a, b, f):
        return a + (b - a) * clamp01(f)

    def lerp_box(a, b, f, arc=0.0):
        """Flight: centre travels the arc, card keeps most of its
        aspect until landing (never a pancake over the tray)."""
        f = clamp01(f)
        cx = lerp((a[0] + a[2]) / 2, (b[0] + b[2]) / 2, f ** 1.5)
        cy = lerp((a[1] + a[3]) / 2, (b[1] + b[3]) / 2, f ** 0.75)
        cy -= math.sin(math.pi * f) * arc
        # Shrink front-loaded: the card is near tray size well
        # before landing, so it never blankets folder labels.
        w = lerp(a[2] - a[0], b[2] - b[0], 1 - (1 - f) ** 1.6)
        h = lerp(a[3] - a[1], b[3] - b[1], 1 - (1 - f) ** 1.4)
        if f < 1:
            aspect_h = w * (a[3] - a[1]) / max(a[2] - a[0], 1) \
                * (1 - 0.72 * f)
            h = max(h, aspect_h)
        return (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)

    def centre(b):
        return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)

    # --- geometry: hero stage left, mechanism column right ------------
    # `shift` morphs the hero from centre-stage to the left as the
    # score/folders column arrives; nothing jumps.
    shift = ease_in_out_cubic(clamp01((q - 0.30) / 0.10))
    # Camera push-in: once the mail has landed (and again once
    # the OTP is in Junk) the meter/folders/actions column
    # expands to fill the stage instead of leaving an empty
    # ghost panel; it contracts as the OTP hero arrives.
    expand = ease_in_out_cubic(max(
        clamp01((q - 0.62) / 0.05) * (1.0 - otp_in),
        clamp01((q - 0.84) / 0.045)))
    right_w = width * lerp(0.36 if wide else 0.40,
                           0.64 if wide else 0.74, expand)
    right_x = ix1 - right_w
    stage_w = right_x - gap - ix0
    hero_w = lerp(min(width * 0.88, height * 1.9),
                  stage_w, shift)
    hero_h = lerp(height * (0.66 if compact else 0.62),
                  min(height * (0.74 if compact else 0.68),
                      stage_w * 0.74,
                      height - int(140 * scale)
                      if not compact else height), shift)
    hero_x = lerp(ix0 + (width - hero_w) / 2, ix0, shift)
    hero_y = iy0 + height * (0.04 if compact else 0.05)
    home = (hero_x, hero_y, hero_x + hero_w, hero_y + hero_h)

    meter_h = max(int(72 * scale), height * 0.20)
    meter_box = (right_x, iy0, ix1, iy0 + meter_h)
    action_h = int(58 * scale) * weights["rescue"] \
        if not compact else int(44 * scale) * weights["rescue"]
    bins_y0 = meter_box[3] + gap * 0.7
    bins_y1 = iy1 - (action_h + gap * 0.6 if action_h > 4 else 0)
    bin_h = max((bins_y1 - bins_y0 - gap * 0.6) / 2, 40 * scale)
    inbox_box = (right_x, bins_y0, ix1, bins_y0 + bin_h)
    junk_box = (right_x, bins_y0 + bin_h + gap * 0.6,
                ix1, bins_y0 + bin_h * 2 + gap * 0.6)

    def slot(bin_box, frac0=0.0, frac1=1.0):
        """Mini-mail slot filling a tray under its folder tab."""
        bx0, by0, bx1, by1 = bin_box
        tab_h = min(int(52 * scale), (by1 - by0) * 0.34)
        sy0 = by0 + tab_h * 0.58 + int(6 * scale)
        sy1 = by1 - int(10 * scale)
        return (bx0 + int(16 * scale),
                sy0 + (sy1 - sy0) * frac0,
                bx1 - int(16 * scale),
                sy0 + (sy1 - sy0) * frac1)

    # Spam shares Junk with the OTP once it lands: both stay readable.
    share = ease_in_out_cubic(clamp01((q - 0.76) / 0.08)) \
        * (1.0 - rescue)
    junk_slot = slot(junk_box, 0.0, lerp(1.0, 0.47, share))
    junk_otp_slot = slot(junk_box, lerp(0.0, 0.53, share), 1.0)
    inbox_slot = slot(inbox_box)

    # --- ambient stage: glow, particles, ghost envelope ---------------
    hero_present = fly < 0.9 or (0.66 < q and otp_fly < 0.9)
    glow_c = centre(home)
    glow_col = colors["green"] if (q > 0.66 and otp_fly < 0.9) \
        else colors["red"]
    pulse = 0.5 + 0.5 * math.sin(t * 2.1)
    glow_a = 1.0 if hero_present else 0.35
    for i in range(3, 0, -1):
        r = hero_w * (0.30 + 0.10 * i) * (1 + 0.02 * pulse)
        draw.ellipse([glow_c[0] - r, glow_c[1] - r * 0.62,
                      glow_c[0] + r, glow_c[1] + r * 0.62],
                     fill=_rgba(glow_col,
                                int((5 + 4 * (3 - i)) * glow_a)))
    for i in range(26):  # slow deterministic drift, never jitter
        fx = ((i * 0.618) % 1.0)
        fy = ((i * 0.381 + t * 0.018 * (1 + i % 3)) % 1.0)
        px = ix0 + fx * width + math.sin(t * 0.7 + i) * 6 * scale
        py = iy1 - fy * height
        r = max(int((2 + i % 3) * scale), 1)
        draw.ellipse([px - r, py - r, px + r, py + r],
                     fill=_rgba(colors["ink"], 26 + 10 * (i % 3)))
    if not hero_present and expand < 0.6:
        # The mail has left: a faint ghost envelope + scan rings
        # hold the stage (no "incoming" label, no empty panel).
        gx0, gy0, gx1, gy1 = home
        ring = (t * 0.22) % 1.0
        for f in (ring, (ring + 0.5) % 1.0):
            rr = hero_w * (0.18 + 0.34 * f)
            draw.ellipse([glow_c[0] - rr, glow_c[1] - rr * 0.6,
                          glow_c[0] + rr, glow_c[1] + rr * 0.6],
                         outline=_rgba(glow_col,
                                       int(46 * (1 - f)
                                           * (1 - expand))),
                         width=max(int(3 * scale), 1))
        _rounded(draw, [gx0, gy0, gx1, gy1], int(22 * scale),
                 outline=_rgba(colors["muted"],
                               int(70 * (1 - expand))),
                 width=max(int(3 * scale), 1))
        draw.line([(gx0 + int(14 * scale), gy0 + int(12 * scale)),
                   (glow_c[0], gy0 + hero_h * 0.34),
                   (gx1 - int(14 * scale), gy0 + int(12 * scale))],
                  fill=_rgba(colors["muted"],
                             int(56 * (1 - expand))),
                  width=max(int(3 * scale), 1))

    # --- Inbox / Junk trays (appear for the flight, then stay) --------
    folders_w = weights["folders"]
    folder_tabs = []
    if folders_w > 0.02:
        slide = (1 - ease_out_cubic(folders_w)) * int(70 * scale)
        for bin_box, title, color, active, occupied in (
                (inbox_box, "Inbox", colors["green"],
                 rescue > 0.05, rescue > 0.85),
                (junk_box, "Junk", colors["red"],
                 0.48 < q < 0.90, fly > 0.85)):
            bx0, by0, bx1, by1 = bin_box
            bx0, bx1 = bx0 + slide, bx1 + slide
            # Inactive folder is present but quiet: the split reads
            # without both labels shouting in every frame.
            strength = 1.0 if active else 0.45
            a = int(255 * folders_w * strength)
            glow_p = 0.5 + 0.5 * math.sin(t * 4.2) if active else 0
            _rounded(draw, [bx0, by0, bx1, by1], int(22 * scale),
                     fill=(20, 21, 30, int(235 * folders_w)),
                     outline=_rgba(color, int(
                         a * (0.75 + 0.25 * glow_p))),
                     width=max(int(4 * scale), 2))
            tab_w = min((bx1 - bx0) * 0.52, int(190 * scale))
            tab_h = min(int(52 * scale), (by1 - by0) * 0.34)
            tab_a = int(255 * folders_w * max(strength, 0.72))
            folder_tabs.append((bx0, by0, tab_w, tab_h, title,
                                color, tab_a))
            if not occupied:
                # Empty destination reads as a waiting tray.
                ex0, ey0, ex1, ey1 = slot(bin_box)
                _rounded(draw, [ex0 + slide, ey0, ex1 + slide, ey1],
                         int(14 * scale),
                         outline=_rgba(colors["muted"],
                                       int(64 * folders_w)),
                         width=max(int(2 * scale), 1))

    # --- EXAMPLE score meter (arrives with the score beat) ------------
    score_w = weights["score"]
    if score_w > 0.02:
        mx0, my0, mx1, my1 = meter_box
        slide = (1 - ease_out_cubic(score_w)) * int(70 * scale)
        mx0, mx1 = mx0 + slide, mx1 + slide
        # Dim once the decision is made and rescue takes focus,
        # but 92% stays readable as the reason for Junk.
        dim = 1.0 - 0.35 * weights["rescue"]
        a = int(255 * score_w * dim)
        score_color = colors["green"] if pct < 40 else (
            colors["amber"] if pct < 70 else colors["red"])
        crossed = pct >= 70
        ring_p = 0.5 + 0.5 * math.sin(t * 4.6) if crossed else 0
        _rounded(draw, [mx0, my0, mx1, my1], int(22 * scale),
                 fill=(20, 21, 30, int(235 * score_w)),
                 outline=_rgba(score_color, a),
                 width=max(int((4 + 2 * ring_p) * scale), 2))
        _spam_text(draw, (mx0 + int(24 * scale),
                          my0 + meter_h * 0.27),
                   "EXAMPLE", (mx1 - mx0) * 0.40,
                   int(min(25 * scale, meter_h * 0.26)), scale,
                   colors["muted"], alpha=a)
        _spam_text(draw, (mx1 - int(24 * scale),
                          my0 + meter_h * 0.30),
                   f"{pct}%", (mx1 - mx0) * 0.52,
                   int(min(56 * scale, meter_h * 0.52)), scale,
                   score_color, alpha=a, anchor="rm")
        bar_y0 = my0 + meter_h * 0.62
        bar_h = max(int(22 * scale), meter_h * 0.20)
        bar_x0, bar_x1 = mx0 + int(24 * scale), mx1 - int(24 * scale)
        _rounded(draw, [bar_x0, bar_y0, bar_x1, bar_y0 + bar_h],
                 int(bar_h / 2), fill=(52, 54, 66, a))
        if pct > 1:
            fill_x1 = bar_x0 + (bar_x1 - bar_x0) * pct / 100
            _rounded(draw, [bar_x0, bar_y0, fill_x1, bar_y0 + bar_h],
                     int(bar_h / 2), fill=_rgba(score_color, a))
            shimmer = bar_x0 + (fill_x1 - bar_x0) * ((t * 0.45) % 1.0)
            r = max(int(8 * scale), 3)
            draw.ellipse([shimmer - r, bar_y0 + bar_h / 2 - r,
                          shimmer + r, bar_y0 + bar_h / 2 + r],
                         fill=(255, 255, 255, int(a * 0.9)))
        tick_x = bar_x0 + (bar_x1 - bar_x0) * 0.70
        draw.line([(tick_x, bar_y0 - int(10 * scale)),
                   (tick_x, bar_y0 + bar_h + int(10 * scale))],
                  fill=_rgba(colors["ink"], a),
                  width=max(int(5 * scale), 2))
        # The word "threshold" teaches only while the score climbs;
        # afterwards the tick alone carries it (no repeated label).
        word_a = int(a * clamp01((0.56 - q) / 0.06))
        if word_a > 8 and meter_h > 96 * scale:
            _spam_text(draw, (tick_x - int(14 * scale),
                              my1 - meter_h * 0.10),
                       "threshold", int(170 * scale),
                       int(min(24 * scale, meter_h * 0.24)), scale,
                       colors["muted"], alpha=word_a, anchor="rm",
                       kind="regular")

    # --- signal chips: only while they light / drive the score --------
    signals_w = weights["signals"]
    if signals_w > 0.02:
        signals = (("Sender", "!", colors["amber"]),
                   ("Authentication", "✗", colors["red"]),
                   ("Links", "!", colors["red"]),
                   ("Wording", "!", colors["amber"]))
        chip_h = int((44 if compact else 58) * scale)
        chip_y1 = iy1 - int(6 * scale)
        chip_y0 = chip_y1 - chip_h
        # Chips span the hero stage, shrinking with it as the
        # mechanism column arrives; 2x2 when the stage is narrow.
        cols = 4 if hero_w > 880 * scale else 2
        rows = 1 if cols == 4 else 2
        if rows == 2:
            chip_h = int((46 if height < 430 * scale else 52)
                         * scale)
            chip_y0 = chip_y1 - chip_h * 2 - int(14 * scale)
        chip_gap = int(16 * scale)
        chips_total_w = hero_w + shift * width * 0.30 \
            * (1.0 - weights["folders"])
        chip_w = (chips_total_w - chip_gap * (cols - 1)) / cols
        for i, (name, mark, color) in enumerate(signals):
            cx0 = hero_x + (i % cols) * (chip_w + chip_gap)
            cy0 = chip_y0 + (i // cols) * (chip_h + chip_gap)
            enter = ease_out_cubic(clamp01(
                (q - 0.09 - i * 0.03) / 0.07))
            lit = clamp01((q - 0.15 - i * 0.045) / 0.05)
            if enter <= 0.02:
                continue
            rise = (1 - enter) * int(34 * scale)
            cy0 += rise
            lighting = 0 < lit < 1
            chip_pulse = 0.5 + 0.5 * math.sin(t * 5.2 + i) \
                if (lighting or (lit >= 1 and q < 0.42)) else 0
            a = int(255 * signals_w * enter
                    * (1.0 if lit else 0.55))
            _rounded(draw, [cx0, cy0, cx0 + chip_w, cy0 + chip_h],
                     int(chip_h / 2),
                     fill=(30, 27, 20, int(a * 0.95)) if lit
                     else (22, 23, 32, int(a * 0.9)),
                     outline=_rgba(color if lit else colors["muted"],
                                   int(a * (0.65 + 0.35
                                            * max(lit, chip_pulse)))),
                     width=max(int(3 * scale), 2))
            label = "Auth" if (name == "Authentication"
                               and chip_w < 170 * scale) else name
            _spam_text(draw, (cx0 + int(20 * scale),
                              cy0 + chip_h / 2),
                       label, chip_w - int(68 * scale),
                       int(min(32 * scale, chip_h * 0.56)), scale,
                       colors["ink"] if lit else colors["muted"],
                       alpha=a)
            r = min(int(19 * scale), chip_h * 0.36)
            bcx = cx0 + chip_w - int(32 * scale)
            bcy = cy0 + chip_h / 2
            draw.ellipse([bcx - r, bcy - r, bcx + r, bcy + r],
                         fill=_rgba(color, a) if lit
                         else (52, 54, 66, a))
            if lit:
                draw.text((bcx, bcy), mark,
                          font=font("bold", int(r * 1.15)),
                          fill=(12, 12, 14, a), anchor="mm")

    # --- email cards + flights -----------------------------------------
    arrive = ease_out_back(clamp01(q / 0.13))
    bob = math.sin(t * 1.7) * 3 * scale
    inset = (1 - clamp01(arrive)) * int(52 * scale)
    main_home = (home[0] + inset, home[1] + bob + inset * 0.4,
                 home[2] - inset * 0.4, home[3] + bob)
    # Flights to Junk dip low, passing under the Inbox tray
    # instead of covering its label; rescue rises Junk -> Inbox.
    arc = height * 0.17
    main_card = lerp_box(main_home, junk_slot, fly, -arc) \
        if fly > 0 else main_home
    otp_home = (home[0] + int(14 * scale), home[1] + bob,
                home[2] - int(14 * scale), home[3] + bob)
    if rescue > 0:
        otp_card = lerp_box(junk_otp_slot, inbox_slot, rescue,
                            arc * 0.35)
    elif otp_fly > 0:
        otp_card = lerp_box(otp_home, junk_otp_slot, otp_fly, -arc)
    else:
        slide = (1 - otp_in) * int(46 * scale)
        otp_card = (otp_home[0] - slide, otp_home[1],
                    otp_home[2] - slide, otp_home[3])

    def flight_trail(a, b, f, color, arc):
        """Dashed path + fading ghost cards behind a flying mail."""
        if not 0.02 < f < 0.98:
            return
        ax, ay = centre(a)
        bx, by = centre(b)
        for i in range(15):
            ff = i / 14
            px = lerp(ax, bx, ff ** 1.5)
            py = lerp(ay, by, ff ** 0.75) \
                - math.sin(math.pi * ff) * arc
            r = max(int(4 * scale), 2)
            draw.ellipse([px - r, py - r, px + r, py + r],
                         fill=_rgba(color, 110))
        # Outline-only ghosts: motion trail without colliding text.
        for back, alpha in ((0.16, 52), (0.08, 92)):
            if f - back > 0:
                gx0, gy0, gx1, gy1 = lerp_box(a, b, f - back, arc)
                _rounded(draw, [gx0, gy0, gx1, gy1],
                         int(20 * scale),
                         outline=_rgba(color, alpha),
                         width=max(int(3 * scale), 2))

    flight_trail(main_home, junk_slot, fly, colors["red"], -arc)
    if rescue > 0:
        flight_trail(junk_otp_slot, inbox_slot, rescue,
                     colors["green"], arc * 0.35)
    elif otp_fly > 0:
        flight_trail(otp_home, junk_otp_slot, otp_fly,
                     colors["green"], -arc)
    _spam_email_card(
        draw, main_card, scale, colors,
        stamp="JUNK" if fly > 0.55 else "",
        scan=(0.13 < q < 0.40 and fly == 0), t=t)
    if q > 0.66:
        stamp = "INBOX ✓" if rescue > 0.8 else (
            "JUNK?" if otp_fly > 0.55 and rescue <= 0.05 else "")
        _spam_email_card(
            draw, otp_card, scale, colors, otp=True, stamp=stamp,
            alpha=int(255 * clamp01(otp_in * 1.5))
            if otp_fly == 0 and rescue == 0 else 255,
            scan=(otp_in > 0.5 and otp_fly == 0), t=t)

    for bx0, by0, tab_w, tab_h, title, color, tab_a in folder_tabs:
        _rounded(draw, [bx0 + int(12 * scale),
                        by0 + int(10 * scale),
                        bx0 + int(12 * scale) + tab_w,
                        by0 + int(10 * scale) + tab_h],
                 int(12 * scale), fill=_rgba(color, tab_a))
        _spam_text(draw, (bx0 + int(30 * scale),
                          by0 + int(10 * scale) + tab_h / 2),
                   title, tab_w - int(36 * scale),
                   int(min(36 * scale, tab_h * 0.72)), scale,
                   (10, 12, 14), alpha=tab_a)

    # --- Not spam rescue + retrain: only at the rescue beat -----------
    rescue_w = weights["rescue"]
    if rescue_w > 0.02:
        # Retrain feedback: dotted path from the rescue pills back
        # up to the score meter, dot travelling it continuously.
        fx = right_x - gap * 0.85
        fy0, fy1 = iy1 - action_h / 2, iy0 + meter_h / 2
        steps = 26
        for i in range(steps + 1):
            ff = i / steps
            px = fx + math.sin(ff * math.pi) * gap * 0.18
            py = fy0 + (fy1 - fy0) * ff
            r = max(int(4 * scale), 2)
            draw.ellipse([px - r, py - r, px + r, py + r],
                         fill=_rgba(colors["cyan"],
                                    int(120 * rescue_w)))
        ff = (t * 0.30) % 1.0
        px = fx + math.sin(ff * math.pi) * gap * 0.18
        py = fy0 + (fy1 - fy0) * ff
        r = max(int(9 * scale), 3)
        draw.ellipse([px - r, py - r, px + r, py + r],
                     fill=_rgba(colors["green"],
                                int(245 * rescue_w)))
        draw.line([(fx, fy1), (right_x - int(6 * scale), fy1)],
                  fill=_rgba(colors["cyan"], int(170 * rescue_w)),
                  width=max(int(5 * scale), 2))
    if rescue_w > 0.02 and action_h > 6:
        ay1 = iy1
        ay0 = ay1 - action_h
        rise = (1 - ease_out_cubic(rescue_w)) * int(36 * scale)
        ay0, ay1 = ay0 + rise, ay1 + rise
        pill_gap = int(16 * scale)
        pill_w = (right_w - pill_gap) / 2
        retrain_p = clamp01((q - 0.92) / 0.05)
        for px0, text, color, shown in (
                (right_x, "Not spam ✓", colors["green"], rescue_w),
                (right_x + pill_w + pill_gap, "retrain",
                 colors["cyan"], retrain_p)):
            if shown <= 0.02:
                continue
            a = int(255 * shown)
            pill_pulse = 0.5 + 0.5 * math.sin(t * 5.0)
            _rounded(draw, [px0, ay0, px0 + pill_w, ay1],
                     int((ay1 - ay0) / 2),
                     fill=_rgba(color, a),
                     outline=_rgba(color, int(
                         a * (0.75 + 0.25 * pill_pulse))),
                     width=max(int(3 * scale), 2))
            label_x = px0 + pill_w / 2
            if text == "retrain":
                r = int(15 * scale)
                ccx = px0 + int(34 * scale)
                ccy = (ay0 + ay1) / 2
                start = (t * 170) % 360
                draw.arc([ccx - r, ccy - r, ccx + r, ccy + r],
                         start=start, end=start + 270,
                         fill=(10, 12, 14, a),
                         width=max(int(6 * scale), 2))
                label_x += int(18 * scale)
            _spam_text(draw, (label_x, (ay0 + ay1) / 2), text,
                       pill_w - int((84 if text == "retrain"
                                     else 30) * scale),
                       int(min(32 * scale, (ay1 - ay0) * 0.55)),
                       scale, (10, 14, 12), alpha=a, anchor="mm")


def _spam_cover_mechanism(draw, box, scale, colors):
    """Cover/thumbnail spam mechanism, readable at grid size.

    Three big things only: the hero envelope, the EXAMPLE 92%
    meter under it, and the Inbox/Junk split it flies into
    (Junk glowing, Inbox quiet). No chips, buttons, header or
    numbered strip — the dashboard that made the old thumbnail
    mechanism unreadable at small size."""
    x0, y0, x1, y1 = (float(v) for v in box)
    width, height = x1 - x0, y1 - y0
    gap = int(30 * scale)
    left_w = width * 0.58
    right_x = x0 + left_w + gap
    right_w = x1 - right_x
    # Hero envelope + meter, left column.
    env_h = height * 0.50
    envelope = (x0, y0, x0 + left_w, y0 + env_h)
    glow_c = ((envelope[0] + envelope[2]) / 2,
              (envelope[1] + envelope[3]) / 2)
    for i in range(3, 0, -1):
        r = left_w * (0.36 + 0.12 * i)
        draw.ellipse([glow_c[0] - r, glow_c[1] - r * 0.62,
                      glow_c[0] + r, glow_c[1] + r * 0.62],
                     fill=_rgba(colors["red"], 12 + 8 * (3 - i)))
    _spam_email_card(draw, envelope, scale, colors)
    meter_y0 = y0 + env_h + gap * 0.7
    meter_box = (x0, meter_y0, x0 + left_w, y1)
    mx0, my0, mx1, my1 = meter_box
    meter_h = my1 - my0
    _rounded(draw, [mx0, my0, mx1, my1], int(24 * scale),
             fill=(20, 21, 30, 240),
             outline=_rgba(colors["red"], 255),
             width=max(int(5 * scale), 2))
    _spam_text(draw, (mx0 + int(28 * scale), my0 + meter_h * 0.30),
               "EXAMPLE", (mx1 - mx0) * 0.40,
               int(min(30 * scale, meter_h * 0.28)), scale,
               colors["muted"])
    _spam_text(draw, (mx1 - int(28 * scale), my0 + meter_h * 0.32),
               "92%", (mx1 - mx0) * 0.54,
               int(min(84 * scale, meter_h * 0.56)), scale,
               colors["red"], anchor="rm")
    bar_y0 = my0 + meter_h * 0.66
    bar_h = max(int(28 * scale), meter_h * 0.20)
    bar_x0, bar_x1 = mx0 + int(28 * scale), mx1 - int(28 * scale)
    _rounded(draw, [bar_x0, bar_y0, bar_x1, bar_y0 + bar_h],
             int(bar_h / 2), fill=(52, 54, 66, 255))
    _rounded(draw, [bar_x0, bar_y0,
                    bar_x0 + (bar_x1 - bar_x0) * 0.92,
                    bar_y0 + bar_h],
             int(bar_h / 2), fill=_rgba(colors["red"], 255))
    tick_x = bar_x0 + (bar_x1 - bar_x0) * 0.70
    draw.line([(tick_x, bar_y0 - int(12 * scale)),
               (tick_x, bar_y0 + bar_h + int(12 * scale))],
              fill=_rgba(colors["ink"], 255),
              width=max(int(6 * scale), 2))
    # Inbox (quiet) over Junk (glowing, mail inside), right column.
    inbox_h = height * 0.24
    trays = ((y0, y0 + inbox_h, "Inbox", colors["green"], 0.45,
              None),
             (y0 + inbox_h + gap * 0.7, y1, "Junk",
              colors["red"], 1.0, "Spam mail"))
    junk_c = None
    for ty0, ty1, title, color, strength, inside in trays:
        a = int(255 * strength)
        _rounded(draw, [right_x, ty0, x1, ty1], int(24 * scale),
                 fill=(20, 21, 30, 240),
                 outline=_rgba(color, a),
                 width=max(int(5 * scale), 2))
        tab_h = min(int(64 * scale), (ty1 - ty0) * 0.36)
        tab_w = min(right_w * 0.62, int(240 * scale))
        _rounded(draw, [right_x + int(14 * scale),
                        ty0 + int(12 * scale),
                        right_x + int(14 * scale) + tab_w,
                        ty0 + int(12 * scale) + tab_h],
                 int(14 * scale), fill=_rgba(color, a))
        _spam_text(draw, (right_x + int(36 * scale),
                          ty0 + int(12 * scale) + tab_h / 2),
                   title, tab_w - int(44 * scale),
                   int(min(44 * scale, tab_h * 0.72)), scale,
                   (10, 12, 14), alpha=a)
        if inside:
            slot_w = right_w - int(40 * scale)
            slot_h = min(ty1 - ty0 - tab_h - int(48 * scale),
                         slot_w * 1.12)
            slot_y0 = ty0 + tab_h + int(24 * scale) + max(
                (ty1 - ty0 - tab_h - int(44 * scale) - slot_h) / 2,
                0)
            slot_box = (right_x + int(20 * scale), slot_y0,
                        x1 - int(20 * scale), slot_y0 + slot_h)
            _spam_email_card(draw, slot_box, scale, colors)
            # Arrow lands on the card's left edge, not its text.
            junk_c = (slot_box[0] + int(6 * scale),
                      (slot_box[1] + slot_box[3]) / 2)
    # Swooping arrow: envelope -> Junk, bypassing Inbox.
    ax, ay = envelope[2] - int(10 * scale), envelope[1] + env_h * 0.72
    bx, by = junk_c
    pts = []
    for i in range(25):
        f = i / 24
        pts.append((ax + (bx - ax) * f,
                    ay + (by - ay) * f
                    - math.sin(math.pi * f) * height * 0.10))
    draw.line(pts, fill=_rgba(colors["red"], 235),
              width=max(int(9 * scale), 3))
    # Arrowhead at the Junk end, pointing along the final segment.
    (px, py), (qx, qy) = pts[-4], pts[-1]
    ang = math.atan2(qy - py, qx - px)
    head = int(42 * scale)
    for spread in (2.65, -2.65):
        draw.line([(qx, qy),
                   (qx + head * math.cos(ang + spread),
                    qy + head * math.sin(ang + spread))],
                  fill=_rgba(colors["red"], 235),
                  width=max(int(9 * scale), 3))



def _mock_notification_system(draw, box, p, t, scale, colors, labels,
                              stage, scene_text=""):
    """Event -> queue -> channel -> dedupe/cap -> retry -> DLQ.

    Sample37 mechanism: checkout queues one event and returns;
    workers pick push/email/SMS; duplicate event IDs drop; the
    per-user cap holds excess; provider failure retries with
    backoff; poison parks in the dead-letter queue. Never a
    generic chat/dashboard mock.
    """
    del labels, scene_text
    x0, y0, x1, y1 = (float(v) for v in box)
    pad = int(8 * scale)
    ix0, iy0, ix1, iy1 = x0 + pad, y0 + pad, x1 - pad, y1 - pad
    width, height = ix1 - ix0, iy1 - iy0
    lo, hi = {1: (0.0, 0.36), 2: (0.34, 0.68),
              3: (0.66, 1.0)}.get(stage, (0.0, 1.0))
    q = lo + (hi - lo) * clamp01(p)
    nodes = [
        ("EVENT", "order-42", colors["cyan"], 0.02),
        ("QUEUE", "publish once", colors["amber"], 0.16),
        ("WORKER", "push · email · SMS", colors["violet"], 0.32),
        ("DEDUPE", "duplicate dropped", colors["green"], 0.48),
        ("RATE CAP", "5 / user", colors["amber"], 0.62),
        ("RETRY", "backoff", colors["cyan"], 0.76),
        ("DLQ", "poison parked", colors["red"], 0.90),
    ]
    cols = 4 if width > height else 2
    rows = (len(nodes) + cols - 1) // cols
    gap = int(18 * scale)
    cell_w = (width - gap * (cols - 1)) / cols
    cell_h = (height - gap * (rows - 1)) / rows
    centres = []
    for i in range(len(nodes)):
        row, col = divmod(i, cols)
        if row % 2:
            col = cols - 1 - col
        centres.append((ix0 + col * (cell_w + gap) + cell_w / 2,
                        iy0 + row * (cell_h + gap) + cell_h / 2))
    for i in range(len(centres)-1):
        at = nodes[i+1][3]
        grow = clamp01((q-at+0.08)/0.10)
        if grow <= 0:
            continue
        ax, ay = centres[i]; bx, by = centres[i+1]
        ex, ey = ax+(bx-ax)*grow, ay+(by-ay)*grow
        draw.line([(ax,ay),(ex,ey)],
                  fill=_rgba(colors["amber"],220),
                  width=max(int(6*scale),2))
        dot = (t*0.45+i*0.17) % 1.0
        dx, dy = ax+(bx-ax)*dot, ay+(by-ay)*dot
        r = max(int(8*scale),3)
        draw.ellipse([dx-r,dy-r,dx+r,dy+r],
                     fill=_rgba(colors["cyan"],255))
    centres = []
    for i, (title, sub, color, at) in enumerate(nodes):
        row, col = divmod(i, cols)
        if row % 2:
            col = cols - 1 - col
        cx = ix0 + col * (cell_w + gap) + cell_w / 2
        cy = iy0 + row * (cell_h + gap) + cell_h / 2
        appear = ease_out_back(clamp01((q - at) / 0.10))
        if appear <= 0:
            continue
        pulse = 0.5 + 0.5 * math.sin(t * 3.0 + i)
        bw, bh = cell_w * appear, cell_h * 0.82 * appear
        _rounded(draw, [cx-bw/2, cy-bh/2, cx+bw/2, cy+bh/2],
                 int(20*scale), fill=(18,20,32,int(238*appear)),
                 outline=_rgba(color, int(180+70*pulse)),
                 width=max(int(4*scale),2))
        title_font = font("bold", max(int(30*scale),12))
        sub_font = font("regular", max(int(24*scale),10))
        draw.text((cx, cy-bh*0.16), title, font=title_font,
                  fill=_rgba(color,255), anchor="mm")
        draw.text((cx, cy+bh*0.20), sub, font=sub_font,
                  fill=_rgba(colors["ink"],235), anchor="mm")
        if title == "DEDUPE" and q > 0.54:
            draw.line([(cx-bw*0.18,cy+bh*0.30),
                       (cx+bw*0.18,cy-bh*0.30)],
                      fill=_rgba(colors["red"],235),
                      width=max(int(6*scale),2))




def _deleted_visible_groups(q):
    """Stage-specific label groups for the deleted-files mock.

    Flagship declutter (spam precedent): each beat shows only its
    own labels — index/pointer, then FREE blocks, then the
    recovery scan, then the overwriting new file."""
    groups = ["blocks"]
    if q < 0.42:
        groups.append("index")
    if 0.16 <= q < 0.72:
        groups.append("deleted")
    if 0.34 <= q < 0.86:
        groups.append("free")
    if 0.50 <= q < 0.88:
        groups.append("scan")
    if q >= 0.70:
        groups.append("new_file")
    if q >= 0.90:
        groups.append("gone")
    return tuple(groups)


def _mock_deleted_files(draw, box, p, t, scale, colors, labels,
                        stage, scene_text=""):
    """File blocks + index pointer -> delete -> scan -> overwrite.

    Sample39 mechanism: photo.jpg lives as blocks on the drive;
    the index entry points to them. Delete removes only the
    pointer — blocks remain, marked FREE. A recovery scan finds
    the orphan blocks; a new file overwriting them makes
    recovery gone. Never a users-database table.
    """
    del labels, scene_text
    x0, y0, x1, y1 = (float(v) for v in box)
    pad = int(14 * scale)
    ix0, iy0, ix1, iy1 = x0 + pad, y0 + pad, x1 - pad, y1 - pad
    width, height = ix1 - ix0, iy1 - iy0
    # Stage sync (sample42): hook=1 pointer/delete only (never
    # overwritten on frame one), points 1/2/3, proof=4 scan ->
    # overwrite, recap=2 free/scan. Stage 0 = full story (cover).
    lo, hi = {1: (0.0, 0.38), 2: (0.34, 0.68),
              3: (0.66, 1.0), 4: (0.50, 1.0)}.get(
                  stage, (0.0, 1.0))
    q = lo + (hi - lo) * clamp01(p)
    groups = _deleted_visible_groups(q)
    pulse = 0.5 + 0.5 * math.sin(t * 3.2)

    # Layout: index card left, drive blocks right, status pill
    # along the bottom. Shallow boxes shrink the card, not text.
    status_h = max(int(76 * scale), int(height * 0.14))
    main_y1 = iy1 - status_h - int(16 * scale)
    card_w = width * (0.34 if width > height else 0.37)
    card = (ix0, iy0 + height * 0.06, ix0 + card_w,
            iy0 + height * 0.58)
    grid_x0 = ix0 + card_w + width * 0.07
    grid = (grid_x0, iy0, ix1, main_y1)
    cols, rows = 3, 4
    gap = int(14 * scale)
    cell_w = ((grid[2] - grid[0]) - gap * (cols - 1)) / cols
    cell_h = ((grid[3] - grid[1]) - gap * (rows - 1)) / rows
    file_cells = {1, 2, 4, 5, 7}  # photo.jpg blocks
    delete_p = clamp01((q - 0.18) / 0.14)
    free_p = clamp01((q - 0.34) / 0.14)
    scan_p = clamp01((q - 0.50) / 0.16)
    over_p = clamp01((q - 0.72) / 0.20)
    ordered_file = sorted(file_cells)
    overwritten = set(ordered_file[:int(
        round(over_p * len(ordered_file)))])

    # Drive blocks.
    for i in range(cols * rows):
        row, col = divmod(i, cols)
        bx = grid[0] + col * (cell_w + gap)
        by = grid[1] + row * (cell_h + gap)
        appear = ease_out_back(clamp01((q - i * 0.012) / 0.10))
        if appear <= 0:
            continue
        bw, bh = cell_w * appear, cell_h * appear
        cx, cy = bx + cell_w / 2, by + cell_h / 2
        is_file = i in file_cells
        if i in overwritten:
            fill, edge, tag = (52, 36, 84, 255), colors["violet"], "NEW"
        elif is_file and scan_p > 0:
            glow = int(200 + 55 * pulse)
            fill = (14, 44, 34, 255)
            edge, tag = colors["green"], "FOUND"
            draw.rounded_rectangle(
                [cx - bw / 2 - 4, cy - bh / 2 - 4,
                 cx + bw / 2 + 4, cy + bh / 2 + 4],
                radius=int(16 * scale),
                outline=_rgba(colors["green"], glow),
                width=max(int(3 * scale), 2))
        elif is_file and free_p > 0:
            fill, edge, tag = (34, 32, 22, 255), colors["amber"], "FREE"
        elif is_file:
            fill, edge, tag = (16, 40, 56, 255), colors["cyan"], "DATA"
        else:
            fill, edge, tag = (22, 24, 34, 255), \
                colors["panel_edge"], ""
        _rounded(draw, [cx - bw / 2, cy - bh / 2,
                        cx + bw / 2, cy + bh / 2],
                 int(14 * scale), fill=fill,
                 outline=_rgba(edge, 255),
                 width=max(int(3 * scale), 2))
        if is_file and free_p > 0 and i not in overwritten:
            # Hatch = space reusable, contents still ghost-visible.
            for k in range(-2, 3):
                hx = cx + k * bw * 0.22
                draw.line([(hx - bh * 0.28, cy + bh * 0.34),
                           (hx + bh * 0.28, cy - bh * 0.34)],
                          fill=_rgba(colors["amber"], 90),
                          width=max(int(2 * scale), 1))
        if tag:
            _mock_text(draw, (cx, cy), tag, bw - int(10 * scale),
                       int(38 * scale), scale, edge, anchor="mm",
                       kind="mono")
    # Recovery scan sweep across the grid.
    if "scan" in groups:
        sweep = (scan_p * 0.7 + (t * 0.35) % 0.3)
        sx = grid[0] + (grid[2] - grid[0]) * clamp01(sweep)
        draw.line([(sx, grid[1]), (sx, grid[3])],
                  fill=_rgba(colors["green"],
                             int(140 + 100 * pulse)),
                  width=max(int(5 * scale), 2))
        _mock_text(draw, (grid[0], grid[1] - int(6 * scale)),
                   "RECOVERY SCAN", grid[2] - grid[0],
                   int(40 * scale), scale, colors["green"],
                   anchor="lb", kind="mono")

    # Index card + pointer arrow to the file blocks.
    if "index" in groups:
        fade = 1.0 - 0.75 * delete_p
        cx0, cy0, cx1, cy1 = card
        _rounded(draw, [cx0, cy0, cx1, cy1], int(20 * scale),
                 fill=(18, 20, 32, int(240 * fade)),
                 outline=_rgba(colors["cyan"],
                               int((170 + 70 * pulse) * fade)),
                 width=max(int(4 * scale), 2))
        _mock_text(draw, ((cx0 + cx1) / 2, cy0 + (cy1 - cy0) * 0.24),
                   "INDEX", (cx1 - cx0) - int(20 * scale),
                   int(42 * scale), scale, colors["cyan"],
                   anchor="mm", kind="mono")
        _mock_text(draw, ((cx0 + cx1) / 2, cy0 + (cy1 - cy0) * 0.55),
                   "photo.jpg", (cx1 - cx0) - int(20 * scale),
                   int(48 * scale), scale, colors["ink"],
                   anchor="mm")
        _mock_text(draw, ((cx0 + cx1) / 2, cy0 + (cy1 - cy0) * 0.82),
                   "pointer → blocks",
                   (cx1 - cx0) - int(20 * scale),
                   int(36 * scale), scale, colors["muted"],
                   anchor="mm")
        ax, ay = cx1 + int(8 * scale), (cy0 + cy1) / 2
        bx, by = grid[0] - int(10 * scale), grid[1] + cell_h * 1.5
        if delete_p < 1:
            # Solid pointer, travelling dot; breaks as delete lands.
            ex = ax + (bx - ax) * (1 - delete_p * 0.45)
            ey = ay + (by - ay) * (1 - delete_p * 0.45)
            draw.line([(ax, ay), (ex, ey)],
                      fill=_rgba(colors["amber"],
                                 int(255 * (1 - delete_p))),
                      width=max(int(6 * scale), 2))
            dot = (t * 0.6) % 1.0
            dx, dy = ax + (bx - ax) * dot, ay + (by - ay) * dot
            r = max(int(8 * scale), 3)
            draw.ellipse([dx - r, dy - r, dx + r, dy + r],
                         fill=_rgba(colors["amber"],
                                    int(255 * (1 - delete_p))))
        if delete_p > 0:
            mx, my = (ax + bx) / 2, (ay + by) / 2
            r = int(26 * scale) * ease_out_back(delete_p)
            draw.ellipse([mx - r, my - r, mx + r, my + r],
                         fill=_rgba(colors["red"], 255))
            _mock_x(draw, mx, my, r * 0.52, (255, 255, 255),
                    scale, delete_p)
            _mock_text(draw, ((cx0 + cx1) / 2, cy0 - int(10 * scale)),
                       "DELETED", (cx1 - cx0),
                       int(42 * scale), scale, colors["red"],
                       anchor="mb", kind="mono")

    # Recovery-scan card fills the index card's space once the
    # pointer is gone (no empty left half in the scan beat).
    if "scan" in groups and "index" not in groups:
        cx0, cy0, cx1, cy1 = card
        _rounded(draw, [cx0, cy0, cx1, cy1], int(20 * scale),
                 fill=(12, 34, 26, 255),
                 outline=_rgba(colors["green"],
                               int(170 + 70 * pulse)),
                 width=max(int(4 * scale), 2))
        _mock_text(draw, ((cx0 + cx1) / 2, cy0 + (cy1 - cy0) * 0.24),
                   "RECOVERY", (cx1 - cx0) - int(20 * scale),
                   int(42 * scale), scale, colors["green"],
                   anchor="mm", kind="mono")
        _mock_text(draw, ((cx0 + cx1) / 2, cy0 + (cy1 - cy0) * 0.55),
                   "scan finds", (cx1 - cx0) - int(20 * scale),
                   int(34 * scale), scale, colors["ink"],
                   anchor="mm")
        _mock_text(draw, ((cx0 + cx1) / 2, cy0 + (cy1 - cy0) * 0.82),
                   "orphan blocks", (cx1 - cx0) - int(20 * scale),
                   int(36 * scale), scale, colors["muted"],
                   anchor="mm")

    # New file arriving to overwrite.
    if "new_file" in groups:
        slide = ease_out_cubic(clamp01((q - 0.70) / 0.12))
        nw, nh = card_w, (card[3] - card[1]) * 0.72
        nx = ix0 + (1 - slide) * -width * 0.1
        ny = main_y1 - nh
        _rounded(draw, [nx, ny, nx + nw, ny + nh],
                 int(20 * scale), fill=(30, 22, 52, 255),
                 outline=_rgba(colors["violet"],
                               int(180 + 70 * pulse)),
                 width=max(int(4 * scale), 2))
        _mock_text(draw, (nx + nw / 2, ny + nh * 0.32), "NEW FILE",
                   nw - int(20 * scale), int(42 * scale), scale,
                   colors["violet"], anchor="mm", kind="mono")
        _mock_text(draw, (nx + nw / 2, ny + nh * 0.68),
                   "video.mp4", nw - int(20 * scale),
                   int(46 * scale), scale, colors["ink"],
                   anchor="mm")

    # Status pill: the one line that names the current beat.
    if "gone" in groups:
        status, color = "OVERWRITTEN — RECOVERY GONE", colors["red"]
    elif "new_file" in groups:
        status, color = "NEW FILE OVERWRITES THE BLOCKS", \
            colors["violet"]
    elif "scan" in groups:
        status, color = "SCAN FINDS ORPHAN BLOCKS", colors["green"]
    elif "deleted" in groups and "index" in groups:
        status, color = "POINTER REMOVED · DATA STILL THERE", \
            colors["red"]
    elif "free" in groups:
        status, color = "BLOCKS REMAIN · SPACE MARKED FREE", \
            colors["amber"]
    elif "deleted" in groups:
        status, color = "POINTER REMOVED · DATA STILL THERE", \
            colors["red"]
    else:
        status, color = "INDEX POINTS TO FILE BLOCKS", colors["cyan"]
    _mock_pill(draw, (ix0, iy1 - status_h, ix1, iy1), status,
               scale, (16, 18, 28), color)


def _mock_storage(draw, box, p, t, scale, colors, labels,
                  stage, scene_text=""):
    """Three storage lifetimes, animated (Long18).

    TAB sessionStorage draft (survives reload, gone on tab
    close) · BROWSER localStorage theme (persists restart) ·
    SERVER cookie lang=en (sent with requests). Never the
    generic browser search-results mock.
    """
    del labels, scene_text, stage
    x0, y0, x1, y1 = (float(v) for v in box)
    pad = int(14 * scale)
    ix0, iy0, ix1, iy1 = x0 + pad, y0 + pad, x1 - pad, y1 - pad
    width, height = ix1 - ix0, iy1 - iy0
    pulse = 0.5 + 0.5 * math.sin(t * 3.4)
    cards = [
        ("TAB", "sessionStorage", 'draft = "half-written post"',
         "reload: kept · tab close: gone", colors["cyan"]),
        ("BROWSER", "localStorage", 'theme = "dark"',
         "restart: still there", colors["amber"]),
        ("SERVER", "cookie", "lang=en",
         "sent with every request", colors["green"]),
    ]
    gap = int(22 * scale)
    card_w = (width - gap * 2) / 3
    card_h = min(height * 0.78, card_w * 1.05)
    top = iy0 + (height - card_h) / 2
    active = min(int(clamp01(p) * 3), 2)
    unit = min(scale, max(card_h / 260.0, 0.9))
    for i, (scope, name, value, life, color) in enumerate(cards):
        cx0 = ix0 + i * (card_w + gap)
        reveal = ease_out_back(clamp01((p - i * 0.16) / 0.24))
        if reveal <= 0:
            continue
        cy0 = top + (1 - reveal) * int(40 * scale)
        is_active = i == active
        _rounded(draw, [cx0, cy0, cx0 + card_w, cy0 + card_h],
                 int(24 * scale), fill=(16, 20, 32, 245),
                 outline=_rgba(color, int(
                     (170 + 85 * pulse) if is_active else 150)),
                 width=max(int((5 if is_active else 3) * scale), 2))
        _mock_text(draw, (cx0 + card_w / 2, cy0 + card_h * 0.16),
                   scope, card_w - int(24 * scale),
                   int(40 * unit), unit, color, anchor="mm",
                   kind="mono")
        _mock_text(draw, (cx0 + card_w / 2, cy0 + card_h * 0.38),
                   name, card_w - int(24 * scale),
                   int(44 * unit), unit, colors["ink"],
                   anchor="mm")
        _mock_text(draw, (cx0 + card_w / 2, cy0 + card_h * 0.60),
                   value, card_w - int(24 * scale),
                   int(34 * unit), unit, color, anchor="mm",
                   kind="mono")
        _mock_label(draw, (cx0 + int(24 * scale),
                           cy0 + card_h * 0.84),
                    life, card_w - int(48 * scale),
                    card_h * 0.24, int(34 * unit), unit,
                    colors["muted"])
        if i < 2:
            ax = cx0 + card_w + gap / 2
            ay = cy0 + card_h / 2
            draw.line([(ax - gap * 0.32, ay), (ax + gap * 0.32, ay)],
                      fill=_rgba(colors["amber"], 220),
                      width=max(int(5 * scale), 2))


_MOCK_DRAWERS = {
    "camera_ocr": _mock_camera_ocr, "spam_filter": _mock_spam_filter,
    "notification_system": _mock_notification_system,
    "deleted_files": _mock_deleted_files, "storage": _mock_storage,
    "physical": _mock_physical,
    "autoscale": _mock_autoscale, "cache": _mock_cache,
    "diagram": _mock_diagram,
    "transform": _mock_transform, "timer": _mock_timer,
    "debounce": _mock_debounce, "test": _mock_test,
    "signup": _mock_signup,
    "database": _mock_database, "browser": _mock_browser,
    "chart": _mock_chart, "chat": _mock_chat,
    "settings": _mock_settings, "phone": _mock_phone,
}


def draw_ui_mock(img, box, kind, t, duration, scale, variant,
                 labels=(), stage=0, scene_text=""):
    """Draw the animated UI mock for `kind` inside `box` at time `t`.

    Story progress completes by ~72% of the scene (slower-voice Short
    pacing: the visual lands, then pulses/cursor-blinks while the
    narration finishes — no stretched filler reveal). `scene_text`
    carries the scene/topic wording so a chart can parse real
    measured percentages that live outside the labels."""
    x0, y0, x1, y1 = (float(v) for v in box)
    if x1 - x0 < 160 * scale or y1 - y0 < 160 * scale:
        return
    colors = _c(variant)
    span = max(min(duration * 0.72, duration - 0.35), 0.8)
    if kind in storyboard.AUTHORED_MECHANISM_KINDS and duration > 10:
        # Long scenes: mechanism story lands in ~3s, then pulses;
        # never one card alone for half a 20s scene (Long18).
        span = min(span, 3.4)
    p = clamp01((t - 0.2) / span)
    bob = math.sin(t * 1.5) * 3 * scale
    drawer = _MOCK_DRAWERS.get(kind, _mock_diagram)
    draw = ImageDraw.Draw(img, "RGBA")
    if kind in ("camera_ocr", "spam_filter", "notification_system",
                "deleted_files", "storage", "physical",
                "autoscale", "cache",
                "database", "diagram", "chart",
                "transform", "timer", "debounce", "test"):
        drawer(draw, (x0, y0 + bob, x1, y1 + bob), p, t, scale, colors,
               labels, stage, scene_text=scene_text)
    else:
        drawer(draw, (x0, y0 + bob, x1, y1 + bob), p, t, scale, colors,
               labels, stage)

# ---------------------------------------------------------------------------
# Cinematic foreground + beat overlay (drawn over content, under captions)

_FOREGROUND_CACHE: dict = {}


def _foreground_chips(spec: FormatSpec, variant: Variant) -> list[dict]:
    """Near-plane glass syntax chips cropped by the frame edges.

    The reference Short's depth comes from cards floating *in front*
    of the lesson, partially out of frame. These live only in the
    extreme edge bands (outside the union-safe content box on Shorts,
    below/beside content on long) at low alpha, drifting against the
    background pan — depth without ever covering teaching text."""
    key = (spec.width, spec.height, variant.seed)
    cached = _FOREGROUND_CACHE.get(key)
    if cached is not None:
        return cached
    scale = spec_scale(spec)
    bar_colors = [(255, 214, 0), (86, 200, 255), (190, 140, 255),
                  (74, 222, 160)]
    digest = hashlib.sha256((variant.seed + "|fg").encode()).digest()
    chips = []
    # (fx, fy, fw, angle) — mostly off-frame, a sliver of glass shows.
    specs = [(-0.30, 0.80, 0.42, -6), (0.90, 0.72, 0.40, 5)] \
        if spec.is_short else [(-0.20, 0.60, 0.26, -5), (0.94, 0.52, 0.24, 6)]
    for ci, (fx, fy, fw, angle) in enumerate(specs):
        w, h = int(spec.width * fw), int(spec.width * fw * 0.5)
        chip = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(chip, "RGBA")
        _rounded(draw, [2, 2, w - 3, h - 3], int(30 * scale),
                 fill=(16, 16, 22, 96),
                 outline=_rgba(variant.palette.accent, 120),
                 width=max(int(2 * scale), 1))
        draw.line([(int(30 * scale), 3), (w - int(30 * scale), 3)],
                  fill=_rgba(variant.palette.accent, 170),
                  width=max(int(3 * scale), 1))
        for r in range(3):
            y = int(h * (0.22 + r * 0.24))
            x = int(w * 0.10) + (int(w * 0.09) if r % 2 else 0)
            for seg in range(3):
                bw = int(w * (0.10 + digest[(ci * 9 + r * 3 + seg) % 32]
                              / 255 * 0.18))
                if x + bw > w * 0.92:
                    break
                _rounded(draw, [x, y, x + bw, y + int(14 * scale)],
                         radius=int(7 * scale),
                         fill=_rgba(bar_colors[(ci + r + seg) % 4], 105))
                x += bw + int(18 * scale)
        sprite = chip.rotate(angle, expand=True, resample=Image.BILINEAR)
        # Soften: near-plane glass is out of focus vs the lesson.
        sprite = sprite.filter(ImageFilter.GaussianBlur(
            radius=max(int(2.2 * scale), 1)))
        chips.append({"sprite": sprite, "x": spec.width * fx,
                      "y": spec.height * fy, "phase": ci * 2.3})
    if len(_FOREGROUND_CACHE) > 6:
        _FOREGROUND_CACHE.clear()
    _FOREGROUND_CACHE[key] = chips
    return chips


def draw_foreground(img: Image.Image, spec: FormatSpec,
                    variant: Variant, t: float) -> None:
    scale = spec_scale(spec)
    pan_x = math.sin(t * 0.16) * spec.width * 0.018
    for chip in _foreground_chips(spec, variant):
        dx = math.sin(t * 0.42 + chip["phase"]) * 20 * scale + pan_x * 1.6
        dy = math.cos(t * 0.36 + chip["phase"]) * 16 * scale
        img.paste(chip["sprite"], (int(chip["x"] + dx),
                                   int(chip["y"] + dy)), chip["sprite"])


def draw_cinematic_beat(img: Image.Image, spec: FormatSpec,
                        variant: Variant, t: float) -> None:
    """Beat event: diagonal light sweep + expanding ring + rim flash.

    Fires on beat_events() (every 2.8s Short / 3.6s long) so settled
    holds get a fresh visual event inside the 2-4s window instead of
    only ambient drift. Alpha is capped low: text always wins."""
    index, since = beat_phase(t, spec.is_short)
    if index < 0 or since > 0.85:
        return
    width, height = img.size
    scale = spec_scale(spec)
    colors = _c(variant)
    draw = ImageDraw.Draw(img, "RGBA")
    # Light sweep crossing the frame over ~0.7s.
    sweep_p = clamp01(since / 0.7)
    ease = ease_in_out_cubic(sweep_p)
    span = width + height * 0.45
    sx = -height * 0.45 + ease * span
    band = min(width, height) * 0.16
    fade = math.sin(sweep_p * math.pi)
    for grow, alpha in ((2.6, 6), (1.5, 12), (0.7, 22)):
        b = band * grow
        draw.polygon([(sx - b / 2, height), (sx + b / 2, height),
                      (sx + b / 2 + height * 0.45, 0),
                      (sx - b / 2 + height * 0.45, 0)],
                     fill=_rgba(colors["cyan"], int(alpha * fade)))
    # Expanding ring from the content focal point.
    ring_p = clamp01(since / 0.85)
    cx, cy = width * (0.42 if spec.is_short else 0.5), height * 0.42
    r = (0.08 + 0.55 * ease_out_cubic(ring_p)) * min(width, height)
    alpha = int(42 * (1 - ring_p) ** 1.5)
    if alpha > 4:
        # Dashed rotating arcs, not a solid target ring over text.
        rot = t * 40
        for k in range(4):
            draw.arc([cx - r, cy - r * 0.82, cx + r, cy + r * 0.82],
                     start=rot + k * 90, end=rot + k * 90 + 52,
                     fill=_rgba(colors["cyan"], alpha),
                     width=max(int(3 * scale), 1))
        r2 = r * 0.72
        for k in range(4):
            draw.arc([cx - r2, cy - r2 * 0.82, cx + r2, cy + r2 * 0.82],
                     start=-rot + k * 90, end=-rot + k * 90 + 40,
                     fill=_rgba(colors["violet"], alpha // 2),
                     width=max(int(2 * scale), 1))


class SceneAnimator:
    """Pre-renders a scene's sprites once, then composites animated frames.

    frame(t) with t in [0, duration]: entrances stagger across the scene,
    the background always moves, active elements pulse, code highlight
    sweeps, counters count up. Safe-zone layout is computed up front, so
    no frame can overflow or overlap captions/footer.
    """

    def __init__(self, scene: Scene, spec: FormatSpec, topic: Topic,
                 index: int, total: int, duration: float,
                 variant: Variant | None = None):
        self.scene = scene
        self.spec = spec
        self.topic = topic
        self.index = index
        self.total = max(total, 1)
        self.duration = max(float(duration), 0.5)
        self.variant = _resolve(variant)
        self.colors = _c(self.variant)
        zone = safe_zone(spec)
        self.zone = zone
        self.scale = zone["scale"]
        self.content = zone["content"]
        self.header = header_sprite(spec, topic, self.variant)
        self.footer = footer_sprite(spec, self.variant)
        self.footer_top = self.footer.info.get("top", spec.height - 60)
        # Chrome as cropped pieces (brand | chip, handle | tagline) so
        # per-frame pasting skips the transparent middle of each strip.
        self._chrome_pieces = []
        brand_end = self.header.info.get("brand_end", spec.width)
        chip_x = self.header.info.get("chip_x", spec.width)
        self._chrome_pieces.append(
            (self.header.crop((0, 0, brand_end, self.header.height)), 0, 0))
        if chip_x < spec.width:
            self._chrome_pieces.append(
                (self.header.crop((chip_x, 0, spec.width, self.header.height)),
                 chip_x, 0))
        handle_end = self.footer.info.get("handle_end", spec.width)
        tag_x = self.footer.info.get("tag_x", spec.width)
        self._chrome_pieces.append(
            (self.footer.crop((0, 0, handle_end, self.footer.height)),
             0, self.footer_top))
        if tag_x < spec.width:
            self._chrome_pieces.append(
                (self.footer.crop((tag_x, 0, spec.width, self.footer.height)),
                 tag_x, self.footer_top))
        self.strip = progress_strip(spec, self.variant)
        # Procedural 3D world backdrop (scene3d.py) for hook/problem/
        # mechanism/key scenes, both formats. Any failure -> None and
        # the 2D living background renders exactly as before.
        self.world = None
        self.world_kind = None
        self._scrim = None
        try:
            self.world = scene3d.make_world(topic, scene, index,
                                            self.variant)
            if self.world is not None:
                self.world_kind = self.world.kind
                self._scrim = _readability_scrim(
                    spec, scene3d.DIM_BY_KIND.get(scene.kind, 0.45))
        except Exception:
            self.world = None
            self.world_kind = None
        self.elements: list[dict] = []       # sprite entrances, in draw order
        self.under: list = []                # dynamic draws below elements
        self.over: list = []                 # dynamic draws above elements
        self.word_elements: list[dict] = []  # for accent sweeps
        self.ui_mock: dict | None = None     # {kind, box, stage}
        # Flagship mechanism actually rendered for this scene
        # (visual_plan contract: every scene, no text slides).
        self.mechanism_kind: str = ""
        self.visual_plan = visual_plan.scene_visual_plan(
            scene, "short" if spec.is_short else "long",
            duration=self.duration)
        self.greeting: str = ""
        self.cta_layout: dict = {}
        self.recap_layout: dict = {}
        self._build()
        if (not spec.is_short and self.duration > 20
                and self.total // 3 <= index <= 2 * self.total // 3):
            self._rehook_chip()

    # -- timing helpers -----------------------------------------------------
    def _spread(self, i: int, n: int, base: float = 0.45,
                span_fraction: float | None = None) -> float:
        """Start time for item i of n, spread across the scene duration.

        Calm long-form pacing: reveals finish by ~60% of the scene so
        the settled state holds and breathes; Shorts reveal later.
        """
        if span_fraction is None:
            span_fraction = REVEAL_SPAN_BY_FORMAT.get(
                self.spec.name, REVEAL_SPAN_FRACTION)
        end = max(self.duration * span_fraction, base + 0.4)
        # Cards present early even in long scenes (Long18 CTA
        # showed one empty card for most of the scene).
        end = min(end, base + 3.2)
        if self.spec.is_short:
            # 42-55s Short, slower voice: items stagger ~0.65s apart
            # and finish early; the UI mock story carries the rest of
            # the scene instead of a stretched reveal / filler hold.
            end = min(end, base + max(n - 1, 0) * 0.65 + 0.4)
        if n <= 1:
            return base
        return base + (end - base) * i / n

    def _add_words(self, text, box, start_size, min_size, start, span,
                   align="left", color=None, accent=True):
        elements, fit = kinetic_elements(
            text, box, start_size, min_size, self.scale, self.variant,
            start, span, align=align, color=color, accent=accent)
        self.elements.extend(elements)
        self.word_elements.extend(elements)
        return fit

    def _accent_bar(self, x, y, length, start=0.2):
        sprite = accent_bar_sprite(int(length), self.scale, self.variant)
        scale = self.scale

        def draw_bar(img, t, _sprite=sprite, _x=x, _y=y, _start=start):
            p = ease_out_cubic(clamp01((t - _start) / 0.55))
            if p <= 0:
                return
            w = max(int(_sprite.width * p), 2)
            img.paste(_sprite.crop((0, 0, w, _sprite.height)),
                      (int(_x), int(_y)), _sprite.crop((0, 0, w, _sprite.height)))
            if p < 1:  # glowing tip while the bar grows
                draw = ImageDraw.Draw(img, "RGBA")
                r = int(13 * scale)
                draw.ellipse([_x + w - r, _y + _sprite.height / 2 - r,
                              _x + w + r, _y + _sprite.height / 2 + r],
                             fill=_rgba(self.colors["cyan"], 90))
        self.under.append(draw_bar)

    def _ring(self, cx, cy, radius):
        """Slowly rotating dashed orbit ring + orbiting dot (depth/motion)."""
        scale = self.scale

        def draw_ring(img, t, _cx=cx, _cy=cy, _r=radius):
            draw = ImageDraw.Draw(img, "RGBA")
            rot = t * 14
            for k in range(3):
                start = rot + k * 120
                draw.arc([_cx - _r, _cy - _r, _cx + _r, _cy + _r],
                         start=start, end=start + 72,
                         fill=_rgba(self.colors["cyan"], 52),
                         width=max(int(3 * scale), 1))
            ang = math.radians(t * 32)
            dx, dy = _cx + _r * math.cos(ang), _cy + _r * math.sin(ang)
            r = int(10 * scale)
            draw.ellipse([dx - r * 2, dy - r * 2, dx + r * 2, dy + r * 2],
                         fill=_rgba(self.colors["violet"], 55))
            draw.ellipse([dx - r // 2, dy - r // 2, dx + r // 2, dy + r // 2],
                         fill=_rgba(self.colors["violet"], 200))
        self.under.append(draw_ring)

    def _label(self, text, accent, x, y, start=0.15, max_w=None):
        scale = self.scale
        fit = fit_single_line(text.upper(), max_w or (self.content[2] - x),
                              int(38 * scale), int(22 * scale))
        sprite = Image.new("RGBA", (int(fit["width"]) + 8, fit["line_h"] + 6),
                           (0, 0, 0, 0))
        ImageDraw.Draw(sprite, "RGBA").text(
            (2, 2), text.upper(), font=fit["font"], fill=_rgba(accent, 255))
        self.elements.append({"sprite": sprite, "x": x, "y": y, "start": start,
                              "dur": 0.45, "mode": "left",
                              "dist": int(56 * scale)})
        return fit["line_h"]

    def _heading_block(self, text, top, start_size=None):
        """Kinetic heading + growing accent bar; returns y below the block."""
        x0, _, x1, _ = self.content
        scale = self.scale
        size = start_size or int((64 if self.spec.is_short else 62) * scale)
        # Long18: heading must fit whole (two lines) and be fully
        # present early — never "Run it: the" / "always" clipped
        # by a shallow box or a slow word reveal.
        box_h = int(240 * scale) if self.spec.is_short else int(260 * scale)
        fit = self._add_words(complete_label(text),
                              (x0, top, x1, top + box_h), size,
                              int(34 * scale), 0.05, 0.75)
        bar_y = top + fit["height"] + int(26 * scale)
        self._accent_bar(x0, bar_y, int(190 * scale), start=0.35)
        return bar_y + int(44 * scale)

    def _bullet_cards(self, bullets, box, check=False, numbered=False,
                      pitfall=False, fill=True):
        scale = self.scale
        cleaned = [re.sub(r"^\d+\s*[·.)]\s*", "", str(b)) for b in bullets]
        cards = layout_bullets(cleaned, box, scale, check=check, fill=fill)
        n = len(cards)
        for i, card in enumerate(cards):
            start = self._spread(i, n, base=0.55)
            card["start"] = start
            self.elements.append({
                "sprite": bullet_card_sprite(card, scale, self.variant),
                "x": card["x"], "y": card["y"], "start": start, "dur": 0.55,
                "mode": "left", "dist": int(90 * scale)})
        if not cards:
            return cards

        def draw_markers(img, t, _cards=cards, _numbered=numbered,
                         _pitfall=pitfall):
            draw = ImageDraw.Draw(img, "RGBA")
            all_in = t >= _cards[-1]["start"] + 0.6
            cycle_idx = int(max(t - _cards[-1]["start"] - 0.6, 0) / 2.2) % len(_cards)
            for i, card in enumerate(_cards):
                # Active card pulses: latest revealed, then cycles.
                nxt = _cards[i + 1]["start"] if i + 1 < len(_cards) else 1e9
                is_active = (i == cycle_idx) if all_in else \
                    (card["start"] + 0.4 <= t < nxt)
                if is_active:
                    pulse = 0.5 + 0.5 * math.sin(t * 4.2)
                    _rounded(draw, [card["x"] - 3, card["y"] - 3,
                                    card["x"] + card["w"] + 3,
                                    card["y"] + card["h"] + 3],
                             int(28 * scale),
                             outline=_rgba(self.colors["cyan"],
                                           int(70 + 130 * pulse)),
                             width=max(int(3 * scale), 2))
                p = clamp01((t - card["start"] - 0.35) / 0.5)
                if t >= card["start"]:
                    if _pitfall:
                        draw_pitfall_x(img, card, scale, p)
                    else:
                        draw_bullet_marker(img, card, scale, self.variant, p,
                                           _numbered)
        self.over.append(draw_markers)
        return cards

    def _rehook_chip(self):
        """Mid-video pattern interrupt: re-hook chip pops in at ~55%.

        It lives in the header band, centred in the free space between
        the brand lockup and the category chip — never over the scene
        heading/body (sample3: the pill sat on the body text)."""
        scale = self.scale
        brand_end = self.header.info.get("brand_end", self.content[0])
        chip_x = self.header.info.get("chip_x", self.spec.width)
        free_w = max(chip_x - brand_end - int(32 * scale), int(240 * scale))
        sprite = _chip_sprite("Wait — here's the twist",
                              min(int(560 * scale), free_w),
                              int(72 * scale), scale,
                              self.variant, accent_edge=True)
        x = brand_end + max((free_w - sprite.width) // 2, 0)
        y = self.zone["header_cy"] - sprite.height // 2
        self.rehook_rect = (x, y, x + sprite.width, y + sprite.height)
        self.elements.append({
            "sprite": sprite, "x": x, "y": y,
            "start": self.duration * 0.55, "dur": 0.55, "mode": "pop",
            "dist": int(36 * scale)})

    def _greeting_chip(self, x, y, text, start=0.05, center=False):
        """Tasteful precious-viewers pill; returns its height."""
        scale = self.scale
        fit = fit_single_line(text, (self.content[2] - self.content[0])
                              - int(90 * scale), int(34 * scale),
                              int(24 * scale))
        w = int(fit["width"] + int(76 * scale))
        h = int(62 * scale)
        sprite = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(sprite, "RGBA")
        _rounded(draw, [1, 1, w - 2, h - 2], int(h / 2),
                 fill=(18, 16, 10, 235),
                 outline=_rgba(self.colors["cyan"], 255),
                 width=max(int(2 * scale), 1))
        draw.ellipse([int(24 * scale), h / 2 - int(7 * scale),
                      int(38 * scale), h / 2 + int(7 * scale)],
                     fill=_rgba(self.colors["cyan"], 255))
        draw.text((int(52 * scale), h / 2), text, font=fit["font"],
                  fill=_rgba(self.colors["ink"], 255), anchor="lm")
        px = (self.content[0] + self.content[2] - w) / 2 if center else x
        self.elements.append({"sprite": sprite, "x": px, "y": y,
                              "start": start, "dur": 0.5, "mode": "pop",
                              "dist": int(28 * scale)})
        return h

    def _mechanism_stage(self, kind, stage=None):
        """Scene-synced storyboard stage (sample42).

        Deleted-files: hook shows pointer/delete only, proof
        scans then overwrites, recap holds free/scan; stage 0
        (full story ending overwritten) is cover-only and must
        never be the hook/first frame. Other kinds keep the
        caller's stage (points pass 1/2/3 explicitly)."""
        if stage:
            return stage
        if kind != "deleted_files":
            return stage or 0
        return {"hook": 1, "diagram": 4, "recap": 2,
                "cta": 2, "chapter": 1, "roadmap": 1,
                "pitfall": 3, "fact": 2, "exercise": 2}.get(
                    self.scene.kind, 1)

    def _add_ui_mock(self, box, labels=(), stage=0, kind=None,
                     t_offset=0.0):
        """Register the animated UI story for this scene."""
        kind = kind or ui_mock_kind(self.scene, self.topic)
        stage = self._mechanism_stage(kind, stage)
        # Scene/topic wording travels with the mock so a chart parses
        # real measured percentages from the lesson text itself, not
        # only from the (often percentage-free) labels.
        scene_text = " ".join([
            self.scene.heading or "", self.scene.body or "",
            self.scene.chapter or "",
            " ".join(self.scene.bullets or ()),
            self.scene.narration or "",
            self.topic.title or "",
            " ".join(getattr(self.topic, "diagram", ()) or ()),
            " ".join(getattr(self.topic, "tags", ()) or ()),
        ])
        self.ui_mock = {"kind": kind, "box": tuple(box), "stage": stage,
                        "labels": list(labels), "scene_text": scene_text}
        duration, scale, variant = self.duration, self.scale, self.variant

        def draw_mock(img, t, _box=tuple(box), _kind=kind,
                      _labels=tuple(labels), _stage=stage,
                      _off=t_offset, _scene_text=scene_text):
            draw_ui_mock(img, _box, _kind, t + _off, duration + _off,
                         scale, variant, labels=_labels, stage=_stage,
                         scene_text=_scene_text)
        self.over.append(draw_mock)
        self.mechanism_kind = f"ui_mock:{kind}"
        return kind

    def _mechanism_strip(self, box, labels=(), stage=0):
        """Compact mechanism animation strip for card/recap scenes.

        Bullet/recap/roadmap scenes used to be animated text cards
        only; flagship default reserves a strip for the topic UI
        mock/diagram so the mechanism moves in every scene.
        """
        if box[3] - box[1] < int(120 * self.scale) or \
                box[2] - box[0] < int(180 * self.scale):
            return None
        return self._add_ui_mock(box, labels=labels, stage=stage)

    def _comment_choice_motion(self, rows):
        """Travelling pulse over Comment 1/2/3 rows (CTA mechanism)."""
        self.mechanism_kind = "comment_choice_story"
        if not rows:
            return
        scale = self.scale

        def draw_pulse(img, t, _rows=tuple(rows)):
            draw = ImageDraw.Draw(img, "RGBA")
            cycle = 2.2
            idx = int(max(t - 0.8, 0) / cycle) % len(_rows)
            x0, ry, x1, ry1 = _rows[idx]
            pulse = 0.5 + 0.5 * math.sin(t * 4.6)
            _rounded(draw, [x0 - 3, ry - 3, x1 + 3, ry1 + 3],
                     int(24 * scale),
                     outline=_rgba(self.colors["cyan"],
                                   int(80 + 140 * pulse)),
                     width=max(int(3 * scale), 2))
            # Dot travels the active row: choice story, not a slide.
            p = (max(t - 0.8, 0) % cycle) / cycle
            cx = x0 + (x1 - x0) * p
            cy = (ry + ry1) / 2
            r = int(9 * scale)
            draw.ellipse([cx - r, cy - r, cx + r, cy + r],
                         fill=_rgba(self.colors["cyan"], 230))
        self.over.append(draw_pulse)

    def _visible_extra(self) -> str:
        """On-screen text not in scene fields, for caption de-dup."""
        parts = [self.topic.title or "", DISPLAY_WEBSITE, self.greeting]
        if self.recap_layout:
            parts.append(self.recap_layout.get("takeaway", ""))
        if self.cta_layout:
            parts.extend(self.cta_layout.get("labels", []))
            parts.extend([self.cta_layout.get("website", ""),
                          self.cta_layout.get("instagram", ""),
                          self.cta_layout.get("subscribe", "")])
        return " ".join(parts)

    # -- per-kind build -----------------------------------------------------
    def _build(self):
        scene, scale = self.scene, self.scale
        x0, y0, x1, y1 = self.content
        kind = scene.kind
        if kind == "hook":
            self._build_hook(x0, y0, x1, y1)
        elif kind in ("code", "demo_code"):
            top = self._heading_block(scene.heading or "See it in code", y0)
            self._build_code((x0, top, x1, y1))
        elif kind == "demo_output":
            top = self._heading_block(scene.heading or "Run it", y0)
            self._build_demo_output((x0, top, x1, y1))
        elif kind == "pitfall" and not scene.bullets and len(scene.body or "") > 170:
            # Dense trap paragraph -> one card per sentence, large type,
            # filling the content box instead of a wall of small text.
            top = self._heading_block(scene.heading or "The trap", y0)
            sentences = [t.strip() for t in
                         re.split(r"(?<=[.!?])\s+", scene.body.strip())
                         if t.strip()]
            while len(sentences) > 4:
                sentences[-2] = sentences[-2] + " " + sentences[-1]
                sentences.pop()
            strip_h = int(min((360 if self.spec.is_short else 230) * scale, max((300 if self.spec.is_short else 200) * scale, (y1 - top) * (0.42 if self.spec.is_short else 0.34))))
            self._bullet_cards(sentences,
                               (x0, top, x1, y1 - strip_h - int(18 * scale)),
                               pitfall=True)
            self._mechanism_strip(
                (x0, y1 - strip_h, x1, y1), labels=sentences, stage=0)
        elif kind in ("chapter", "pitfall") and scene.bullets:
            top = self._heading_block(scene.heading, y0)
            if kind == "chapter" and scene.body:
                # Chapter title card: tease line under the heading.
                fit = self._add_words(
                    scene.body, (x0, top, x1, top + int(150 * scale)),
                    int(42 * scale), int(28 * scale), 0.7, 1.0,
                    color=self.colors["muted"])
                top += fit["height"] + int(34 * scale)
            strip_h = int(min((360 if self.spec.is_short else 230) * scale, max((300 if self.spec.is_short else 200) * scale, (y1 - top) * (0.42 if self.spec.is_short else 0.34))))
            self._bullet_cards(
                scene.bullets,
                (x0, top, x1, y1 - strip_h - int(18 * scale)),
                check=False, numbered=(kind == "chapter"),
                pitfall=(kind == "pitfall"))
            self._mechanism_strip(
                (x0, y1 - strip_h, x1, y1),
                labels=list(scene.bullets), stage=0)
        elif kind == "recap":
            self._build_recap(x0, y0, x1, y1)
        elif kind == "roadmap":
            top = self._heading_block(scene.heading, y0)
            strip_h = int(min((360 if self.spec.is_short else 230) * scale, max((300 if self.spec.is_short else 200) * scale, (y1 - top) * (0.42 if self.spec.is_short else 0.34))))
            self._bullet_cards(
                scene.bullets,
                (x0, top, x1, y1 - strip_h - int(18 * scale)),
                numbered=True)
            self._mechanism_strip(
                (x0, y1 - strip_h, x1, y1),
                labels=list(scene.bullets), stage=0)
        elif kind == "diagram":
            top = self._heading_block(scene.heading, y0)
            self._build_diagram((x0, top, x1, y1))
        elif kind == "cta" and scene.bullets and not self.spec.is_short:
            top = self._heading_block(scene.heading or "Recap", y0)
            strip_h = int(min(320 * scale, max(280 * scale, (y1 - top) * 0.36)))
            if y1 - top - strip_h - int(112 * scale) < int(180 * scale):
                # Compact long CTA: numbered cards + active pulse are
                # the comment-choice mechanism; no room for a strip.
                strip_h = 0
                self.mechanism_kind = "comment_choice_story"
            cards_bottom = y1 - int(96 * scale) - strip_h - int(16 * scale)
            # Payoff content card (Long18 empty payoff): the spoken
            # payoff sentence, large, above the comment choices.
            payoff = (scene.body or "").strip().split(
                " Next lesson ·")[0].strip()
            if payoff:
                payoff_h = int(min(190 * scale,
                                   max(120 * scale,
                                       (cards_bottom - top) * 0.34)))
                panel = glass_panel_sprite(
                    int(x1 - x0), payoff_h, scale, self.variant,
                    accent=self.colors["cyan"],
                    radius=int(28 * scale), fill_alpha=238)
                self.elements.append({
                    "sprite": panel, "x": x0, "y": top,
                    "start": 0.1, "dur": 0.5, "mode": "pop",
                    "dist": int(30 * scale)})
                self._add_words(
                    payoff,
                    (x0 + int(40 * scale), top + int(26 * scale),
                     x1 - int(32 * scale), top + payoff_h
                     - int(20 * scale)),
                    int(52 * scale), int(32 * scale), 0.08, 0.8)
                top += payoff_h + int(24 * scale)
            # Numbered so Comment 1/2/3 meanings read beside numbers
            # on long-form too; website is pages.dev on screen.
            self.greeting = greeting_text(scene, outro=True)
            cards = self._bullet_cards(
                scene.bullets, (x0, top, x1, cards_bottom),
                numbered=True)
            self._comment_choice_motion(
                [(c["x"], c["y"], c["x"] + c["w"], c["y"] + c["h"])
                 for c in cards])
            if strip_h:
                self._mechanism_strip(
                    (x0, cards_bottom + int(16 * scale), x1,
                     cards_bottom + int(16 * scale) + strip_h),
                    labels=list(scene.bullets), stage=0)
            self._handle_chip(
                y1 - int(78 * scale),
                start=min(max(self.duration * 0.6, 2.4), 4.0),
                label=f"Subscribe · {DISPLAY_WEBSITE}")
            self.cta_layout = {"labels": cta_choice_labels(scene),
                               "website": DISPLAY_WEBSITE,
                               "payoff": payoff,
                               "greeting": self.greeting}
        elif kind == "cta":
            self._build_cta(x0, y0, x1, y1)
        else:  # point, pitfall, fact, chapter, exercise, anything else
            self._build_point(x0, y0, x1, y1)

    def _build_hook(self, x0, y0, x1, y1):
        """First frame = thumbnail: greeting chip, lesson title ONCE,
        hook slam (only when it adds words the title does not have),
        then the animated UI story. Sample22 burned the title as
        lesson title + body + caption; body/caption duplicates are
        suppressed and the phone-typing mock fills the frame instead
        of an equalizer."""
        scene, scale = self.scene, self.scale
        self._ring(x1 - int(120 * scale), y0 + int(190 * scale), int(210 * scale))
        bar_len = (240, 360, 170)[self.variant.card_style]
        self._accent_bar(x0, y0 + int(6 * scale), int(bar_len * scale), start=-0.4)
        lesson_title = re.sub(r"\s*\((?:Beginner|Intermediate|"
                              r"Advanced)\)\s*$", "",
                              self.topic.title or "").strip()
        heading = (scene.heading or "").strip()
        # Heading is a fragment of the title ("WHY?" inside "Why Is
        # Every Username Already Taken?"): the title is the headline,
        # rendered once, larger; no slam repeat, no body repeat.
        heading_in_title = bool(
            lesson_title and heading
            and _norm_text(heading)
            and _norm_text(heading) in _norm_text(lesson_title)
            and len(_norm_words(heading)) <= 2)
        body = (scene.body or "").strip()
        body_is_new = bool(body) and not text_duplicates(body, lesson_title) \
            and not text_duplicates(body, heading) \
            and body.upper() != self.topic.category.upper()
        title_shown = ""
        y = y0 + int(30 * scale)
        # Tasteful greeting chip, visible on the first frame.
        self.greeting = greeting_text(scene)
        y += self._greeting_chip(x0, y, self.greeting, start=-0.6)
        y += int(28 * scale)
        if lesson_title and not text_duplicates(lesson_title, heading):
            if self.spec.is_short:
                size = int((66 if heading_in_title
                            else 44 if body_is_new else 52) * scale)
            else:
                size = int(42 * scale)
            fit = self._add_words(
                lesson_title, (x0, y, x1, y + int(210 * scale)),
                size, int(32 * scale), -0.95, 0.35,
                color=self.colors["ink"] if heading_in_title
                else self.colors["muted"])
            y += fit["height"] + int(24 * scale)
            title_shown = lesson_title
        self.hook_layout_title = title_shown
        if not heading_in_title and heading:
            words = heading.split()
            accent_idx = _accent_word_indexes(words)
            huge_i = max(accent_idx, key=lambda i: len(words[i])) \
                if accent_idx else min(range(len(words)),
                                       key=lambda i: -len(words[i]))
            before = " ".join(words[:huge_i])
            huge = words[huge_i].strip(":")
            after = " ".join(words[huge_i + 1:])
            huge_w = (x1 - x0) - (int(56 * scale) if self.spec.is_short else 0)
            huge_cap = int((132 if body_is_new else
                            96 if not self.spec.is_short and title_shown
                            else 210) * scale)
            huge_fit = fit_single_line(huge, huge_w, huge_cap,
                                       int(64 * scale))
            huge_h = int(huge_fit["size"] * 1.32)
            if before:
                fit = self._add_words(
                    before, (x0, y, x1, y + int(240 * scale)),
                    int((76 if self.spec.is_short else 70) * scale),
                    int(40 * scale), -0.4, 0.4)
                y += fit["height"] + int(18 * scale)
            sprite = glow_text_sprite(huge, huge_fit["font"],
                                      self.colors["cyan"], scale)
            self.elements.append({
                "sprite": sprite, "x": x0 - sprite.info["pad"],
                "y": y - sprite.info["pad"] // 2, "start": -0.38,
                "dur": 0.55, "mode": "slam", "dist": int(30 * scale),
                "depth": 0.9})
            y += huge_h + int(26 * scale)
            if after:
                fit = self._add_words(
                    after, (x0, y, x1, y + int(300 * scale)),
                    int((72 if self.spec.is_short else 66) * scale),
                    int(38 * scale), -0.85, 0.9)
                y += fit["height"] + int(36 * scale)
        # Reserve the lower frame for the UI story; body (false belief
        # etc.) only renders when it adds information AND fits above
        # the mock without crowding.
        authored = ui_mock_kind(scene, self.topic) in \
            storyboard.AUTHORED_MECHANISM_KINDS and not body_is_new
        if self.spec.is_short:
            # Large mechanism stage (sample42 tiny mock): authored
            # storyboards take ~62% of the content height; the
            # title/hook text above stays compact.
            mock_h = int(min((y1 - y0) * (0.62 if authored else 0.46),
                             (610 if authored else
                              350 if body_is_new else 470) * scale))
        else:
            mock_h = int(min((y1 - y0) * (0.58 if authored else 0.44),
                             (520 if authored else 460) * scale))
        # Never overlap title/hook heading (Long18 WRONG clipped
        # by the mock): mock starts below the heading block.
        mock_top = max(y1 - mock_h, y + int(24 * scale))
        mock_box = (x0, mock_top, x1, y1)
        body_shown = False
        if body_is_new and mock_box[1] - y > int(150 * scale):
            body_shown = True
            panel_y = y - int(14 * scale)
            panel_h = min(int(340 * scale), mock_box[1] - y - int(20 * scale))

            def _hook_panel(img, t, _y=panel_y, _x0=x0, _x1=x1,
                            _h=panel_h):
                draw = ImageDraw.Draw(img, "RGBA")
                _rounded(draw, [_x0 - int(14 * scale), _y,
                                _x1 + int(6 * scale), _y + _h],
                         int(28 * scale), fill=(8, 8, 12, 205))
            self.under.append(_hook_panel)
            fit = self._add_words(
                body, (x0, y, x1, y + panel_h - int(20 * scale)),
                int((62 if self.spec.is_short else 56) * scale),
                int(34 * scale), -1.1, 0.7)
            y += fit["height"] + int(36 * scale)
        # Animated UI story (signup phone for username topics, else the
        # keyword-matched mock). t_offset puts frame one mid-typing so
        # the thumbnail already shows the story, not an empty phone.
        labels = list(scene.bullets) or list(
            getattr(self.topic, "diagram", ()) or ())
        self._add_ui_mock(
            mock_box, labels=labels, stage=0,
            t_offset=2.2 if authored else 1.9)
        self.hook_layout = {
            "title_bottom": y, "roadmap_y": y1, "category_chip": None,
            "lesson_title": title_shown, "title_count": 1 if title_shown else 0,
            "heading_in_title": heading_in_title,
            "body_shown": body_shown,
            "greeting": self.greeting,
            "ui_mock": dict(self.ui_mock or {}),
            "equalizer_y": None,
        }

    def _build_point(self, x0, y0, x1, y1):
        scene, scale = self.scene, self.scale
        kind = scene.kind
        accent = {"pitfall": self.colors["amber"], "fact": self.colors["violet"],
                  "exercise": self.colors["green"]}.get(kind, self.colors["cyan"])
        label = {"pitfall": "The common trap", "fact": "Worth knowing",
                 "exercise": "Try this today",
                 "chapter": scene.chapter or scene.heading}.get(
                     kind, scene.chapter or scene.heading)
        fraction_early = None
        for bullet in scene.bullets:
            m = re.fullmatch(r"(\d+)\s*/\s*(\d+)", bullet.strip())
            if m:
                fraction_early = (int(m.group(1)), int(m.group(2)))
        number_match = re.search(r"(\d+)\s*$", scene.chapter or "")
        point_no = fraction_early[0] if fraction_early else \
            (int(number_match.group(1)) if number_match else None)
        label_x = x0
        if point_no is not None and kind == "point":
            num_sprite = glow_text_sprite(
                str(point_no), font("bold", int(150 * scale)),
                self.colors["cyan"], scale)
            self.elements.append({
                "sprite": num_sprite, "x": x0 - num_sprite.info["pad"],
                "y": y0 - int(26 * scale), "start": 0.08, "dur": 0.55,
                "mode": "slam", "dist": int(30 * scale), "depth": 0.9})
            label_x = x0 + int(150 * scale)
        if point_no is not None and kind == "point":
            # Body panel carries the full heading; label is the
            # consistent key-idea tag (sample42 point 3 differed).
            label = f"Key idea {point_no}"
        dots_w = int(190 * scale) if fraction_early else 0
        label_h = self._label(label, accent, label_x, y0 + int(34 * scale),
                              max_w=(x1 - label_x - dots_w))
        self._accent_bar(label_x, y0 + int(34 * scale) + label_h
                         + int(22 * scale), int(190 * scale), start=0.3)
        label_h += int(34 * scale)
        body = scene.body or scene.heading
        stat = extract_stat(body)
        fraction = None
        for bullet in scene.bullets:
            match = re.fullmatch(r"(\d+)\s*/\s*(\d+)", bullet.strip())
            if match:
                fraction = (int(match.group(1)), int(match.group(2)))
        # Reserves must fit the content box: long-form content is only
        # 643px tall, so a fixed 430px exercise reserve left a 37px
        # body panel (GitHub run 53026603432 crash). Cap every reserve
        # at a fraction of the content height and always leave a
        # readable body band.
        content_h = y1 - y0
        # Animated UI story under the body card (sample22: point
        # scenes were pure text + equalizer). Stat/exercise scenes
        # already carry a visual, so they keep their reserve.
        authored = ui_mock_kind(scene, self.topic) in \
            storyboard.AUTHORED_MECHANISM_KINDS
        mock_h = 0
        if not stat and kind != "exercise" and content_h > 520 * scale:
            if authored and self.spec.is_short:
                mock_h = int(min(content_h * 0.62, 610 * scale))
            elif authored:
                mock_h = int(min(content_h * 0.56, 430 * scale))
            else:
                mock_h = int(min(content_h * (0.40 if self.spec.is_short
                                              else 0.34),
                                 (440 if self.spec.is_short else 340)
                                 * scale))
        bottom_reserve = int(min((230 if stat else 170) * scale,
                                 content_h * 0.30))
        if mock_h:
            bottom_reserve = mock_h + int(24 * scale)
        if kind == "exercise":
            bottom_reserve = int(min(430 * scale, content_h * 0.42))
        body_top = y0 + label_h + int(86 * scale)
        body_bottom = y1 - bottom_reserve
        duplicate_body = text_duplicates(
            body, re.sub(r"^\d+\.\s*", "", scene.heading or ""))
        if duplicate_body and mock_h:
            # Heading already on screen; give the mechanism the
            # panel's space instead of an empty duplicate card.
            mock_h = int(min(content_h * 0.72,
                             mock_h + int(220 * scale)))
            bottom_reserve = mock_h + int(24 * scale)
            body_bottom = y1 - bottom_reserve
        self._ring(x1 - int(110 * scale), (body_top + body_bottom) / 2,
                   int(230 * scale))
        # Measure first so the kinetic block can be vertically centered.
        probe = fit_text(body, (x1 - x0 - int(72 * scale)) * 0.94,
                         body_bottom - body_top,
                         int((84 if self.spec.is_short else 72) * scale),
                         int(38 * scale), line_spacing=1.22)
        centered_top = body_top + max((body_bottom - body_top - probe["height"]) / 2, 0)
        # Glass panel behind the body fills the middle of the safe zone
        # so short point scenes don't leave a large empty band.
        panel_h = int(70 * scale) if duplicate_body else max(
            min(body_bottom - body_top,
                      max(probe["height"] + int(
                              (70 if authored else 150) * scale),
                          int((y1 - y0) * (0.20 if authored
                                            else 0.42)))),
                      int(60 * scale))
        panel_y = body_top + max((body_bottom - body_top - panel_h) / 2, 0)
        panel = glass_panel_sprite(int(x1 - x0), int(panel_h), scale,
                                   self.variant, accent=accent,
                                   radius=int(30 * scale), fill_alpha=232)
        pdraw = ImageDraw.Draw(panel, "RGBA")
        _rounded(pdraw, 
            [1, int(24 * scale), int(10 * scale), panel.height - int(24 * scale)],
            radius=int(5 * scale), fill=_rgba(accent, 235))
        if not duplicate_body:
            self.elements.append({"sprite": panel, "x": x0, "y": panel_y,
                                  "start": 0.3, "dur": 0.55, "mode": "pop",
                                  "dist": int(36 * scale)})
        words_before = len(self.word_elements)
        # Heading/body fully present early (sample42 point 2 panel
        # was empty at the contact frame): reveal in ~1s, then the
        # mechanism stage carries the scene.
        if not duplicate_body:
            self._add_words(body, (x0 + int(44 * scale), centered_top,
                                   x1 - int(28 * scale), body_bottom),
                            int((84 if self.spec.is_short else 72) * scale),
                            int(38 * scale), 0.12,
                            min(self.duration * 0.30, 1.1))
        if self.duration > 12:
            body_words = self.word_elements[words_before:]
            cycle_start = max((el["start"] for el in body_words), default=0) + 1.2

            def draw_word_cycle(img, t, _words=body_words, _s=cycle_start):
                # Reading-guide highlight keeps moving through the body
                # text for the whole (long) narration.
                if t < _s or not _words:
                    return
                draw = ImageDraw.Draw(img, "RGBA")
                idx = int((t - _s) / 0.85) % len(_words)
                el = _words[idx]
                pulse = 0.55 + 0.45 * math.sin(t * 5.0)
                uy = el["word_y"] + el["word_h"] * 1.04
                _rounded(draw, [el["word_x"] - int(8 * scale), uy,
                                el["word_x"] + el["word_w"] + int(8 * scale),
                                uy + max(int(8 * scale), 3)],
                         int(4 * scale),
                         fill=_rgba(self.colors["cyan"], int(150 * pulse)))
            self.over.append(draw_word_cycle)
        if stat:
            self.mechanism_kind = "count_up_stat"
            stat_box = (x0, y1 - int(200 * scale), x1, y1 - int(8 * scale))
            stat_start = min(self.duration * 0.45, 2.4)

            def draw_counter(img, t, _stat=stat, _box=stat_box, _s=stat_start):
                p = clamp01((t - _s) / 1.5)
                draw_stat(img, _stat, _box, scale, self.variant, p)
            self.over.append(draw_counter)
        elif kind == "exercise":
            self.mechanism_kind = "streak_calendar"
            cal_h = min(int(400 * scale), bottom_reserve - int(16 * scale))
            self._streak_calendar((x0, y1 - cal_h, x1, y1))
        elif mock_h:
            labels = list(scene.bullets) + list(
                getattr(self.topic, "diagram", ()) or ())
            self._add_ui_mock((x0, y1 - mock_h, x1, y1), labels=labels,
                              stage=point_no or 1)
        else:
            # Flagship default: mechanism diagram, never an
            # equalizer filler hold under a text card.
            labels = list(scene.bullets) + list(
                getattr(self.topic, "diagram", ()) or ())
            self._mechanism_strip(
                (x0, y1 - int(220 * scale), x1, y1),
                labels=labels, stage=point_no or 1)
        if kind == "pitfall":
            # Red X badge draws on beside the label (bad-pattern motif).
            badge_cx, badge_cy = x1 - int(70 * scale), y0 + int(70 * scale)
            badge_start = min(self.duration * 0.4, 2.2)

            def draw_x_badge(img, t, _cx=badge_cx, _cy=badge_cy,
                             _s=badge_start):
                p = clamp01((t - _s) / 0.8)
                if p <= 0:
                    return
                draw = ImageDraw.Draw(img, "RGBA")
                r = int(56 * scale) * ease_out_back(clamp01(p * 1.6))
                draw.ellipse([_cx - r, _cy - r, _cx + r, _cy + r],
                             outline=(255, 64, 64, 255),
                             width=max(int(6 * scale), 3))
                xr = r * 0.55
                first, second = clamp01(p * 2), clamp01(p * 2 - 1)
                if first > 0:
                    draw.line([(_cx - xr, _cy - xr),
                               (_cx - xr + 2 * xr * first,
                                _cy - xr + 2 * xr * first)],
                              fill=(255, 64, 64, 255),
                              width=max(int(9 * scale), 4))
                if second > 0:
                    draw.line([(_cx + xr, _cy - xr),
                               (_cx + xr - 2 * xr * second,
                                _cy - xr + 2 * xr * second)],
                              fill=(255, 64, 64, 255),
                              width=max(int(9 * scale), 4))
            self.over.append(draw_x_badge)
        if fraction:
            self._progress_dots(fraction, x1, y0 + label_h // 2)

    def _streak_calendar(self, box):
        """Animated UI mock: daily-streak calendar, checkmarks fill in
        one-by-one across the scene (reference motif)."""
        scale = self.scale
        x0, y0, x1, y1 = box
        start = 0.9
        span = max(self.duration * 0.72 - start, 1.0)

        def draw_calendar(img, t, _box=box, _start=start, _span=span):
            reveal = ease_out_cubic(clamp01((t - _start) / 0.6))
            if reveal <= 0:
                return
            draw = ImageDraw.Draw(img, "RGBA")
            slide = int((1 - reveal) * 50 * scale)
            bx0, by0, bx1, by1 = _box[0], _box[1] + slide, _box[2], _box[3] + slide
            _rounded(draw, [bx0 + int(9 * scale), by0 + int(13 * scale),
                            bx1, by1], int(28 * scale),
                     fill=(0, 0, 0, int(120 * reveal)))
            _rounded(draw, [bx0, by0, bx1 - int(9 * scale),
                            by1 - int(13 * scale)], int(28 * scale),
                     fill=(18, 18, 24, int(238 * reveal)),
                     outline=_rgba(self.colors["cyan"], int(220 * reveal)),
                     width=max(int(3 * scale), 2))
            draw.line([(bx0 + int(30 * scale), by0 + 2),
                       (bx1 - int(40 * scale), by0 + 2)],
                      fill=_rgba(self.colors["cyan"], int(235 * reveal)),
                      width=max(int(3 * scale), 1))
            draw.text((bx0 + int(36 * scale), by0 + int(30 * scale)),
                      "Your daily streak", font=font("bold", int(36 * scale)),
                      fill=(248, 248, 244, int(255 * reveal)))
            draw.text((bx1 - int(36 * scale), by0 + int(34 * scale)),
                      "7 day streak", font=font("bold", int(28 * scale)),
                      fill=_rgba(self.colors["cyan"], int(255 * reveal)),
                      anchor="ra")
            cols, rows = 7, 3
            grid_top = by0 + int(104 * scale)
            cell_w = (bx1 - bx0 - int(72 * scale)) / cols
            cell_h = (by1 - grid_top - int(30 * scale)) / rows
            filled = int(clamp01((t - _start - 0.5) / _span) * 14)
            for i in range(cols * rows):
                cx = bx0 + int(36 * scale) + (i % cols) * cell_w
                cy = grid_top + (i // cols) * cell_h
                pad = int(7 * scale)
                if i < filled:
                    _rounded(draw, [cx + pad, cy + pad, cx + cell_w - pad,
                                    cy + cell_h - pad], int(14 * scale),
                             fill=_rgba(self.colors["cyan"], 255))
                    mx, my = cx + cell_w / 2, cy + cell_h / 2
                    r = min(cell_w, cell_h) * 0.24
                    draw.line([(mx - r, my), (mx - r * 0.3, my + r * 0.8),
                               (mx + r, my - r * 0.8)],
                              fill=(10, 10, 10, 255),
                              width=max(int(6 * scale), 3))
                else:
                    _rounded(draw, [cx + pad, cy + pad, cx + cell_w - pad,
                                    cy + cell_h - pad], int(14 * scale),
                             fill=(34, 34, 40, int(220 * reveal)))
                    draw.text((cx + cell_w / 2, cy + cell_h / 2), str(i + 1),
                              font=font("bold", int(28 * scale)),
                              fill=(170, 168, 160, int(255 * reveal)),
                              anchor="mm")
        self.over.append(draw_calendar)

    def _equalizer(self, x, y):
        """Animated accent bars — alive motion under text without a stat."""
        scale = self.scale

        def draw_eq(img, t, _x=x, _y=y):
            draw = ImageDraw.Draw(img, "RGBA")
            bars, bar_w, gap = 18, int(16 * scale), int(14 * scale)
            max_h = int(104 * scale)
            reveal = ease_out_cubic(clamp01((t - 0.8) / 0.8))
            for i in range(bars):
                wave = 0.5 + 0.5 * math.sin(t * 4.4 + i * 0.72)
                wave *= 0.55 + 0.45 * math.sin(t * 0.9 + i * 0.21)
                h = max(int(max_h * wave * reveal), 4)
                bx = _x + i * (bar_w + gap)
                color = _lerp(self.colors["cyan"], self.colors["violet"],
                              i / bars)
                _rounded(draw, [bx, _y + max_h - h, bx + bar_w,
                                        _y + max_h], radius=bar_w // 2,
                                       fill=_rgba(color, 190))
        self.under.append(draw_eq)

    def _progress_dots(self, fraction, right_x, y):
        scale = self.scale
        done, total = fraction

        def draw_dots(img, t, _done=done, _total=total, _rx=right_x, _y=y):
            draw = ImageDraw.Draw(img, "RGBA")
            r = int(15 * scale)
            gap = int(52 * scale)
            for i in range(_total):
                cx = _rx - (_total - 1 - i) * gap - r
                pop = ease_out_back(clamp01((t - 0.7 - i * 0.22) / 0.45))
                rr = max(r * pop, 1)
                if i < _done:
                    draw.ellipse([cx - rr, _y - rr, cx + rr, _y + rr],
                                 fill=_rgba(self.colors["cyan"], 255))
                else:
                    draw.ellipse([cx - rr, _y - rr, cx + rr, _y + rr],
                                 outline=_rgba(self.colors["muted"], 200),
                                 width=max(int(3 * scale), 1))
        self.over.append(draw_dots)

    def _build_diagram(self, box):
        """Diagram scene = the UI mock with the lesson labels inside it
        (database/identity cards, browser results, chart bars...),
        not three text boxes plus a body line repeating them."""
        scale = self.scale
        x0, y0, x1, y1 = box
        labels = list(self.scene.bullets) or list(
            getattr(self.topic, "diagram", ()) or ())
        body = (self.scene.body or "").strip()
        # Body that merely joins the bullet labels with arrows (or
        # repeats the title) is not rendered again under the mock.
        body_is_new = bool(body) and not text_duplicates(
            body, " ".join(labels)) and not text_duplicates(
            body, self.topic.title or "")
        mock_box = box
        if body_is_new and y1 - y0 > int(420 * scale):
            split = y1 - int(120 * scale)
            mock_box = (x0, y0, x1, split)
            self._add_words(body, (x0, split + int(24 * scale), x1, y1),
                            int(38 * scale), int(26 * scale),
                            min(self.duration * 0.5, 2.2), 1.0,
                            align="center", color=self.colors["muted"])
        kind = ui_mock_kind(self.scene, self.topic)
        if kind == "signup":
            kind = "database"  # mechanism = identity cards / constraint
        self._add_ui_mock(mock_box, labels=labels, stage=0, kind=kind)

    def _build_recap(self, x0, y0, x1, y1):
        """Brief recap (42-55s Short pacing): ONE compact takeaway
        card + small numbered labels. Not three full point cards
        repeated; reveals land fast, then the scene ends — no
        equalizer filler hold."""
        scene, scale = self.scene, self.scale
        # Checklist voice/screen count must match: recap shows EVERY
        # bullet the narration enumerates (4-item Long checklist was
        # capped to 3 on screen by the CTA label helper).
        labels = [complete_label(re.sub(r"^\d+\s*[·.)]\s*", "",
                                        str(b).strip()))
                  for b in (scene.bullets or ()) if str(b).strip()]
        labels = [label for label in labels
                  if label and not re.fullmatch(r"\d+\s*/\s*\d+", label)]
        takeaway = recap_takeaway(scene)
        self._label(scene.heading or "Recap", self.colors["cyan"],
                    x0, y0 + int(10 * scale), start=0.05)
        self._accent_bar(x0, y0 + int(74 * scale), int(190 * scale),
                         start=0.12)
        probe = fit_text(takeaway, (x1 - x0 - int(76 * scale)) * 0.94,
                         int(300 * scale),
                         int((58 if self.spec.is_short else 52) * scale),
                         int(32 * scale), line_spacing=1.16)
        take_h = int(min(max(probe["height"] + int(72 * scale),
                             int(150 * scale)), int(320 * scale)))
        authored = ui_mock_kind(scene, self.topic) in \
            storyboard.AUTHORED_MECHANISM_KINDS
        strip_h = int(min((470 if authored and self.spec.is_short
                           else 320) * scale,
                          max(240 * scale, (y1 - y0) *
                              (0.46 if authored and self.spec.is_short
                               else 0.30))))
        stack_h = int(118 * scale) + take_h + int(36 * scale) + \
            len(labels) * int(92 * scale) + strip_h + int(18 * scale)
        take_top = y0 + int(118 * scale) + max(
            int(((y1 - y0) - stack_h) * 0.35), 0)
        panel = glass_panel_sprite(int(x1 - x0), take_h, scale,
                                   self.variant, accent=self.colors["cyan"],
                                   radius=int(30 * scale), fill_alpha=238)
        pdraw = ImageDraw.Draw(panel, "RGBA")
        _rounded(pdraw, [1, int(24 * scale), int(10 * scale),
                         panel.height - int(24 * scale)],
                 radius=int(5 * scale),
                 fill=_rgba(self.colors["cyan"], 235))
        self.elements.append({"sprite": panel, "x": x0, "y": take_top,
                              "start": 0.15, "dur": 0.5, "mode": "pop",
                              "dist": int(34 * scale)})
        self._add_words(takeaway,
                        (x0 + int(44 * scale), take_top + int(34 * scale),
                         x1 - int(32 * scale), take_top + take_h - int(24 * scale)),
                        int((58 if self.spec.is_short else 52) * scale),
                        int(32 * scale), 0.12,
                        min(self.duration * 0.3, 0.9))
        # Small numbered labels: one compact row each, staggered fast.
        label_top = take_top + take_h + int(36 * scale)
        # Strip yields before numbered labels overlap it.
        needed = len(labels) * int(72 * scale)
        strip_h = int(max(120 * scale, min(
            strip_h, y1 - int(18 * scale) - label_top - needed)))
        avail = y1 - strip_h - int(18 * scale) - label_top
        n = max(len(labels), 1)
        row_h = int(max(54 * scale, min(
            92 * scale, (avail - int(20 * scale) * (n - 1)) / n))) \
            if labels else 0
        rows = []
        for i, label in enumerate(labels):
            ry = label_top + i * (row_h + int(20 * scale))
            rows.append((x0, ry, x1, ry + row_h))
            sprite = Image.new("RGBA", (int(x1 - x0), row_h), (0, 0, 0, 0))
            sdraw = ImageDraw.Draw(sprite, "RGBA")
            _rounded(sdraw, [1, 1, int(x1 - x0) - 10, row_h - 10],
                     int(22 * scale), fill=(20, 20, 28, 232),
                     outline=_rgba(self.colors["panel_edge"], 255),
                     width=max(int(2 * scale), 1))
            cx, cy, r = int(52 * scale), row_h // 2, int(30 * scale)
            sdraw.ellipse([cx - r, cy - r, cx + r, cy + r],
                          fill=_rgba(self.colors["cyan"], 255))
            sdraw.text((cx, cy), str(i + 1),
                       font=font("bold", int(34 * scale)),
                       fill=(10, 10, 10, 255), anchor="mm")
            fit = fit_single_line(label, (x1 - x0) - int(150 * scale),
                                  int(40 * scale), int(26 * scale),
                                  kind="regular")
            sdraw.text((int(108 * scale), cy), label, font=fit["font"],
                       fill=_rgba(self.colors["ink"], 255), anchor="lm")
            # Check draws on after the row lands (dynamic, in over).
            self.elements.append({
                "sprite": sprite, "x": x0, "y": ry,
                "start": 0.55 + i * 0.28, "dur": 0.45, "mode": "left",
                "dist": int(70 * scale)})

            def draw_check(img, t, _ry=ry, _row_h=row_h, _i=i):
                p = clamp01((t - 0.95 - _i * 0.28) / 0.4)
                if p <= 0:
                    return
                draw = ImageDraw.Draw(img, "RGBA")
                _mock_check(draw, x1 - int(58 * scale), _ry + _row_h / 2,
                            int(24 * scale), self.colors["green"], scale, p)
            self.over.append(draw_check)
        self._mechanism_strip(
            (x0, y1 - strip_h, x1, y1), labels=labels, stage=0)
        self.recap_layout = {"takeaway": takeaway, "labels": labels,
                             "rows": rows, "compact": True,
                             "mechanism": self.mechanism_kind}

    def code_visible_count(self, t: float) -> int:
        if not hasattr(self, "_code"):
            return 0
        return sum(1 for ln in self._code["lines"] if t >= ln["start"])

    def _build_code(self, box):
        self.mechanism_kind = "typed_code"
        scale = self.scale
        code_text = self.scene.code or self.topic.code or "// code"
        ext = {"javascript": "js", "typescript": "ts", "python": "py",
               "sql": "sql"}.get(self.scene.language or self.topic.language, "js")
        # Fallback only (script sets scene.filename from the lesson):
        # derive from code content, never slug fragments — slug slicing
        # produced deadlock-detection.sql over transaction SQL.
        upper = code_text.upper()
        if "BEGIN;" in upper or "UPDATE ACCOUNTS" in upper:
            base_name = "transactions"
        elif ext == "sql":
            base_name = "query"
        else:
            fn = re.search(r"function\s+([A-Za-z_$][\w$]*)", code_text)
            base_name = fn.group(1) if fn else "main"
        is_demo = self.scene.kind == "demo_code"
        line_offset = 0
        highlight_from = 0
        if is_demo:
            # Scrolling editor: cumulative file, readable window —
            # a few settled lines above the block being typed.
            all_lines = code_text.splitlines()
            window = 11
            highlight_from = max(self.scene.highlight_from, 0)
            line_offset = max(0, min(highlight_from - 2,
                                     max(len(all_lines) - window, 0)))
            code_text = "\n".join(all_lines[line_offset:
                                            line_offset + window])
            highlight_from -= line_offset
        prepared = prepare_code(
            code_text, box, scale, self.variant,
            filename=self.scene.filename or f"{base_name}.{ext}",
            line_offset=line_offset)
        self._code = prepared
        prepared["demo"] = is_demo
        prepared["highlight_from"] = highlight_from
        lines = prepared["lines"]
        n = len(lines)
        for i, line in enumerate(lines):
            if is_demo and i < highlight_from:
                line["start"] = -1.0  # already written, settled
            elif is_demo:
                # Calm readable typing: new block spreads across
                # ~55% of the scene, then holds for breathing room.
                new_i = i - highlight_from
                new_n = max(n - highlight_from, 1)
                line["start"] = self._spread(
                    new_i, new_n, base=0.6, span_fraction=0.55)
            else:
                # First line pre-filled so editor never appears empty.
                line["start"] = -0.45 if i == 0 else self._spread(
                    i, n, base=0.45, span_fraction=0.68)
            line["is_new"] = bool(is_demo and i >= highlight_from)
        panel = prepared["panel"]
        mode_text = f"{self.scene.heading} {self.scene.body} {' '.join(self.scene.bullets)}".lower()
        code_mode = "bad" if ("bad" in mode_text or "✗" in self.scene.heading) else \
            ("fix" if ("fix" in mode_text or "✓" in self.scene.heading) else "")
        if code_mode:
            def draw_code_mode(img, t, _prep=prepared, _mode=code_mode):
                draw = ImageDraw.Draw(img, "RGBA")
                bx0, by0 = _prep["box"][0], _prep["panel_y"]
                bx1, by1 = _prep["box"][2], _prep["panel_y"] + _prep["panel_h"]
                color = (255, 64, 64) if _mode == "bad" else self.colors["cyan"]
                pulse = 0.6 + 0.4 * math.sin(t * 4.0)
                for grow, alpha in ((12, 40), (6, 90), (0, 235)):
                    g = int(grow * scale)
                    _rounded(draw, [bx0 - g, by0 - g, bx1 + g, by1 + g],
                             int(32 * scale),
                             outline=_rgba(color, int(alpha * pulse)),
                             width=max(int(4 * scale), 2))
                # Badge: red X (bad) / green check (fix), draws on.
                p = clamp01((t - 0.9) / 0.7)
                if p > 0:
                    cx, cy = bx1 - int(58 * scale), by0 + int(58 * scale)
                    r = int(40 * scale) * ease_out_back(clamp01(p * 1.5))
                    draw.ellipse([cx - r, cy - r, cx + r, cy + r],
                                 fill=_rgba(color, 255))
                    xr = r * 0.5
                    if _mode == "bad":
                        draw.line([(cx - xr, cy - xr), (cx + xr, cy + xr)],
                                  fill=(255, 255, 255, 255),
                                  width=max(int(8 * scale), 3))
                        draw.line([(cx + xr, cy - xr), (cx - xr, cy + xr)],
                                  fill=(255, 255, 255, 255),
                                  width=max(int(8 * scale), 3))
                    else:
                        draw.line([(cx - xr, cy), (cx - xr * 0.3, cy + xr * 0.8),
                                   (cx + xr, cy - xr * 0.8)],
                                  fill=(10, 10, 10, 255),
                                  width=max(int(8 * scale), 3))
                if _mode == "bad":
                    # Red strikethrough grows across revealed bad lines.
                    for line in _prep["lines"]:
                        lp = clamp01((t - line["start"] - 0.45) / 0.5)
                        if lp <= 0:
                            continue
                        sx0 = line["x"] + int(70 * scale)
                        sx1 = sx0 + (line["text_end_x"] - sx0) * ease_out_cubic(lp)
                        sy = line["y"] + line["h"] / 2
                        draw.line([(sx0, sy), (sx1, sy)],
                                  fill=(255, 64, 64, 200),
                                  width=max(int(5 * scale), 2))
            self.over.append(draw_code_mode)
        if box[3] - box[1] - prepared["panel_h"] > int(260 * scale):
            self._equalizer(box[0], box[3] - int(124 * scale))

        def draw_code(img, t, _prep=prepared):
            refl = _prep.get("reflection")
            if refl is not None:
                ry = int(_prep["panel_y"] + _prep["panel_h"] + 6 * scale)
                if ry + refl.height <= _prep["box"][3] + int(30 * scale):
                    img.paste(refl, (int(_prep["panel_x"]), ry), refl)
            img.paste(_prep["panel"], (int(_prep["panel_x"]),
                                       int(_prep["panel_y"])), _prep["panel"])
            # Beat scanline: a light band rakes the editor on each
            # beat, so a settled snippet still gets a fresh event.
            _bi, _since = beat_phase(t, self.spec.is_short)
            if _bi >= 0 and _since < 0.7:
                _draw = ImageDraw.Draw(img, "RGBA")
                _p = ease_in_out_cubic(clamp01(_since / 0.7))
                _x = _prep["box"][0] + (_prep["box"][2] - _prep["box"][0]) * _p
                _band = int(90 * scale)
                _fade = math.sin(clamp01(_since / 0.7) * math.pi)
                _draw.polygon(
                    [(_x - _band, _prep["panel_y"] + _prep["panel_h"]),
                     (_x + _band, _prep["panel_y"] + _prep["panel_h"]),
                     (_x + _band + int(60 * scale), _prep["panel_y"]),
                     (_x - _band + int(60 * scale), _prep["panel_y"])],
                    fill=_rgba(self.colors["cyan"], int(20 * _fade)))
            draw = ImageDraw.Draw(img, "RGBA")
            lines_ = _prep["lines"]
            revealed = [ln for ln in lines_ if t >= ln["start"]]
            if not revealed:
                return
            if len(revealed) < len(lines_):
                active = revealed[-1]
            else:  # highlight sweep keeps cycling through the snippet
                cycle = int(max(t - lines_[-1]["start"] - 0.7, 0) / 1.15)
                active = lines_[cycle % len(lines_)]
            # Highlight sweep behind the active line.
            sweep = ease_out_cubic(clamp01((t - active["start"]) / 0.5)) \
                if len(revealed) < len(lines_) else 1.0
            hx0 = _prep["box"][0] + int(14 * scale)
            hx1 = hx0 + (_prep["box"][2] - _prep["box"][0]
                         - int(28 * scale)) * sweep
            _rounded(draw, [hx0, active["y"] + 3, hx1,
                            active["y"] + active["h"] - 3],
                     int(12 * scale), fill=_rgba(self.colors["cyan"], 44),
                     outline=_rgba(self.colors["cyan"],
                                   int(90 + 60 * (0.5 + 0.5 * math.sin(t * 4.0)))),
                     width=max(int(2 * scale), 1))
            _rounded(draw, 
                [hx0, active["y"] + 3, hx0 + int(7 * scale),
                 active["y"] + active["h"] - 3], radius=int(3 * scale),
                fill=_rgba(self.colors["cyan"], 255))
            for idx, line in enumerate(lines_):
                if t < line["start"]:
                    continue
                entrance = clamp01((t - line["start"]) / 0.4)
                sprite = line["sprite"] if line is active else line["dim"]
                if (_prep.get("demo") and line.get("is_new")) or \
                        (not _prep.get("demo") and line["start"] > -0.4):
                    # Character typing: reveal the line left-to-right
                    # over the gap until the next line starts.
                    nxt = (lines_[idx + 1]["start"]
                           if idx + 1 < len(lines_)
                           else line["start"] + 1.2)
                    nxt = min(nxt, line["start"] + 1.15)
                    type_p = clamp01((t - line["start"])
                                     / max(nxt - line["start"], 0.3))
                    if type_p < 1:
                        cut = max(int(sprite.width
                                      * (0.18 + 0.82 * type_p)), 4)
                        piece = sprite.crop((0, 0, cut, sprite.height))
                        img.paste(piece, (int(line["x"]), int(line["y"])),
                                  piece)
                        continue
                    img.paste(sprite, (int(line["x"]), int(line["y"])),
                              sprite)
                elif entrance < 1:
                    # Slide in from the LEFT: sliding from the right
                    # pushed long lines past the panel's right edge
                    # mid-entrance (the clipped-code bug).
                    _paste_alpha(img, sprite,
                                 int(line["x"] - (1 - ease_out_cubic(entrance))
                                     * 26 * scale),
                                 int(line["y"]), ease_out_cubic(entrance))
                else:
                    img.paste(sprite, (int(line["x"]), int(line["y"])), sprite)
            # Blinking typing cursor at the end of the active line, inside
            # the reserved right pad (never over the last glyph).
            if int(t / 0.53) % 2 == 0:
                cx = min(active["text_end_x"] + int(16 * scale),
                         _prep["box"][2] - int(36 * scale))
                draw.rectangle([cx, active["y"] + active["h"] * 0.22,
                                cx + max(int(9 * scale), 3),
                                active["y"] + active["h"] * 0.78],
                               fill=_rgba(self.colors["cyan"], 235))
        self.under.append(draw_code)

    def _build_demo_output(self, box):
        """Animated terminal / browser mock showing verified output.

        Lines arrive one by one at a calm pace, then hold — the pause
        after output is part of the lesson. Edge-case scenes show the
        small snippet above its output.
        """
        scale = self.scale
        scene = self.scene
        x0, y0, x1, y1 = box
        self.mechanism_kind = "terminal_output"
        browser = scene.output_kind == "browser"
        # Optional snippet (edge cases) occupies the top third.
        out_box = box
        if scene.code:
            split = y0 + int((y1 - y0) * 0.42)
            self._build_code((x0, y0, x1, split))
            self.mechanism_kind = "terminal_output"
            out_box = (x0, split + int(24 * scale), x1, y1)
        ox0, oy0, ox1, oy1 = out_box
        w, h = int(ox1 - ox0), int(oy1 - oy0)
        panel = glass_panel_sprite(
            w, h, scale, self.variant,
            accent=self.colors["green"] if not browser
            else self.colors["cyan"],
            radius=int(28 * scale), fill_alpha=246)
        draw = ImageDraw.Draw(panel, "RGBA")
        chrome_h = int(76 * scale)
        for i, color in enumerate([(255, 95, 86), (255, 189, 46),
                                   (39, 201, 63)]):
            cx = int((44 + i * 44) * scale)
            cy = int(38 * scale)
            r = int(12 * scale)
            draw.ellipse([cx - r, cy - r, cx + r, cy + r],
                         fill=_rgba(color, 255))
        title = ("localhost:3000 — " + (scene.filename or "app")
                 if browser else
                 "$ " + (scene.body if not scene.code
                         else "node " + (scene.filename or "main.js")))
        fit = fit_single_line(title, w * 0.72, int(30 * scale),
                              int(20 * scale), kind="mono")
        if browser:
            _rounded(draw, [int(190 * scale), int(14 * scale),
                            w - int(36 * scale), int(62 * scale)],
                     int(24 * scale), fill=(26, 28, 36, 255),
                     outline=_rgba(self.colors["muted"], 120),
                     width=max(int(2 * scale), 1))
            draw.text((int(224 * scale), int(38 * scale)), title,
                      font=fit["font"], fill=(235, 240, 235, 255),
                      anchor="lm")
        else:
            draw.text((int(190 * scale), int(38 * scale)), title,
                      font=fit["font"],
                      fill=_rgba(self.colors["green"], 255), anchor="lm")
        lines = list(scene.output) or ["(no output)"]
        inner_h = h - chrome_h - int(36 * scale)
        size = int(38 * scale)
        while size > 16:
            fnt = font("mono", size)
            if (len(lines) * int(size * 1.55) <= inner_h and all(
                    _text_w("  " + ln, fnt) <= w - int(90 * scale)
                    for ln in lines)):
                break
            size -= 2
        fnt = font("mono", size)
        line_h = int(size * 1.55)
        if lines and len(lines) * line_h < inner_h:
            line_h = min(int(inner_h / len(lines)), int(size * 2.0))
        sprites = []
        for i, text in enumerate(lines):
            sprite = Image.new("RGBA", (w - int(48 * scale), line_h),
                               (0, 0, 0, 0))
            sdraw = ImageDraw.Draw(sprite, "RGBA")
            is_ui = text.startswith("UI:")
            prompt = "› " if browser else "  "
            color = (self.colors["cyan"] if is_ui else
                     self.colors["green"] if not browser else
                     (235, 240, 235))
            sdraw.text((int(10 * scale), line_h / 2), prompt + text,
                       font=fnt, fill=_rgba(color, 255), anchor="lm")
            sprites.append({
                "sprite": sprite,
                "x": ox0 + int(24 * scale),
                "y": oy0 + chrome_h + i * line_h,
                "start": self._spread(i, len(lines), base=0.7,
                                      span_fraction=0.5),
                "text": text,
            })
        self._demo_output = {"panel": panel, "x": ox0, "y": oy0,
                             "lines": sprites, "browser": browser}

        def draw_output(img, t, _panel=panel, _sprites=sprites):
            img.paste(_panel, (int(ox0), int(oy0)), _panel)
            draw2 = ImageDraw.Draw(img, "RGBA")
            revealed = [sp for sp in _sprites if t >= sp["start"]]
            for sp in revealed:
                p = clamp01((t - sp["start"]) / 0.45)
                sprite = sp["sprite"]
                if p < 1:  # type in left-to-right, calmly
                    cut = max(int(sprite.width * (0.15 + 0.85 * p)), 4)
                    piece = sprite.crop((0, 0, cut, sprite.height))
                    img.paste(piece, (int(sp["x"]), int(sp["y"])), piece)
                else:
                    img.paste(sprite, (int(sp["x"]), int(sp["y"])),
                              sprite)
            # Blinking cursor under the last revealed line; after the
            # final line it rests there during the breathing hold.
            if revealed and int(t / 0.6) % 2 == 0:
                last = revealed[-1]
                cy = last["y"] + line_h + int(6 * scale)
                if cy < oy1 - int(30 * scale):
                    draw2.rectangle(
                        [ox0 + int(36 * scale), cy,
                         ox0 + int(36 * scale) + max(int(12 * scale), 3),
                         cy + int(26 * scale)],
                        fill=_rgba(self.colors["green"]
                                   if not browser
                                   else self.colors["cyan"], 220))
            # Gentle pulse on the newest line so the eye rests there.
            if revealed:
                last = revealed[-1]
                pulse = 0.5 + 0.5 * math.sin(t * 3.0)
                _rounded(draw2, [ox0 + int(12 * scale), last["y"] + 2,
                                 ox1 - int(12 * scale),
                                 last["y"] + line_h - 2],
                         int(12 * scale),
                         outline=_rgba(self.colors["cyan"],
                                       int(40 + 60 * pulse)),
                         width=max(int(2 * scale), 1))
        self.under.append(draw_output)


    def _handle_chip(self, y, start=1.0, label=None):
        scale = self.scale
        x0, _, x1, _ = self.content
        # Outro on screen: Subscribe to ScaleWithTech + website;
        # Instagram follow secondary on the chip (not spoken).
        if label is None:
            label = (f"IG {INSTAGRAM_HANDLE}" if self.spec.is_short
                     else BRAND_HANDLE)
        sprite = _chip_sprite(label, x1 - x0, int(80 * scale), scale,
                              self.variant, accent_edge=True)
        # Centre inside the content box, not the frame: on Shorts the
        # content box stops at the union-safe right edge.
        self.elements.append({"sprite": sprite,
                              "x": x0 + (x1 - x0 - sprite.width) // 2,
                              "y": y, "start": start, "dur": 0.55,
                              "mode": "pop", "dist": int(36 * scale)})

    def _build_short_cta(self, x0, y0, x1, y1):
        """Short outro visual: the full hierarchy on screen even when
        the spoken CTA is compact (<=6s) — labelled Comment 1/2/3
        meanings first, then Subscribe, then the website, Instagram
        secondary and last, nothing after it. No icon/tagline/brand
        stack (the header already carries the brand), and the reveal
        schedule compresses with the scene duration so every element
        has landed well before the scene ends."""
        scale = self.scale
        cx = (x0 + x1) / 2
        labels = cta_choice_labels(self.scene)
        self.greeting = greeting_text(self.scene, outro=True)
        # Reveal budget: everything landed by ~72% of a compact CTA,
        # never stretched past 3.6s on a longer one.
        budget = min(max(self.duration * 0.72, 1.2), 3.6)
        dur = min(0.45, budget * 0.18)
        comment_start = budget * 0.08
        # Stack geometry (design units x scale), centred in content.
        greeting_h = int(62 * scale)
        comment_h = int(88 * scale)
        row_h = int(76 * scale)
        rows_h = (len(labels) * (row_h + int(14 * scale))
                  if labels else int(110 * scale))
        subscribe_h = int(72 * scale)
        website_h = int(58 * scale)
        handle_h = int(80 * scale)
        gaps = int((22 + 18 + 26 + 10 + 24) * scale)
        stack_h = (greeting_h + comment_h + rows_h + subscribe_h
                   + website_h + handle_h + gaps)
        y = y0 + max((y1 - y0 - stack_h) / 2, 0)
        y += self._greeting_chip(x0, y, self.greeting, start=0.0,
                                 center=True)
        y += int(22 * scale)
        # Comment heading: bubble + word, centred as one row.
        bubble = Image.new("RGBA", (int(98 * scale), int(84 * scale)),
                           (0, 0, 0, 0))
        bdraw = ImageDraw.Draw(bubble, "RGBA")
        _rounded(bdraw, [int(7 * scale), int(7 * scale), int(91 * scale),
                         int(64 * scale)], int(22 * scale),
                 outline=(248, 248, 244, 255),
                 width=max(int(6 * scale), 3))
        bdraw.polygon([(int(28 * scale), int(62 * scale)),
                       (int(28 * scale), int(82 * scale)),
                       (int(50 * scale), int(62 * scale))],
                      fill=(248, 248, 244, 255))
        word = glow_text_sprite("Comment", font("bold", int(62 * scale)),
                                self.colors["ink"], scale, glow_alpha=60)
        row_w = bubble.width + word.width - word.info["pad"]
        row_x = cx - row_w / 2
        self.elements.append({"sprite": bubble, "x": row_x, "y": y,
                              "start": comment_start, "dur": dur,
                              "mode": "pop", "dist": int(26 * scale)})
        self.elements.append({
            "sprite": word,
            "x": row_x + bubble.width - word.info["pad"] + int(10 * scale),
            "y": y - word.info["pad"] // 2 + int(6 * scale),
            "start": comment_start + budget * 0.04, "dur": dur,
            "mode": "pop", "dist": int(24 * scale)})
        y += comment_h + int(18 * scale)
        # Numbered meaning rows: "1  Millions registered" etc.
        rows = []
        if labels:
            label_w = min(x1 - x0, int(920 * scale))
            label_x = cx - label_w / 2
            for i, label in enumerate(labels):
                ry = y + i * (row_h + int(14 * scale))
                rows.append((label_x, ry, label_x + label_w, ry + row_h))
                sprite = Image.new("RGBA", (int(label_w), row_h),
                                   (0, 0, 0, 0))
                sdraw = ImageDraw.Draw(sprite, "RGBA")
                _rounded(sdraw, [1, 1, int(label_w) - 10, row_h - 10],
                         int(22 * scale), fill=(20, 20, 28, 235),
                         outline=_rgba(self.colors["panel_edge"], 255),
                         width=max(int(2 * scale), 1))
                ccx, ccy, r = int(52 * scale), row_h // 2, int(31 * scale)
                sdraw.ellipse([ccx - r, ccy - r, ccx + r, ccy + r],
                              fill=_rgba(self.colors["cyan"], 255))
                sdraw.text((ccx, ccy), str(i + 1),
                           font=font("bold", int(36 * scale)),
                           fill=(10, 10, 10, 255), anchor="mm")
                fit = fit_single_line(label, label_w - int(140 * scale),
                                      int(40 * scale), int(26 * scale),
                                      kind="regular")
                sdraw.text((int(108 * scale), ccy), label,
                           font=fit["font"],
                           fill=_rgba(self.colors["ink"], 255), anchor="lm")
                self.elements.append({
                    "sprite": sprite, "x": label_x, "y": ry,
                    "start": budget * (0.18 + i * 0.12), "dur": dur,
                    "mode": "left", "dist": int(70 * scale)})
            y += rows_h + int(26 * scale)
        else:
            for i in range(3):
                circle = Image.new("RGBA", (int(96 * scale),
                                            int(96 * scale)), (0, 0, 0, 0))
                cdraw = ImageDraw.Draw(circle, "RGBA")
                r = int(42 * scale)
                cdraw.ellipse([int(48 * scale) - r, int(48 * scale) - r,
                               int(48 * scale) + r, int(48 * scale) + r],
                              fill=_rgba(self.colors["cyan"], 255))
                cdraw.text((int(48 * scale), int(48 * scale)), str(i + 1),
                           font=font("bold", int(48 * scale)),
                           fill=(10, 10, 10, 255), anchor="mm")
                self.elements.append({
                    "sprite": circle,
                    "x": cx + (i - 1) * int(124 * scale) - int(48 * scale),
                    "y": y, "start": budget * (0.18 + i * 0.12),
                    "dur": dur, "mode": "pop", "dist": int(26 * scale)})
            y += rows_h + int(26 * scale)
        # On screen: Subscribe -> website -> Instagram (not spoken).
        fit = self._add_words("Subscribe to ScaleWithTech",
                              (x0, y, x1, y + subscribe_h),
                              int(56 * scale), int(36 * scale),
                              budget * 0.55, budget * 0.16,
                              align="center", accent=True)
        y += subscribe_h + int(10 * scale)
        fit = self._add_words(DISPLAY_WEBSITE,
                              (x0, y, x1, y + website_h),
                              int(44 * scale), int(28 * scale),
                              budget * 0.68, budget * 0.16,
                              align="center", color=self.colors["cyan"],
                              accent=False)
        y += website_h + int(24 * scale)
        handle_y = min(y, y1 - handle_h)
        self._handle_chip(handle_y, start=budget * 0.82,
                          label=f"IG {INSTAGRAM_HANDLE}")
        self.cta_layout = {"labels": labels, "rows": rows,
                           "website": DISPLAY_WEBSITE,
                           "instagram": INSTAGRAM_HANDLE,
                           "subscribe": "Subscribe to ScaleWithTech",
                           "greeting": self.greeting,
                           "handle_y": handle_y,
                           "comment_start": comment_start,
                           "reveal_end": budget,
                           "compact": self.duration <= 6.0}
        self._comment_choice_motion(rows)

    def _build_cta(self, x0, y0, x1, y1):
        """Outro: greeting chip, brand, Subscribe + pages.dev website,
        Comment 1/2/3 WITH their meanings labelled beside the numbers
        (scene.bullets), Instagram chip secondary. Everything lands
        by ~3.5s — no stretched filler hold at the end of a 42-55s
        Short."""
        if self.spec.is_short:
            self._build_short_cta(x0, y0, x1, y1)
            return
        scale = self.scale
        cx = (x0 + x1) / 2
        labels = cta_choice_labels(self.scene)
        self.greeting = greeting_text(self.scene, outro=True)
        y = y0
        y += self._greeting_chip(x0, y, self.greeting, start=0.05,
                                 center=True)
        y += int(14 * scale)
        # Glowing </> outro mark (compact: labelled rows need the room).
        icon = Image.new("RGBA", (int(210 * scale), int(150 * scale)),
                         (0, 0, 0, 0))
        idraw = ImageDraw.Draw(icon, "RGBA")
        _rounded(idraw, [int(40 * scale), int(16 * scale),
                         int(170 * scale), int(128 * scale)],
                 int(30 * scale), fill=(14, 14, 10, 235),
                 outline=_rgba(self.colors["cyan"], 255),
                 width=max(int(5 * scale), 2))
        idraw.text((int(105 * scale), int(72 * scale)), "</>",
                   font=font("mono_bold", int(62 * scale)),
                   fill=_rgba(self.colors["cyan"], 255), anchor="mm")
        glow = icon.filter(ImageFilter.GaussianBlur(
            radius=max(int(16 * scale), 4)))
        icon_sprite = Image.new("RGBA", icon.size, (0, 0, 0, 0))
        icon_sprite.paste(glow, (0, 0), glow)
        icon_sprite.paste(icon, (0, 0), icon)
        self.elements.append({"sprite": icon_sprite,
                              "x": cx - icon_sprite.width / 2, "y": y,
                              "start": 0.12, "dur": 0.55, "mode": "pop",
                              "dist": int(28 * scale)})
        y += int(128 * scale)
        fit = self._add_words(BRAND_NAME, (x0, y, x1, y + int(88 * scale)),
                              int(68 * scale), int(42 * scale), 0.3, 0.55,
                              align="center", accent=False)
        y += fit["height"] + int(16 * scale)
        self._accent_bar(cx - int(150 * scale), y, int(300 * scale),
                         start=0.55)
        y += int(30 * scale)
        fit = self._add_words(
            "daily tech insights and interesting facts",
            (x0, y, x1, y + int(52 * scale)), int(37 * scale),
            int(26 * scale), 0.7, 0.55, align="center",
            color=self.colors["muted"], accent=False)
        y += fit["height"] + int(18 * scale)
        fit = self._add_words("Subscribe to ScaleWithTech",
                              (x0, y, x1, y + int(76 * scale)),
                              int(54 * scale), int(36 * scale), 0.9, 0.55,
                              align="center", accent=True)
        y += fit["height"] + int(10 * scale)
        fit = self._add_words(DISPLAY_WEBSITE,
                              (x0, y, x1, y + int(58 * scale)),
                              int(42 * scale), int(28 * scale), 1.1, 0.55,
                              align="center", color=self.colors["muted"],
                              accent=False)
        y += fit["height"] + int(26 * scale)
        comment_start = min(max(self.duration * 0.32, 1.25), 2.4)
        # Comment heading: bubble + word, centred as one row.
        bubble = Image.new("RGBA", (int(104 * scale), int(90 * scale)),
                           (0, 0, 0, 0))
        bdraw = ImageDraw.Draw(bubble, "RGBA")
        _rounded(bdraw, [int(7 * scale), int(7 * scale), int(97 * scale),
                         int(68 * scale)], int(22 * scale),
                 outline=(248, 248, 244, 255),
                 width=max(int(6 * scale), 3))
        bdraw.polygon([(int(30 * scale), int(66 * scale)),
                       (int(30 * scale), int(88 * scale)),
                       (int(54 * scale), int(66 * scale))],
                      fill=(248, 248, 244, 255))
        word = glow_text_sprite("Comment", font("bold", int(64 * scale)),
                                self.colors["ink"], scale, glow_alpha=60)
        row_w = bubble.width + word.width - word.info["pad"]
        row_x = cx - row_w / 2
        self.elements.append({"sprite": bubble, "x": row_x, "y": y,
                              "start": comment_start, "dur": 0.45,
                              "mode": "pop", "dist": int(26 * scale)})
        self.elements.append({
            "sprite": word,
            "x": row_x + bubble.width - word.info["pad"] + int(10 * scale),
            "y": y - word.info["pad"] // 2 + int(6 * scale),
            "start": comment_start + 0.15, "dur": 0.45, "mode": "pop",
            "dist": int(24 * scale)})
        y += int(94 * scale)
        # Numbered meaning rows: "1  Millions registered" etc.
        rows = []
        if labels:
            label_w = min(x1 - x0, int(920 * scale))
            label_x = cx - label_w / 2
            row_h = int(72 * scale)
            for i, label in enumerate(labels):
                ry = y + i * (row_h + int(14 * scale))
                rows.append((label_x, ry, label_x + label_w, ry + row_h))
                sprite = Image.new("RGBA", (int(label_w), row_h),
                                   (0, 0, 0, 0))
                sdraw = ImageDraw.Draw(sprite, "RGBA")
                _rounded(sdraw, [1, 1, int(label_w) - 10, row_h - 10],
                         int(22 * scale), fill=(20, 20, 28, 235),
                         outline=_rgba(self.colors["panel_edge"], 255),
                         width=max(int(2 * scale), 1))
                ccx, ccy, r = int(52 * scale), row_h // 2, int(31 * scale)
                sdraw.ellipse([ccx - r, ccy - r, ccx + r, ccy + r],
                              fill=_rgba(self.colors["cyan"], 255))
                sdraw.text((ccx, ccy), str(i + 1),
                           font=font("bold", int(36 * scale)),
                           fill=(10, 10, 10, 255), anchor="mm")
                fit = fit_single_line(label, label_w - int(140 * scale),
                                      int(40 * scale), int(26 * scale),
                                      kind="regular")
                sdraw.text((int(108 * scale), ccy), label,
                           font=fit["font"],
                           fill=_rgba(self.colors["ink"], 255), anchor="lm")
                self.elements.append({
                    "sprite": sprite, "x": label_x, "y": ry,
                    "start": comment_start + 0.35 + i * 0.32, "dur": 0.45,
                    "mode": "left", "dist": int(70 * scale)})
            y += len(labels) * (row_h + int(14 * scale)) + int(8 * scale)
        else:
            # No meanings supplied: numbered circles only (legacy).
            for i in range(3):
                circle = Image.new("RGBA", (int(96 * scale),
                                            int(96 * scale)), (0, 0, 0, 0))
                cdraw = ImageDraw.Draw(circle, "RGBA")
                r = int(42 * scale)
                cdraw.ellipse([int(48 * scale) - r, int(48 * scale) - r,
                               int(48 * scale) + r, int(48 * scale) + r],
                              fill=_rgba(self.colors["cyan"], 255))
                cdraw.text((int(48 * scale), int(48 * scale)), str(i + 1),
                           font=font("bold", int(48 * scale)),
                           fill=(10, 10, 10, 255), anchor="mm")
                self.elements.append({
                    "sprite": circle,
                    "x": cx + (i - 1) * int(124 * scale) - int(48 * scale),
                    "y": y, "start": comment_start + 0.35 + i * 0.32,
                    "dur": 0.45, "mode": "pop", "dist": int(26 * scale)})
            y += int(122 * scale)
        handle_y = min(y, y1 - int(84 * scale))
        self._handle_chip(handle_y,
                          start=min(max(self.duration * 0.7, 2.6), 3.6))
        self.cta_layout = {"labels": labels, "rows": rows,
                           "website": DISPLAY_WEBSITE,
                           "greeting": self.greeting,
                           "handle_y": handle_y,
                           "comment_start": comment_start}
        self._comment_choice_motion(rows)

    # -- frame --------------------------------------------------------------
    def frame(self, t: float, global_t: float | None = None,
              caption_text: str = "", caption_progress: float = 0.0,
              caption_age: float = 9.0,
              progress: float | None = None) -> Image.Image:
        spec = self.spec
        img = None
        if self.world is not None:
            try:
                video_progress = progress if progress is not None else (
                    self.index + min(t / self.duration, 1.0)) / self.total
                img = self.world.render(spec.width, spec.height, t,
                                        self.duration, video_progress)
                if self._scrim is not None:
                    img.paste(self._scrim, (0, 0), self._scrim)
            except Exception:
                # 3D must never sink a render: fall back to 2D for
                # this and every later frame of the scene.
                self.world = None
                self.world_kind = None
                img = None
        if img is None:
            img = _background_base(spec.width, spec.height,
                                   self.variant).copy()
            draw_background(img, self.variant,
                            t if global_t is None else global_t)
        # Chrome fades/slides in at the scene start, then stays put.
        chrome_p = ease_out_cubic(clamp01((t + 0.45) / 0.45))
        slide = int((1 - chrome_p) * 18 * self.scale)
        for sprite, px, py in self._chrome_pieces:
            offset = -slide if py == 0 else slide
            _paste_alpha(img, sprite, px, py + offset, chrome_p)
        for fn in self.under:
            fn(img, t)
        for el in self.elements:
            draw_element(img, el, t)
        if self.word_elements:
            draw_accent_sweeps(img, self.word_elements, t, self.variant,
                               self.scale)
        for fn in self.over:
            fn(img, t)
        draw_foreground(img, spec, self.variant, t)
        draw_cinematic_beat(img, spec, self.variant, t)
        # Burned captions ALWAYS show (Camera Translation review:
        # "no captions visible"). De-dup applies to on-screen body
        # text, never to the caption pill viewers read along with.
        if caption_text:
            draw_caption_animated(img, spec, caption_text, caption_progress,
                                  self.scale, self.variant, age=caption_age)
        if progress is not None:
            draw_progress(ImageDraw.Draw(img), spec, progress, self.variant,
                          strip=self.strip)
        return img


def make_animator(scene: Scene, spec: FormatSpec, topic: Topic, index: int,
                  total: int, duration: float,
                  variant: Variant | None = None) -> SceneAnimator:
    return SceneAnimator(scene, spec, topic, index, total, duration, variant)


def render_scene_base(scene: Scene, spec: FormatSpec, topic: Topic,
                      index: int, total: int, code_reveal: float = 1.0,
                      variant: Variant | None = None) -> Image.Image:
    """Fully-revealed scene frame (settled animation state)."""
    if variant is not None:
        set_active_variant(variant)
    duration = 8.0
    animator = SceneAnimator(scene, spec, topic, index, total, duration,
                             variant)
    t = duration if code_reveal >= 1.0 else duration * 0.68 * code_reveal
    return animator.frame(t, global_t=index * duration + t,
                          progress=(index + 1) / max(total, 1))


_COVER_STOP = {"at", "the", "a", "an", "and", "or", "of", "to", "in",
               "on", "for", "with", "is", "are", "be", "as", "by"}


def cover_title(title: str, max_words: int = 5) -> str:
    """Few-words cover headline that never ends on a dangling stopword.

    Truncating "Cursor Pagination Beats OFFSET at Scale" to five words
    left "...at" hanging with "Scale" dropped; strip trailing
    stopwords (and punctuation) after truncating instead.
    """
    short = re.split(r"[:\-–—]", title)[0].strip() or title
    words = short.split()
    if len(words) > max_words:
        words = words[:max_words]
        while len(words) > 2 and words[-1].strip(".,:;!?").lower() in _COVER_STOP:
            words.pop()
    return " ".join(words).strip(" ,:;-–—") or short


def _fit_hook(hook: str, max_w: float, max_h: float, start_size: int,
              min_size: int, max_lines: int) -> dict:
    """Fit the huge thumbnail hook: shrink until every word fits the
    width WHOLE (fit_text would break an over-long word into
    fragments at huge sizes — "Transformations" must never split),
    the widened inter-word space fits, and the stack fits height."""
    size = max(int(start_size), 10)
    while size > 10:
        fnt = font("bold", size)
        if any(_text_w(word, fnt) > max_w for word in hook.split()):
            size -= 4
            continue
        fit = fit_text(hook, max_w, max_h, size, min_size,
                       line_spacing=1.10, max_lines=max_lines)
        space = max(_text_w(" ", fit["font"]), fit["size"] * 0.30)
        widest = max(
            (sum(_text_w(w, fit["font"]) for w in line.split())
             + space * max(len(line.split()) - 1, 0)
             for line in fit["lines"]), default=0)
        if widest <= max_w + 1 and fit["height"] <= max_h:
            return fit
        size = fit["size"] - 4
    return fit_text(hook, max_w, max_h, 10, 10, line_spacing=1.10)


def _render_short_cover(topic: Topic, title: str, v: Variant) -> Image.Image:
    """2160x3840 Short/Reel cover: one huge hook, minimal elements.

    Big-hook thumbnail, not a dense slide: small brand lockup, accent
    bar, the <=5-word hook set huge, and a single category chip.
    No handle line, no roadmap chips. The whole lockup stays inside
    config.cover_key_box (Instagram 1:1 / 4:5 centre crops and the
    union-safe right edge); only decorative background bleeds out.
    """
    width, height = THUMBNAIL_SIZES["short"]
    scale = width / 1080.0  # 2.0 at 4K; == spec_scale(SHORT)
    img = background(width, height, v)
    colors = _c(v)
    kx0, ky0, kx1, ky1 = cover_key_box(width, height)
    key_w = kx1 - kx0

    hook = cover_title(title, max_words=5)
    board = storyboard.storyboard_for(topic)
    mech_kind = board["kind"] if board and board["kind"] in (
        "camera_ocr", "spam_filter",
        "notification_system", "deleted_files",
        "physical") else ""

    # Measure the stack first, then centre it in the key box.
    logo_h = int(64 * scale)
    gap_logo = int(40 * scale)
    bar_h = int(12 * scale)
    gap_bar = int(36 * scale)
    # Spam mechanism is the cover's second hero (envelope + 92%
    # meter + Junk split must read at grid size), so it takes
    # over half the key box; the hook stays huge above it.
    spam_cover = mech_kind == "spam_filter"
    title_max_h = int((ky1 - ky0) * (
        0.29 if spam_cover else 0.34 if mech_kind else 0.66))
    mech_h = int((ky1 - ky0) * (0.52 if spam_cover else 0.46)) \
        if mech_kind else 0
    fit = _fit_hook(hook, key_w, title_max_h, int(216 * scale),
                    int(54 * scale), max_lines=5)
    gap_chip = int((30 if spam_cover else 44) * scale)
    chip_h = int(74 * scale)
    stack_h = (logo_h + gap_logo + bar_h + gap_bar + fit["height"]
               + (gap_chip + mech_h if mech_kind else 0)
               + gap_chip + chip_h)
    y = ky0 + max((ky1 - ky0 - stack_h) // 2, 0)

    draw = ImageDraw.Draw(img, "RGBA")
    # Minimal brand lockup: play mark + brand, one line.
    logo_r = int(30 * scale)
    cx, cy = kx0 + logo_r, y + logo_h // 2
    draw.ellipse([cx - logo_r, cy - logo_r, cx + logo_r, cy + logo_r],
                 outline=colors["cyan"], width=max(int(5 * scale), 2))
    draw.polygon([(cx - logo_r * 0.35, cy - logo_r * 0.45),
                  (cx - logo_r * 0.35, cy + logo_r * 0.45),
                  (cx + logo_r * 0.55, cy)], fill=colors["cyan"])
    brand_x = cx + logo_r + int(20 * scale)
    brand = fit_single_line(BRAND_NAME, kx1 - brand_x, int(48 * scale),
                            int(30 * scale))
    draw.text((brand_x, cy), BRAND_NAME, font=brand["font"],
              fill=colors["ink"], anchor="lm")
    y += logo_h + gap_logo

    bar = accent_bar_sprite(int(250 * scale), scale, v)
    img.paste(bar, (kx0, y), bar)
    y += bar_h + gap_bar

    draw = ImageDraw.Draw(img, "RGBA")
    accent_words = _accent_word_indexes(hook.split())
    word_no = 0
    for line in fit["lines"]:
        x = kx0
        space = max(_text_w(" ", fit["font"]), fit["size"] * 0.30)
        for word in line.split():
            fill = colors["cyan"] if word_no in accent_words else colors["ink"]
            draw.text((x + int(3 * scale), y + int(3 * scale)), word,
                      font=fit["font"], fill=(0, 0, 0, 170))
            draw.text((x, y), word, font=fit["font"],
                      fill=_rgba(fill, 255))
            x += _text_w(word, fit["font"]) + space
            word_no += 1
        y += fit["line_h"]
    mech_box = ()
    if mech_kind:
        # Thumbnail shows the mechanism itself (phone scanning the
        # sign, OCR boxes, morph; scored email landing in Junk),
        # never a dashboard (4/10 / 5.5/10 reviews). Spam gets its
        # dedicated three-element cover mechanism (hero envelope,
        # EXAMPLE 92% meter, Inbox/Junk split) instead of a frozen
        # mid-animation dashboard frame.
        y += gap_chip
        mech_box = (kx0, y, kx1, y + mech_h)
        if spam_cover:
            _spam_cover_mechanism(
                ImageDraw.Draw(img, "RGBA"), mech_box, scale, colors)
        else:
            draw_ui_mock(img, mech_box, mech_kind,
                         3.6 if mech_kind == "deleted_files"
                         else 5.6, 8.0, scale, v,
                         labels=tuple(topic.diagram or ()),
                         scene_text=topic.title)
        y += mech_h
    y += gap_chip

    chip = _chip_sprite(topic.category.upper(), key_w, chip_h, scale, v,
                        accent_edge=True)
    img.paste(chip, (kx0, y), chip)
    img.info["cover_hook"] = hook
    img.info["cover_words"] = len(hook.split())
    img.info["cover_font_size"] = fit["size"]
    img.info["cover_elements"] = ("brand", "accent_bar", "hook",
                                  "category_chip") + (
        ("mechanism:" + mech_kind,) if mech_kind else ())
    img.info["cover_mechanism"] = mech_kind
    img.info["cover_mechanism_box"] = mech_box
    img.info["cover_mechanism_labels"] = (
        ("EXAMPLE 92%", "Inbox", "Junk") if spam_cover else ())
    return img


def render_thumbnail(topic: Topic, spec: FormatSpec, title: str,
                     variant: Variant | None = None) -> Image.Image:
    """Bold few-words cover, auto-fit inside its box — never clipped.

    Big-hook thumbnail, not a dense slide: brand/category header,
    accent bar, and the <=5-word hook set huge. Nothing else.
    Canvas always equals config.THUMBNAIL_SIZES[spec.name]: Shorts
    2160x3840 dual-platform cover (key content inside the Instagram
    centre-crop key box), long-form 3840x2160 YouTube thumbnail.
    Long-form scale is height-based via spec_scale (2160/1080 = 2.0);
    width/1080 would be 3.56 and blow every constant up ~1.78x.
    """
    if variant is not None:
        set_active_variant(variant)
    v = _resolve(variant)
    if spec.is_short:
        return _render_short_cover(topic, title, v)
    width, height = THUMBNAIL_SIZES["long"]
    thumb_spec = FormatSpec(spec.name, width, height, spec.fps, 0, 0, (0, 0))
    scale = spec_scale(thumb_spec)
    img = background(width, height, v)
    margin = int(width * 0.07)
    header = header_sprite(thumb_spec, topic, v)
    img.paste(header, (0, 0), header)
    draw = ImageDraw.Draw(img, "RGBA")
    hook = cover_title(title, max_words=5)
    board = storyboard.storyboard_for(topic)
    mech_kind = board["kind"] if board and board["kind"] in (
        "camera_ocr", "spam_filter",
        "notification_system", "deleted_files",
        "physical") else ""
    # Spam mechanism takes the larger right half so the envelope,
    # 92% meter and Junk split read at thumbnail size; the hook
    # stays bold in the remaining left column.
    spam_cover = mech_kind == "spam_filter"
    box_top = int(height * (0.18 if spam_cover else 0.22))
    box_bottom = int(height * (0.89 if spam_cover else 0.86))
    hook_w = int(width * (0.42 if spam_cover else 0.50)) \
        if mech_kind else width - margin * 2
    fit = _fit_hook(hook, hook_w, box_bottom - box_top,
                    int(196 * scale), int(54 * scale), max_lines=4)
    y = box_top + max((box_bottom - box_top - fit["height"]) // 2, 0)
    bar = accent_bar_sprite(int(250 * scale), scale, v)
    img.paste(bar, (margin, y - int(64 * scale)), bar)
    draw = ImageDraw.Draw(img, "RGBA")
    colors = _c(v)
    accent_words = _accent_word_indexes(hook.split())
    word_no = 0
    for line in fit["lines"]:
        x = margin
        space = max(_text_w(" ", fit["font"]), fit["size"] * 0.30)
        for word in line.split():
            fill = colors["cyan"] if word_no in accent_words else colors["ink"]
            draw.text((x + int(3 * scale), y + int(3 * scale)), word,
                      font=fit["font"], fill=(0, 0, 0, 170))
            draw.text((x, y), word, font=fit["font"],
                      fill=_rgba(fill, 255))
            x += _text_w(word, fit["font"]) + space
            word_no += 1
        y += fit["line_h"]
    mech_box = ()
    if mech_kind:
        mech_box = (int(width * (0.485 if spam_cover else 0.56)),
                    box_top, width - margin, box_bottom)
        if spam_cover:
            _spam_cover_mechanism(
                ImageDraw.Draw(img, "RGBA"), mech_box, scale, colors)
        else:
            draw_ui_mock(img, mech_box, mech_kind,
                         3.6 if mech_kind == "deleted_files"
                         else 5.6, 8.0, scale, v,
                         labels=tuple(topic.diagram or ()),
                         scene_text=topic.title)
    img.info["cover_hook"] = hook
    img.info["cover_words"] = len(hook.split())
    img.info["cover_font_size"] = fit["size"]
    img.info["cover_elements"] = ("header", "accent_bar", "hook") + (
        ("mechanism:" + mech_kind,) if mech_kind else ())
    img.info["cover_mechanism"] = mech_kind
    img.info["cover_mechanism_box"] = mech_box
    img.info["cover_mechanism_labels"] = (
        ("EXAMPLE 92%", "Inbox", "Junk") if spam_cover else ())
    return img
