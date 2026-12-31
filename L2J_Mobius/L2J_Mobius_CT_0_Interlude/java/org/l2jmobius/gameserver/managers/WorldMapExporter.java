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
package org.l2jmobius.gameserver.managers;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.logging.Level;
import java.util.logging.Logger;
import java.util.regex.Pattern;
import java.util.zip.GZIPOutputStream;

import org.l2jmobius.commons.threads.ThreadPool;
import org.l2jmobius.gameserver.config.custom.RLAgentEnvironmentConfig;
import org.l2jmobius.gameserver.config.custom.WorldMapConfig;
import org.l2jmobius.gameserver.model.World;
import org.l2jmobius.gameserver.model.WorldObject;
import org.l2jmobius.gameserver.model.actor.Player;
import org.l2jmobius.gameserver.model.actor.Summon;
import org.l2jmobius.gameserver.taskmanagers.AttackStanceTaskManager;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;

/**
 * Read-only JSON snapshot of the online characters for a dashboard on the LAN (see {@code config/Custom/WorldMap.ini}).<br>
 * A scheduled task walks the players every {@code WorldMapInterval} ms and keeps the finished JSON (plain and gzipped); the HTTP handler only sends those bytes, so a request never walks the world.<br>
 * Only {@code GET /worldmap/players} exists. A request from an address outside {@code WorldMapAllowedIps} gets 403, one without {@code Authorization: Bearer <WorldMapToken>} gets 401 (compared in constant time). Refusals are logged at most once a minute per address.<br>
 * Account names, IP addresses and inventories are never exported; GMs and invisible characters are left out unless {@code WorldMapShowGMs}.
 * @author Mobius
 */
public class WorldMapExporter
{
	private static final Logger LOGGER = Logger.getLogger(WorldMapExporter.class.getName());
	
	private static final String PATH = "/worldmap/players";
	/** Milliseconds between two log lines about refused requests from one address. */
	private static final long REFUSAL_LOG_INTERVAL = 60000;
	
	private final Map<String, Long> _lastRefusalLog = new ConcurrentHashMap<>();
	private volatile byte[] _json = "{\"time\":0,\"players\":[]}".getBytes(StandardCharsets.UTF_8);
	private volatile byte[] _gzip = gzip(_json);
	private byte[] _tokenDigest;
	
	protected WorldMapExporter()
	{
		if (!WorldMapConfig.WORLD_MAP_ENABLED)
		{
			return;
		}
		if (WorldMapConfig.WORLD_MAP_TOKEN.isEmpty())
		{
			LOGGER.warning(getClass().getSimpleName() + ": WorldMapToken is empty, the exporter stays off.");
			return;
		}
		if (WorldMapConfig.WORLD_MAP_ALLOWED_IPS.isEmpty())
		{
			LOGGER.warning(getClass().getSimpleName() + ": WorldMapAllowedIps is empty, every request will be refused.");
		}
		_tokenDigest = sha256(WorldMapConfig.WORLD_MAP_TOKEN);
		
		final HttpServer server;
		try
		{
			server = HttpServer.create(new InetSocketAddress(InetAddress.getByName(WorldMapConfig.WORLD_MAP_BIND_ADDRESS), WorldMapConfig.WORLD_MAP_PORT), 16);
		}
		catch (IOException e)
		{
			LOGGER.log(Level.WARNING, getClass().getSimpleName() + ": Could not listen on " + WorldMapConfig.WORLD_MAP_BIND_ADDRESS + ":" + WorldMapConfig.WORLD_MAP_PORT, e);
			return;
		}
		final ExecutorService executor = Executors.newFixedThreadPool(2, runnable ->
		{
			final Thread thread = new Thread(runnable, "WorldMapExporter");
			thread.setDaemon(true);
			return thread;
		});
		server.setExecutor(executor);
		server.createContext("/", this::handle);
		server.start();
		
		ThreadPool.scheduleAtFixedRate(this::snapshot, WorldMapConfig.WORLD_MAP_INTERVAL, WorldMapConfig.WORLD_MAP_INTERVAL);
		LOGGER.info(getClass().getSimpleName() + ": Listening on " + WorldMapConfig.WORLD_MAP_BIND_ADDRESS + ":" + WorldMapConfig.WORLD_MAP_PORT + PATH + ", snapshot every " + WorldMapConfig.WORLD_MAP_INTERVAL + " ms.");
	}
	
