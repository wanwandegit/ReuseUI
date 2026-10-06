from __future__ import annotations

import asyncio
import pytest
from PIL import Image
import Agent.generation.processor as processor_module

from Agent.generation.layout_inference import infer_layout
from Agent.generation.models import CodeBlockNode
from Agent.generation.page_ir import build_page_ir, build_whole_page_prompt
from Agent.generation.processor import (
    GenerationProcessor,
    _rewrite_library_imports,
    _validate_whole_page_output,
)


def _node(name: str, bbox: tuple[float, float, float, float], **kwargs) -> CodeBlockNode:
    x, y, w, h = bbox
    visual = {"name": name, "_class": "group", "x": x, "y": y, "width": w, "height": h}
    visual.update(kwargs.pop("visual", {}))
    return CodeBlockNode(
        name=name,
        code_block_type=kwargs.pop("code_block_type", "block"),
        file_path=kwargs.pop("file_path", ""),
        visual_props=visual,
        **kwargs,
    )


def _page5_tree() -> CodeBlockNode:
    page = _node("Home", (0, 0, 375, 812), code_block_type="page",
                 file_path="entry/src/main/ets/pages/Home.ets")
    hots = _node("Hots Now", (13, 57, 497, 224), visual={"sub_nodes": [
        {"name": "card1", "_class": "group", "x": 13, "y": 101, "width": 162, "height": 154,
         "fills": [{"image_ref": "summer_card.png"}]},
        {"name": "card2", "_class": "group", "x": 176, "y": 101, "width": 178, "height": 156},
        {"name": "card3", "_class": "group", "x": 360, "y": 103, "width": 150, "height": 150},
    ]})
    grid = _node("Video Grid", (12, 292, 362, 268), visual={"sub_nodes": [
        {"name": f"card{i}", "_class": "group", "x": x, "y": y, "width": 180, "height": 132}
        for i, (x, y) in enumerate(((12, 292), (194, 292), (12, 429), (194, 429)))
    ]})
    player = _node("Player", (0, 682, 375, 50))
    tabs = _node("Bottom Tabs", (0, 742, 375, 70), semantic_label="[底部导航栏]")
    status = _node("Status Bar", (0, 7, 375, 20), semantic_label="[状态栏]")
    page.children = [hots, grid, player, tabs, status]
    infer_layout(page)
    return page


def test_rewrite_library_imports_accepts_dot_and_slash_variants(monkeypatch):
    monkeypatch.setattr(
        processor_module,
        "_load_custom_lib_config",
        lambda: {"custom:vcl": {
            "import_prefix": "@ohos.vcl.",
            "dir_name": "vcl",
        }},
    )
    for module in (
        "@ohos.vcl.SixthVisualVariants",
        "@ohos/vcl/SixthVisualVariants",
        "@ohos.vcl/SixthVisualVariants",
    ):
        code = f"import {{ VvCard }} from '{module}'"
        assert _rewrite_library_imports(code) == (
            "import { VvCard } from '../vcl/SixthVisualVariants'"
        )


def test_page_ir_preserves_geometry_and_infers_responsive_patterns():
    ir = build_page_ir(_page5_tree())
    units = {u["name"]: u for u in ir["units"]}
    assert units["Hots Now"]["responsive"]["source_bbox_vp"] == [13.0, 57.0, 497.0, 224.0]
    assert units["Hots Now"]["responsive"]["overflow_x"] == "scroll"
    assert units["Hots Now"]["collection"]["pattern"] == "horizontal_list"
    assert units["Hots Now"]["image_assets"] == [{
        "node_name": "card1",
        "image_ref": "summer_card.png",
        "resource_name": "summer_card",
        "arkui_resource": "$r('app.media.summer_card')",
        "source_bbox_vp": [13.0, 101.0, 162.0, 154.0],
        "required": True,
    }]
    assert units["Hots Now"]["visual"]["sub_nodes"][0]["fills"] == [
        {"image_ref": "summer_card.png"}
    ]
    assert units["Video Grid"]["collection"] == {
        "pattern": "grid", "phone_columns": 2, "tablet_columns": 4,
    }
    assert units["Bottom Tabs"]["fixed_layer"] == "bottom"
    assert units["Status Bar"]["fixed_layer"] == "top"
    assert ir["page_layout"]["reference_composition"] == "stack"


