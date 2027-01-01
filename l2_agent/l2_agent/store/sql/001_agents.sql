-- The agents' memory and history. A column for what is searched, joined or changed on its own; JSON for what the agent
-- reads and writes whole. All times are UTC. Nothing refers to the server's schema by a foreign key: the three values
-- shared with it (login, charId, clan_id) are plain columns.
-- Names, logins and codes compare byte by byte (utf8mb4_bin): "Ann" and "ann" are two words until the server says else.

-- === who there is ===

CREATE TABLE agent (
  agent_id          INT UNSIGNED NOT NULL AUTO_INCREMENT,
  code              VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL COMMENT 'aden401: the name it is started with',
  state             VARCHAR(16) NOT NULL DEFAULT 'active' COMMENT 'active, paused, retired',
  seed              VARCHAR(64) NOT NULL DEFAULT '',
  main_character_id INT UNSIGNED NULL COMMENT 'the character it plays most',
  created_at        DATETIME(3) NOT NULL,
  PRIMARY KEY (agent_id),
  UNIQUE KEY uq_agent_code (code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE persona (
  agent_id          INT UNSIGNED NOT NULL,
  extraversion      DOUBLE NOT NULL,
  agreeableness     DOUBLE NOT NULL,
  conscientiousness DOUBLE NOT NULL,
  stability         DOUBLE NOT NULL,
  openness          DOUBLE NOT NULL,
  honesty           DOUBLE NOT NULL,
  risk              DOUBLE NOT NULL,
  progress          DOUBLE NOT NULL,
  economy           DOUBLE NOT NULL,
  pvp               DOUBLE NOT NULL,
  status            DOUBLE NOT NULL,
  social            DOUBLE NOT NULL,
  teamplay          DOUBLE NOT NULL,
  exploration       DOUBLE NOT NULL,
  reaction_s        DOUBLE NOT NULL,
  break_every_min   DOUBLE NOT NULL,
  break_min         DOUBLE NOT NULL,
  stamina_h         DOUBLE NOT NULL,
  extra             JSON NULL COMMENT 'parameters of the persona schema the code has no column for yet',
  PRIMARY KEY (agent_id),
  CONSTRAINT fk_persona_agent FOREIGN KEY (agent_id) REFERENCES agent (agent_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE account (
  account_id   INT UNSIGNED NOT NULL AUTO_INCREMENT,
  agent_id     INT UNSIGNED NOT NULL,
  key_name     VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL COMMENT 'aden401, aden401_2: the name inside',
  login        VARCHAR(45) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL COMMENT 'NULL: given to it at the start, not known here',
  password_enc VARBINARY(255) NOT NULL DEFAULT '' COMMENT 'AES-256-GCM, the key is outside the database; empty: not known here',
  key_version  SMALLINT UNSIGNED NOT NULL DEFAULT 0,
  confirmed    BOOLEAN NOT NULL DEFAULT FALSE COMMENT 'the login server let it in',
  created_at   DATETIME(3) NOT NULL,
  PRIMARY KEY (account_id),
  UNIQUE KEY uq_account_key_name (key_name),
  UNIQUE KEY uq_account_login (login),
  KEY ix_account_agent (agent_id),
  CONSTRAINT fk_account_agent FOREIGN KEY (agent_id) REFERENCES agent (agent_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE game_character (
  character_id       INT UNSIGNED NOT NULL AUTO_INCREMENT,
  account_id         INT UNSIGNED NOT NULL,
  game_char_id       INT UNSIGNED NULL COMMENT 'l2jdb.characters.charId, NULL: not made yet',
  name               VARCHAR(35) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL,
  race               TINYINT UNSIGNED NULL,
  female             BOOLEAN NULL,
  base_class         SMALLINT UNSIGNED NULL,
  profession         SMALLINT UNSIGNED NULL COMMENT 'the first class it was made for',
  hair_style         TINYINT UNSIGNED NULL,
  hair_color         TINYINT UNSIGNED NULL,
  face               TINYINT UNSIGNED NULL,
  made_reason        TEXT NULL,
  kind               VARCHAR(24) NOT NULL DEFAULT 'first' COMMENT 'first, healer, crafter...',
  goal_level         SMALLINT UNSIGNED NULL,
  made_at            DATETIME(3) NULL,
  grown              BOOLEAN NOT NULL DEFAULT FALSE,
  given_up           BOOLEAN NOT NULL DEFAULT FALSE,
  hours              DOUBLE NOT NULL DEFAULT 0,
  main_hours         DOUBLE NOT NULL DEFAULT 0 COMMENT 'what the main one had meanwhile',
  idle_sessions      INT UNSIGNED NOT NULL DEFAULT 0,
  needs              JSON NULL,
  wanted_professions JSON NULL,
  PRIMARY KEY (character_id),
  UNIQUE KEY uq_character_game_id (game_char_id),
  KEY ix_character_account (account_id),
  KEY ix_character_name (name),
  CONSTRAINT fk_character_account FOREIGN KEY (account_id) REFERENCES account (account_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

ALTER TABLE agent ADD CONSTRAINT fk_agent_main FOREIGN KEY (main_character_id)
  REFERENCES game_character (character_id) ON DELETE SET NULL;

CREATE TABLE person (
  person_id    INT UNSIGNED NOT NULL AUTO_INCREMENT,
  name         VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
  game_char_id INT UNSIGNED NULL,
  PRIMARY KEY (person_id),
  UNIQUE KEY uq_person_name (name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='every player anybody met, people too';

CREATE TABLE known_clan (
  clan_id      INT UNSIGNED NOT NULL AUTO_INCREMENT,
  name         VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
  game_clan_id INT UNSIGNED NULL,
  PRIMARY KEY (clan_id),
  UNIQUE KEY uq_known_clan_name (name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- === when it plays ===

CREATE TABLE run (
  run_id      INT UNSIGNED NOT NULL AUTO_INCREMENT,
  started_at  DATETIME(3) NOT NULL,
  ended_at    DATETIME(3) NULL,
  commit_hash VARCHAR(40) NOT NULL DEFAULT '',
  config      JSON NULL,
  PRIMARY KEY (run_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE play_session (
  session_id   BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  character_id INT UNSIGNED NOT NULL,
  run_id       INT UNSIGNED NULL,
  host         VARCHAR(64) NOT NULL DEFAULT '',
  started_at   DATETIME(3) NOT NULL,
  ended_at     DATETIME(3) NULL,
  end_reason   VARCHAR(64) NULL,
  level_from   SMALLINT UNSIGNED NULL,
  level_to     SMALLINT UNSIGNED NULL,
  exp_from     BIGINT NULL,
  exp_to       BIGINT NULL,
  adena_from   BIGINT NULL,
  adena_to     BIGINT NULL,
  PRIMARY KEY (session_id),
  KEY ix_session_character (character_id, started_at),
  KEY ix_session_run (run_id),
  CONSTRAINT fk_session_character FOREIGN KEY (character_id) REFERENCES game_character (character_id) ON DELETE CASCADE,
  CONSTRAINT fk_session_run FOREIGN KEY (run_id) REFERENCES run (run_id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE agent_lease (
  agent_id   INT UNSIGNED NOT NULL,
  host       VARCHAR(64) NOT NULL,
  pid        INT UNSIGNED NOT NULL,
  run_id     INT UNSIGNED NULL,
  until_at   DATETIME(3) NOT NULL,
  PRIMARY KEY (agent_id),
  CONSTRAINT fk_lease_agent FOREIGN KEY (agent_id) REFERENCES agent (agent_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='who runs the agent now: nobody else may';

-- === one character ===

CREATE TABLE character_progress (
  character_id   INT UNSIGNED NOT NULL,
  profession     SMALLINT UNSIGNED NOT NULL DEFAULT 0,
  deaths         INT UNSIGNED NOT NULL DEFAULT 0,
  started_at     DATETIME(3) NULL COMMENT 'NULL: nothing of it is known yet',
  tutorial_done  BOOLEAN NOT NULL DEFAULT FALSE,
  helper_met     BOOLEAN NOT NULL DEFAULT FALSE,
  gem_done       BOOLEAN NOT NULL DEFAULT FALSE,
  raised         SMALLINT UNSIGNED NOT NULL DEFAULT 0,
  mana_waited    DOUBLE NOT NULL DEFAULT 0,
  recipes_passed DOUBLE NOT NULL DEFAULT 0,
  income         JSON NULL,
  failed         JSON NULL,
  no_warehouse   JSON NULL,
  guild_coupons  JSON NULL,
  stowed         JSON NULL COMMENT 'items it put into the warehouse since nobody bought them',
  PRIMARY KEY (character_id),
  CONSTRAINT fk_progress_character FOREIGN KEY (character_id) REFERENCES game_character (character_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE character_quest (
  character_id INT UNSIGNED NOT NULL,
  quest_id     INT UNSIGNED NOT NULL,
  done         BOOLEAN NOT NULL DEFAULT FALSE,
  done_order   SMALLINT UNSIGNED NULL COMMENT 'the how manieth quest it did',
  fruitless    INT UNSIGNED NULL,
  pace_s       DOUBLE NULL,
  pace_items   DOUBLE NULL,
  slow_level   SMALLINT UNSIGNED NULL,
  lacks        JSON NULL,
  lone_deaths  JSON NULL,
  trail        JSON NULL,
  PRIMARY KEY (character_id, quest_id),
  CONSTRAINT fk_quest_character FOREIGN KEY (character_id) REFERENCES game_character (character_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE character_status (
  character_id INT UNSIGNED NOT NULL,
  seen_at      DATETIME(3) NOT NULL,
  level        SMALLINT UNSIGNED NULL,
  class_id     SMALLINT UNSIGNED NULL,
  exp          BIGINT NULL,
  sp           BIGINT NULL,
  adena        BIGINT NULL,
  area         VARCHAR(96) NULL,
  x            INT NULL,
  y            INT NULL,
  z            INT NULL,
  skills       SMALLINT UNSIGNED NULL,
  step         JSON NULL,
  result       TEXT NULL,
  PRIMARY KEY (character_id),
  CONSTRAINT fk_status_character FOREIGN KEY (character_id) REFERENCES game_character (character_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='a look at it once a minute, not the truth';

CREATE TABLE clan_membership (
  membership_id INT UNSIGNED NOT NULL AUTO_INCREMENT,
  character_id  INT UNSIGNED NOT NULL,
  clan_id       INT UNSIGNED NULL COMMENT 'NULL: it was told of it, but not its name yet',
  joined_at     DATETIME(3) NULL,
  left_at       DATETIME(3) NULL COMMENT 'NULL: it is in the clan now',
  why           VARCHAR(64) NULL,
  given         BIGINT NOT NULL DEFAULT 0,
  gave_at       DATETIME(3) NULL,
  told          JSON NULL COMMENT 'what else it knows of its own clan',
  PRIMARY KEY (membership_id),
  KEY ix_membership_character (character_id, left_at),
  KEY ix_membership_clan (clan_id, left_at),
  CONSTRAINT fk_membership_character FOREIGN KEY (character_id) REFERENCES game_character (character_id) ON DELETE CASCADE,
  CONSTRAINT fk_membership_clan FOREIGN KEY (clan_id) REFERENCES known_clan (clan_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE character_clan (
  character_id INT UNSIGNED NOT NULL,
  join_after   DATETIME(3) NULL,
  create_after DATETIME(3) NULL,
  quiet_since  DATETIME(3) NULL,
  charter      JSON NULL,
  members_seen JSON NULL,
  helpers      JSON NULL,
  PRIMARY KEY (character_id),
  CONSTRAINT fk_character_clan FOREIGN KEY (character_id) REFERENCES game_character (character_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE character_craft (
  character_id INT UNSIGNED NOT NULL,
  level        SMALLINT UNSIGNED NULL,
  craft_level  TINYINT UNSIGNED NULL,
  room         SMALLINT UNSIGNED NULL,
  adena        BIGINT NULL,
  position     JSON NULL,
  recipes      JSON NULL,
  needs        JSON NULL,
  told_at      DATETIME(3) NULL,
  wish_item    INT UNSIGNED NULL,
  wish_best    DOUBLE NULL,
  wish_at      DATETIME(3) NULL,
  wish_left    JSON NULL,
  stock_known  BOOLEAN NOT NULL DEFAULT FALSE COMMENT 'it has looked into its warehouse',
  PRIMARY KEY (character_id),
  CONSTRAINT fk_craft_character FOREIGN KEY (character_id) REFERENCES game_character (character_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE stock_item (
  character_id INT UNSIGNED NOT NULL,
  item_id      INT UNSIGNED NOT NULL,
  count        BIGINT NOT NULL,
  PRIMARY KEY (character_id, item_id),
  CONSTRAINT fk_stock_character FOREIGN KEY (character_id) REFERENCES game_character (character_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE commission (
  character_id INT UNSIGNED NOT NULL,
  item_id      INT UNSIGNED NOT NULL,
  buyer_id     INT UNSIGNED NOT NULL,
  price        BIGINT NOT NULL,
  town         VARCHAR(96) NOT NULL DEFAULT '',
  asked_at     DATETIME(3) NOT NULL,
  PRIMARY KEY (character_id, item_id, buyer_id),
  KEY ix_commission_buyer (buyer_id),
  CONSTRAINT fk_commission_character FOREIGN KEY (character_id) REFERENCES game_character (character_id) ON DELETE CASCADE,
  CONSTRAINT fk_commission_buyer FOREIGN KEY (buyer_id) REFERENCES person (person_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE offline_store (
  character_id INT UNSIGNED NOT NULL,
  kind         VARCHAR(16) NOT NULL,
  left_at      DATETIME(3) NOT NULL,
  adena        BIGINT NOT NULL,
  x            INT NOT NULL,
  y            INT NOT NULL,
  z            INT NOT NULL,
  listed       JSON NOT NULL,
  bag          JSON NOT NULL,
  PRIMARY KEY (character_id),
  CONSTRAINT fk_offline_character FOREIGN KEY (character_id) REFERENCES game_character (character_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE character_signs (
  character_id INT UNSIGNED NOT NULL,
  period       TINYINT UNSIGNED NULL,
  winner       TINYINT UNSIGNED NULL,
  cabal        TINYINT UNSIGNED NOT NULL DEFAULT 0,
  seal         TINYINT UNSIGNED NOT NULL DEFAULT 0,
  contributed  BIGINT NOT NULL DEFAULT 0,
  rewarded     BOOLEAN NOT NULL DEFAULT FALSE,
  seen_at      DATETIME(3) NULL,
  cabal_at     DATETIME(3) NULL,
  seals        JSON NULL,
  PRIMARY KEY (character_id),
  CONSTRAINT fk_signs_character FOREIGN KEY (character_id) REFERENCES game_character (character_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE character_control (
  character_id INT UNSIGNED NOT NULL,
  mode         VARCHAR(32) NULL,
  mode_args    JSON NULL,
  mode_account VARCHAR(64) NULL COMMENT 'the character it was set for',
  why          TEXT NULL,
  set_at       DATETIME(3) NULL,
  tuning       JSON NULL,
  PRIMARY KEY (character_id),
  CONSTRAINT fk_control_character FOREIGN KEY (character_id) REFERENCES game_character (character_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- === what the player remembers ===

CREATE TABLE agent_plan (
  agent_id        INT UNSIGNED NOT NULL,
  hours           DOUBLE NOT NULL DEFAULT 0 COMMENT 'of play; the plan counts in them',
  way_since       DOUBLE NOT NULL DEFAULT 0,
  tonight         VARCHAR(32) NOT NULL DEFAULT '',
  goal_kind       VARCHAR(32) NULL,
  goal_much       DOUBLE NULL,
  goal_done       DOUBLE NULL,
  goal_since      DOUBLE NULL,
  goal_until      DOUBLE NULL,
  aims            JSON NULL,
  ways            JSON NULL,
  skills          JSON NULL,
  content         JSON NULL,
  faded           JSON NULL,
  tally           JSON NULL,
  seen            JSON NULL COMMENT 'met, places, made, bought',
  clan_talk       JSON NULL COMMENT 'what its talk needs of its clan: helpers, members seen...',
  needs_hours     DOUBLE NULL COMMENT 'NULL: no needs were felt yet',
  needs_session_h DOUBLE NULL,
  needs_judged    SMALLINT UNSIGNED NULL COMMENT 'by which measure the remedies were judged',
  PRIMARY KEY (agent_id),
  CONSTRAINT fk_plan_agent FOREIGN KEY (agent_id) REFERENCES agent (agent_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE agent_need (
  agent_id    INT UNSIGNED NOT NULL,
  need        VARCHAR(32) NOT NULL,
  lost        DOUBLE NOT NULL DEFAULT 0,
  now_lost    DOUBLE NOT NULL DEFAULT 0,
  sessions    INT UNSIGNED NOT NULL DEFAULT 0,
  remedy      VARCHAR(32) NOT NULL DEFAULT '',
  before_h    DOUBLE NOT NULL DEFAULT 0,
  before_lost DOUBLE NOT NULL DEFAULT 0,
  from_h      DOUBLE NOT NULL DEFAULT 0,
  PRIMARY KEY (agent_id, need),
  CONSTRAINT fk_need_agent FOREIGN KEY (agent_id) REFERENCES agent (agent_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE need_remedy (
  agent_id INT UNSIGNED NOT NULL,
  need     VARCHAR(32) NOT NULL,
  remedy   VARCHAR(32) NOT NULL,
  tries    DOUBLE NOT NULL DEFAULT 0,
  helped   DOUBLE NOT NULL DEFAULT 0,
  PRIMARY KEY (agent_id, need, remedy),
  CONSTRAINT fk_remedy_agent FOREIGN KEY (agent_id) REFERENCES agent (agent_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE relation (
  agent_id  INT UNSIGNED NOT NULL,
  person_id INT UNSIGNED NOT NULL,
  attitude  DOUBLE NOT NULL DEFAULT 0 COMMENT '-1 to 1',
  met_at    DATETIME(3) NULL,
  seen_at   DATETIME(3) NULL,
  facts     JSON NULL,
  PRIMARY KEY (agent_id, person_id),
  KEY ix_relation_attitude (agent_id, attitude),
  KEY ix_relation_person (person_id),
  CONSTRAINT fk_relation_agent FOREIGN KEY (agent_id) REFERENCES agent (agent_id) ON DELETE CASCADE,
  CONSTRAINT fk_relation_person FOREIGN KEY (person_id) REFERENCES person (person_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE clan_opinion (
  agent_id     INT UNSIGNED NOT NULL,
  clan_id      INT UNSIGNED NOT NULL,
  opinion      DOUBLE NOT NULL DEFAULT 0 COMMENT '-1 to 1',
  recruiter_id INT UNSIGNED NULL,
  min_level    SMALLINT UNSIGNED NOT NULL DEFAULT 0,
  academy      BOOLEAN NOT NULL DEFAULT FALSE,
  heard_at     DATETIME(3) NULL,
  asked_at     DATETIME(3) NULL,
  invited_at   DATETIME(3) NULL,
  facts        JSON NULL,
  PRIMARY KEY (agent_id, clan_id),
  KEY ix_opinion_clan (clan_id),
  KEY ix_opinion_recruiter (recruiter_id),
  CONSTRAINT fk_opinion_agent FOREIGN KEY (agent_id) REFERENCES agent (agent_id) ON DELETE CASCADE,
  CONSTRAINT fk_opinion_clan FOREIGN KEY (clan_id) REFERENCES known_clan (clan_id),
  CONSTRAINT fk_opinion_recruiter FOREIGN KEY (recruiter_id) REFERENCES person (person_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE item_shelf (
  agent_id INT UNSIGNED NOT NULL,
  item_id  INT UNSIGNED NOT NULL,
  hours    DOUBLE NOT NULL DEFAULT 0 COMMENT 'unsold in its store since the last sale or markdown',
  marks    INT UNSIGNED NOT NULL DEFAULT 0 COMMENT 'markdowns so far',
  PRIMARY KEY (agent_id, item_id),
  CONSTRAINT fk_shelf_agent FOREIGN KEY (agent_id) REFERENCES agent (agent_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE clientele_seen (
  agent_id  INT UNSIGNED NOT NULL,
  person_id INT UNSIGNED NOT NULL,
  weapon_id INT UNSIGNED NOT NULL,
  seen_at   DATETIME(3) NOT NULL,
  PRIMARY KEY (agent_id, person_id),
  KEY ix_clientele_person (person_id),
  CONSTRAINT fk_clientele_agent FOREIGN KEY (agent_id) REFERENCES agent (agent_id) ON DELETE CASCADE,
  CONSTRAINT fk_clientele_person FOREIGN KEY (person_id) REFERENCES person (person_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE known_crafter (
  agent_id  INT UNSIGNED NOT NULL,
  person_id INT UNSIGNED NOT NULL,
  town      VARCHAR(96) NOT NULL DEFAULT '',
  seen_at   DATETIME(3) NOT NULL,
  max_mp    INT UNSIGNED NOT NULL DEFAULT 0,
  off_until DATETIME(3) NULL,
  fees      JSON NOT NULL,
  PRIMARY KEY (agent_id, person_id),
  KEY ix_crafter_person (person_id),
  CONSTRAINT fk_crafter_agent FOREIGN KEY (agent_id) REFERENCES agent (agent_id) ON DELETE CASCADE,
  CONSTRAINT fk_crafter_person FOREIGN KEY (person_id) REFERENCES person (person_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- === what is kept for ever ===

CREATE TABLE deal (
  deal_id      BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  at           DATETIME(3) NOT NULL,
  character_id INT UNSIGNED NOT NULL,
  side         VARCHAR(8) NOT NULL COMMENT 'bought, sold',
  item_id      INT UNSIGNED NOT NULL,
  count        BIGINT NOT NULL,
  price        BIGINT NULL COMMENT 'for one; NULL: part of an exchange',
  person_id    INT UNSIGNED NULL,
  channel      VARCHAR(16) NOT NULL COMMENT 'store, trade, offline, npc',
  town         VARCHAR(96) NULL,
  PRIMARY KEY (deal_id),
  KEY ix_deal_item (item_id, at),
  KEY ix_deal_character (character_id, at),
  KEY ix_deal_person (person_id),
  CONSTRAINT fk_deal_character FOREIGN KEY (character_id) REFERENCES game_character (character_id) ON DELETE CASCADE,
  CONSTRAINT fk_deal_person FOREIGN KEY (person_id) REFERENCES person (person_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE milestone (
  milestone_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  at           DATETIME(3) NOT NULL,
  character_id INT UNSIGNED NOT NULL,
  kind         VARCHAR(32) NOT NULL COMMENT 'level, class, death, clan, raid...: a new one needs no change here',
  person_id    INT UNSIGNED NULL COMMENT 'who did it: a player who killed it',
  clan_id      INT UNSIGNED NULL,
  value        BIGINT NULL,
  data         JSON NULL,
  PRIMARY KEY (milestone_id),
  KEY ix_milestone_character (character_id, at),
  KEY ix_milestone_kind (kind, at),
  KEY ix_milestone_person (person_id),
  KEY ix_milestone_clan (clan_id),
  CONSTRAINT fk_milestone_character FOREIGN KEY (character_id) REFERENCES game_character (character_id) ON DELETE CASCADE,
  CONSTRAINT fk_milestone_person FOREIGN KEY (person_id) REFERENCES person (person_id),
  CONSTRAINT fk_milestone_clan FOREIGN KEY (clan_id) REFERENCES known_clan (clan_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- === what is forgotten after 14 days ===
-- A part of the table for each day (keeper.py makes and drops them); MariaDB allows no foreign keys here. What comes
-- when no day was made for it goes to p_future, so nothing is lost when the keeper did not run.

CREATE TABLE event (
  event_id     BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  at           DATETIME(3) NOT NULL,
  agent_id     INT UNSIGNED NOT NULL,
  character_id INT UNSIGNED NULL,
  session_id   BIGINT UNSIGNED NULL,
  source       VARCHAR(16) NOT NULL COMMENT 'journal, mind, market, signs',
  kind         VARCHAR(48) NOT NULL,
  status       VARCHAR(16) NULL,
  reason       VARCHAR(255) NULL,
  seconds      FLOAT NULL,
  level        SMALLINT UNSIGNED NULL,
  person_id    INT UNSIGNED NULL,
  clan_id      INT UNSIGNED NULL,
  data         JSON NULL,
  PRIMARY KEY (event_id, at),
  KEY ix_event_character (character_id, at),
  KEY ix_event_kind (kind, at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
PARTITION BY RANGE COLUMNS (at) (PARTITION p_future VALUES LESS THAN (MAXVALUE));

CREATE TABLE chat_line (
  line_id      BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  said_at      DATETIME(3) NOT NULL,
  agent_id     INT UNSIGNED NOT NULL,
  person_id    INT UNSIGNED NOT NULL,
  character_id INT UNSIGNED NULL,
  mine         BOOLEAN NOT NULL,
  channel      VARCHAR(16) NOT NULL DEFAULT '',
  text         TEXT NOT NULL,
  PRIMARY KEY (line_id, said_at),
  KEY ix_chat_person (agent_id, person_id, said_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
PARTITION BY RANGE COLUMNS (said_at) (PARTITION p_future VALUES LESS THAN (MAXVALUE));

CREATE TABLE price_seen (
  seen_id   BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  seen_at   DATETIME(3) NOT NULL,
  agent_id  INT UNSIGNED NOT NULL,
  item_id   INT UNSIGNED NOT NULL,
  kind      VARCHAR(16) NOT NULL COMMENT 'ask, bid, deal, wtb...',
  person_id INT UNSIGNED NULL,
  price     BIGINT NOT NULL,
  count     BIGINT NOT NULL DEFAULT 0,
  PRIMARY KEY (seen_id, seen_at),
  KEY ix_price_item (agent_id, item_id, seen_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
PARTITION BY RANGE COLUMNS (seen_at) (PARTITION p_future VALUES LESS THAN (MAXVALUE));

CREATE TABLE demand_seen (
  seen_id   BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  seen_at   DATETIME(3) NOT NULL,
  agent_id  INT UNSIGNED NOT NULL,
  item_id   INT UNSIGNED NOT NULL,
  what      VARCHAR(16) NOT NULL,
  weight    DOUBLE NOT NULL,
  person_id INT UNSIGNED NULL,
  PRIMARY KEY (seen_id, seen_at),
  KEY ix_demand_agent (agent_id, seen_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
PARTITION BY RANGE COLUMNS (seen_at) (PARTITION p_future VALUES LESS THAN (MAXVALUE));
