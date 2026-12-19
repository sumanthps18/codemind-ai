import certifi
import pytest
from pydantic import ValidationError
from sqlalchemy.engine import make_url

from app.config import Settings, postgres_url


def test_neon_connectivity_contract():
    pooled = (
        "postgresql://api@ep-example-pooler.ap-southeast-1.aws.neon.tech/neondb?sslmode=require"
    )
    direct = pooled.replace("-pooler.", ".")
    config = Settings(_env_file=None, database_url=pooled, direct_database_url=direct)
    for connection in [config.database_url, config.direct_database_url]:
        url = make_url(connection)
        assert url.drivername == "postgresql+psycopg"
        assert url.query["sslmode"] == "verify-full"
        assert url.query["sslrootcert"] == certifi.where()
        assert url.query["channel_binding"] == "require"
    assert "neon.tech" not in repr(config)
    with pytest.raises(ValueError, match="direct"):
        postgres_url(pooled, direct=True)
    with pytest.raises(ValueError, match="TLS"):
        postgres_url(pooled.replace("require", "disable"))
    with pytest.raises(ValidationError, match="same database"):
        Settings(
            _env_file=None,
            database_url=pooled,
            direct_database_url=direct.replace("neondb", "other"),
        )


def test_onnx_requires_correct_dimension():
    with pytest.raises(ValidationError, match="384"):
        Settings(_env_file=None, embedding_provider="onnx", embedding_dim=768)
