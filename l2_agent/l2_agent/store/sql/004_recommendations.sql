-- What a player owes another thanks for and the recommendations between them (l2_agent.society.recommend).

ALTER TABLE relation
  ADD COLUMN merits      JSON NULL COMMENT '[{kind, weight, at}], halved every day',
  ADD COLUMN gave_rec_at DATETIME(3) NULL COMMENT 'when the agent last recommended that one',
  ADD COLUMN got_rec_at  DATETIME(3) NULL COMMENT '... and that one the agent';
