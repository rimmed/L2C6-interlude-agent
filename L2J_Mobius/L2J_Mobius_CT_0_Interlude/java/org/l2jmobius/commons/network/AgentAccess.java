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
package org.l2jmobius.commons.network;

import java.net.InetAddress;
import java.net.UnknownHostException;
import java.util.ArrayList;
import java.util.List;
import java.util.function.Function;
import java.util.logging.Logger;

import org.l2jmobius.commons.util.Subnet;

/**
 * The addresses that may use the port of the agents. The port skips checks that hold for people, so nobody else may come through it.
 */
public class AgentAccess
{
	private static final Logger LOGGER = Logger.getLogger(AgentAccess.class.getName());
	
	private final List<Subnet> _subnets = new ArrayList<>();
	
	/**
	 * @param networks comma separated addresses or networks (192.168.1.0/24); an empty list refuses everyone
	 */
	public AgentAccess(String networks)
	{
		for (String network : networks.split(","))
		{
			final String text = network.trim();
			if (text.isEmpty())
			{
				continue;
			}
			
			try
			{
				_subnets.add(new Subnet(text));
			}
			catch (UnknownHostException | IllegalArgumentException e)
			{
				LOGGER.warning(getClass().getSimpleName() + ": Skipped the wrong network " + text + ".");
			}
		}
	}
	
	public boolean isAllowed(String address)
	{
		// An empty text would mean the loopback address.
		if ((address == null) || address.isEmpty())
		{
			return false;
		}
		
		try
		{
			final byte[] bytes = InetAddress.getByName(address).getAddress();
			return _subnets.stream().anyMatch(subnet -> subnet.isInSubnet(bytes));
		}
		catch (UnknownHostException e)
		{
			return false;
		}
	}
	
	/**
	 * @param <T> the type of the client
	 * @param factory makes the client of a connection
	 * @return the same factory for allowed addresses only: {@link ConnectionManager} closes the connection of the others
	 */
	public <T extends Client<Connection<T>>> Function<Connection<T>, T> guard(Function<Connection<T>, T> factory)
	{
		return connection ->
		{
			final String address = connection.getRemoteAddress();
			if (!isAllowed(address))
			{
				LOGGER.warning(getClass().getSimpleName() + ": Refused " + address + " on the port of the agents.");
				throw new SecurityException("Not an address of the agents: " + address);
			}
			
			return factory.apply(connection);
		};
	}
}
