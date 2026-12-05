"""Central configuration: the 6 mandatory hyperparameters + infra settings."""
from __future__ import annotations

from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(ROOT / ".env"), extra="ignore")

    # --- 6 configurable hyperparameters -------------------------------------
    chunk_size: int = 500            # 1. semantic chunk size (tokens)
    chunk_overlap: int = 50          #    ... and overlap
    max_hops: int = 2                # 2. traversal radius (1-3), SRE may throttle to 1
    top_k_edges: int = 15            # 3. subgraph pruning top-K edges per seed
    rrf_k: int = 60                  # 4. hybrid RRF smoothing constant
    synthesis_temperature: float = 0.0   # 5. deterministic clinical synthesis
    extraction_temperature: float = 0.1  #    triple extraction
    cache_threshold: float = 0.94    # 6. semantic cache cosine threshold

    # --- LLM ----------------------------------------------------------------
    anthropic_api_key: str = ""
    llm_model: str = "claude-sonnet-5-5"
    fallback_llm_model: str = "claude-haiku-5-5"

    # --- Embeddings ----------------------------------------------------------
    embedding_backend: str = "hash"  # "hash" (offline) | "bge" (BAAI/bge-base-en-v1.5)
    embedding_model: str = "BAAI/bge-base-en-v1.5"
    embedding_dim: int = 384         # hash backend dim (bge = 768, auto-detected)

    # --- Infra (all optional; local fallbacks when empty) -------------------------
    redis_url: str = ""
    cosmos_endpoint: str = ""
    cosmos_key: str = ""
    cosmos_database: str = "healthcare-graph"
    blob_connection_string: str = ""
    blob_container: str = "clinical-docs"
    hospital_tenant_id: str = "hospital-001"

    data_dir: Path = ROOT / "data" / "sample"
    state_dir: Path = ROOT / "data" / "state"

    # --- SRE thresholds -------------------------------------------------------
    p95_threshold_ms: float = 2500.0
    cache_hit_p95_ms: float = 400.0
    max_retries: int = 1

    @property
    def llm_enabled(self) -> bool:
        return bool(self.anthropic_api_key)


settings = Settings()
