package org.l2jmobius.gameserver.model.sight;

import org.l2jmobius.gameserver.config.GeneralConfig;

/**
 * The rule of {@link MonsterSight}, without a server. Compile it against the classes of the game server and run it: it ends with an error when a case fails.
 */
public class MonsterSightTest
{
	private static final int OPEN = Ceiling.NONE;
	private static int _failed = 0;
	
	public static void main(String[] args)
	{
		GeneralConfig.MONSTER_SIGHT_MIN_HEIGHT = 500;
		
		// What, lower z, its ceiling, upper z, its ceiling, shown before, hidden now.
		check("catacomb under a field", -4976, -2968, -2968, OPEN, false, true);
		check("catacomb under a hill, player on the slope", -4976, -2400, -2968, OPEN, false, true);
		check("same dungeon, two halls", -4976, -2968, -4300, -2968, false, false);
		check("crater under the open sky", -4976, OPEN, -2968, OPEN, false, false);
		check("crater seen from a cave in its wall", -4976, OPEN, -2968, -2500, false, false);
		check("next storey of a tower", 896, 1900, 1912, 2900, false, true);
		check("storey after next", 896, 1900, 2920, 3900, false, true);
		check("open hall over several storeys", 896, 3900, 1912, 2900, false, false);
		check("low bridge", 0, 300, 400, OPEN, false, false);
		check("high bridge", 0, 600, 700, OPEN, false, true);
		
		// Neither appears and vanishes in turn at the edge.
		check("shown, a little past the height", 0, 300, 550, OPEN, true, false);
		check("shown, far past the height", 0, 300, 650, OPEN, true, true);
		check("shown, just below the ceiling", 0, 1000, 900, 2000, true, false);
		check("hidden, just below the ceiling", 0, 1000, 900, 2000, false, true);
		check("hidden, well below the ceiling", 0, 1000, 800, 2000, false, false);
		
		if (_failed > 0)
		{
			throw new AssertionError(_failed + " failed");
		}
		
		System.out.println("OK");
	}
	
	private static void check(String what, int lowerZ, int lowerCeiling, int upperZ, int upperCeiling, boolean shown, boolean hidden)
	{
		if (MonsterSight.isSeparated(lowerZ, lowerCeiling, upperZ, upperCeiling, shown) != hidden)
		{
			_failed++;
			System.out.println("FAILED: " + what);
		}
	}
}
