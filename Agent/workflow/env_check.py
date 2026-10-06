"""Generation-stage environment dependency check and auto-start.

The generation stage needs Neo4j (knowledge graph retrieval) and kg_server
(the resident retrieval service). This module probes them before generation and
tries to start them automatically when they are down, so a cold start does not
fail.

Start order: Neo4j, then kg_server (kg_server connects to Neo4j internally, so
Neo4j must be ready first).

Start strategy:
  1. Neo4j: prefer a local install under NEO4J_HOME (bin/neo4j console),
     otherwise fall back to docker compose up neo4j -d (needs a
     docker-compose.yml at the project root)
  2. kg_server: handled by engine._ensure_kg_server (spawns a subprocess and
     polls its health)

Set AGENT_SKIP_ENV_CHECK=1 to skip the whole check (when the services are
managed by hand).
"""

from __future__ import annotations

import logging
import os
import socket
import subprocess as sp
import sys
import time
from pathlib import Path

log = logging.getLogger(__name__)

NEO4J_STARTUP_TIMEOUT = 90  # seconds; the first docker image pull can be slow


def _parse_bolt(uri: str) -> tuple[str, int]:
    """Split bolt://host:port into (host, port); also accepts bolt+s://."""
    addr = uri.replace("bolt+s://", "").replace("bolt://", "")
    if ":" in addr:
        host, port = addr.rsplit(":", 1)
        try:
            return host, int(port)
        except ValueError:
            pass
    return addr, 7687


def is_port_open(host: str, port: int, timeout: float = 2.0) -> bool:
    """Whether a TCP port accepts a connection (used to probe service liveness)."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def is_neo4j_reachable(uri: str | None = None) -> bool:
    """Whether the Neo4j bolt port is reachable."""
    uri = uri or os.getenv("NEO4J_URI", "bolt://127.0.0.1:7687")
    host, port = _parse_bolt(uri)
    return is_port_open(host, port)


def _start_via_neo4j_home() -> bool:
    """Start Neo4j from a local NEO4J_HOME install. Returns whether a start was launched."""
    neo4j_home = os.getenv("NEO4J_HOME", "")
    if not neo4j_home or not Path(neo4j_home).is_dir():
        return False
    bin_name = "neo4j.bat" if sys.platform == "win32" else "neo4j"
    bin_path = Path(neo4j_home) / "bin" / bin_name
    if not bin_path.is_file():
        log.warning("NEO4J_HOME=%s 已配置但 %s 不存在", neo4j_home, bin_path)
        return False
    log.info("通过 NEO4J_HOME 启动 Neo4j: %s console", bin_path)
    try:
        kwargs: dict = dict(stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        if sys.platform == "win32":
            kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
            kwargs["close_fds"] = True
        else:
            kwargs["start_new_session"] = True
            kwargs["close_fds"] = True
        sp.Popen([str(bin_path), "console"], **kwargs)
        return True
    except OSError as e:
        log.warning("Neo4j（NEO4J_HOME）启动失败: %s", e)
        return False


def _start_via_docker() -> bool:
    """Start the Neo4j container through the docker-compose.yml at the project root."""
    project_root = Path(__file__).resolve().parents[2]
    compose_file = project_root / "docker-compose.yml"
    if not compose_file.is_file():
        return False
    log.info("回退 docker compose 启动 Neo4j（%s）", compose_file.name)
    try:
        r = sp.run(
            ["docker", "compose", "up", "neo4j", "-d"],
            cwd=str(project_root),
            capture_output=True, text=True, timeout=120,
        )
        if r.returncode != 0:
            log.warning("docker compose 失败（rc=%d）: %s", r.returncode,
                        (r.stderr or r.stdout).strip()[:200])
            return False
        return True
    except FileNotFoundError:
        log.warning("未找到 docker 命令，请安装 Docker 或配置 NEO4J_HOME")
        return False
    except (sp.SubprocessError, TimeoutError) as e:
        log.warning("docker compose 启动异常: %s", e)
        return False


def _start_neo4j() -> bool:
    """Start Neo4j via NEO4J_HOME or docker compose. Returns whether a start was launched."""
    if _start_via_neo4j_home():
        return True
    if _start_via_docker():
        return True
    log.error("无法启动 Neo4j：未配置有效的 NEO4J_HOME，且 docker compose 不可用。"
              "请手动启动 Neo4j，或设置 NEO4J_HOME / 安装 Docker。")
    return False


def ensure_neo4j(timeout: int = NEO4J_STARTUP_TIMEOUT) -> bool:
    """Ensure Neo4j is reachable, starting and waiting if not. Returns the final state."""
    if is_neo4j_reachable():
        log.debug("Neo4j 可达")
        return True
    log.info("Neo4j 不可达，尝试自动启动...")
    if not _start_neo4j():
        return False
    deadline = time.monotonic() + timeout
    last_log = 0.0
    while time.monotonic() < deadline:
        if is_neo4j_reachable():
            log.info("Neo4j 就绪")
            return True
        elapsed = int(time.monotonic() - (deadline - timeout))
        if elapsed - last_log >= 15:
            log.info("等待 Neo4j 就绪...（%ds）", elapsed)
            last_log = elapsed
        time.sleep(2)
    log.warning("Neo4j 启动超时（%ds）", timeout)
    return False


def ensure_environment() -> None:
    """Unified environment check before generation: Neo4j, then kg_server.

    Only Neo4j is ensured here; kg_server is still started by
    UIWorkflow._ensure_kg_server, so the caller must invoke this function
    before _ensure_kg_server. Skipped when AGENT_SKIP_ENV_CHECK=1 (for
    self-managed services).
    """
    if os.getenv("AGENT_SKIP_ENV_CHECK", "").lower() in ("1", "true", "yes"):
        log.info("AGENT_SKIP_ENV_CHECK=1，跳过环境检查")
        return
    if not ensure_neo4j():
        log.warning("Neo4j 未就绪，generation 阶段 KG 检索将失败/降级")
