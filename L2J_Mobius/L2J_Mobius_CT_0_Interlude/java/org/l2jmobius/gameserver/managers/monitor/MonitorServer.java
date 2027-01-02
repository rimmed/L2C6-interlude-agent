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
import java.util.zip.GZIPOutputStream;

import org.l2jmobius.commons.threads.ThreadPool;
import org.l2jmobius.gameserver.config.custom.WorldMapConfig;
import org.l2jmobius.gameserver.model.World;
import org.l2jmobius.gameserver.model.actor.Player;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;

/**
 * Read-only JSON about the online characters for the dashboard and the site on the LAN (see {@code config/Custom/WorldMap.ini}).<br>
 * {@code GET /worldmap/players}: everybody in short ({@link WorldSnapshot}). A scheduled task builds it every {@code WorldMapInterval} ms and keeps the bytes, plain and gzipped, so a request never walks the world.<br>
 * {@code GET /worldmap/players/<objectId>}: one character in full ({@link PlayerDetail}), built on request; 404 when it is not online.<br>
 * A request from an address outside {@code WorldMapAllowedIps} gets 403, one without {@code Authorization: Bearer <WorldMapToken>} gets 401 (compared in constant time). Refusals are logged at most once a minute per address.<br>
 * Account names and IP addresses are never exported; GMs and invisible characters are left out unless {@code WorldMapShowGMs}.
 * @author Mobius
 */
public class MonitorServer
{
	private static final Logger LOGGER = Logger.getLogger(MonitorServer.class.getName());
	
	private static final String PATH = "/worldmap/players";
	/** Milliseconds between two log lines about refused requests from one address. */
	private static final long REFUSAL_LOG_INTERVAL = 60000;
	
	private final Map<String, Long> _lastRefusalLog = new ConcurrentHashMap<>();
	private volatile byte[] _json = "{\"time\":0,\"players\":[]}".getBytes(StandardCharsets.UTF_8);
	private volatile byte[] _gzip = gzip(_json);
	private byte[] _tokenDigest;
	
	protected MonitorServer()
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
			final Thread thread = new Thread(runnable, "MonitorServer");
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
			final String encodings = exchange.getRequestHeaders().getFirst("Accept-Encoding");
			final boolean gzip = (encodings != null) && encodings.contains("gzip");
			final String path = exchange.getRequestURI().getPath();
			if (PATH.equals(path))
			{
				send(exchange, 200, "application/json", gzip ? _gzip : _json, gzip);
				return;
			}
			final Player player = find(path);
			if (player == null)
			{
				send(exchange, 404, "text/plain", "not found\n".getBytes(StandardCharsets.UTF_8), false);
				return;
			}
			final byte[] json = PlayerDetail.build(player).getBytes(StandardCharsets.UTF_8);
			send(exchange, 200, "application/json", gzip ? gzip(json) : json, gzip);
		}
		catch (RuntimeException e)
		{
			LOGGER.log(Level.WARNING, getClass().getSimpleName() + ": " + exchange.getRequestURI().getPath() + " failed.", e);
			if (exchange.getResponseCode() == -1)
			{
				send(exchange, 500, "text/plain", "failed\n".getBytes(StandardCharsets.UTF_8), false);
			}
		}
		finally
		{
			exchange.close();
		}
	}
	
	private static Player find(String path)
	{
		if (!path.startsWith(PATH + "/") || !path.substring(PATH.length() + 1).matches("[0-9]{1,10}"))
		{
			return null;
		}
		final long objectId = Long.parseLong(path.substring(PATH.length() + 1));
		final Player player = objectId > Integer.MAX_VALUE ? null : World.getInstance().getPlayer((int) objectId);
		return (player != null) && WorldSnapshot.isShown(player) ? player : null;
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
			final byte[] json = WorldSnapshot.build().getBytes(StandardCharsets.UTF_8);
			_gzip = gzip(json);
			_json = json;
		}
		catch (Exception e)
		{
			LOGGER.log(Level.WARNING, getClass().getSimpleName() + ": Snapshot failed.", e);
		}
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
	
	public static MonitorServer getInstance()
	{
		return SingletonHolder.INSTANCE;
	}
	
	private static class SingletonHolder
	{
		protected static final MonitorServer INSTANCE = new MonitorServer();
	}
}
