"""Versioned FNS knowledge base and expiring leases for the shared provider quota."""

from alembic import op

revision = "002"
down_revision = "001"


def upgrade() -> None:
    op.execute("""CREATE TABLE cloud_slots (
        slot smallint PRIMARY KEY,
        owner uuid,
        expires timestamptz NOT NULL DEFAULT '-infinity'
    )""")
    op.execute("INSERT INTO cloud_slots(slot) SELECT generate_series(1,18)")
    op.execute("""CREATE TABLE kb_status (
        id boolean PRIMARY KEY DEFAULT true CHECK (id),
        state text NOT NULL, detail text NOT NULL, revision text,
        updated_at timestamptz NOT NULL DEFAULT now()
    )""")
    op.execute(
        "INSERT INTO kb_status (state,detail) VALUES ('pending','Ожидаем подготовку базы знаний')"
    )
    op.execute("""CREATE TABLE kb_document (
        version text PRIMARY KEY, code text NOT NULL, metadata jsonb NOT NULL,
        snapshot jsonb, active boolean NOT NULL DEFAULT false,
        created_at timestamptz NOT NULL DEFAULT now()
    )""")
    op.execute("CREATE UNIQUE INDEX kb_active ON kb_document(code) WHERE active")
    op.execute("""CREATE TABLE kb_chunk (
        source_id text PRIMARY KEY, version text NOT NULL REFERENCES kb_document,
        section text NOT NULL, excerpt text NOT NULL, curated boolean NOT NULL,
        content_hash text NOT NULL,
        terms tsvector GENERATED ALWAYS AS (
            setweight(to_tsvector('russian',section),'A') ||
            setweight(to_tsvector('russian',excerpt),'B')
        ) STORED
    )""")
    op.execute("CREATE INDEX kb_document_chunks ON kb_chunk(version)")
    op.execute("CREATE INDEX kb_terms ON kb_chunk USING gin(terms)")
    op.execute("""CREATE TABLE kb_embedding (
        space text NOT NULL, content_hash text NOT NULL,
        embedding vector(1024) NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (space,content_hash)
    )""")


def downgrade() -> None:
    for name in ("kb_embedding", "kb_chunk", "kb_document", "kb_status", "cloud_slots"):
        op.drop_table(name)
