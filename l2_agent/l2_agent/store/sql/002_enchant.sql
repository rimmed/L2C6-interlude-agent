-- What a character's tries at enchanting came to (l2_agent.enchant).

CREATE TABLE character_enchant (
  character_id INT UNSIGNED NOT NULL,
  rest_until   DATETIME(3) NULL COMMENT 'after a broken piece it leaves it until then',
  raised       INT UNSIGNED NOT NULL DEFAULT 0,
  broken       INT UNSIGNED NOT NULL DEFAULT 0,
  PRIMARY KEY (character_id),
  CONSTRAINT fk_enchant_character FOREIGN KEY (character_id) REFERENCES game_character (character_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
