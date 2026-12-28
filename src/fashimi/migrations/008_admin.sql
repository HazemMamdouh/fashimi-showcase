-- Role-based access for the operations dashboard, an audit trail, and analytics.
CREATE TABLE dashboard_permissions (code text PRIMARY KEY);
CREATE TABLE dashboard_roles (name text PRIMARY KEY);
CREATE TABLE role_permissions (
    role_name text REFERENCES dashboard_roles ON UPDATE CASCADE ON DELETE CASCADE,
    perm_code text REFERENCES dashboard_permissions ON DELETE CASCADE,
    PRIMARY KEY (role_name, perm_code)
);
CREATE TABLE admin_users (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email         citext NOT NULL UNIQUE,
    password_hash text NOT NULL,
    role_name     text NOT NULL REFERENCES dashboard_roles ON UPDATE CASCADE,
    is_active     boolean NOT NULL DEFAULT true,
    created_at    timestamptz NOT NULL DEFAULT now()
);
-- The schema, not the application, guarantees a single active Super Admin.
CREATE UNIQUE INDEX one_super_admin ON admin_users ((true)) WHERE role_name = 'Super Admin' AND is_active;

INSERT INTO dashboard_permissions VALUES
    ('VIEW_USERS'), ('VIEW_ANALYTICS'), ('WRITE_LIMITS'), ('MANAGE_ROLES');
INSERT INTO dashboard_roles VALUES ('Super Admin'), ('Manager'), ('Viewer');
INSERT INTO role_permissions
    SELECT 'Super Admin', code FROM dashboard_permissions
    UNION ALL VALUES ('Manager', 'VIEW_USERS'), ('Manager', 'VIEW_ANALYTICS'), ('Manager', 'WRITE_LIMITS'),
                     ('Viewer', 'VIEW_ANALYTICS');

CREATE TABLE admin_audit_log (
    id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    admin_id bigint REFERENCES admin_users ON DELETE SET NULL,
    action   text NOT NULL,
    target   text NOT NULL,
    detail   jsonb NOT NULL DEFAULT '{}',
    at       timestamptz NOT NULL DEFAULT now()
);

-- Everything a user can do, as one stream. Archived rows still count as past activity.
CREATE VIEW user_activity AS
    SELECT user_id, created_at AS at, 'items'    AS feature FROM closet_items
    UNION ALL SELECT user_id, created_at, 'items'    FROM archive_closet_items
    UNION ALL SELECT user_id, created_at, 'try_ons'  FROM user_try_ons
    UNION ALL SELECT user_id, created_at, 'try_ons'  FROM archive_try_ons
    UNION ALL SELECT user_id, created_at, 'messages' FROM chat_messages WHERE role = 'user';
