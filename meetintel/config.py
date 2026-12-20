import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

load_dotenv(".meetintel.env", override=False)

DEFAULT_EMBEDDING = (
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2@e8f8c211226b894fcb81acc59f3b34ba3efd5f42"
)
DEFAULT_RERANKER = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1@1427fd652930e4ba29e8149678df786c240d8825"


@dataclass(frozen=True)
class Settings:
    database_url: str = field(
        default_factory=lambda: os.getenv("MEETINTEL_DATABASE_URL", "sqlite:///data/meetintel.db")
    )
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("MEETINTEL_DATA_DIR", "data")))
    jwt_secret: str = field(default_factory=lambda: os.getenv("MEETINTEL_JWT_SECRET", ""))
    metrics_token: str = field(default_factory=lambda: os.getenv("MEETINTEL_METRICS_TOKEN", ""))
    otel_endpoint: str = field(default_factory=lambda: os.getenv("MEETINTEL_OTEL_ENDPOINT", ""))
    input_cost_per_million: float = field(
        default_factory=lambda: float(os.getenv("MEETINTEL_INPUT_COST_PER_MILLION", "0"))
    )
    output_cost_per_million: float = field(
        default_factory=lambda: float(os.getenv("MEETINTEL_OUTPUT_COST_PER_MILLION", "0"))
    )
    redis_url: str = field(default_factory=lambda: os.getenv("MEETINTEL_REDIS_URL", ""))
    chroma_host: str = field(default_factory=lambda: os.getenv("MEETINTEL_CHROMA_HOST", ""))
    chroma_port: int = field(default_factory=lambda: int(os.getenv("MEETINTEL_CHROMA_PORT", "8000")))
    embedding_model: str = field(
        default_factory=lambda: os.getenv("MEETINTEL_EMBEDDING_MODEL", DEFAULT_EMBEDDING)
    )
    reranker_model: str = field(
        default_factory=lambda: os.getenv("MEETINTEL_RERANKER_MODEL", DEFAULT_RERANKER)
    )
    max_upload: int = 50 * 1024 * 1024
    max_pending: int = 20
    lease_seconds: int = 180
    max_attempts: int = 3
    token_minutes: int = 60
    cors_origins: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            x.strip()
            for x in os.getenv("MEETINTEL_CORS_ORIGINS", "http://localhost:8501").split(",")
            if x.strip()
        )
    )
    mistral_key: str = field(default_factory=lambda: os.getenv("MISTRAL_API_KEY", ""))
    extract_with_model: bool = field(
        default_factory=lambda: os.getenv("MEETINTEL_EXTRACT_WITH_MODEL", "") == "1"
    )

    def validate_api(self):
        if len(self.jwt_secret) < 32:
            raise RuntimeError(
                "Set MEETINTEL_JWT_SECRET to at least 32 random characters. Run python -m meetintel init-dev."
            )
        if "*" in self.cors_origins:
            raise RuntimeError("Wildcard CORS origins are not permitted.")
        if self.extract_with_model and not self.mistral_key:
            raise RuntimeError("Model extraction requires MISTRAL_API_KEY.")
        if self.metrics_token and len(self.metrics_token) < 32:
            raise RuntimeError("MEETINTEL_METRICS_TOKEN must contain at least 32 characters.")
        if min(self.input_cost_per_million, self.output_cost_per_million) < 0:
            raise RuntimeError("Model costs must be nonnegative.")
        if self.otel_endpoint:
            endpoint = urlsplit(self.otel_endpoint)
            if (
                endpoint.scheme not in ("http", "https")
                or not endpoint.hostname
                or endpoint.username
                or endpoint.password
                or endpoint.query
                or endpoint.fragment
            ):
                raise RuntimeError(
                    "MEETINTEL_OTEL_ENDPOINT must be an HTTP(S) URL without credentials or query."
                )


def init_dev():
    path = Path(".meetintel.env")
    if path.exists():
        raise SystemExit(".meetintel.env already exists; leaving it untouched.")
    with path.open("x") as f:
        f.write("MEETINTEL_JWT_SECRET=" + secrets.token_urlsafe(48) + "\n")
        f.write("MEETINTEL_METRICS_TOKEN=" + secrets.token_urlsafe(48) + "\n")
        f.write("POSTGRES_PASSWORD=" + secrets.token_urlsafe(32) + "\n")
    path.chmod(0o600)
    print("Created .meetintel.env with a random JWT secret.")
