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

/**
 * Writes the JSON of the monitor. Commas are set by itself: a value after another one gets a comma in front.
 * @author Mobius
 */
class JsonText
{
	private final StringBuilder _text;
	
	JsonText(int size)
	{
		_text = new StringBuilder(size);
	}
	
	JsonText open(char bracket)
	{
		comma();
		_text.append(bracket);
		return this;
	}
	
	JsonText close(char bracket)
	{
		_text.append(bracket);
		return this;
	}
	
	JsonText key(String name)
	{
		comma();
		_text.append('"').append(name).append("\":");
		return this;
	}
	
	JsonText value(long value)
	{
		comma();
		_text.append(value);
		return this;
	}
	
	JsonText put(String name, long value)
	{
		key(name);
		_text.append(value);
		return this;
	}
	
	JsonText put(String name, boolean value)
	{
		key(name);
		_text.append(value);
		return this;
	}
	
	JsonText put(String name, String value)
	{
		key(name);
		quote(value);
		return this;
	}
	
	private void comma()
	{
		if (_text.isEmpty())
		{
			return;
		}
		final char last = _text.charAt(_text.length() - 1);
		if ((last != '{') && (last != '[') && (last != ':'))
		{
			_text.append(',');
		}
	}
	
	private void quote(String value)
	{
		_text.append('"');
		if (value != null)
		{
			for (int i = 0; i < value.length(); i++)
			{
				final char c = value.charAt(i);
				if ((c == '"') || (c == '\\'))
				{
					_text.append('\\').append(c);
				}
				else if (c < 0x20)
				{
					_text.append(String.format("\\u%04x", (int) c));
				}
				else
				{
					_text.append(c);
				}
			}
		}
		_text.append('"');
	}
	
	@Override
	public String toString()
	{
		return _text.toString();
	}
}
