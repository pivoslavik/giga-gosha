CREATE TYPE platform_source AS ENUM (
	'hh',
	'habr'
);

CREATE TABLE external_sessions (
	user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
	source platform_source NOT NULL,
	credential_ref TEXT NOT NULL,
	PRIMARY KEY (user_id, source)
);
