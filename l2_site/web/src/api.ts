import { useEffect, useRef, useState } from "react";
import { useAddress } from "./router";

export type Place = { name: string; near: boolean; town: string; peace: boolean };
export type Step = (string | number | null)[] | null;
export type Pair = [number | null | undefined, number | null | undefined];

export type Line = {
  id: number; server: string; name: string; group: "agent" | "player" | "rl"; agent: string | null; level: number | null;
  class: string; class_id: number; title: string; clan: { id: number; name: string; crest: number } | null; x: number; y: number; z: number;
  place: Place | null; hp: Pair; mp: Pair; online: boolean; live: boolean; dead: boolean; fights: boolean; sits: boolean; karma: number;
  party: number | null; store: string | null; offline_shop: boolean; step: Step; last: number | null;
};

export type Online = { total: number; page: number; pages: number; all: number; rows: Line[]; towns: string[]; feed: Feed; age: number | null };
export type Feed = "off" | "away" | "live" | "stale";

export type Thing = {
  item: number; name: string; icon?: string; grade?: string; what?: string; slot?: string; object?: number; count?: number; enchant?: number;
  augment?: number; mana?: number; at?: string;
};
export type Skill = { skill: number; name: string; icon?: string; passive?: boolean; level: number; levels?: number };
export type Quest = { quest: number; name: string };
export type ActiveQuest = Quest & { step: number; steps: number; title: string; text: string; needs: (Thing & { need: number; have: number })[] };

export type Card = Omit<Line, "clan"> & {
  missing: string[]; live_age: number | null; set: boolean; adena: number;
  about: {
    account: string; race: string; female: boolean; tier: number; base_class: string; exp: number; exp_share: number | null; sp: number;
    made: string; hours: number; last: number | null; gm: boolean; banned: boolean; noble: boolean; hero: boolean; pvp: number; pk: number;
    karma: number; recommended: number; recommends_left: number; death_penalty: number; deleted_at: number | null;
  };
  state: { cp: Pair; heading: number; target: number | null; pvp_flag: boolean; summon: unknown };
  clan: null | {
    id: number; name: string; level: number; crest: number; reputation: number; members: number; leader: boolean; unit: string; unit_name: string;
    leads: string | null; grade: number; rank: string; ally: { id: number; name: string } | null; sponsor?: string; apprentice?: string;
  };
  worn: Record<string, Thing>; bag: Thing[]; quest_bag: Thing[]; warehouse: Thing[]; pet_bag: Thing[];
  quests: { active: ActiveQuest[]; done: Quest[] };
  skills: Skill[];
  store_goods: null | { kind: string; title: string; since: number | null; goods: (Thing & { price: number; count: number; skill?: number })[] };
  now: null | {
    load: number; maxLoad: number; slots: number; charges: number; stats: Record<string, number>; target: { id: number; name: string } | null;
    effects: (Omit<Skill, "levels"> & { kind: string; left?: number })[];
    party: null | { leader: number; loot: string; channel: boolean; members: { id: number; name: string; class: string; level: number; hp: number; maxHp: number; dead: boolean }[] };
  };
  subclasses: { class: string; level: number }[];
  dyes: (Thing & { stats: Record<string, number> })[];
  recipes: (Thing & { recipe: number; craft_level: number; dwarven: boolean })[];
  friends: { id: number; name: string; online: boolean }[];
  blocked: { id: number; name: string }[];
  signs: null | { cabal: string; seal: number; ancient_adena_amount: number; contribution_score: number };
  raid_points: number;
  noble: null | { olympiad_points: number; competitions_done: number; competitions_won: number; competitions_lost: number };
  pets: { name: string | null; level: number; fed: number; item: Thing }[];
  player: null | {
    agent: string; agent_id: number; main: boolean; kind: string; runs: boolean; area: string | null; step: Step; result: string | null; seen: number | null;
    mode?: string | null; why?: string | null; deaths?: number; traits?: Record<string, number>; motives?: Record<string, number>;
    session?: null | {
      host: string; from: number; to: number | null; end: string | null; level_from: number | null; level_to: number | null;
      exp_from: number | null; exp_to: number | null; adena_from: number | null; adena_to: number | null;
    };
    others: { name: string | null; kind: string; level: number | null; class: string }[];
  };
  history: { at: number; kind: string; value: number | null; person: string | null; clan: string | null }[];
};