	private void handle(HttpExchange exchange) throws IOException
	{
		try
		{
			final String ip = exchange.getRemoteAddress().getAddress().getHostAddress();
			if (!WorldMapConfig.WORLD_MAP_ALLOWED_IPS.contains(ip))
			{
				refuse(exchange, 403, ip);
				return;
			}
			final String authorization = exchange.getRequestHeaders().getFirst("Authorization");
			final String token = (authorization != null) && authorization.startsWith("Bearer ") ? authorization.substring(7).trim() : "";
			if (!MessageDigest.isEqual(_tokenDigest, sha256(token)))
			{
				refuse(exchange, 401, ip);
				return;
			}
			if (!"GET".equals(exchange.getRequestMethod()))
			{
				send(exchange, 405, "text/plain", "method not allowed\n".getBytes(StandardCharsets.UTF_8), false);
				return;
			}
			if (!PATH.equals(exchange.getRequestURI().getPath()))
			{
				send(exchange, 404, "text/plain", "not found\n".getBytes(StandardCharsets.UTF_8), false);
				return;
			}
			final String encodings = exchange.getRequestHeaders().getFirst("Accept-Encoding");
			final boolean gzip = (encodings != null) && encodings.contains("gzip");
			send(exchange, 200, "application/json", gzip ? _gzip : _json, gzip);
		}
		finally
		{
			exchange.close();
		}
	}
	
	private void refuse(HttpExchange exchange, int code, String ip) throws IOException
	{
		final long now = System.currentTimeMillis();
		final Long last = _lastRefusalLog.get(ip);
		if ((last == null) || ((now - last) >= REFUSAL_LOG_INTERVAL))
		{
			_lastRefusalLog.put(ip, now);
			LOGGER.warning(getClass().getSimpleName() + ": Refused (" + code + ") a request from " + ip + ".");
		}
		if (code == 401)
		{
			exchange.getResponseHeaders().set("WWW-Authenticate", "Bearer");
		}
		send(exchange, code, "text/plain", (code == 401 ? "unauthorized\n" : "forbidden\n").getBytes(StandardCharsets.UTF_8), false);
	}
	
	private static void send(HttpExchange exchange, int code, String type, byte[] body, boolean gzip) throws IOException
	{
		exchange.getResponseHeaders().set("Content-Type", type);
		exchange.getResponseHeaders().set("Cache-Control", "no-store");
		if (gzip)
		{
			exchange.getResponseHeaders().set("Content-Encoding", "gzip");
		}
		exchange.sendResponseHeaders(code, body.length);
		try (OutputStream out = exchange.getResponseBody())
		{
			out.write(body);
		}
	}
	
