"""Index cosine distance on the existing vector column, leaving all records intact."""

from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.create_index(
            "ix_embeddings_cosine",
            "embeddings",
            ["vector"],
            postgresql_using="hnsw",
            postgresql_ops={"vector": "vector_cosine_ops"},
            postgresql_with={"m": 12, "ef_construction": 64},
        )


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.drop_index("ix_embeddings_cosine", table_name="embeddings")
