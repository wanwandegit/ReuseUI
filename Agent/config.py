"""Global configuration for the Agent (Pydantic Settings V2).

Every LLM call runs through the Claude Code CLI (Agent/claude_cli/client.py),
so no API key or base_url needs to be configured.

Usage:
    from Agent.config import settings
"""

import os
from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from dotenv import load_dotenv

load_dotenv()


class AgentSettings(BaseSettings):
    """Global Agent settings from env vars or a .env file, prefix AGENT_"""

    model_config = SettingsConfigDict(
        env_prefix="AGENT_",
        extra="allow",
        env_file=".env",
        env_file_encoding="utf-8",
    )

    # ── Workflow ──
    workflow_max_retries: int = Field(default=2, description="State 失败重试次数（上限2，含初始共3轮）")
    visual_match_threshold: float = Field(default=0.6, description="视觉匹配置信度阈值")


    # ── Parsing ──
    interface_min_width: int = Field(default=200, description="界面识别最小宽度")
    interface_min_height: int = Field(default=200, description="界面识别最小高度")

    # ── Instance tree (INSTANCE_TREE_IMPLEMENTATION.md) ──
    instance_tree_enabled: bool = Field(
        default=True,
        description="AGENT_INSTANCE_TREE_ENABLED：Perception 是否生成实例树（0 = 完全走节点级匹配）",
    )
    instance_tree_shadow: bool = Field(
        default=False,
        description="AGENT_INSTANCE_TREE_SHADOW：1 = 生成并落盘实例树，但 matching 仍走节点级旧路径（对照用）",
    )
    # ── Projection text retention (observation integrity, off by default) ──
    # When projection moves a primary member into its owner, the text of the
    # moved member's subtree disappears from the original parent chain, leaving
    # items such as new-item and popular-item with empty content_texts. With
    # this flag on, the moved member's subtree text is merged back into the
    # original parent node after the move (append only, never overwrite; it
    # changes neither layers, structure nor identity). This restores text that
    # was already observed and creates no new identity evidence. Nothing in the
    # matching layer moves: candidate selection, matching, the identity-evidence
    # gate, family rescue and the prompt all stay as they are.
    instance_text_preserve: bool = Field(
        default=False,
        description="AGENT_INSTANCE_TEXT_PRESERVE：1 = 实例投影移走成员后，把成员子树文本合并回原父节点（只补不覆盖；默认关）",
    )
    matching_unit_shadow: bool = Field(
        default=False,
        description="AGENT_MATCHING_UNIT_SHADOW：1 = 在投影前落盘 canonical MatchingUnit matcher 输入；不改变生产匹配结果",
    )
    matching_unit_enabled: bool = Field(
        default=True,
        description="AGENT_MATCHING_UNIT_ENABLED：1 = canonical MatchingUnit 同时作为正式组件匹配节点池和 generation 实例边界，并按 root_guid 回写原始 tagged_tree",
    )

    # ── General ──
    debug_mode: bool = Field(default=True, description="调试模式（保存中间图片等）")

    # ── matching: decision cascade (scoring, rank1 rescue, rank2-5 LLM) ──
    decision_v2_enabled: bool = Field(
        default=True,
        description="AGENT_DECISION_V2_ENABLED：1 = 启用分层决策链（默认开；rescue 阈值与间隔冻结）",
    )
    decision_v2_rescue_threshold: float = Field(
        default=1.5,
        description="AGENT_DECISION_V2_RESCUE_THRESHOLD：rank1 确定性 rescue 的最低分（定版 1.5）",
    )
    decision_v2_rescue_margin: float = Field(
        default=0.7,
        description="AGENT_DECISION_V2_RESCUE_MARGIN：rescue 的 top1-top2 最低分差（定版 0.7）",
    )
    # ── Pairwise rescue: LLM ambiguity resolution after a rescue miss ──
    decision_v2_pairwise_rescue: bool = Field(
        default=False,
        description="AGENT_DECISION_V2_PAIRWISE_RESCUE：1 = 启用 LLM pairwise/review/ownership 分流（实验分支，默认关，不进默认主链）",
    )
    decision_v2_pairwise_floor: float = Field(
        default=0.9,
        description="AGENT_DECISION_V2_PAIRWISE_FLOOR：进入 LLM PAIRWISE 的最低 top1 分（实验参数）",
    )
    decision_v2_pairwise_margin: float = Field(
        default=0.2,
        description="AGENT_DECISION_V2_PAIRWISE_MARGIN：top1-top2 低于该值且分≥floor → LLM PAIRWISE（实验）",
    )

    # ── Family rescue: LLM semantic-family rescue (on the decision path) ──
    # When the identity-evidence gate rejects a semantic-only or family-level
    # LLM choice as an abstention, family rescue opens one narrow LLM channel:
    # the choice is accepted only if seven independent checks all pass, and with
    # production mode on it is written to final_match / kg_component. The audit
    # fields are always kept.
    decision_family_rescue_enabled: bool = Field(
        default=True,
        description="AGENT_DECISION_FAMILY_RESCUE_ENABLED：1 = 对身份证据门弃权的 LLM 选择做 family rescue 承接检查",
    )
    decision_family_rescue_max_candidates: int = Field(
        default=6,
        description="AGENT_DECISION_FAMILY_RESCUE_MAX_CANDIDATES：family rescue 门，候选数 ≤ 该值才有资格（防宽候选淹没）",
    )
    decision_family_rescue_watchlist: tuple = Field(
        default=("VvConversationItem", "VvMineSettingItem", "VvPieImageCard", "VvMusicMiniPlayer"),
        description="AGENT_DECISION_FAMILY_RESCUE_WATCHLIST：family rescue 硬拦截黑名单（历史 generic FP 组件，LLM 选了也不放行）",
    )
    # Production mode: family rescue writes final_match / kg_component only when
    # it accepts a choice, and that feeds the official decision. The shadow audit
    # fields (family_rescue.reasons / denies / candidate_count) are always kept for
    # attribution. This is on in the default production configuration and can
    # still be turned off with the environment variable.
    decision_family_rescue_production: bool = Field(
        default=True,
        description="AGENT_DECISION_FAMILY_RESCUE_PRODUCTION：1 = family rescue 接受后写 final_match/kg_component（正式 decision path）",
    )

    # ── Local context (prompt/input layer, on by default) ──
    # Injects mechanically extracted local context (direct parent, siblings,
    # local role, selection mode) into the matching prompt so the LLM is more
    # likely to choose correctly. This is a prompt/input layer only, never a way
    # around the identity-evidence gate: the decision chain stays local context
    # to LLM to the identity-evidence gate to family rescue, and local context
    # writes no deterministic evidence. Extraction is pure tree-structure rules
    # with no second LLM.
    decision_local_context_enabled: bool = Field(
        default=True,
        description="AGENT_DECISION_LOCAL_CONTEXT_ENABLED：1 = 组件匹配 prompt 注入每节点机械提取的本地上下文（父/兄弟/局部角色/选择模式）",
    )

    # ── matching ──
    mllm_max_concurrent: int = Field(default=5, description="MLLM 并发请求上限")
    mllm_min_crop_size: int = Field(
        default=15,
        description="MLLM 裁切最小尺寸（px），宽或高低于此值的节点跳过裁切和标注",
    )

    # ── generation concurrency ──
    gen_max_concurrent: int = Field(default=5, description="代码生成 LLM 并发上限（Phase 3 同层节点并行度）")
    generation_mode: str = Field(
        default="node",
        description="AGENT_GENERATION_MODE：page=整页生成，node=节点分治，hybrid=整页优先且失败自动回退节点",
    )
    generation_page_max_units: int = Field(
        default=12,
        description="AGENT_GENERATION_PAGE_MAX_UNITS：整页生成允许的最大直接子区块数，超限时 hybrid 回退节点模式",
    )
    generation_page_use_image: bool = Field(
        default=True,
        description="AGENT_GENERATION_PAGE_USE_IMAGE：整页生成存在视觉参考图时使用多模态调用",
    )


settings = AgentSettings()
