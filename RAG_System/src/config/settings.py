"""Configuration management using Pydantic Settings"""

import os
from typing import List, Optional
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field
from dotenv import load_dotenv

from src.utils.sdk_discovery import DevEcoInfo, discover_from_deveco_home

# Load environment variables from .env (searches upward from cwd)
load_dotenv()


class Settings(BaseSettings):
    """Application settings"""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Basic settings
    debug: bool = Field(default=False, validation_alias="DEBUG")
    test_mode: bool = Field(default=False, validation_alias="TEST_MODE")
    log_level: str = Field(default="INFO", validation_alias="LOG_LEVEL")

    # Neo4j configuration
    neo4j_uri: str = Field(validation_alias="NEO4J_URI")
    neo4j_username: str = Field(validation_alias="NEO4J_USERNAME")
    neo4j_password: str = Field(validation_alias="NEO4J_PASSWORD")

    # Retrieval configuration
    top_k: int = Field(default=5, validation_alias="TOP_K")
    vector_db_path: str = Field(validation_alias="VECTOR_DB_PATH")
    # Graph expansion switch: 1 enables single-hop expansion (the default),
    # 0 disables it. The value is a flag, not a maximum hop count, because the
    # retriever only performs single-hop expansion (described as single-hop
    # expansion in the paper).
    max_hops: int = Field(default=1, validation_alias="MAX_HOPS")
    # Target SDK API version: interfaces whose since is greater than this value
    # are down-weighted and flagged during retrieval.
    target_api_version: int = Field(default=23, validation_alias="TARGET_API_VERSION")

    # Database configuration
    db_max_connections: int = Field(default=10, validation_alias="DB_MAX_CONNECTIONS")
    db_timeout: int = Field(default=30, validation_alias="DB_TIMEOUT")

    # Cache configuration
    cache_size: int = Field(default=1000, validation_alias="CACHE_SIZE")
    cache_ttl: int = Field(default=3600, validation_alias="CACHE_TTL")

    # Development tools
    black_config: Optional[str] = Field(default=None, validation_alias="BLACK_CONFIG")
    isort_config: Optional[str] = Field(default=None, validation_alias="ISORT_CONFIG")

    # API keys for other services
    huggingface_api_key: Optional[str] = Field(default=None, validation_alias="HUGGINGFACE_API_KEY")
    cohere_api_key: Optional[str] = Field(default=None, validation_alias="COHERE_API_KEY")

    # API server
    api_host: str = Field(default="0.0.0.0", validation_alias="API_HOST")
    api_port: int = Field(default=8088, validation_alias="API_PORT")
    api_timeout: int = Field(default=60, validation_alias="API_TIMEOUT")
    request_max_length: int = Field(default=2000, validation_alias="REQUEST_MAX_LENGTH")

    # DevEco Studio / SDK (optional overrides; auto-detected if blank)
    deveco_home: Optional[str] = Field(default=None, validation_alias="DEVECO_HOME")
    ohos_sdk_home: Optional[str] = Field(default=None, validation_alias="OHOS_SDK_HOME")

    # Paths
    project_root: str = Field(default_factory=lambda: os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

    @property
    def vector_db_abs(self) -> str:
        """Resolve vector_db_path to an absolute path rooted at RAG_System/.

        VECTOR_DB_PATH in .env (for example data/vector_db) is relative and
        therefore depends on the working directory; a wrong working directory
        makes it resolve to a different, empty vector database and vector
        retrieval then never produces a hit. This property anchors the path to
        the RAG_System/ root derived from the location of settings.py, so it is
        independent of the working directory and of the project_root field
        (whose dirname depth points at RAG_System/src rather than RAG_System/).
        """
        p = self.vector_db_path
        if os.path.isabs(p):
            return p
        # settings.py lives in RAG_System/src/config/settings.py; go up three
        # levels to RAG_System/.
        rag_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        return os.path.normpath(os.path.join(rag_root, p))

    @property
    def embed_model_name(self) -> str:
        """Embedding model name; single entry point (.env EMBED_MODEL, default
        BAAI/bge-large-zh)."""
        return os.getenv("EMBED_MODEL", "BAAI/bge-large-zh")

    @property
    def rag_root(self) -> str:
        """RAG_System/ root directory (three levels up from settings.py)."""
        return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

    @property
    def custom_libs(self) -> list:
        """Registry of custom component libraries
        (RAG_System/data_pipeline/custom_libs.json); returns an empty list when
        the file is absent."""
        path = os.path.join(self.rag_root, "data_pipeline", "custom_libs.json")
        try:
            import json
            with open(path, encoding="utf-8") as f:
                return json.load(f).get("libraries", [])
        except Exception:
            return []

    @property
    def custom_component_namespaces(self) -> dict:
        """Map of {component name: namespace} (first matching library wins),
        used by query understanding to tag preferred_namespaces."""
        mapping: dict = {}
        for lib in self.custom_libs:
            ns = lib.get("namespace") or ("custom:" + str(lib.get("name", "")))
            for comp in lib.get("components", []) or []:
                name = str(comp).strip()
                if name:
                    mapping.setdefault(name, ns)
        return mapping

    def get_logging_level(self) -> int:
        """Convert log level string to numeric value"""
        levels = {
            "DEBUG": 10,
            "INFO": 20,
            "WARNING": 30,
            "ERROR": 40,
            "CRITICAL": 50
        }
        return levels.get(self.log_level.upper(), 20)

    @property
    def neo4j_config(self) -> dict:
        """Neo4j connection configuration (kept for compatibility)."""
        return {
            "uri": self.neo4j_uri,
            "username": self.neo4j_username,
            "password": self.neo4j_password,
            "max_connection_pool_size": self.db_max_connections,
            "connection_timeout": self.db_timeout,
        }

    @property
    def is_development(self) -> bool:
        return self.debug and not self.test_mode

    @property
    def is_production(self) -> bool:
        return not self.debug and not self.test_mode

    def get_deveco_info(self) -> Optional[DevEcoInfo]:
        """Return DevEco info derived from DEVECO_HOME.

        Requires DEVECO_HOME to be set in .env. If OHOS_SDK_HOME is also
        set, it overrides the derived SDK path.
        """
        if not self.deveco_home:
            return None

        try:
            info = discover_from_deveco_home(self.deveco_home)
        except ValueError as e:
            import logging
            logging.getLogger(__name__).error("DevEco discovery failed: %s", e)
            return None

        if self.ohos_sdk_home:
            from pathlib import Path
            info.oh_sdk_path = Path(self.ohos_sdk_home)
        return info

    def validate_settings(self) -> List[str]:
        """Validate settings and return list of errors"""
        errors = []

        if not self.neo4j_uri:
            errors.append("Neo4j URI is required")

        if not self.neo4j_username:
            errors.append("Neo4j username is required")

        if not self.neo4j_password:
            errors.append("Neo4j password is required")

        if self.top_k <= 0:
            errors.append("TOP_K must be positive")

        if self.max_hops < 0:
            errors.append("MAX_HOPS must be non-negative")

        return errors


# Global settings instance
settings = Settings()


def get_settings() -> Settings:
    """Get settings instance"""
    return settings