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

import java.util.ArrayList;
import java.util.List;
import java.util.Queue;

import org.l2jmobius.gameserver.data.holders.SellBuffHolder;
import org.l2jmobius.gameserver.model.WorldObject;
import org.l2jmobius.gameserver.model.actor.Player;
import org.l2jmobius.gameserver.model.actor.holders.creature.EffectList;
import org.l2jmobius.gameserver.model.groups.Party;
import org.l2jmobius.gameserver.model.item.instance.Item;
import org.l2jmobius.gameserver.model.item.recipe.ManufactureItem;
import org.l2jmobius.gameserver.model.skill.BuffInfo;
import org.l2jmobius.gameserver.network.holders.TradeItem;
import org.l2jmobius.gameserver.network.holders.TradeList;

/**
 * What the card of one character shows beyond the snapshot: stats, effects, party, things, store.<br>
 * It is built on request in a thread of the monitor and only reads.
 * @author Mobius
 */
class PlayerDetail
{
	private PlayerDetail()
	{
	}
	
	static String build(Player player)
	{
		final JsonText json = new JsonText(8192);
		json.open('{').put("time", System.currentTimeMillis()).put("objectId", player.getObjectId());
		json.put("exp", player.getExp()).put("sp", player.getSp());
		json.put("load", player.getCurrentLoad()).put("maxLoad", player.getMaxLoad());
		json.put("slots", player.getInventoryLimit()).put("charges", player.getCharges());
		stats(json, player);
		effects(json, player);
		party(json, player);
		final WorldObject target = player.getTarget();
		if (target != null)
		{
			json.key("target").open('{').put("id", target.getObjectId()).put("name", target.getName()).close('}');
		}
		json.key("items").open('[');
		for (Item item : player.getInventory().getItems())
		{
			item(json, item);
		}
		json.close(']');
		store(json, player);
		return json.close('}').toString();
	}
	
	private static void stats(JsonText json, Player player)
	{
		json.key("stats").open('{');
		json.put("pAtk", (long) player.getPAtk(null)).put("mAtk", (long) player.getMAtk(null, null));
		json.put("pDef", (long) player.getPDef(null)).put("mDef", (long) player.getMDef(null, null));
		json.put("pAtkSpd", (long) player.getPAtkSpd()).put("mAtkSpd", player.getMAtkSpd());
		json.put("accuracy", player.getAccuracy()).put("evasion", player.getEvasionRate(null));
		json.put("critical", player.getCriticalHit(null, null)).put("speed", (long) player.getMoveSpeed());
		json.put("str", player.getSTR()).put("dex", player.getDEX()).put("con", player.getCON());
		json.put("int", player.getINT()).put("wit", player.getWIT()).put("men", player.getMEN());
		json.close('}');
	}
	
	private static void effects(JsonText json, Player player)
	{
		final EffectList effects = player.getEffectList();
		json.key("effects").open('[');
		effects(json, "buff", effects.getBuffs());
		effects(json, "dance", effects.getDances());
		effects(json, "toggle", effects.getToggles());
		effects(json, "debuff", effects.getDebuffs());
		json.close(']');
	}
	
	private static void effects(JsonText json, String kind, Queue<BuffInfo> effects)
	{
		for (BuffInfo info : effects)
		{
			json.open('{').put("kind", kind).put("skill", info.getSkill().getId()).put("level", info.getSkill().getLevel());
			if (info.getAbnormalTime() > 0)
			{
				json.put("left", Math.max(0, info.getTime()));
			}
			json.close('}');
		}
	}
	
	private static void party(JsonText json, Player player)
	{
		final Party party = player.getParty();
		if (party == null)
		{
			return;
		}
		json.key("party").open('{').put("leader", WorldSnapshot.leader(party)).put("loot", party.getDistributionType().name());
		json.put("channel", party.isInCommandChannel());
		json.key("members").open('[');
		for (Player member : party.getMembers())
		{
			json.open('{').put("id", member.getObjectId()).put("name", member.getName()).put("classId", member.getPlayerClass().getId()).put("level", member.getLevel());
			json.put("hp", (int) member.getCurrentHp()).put("maxHp", member.getMaxHp()).put("dead", member.isDead()).close('}');
		}
		json.close(']').close('}');
	}
	
	private static void item(JsonText json, Item item)
	{
		json.open('{').put("object", item.getObjectId()).put("item", item.getId()).put("count", item.getCount()).put("enchant", item.getEnchantLevel());
		json.put("loc", item.getItemLocation().name()).put("slot", item.getLocationSlot());
		if (item.getAugmentation() != null)
		{
			json.put("augment", item.getAugmentation().getAugmentationId());
		}
		if (item.isShadowItem())
		{
			json.put("mana", item.getMana());
		}
		json.close('}');
	}
	
	private static void store(JsonText json, Player player)
	{
		final String kind = WorldSnapshot.store(player);
		if (kind == null)
		{
			return;
		}
		json.key("store").open('{').put("kind", kind);
		final List<long[]> goods = new ArrayList<>(); // item or recipe or skill, enchant, count, price
		String title = player.getStoreName();
		switch (kind)
		{
			case "sell":
			case "buy":
			{
				final TradeList list = kind.equals("sell") ? player.getSellList() : player.getBuyList();
				title = list.getTitle();
				for (TradeItem i : list.getItems())
				{
					goods.add(new long[]
					{
						i.getItem().getId(),
						i.getEnchant(),
						i.getCount(),
						i.getPrice()
					});
				}
				break;
			}
			case "craft":
			{
				for (ManufactureItem i : player.getManufactureItems().values().toArray(new ManufactureItem[0]))
				{
					goods.add(new long[]
					{
						i.getRecipeId(),
						0,
						0,
						i.getCost()
					});
				}
				break;
			}
			default:
			{
				title = player.getSellList().getTitle();
				for (SellBuffHolder i : player.getSellingBuffs().toArray(new SellBuffHolder[0]))
				{
					goods.add(new long[]
					{
						i.getSkillId(),
						0,
						0,
						i.getPrice()
					});
				}
				break;
			}
		}
		json.put("title", title).key("goods").open('[');
		for (long[] good : goods)
		{
			json.open('[');
			for (long value : good)
			{
				json.value(value);
			}
			json.close(']');
		}
		json.close(']').close('}');
	}
}
