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
package org.l2jmobius.gameserver.config.custom;

import java.util.HashSet;
import java.util.Set;
import java.util.regex.Pattern;

import org.l2jmobius.commons.util.ConfigReader;

/**
 * This class loads the world map exporter configuration (a read-only JSON snapshot of the online characters for a LAN dashboard).
 * @author Mobius
 */
public class WorldMapConfig
{
	// File
	private static final String WORLD_MAP_CONFIG_FILE = "./config/Custom/WorldMap.ini";
	
	// Constants
	public static boolean WORLD_MAP_ENABLED;
	public static String WORLD_MAP_BIND_ADDRESS;
	public static int WORLD_MAP_PORT;
	public static String WORLD_MAP_TOKEN;
	public static Set<String> WORLD_MAP_ALLOWED_IPS;
	public static int WORLD_MAP_INTERVAL;
	public static boolean WORLD_MAP_SHOW_GMS;
	public static Pattern WORLD_MAP_AGENT_ACCOUNT_PATTERN;
	public static Pattern WORLD_MAP_RL_ACCOUNT_PATTERN;
	
	public static void load()
	{
		final ConfigReader config = new ConfigReader(WORLD_MAP_CONFIG_FILE);
		WORLD_MAP_ENABLED = config.getBoolean("WorldMapEnabled", false);
		WORLD_MAP_BIND_ADDRESS = config.getString("WorldMapBindAddress", "127.0.0.1").trim();
		WORLD_MAP_PORT = config.getInt("WorldMapPort", 8060);
		WORLD_MAP_TOKEN = config.getString("WorldMapToken", "").trim();
		WORLD_MAP_ALLOWED_IPS = new HashSet<>();
		for (String ip : config.getString("WorldMapAllowedIps", "").split(","))
		{
			if (!ip.isBlank())
			{
				WORLD_MAP_ALLOWED_IPS.add(ip.trim());
			}
		}
		WORLD_MAP_INTERVAL = Math.max(250, config.getInt("WorldMapInterval", 1000));
		WORLD_MAP_SHOW_GMS = config.getBoolean("WorldMapShowGMs", false);
		WORLD_MAP_AGENT_ACCOUNT_PATTERN = Pattern.compile(config.getString("WorldMapAgentAccountPattern", "ai.*"));
		final String rlPattern = config.getString("WorldMapRLAccountPattern", "").trim();
		WORLD_MAP_RL_ACCOUNT_PATTERN = rlPattern.isEmpty() ? null : Pattern.compile(rlPattern);
	}
}
