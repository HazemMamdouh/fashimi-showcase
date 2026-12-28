-- Plans and monthly quotas. The counters are the last line of defence for the AI bill.
CREATE TABLE plan_tiers (
    name            text PRIMARY KEY,
    item_scan_limit integer NOT NULL CHECK (item_scan_limit >= 0),
    try_on_limit    integer NOT NULL CHECK (try_on_limit >= 0)
);
INSERT INTO plan_tiers VALUES ('basic', 30, 20), ('plus', 100, 80), ('pro', 400, 300);

CREATE TABLE user_subscriptions (
    user_id        bigint NOT NULL REFERENCES users ON DELETE CASCADE,
    tier_name      text NOT NULL REFERENCES plan_tiers,
    effective_from date NOT NULL DEFAULT CURRENT_DATE,
    PRIMARY KEY (user_id, effective_from)
);

CREATE TABLE user_limits (
    user_id         bigint NOT NULL REFERENCES users ON DELETE CASCADE,
    cycle_start     date NOT NULL CHECK (cycle_start = date_trunc('month', cycle_start)::date),
    item_scan_used  integer NOT NULL DEFAULT 0 CHECK (item_scan_used >= 0),
    item_scan_limit integer NOT NULL,
    try_on_used     integer NOT NULL DEFAULT 0 CHECK (try_on_used >= 0),
    try_on_limit    integer NOT NULL,
    PRIMARY KEY (user_id, cycle_start)
);

-- Everyone starts on the basic plan.
CREATE FUNCTION start_basic_plan() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO user_subscriptions (user_id, tier_name) VALUES (NEW.id, 'basic');
    RETURN NEW;
END $$;
CREATE TRIGGER users_start_plan AFTER INSERT ON users
    FOR EACH ROW EXECUTE FUNCTION start_basic_plan();

-- Opens this month's row on first use, with the limits of the current plan. No cron needed.
CREATE FUNCTION open_cycle(p_user_id bigint) RETURNS date LANGUAGE plpgsql AS $$
DECLARE
    v_cycle date := date_trunc('month', now())::date;
BEGIN
    INSERT INTO user_limits (user_id, cycle_start, item_scan_limit, try_on_limit)
    SELECT p_user_id, v_cycle, t.item_scan_limit, t.try_on_limit
    FROM user_subscriptions s JOIN plan_tiers t ON t.name = s.tier_name
    WHERE s.user_id = p_user_id AND s.effective_from <= CURRENT_DATE
    ORDER BY s.effective_from DESC LIMIT 1
    ON CONFLICT DO NOTHING;
    RETURN v_cycle;
END $$;

-- Takes one unit, or returns no row when the quota is spent. The check and the increment
-- are one UPDATE, so parallel requests cannot overspend.
CREATE FUNCTION consume_quota(p_user_id bigint, p_kind text)
RETURNS TABLE (used integer, quota integer, cycle date) LANGUAGE plpgsql AS $$
DECLARE
    v_cycle date := open_cycle(p_user_id);
BEGIN
    IF p_kind = 'item_scan' THEN
        RETURN QUERY UPDATE user_limits l SET item_scan_used = l.item_scan_used + 1
            WHERE l.user_id = p_user_id AND l.cycle_start = v_cycle AND l.item_scan_used < l.item_scan_limit
            RETURNING l.item_scan_used, l.item_scan_limit, v_cycle;
    ELSIF p_kind = 'try_on' THEN
        RETURN QUERY UPDATE user_limits l SET try_on_used = l.try_on_used + 1
            WHERE l.user_id = p_user_id AND l.cycle_start = v_cycle AND l.try_on_used < l.try_on_limit
            RETURNING l.try_on_used, l.try_on_limit, v_cycle;
    ELSE
        RAISE EXCEPTION 'unknown quota kind %', p_kind;
    END IF;
END $$;

-- Gives a unit back to the month it was taken from, which may not be the current one.
CREATE FUNCTION refund_quota(p_user_id bigint, p_kind text, p_cycle date) RETURNS void LANGUAGE sql AS $$
    UPDATE user_limits SET
        item_scan_used = GREATEST(item_scan_used - (p_kind = 'item_scan')::int, 0),
        try_on_used    = GREATEST(try_on_used    - (p_kind = 'try_on')::int, 0)
    WHERE user_id = p_user_id AND cycle_start = p_cycle;
$$;
