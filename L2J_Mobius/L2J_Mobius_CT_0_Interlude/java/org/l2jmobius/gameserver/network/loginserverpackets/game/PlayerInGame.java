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
package org.l2jmobius.gameserver.network.loginserverpackets.game;

import java.util.Collections;
import java.util.Map;
import java.util.Map.Entry;

import org.l2jmobius.commons.network.base.BaseWritablePacket;

/**
 * Announces to the login server the players currently connected on this game server.<br>
 * Supports a single player or a list of players.
 * <ul>
 * <li>Opcode: 0x02.</li>
 * <li>Payload: count (short) + N * (name (String) + agent (boolean)).</li>
 * <li>Depends on {@code BaseWritablePacket.write*} methods.</li>
 * </ul>
 * @author BazookaRpm
 */
public class PlayerInGame extends BaseWritablePacket
{
	// Opcode.
	private static final int OPCODE = 0x02;
	
	// Data.
	private final Map<String, Boolean> _players;
	
	/**
	 * Single-player constructor.
	 * @param player account name
	 * @param agent whether it plays through the port of the agents
	 */
	public PlayerInGame(String player, boolean agent)
	{
		this(Map.of((player != null) ? player : "", agent));
	}
	
	/**
	 * Multi-player constructor.
	 * @param players account name -> whether it is an agent
	 */
	public PlayerInGame(Map<String, Boolean> players)
	{
		_players = (players != null) ? players : Collections.emptyMap();
	}
	
	/**
	 * Serializes opcode, count and all player names.
	 */
	@Override
	public void write()
	{
		writeByte(OPCODE);
		writeShort(_players.size());
		for (Entry<String, Boolean> player : _players.entrySet())
		{
			writeString(player.getKey());
			writeBoolean(player.getValue());
		}
	}
}
