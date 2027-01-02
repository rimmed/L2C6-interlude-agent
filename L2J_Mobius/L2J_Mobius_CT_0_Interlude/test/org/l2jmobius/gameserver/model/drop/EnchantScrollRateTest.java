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
package org.l2jmobius.gameserver.model.drop;

import java.lang.reflect.Field;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import org.l2jmobius.gameserver.config.RatesConfig;
import org.l2jmobius.gameserver.data.xml.ItemData;
import org.l2jmobius.gameserver.model.actor.Player;
import org.l2jmobius.gameserver.model.actor.enums.npc.DropType;
import org.l2jmobius.gameserver.model.actor.holders.npc.DropGroupHolder;
import org.l2jmobius.gameserver.model.actor.holders.npc.DropHolder;
import org.l2jmobius.gameserver.model.actor.instance.Monster;
import org.l2jmobius.gameserver.model.actor.templates.NpcTemplate;
import org.l2jmobius.gameserver.model.item.holders.ItemHolder;

/**
 * ChestEnchantScrollDropChanceMultiplier counted over many kills, without a server. Compile it against the classes of the game server and run it in dist/game: it ends with an error when a case fails.
 */
public class EnchantScrollRateTest
{
	private static final int KILLS = 2_000_000;
	private static final int SCROLL = 955;
	private static final int BLESSED = 6575;
	private static final int STONE = 1458;
	private static final int ORE = 1785;
	private static int _failed = 0;
	
	public static void main(String[] args) throws Exception
	{
		RatesConfig.load();
		ItemData.getInstance();
		System.out.println("Configured: " + RatesConfig.RATE_CHEST_ENCHANT_SCROLL_DROP_CHANCE_MULTIPLIER);
		
		final NpcTemplate chest = template("Chest");
		final DropGroupHolder group = new DropGroupHolder(20);
		group.addDrop(new DropHolder(DropType.DROP, BLESSED, 1, 1, 2));
		group.addDrop(new DropHolder(DropType.DROP, STONE, 1, 1, 8));
		group.addDrop(new DropHolder(DropType.DROP, SCROLL, 1, 1, 30));
		group.addDrop(new DropHolder(DropType.DROP, ORE, 1, 1, 60));
		chest.setDropGroups(new ArrayList<>(List.of(group)));
		chest.addSpoil(new DropHolder(DropType.SPOIL, SCROLL, 1, 1, 2));
		chest.addSpoil(new DropHolder(DropType.SPOIL, ORE, 1, 1, 25));
		
		final NpcTemplate boss = template("RaidBoss");
		final DropGroupHolder prize = new DropGroupHolder(90);
		prize.addDrop(new DropHolder(DropType.DROP, SCROLL, 1, 1, 45));
		prize.addDrop(new DropHolder(DropType.DROP, STONE, 1, 1, 55));
		boss.setDropGroups(new ArrayList<>(List.of(prize)));
		
		for (int above : new int[]
		{
			0,
			10
		})
		{
			compare("chest, killer " + above + " levels above", chest, DropType.DROP, above, 3);
			compare("spoil, killer " + above + " levels above", chest, DropType.SPOIL, above, 1);
			compare("raid boss, killer " + above + " levels above", boss, DropType.DROP, above, 1);
		}
		
		if (_failed > 0)
		{
			throw new AssertionError(_failed + " failed");
		}
		
		System.out.println("OK");
	}
	
	/** The scrolls fall so many times as often, at most at every kill that the level gap allows; the other items as before. */
	private static void compare(String what, NpcTemplate template, DropType type, int above, int times) throws Exception
	{
		RatesConfig.RATE_CHEST_ENCHANT_SCROLL_DROP_CHANCE_MULTIPLIER = 1;
		final Map<Integer, Integer> before = count(template, type, above);
		RatesConfig.RATE_CHEST_ENCHANT_SCROLL_DROP_CHANCE_MULTIPLIER = 3;
		final Map<Integer, Integer> after = count(template, type, above);
		final double most = above == 0 ? KILLS : KILLS * 0.1;
		for (int item : before.keySet())
		{
			final boolean scroll = (item == SCROLL) || (item == BLESSED);
			final double expected = scroll ? Math.min((double) times * before.get(item), most) : before.get(item);
			final double tolerance = 5 * (scroll ? 3 : 1.5) * Math.sqrt(before.get(item));
			final boolean good = Math.abs(after.get(item) - expected) <= tolerance;
			System.out.printf("%s %s, item %d: %.4f%% -> %.4f%%%n", good ? "ok    " : "FAILED", what, item, (100.0 * before.get(item)) / KILLS, (100.0 * after.get(item)) / KILLS);
			if (!good)
			{
				_failed++;
			}
		}
	}
	
	private static Map<Integer, Integer> count(NpcTemplate template, DropType type, int above) throws Exception
	{
		final Mob victim = bare(Mob.class);
		final Killer killer = bare(Killer.class);
		killer._above = above;
		final Map<Integer, Integer> result = new HashMap<>();
		for (int i = 0; i < KILLS; i++)
		{
			final var items = template.calculateDrops(type, victim, killer);
			if (items != null)
			{
				for (ItemHolder item : items)
				{
					result.merge(item.getId(), 1, Integer::sum);
				}
			}
		}
		
		return result;
	}
	
	private static NpcTemplate template(String type) throws Exception
	{
		final NpcTemplate template = bare(NpcTemplate.class);
		final Field field = NpcTemplate.class.getDeclaredField("_type");
		field.setAccessible(true);
		field.set(template, type);
		return template;
	}
	
	/** An object without its constructor: a creature needs the whole server. */
	private static <T> T bare(Class<T> type) throws Exception
	{
		final Field field = sun.misc.Unsafe.class.getDeclaredField("theUnsafe");
		field.setAccessible(true);
		return type.cast(((sun.misc.Unsafe) field.get(null)).allocateInstance(type));
	}
	
	private static class Mob extends Monster
	{
		private Mob()
		{
			super(null);
		}
		
		@Override
		public int getLevel()
		{
			return 30;
		}
		
		@Override
		public boolean isRaid()
		{
			return false;
		}
		
		@Override
		public boolean isChampion()
		{
			return false;
		}
		
		@Override
		public boolean isSeeded()
		{
			return false;
		}
	}
	
	private static class Killer extends Monster
	{
		private int _above;
		
		private Killer()
		{
			super(null);
		}
		
		@Override
		public int getLevel()
		{
			return 30 + _above;
		}
		
		@Override
		public Player asPlayer()
		{
			return null;
		}
	}
}
