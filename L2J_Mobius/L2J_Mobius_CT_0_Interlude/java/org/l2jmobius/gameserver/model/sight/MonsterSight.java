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
package org.l2jmobius.gameserver.model.sight;

import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;

import org.l2jmobius.gameserver.ai.CreatureAI;
import org.l2jmobius.gameserver.ai.Intention;
import org.l2jmobius.gameserver.config.GeneralConfig;
import org.l2jmobius.gameserver.model.World;
import org.l2jmobius.gameserver.model.WorldObject;
import org.l2jmobius.gameserver.model.actor.Player;
import org.l2jmobius.gameserver.model.actor.instance.Monster;
import org.l2jmobius.gameserver.network.serverpackets.DeleteObject;

/**
 * Which monsters the client of a player is told about. A monster behind a floor or under the ground stays hidden, otherwise the client plays the sounds of a dungeon on the field above it.<br>
 * The world regions only separate heights in steps of {@link World#Z_REGION_SIZE}; the levels of the geodata decide here.
 */
public class MonsterSight
{
	/** The upper one counts as standing on the ceiling of the lower one from this far below it. */
	private static final int CEILING_MARGIN = 50;
	/** How much further things must change before a monster appears or vanishes again. */
	private static final int HYSTERESIS = 100;
	
	private final Player _player;
	private final Ceiling _ceiling;
	private final Displacement _displacement = new Displacement();
	/** Object ids of the monsters the client knows. */
	private final Set<Integer> _shown = ConcurrentHashMap.newKeySet();
	
	public MonsterSight(Player player)
	{
		_player = player;
		_ceiling = new Ceiling(player);
	}
	
	/**
	 * @param monster the monster
	 * @return {@code true} if packets about the monster may go to the player
	 */
	public boolean canSee(Monster monster)
	{
		return !GeneralConfig.MONSTER_SIGHT_BY_FLOORS || _shown.contains(monster.getObjectId()) || !isSeparated(monster, false);
	}
	
	/**
	 * The client has been told about the monster.
	 * @param monster the monster
	 */
	public void onShown(Monster monster)
	{
		if (GeneralConfig.MONSTER_SIGHT_BY_FLOORS)
		{
			_shown.add(monster.getObjectId());
		}
	}
	
	/**
	 * The client has been told that the object is gone.
	 * @param object the object
	 */
	public void forget(WorldObject object)
	{
		_shown.remove(object.getObjectId());
	}
	
	/**
	 * The player has moved: look at all monsters around again, if it was far enough.
	 */
	public void onMoved()
	{
		if (GeneralConfig.MONSTER_SIGHT_BY_FLOORS && _displacement.check(_player))
		{
			World.getInstance().forEachVisibleObject(_player, Monster.class, this::refresh);
		}
	}
	
	/**
	 * Shows the monster to the client or takes it away, if that has changed.
	 * @param monster the monster
	 */
	public void refresh(Monster monster)
	{
		if (!GeneralConfig.MONSTER_SIGHT_BY_FLOORS || !monster.isSpawned())
		{
			return;
		}
		
		final boolean shown = _shown.contains(monster.getObjectId());
		if (isSeparated(monster, shown))
		{
			if (_shown.remove(monster.getObjectId()))
			{
				_player.sendPacket(new DeleteObject(monster));
			}
		}
		else if (!shown && monster.isVisibleFor(_player))
		{
			monster.sendInfo(_player);
			
			final CreatureAI ai = monster.getAI();
			if (ai != null)
			{
				ai.describeStateToPlayer(_player);
				if (ai.getIntention() == Intention.IDLE)
				{
					ai.setIntention(Intention.ACTIVE);
				}
			}
		}
	}
	
	private boolean isSeparated(Monster monster, boolean shown)
	{
		final int playerZ = _player.getZ();
		final int monsterZ = monster.getZ();
		if ((Math.abs(playerZ - monsterZ) < GeneralConfig.MONSTER_SIGHT_MIN_HEIGHT) || monster.isRaid() || isFighting(monster))
		{
			return false;
		}
		
		final int playerCeiling = _ceiling.getHeight();
		final int monsterCeiling = monster.getCeiling().getHeight();
		return playerZ > monsterZ ? isSeparated(monsterZ, monsterCeiling, playerZ, playerCeiling, shown) : isSeparated(playerZ, playerCeiling, monsterZ, monsterCeiling, shown);
	}
	
	/**
	 * @param lowerZ the height of the lower one of the two
	 * @param lowerCeiling the ceiling over it
	 * @param upperZ the height of the upper one
	 * @param upperCeiling the ceiling over it
	 * @param shown {@code true} if the client knows the monster now
	 * @return {@code true} if a floor or the ground lies between the two
	 */
	static boolean isSeparated(int lowerZ, int lowerCeiling, int upperZ, int upperCeiling, boolean shown)
	{
		if (((upperZ - lowerZ) < (GeneralConfig.MONSTER_SIGHT_MIN_HEIGHT + (shown ? HYSTERESIS : 0))) || (lowerCeiling == Ceiling.NONE))
		{
			return false;
		}
		
		// Under a hill the ground over a dungeon may be higher than a player on the slope: one under the open sky is outside all the same.
		return (upperCeiling == Ceiling.NONE) || (upperZ >= (lowerCeiling - CEILING_MARGIN - (shown ? 0 : HYSTERESIS)));
	}
	
	private boolean isFighting(Monster monster)
	{
		if (_player.getTarget() == monster)
		{
			return true;
		}
		
		final WorldObject target = monster.getTarget();
		return (target != null) && ((target == _player) || (target == _player.getSummon()));
	}
}
