"""Same-name component deduplication/numbering and page multi-instance mapping tests

Scenario: several sibling nodes in a design that share a structure but differ in
content (for example 3 movie cards) all receive the same component_file
(MovieCard.ets) from the LLM. The collection layer keeps every one of them by
auto-numbering same-name files that come from different nodes (MovieCard2.ets),
and _map_same_name_instances rewrites the repeated same-name calls on the page to
the numbered components and adds the matching imports.
"""

import sys
from pathlib import Path

import pytest

_PROJ_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJ_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJ_ROOT))

from Agent.generation.processor import (  # noqa: E402
    _collect_component_files,
    _map_same_name_instances,
)
from Agent.generation.models import CodeBlockNode  # noqa: E402


def _movie_node(name: str, content: str) -> CodeBlockNode:
    node = CodeBlockNode(name=name, code_block_type="block", file_path="")
    node.generated_code = f"struct {name} {{ {content} }}"
    node.component_files = {f"{name}.ets": f"export struct {name} {{ {content} }}"}
    return node


def test_collect_numbering_same_name():
    """Three same-name MovieCard nodes become MovieCard.ets / MovieCard2.ets / MovieCard3.ets"""
    out: dict[str, str] = {}
    for i, content in enumerate(["CARD1", "CARD2", "CARD3"]):
        _collect_component_files(_movie_node("MovieCard", content), out)
    assert set(out) == {"MovieCard.ets", "MovieCard2.ets", "MovieCard3.ets"}
    assert "CARD1" in out["MovieCard.ets"]
    assert "CARD2" in out["MovieCard2.ets"]
    assert "CARD3" in out["MovieCard3.ets"]


def test_collect_distinct_names_untouched():
    """Components with distinct names are unaffected by numbering"""
    out: dict[str, str] = {}
    _collect_component_files(_movie_node("MovieCard", "CARD"), out)
    _collect_component_files(_movie_node("TopNavBar", "NAV"), out)
    assert set(out) == {"MovieCard.ets", "TopNavBar.ets"}


def test_map_same_name_instances():
    """Three MovieCard() calls become MovieCard()/MovieCard2()/MovieCard3() plus imports"""
    page = (
        "import { MovieCard } from '../components/MovieCard'\n"
        "@Entry\n"
        "@Component\n"
        "struct Page {\n"
        "  build() {\n"
        "    Stack() {\n"
        "      MovieCard()\n"
        "      MovieCard()\n"
        "      MovieCard()\n"
        "    }\n"
        "  }\n"
        "}"
    )
    files = {
        "MovieCard.ets": "export struct MovieCard {}",
        "MovieCard2.ets": "export struct MovieCard2 {}",
        "MovieCard3.ets": "export struct MovieCard3 {}",
    }
    result = _map_same_name_instances(page, files)
    assert "MovieCard2()" in result
    assert "MovieCard3()" in result
    assert "import { MovieCard2 } from '../components/MovieCard2'" in result
    assert "import { MovieCard3 } from '../components/MovieCard3'" in result


def test_map_single_instance_untouched():
    """A single component instance is not remapped (avoids a wrong replacement)"""
    page = (
        "import { MovieCard } from '../components/MovieCard'\n"
        "@Component\n"
        "struct Page { build() { Stack() { MovieCard() } } }"
    )
    files = {"MovieCard.ets": "export struct MovieCard {}"}
    result = _map_same_name_instances(page, files)
    assert result.count("MovieCard(") == 1
    assert "MovieCard2" not in result