/*
 * Copyright (c) 2013 L2jMobius
 * 
 * Permission is hereby granted, free of charge, to any person obtaining a copy
 * of this software and associated documentation files (the "Software"), to deal
 * in the Software without restriction, including without limitation the rights
 * to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 * copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions:
 * 
 * The above copyright notice and this permission notice shall be
 * included in all copies or substantial portions of the Software.
 * 
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 * AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY,
 * WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR
 * IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
 */
package org.l2jmobius.gameserver.managers.monitor;

import java.lang.management.ManagementFactory;
import java.util.Collection;
import java.util.regex.Pattern;

import org.l2jmobius.gameserver.config.custom.RLAgentEnvironmentConfig;
import org.l2jmobius.gameserver.config.custom.WorldMapConfig;
import org.l2jmobius.gameserver.model.World;
import org.l2jmobius.gameserver.model.WorldObject;
import org.l2jmobius.gameserver.model.actor.Player;
import org.l2jmobius.gameserver.model.actor.Summon;
import org.l2jmobius.gameserver.model.groups.Party;
import org.l2jmobius.gameserver.taskmanagers.AttackStanceTaskManager;

/**
 * What can be said in short of everybody online, and how the server itself is.
 * @author Mobius
 */
class WorldSnapshot
{
	private WorldSnapshot()
	{
	}
	
	static String build()
	{
		final Collection<Player> players = World.getInstance().getPlayers();
		final JsonText json = new JsonText(256 + (players.size() * 448));
		json.open('{').put("time", System.currentTimeMillis());
		server(json);
		json.key("players").open('[');
		for (Player player : players)
		{
			if (isShown(player))
			{
				player(json, player);
			}
		}
		return json.close(']').close('}').toString();
	}
	
	static boolean isShown(Player player)
	{
		return player.isOnline() && (WorldMapConfig.WORLD_MAP_SHOW_GMS || (!player.isGM() && !player.isInvisible()));
	}
	
	private static void server(JsonText json)
	{
		final Runtime runtime = Runtime.getRuntime();
		json.key("server").open('{');
		json.put("uptime", ManagementFactory.getRuntimeMXBean().getUptime() / 1000);
		json.put("memory", (runtime.totalMemory() - runtime.freeMemory()) >> 20);
		json.put("memory_max", runtime.maxMemory() >> 20);
		json.put("threads", ManagementFactory.getThreadMXBean().getThreadCount());
		json.close('}');
	}
	
	private static void player(JsonText json, Player player)
	{
		json.open('{').put("objectId", player.getObjectId());
		json.put("name", player.getName());
		json.put("title", player.getTitle());
		json.put("classId", player.getPlayerClass().getId());
		json.put("level", player.getLevel());
		json.put("race", player.getRace().name());
		json.put("x", player.getX()).put("y", player.getY()).put("z", player.getZ());
		json.put("heading", player.getHeading());
		json.put("hp", (int) player.getCurrentHp()).put("maxHp", player.getMaxHp());
		json.put("mp", (int) player.getCurrentMp()).put("maxMp", player.getMaxMp());
		json.put("cp", (int) player.getCurrentCp()).put("maxCp", player.getMaxCp());
		json.put("dead", player.isDead());
		json.put("inCombat", player.isInCombat() || AttackStanceTaskManager.getInstance().hasAttackStanceTask(player));
		json.put("sitting", player.isSitting());
		json.put("pvpFlag", player.getPvpFlag());
		json.put("karma", player.getKarma());
		json.put("group", group(player));
		json.put("clanId", player.getClanId());
		json.put("offline", player.isInOfflineMode());
		final String store = store(player);
		if (store != null)
		{
			json.put("store", store);
		}
		final Party party = player.getParty();
		if (party != null)
		{
			json.put("partyId", leader(party));
		}
		final WorldObject target = player.getTarget();
		if (target != null)
		{
			json.put("targetId", target.getObjectId());
		}
		final Summon summon = player.getSummon();
		if (summon != null)
		{
			json.key("summon").open('{').put("npcId", summon.getId()).put("x", summon.getX()).put("y", summon.getY()).close('}');
		}
		json.close('}');
	}
	
	/**
	 * @param player the player
	 * @return agent: it came through the port of the agents, rl: an account of the combat training, player: a person
	 */
	private static String group(Player player)
	{
		final String account = player.getAccountName();
		if (player.isAgent() || ((account != null) && WorldMapConfig.WORLD_MAP_AGENT_ACCOUNT_PATTERN.matcher(account).matches()))
		{
			return "agent";
		}
		final Pattern pattern = WorldMapConfig.WORLD_MAP_RL_ACCOUNT_PATTERN != null ? WorldMapConfig.WORLD_MAP_RL_ACCOUNT_PATTERN : RLAgentEnvironmentConfig.RL_AGENT_ACCOUNT_PATTERN;
		return (account != null) && (pattern != null) && pattern.matcher(account).matches() ? "rl" : "player";
	}
	
	/**
	 * @param party the party
	 * @return the object id of its leader, 0 when the party breaks up this very moment
	 */
	static int leader(Party party)
	{
		for (Player member : party.getMembers())
		{
			return member.getObjectId();
		}
		return 0;
	}
	
	/**
	 * @param player the player
	 * @return the kind of its open store, {@code null} without one
	 */
	static String store(Player player)
	{
		if (!player.isInStoreMode())
		{
			return null;
		}
		if (player.isSellingBuffs())
		{
			return "buffs";
		}
		switch (player.getPrivateStoreType())
		{
			case SELL:
			case PACKAGE_SELL:
			{
				return "sell";
			}
			case BUY:
			{
				return "buy";
			}
			case MANUFACTURE:
			{
				return "craft";
			}
			default:
			{
				return null;
			}
		}
	}
}