def test_list_semantics_no_longer_force_reference_page_scroll():
    page = _node("Page", (0, 0, 375, 812), code_block_type="page",
                 file_path="entry/src/main/ets/pages/Page.ets")
    page.children = [
        _node("List", (12, 100, 351, 300), semantic_label="[列表]"),
        _node("Footer", (12, 420, 351, 60)),
    ]
    infer_layout(page)
    assert page.layout.get("scroll") is not True
    assert page.layout.get("responsive_scroll") == "auto"


def test_single_list_unit_still_gets_responsive_scroll_hint():
    page = _node("Page", (0, 0, 375, 812), code_block_type="page",
                 file_path="entry/src/main/ets/pages/Page.ets")
    page.children = [_node("List", (12, 100, 351, 300), semantic_label="[列表]")]
    infer_layout(page)
    assert page.layout == {"type": "stack", "responsive_scroll": "auto"}


def test_whole_page_prompt_supports_page_ir_without_image():
    page = _page5_tree()
    prompt = build_whole_page_prompt(page, build_page_ir(page), has_image=False)
    assert "没有独立截图" in prompt
    assert "source_bbox_vp" in prompt
    assert "overflow_x=scroll" in prompt
    assert "HotsNow" in prompt


def test_whole_page_output_validation_accepts_complete_multi_file_response():
    page = _node("Home", (0, 0, 375, 812), code_block_type="page",
                 file_path="entry/src/main/ets/pages/Home.ets")
    page.children = [_node("Hero Card", (12, 80, 351, 180))]
    main = """import { HeroCard } from '../components/HeroCard'
@Entry
@Component
struct Home {
  build() { Stack() { HeroCard() } }
}
"""
    files = {"HeroCard.ets": """@Component
export struct HeroCard {
  build() { Text('Hero') }
}
"""}
    _validate_whole_page_output(page, main, files)


def test_whole_page_output_validation_rejects_missing_unit():
    page = _node("Home", (0, 0, 375, 812), code_block_type="page",
                 file_path="entry/src/main/ets/pages/Home.ets")
    page.children = [_node("Hero Card", (12, 80, 351, 180))]
    with pytest.raises(ValueError, match="缺少直接子区块"):
        _validate_whole_page_output(
            page,
            "@Entry\n@Component\nstruct Home { build() { Stack() {} } }" * 3,
            {},
        )


def test_whole_page_output_allows_direct_import_for_resolved_library_component():
    page = _node("Home", (0, 0, 375, 812), code_block_type="page",
                 file_path="entry/src/main/ets/pages/Home.ets")
    page.children = [_node(
        "VvVideoGrid", (12, 80, 351, 180),
        kg_component="VvVideoGrid", kg_lib="custom:vcl",
    )]
    main = """import { VvVideoGrid } from 'custom_vcl'
@Entry
@Component
struct Home {
  build() {
    Stack() {
      VvVideoGrid()
    }
  }
}
"""
    _validate_whole_page_output(page, main, {})


def test_whole_page_output_rejects_image_placeholder_instead_of_resource():
    page = _node("Home", (0, 0, 375, 812), code_block_type="page",
                 file_path="entry/src/main/ets/pages/Home.ets")
    child = _node("Hero Card", (12, 80, 351, 180), visual={
        "fills": [{"image_ref": "hero_photo.png"}],
    })
    page.children = [child]
    main = """import { HeroCard } from '../components/HeroCard'
@Entry
@Component
struct Home { build() { Stack() { HeroCard() } } }
"""
    placeholder = {"HeroCard.ets": """@Component
export struct HeroCard {
  build() { Column().backgroundColor('#CCCCCC') }
}
"""}
    with pytest.raises(ValueError, match="图片资源未覆盖"):
        _validate_whole_page_output(page, main, placeholder)


