"""Transactional inbox, operator registry, versioned decisions and public event ids."""

from alembic import op

revision = "001"
down_revision = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("""CREATE TABLE sessions (
        id text PRIMARY KEY, name text, expires timestamptz NOT NULL,
        window_start timestamptz NOT NULL DEFAULT now(), requests int NOT NULL DEFAULT 0
    )""")
    op.execute("""CREATE TABLE commands (
        session_id text NOT NULL REFERENCES sessions, key uuid NOT NULL,
        signature text NOT NULL, result jsonb NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (session_id,key)
    )""")
    op.execute("""CREATE TABLE conversations (
        id bigserial PRIMARY KEY, owner text NOT NULL REFERENCES sessions,
        title text NOT NULL DEFAULT 'Новый диалог', updated_at timestamptz NOT NULL DEFAULT now(),
        unread boolean NOT NULL DEFAULT false, last_message bigint,
        status text NOT NULL DEFAULT 'chat' CHECK(status IN ('chat','question','waiting','active','closed')),
        stage text CHECK(stage IN ('analyzing','searching','verifying','failed')),
        generation int NOT NULL DEFAULT 0, appeal_id bigint
    )""")
    op.execute("CREATE INDEX history ON conversations(owner, updated_at DESC,id DESC)")
    op.execute("""CREATE TABLE appeals (
        id bigserial PRIMARY KEY, conversation_id bigint NOT NULL REFERENCES conversations,
        summary text NOT NULL, status text NOT NULL CHECK(status IN ('RECEIVED','PROCESSING',
        'AWAITING_CLARIFICATION','RESOLVED_BY_AGENT','WAITING_FOR_OPERATOR','IN_PROGRESS',
        'RESOLVED_BY_OPERATOR','CANCELLED')),
        priority text NOT NULL DEFAULT 'NORMAL' CHECK(priority IN ('NORMAL','HIGH','URGENT')),
        priority_reason text NOT NULL DEFAULT 'Идёт обработка',
        requires_human boolean NOT NULL DEFAULT false,
        created_at timestamptz NOT NULL DEFAULT now(), queued_at timestamptz,
        assigned text REFERENCES sessions
    )""")
    op.execute("ALTER TABLE conversations ADD FOREIGN KEY (appeal_id) REFERENCES appeals")
    op.execute("""CREATE INDEX waiting ON appeals (
        (CASE priority WHEN 'URGENT' THEN 0 WHEN 'HIGH' THEN 1 ELSE 2 END), queued_at,id
    ) WHERE status='WAITING_FOR_OPERATOR'""")
    op.execute("CREATE INDEX registry ON appeals(created_at DESC,id DESC)")
    op.execute("CREATE INDEX assigned_appeals ON appeals(assigned,status)")
    op.execute("""CREATE TABLE messages (
        id bigserial PRIMARY KEY, conversation_id bigint NOT NULL REFERENCES conversations,
        appeal_id bigint REFERENCES appeals, role text NOT NULL
          CHECK(role IN ('citizen','operator','agent','system')),
        author text, text text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
        sources jsonb NOT NULL DEFAULT '[]', choices jsonb NOT NULL DEFAULT '[]',
        helpful boolean, feedback_reason text
    )""")
    op.execute("CREATE INDEX thread ON messages(conversation_id,id DESC)")
    op.execute("""CREATE TABLE tasks (
        appeal_id bigint REFERENCES appeals, task_id int, analysis jsonb NOT NULL,
        corrections jsonb NOT NULL DEFAULT '{}', PRIMARY KEY (appeal_id,task_id)
    )""")
    op.execute("CREATE INDEX tasks_category ON tasks (((analysis || corrections)->>'category'))")
    op.execute("CREATE INDEX tasks_recipient ON tasks (((analysis || corrections)->>'recipient'))")
    op.execute("""CREATE TABLE revisions (
        id bigserial PRIMARY KEY, appeal_id bigint NOT NULL REFERENCES appeals, task_id int NOT NULL,
        message_id bigint REFERENCES messages, agent_result jsonb, operator_id text REFERENCES sessions,
        changes jsonb, created_at timestamptz NOT NULL DEFAULT now(),
        CHECK((agent_result IS NOT NULL) <> (changes IS NOT NULL))
    )""")
    op.execute("CREATE INDEX revisions_by_appeal ON revisions(appeal_id,task_id,id)")
    op.execute("""CREATE TABLE jobs (
        id bigserial PRIMARY KEY, conversation_id bigint NOT NULL REFERENCES conversations,
        generation int NOT NULL, message_id bigint NOT NULL REFERENCES messages,
        lease_until timestamptz, attempt int NOT NULL DEFAULT 0, trace_id text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT clock_timestamp(), UNIQUE(conversation_id,generation)
    )""")
    op.execute("CREATE INDEX available_jobs ON jobs(lease_until,id)")
    op.execute("""CREATE TABLE events (
        id bigserial PRIMARY KEY, conversation_id bigint NOT NULL REFERENCES conversations,
        appeal_id bigint REFERENCES appeals, kind text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now()
    )""")


def downgrade() -> None:
    op.execute("ALTER TABLE conversations DROP CONSTRAINT conversations_appeal_id_fkey")
    for table in (
        "events",
        "jobs",
        "revisions",
        "tasks",
        "messages",
        "appeals",
        "conversations",
        "commands",
        "sessions",
    ):
        op.execute(f"DROP TABLE {table}")
