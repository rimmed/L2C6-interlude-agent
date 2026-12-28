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

import java.util.Arrays;

import org.l2jmobius.gameserver.geoengine.GeoEngine;
import org.l2jmobius.gameserver.model.WorldObject;

/**
 * The nearest geodata level above the head of an object: the floor of the next storey, or the ground above a dungeon.<br>
 * It is looked up again only when the object has moved.
 */
public class Ceiling
{
	/** The height of a ceiling that is not there: open sky, or no geodata. */
	public static final int NONE = Integer.MAX_VALUE;
	
	/** A level closer than this to the feet is a step or a slope, not a ceiling. */
	private static final int HEADROOM = 100;
	/** The cell of the object and four around it. */
	private static final int[][] CELLS =
	{
		{0, 0},
		{64, 0},
		{-64, 0},
		{0, 64},
		{0, -64}
	};
	
	private final WorldObject _owner;
	private final Displacement _displacement = new Displacement();
	private volatile int _height = NONE;
	
	public Ceiling(WorldObject owner)
	{
		_owner = owner;
	}
	
	/**
	 * @return the height of the ceiling over the object, {@link #NONE} under the open sky
	 */
	public int getHeight()
	{
		if (_displacement.check(_owner))
		{
			_height = find(_owner.getX(), _owner.getY(), _owner.getZ());
		}
		
		return _height;
	}
	
	/**
	 * A ceiling has to be there in most of the cells, so that a beam or the edge of a wall is none.
	 */
	private static int find(int x, int y, int z)
	{
		final GeoEngine geo = GeoEngine.getInstance();
		final int from = z + HEADROOM;
		final int[] heights = new int[CELLS.length];
		for (int i = 0; i < CELLS.length; i++)
		{
			final int level = geo.getNextHigherZ(GeoEngine.getGeoX(x + CELLS[i][0]), GeoEngine.getGeoY(y + CELLS[i][1]), from);
			heights[i] = level > from ? level : NONE; // The engine returns the height asked for when nothing is above it.
		}
		
		Arrays.sort(heights);
		return heights[CELLS.length / 2];
	}
}
