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

export const GROUPS: Record<string, string> = { agent: "Агент", player: "Людина", rl: "RL-актор", offline_shop: "Офлайн-крамниця" };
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

const STEPS: Record<string, string> = {
  hunt: "Полює", hunt_any: "Полює", quest: "Квест", sell: "Продає речі", rest: "Відпочиває", pause: "Перерва", party: "Паті", clan: "Справи клану",
  craft: "Крафтить", travel: "У дорозі", shop: "Закупи", gear: "Оновлює спорядження", skills: "Вчить скіли", buffs: "По бафи", career: "Зміна класу",
  change: "Зміна класу", signs: "Seven Signs", offline_shop: "Офлайн-крамниця", errand: "Доручення", finished: "Закінчив гру", talk: "Розмовляє",
  market_sell: "Торгує на ринку", market_buy: "Купує на ринку", work_trip: "Похід по матеріали", raid: "Рейд", rift: "Dimensional Rift",
};

/** What the agent does now: its own word for it, translated where there is a translation. */
export function doing(step: Step) {
  if (!step?.length) return "";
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
