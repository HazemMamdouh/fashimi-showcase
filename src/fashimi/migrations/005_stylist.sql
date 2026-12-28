-- FIA, the stylist: chat, long-term memory, persona, recommendations and trends.
CREATE TABLE chat_sessions (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id    bigint NOT NULL REFERENCES users ON DELETE CASCADE,
    title      text NOT NULL DEFAULT 'New chat',
    mode       text NOT NULL DEFAULT 'default'
               CHECK (mode IN ('default', 'find_look', 'scan_size', 'surprise_me', 'shop_trends')),
    is_active  boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX one_active_session ON chat_sessions (user_id) WHERE is_active;
CREATE INDEX chat_sessions_user ON chat_sessions (user_id, updated_at DESC);

CREATE TABLE chat_messages (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    session_id uuid NOT NULL REFERENCES chat_sessions ON DELETE CASCADE,
    user_id    bigint NOT NULL REFERENCES users ON DELETE CASCADE,
    role       text NOT NULL CHECK (role IN ('user', 'assistant')),
    content    text NOT NULL,
    meta       jsonb NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX chat_messages_session ON chat_messages (session_id, id);
CREATE INDEX chat_messages_user    ON chat_messages (user_id, created_at);

-- source_hash fingerprints the inputs, so an unchanged closet never pays for a new persona.
CREATE TABLE persona_information (
    user_id     bigint PRIMARY KEY REFERENCES users ON DELETE CASCADE,
    persona     jsonb NOT NULL,
    source_hash char(64) NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE recommendations (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id      bigint NOT NULL REFERENCES users ON DELETE CASCADE,
    trigger_type text NOT NULL CHECK (trigger_type IN ('chat_trigger', 'manual_trigger')),
    request      jsonb NOT NULL,
    status       text NOT NULL DEFAULT 'In Progress'
                 CHECK (status IN ('In Progress', 'Completed', 'Failed')),
    item_ids     bigint[] NOT NULL DEFAULT '{}',
    rationale    text,
    error        text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER recommendations_updated_at BEFORE UPDATE ON recommendations
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX recommendations_user ON recommendations (user_id, id DESC);

CREATE TABLE fashion_trends (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    title      text NOT NULL,
    summary    text NOT NULL,
    tags       jsonb NOT NULL DEFAULT '[]',
    region     text NOT NULL,
    season     text NOT NULL,
    as_of_date timestamptz NOT NULL DEFAULT now(),
    UNIQUE (title, region, season)
);
