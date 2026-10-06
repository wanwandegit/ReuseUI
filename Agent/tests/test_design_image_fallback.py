from __future__ import annotations

import io
import zipfile

from PIL import Image

from Agent.perception.design_image import resolve_design_image


def _png_bytes(size=(750, 1624), color="#336699") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def test_resolve_design_image_prefers_supplied_file(tmp_path):
    supplied = tmp_path / "screen.png"
    supplied.write_bytes(_png_bytes())
    path, source = resolve_design_image(
        str(tmp_path / "unused.sketch"), str(supplied),
        {"width": 375, "height": 812}, tmp_path / "out",
    )
    assert source == "supplied"
    assert path == str(supplied.resolve())


def test_resolve_design_image_extracts_matching_sketch_preview(tmp_path):
    sketch = tmp_path / "page.sketch"
    with zipfile.ZipFile(sketch, "w") as archive:
        archive.writestr("previews/preview.png", _png_bytes())
    path, source = resolve_design_image(
        str(sketch), "", {"width": 375, "height": 812}, tmp_path / "out",
    )
    assert source == "sketch_preview"
    with Image.open(path) as image:
        assert image.size == (375, 812)


def test_resolve_design_image_synthesizes_when_preview_missing(tmp_path):
    sketch = tmp_path / "page.sketch"
    with zipfile.ZipFile(sketch, "w") as archive:
        archive.writestr("meta.json", "{}")
    tree = {
        "name": "Page", "_class": "artboard",
        "x": 0, "y": 0, "width": 375, "height": 812,
        "fills": [{"backgroundColor": "#FFFFFF"}],
        "layers": [{
            "name": "Title", "_class": "text", "text": "Hello",
            "x": 20, "y": 40, "width": 100, "height": 30,
        }],
    }
    path, source = resolve_design_image(str(sketch), "", tree, tmp_path / "out")
    assert source == "synthetic"
    with Image.open(path) as image:
        assert image.size == (375, 812)

