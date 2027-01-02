-- What a player knows of the raid bosses and how its trips to them ended (l2_agent.raid.memory).

CREATE TABLE raid_sight (
  agent_id  INT UNSIGNED NOT NULL,
  boss_id   INT UNSIGNED NOT NULL COMMENT 'npc id',
  state     VARCHAR(8) NOT NULL COMMENT 'alive, killed, gone',
  seen_at   DATETIME(3) NOT NULL,
  person_id INT UNSIGNED NULL COMMENT 'who told it, NULL: seen by itself',
  PRIMARY KEY (agent_id, boss_id),
  KEY ix_raid_sight_boss (boss_id, seen_at),
  CONSTRAINT fk_raid_sight_agent FOREIGN KEY (agent_id) REFERENCES agent (agent_id) ON DELETE CASCADE,
  CONSTRAINT fk_raid_sight_person FOREIGN KEY (person_id) REFERENCES person (person_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE raid_trip (
  agent_id INT UNSIGNED NOT NULL,
  trip_no  INT UNSIGNED NOT NULL,
  boss_id  INT UNSIGNED NOT NULL COMMENT 'npc id',
  ended_at DATETIME(3) NOT NULL,
  result   VARCHAR(16) NOT NULL COMMENT 'killed, beaten',
  strain   DOUBLE NOT NULL COMMENT 'counted before the fight, 1 is the edge',
  party    TINYINT UNSIGNED NOT NULL,
  deaths   SMALLINT UNSIGNED NOT NULL,
  hp_left  DOUBLE NOT NULL COMMENT 'of the boss, 0-1',
  PRIMARY KEY (agent_id, trip_no),
  KEY ix_raid_trip_boss (boss_id, ended_at),
  CONSTRAINT fk_raid_trip_agent FOREIGN KEY (agent_id) REFERENCES agent (agent_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
