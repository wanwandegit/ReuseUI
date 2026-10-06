"""Resolve a full-page visual reference for the Sketch-only pipeline.

Priority: a user-supplied image, then a preview embedded in the .sketch, then a simple
rasterization of the ui_tree. The rasterized image is not a final renderer; it only gives
the existing multimodal matching a visual context aligned with the PageIR when no
standalone screenshot exists. Exact geometry and styling still come from ui_tree/PageIR.
"""

from __future__ import annotations

import io
import logging
import zipfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageColor, ImageDraw, ImageFont, ImageOps

log = logging.getLogger(__name__)


def _page_size(tree: dict) -> tuple[int, int]:
    try:
        width = max(1, int(round(float(tree.get("width") or 375))))
        height = max(1, int(round(float(tree.get("height") or 812))))
    except (TypeError, ValueError):
        return 375, 812
    return width, height


def _preview_candidates(sketch_path: str) -> list[tuple[int, bytes]]:
    candidates: list[tuple[int, bytes]] = []
    try:
        with zipfile.ZipFile(sketch_path, "r") as archive:
            for name in archive.namelist():
                low = name.replace("\\", "/").lower()
                if not low.endswith((".png", ".jpg", ".jpeg")):
                    continue
                if not ("preview" in low or "quicklook" in low or "thumbnail" in low):
                    continue
                data = archive.read(name)
                candidates.append((len(data), data))
    except (OSError, zipfile.BadZipFile, KeyError) as exc:
        log.debug("读取 Sketch preview 失败: %s", exc)
    return sorted(candidates, key=lambda item: item[0], reverse=True)


def _extract_preview(sketch_path: str, tree: dict) -> Image.Image | None:
    target_w, target_h = _page_size(tree)
    target_ratio = target_w / target_h
    for _size, data in _preview_candidates(sketch_path):
        try:
            image = Image.open(io.BytesIO(data)).convert("RGB")
        except Exception:
            continue
        ratio = image.width / max(image.height, 1)
        # A multi-artboard canvas preview usually has a clearly different aspect
        # ratio, so fall through to structural rasterization.
        if abs(ratio - target_ratio) / max(target_ratio, 0.01) > 0.15:
            continue
        return image.resize((target_w, target_h), Image.Resampling.LANCZOS)
    return None


def _hex_color(value: Any, default: str = "#FFFFFF") -> str:
    if not isinstance(value, str):
        return default
    text = value.strip()
    try:
        if len(text) == 9 and text.startswith("#"):
            # ArkUI commonly uses #AARRGGBB, Pillow uses #RRGGBBAA.
            text = f"#{text[3:]}{text[1:3]}"
        ImageColor.getcolor(text, "RGBA")
        return text
    except (ValueError, TypeError):
        return default


def _fills(node: dict) -> list[dict]:
    value = node.get("fills")
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    style = node.get("style") or {}
    value = style.get("fills") if isinstance(style, dict) else None
    return [item for item in (value or []) if isinstance(item, dict)]


def _rect(node: dict, sx: float, sy: float) -> tuple[int, int, int, int]:
    def n(key: str) -> float:
        try:
            return float(node.get(key) or 0)
        except (TypeError, ValueError):
            return 0.0
    x, y, w, h = n("x"), n("y"), n("width"), n("height")
    return (
        int(round(x * sx)), int(round(y * sy)),
        int(round((x + w) * sx)), int(round((y + h) * sy)),
    )


def _font(size: int) -> ImageFont.ImageFont:
    candidates = (
        Path("C:/Windows/Fonts/msyh.ttc"),
        Path("C:/Windows/Fonts/segoeui.ttf"),
        Path("C:/Windows/Fonts/arial.ttf"),
    )
    for path in candidates:
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), max(6, size))
            except OSError:
                continue
    return ImageFont.load_default()


def _find_media(media_dir: Path, image_ref: str) -> Path | None:
    name = Path(image_ref).name
    direct = media_dir / name
    if direct.is_file():
        return direct
    stem = Path(name).stem
    for candidate in media_dir.glob(f"{stem}.*"):
        if candidate.is_file():
            return candidate
    return None


def _rasterize_tree(tree: dict, media_dir: Path) -> Image.Image:
    page_w, page_h = _page_size(tree)
    # 1x logical size is enough; matching realigns against the ui_tree.
    image = Image.new("RGB", (page_w, page_h), "#FFFFFF")
    draw = ImageDraw.Draw(image, "RGBA")
    sx = image.width / max(float(tree.get("width") or page_w), 1.0)
    sy = image.height / max(float(tree.get("height") or page_h), 1.0)

    def paint(node: dict) -> None:
        box = _rect(node, sx, sy)
        if box[2] <= box[0] or box[3] <= box[1]:
            return
        fills = _fills(node)
        for fill in fills:
            image_ref = fill.get("image_ref")
            painted_image = False
            if image_ref:
                source = _find_media(media_dir, str(image_ref))
                if source:
                    try:
                        with Image.open(source) as src:
                            fitted = ImageOps.fit(
                                src.convert("RGB"),
                                (box[2] - box[0], box[3] - box[1]),
                                method=Image.Resampling.LANCZOS,
                            )
                            image.paste(fitted, (box[0], box[1]))
                            painted_image = True
                    except OSError:
                        pass
            color = fill.get("backgroundColor") or fill.get("color")
            if color and not painted_image:
                draw.rectangle(box, fill=_hex_color(color, "#FFFFFF"))

        text = node.get("text")
        if isinstance(text, str) and text.strip():
            style = node.get("style") or {}
            try:
                font_size = int(round(float(
                    node.get("fontSize") or (style.get("fontSize") if isinstance(style, dict) else 0) or 14
                ) * sy))
            except (TypeError, ValueError):
                font_size = 14
            color = node.get("textColor") or (
                style.get("textColor") if isinstance(style, dict) else None
            ) or "#222222"
            draw.multiline_text(
                (box[0], box[1]), text, fill=_hex_color(color, "#222222"),
                font=_font(font_size), spacing=1,
            )

        # Sketch layers are ordered foreground first; drawing in reverse lets the
        # foreground cover the background last.
        for child in reversed(node.get("layers", []) or []):
            if isinstance(child, dict) and child.get("isVisible", True) is not False:
                paint(child)

    paint(tree)
    return image


def resolve_design_image(
    sketch_path: str,
    supplied_image_path: str,
    ui_tree: dict,
    output_dir: str | Path,
) -> tuple[str, str]:
    """Return the resolved image path and where it came from.

    The source is one of supplied, sketch_preview or synthetic.
    """
    if supplied_image_path:
        supplied = Path(supplied_image_path)
        if not supplied.is_file():
            raise FileNotFoundError(f"设计稿截图不存在: {supplied}")
        return str(supplied.resolve()), "supplied"

    out_path = Path(output_dir)
    out_path.mkdir(exist_ok=True, parents=True)
    resolved = out_path / "design_reference.png"
    preview = _extract_preview(sketch_path, ui_tree)
    if preview is not None:
        preview.save(resolved)
        log.info("未提供截图，已从 Sketch preview 提取视觉参考: %s", resolved)
        return str(resolved), "sketch_preview"

    media_dir = out_path / "perception_json" / "resources" / "base" / "media"
    synthetic = _rasterize_tree(ui_tree, media_dir)
    synthetic.save(resolved)
    log.warning("Sketch 无可用整页 preview，已从 ui_tree 合成视觉参考: %s", resolved)
    return str(resolved), "synthetic"
