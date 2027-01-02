-- What a character remembers of its pets and of the quests for them (l2_agent.pets.memory).

ALTER TABLE character_progress
  ADD COLUMN pets JSON NULL COMMENT '{asked, seen, fed: the quests 419 and 421; own: {collar: {kind, since, level, fallen, dead, name}}}';
