-- The user of the site: it may read these tables and nothing else. Put the password in place of @PASSWORD@.
-- Neither the game's `accounts` nor the column `password_enc` of the agents' `account` is among them.
CREATE USER IF NOT EXISTS 'aden_site'@'192.168.1.%' IDENTIFIED BY '@PASSWORD@' WITH MAX_USER_CONNECTIONS 12;

GRANT SELECT ON l2jdb.characters TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON l2jdb.items TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON l2jdb.item_attributes TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON l2jdb.character_quests TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON l2jdb.character_skills TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON l2jdb.character_subclasses TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON l2jdb.character_hennas TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON l2jdb.character_recipebook TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON l2jdb.character_friends TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON l2jdb.character_raid_points TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON l2jdb.character_offline_trade TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON l2jdb.character_offline_trade_items TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON l2jdb.seven_signs TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON l2jdb.olympiad_nobles TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON l2jdb.heroes TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON l2jdb.pets TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON l2jdb.clan_data TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON l2jdb.clan_subpledges TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON l2jdb.crests TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON aden_agents.agent TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON aden_agents.persona TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON aden_agents.game_character TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON aden_agents.character_status TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON aden_agents.agent_lease TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON aden_agents.character_control TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON aden_agents.character_progress TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON aden_agents.play_session TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON aden_agents.character_quest TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON aden_agents.milestone TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON aden_agents.person TO 'aden_site'@'192.168.1.%';
GRANT SELECT ON aden_agents.known_clan TO 'aden_site'@'192.168.1.%';
GRANT SELECT (account_id, agent_id, key_name, login) ON aden_agents.account TO 'aden_site'@'192.168.1.%';
