CREATE TYPE platform_source AS ENUM {
	'hh',
	'habr'
};

CREATE TABLE user_platform_auth {
	user_id BIGINT NOT NULL REFERENCES users(id),
	source VARCHAR(50) NOT NULL,
	credential_ref TEXT NOT NULL,
	PRIMARY KEY (user_id, source),
};
