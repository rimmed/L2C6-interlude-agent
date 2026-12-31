package org.l2jmobius.commons.network;

/**
 * Who may use the port of the agents, without a server. Compile it against the classes of the server and run it: it ends with an error when a case fails.
 */
public class AgentAccessTest
{
	private static int _failed = 0;
	
	public static void main(String[] args)
	{
		final AgentAccess access = new AgentAccess("127.0.0.0/8, 192.168.1.0/24,10.0.0.7,,nonsense/99");
		check("loopback", access, "127.0.0.1", true);
		check("the local network", access, "192.168.1.133", true);
		check("the network next to it", access, "192.168.2.1", false);
		check("a single address", access, "10.0.0.7", true);
		check("its neighbour", access, "10.0.0.8", false);
		check("the internet", access, "8.8.8.8", false);
		check("no address", access, "", false);
		check("null", access, null, false);
		check("an empty list", new AgentAccess(""), "127.0.0.1", false);
		
		if (_failed > 0)
		{
			throw new AssertionError(_failed + " failed");
		}
		
		System.out.println("OK");
	}
	
	private static void check(String what, AgentAccess access, String address, boolean allowed)
	{
		if (access.isAllowed(address) != allowed)
		{
			_failed++;
			System.out.println("FAILED: " + what);
		}
	}
}
