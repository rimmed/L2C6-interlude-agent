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

import org.l2jmobius.gameserver.model.interfaces.ILocational;

/**
 * Tells when an object has moved far enough from where it was looked at last.
 */
public class Displacement
{
	private static final int DISTANCE = 64;
	private static final int HEIGHT = 50;
	
	private boolean _known = false;
	private int _x;
	private int _y;
	private int _z;
	
	/**
	 * @param location the present place of the object
	 * @return {@code true} the first time and whenever the object has moved far enough; the place is then remembered
	 */
	public synchronized boolean check(ILocational location)
	{
		final int x = location.getX();
		final int y = location.getY();
		final int z = location.getZ();
		if (_known && (Math.abs(x - _x) < DISTANCE) && (Math.abs(y - _y) < DISTANCE) && (Math.abs(z - _z) < HEIGHT))
		{
			return false;
		}
		
		_known = true;
		_x = x;
		_y = y;
		_z = z;
		return true;
	}
}
