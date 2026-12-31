# An agent makes its account and its character

```
python -m l2_agent --agent aden401 --mind
```

`aden401` is the agent: the key of its persona and of all its files. The rest it decides by itself at its first login and
keeps in `checkpoints/agent/accounts/aden401.json` (readable by its owner only; the password is in it).

1. **The player first.** The persona is drawn or read before anything else, and nothing here changes it.
2. **The account** (`account.py`). The login begins with the agent's index, so the database says whose a character is:
   `a401_kasai55` for `aden401`, `a401_2_dorar69` for its second character. Players never see a login. The rest of it (14
   signs in all) is a nickname. It and a random password are written down, then
   used; the login server creates an unknown account (`AgentAutoCreateAccounts`). If the login is somebody else's, the
   agent thinks up another.
3. **The character** (`taste.py`, `looks.py`). The server sends the starting classes it offers (CharTemplates). The
   player chooses for the first class of level 20; the race and the starting class come with it, and the character goes
   for that class later (`State.profession`). Each class has a popularity (an estimate) and draws certain traits and
   motives; the persona moves the odds and settles nothing. Sex, hair, its colour and the face are chosen too.
4. **The name** (`names.py`). Taken: the same with a number or letter more, then another one. Up to 12 tries.

A second character (`l2_agent/roster`) comes the same way, with its class among those that fit what the player needs.
In a long run a row of `plan.json` with the `account` alone is such an agent.

## The port of the agents

The login server listens for agents on 2107 (people: 2106), the game server on 7778 (people: 7777); see `AgentLoginserverPort`
and `AgentGameserverPort` in the two `Server.ini`. What the port changes: failed logins do not count and do not shut
out the address, the limits of players online and of characters per account are the agents' own, and the server knows who is an
agent. Only the addresses in `AgentNetworks` get in. The rules of the game are the same, and no player is told.

Agents try 2107 first and fall back to 2106 on a server without it (`--login-port` or `L2_LOGIN_PORT` settles it). As a
"human" a newcomer tries two logins only: five wrong passwords shut out the whole address for 15 minutes.
Both servers must be updated together: the packets between them carry who is an agent.