export type Up = { up: boolean | null; since?: number };
export type Port = Up & { name: string; port: number; ms: number };
export type Counts = { online: number; agent: number; player: number; rl: number; offline_shop: number };
export type Board = {
  at: number; agents_server: string;
  login: Up & { ports: Port[] };
  servers: (Up & {
    id: string; name: string; ports: Port[]; counts: Counts | null; characters: number | null; database: Up & { error: string };
    feed: { state: Feed; age: number | null; error: string }; java: { uptime?: number; memory?: number; memory_max?: number; threads?: number };
  })[];
  agents: null | (Up & { agents: number | null; hosts: { host: string; runs: number; until: number | null }[] });
};
export type Curve = { step: number; columns: string[]; rows: number[][] };
export type Found = {
  characters: Line[]; missing: string[];
  clans: { server: string; id: number; name: string; level: number; crest: number; members: number | null; ally: string | null }[];
  things: Thing[]; quests: Quest[]; places: { name: string; x: number; y: number; far: number }[];
};

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export async function ask<T>(path: string, signal?: AbortSignal): Promise<T> {
  const answer = await fetch(path, { signal });
  if (!answer.ok) {
    const said = await answer.json().catch(() => null);
    throw new ApiError(answer.status, said?.detail ?? `Помилка ${answer.status}`);
  }
  return answer.json();
}

/** Asks again every `seconds` while the tab is seen. The last answer stays when one try fails. `null`: ask nothing. */
export function usePoll<T>(path: string | null, seconds: number): { data: T | null; error: ApiError | null } {
  const [state, set] = useState<{ path: string | null; data: T | null; error: ApiError | null }>({ path, data: null, error: null });
  const running = useRef(0);
  useEffect(() => {
    if (!path) return;
    const abort = new AbortController();
    const mine = ++running.current;
    let timer = 0;
    const go = async () => {
      if (!document.hidden) {
        try {
          const data = await ask<T>(path, abort.signal);
          if (mine === running.current) set({ path, data, error: null });
        } catch (e) {
          if (abort.signal.aborted) return;
          const error = e instanceof ApiError ? e : new ApiError(0, "Сайт не відповідає");
          set((was) => ({ path, data: was.path === path ? was.data : null, error }));
        }
      }
      if (!abort.signal.aborted) timer = window.setTimeout(go, seconds * 1000);
    };
    const seen = () => {
      if (!document.hidden) {
        window.clearTimeout(timer);
        go();
      }
    };
    go();
    document.addEventListener("visibilitychange", seen);
    return () => {
      abort.abort();
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", seen);
    };
  }, [path, seconds]);
  return { data: state.data, error: state.error };
}

export type Happening = {
  id: string; at: number; character: number; kind: string; value?: number | null; class?: string; thing?: Thing; person?: string; clan?: string; status?: string;
  reason?: string; seconds?: number; data?: Record<string, unknown>; side?: "bought" | "sold"; count?: number; price?: number | null; channel?: string; town?: string | null;
};
/** Whose it is, where many are listed. `char_id` and `person_id` are the numbers in the game, for links. */
export type Whose = { name: string; char_id: number | null; agent?: string; agent_id?: number; person_id?: number | null };
export type Told = Happening & Whose;
export type Liked = { name: string; attitude: number; met: number | null; seen: number | null; facts: string[] };
export type Session = { character: number; host: string; from: number; to: number | null; end: string | null; level: Pair; exp: Pair; adena: Pair };
export type Agent = {
  id: number; server: string; code: string; nick: string; state: string; runs: boolean; host: string | null; pid: number | null; seen: number | null; made: number; missing: string[];
  characters: {
    character: number; key: string; name: string | null; kind: string; main: boolean; area: string | null; result: string | null; mode: string | null; why: string | null;
    goal_level: number | null; hours: number; reason: string | null; made: number | null; grown: boolean; given_up: boolean; seen: number | null; step: Step; deaths: number; line: Line | null;
  }[];
  persona: null | { traits: Record<string, number>; motives: Record<string, number>; reaction_s: number; break_every_min: number; break_min: number; stamina_h: number };
  plan: null | {
    hours: number; tonight: string; ways: string[]; skills: Record<string, number>; aims: { aim: string; weight: number; content?: number | null }[];
    goal: null | { kind: string; much: number; done: number; left_h: number };
  };
  needs: { need: string; lost: number; now_lost: number; sessions: number; remedy: string; tried: { remedy: string; tries: number; helped: number }[] }[];
  sessions: Session[]; pace: null | { hours: number; exp: number; adena: number };
  people: { total: number; liked: Liked[]; disliked: Liked[] };
  clans: { name: string; opinion: number; recruiter: string | null; heard: number | null; invited: number | null }[];
  crafters: { name: string; town: string; seen: number }[];
  trade: { deals: Happening[]; week: Partial<Record<"bought" | "sold", { adena: number; deals: number }>>; shelf: (Thing & { hours: number; marks: number })[]; wishes: Thing[] };
  enchants: null | { raised: number; broken: number };
  ids: Record<string, number>;
};
export type Partner = { person: number; name: string; lines: number; last: number };
export type Said = { id: number; at: number; mine: boolean; channel: string; text: string; person: number; name: string };
export type Case = Whose & { character: number; at: number };
export type Attention = {
  at: number; runs: number; watched_s: number; missing: string[];
  limits: { still_min: number; deaths: number; death_h: number; failures: number; fail_h: number; fallen_h: number; silent_min: number };
  still: (Case & { step: Step; result: string | null; place: string })[]; deaths: (Case & { n: number })[];
  fallen: (Case & { host: string; n: number; runs: number })[]; failing: (Case & { n: number; kind: string; reason: string | null })[]; silent: Case[];
};

