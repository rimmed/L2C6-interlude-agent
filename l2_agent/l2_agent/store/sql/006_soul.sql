-- What a character remembers of its soul crystals (l2_agent.soulcrystal.bag).

ALTER TABLE character_progress
  ADD COLUMN soul JSON NULL COMMENT '{stored: {item id: count in the warehouse}, fetched, asked: when it last went for them and for a new one in vain, grown}';
