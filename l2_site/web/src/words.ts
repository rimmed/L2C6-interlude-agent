import type { Line, Place, Step } from "./api";

const number = new Intl.NumberFormat("uk-UA");
const day = new Intl.DateTimeFormat("uk-UA", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

export const num = (n: number | null | undefined) => (n == null ? "–" : number.format(n));
export const when = (at: number | null | undefined) => (at ? day.format(at * 1000) : "–");

/** Ukrainian plural: one, two to four, many. */
export function plural(n: number, one: string, few: string, many: string) {
  const ten = Math.abs(n) % 10, hundred = Math.abs(n) % 100;
  return ten === 1 && hundred !== 11 ? one : ten >= 2 && ten <= 4 && (hundred < 12 || hundred > 14) ? few : many;
}

export function span(seconds: number) {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} с`;
  if (s < 3600) return `${Math.floor(s / 60)} хв`;
  if (s < 86400) return `${Math.floor(s / 3600)} год ${Math.floor((s % 3600) / 60)} хв`;
  return `${Math.floor(s / 86400)} дн ${Math.floor((s % 86400) / 3600)} год`;
}
export const ago = (at: number | null | undefined) => (at ? `${span(Date.now() / 1000 - at)} тому` : "–");

export const GROUPS: Record<string, string> = { agent: "Агент", player: "Людина", rl: "Тестовий", offline_shop: "Офлайн-крамниця" };
export const STORES: Record<string, string> = { sell: "Продає", buy: "Купує", craft: "Крафтить", buffs: "Продає бафи" };
export const SLOTS: Record<string, string> = {
  head: "Голова", chest: "Верх", legs: "Низ", gloves: "Рукавиці", feet: "Взуття", rhand: "Права рука", lhand: "Ліва рука", neck: "Намисто",
  rear: "Праве вухо", lear: "Ліве вухо", rfinger: "Правий перстень", lfinger: "Лівий перстень", under: "Білизна", cloak: "Плащ", face: "Обличчя",
  hair: "Волосся", hair2: "Волосся 2",
};
export const TRAITS: Record<string, string> = {
  honesty: "Чесність", stability: "Стійкість", extraversion: "Товариськість", agreeableness: "Поступливість", conscientiousness: "Сумлінність",
  openness: "Допитливість", risk: "Ризиковість",
};
export const MOTIVES: Record<string, string> = {
  progress: "Розвиток", economy: "Торгівля", pvp: "PvP", status: "Слава", social: "Спілкування", teamplay: "Гра в паті", exploration: "Дослідження",
};
export const PARTS: Record<string, string> = {
  store: "крамниця", items: "речі", extras: "додаткові відомості", quests: "квести", skills: "скіли", agent: "дані агента", names: "імена", history: "історія", live: "живі дані",
  characters: "персонажі", game: "база гри", people: "стосунки", clans: "клани", crafters: "крафтери", trade: "торгівля", sessions: "сесії", persona: "характер", plan: "плани",
  needs: "потреби", enchants: "заточка", deaths: "смерті", fallen: "процеси", failing: "невдачі", silent: "хто мовчить",
};
export const SEALS = ["без печатки", "Avarice", "Gnosis", "Strife"];
export const CABALS: Record<string, string> = { dawn: "Світанок", dusk: "Сутінки" };

export const STATS: Record<string, string> = {
  pAtk: "Фіз. атака", mAtk: "Маг. атака", pDef: "Фіз. захист", mDef: "Маг. захист", pAtkSpd: "Швидкість атаки", mAtkSpd: "Швидкість касту",
  accuracy: "Точність", evasion: "Ухилення", critical: "Критичний удар", speed: "Швидкість",
};
export const EFFECTS: Record<string, string> = { buff: "баф", dance: "танець або пісня", toggle: "увімкнений скіл", debuff: "дебаф" };
export const LOOT: Record<string, string> = {
  FINDERS_KEEPERS: "хто підняв", RANDOM: "випадково", RANDOM_INCLUDING_SPOIL: "випадково, зі спойлом", BY_TURN: "по черзі", BY_TURN_INCLUDING_SPOIL: "по черзі, зі спойлом",
};

export const MODES: Record<string, string> = { free: "Грає сам", party_play: "Грає в паті", lead: "Веде паті", hold: "Чекає на місці" };
/** What the code of the agents gives as a reason, where it is told often. */
const REASONS: Record<string, string> = {
  "playing with the party": "грає з паті", "alone again": "знову сам", "step not done": "крок не виконано", "not there": "немає на місці", "no effect": "без наслідків",
  "no kill": "нікого не вбив", "not worn": "не вдягнуто", expired: "не встиг",
};
export const reason = (text: string | null | undefined) => (text ? REASONS[text] ?? text.replace(/^Frozen: neither scroll nor step at/, "Застряг, не допомогли ні сувій, ні кроки:") : "");

const STEPS: Record<string, string> = {
  hunt: "Полює", hunt_any: "Полює", quest: "Квест", sell: "Продає речі", rest: "Відпочиває", pause: "Перерва", party: "Паті", clan: "Справи клану",
  craft: "Крафтить", travel: "У дорозі", shop: "Закупи", gear: "Оновлює спорядження", skills: "Вчить скіли", buffs: "По бафи", career: "Зміна класу",
  change: "Зміна класу", signs: "Seven Signs", offline_shop: "Офлайн-крамниця", errand: "Доручення", finished: "Закінчив гру", talk: "Розмовляє",
  npc_sell: "Продає речі NPC", sell_to_buyshop: "Продає скупнику", browse_shops: "Ходить по крамницях", market_trip: "Їде на ринок", ask_buffs: "Просить бафи",
  craft_service: "Крафтить на замовлення", craft_order: "Замовляє крафт", crystallize: "Розбиває на кристали", shots: "По заряди", weapon: "По зброю", recipe: "По рецепт",
  books: "По книги скілів", warehouse_deposit: "Складає речі на склад", stockroom: "На складі", handover: "Передає речі", company: "Чекає на своїх", keep: "Тримає місце",
  leave_camp: "Йде з табору", shadow: "По тіньову зброю", guild_arms: "По зброю гільдії", gemstone: "По самоцвіти", crystals: "По кристали", shop_buy: "Купує в NPC",
  market_sell: "Торгує на ринку", market_buy: "Купує на ринку", work_trip: "Похід по матеріали", raid: "Рейд", rift: "Dimensional Rift",
};

/** What the agent does now: its own word for it, translated where there is a translation. */
export function doing(step: Step) {
  if (!step?.length) return "";
  if (step[0] === "mind") return MODES[String(step[1])] ?? event(String(step[1] ?? ""));
  const [what, ...more] = step;
  const rest = more.filter((v) => typeof v === "string" || typeof v === "number").slice(0, 2).join(" ");
  return [STEPS[String(what)] ?? String(what), rest].filter(Boolean).join(": ");
}

export const place = (p: Place | null) => (p ? (p.near ? `біля ${p.name}` : p.name) : "–");

export function state(r: Pick<Line, "online" | "dead" | "fights" | "sits" | "store" | "offline_shop">) {
  if (!r.online) return "не в грі";
  if (r.dead) return "мертвий";
  if (r.offline_shop) return "офлайн-крамниця";
  if (r.store) return "крамниця";
  if (r.fights) return "б'ється";
  return r.sits ? "сидить" : "у грі";
}

export function milestone(h: { kind: string; value: number | null; person: string | null; clan: string | null }) {
  switch (h.kind) {
    case "level": return `Рівень ${h.value}`;
    case "death": return `Смерть${h.person ? ` від ${h.person}` : ""}`;
    case "class": return "Зміна класу";
    case "raid": return "Переможений рейд-бос";
    case "clan_joined": return `Вступ до клану${h.clan ? ` ${h.clan}` : ""}`;
    case "clan_left": return `Вихід з клану${h.clan ? ` ${h.clan}` : ""}`;
    default: return h.kind;
  }
}

export const AIMS: Record<string, string> = {
  fun: "гарно провести час", together: "грати разом", people: "бути серед людей", talking: "навчитися спілкуватися", trade: "торгувати", craft: "майструвати",
  growth: "рости", world: "побачити світ", renown: "стати кимось", contest: "змагатися",
};
export const WAYS: Record<string, string> = {
  roam: "грати без плану: трохи всього",
  solo_hunt: "полювати самому",
  party_hunt: "качатися в паті",
  steady_party: "триматися тих самих людей",
  lead_party: "збирати й водити паті",
  raids: "ходити на рейд-босів",
  join_clan: "знайти собі клан",
  clan_life: "жити життям клану",
  lead_clan: "заснувати клан і вести його",
  help: "допомагати новачкам",
  small_talk: "говорити з людьми в місті",
  sell_loot: "продавати здобич у своїй крамниці",
  resell: "купувати дешевше, продавати дорожче",
  gather: "добувати те, що інші шукають",
  craft_sale: "робити речі на продаж",
  craft_service: "крафтити з матеріалів клієнта",
  craft_own: "крафтити для своїх",
  raise_crafter: "завести собі гнома-крафтера",
  quests: "проходити квести",
  explore: "ходити в нові місця",
};
export const GOALS: Record<string, string> = {
  evening: "пограти вечір без поспіху",
  variety: "щоразу робити щось інше",
  steady_party: "знайти постійну паті",
  party_hours: "більше грати в паті",
  friends: "завести друзів",
  clan: "вступити в клан",
  speak_first: "самому починати розмови",
  ask_party: "самому запросити до паті",
  earn: "заробити на торгівлі",
  bargains: "купувати дешевше й перепродавати",
  orders: "продати свою роботу",
  become_crafter: "стати крафтером",
  levels: "підняти рівень",
  gear: "краще спорядження",
  quests: "пройти нові квести",
  places: "побувати в нових місцях",
  lead: "водити паті",
  raid: "вбити рейд-боса",
  own_clan: "заснувати клан",
  grow_clan: "зібрати людей у клан",
};
export const PRACTICE: Record<string, string> = { trade: "Торгівля", craft: "Крафт", talk: "Спілкування", team: "Гра в команді", fight: "Бій" };
export const NEEDS: Record<string, string> = {
  gear: "спорядження", shots: "заряди", materials: "матеріали", healing: "лікування", buffs: "бафи", mana: "мана", recipes: "рецепти", role: "місце в паті", novelty: "щось нове",
};
export const REMEDIES: Record<string, string> = {
  buy: "купити", order: "замовити", swap: "обміняти", gather: "назбирати", careful: "бити слабших", party: "шукати паті", ask: "попросити", small_batches: "крафтити потроху",
  forget_recipe: "забути рецепт", something_else: "зайнятись іншим",
  crafter: "виростити крафтера", gatherer: "виростити збирача", healer: "виростити хілера", tank: "виростити танка", fresh: "новий персонаж",
};
export const KINDS: Record<string, string> = { first: "перший", healer: "хілер", crafter: "крафтер", gatherer: "збирач", tank: "танк", fresh: "для різноманіття" };
export const CHANNELS: Record<string, string> = { all: "поруч", shout: "крик", whisper: "приват", clan: "клан", alliance: "альянс", party: "паті", trade: "торгівля" };

const EVENTS: Record<string, string> = {
  class_quest: "Квест на клас", craft: "Крафт", crystallize: "Розбив на кристали", enchant: "Заточка", exchange: "Обмін", finished: "Закінчив", learn: "Вивчив скіл", quest: "Квест",
  quest_abort: "Кинув квест", quest_log: "Квест", raise_accepted: "Прийняв воскресіння", raise_scroll: "Воскресив сувоєм", recipe: "Рецепт", revive: "Ожив", ally_invite: "Запрошення в альянс",
  clan_invite: "Запрошення в клан", clan_level_up: "Клан виріс", directive_failed: "Задум не вдався", party_joined: "Вступив у паті", party_left: "Вийшов з паті", craft_order: "Замовив крафт",
  craft_service: "Крафт клієнту", offline_back: "Повернувся з офлайн-крамниці", offline_leave: "Пішов в офлайн-крамницю", store_close: "Закрив крамницю", store_open: "Відкрив крамницю",
  store_refused: "Крамницю не відкрито", walk: "Дорога", hunt: "Полювання", step: "Крок", talk: "Розмова з NPC", shop: "Крамниця NPC", teleport: "Телепорт", class: "Зміна класу", item: "Предмет",
  deal: "Обмін", hunted: "Пополював", dive: "Похід у катакомби", dive_failed: "Похід у катакомби не вдався", entered: "Увійшов", clan_joined: "Вступив у клан", clan_left: "Вийшов з клану",
  trade_open: "Почав обмін", trade_add: "Поклав в обмін", trade_finish: "Підтвердив обмін", trade_answer: "Відповів на обмін", equip: "Вдягає", journey: "Подорож", link: "Вибір у розмові з NPC",
  party_leave: "Виходить з паті", yoke: "Спільний похід", crystals: "Кристали", join: "Запис на Seven Signs", escape: "Повернення сувоєм", withdraw: "Узяв зі складу", deposit: "Поклав на склад",
  pet_quest: "Квест на улюбленця", pet_named: "Назвав улюбленця", pet_lost: "Втратив улюбленця назавжди", pet_raise: "Підняв улюбленця",
  recover: "Відновлюється", supply: "Постачання", go_to: "Іде", say: "Каже",
  class_change: "Зміна класу", death: "Смерть", raid: "Рейд", sell: "Продаж", buy: "Купівля", revived: "Ожив", reward: "Нагорода", contributed: "Внесок", joined: "Вступ", left: "Вихід",
};
export const event = (kind: string) => EVENTS[kind] ?? kind;
export const STATUS: Record<string, string> = {
  ok: "вдалося", done: "вдалося", failed: "не вдалося", expired: "не встиг", refused: "відмовили", interrupted: "перервано", no_partner: "нема з ким",
  called_off: "скасовано", cancelled: "скасовано", cheated: "спроба обману",
};

const SKIP = new Set(["item", "item_id", "times", "step", "phase", "recipe", "product", "directive", "id", "what", "at"]);
const KEYS: Record<string, string> = {
  minutes: "хвилин", store: "крамниця", hours: "годин", adena: "адена", carried: "мав із собою", asked: "замовлено", pieces: "штук", runs: "спроб", cost: "собівартість", own: "для себе",
  price: "ціна", count: "кількість", title: "вивіска", leader: "лідер", to: "до", by: "хто", note: "примітка", quest: "квест", skill: "скіл", town: "місто", name: "назва",
};
const SIDES: Record<string, string> = { sell: "продає", buy: "купує" };
/** What is told with an event, as it was written: short values only. */
export function told(data: Record<string, unknown> | undefined) {
  return Object.entries(data ?? {}).filter(([k, v]) => !SKIP.has(k) && (typeof v === "string" || typeof v === "number") && String(v).length < 80)
    .slice(0, 4).map(([k, v]) => `${KEYS[k] ?? k}: ${k === "store" ? SIDES[String(v)] ?? v : typeof v === "number" ? num(v) : v === "me" ? "сам" : v}`).join(", ");
}
/** With whom it talks: a name, or all of a party or a clan. */
export const partner = (name: string) => ({ "*party": "паті", "*clan": "клан", "*alliance": "альянс" })[name] ?? name;