/** id, name, group, level, class, x, y, clan, party, flags (1 dead, 2 fights, 4 has a store) */
export type Spot = [number, string, string, number | null, string, number, number, number, number, number];
export type MapNow = { at: number; feed: Feed; rows: Spot[]; clans: Record<string, [string, number]> };
export type Places = {
  towns: [string, number, number][]; grounds: [string, number, number][]; zones: { name: string; corners: [number, number][] }[];
  tiles: null | { origin: [number, number]; zoom: number };
};
export type Death = { at: number; x: number; y: number; level: number | null; by: string | null };
export type Way = { id: number; parts: [number, number, number][][] };

/** The server the address names, or the first one. */
export function useWorld(): string | null {
  const asked = useAddress().searchParams.get("server");
  const board = usePoll<Board>(asked ? null : "/api/status", 60).data;
  return asked ?? board?.servers[0]?.id ?? null;
}

/** A character in somebody else's list. */
export type Head = Pick<Line, "id" | "name" | "group" | "agent" | "level" | "class" | "online">;
export type Brief = { id: number; name: string; crest: number };
export type ClanRow = Brief & {
  level: number; reputation: number; members: number; online: number; agents: number; average: number | null; leader: { id: number; name: string }; ally: string | null;
  castle: string | null; hall: string | null; war: boolean;
};
export type Clan = Brief & {
  server: string; level: number; reputation: number; castle: string | null; hall: null | { name: string; town: string; paid: number | null };
  ally: null | { name: string; leads: boolean; clans: Brief[] }; wars: (Brief & { ours: boolean; theirs: boolean })[]; skills: Skill[]; warehouse: Thing[];
  units: { unit: string; name: string; members: (Head & { place: Place | null; last: number | null; step: Step; store: string | null; offline_shop: boolean; leader: boolean; leads: string | null; rank: string })[] }[];
  history: { at: number; kind: string; name: string }[];
};
export type Parties = {
  known: boolean; alone: number;
  rows: { id: number; place: Place | null; levels: [number, number]; spread: number; loot: string | null;
    members: (Head & { hp: Pair; mp: Pair; dead: boolean; fights: boolean; sits: boolean; leader: boolean; place: Place | null; step: Step })[] }[];
};
export type Offer = {
  item?: number; skill?: number; recipe?: number; name: string; icon?: string; grade?: string; who: Head; place: Place | null; kind: string; count: number; price: number; enchant: number;
  title: string; since: number | null;
};
export type Market = { total: number; all: number; stores: number; silent: number; page: number; pages: number; towns: string[]; rows: Offer[] };
export type Bargain = { at: number; side: "sold" | "bought"; count: number; price: number; channel: string; town: string | null; name: string; person: string | null };
export type Item = Thing & {
  weight?: number; sell: Offer[]; buy: Offer[]; craft: Offer[]; holders: number; amount: number; owners: { count: number; enchant: number; who?: Head; clan?: Brief }[];
  days: { day: number; deals: number; count: number; low: number; middle: number; high: number }[]; deals: Bargain[];
  npc: null | Partial<Record<"bought" | "sold", { count: number; adena: number }>>;
};
export type QuestPage = Quest & {
  active: number; done: number; rows: (Head & { place: Place | null; step: number; title: string })[]; steps: { step: number; title: string; text: string; people: number }[];
};
export type Boss = {
  id: number; name: string; level: number | null; grand: boolean; state: "alive" | "dead" | "waits" | "fights"; back: number | null; x: number; y: number; place: Place | null;
  won: null | { at: number; who: string[] };
};
type Named = { id: number; name: string };
type Cabal = "dawn" | "dusk";
export type Realm = {
  bosses: Boss[];
  signs: null | {
    cycle: number; period: number; winner: Cabal | null; sides: Record<Cabal, { score: number; stones: number; festival: number; people: number }>;
    seals: ({ seal: number; owner: Cabal | null } & Record<Cabal, { votes: number; people: number }>)[]; festivals: { festival: number; cabal: Cabal; score: number; members: string[] }[];
  };
  castles: { id: number; name: string; tax: number; treasury: number; siege: number | null; owner: Brief | null; clans: (Brief & { side: string })[] }[];
  halls: { id: number; name: string; town: string; lease: number; owner: Brief | null; paid: number | null; auction: null | { start: number; best: number; bids: number; until: number | null } }[];
  olympiad: {
    cycle: number | null; validation: boolean; until: number | null; heroes: (Named & { class: string; times: number })[];
    nobles: (Named & { class: string; points: number; done: number; won: number; lost: number })[]; fights: { at: number; one: Named; two: Named; winner: number; seconds: number }[];
  };
  cursed: (Thing & { who: Named | null; kills: number; until: number | null })[];
};
