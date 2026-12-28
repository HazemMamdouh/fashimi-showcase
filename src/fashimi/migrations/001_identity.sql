-- Accounts, one-time tokens and login throttling.
CREATE EXTENSION IF NOT EXISTS citext;

CREATE FUNCTION set_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END $$;

CREATE TABLE users (
    id                       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email                    citext NOT NULL UNIQUE,
    username                 citext NOT NULL UNIQUE CHECK (username ~ '^[A-Za-z0-9_]{3,30}$'),
    password_hash            text   NOT NULL,
    is_verified              boolean NOT NULL DEFAULT false,
    -- Bumped on password change, so every token issued earlier stops working.
    token_version            integer NOT NULL DEFAULT 0,
    last_username_changed_at timestamptz,
    deletion_requested_at    timestamptz,
    deletion_effective_at    timestamptz,
    deletion_reasons         text[],
    deletion_reason_text     text,
    deletion_satisfaction    smallint CHECK (deletion_satisfaction BETWEEN 1 AND 5),
    deletion_cooldown_until  timestamptz,
    created_at               timestamptz NOT NULL DEFAULT now(),
    updated_at               timestamptz NOT NULL DEFAULT now(),
    CHECK ((deletion_requested_at IS NULL) = (deletion_effective_at IS NULL))
);
CREATE TRIGGER users_updated_at BEFORE UPDATE ON users
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX users_pending_deletion ON users (deletion_effective_at)
    WHERE deletion_effective_at IS NOT NULL;
CREATE INDEX users_created_at ON users (created_at);

-- The database stamps username changes, so no code path can skip the cooldown.
CREATE FUNCTION stamp_username_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.last_username_changed_at = now();
    RETURN NEW;
END $$;
CREATE TRIGGER users_username_change BEFORE UPDATE OF username ON users
    FOR EACH ROW WHEN (OLD.username IS DISTINCT FROM NEW.username)
    EXECUTE FUNCTION stamp_username_change();

CREATE FUNCTION can_change_username(p_user_id bigint)
RETURNS TABLE (allowed boolean, seconds_remaining bigint) LANGUAGE sql STABLE AS $$
    SELECT wait <= 0, GREATEST(ceil(wait), 0)::bigint
    FROM (
        SELECT COALESCE(EXTRACT(EPOCH FROM last_username_changed_at + interval '14 days' - now()), 0) AS wait
        FROM users WHERE id = p_user_id
    ) t;
$$;

-- One table for every emailed link. Only the SHA-256 of a token is stored.
CREATE TYPE token_purpose AS ENUM ('verify_email', 'reset_password', 'change_email', 'recover_account');
CREATE TABLE one_time_tokens (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id     bigint NOT NULL REFERENCES users ON DELETE CASCADE,
    purpose     token_purpose NOT NULL,
    token_hash  char(64) NOT NULL UNIQUE,
    payload     jsonb NOT NULL DEFAULT '{}',
    expires_at  timestamptz NOT NULL,
    consumed_at timestamptz,
    created_ip  inet,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX one_time_tokens_live ON one_time_tokens (user_id, purpose) WHERE consumed_at IS NULL;

CREATE TABLE forbidden_username_terms (
    term    text PRIMARY KEY CHECK (term = lower(term)),
    enabled boolean NOT NULL DEFAULT true
);
INSERT INTO forbidden_username_terms (term) VALUES
    ('admin'), ('support'), ('fashimi'), ('moderator'), ('official');

CREATE TABLE login_failures (
    identifier citext NOT NULL,
    failed_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX login_failures_recent ON login_failures (identifier, failed_at);

-- Local development mailbox. SMTP mode never writes here.
CREATE TABLE email_outbox (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    to_email   citext NOT NULL,
    subject    text NOT NULL,
    body       text NOT NULL,
    link       text,
    created_at timestamptz NOT NULL DEFAULT now()
);
