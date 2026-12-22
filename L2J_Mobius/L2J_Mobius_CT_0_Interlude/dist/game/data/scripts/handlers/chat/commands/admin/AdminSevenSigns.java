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
package handlers.chat.commands.admin;

import java.util.StringTokenizer;

import org.l2jmobius.commons.time.TimeUtil;
import org.l2jmobius.gameserver.data.sql.CharInfoTable;
import org.l2jmobius.gameserver.handler.IAdminCommandHandler;
import org.l2jmobius.gameserver.model.actor.Player;
import org.l2jmobius.gameserver.model.sevensigns.SevenSigns;

/**
 * The Seven Signs cycle by hand, for tests of the agents:
 * <ul>
 * <li>//ssq_info: the period, the scores, the side ahead and the seal owners</li>
 * <li>//ssq_period [count]: end the current period now (the next one is scheduled from now on)</li>
 * <li>//ssq_winner dawn|dusk|tie [score]: set the stone scores so that a side is ahead (in the validation period: has won)</li>
 * <li>//ssq_seal avarice|gnosis|strife dawn|dusk|none: give a seal to a side (the Mammon NPCs follow)</li>
 * <li>//ssq_join name dawn|dusk avarice|gnosis|strife: register a character, online or not, with a side and a seal
 * (not in the validation period, not one already registered)</li>
 * </ul>
 */
public class AdminSevenSigns implements IAdminCommandHandler
{
	private static final String[] ADMIN_COMMANDS =
	{
		"admin_ssq_info",
		"admin_ssq_period",
		"admin_ssq_winner",
		"admin_ssq_seal",
		"admin_ssq_join",
	};
	
	@Override
	public boolean onCommand(String command, Player player)
	{
		final SevenSigns ssq = SevenSigns.getInstance();
		final StringTokenizer st = new StringTokenizer(command);
		final String cmd = st.nextToken();
		switch (cmd)
		{
			case "admin_ssq_period":
			{
				int count = 1;
				if (st.hasMoreTokens())
				{
					try
					{
						count = Math.min(Math.max(Integer.parseInt(st.nextToken()), 1), 4);
					}
					catch (NumberFormatException e)
					{
						player.sendSysMessage("Usage: //ssq_period [1-4]");
						return false;
					}
				}
				
				for (int i = 0; i < count; i++)
				{
					ssq.forcePeriodChange();
				}
				
				break;
			}
			case "admin_ssq_winner":
			{
				final int cabal = st.hasMoreTokens() ? cabal(st.nextToken()) : -1;
				if (cabal < 0)
				{
					player.sendSysMessage("Usage: //ssq_winner dawn|dusk|tie [score]");
					return false;
				}
				
				double score = 1000;
				if (st.hasMoreTokens())
				{
					try
					{
						score = Math.max(Double.parseDouble(st.nextToken()), 1);
					}
					catch (NumberFormatException e)
					{
						player.sendSysMessage("Usage: //ssq_winner dawn|dusk|tie [score]");
						return false;
					}
				}
				
				switch (cabal)
				{
					case SevenSigns.CABAL_DAWN:
					{
						ssq.setStoneScores(score, 0);
						break;
					}
					case SevenSigns.CABAL_DUSK:
					{
						ssq.setStoneScores(0, score);
						break;
					}
					default:
					{
						ssq.setStoneScores(score, score);
						break;
					}
				}
				
				break;
			}
			case "admin_ssq_seal":
			{
				final int seal = st.hasMoreTokens() ? seal(st.nextToken()) : -1;
				final int cabal = st.hasMoreTokens() ? cabal(st.nextToken()) : -1;
				if ((seal < 0) || (cabal < 0))
				{
					player.sendSysMessage("Usage: //ssq_seal avarice|gnosis|strife dawn|dusk|none");
					return false;
				}
				
				ssq.setSealOwner(seal, cabal);
				break;
			}
			case "admin_ssq_join":
			{
				final String name = st.hasMoreTokens() ? st.nextToken() : "";
				final int cabal = st.hasMoreTokens() ? cabal(st.nextToken()) : -1;
				final int seal = st.hasMoreTokens() ? seal(st.nextToken()) : -1;
				final int objectId = CharInfoTable.getInstance().getIdByName(name);
				if ((objectId <= 0) || (cabal <= SevenSigns.CABAL_NULL) || (seal < 0))
				{
					player.sendSysMessage("Usage: //ssq_join name dawn|dusk avarice|gnosis|strife");
					return false;
				}
				
				if (ssq.isSealValidationPeriod() || (ssq.getPlayerCabal(objectId) != SevenSigns.CABAL_NULL))
				{
					player.sendSysMessage(name + ": not now (validation period) or already with " + SevenSigns.getCabalName(ssq.getPlayerCabal(objectId)));
					return false;
				}
				
				ssq.setPlayerInfo(objectId, cabal, seal);
				ssq.saveSevenSignsData(objectId);
				player.sendSysMessage(name + " joined " + SevenSigns.getCabalName(cabal) + ", seal " + SevenSigns.getSealName(seal, false));
				break;
			}
		}
		
		showInfo(player, ssq);
		return true;
	}
	
	private static void showInfo(Player player, SevenSigns ssq)
	{
		player.sendSysMessage("Seven Signs: cycle " + ssq.getCurrentCycle() + ", " + ssq.getCurrentPeriodName() + " period, next change in " + TimeUtil.formatDuration(Math.max(ssq.getMilliToPeriodChange(), 0)));
		player.sendSysMessage("Scores: Dawn " + ssq.getCurrentScore(SevenSigns.CABAL_DAWN) + " (stones " + (int) ssq.getCurrentStoneScore(SevenSigns.CABAL_DAWN) + "), Dusk " + ssq.getCurrentScore(SevenSigns.CABAL_DUSK) + " (stones " + (int) ssq.getCurrentStoneScore(SevenSigns.CABAL_DUSK) + "), ahead: " + SevenSigns.getCabalName(ssq.getCabalHighestScore()));
		player.sendSysMessage("Seals: Avarice " + SevenSigns.getCabalName(ssq.getSealOwner(SevenSigns.SEAL_AVARICE)) + ", Gnosis " + SevenSigns.getCabalName(ssq.getSealOwner(SevenSigns.SEAL_GNOSIS)) + ", Strife " + SevenSigns.getCabalName(ssq.getSealOwner(SevenSigns.SEAL_STRIFE)));
		player.sendSysMessage("Members: Dawn " + ssq.getTotalMembers(SevenSigns.CABAL_DAWN) + ", Dusk " + ssq.getTotalMembers(SevenSigns.CABAL_DUSK));
	}
	
	private static int cabal(String name)
	{
		switch (name.toLowerCase())
		{
			case "dawn":
			{
				return SevenSigns.CABAL_DAWN;
			}
			case "dusk":
			{
				return SevenSigns.CABAL_DUSK;
			}
			case "none":
			case "tie":
			{
				return SevenSigns.CABAL_NULL;
			}
		}
		
		return -1;
	}
	
	private static int seal(String name)
	{
		switch (name.toLowerCase())
		{
			case "avarice":
			{
				return SevenSigns.SEAL_AVARICE;
			}
			case "gnosis":
			{
				return SevenSigns.SEAL_GNOSIS;
			}
			case "strife":
			{
				return SevenSigns.SEAL_STRIFE;
			}
		}
		
		return -1;
	}
	
	@Override
	public String[] getCommandList()
	{
		return ADMIN_COMMANDS;
	}
}
