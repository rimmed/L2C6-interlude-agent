/*
 * This file is part of the L2J Mobius project.
 * 
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 * 
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU
 * General Public License for more details.
 * 
 * You should have received a copy of the GNU General Public License
 * along with this program. If not, see <http://www.gnu.org/licenses/>.
 */
package org.l2jmobius.gameserver.data.xml;

import java.io.File;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Map.Entry;
import java.util.concurrent.ConcurrentHashMap;
import java.util.logging.Logger;

import org.w3c.dom.Document;
import org.w3c.dom.NamedNodeMap;

import org.l2jmobius.commons.util.IXmlReader;
import org.l2jmobius.gameserver.model.StatSet;
import org.l2jmobius.gameserver.model.actor.enums.player.TeleportType;
import org.l2jmobius.gameserver.model.teleporter.TeleportHolder;

/**
 * @author UnAfraid
 */
public class TeleporterData implements IXmlReader
{
	private static final Logger LOGGER = Logger.getLogger(TeleporterData.class.getName());
	
	private final Map<Integer, Map<String, TeleportHolder>> _teleporters = new ConcurrentHashMap<>();
	
	protected TeleporterData()
	{
		load();
	}
	
	@Override
	public void load()
	{
		_teleporters.clear();
		parseDatapackDirectory("data/teleporters", true);
		LOGGER.info(getClass().getSimpleName() + ": Loaded " + _teleporters.size() + " npc teleporters.");
	}
	
	@Override
	public void parseDocument(Document document, File file)
	{
		forEach(document, "list", list -> forEach(list, "npc", npc ->
		{
			final Map<String, TeleportHolder> teleList = new HashMap<>();
			
			// Parse npc node child
			final int npcId = parseInteger(npc.getAttributes(), "id");
			final List<Integer> npcIds = new ArrayList<>();
			npcIds.add(npcId);
			forEach(npc, node ->
			{
				switch (node.getNodeName())
				{
					case "teleport":
					{
						final NamedNodeMap nodeAttrs = node.getAttributes();
						
						// Parse attributes
						final TeleportType type = parseEnum(nodeAttrs, TeleportType.class, "type");
						final String name = parseString(nodeAttrs, "name", type.name());
						
						// Parse locations
						final TeleportHolder holder = new TeleportHolder(name, type);
						forEach(node, "location", location -> holder.registerLocation(new StatSet(parseAttributes(location))));
						
						// Register holder
						if (teleList.putIfAbsent(name, holder) != null)
						{
							LOGGER.warning("Duplicate teleport list (" + name + ") has been found for NPC: " + npcId);
						}
						break;
					}
					case "npcs":
					{
						forEach(node, "npc", npcNode ->
						{
							npcIds.add(parseInteger(npcNode.getAttributes(), "id"));
						});
						break;
					}
				}
			});
			// After all of the npc's lists are read: the npcs node may stand before some of them.
			for (int id : npcIds)
			{
				registerTeleportList(id, teleList, file);
			}
		}));
	}
	
	/**
	 * Retrieves the total count of teleporters registered in the data.
	 * @return the number of teleporters available
	 */
	public int getTeleporterCount()
	{
		return _teleporters.size();
	}
	
	/**
	 * Registers teleport data for a specific NPC to the global teleporter list.
	 * <p>
	 * The lists of an NPC described in several files are merged (e.g. Karin's floors of the Ivory Tower in others/IvoryTower and her old OTHER list in others): replacing them made the NORMAL list of the first file disappear. A list name found twice keeps the first one read and is logged.
	 * </p>
	 * @param npcId the template ID of the teleporter NPC
	 * @param teleList a map of teleport data associated with the NPC
	 * @param file the file the lists were read from
	 */
	private void registerTeleportList(int npcId, Map<String, TeleportHolder> teleList, File file)
	{
		final Map<String, TeleportHolder> lists = _teleporters.computeIfAbsent(npcId, k -> new ConcurrentHashMap<>());
		for (Entry<String, TeleportHolder> entry : teleList.entrySet())
		{
			if (lists.putIfAbsent(entry.getKey(), entry.getValue()) != null)
			{
				LOGGER.warning("Duplicate teleport list (" + entry.getKey() + ") for NPC " + npcId + " in " + file.getName() + ": the first one read is kept.");
			}
		}
	}
	
	/**
	 * Retrieves the teleport data associated with a specified NPC and list name.
	 * <p>
	 * This method searches for the teleport list by {@code npcId} and {@code listName}. If found, the corresponding {@link TeleportHolder} is returned; otherwise, {@code null} is returned.
	 * </p>
	 * @param npcId the template ID of the teleporter NPC
	 * @param listName the name of the teleport list
	 * @return the {@link TeleportHolder} for the specified NPC and list name, or {@code null} if not found
	 */
	public TeleportHolder getHolder(int npcId, String listName)
	{
		return _teleporters.getOrDefault(npcId, Collections.emptyMap()).get(listName);
	}
	
	public static TeleporterData getInstance()
	{
		return SingletonHolder.INSTANCE;
	}
	
	private static class SingletonHolder
	{
		protected static final TeleporterData INSTANCE = new TeleporterData();
	}
}