	/**
	 * Builds the JSON of the online characters and keeps it for the requests.
	 */
	private void snapshot()
	{
		try
		{
			final Pattern rlPattern = WorldMapConfig.WORLD_MAP_RL_ACCOUNT_PATTERN != null ? WorldMapConfig.WORLD_MAP_RL_ACCOUNT_PATTERN : RLAgentEnvironmentConfig.RL_AGENT_ACCOUNT_PATTERN;
			final StringBuilder sb = new StringBuilder(64 + (World.getInstance().getPlayers().size() * 320));
			sb.append("{\"time\":").append(System.currentTimeMillis()).append(",\"players\":[");
			boolean first = true;
			for (Player player : World.getInstance().getPlayers())
			{
				if (!player.isOnline() || (!WorldMapConfig.WORLD_MAP_SHOW_GMS && (player.isGM() || player.isInvisible())))
				{
					continue;
				}
				final String account = player.getAccountName();
				final String group;
				if (player.isAgent() || ((account != null) && WorldMapConfig.WORLD_MAP_AGENT_ACCOUNT_PATTERN.matcher(account).matches()))
				{
					group = "agent";
				}
				else if ((account != null) && (rlPattern != null) && rlPattern.matcher(account).matches())
				{
					group = "rl";
				}
				else
				{
					group = "player";
				}
				
				if (!first)
				{
					sb.append(',');
				}
				first = false;
				sb.append("{\"objectId\":").append(player.getObjectId());
				sb.append(",\"name\":");
				appendString(sb, player.getName());
				sb.append(",\"classId\":").append(player.getPlayerClass().getId());
				sb.append(",\"level\":").append(player.getLevel());
				sb.append(",\"race\":\"").append(player.getRace().name()).append('"');
				sb.append(",\"x\":").append(player.getX());
				sb.append(",\"y\":").append(player.getY());
				sb.append(",\"z\":").append(player.getZ());
				sb.append(",\"heading\":").append(player.getHeading());
				sb.append(",\"hp\":").append((int) player.getCurrentHp());
				sb.append(",\"maxHp\":").append(player.getMaxHp());
				sb.append(",\"mp\":").append((int) player.getCurrentMp());
				sb.append(",\"maxMp\":").append(player.getMaxMp());
				sb.append(",\"dead\":").append(player.isDead());
				sb.append(",\"inCombat\":").append(player.isInCombat() || AttackStanceTaskManager.getInstance().hasAttackStanceTask(player));
				sb.append(",\"sitting\":").append(player.isSitting());
				sb.append(",\"pvpFlag\":").append(player.getPvpFlag());
				sb.append(",\"karma\":").append(player.getKarma());
				sb.append(",\"group\":\"").append(group).append('"');
				final WorldObject target = player.getTarget();
				if (target != null)
				{
					sb.append(",\"targetId\":").append(target.getObjectId());
				}
				final Summon summon = player.getSummon();
				if (summon != null)
				{
					sb.append(",\"summon\":{\"npcId\":").append(summon.getId()).append(",\"x\":").append(summon.getX()).append(",\"y\":").append(summon.getY()).append('}');
				}
				sb.append('}');
			}
			sb.append("]}");
			final byte[] json = sb.toString().getBytes(StandardCharsets.UTF_8);
			_gzip = gzip(json);
			_json = json;
		}
		catch (Exception e)
		{
			LOGGER.log(Level.WARNING, getClass().getSimpleName() + ": Snapshot failed.", e);
		}
	}
	
	private static void appendString(StringBuilder sb, String value)
	{
		sb.append('"');
		if (value != null)
		{
			for (int i = 0; i < value.length(); i++)
			{
				final char c = value.charAt(i);
				switch (c)
				{
					case '"':
					{
						sb.append("\\\"");
						break;
					}
					case '\\':
					{
						sb.append("\\\\");
						break;
					}
					default:
					{
						if (c < 0x20)
						{
							sb.append(String.format("\\u%04x", (int) c));
						}
						else
						{
							sb.append(c);
						}
						break;
					}
				}
			}
		}
		sb.append('"');
	}
	
	private static byte[] gzip(byte[] data)
	{
		final ByteArrayOutputStream bytes = new ByteArrayOutputStream(Math.max(64, data.length / 4));
		try (GZIPOutputStream out = new GZIPOutputStream(bytes))
		{
			out.write(data);
		}
		catch (IOException e)
		{
			throw new IllegalStateException(e);
		}
		return bytes.toByteArray();
	}
	
	private static byte[] sha256(String value)
	{
		try
		{
			return MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8));
		}
		catch (NoSuchAlgorithmException e)
		{
			throw new IllegalStateException(e);
		}
	}
	
	public static WorldMapExporter getInstance()
	{
		return SingletonHolder.INSTANCE;
	}
	
	private static class SingletonHolder
	{
		protected static final WorldMapExporter INSTANCE = new WorldMapExporter();
	}
}