def test_whole_page_output_accepts_exact_design_image_resource():
    page = _node("Home", (0, 0, 375, 812), code_block_type="page",
                 file_path="entry/src/main/ets/pages/Home.ets")
    child = _node("Hero Card", (12, 80, 351, 180), visual={
        "fills": [{"image_ref": "hero_photo.png"}],
    })
    page.children = [child]
    main = """import { HeroCard } from '../components/HeroCard'
@Entry
@Component
struct Home { build() { Stack() { HeroCard() } } }
"""
    files = {"HeroCard.ets": """@Component
export struct HeroCard {
  build() { Image($r('app.media.hero_photo')).objectFit(ImageFit.Cover) }
}
"""}
    _validate_whole_page_output(page, main, files)


def test_generation_processor_whole_page_text_path():
    class Config:
        gen_max_concurrent = 1
        generation_page_use_image = False

    class Generator:
        async def generate(self, system, prompt, node_name=""):
            return """```arkts
import { HeroCard } from '../components/HeroCard'
@Entry
@Component
struct Home { build() { Stack() { HeroCard() } } }
```
```component_file:HeroCard.ets
@Component
export struct HeroCard { build() { Text('Hero') } }
```
"""

    page = _node("Home", (0, 0, 375, 812), code_block_type="page",
                 file_path="entry/src/main/ets/pages/Home.ets")
    page.children = [_node("Hero Card", (12, 80, 351, 180))]
    processor = GenerationProcessor(Config())
    asyncio.run(processor._generate_whole_page(page, build_page_ir(page), Generator()))
    assert "@Entry" in page.generated_code
    assert set(page.component_files) == {"HeroCard.ets"}


def test_generation_processor_normalizes_multimodal_image_to_png(tmp_path, monkeypatch):
    class Config:
        gen_max_concurrent = 1
        generation_page_use_image = True

    response = """```arkts
import { HeroCard } from '../components/HeroCard'
@Entry
@Component
struct Home { build() { Stack() { HeroCard() } } }
```
```component_file:HeroCard.ets
@Component
export struct HeroCard { build() { Text('Hero') } }
```
"""

    class PageGenerator:
        def generate_with_image(self, prompt, image_bytes):
            assert image_bytes.startswith(b"\x89PNG\r\n\x1a\n")
            return response

    monkeypatch.setattr(
        "Agent.generation.processor.build_page_generation_generator",
        lambda: PageGenerator(),
    )
    jpg = tmp_path / "screen.jpg"
    Image.new("RGB", (32, 64), "#336699").save(jpg, format="JPEG")
    page = _node("Home", (0, 0, 375, 812), code_block_type="page",
                 file_path="entry/src/main/ets/pages/Home.ets")
    page.children = [_node("Hero Card", (12, 80, 351, 180))]
    processor = GenerationProcessor(Config())
    asyncio.run(processor._generate_whole_page(
        page, build_page_ir(page), object(), design_image_path=str(jpg),
    ))
    assert "@Entry" in page.generated_code


def test_write_files_copies_images_from_explicit_tagged_media_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(processor_module, "_get_template_dir", lambda: None)
    monkeypatch.setattr(processor_module, "_patch_project_config", lambda _root: None)
    monkeypatch.setattr(processor_module, "_copy_library_sources", lambda _root: None)
    monkeypatch.setattr(processor_module, "_patch_entry_ability", lambda _root, _page: None)

    media_source = tmp_path / "previous_run" / "perception_json" / "resources" / "base" / "media"
    media_source.mkdir(parents=True)
    (media_source / "hero_photo.png").write_bytes(b"design-image")

    page = _node("Home", (0, 0, 375, 812), code_block_type="page",
                 file_path="entry/src/main/ets/pages/Home.ets")
    child = _node("Hero Card", (12, 80, 351, 180), visual={
        "fills": [{"image_ref": "hero_photo.png"}],
    })
    page.children = [child]
    page.generated_code = "@Entry\n@Component\nstruct Home { build() { Stack() {} } }"

    processor = GenerationProcessor(type("Config", (), {"gen_max_concurrent": 1})())
    output = tmp_path / "new_run"
    processor._write_files(page, output, media_source_dirs=[str(media_source)])
    copied = output / "ArkUI_Project" / "entry" / "src" / "main" / "resources" / "base" / "media" / "hero_photo.png"
    assert copied.read_bytes() == b"design-image"
