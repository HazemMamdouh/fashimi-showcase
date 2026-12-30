"""Background removal and canvas fitting.

Rendered pictures arrive on plain white, so a flood fill from the border is enough. GrabCut takes over when a
model ignored the request for a plain background. Production used a neural matting model for this step.
"""

import cv2
import numpy as np
from PIL import Image

WORK = 900  # the mask is computed at this size and scaled back up


def _border_fill(rgb: np.ndarray, tolerance: int) -> np.ndarray:
    """Marks background reachable from the edge. Enclosed areas of the same colour stay foreground."""
    height, width = rgb.shape[:2]
    mask = np.zeros((height + 2, width + 2), np.uint8)
    flags = 4 | (255 << 8) | cv2.FLOODFILL_MASK_ONLY | cv2.FLOODFILL_FIXED_RANGE
    step = max(1, min(height, width) // 40)
    seeds = [(x, y) for x in range(0, width, step) for y in (0, height - 1)]
    seeds += [(x, y) for y in range(0, height, step) for x in (0, width - 1)]
    edge = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]]).astype(np.int16)
    typical = np.median(edge, axis=0)
    for x, y in seeds:
        looks_like_background = np.abs(rgb[y, x].astype(np.int16) - typical).max() <= tolerance * 2
        if looks_like_background and not mask[y + 1, x + 1]:
            cv2.floodFill(rgb, mask, (x, y), 0, (tolerance,) * 3, (tolerance,) * 3, flags)
    return mask[1:-1, 1:-1]


def _grabcut(rgb: np.ndarray) -> np.ndarray:
    height, width = rgb.shape[:2]
    mask = np.zeros((height, width), np.uint8)
    margin_x, margin_y = max(2, width // 25), max(2, height // 25)
    rect = (margin_x, margin_y, width - 2 * margin_x, height - 2 * margin_y)
    cv2.grabCut(rgb, mask, rect, np.zeros((1, 65)), np.zeros((1, 65)), 4, cv2.GC_INIT_WITH_RECT)
    return np.where((mask == cv2.GC_BGD) | (mask == cv2.GC_PR_BGD), 255, 0).astype(np.uint8)


def cut_out(image: Image.Image) -> Image.Image:
    """Returns the subject as RGBA. An image that already has transparency is left alone."""
    if image.mode == "RGBA" and image.getchannel("A").getextrema()[0] < 250:
        return image
    full = image.convert("RGB")
    small = full.copy()
    small.thumbnail((WORK, WORK), Image.Resampling.LANCZOS)
    rgb = np.array(small)
    background = _border_fill(rgb, 14)
    if not 0.05 < (background > 0).mean() < 0.97:
        background = _grabcut(rgb)
    subject = 255 - background
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    subject = cv2.erode(cv2.morphologyEx(subject, cv2.MORPH_OPEN, kernel), kernel)
    # Keep the main shape and anything at least 4% of its size (the second shoe, a belt end).
    count, labels, stats, _ = cv2.connectedComponentsWithStats(subject)
    if count > 1:
        areas = stats[1:, cv2.CC_STAT_AREA]
        keep = np.flatnonzero(areas >= areas.max() * 0.04) + 1
        subject = np.where(np.isin(labels, keep), 255, 0).astype(np.uint8)
    subject = cv2.GaussianBlur(subject, (0, 0), 0.8)
    result = full.convert("RGBA")
    result.putalpha(Image.fromarray(subject).resize(full.size, Image.Resampling.BILINEAR))
    return result


def on_plain_white(image: Image.Image) -> bool:
    """A soft studio background, with its gradient and shadows, cannot be flood-filled without leaving patches."""
    rgb = np.asarray(image.convert("RGB").resize((96, 96), Image.Resampling.BOX))
    edge = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]])
    return bool(np.median(edge.min(axis=1)) >= 249)


def present(image: Image.Image, width: int, height: int) -> Image.Image:
    """The picture as the app shows it: cut out when it stands on white, and otherwise the photo as it is."""
    if image.mode == "RGBA" or on_plain_white(image):
        return fit_canvas(cut_out(image), width, height)
    photo = image.convert("RGB")
    photo.thumbnail((width, height), Image.Resampling.LANCZOS)
    return photo


def trim(image: Image.Image) -> Image.Image:
    box = image.getchannel("A").point(lambda a: 255 if a > 8 else 0).getbbox()
    return image.crop(box) if box else image


def fit_canvas(image: Image.Image, width: int, height: int, margin: float = 0.03) -> Image.Image:
    """Centres the trimmed subject on a transparent canvas, so every image in the app lines up."""
    subject = trim(image)
    room_w, room_h = width * (1 - 2 * margin), height * (1 - 2 * margin)
    scale = min(room_w / subject.width, room_h / subject.height)
    size = (max(1, round(subject.width * scale)), max(1, round(subject.height * scale)))
    subject = subject.resize(size, Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    canvas.alpha_composite(subject, ((width - size[0]) // 2, (height - size[1]) // 2))
    return canvas
