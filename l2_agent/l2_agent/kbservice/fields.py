"""The columns the service sends and the agent keeps: shared by both sides, no imports (the agent loads no pandas)."""

#: format of :meth:`KbStore.localref`
LOCALREF_FORMAT = 1
#: the item columns an agent keeps (:class:`.localref.LocalRef`); ``stats`` keeps these of its entries
ITEM_STRINGS = ("name", "type", "crystal_type", "etcitem_type", "bodypart", "weapon_type", "armor_type")
ITEM_FLAGS = ("for_npc", "is_magic_weapon", "is_questitem", "is_tradable")
#: a number that an older service does not send: ``None`` then
ITEM_COUNT = "crystal_count"
ITEM_STATS = ("pAtk", "mAtk", "pDef", "mDef")
#: the columns of a spawn row in an answer (no territory polygons)
SPAWN_COLUMNS = ("npc_id", "cx", "cy", "cz", "count", "file")
NPC_COLUMNS = ("name", "type", "level", "is_aggressive")
