"""Recall benchmark for the prescreen over a real custom library, with no LLM.

The data-driven prescreen is the first stage of the parsing pipeline: text from a
design subtree matches the component doc-spec text index, the target component
enters the top-K candidates, and those candidates go on to component matching.
This benchmark runs the whole registered vcl library (117 doc-specs), querying each
component with the opening text of its own doc-spec as stand-in design-subtree
text, and asserts that the target component lands in the prescreen top-10 (recall@1
is currently 1.0).

Requires the registered vcl doc-spec corpus to be present; the module skips when
the library is not registered.
"""

import sys
from pathlib import Path

import pytest

_PROJ_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJ_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJ_ROOT))

from Agent.matching.processor import (  # noqa: E402
    _load_lib_doc_texts,
    _prescreen_candidates,
)

_DOCS_ROOT = (
    _PROJ_ROOT / "RAG_System" / "data_pipeline" / "docs" / "custom" / "vcl"
)

pytestmark = pytest.mark.skipif(
    not _DOCS_ROOT.is_dir(),
    reason="vcl 库 doc-spec 未注册（docs/custom/vcl 不存在），跳过真实库基准",
)


@pytest.fixture(scope="module")
def vcl_index():
    docs = _load_lib_doc_texts(["vcl"])
    assert docs, "docs/custom/vcl 存在但索引为空——doc-spec 文件缺失或样板行剔除过度"
    return docs, [(n, "", "custom:vcl") for n in sorted(docs)]


def test_prescreen_recall_top10_real_lib(vcl_index):
    docs, comps = vcl_index
    hits_10 = 0
    hits_1 = 0
    total = 0
    misses = []
    for name, text in sorted(docs.items()):
        # Query with the first 150 characters of the component's doc-spec as
        # stand-in design-subtree text.
        ranked = _prescreen_candidates("", comps, docs, texts=text[:150])
        names = [c[0] for c in ranked]
        total += 1
        if name in names:
            hits_10 += 1
            if names[0] == name:
                hits_1 += 1
        else:
            misses.append(name)
    assert total >= 80, f"vcl 库 doc 数量异常: {total}"
    # The prescreen must put the target component in the top-10; a little noise at
    # rank 1 is tolerated.
    assert hits_10 / total >= 0.95, f"recall@10={hits_10}/{total}，misses={misses[:10]}"
    assert hits_1 / total >= 0.8, f"rank-1 rate={hits_1}/{total}"


def test_query_tokens_pure_generic_run_skipped(vcl_index):
    """A pure visual stopword run ("横向排列") leaves no residual n-gram token."""
    from Agent.matching.processor import _query_tokens
    tokens = _query_tokens("[导航栏](横向排列)", "")
    # The whole "横向排列" (horizontal arrangement) run is a stopword, so only the
    # n-grams of "导航栏" (navigation bar) itself become tokens.
    assert tokens
    assert all("横" not in t and "排" not in t for t in tokens)


def test_generic_label_no_forced_single_candidate(vcl_index):
    """A generic label never turns into a forced single-candidate choice.

    The prescreen may return one candidate (a navigation-bar label can match only
    VvCommunityBottomTabs), but the resolve stage must fall back to the full
    candidate set, so the LLM chooses from all candidates instead of being pinned
    to one possibly wrong one.
    """
    from Agent.matching.processor import _resolve_node_candidates
    docs, comps = vcl_index
    for label in ("[导航栏](横向排列)", "[容器](纯横向排列)"):
        node = {"name": "测试节点", "semantic_label": label,
                "y": 0, "height": 812, "layers": []}
        cands, query = _resolve_node_candidates(node, comps, docs, page_h=812)
        if label.startswith("[导航栏]"):
            # Domain-word translation makes the navigation-bar label recall a group
            # of navigation components, so the only invariant is that a single
            # candidate is never forced.
            assert len(cands) > 1, f"{label}: 导航类应有多候选子集"
        else:
            assert len(cands) == len(comps), f"{label}: 单候选强制子集未回退全量"
            assert query == ""
