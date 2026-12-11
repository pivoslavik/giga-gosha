CREATE TABLE IF NOT EXISTS user_settings (
    user_id BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    specializations TEXT[] NOT NULL DEFAULT '{}',
    city TEXT NOT NULL DEFAULT '',
    willing_to_relocate BOOLEAN NOT NULL DEFAULT FALSE,
    preferred_schedules TEXT[] NOT NULL DEFAULT '{}',
    auto_apply_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    settings_revision INTEGER NOT NULL DEFAULT 1,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
