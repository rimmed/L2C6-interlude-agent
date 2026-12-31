"""Memory profile of one agent, from outside its code.
python agent_mem.py OUT [--trace] [--deep-at S,S] -- <arguments of python -m l2_agent>     (cwd: l2_agent/ of the repo)
OUT/spans.jsonl   who called whom and what each step added (private memory, MB); OUT/imports.json; OUT/timeline.jsonl;
OUT/deep_*.json   sizes of the live Python objects by owner; OUT/trace_*.json (--trace: tracemalloc by file, a run of its own)."""
import builtins, collections, ctypes, gc, importlib, importlib.machinery as im, inspect, json, os, re, sys, threading, time
T0 = time.time()
_fd = os.open("/proc/self/smaps_rollup", os.O_RDONLY)
def roll():
    os.lseek(_fd, 0, 0)
    d = {}
    for l in os.read(_fd, 4096).split(b"\n")[1:]:
        p = l.split()
        if len(p) >= 2: d[p[0][:-1].decode()] = int(p[1])
    return d
def priv():
    d = roll(); return (d["Private_Clean"] + d["Private_Dirty"]) / 1024
class MI(ctypes.Structure):
    _fields_ = [(n, ctypes.c_size_t) for n in "arena ordblks smblks hblks hblkhd usmblks fsmblks uordblks fordblks keepcost".split()]
_libc = ctypes.CDLL(None)
try: _mi = _libc.mallinfo2; _mi.restype = MI
except AttributeError: _mi = None
def heap():
    if not _mi: return {}
    m = _mi(); return {"malloc_used": round((m.uordblks + m.hblkhd) / 2**20, 2), "malloc_free_kept": round(m.fordblks / 2**20, 2)}
def maps():
    """Private and shared MB by kind of mapping."""
    out = collections.defaultdict(lambda: [0, 0, 0]); kind = "?"
    for l in open("/proc/self/smaps"):
        m = re.match(r"^[0-9a-f]+-[0-9a-f]+ (\S+) \S+ \S+ (\d+)\s*(.*)$", l)
        if m:
            f = m[3].strip()
            kind = ("malloc heap" if f == "[heap]" else "anonymous (python objects, big buffers)" if not f or f.startswith("[anon") else "stack" if f.startswith("[stack")
                    else "library " + re.sub(r"[-.](cpython|so).*", "", os.path.basename(f)) if ".so" in f else "python binary" if "python" in os.path.basename(f)
                    else "geodata cache" if f.endswith(".npy") else "file " + os.path.basename(f))
        elif l.startswith(("Private_", "Shared_", "Pss:")):
            k, v = l.split()[:2]; out[kind][0 if k[0] == "P" and k[1] == "r" else 1 if k[0] == "S" else 2] += int(v)
    return {k: [round(x / 1024, 2) for x in v] for k, v in sorted(out.items(), key=lambda i: -i[1][0]) if max(v) > 50}
argv = sys.argv[1:]; cut = argv.index("--"); own, agent = argv[:cut], argv[cut + 1:]
OUT, TRACE = own[0], "--trace" in own
DEEP = [int(x) for x in own[own.index("--deep-at") + 1].split(",")] if "--deep-at" in own else []
os.makedirs(OUT, exist_ok=True)
tl = threading.local(); lock = threading.Lock()
spans = open(OUT + "/spans.jsonl", "w", buffering=1); agg = collections.defaultdict(lambda: [0, 0.0, 0.0])
class Span:
    def __init__(self, kind, name): self.kind, self.name = kind, name
    def __enter__(self):
        st = tl.__dict__.setdefault("st", []); self.up = st[-1] if st else None; self.kids = 0.0
        st.append(self); self.t = time.time(); self.a = priv(); return self
    def __exit__(self, *_):
        b = priv(); tl.st.pop(); d = b - self.a; self.d = d; me = d - self.kids
        if self.up: self.up.kids += d
        with lock:
            g = agg[(self.kind, self.name, self.up.name if self.up else "")]; g[0] += 1; g[1] += d; g[2] += me
            if self.kind != "import" and (abs(d) >= .06 or self.t - T0 < 60 and g[0] == 1):
                spans.write(json.dumps({"t": round(self.t - T0, 2), "s": round(time.time() - self.t, 3), "kind": self.kind, "name": self.name, "by": self.up.name if self.up else "",
                                        "depth": len(tl.st), "add": round(d, 2), "self": round(me, 2), "now": round(b, 2)}) + "\n")
def note(name): spans.write(json.dumps({"t": round(time.time() - T0, 2), "kind": "mark", "name": name, "now": round(priv(), 2), **heap()}) + "\n")
note("bare python")
if TRACE:
    import tracemalloc; tracemalloc.start(1)
else:  # imports: every module's own share
    for cls, names in ((im.SourceFileLoader, ("exec_module",)), (im.ExtensionFileLoader, ("create_module", "exec_module"))):
        for n in names:
            def make(old):
                def f(self, m, *a):
                    with Span("import", getattr(m, "name", None) or m.__name__): return old(self, m, *a)
                return f
            setattr(cls, n, make(getattr(cls, n)))
def wrap(owner, attr, kind, label=None):
    old = inspect.getattr_static(owner, attr, None)
    if old is None: print("no", owner, attr); return
    st = isinstance(old, (classmethod, staticmethod)); fn = old.__func__ if st else old
    if not callable(fn): return
    def f(*a, **k):
        name = label or attr
        if attr == "__init__":
            if type(a[0]) is not owner: return fn(*a, **k)
        elif attr == "call": name = f"KbClient.call {a[1]}"
        elif attr == "_ask": name = f"Knowledge {a[2] if len(a) > 2 else ''}"
        with Span(kind, name): return fn(*a, **k)
    f.__name__ = getattr(fn, "__name__", attr); f.__wrapped__ = fn
    setattr(owner, attr, type(old)(f) if st else f)
def mod(n): return importlib.import_module(n)
def install():
    ch, se, ag, gm, gr = (mod("l2_agent." + n) for n in ("character", "session", "agent", "geomap", "groundmap"))
    kn, kc, tr, hu, na = mod("l2_agent.knowledge"), mod("l2_agent.kbservice.client"), mod("l2_agent.travel"), mod("l2_agent.hunting"), mod("l2_agent.navigation")
    mind = mod("l2_agent.mind.mind"); po = mod("l2_client.policy")
    seen = set()
    for m in (ch, se, ag, mind, mod("l2_agent.market.desk"), hu, mod("l2_agent.combat")):  # everything they build
        for n, c in list(vars(m).items()):
            if isinstance(c, type) and c not in seen and c.__module__.startswith(("l2_", "agent")) and "__init__" in vars(c) \
                    and not hasattr(c, "__dataclass_fields__") and not issubclass(c, (Exception, tuple, int, dict)):
                seen.add(c); wrap(c, "__init__", "build", c.__name__)
    for n, c in (("load_npc_names", se.npc_data), ("load_item_data", se.item_data), ("load_skill_data", se.skill_data), ("login", se)): wrap(c, n, "step")
    wrap(se.Session, "connect", "step", "Session.connect"); wrap(se.GameConnection, "enter_world", "step", "GameConnection.enter_world"); wrap(se.Session, "wait_until", "step", "Session.wait_until")
    if po.CombatPolicy not in seen: wrap(po.CombatPolicy, "__init__", "build", "CombatPolicy")
    wrap(ag.Agent, "_play", "step", "Agent._play"); wrap(ch.Character, "log_in", "step", "Character.log_in"); wrap(ch.Character, "play_round", "step", "Character.play_round")
    for n in dir(ch.Character):
        if n.startswith("_do_"): wrap(ch.Character, n, "step", "Character." + n)
    wrap(gm.GeoMap, "_mapped", "data", "GeoMap: open a region"); wrap(gm.GeoMap, "_overview", "data", "GeoMap: rough map"); wrap(gm.GeoMap, "find_path", "step", "GeoMap.find_path")
    wrap(gr.GroundMap, "_map", "data", "GroundMap: open a region")
    wrap(kn.Knowledge, "ref", "data", "Knowledge.ref") if callable(getattr(kn.Knowledge, "ref", None)) else None
    wrap(kc.KbClient, "call", "kb"); wrap(tr.Traveller, "walk", "step", "Traveller.walk")
    for c, n in ((mind.Mind, "run"), (mind.Mind, "play_round"), (hu.Hunter, "hunt")):
        if hasattr(c, n): wrap(c, n, "step", f"{c.__name__}.{n}")
    old = ch.Character.log_out
    def out(self, *a, **k):
        if self.session is not None: finish(self)
        return old(self, *a, **k)
    ch.Character.log_out = out
    old_in = ch.Character.log_in
    def inn(self, *a, **k):
        r = old_in(self, *a, **k); note("in the game, everything built"); threading.Thread(target=deeps, args=(self,), daemon=True).start(); return r
    ch.Character.log_in = inn
SKIP = (type(sys), type, type(install), type(len), type(ctypes), type(T0.hex))
def deep(char, tag):
    """Exclusive sizes: each object counts for the first owner that reaches it. Owners: the character's parts, then the modules."""
    t = time.time(); gc.collect(); seen, res, kinds = {id(sys.modules), id(builtins.__dict__), id(spans), id(agg)}, {}, collections.Counter()
    seen |= {id(seen), id(res), id(kinds)}; s = char.session; owners = []
    for label, o in (("world", s.world), ("encoder", s.encoder), ("session", s), ("mind", char.mind), ("market", char.market), ("character", char)):
        if o is not None: owners += [(f"{label}.{k}", v) for k, v in list(vars(o).items())] + [(label, vars(o))]
    stop = {id(o) for o in (char, s, s.world, s.encoder, s.knowledge, char.geomap, char.mind, char.market) if o is not None}
    for o in (char, s, s.world, s.encoder, char.mind, char.market):
        if o is not None: stop.add(id(vars(o)))
    owners = [(n, o) for n, o in owners if id(o) not in stop]
    owners.sort(key=lambda x: x[0].startswith(("character", "session")))
    owners += [("knowledge", vars(s.knowledge)), ("geomap", vars(char.geomap) if char.geomap else 0)]
    code = [("code " + n, vars(m)) for n, m in list(sys.modules.items()) if isinstance(m, type(sys))]
    owned = {id(vars(m)) for m in list(sys.modules.values()) if isinstance(m, type(sys))}
    def walk(root, functions):
        todo, size = [root], 0
        while todo:
            o = todo.pop(); i = id(o)
            if i in seen or i in stop or isinstance(o, type(sys)) or (i in owned and o is not root): continue
            if not functions and isinstance(o, (type, type(install), type(type(T0).hex))): continue
            seen.add(i); n = sys.getsizeof(o, 0); size += n; kinds[type(o).__name__] += n
            todo += gc.get_referents(o)
        return size
    for n, o in owners: res[n] = walk(o, False)
    for n, o in code: res[n] = walk(o, True)
    rest = 0
    for o in gc.get_objects():
        if id(o) not in seen and o is not seen: rest += walk(o, True)
    res["other objects"] = rest
    json.dump({"tag": tag, "t": round(time.time() - T0), "took_s": round(time.time() - t, 1), "total_mb": round(sum(res.values()) / 2**20, 2),
               "owners_kb": {k: round(v / 1024, 1) for k, v in sorted(res.items(), key=lambda i: -i[1]) if v > 2048},
               "types_kb": {k: round(v / 1024) for k, v in kinds.most_common(30)}}, open(f"{OUT}/deep_{tag}.json", "w"), indent=1)
def shot(tag):
    if not TRACE: return
    snap = tracemalloc.take_snapshot(); by = snap.statistics("filename")
    json.dump({"t": round(time.time() - T0), "traced_mb": round(sum(x.size for x in by) / 2**20, 2), "files": [[x.traceback[0].filename.split("site-packages/")[-1].replace(os.getcwd() + "/", ""), round(x.size / 1024), x.count] for x in by[:150]],
               "lines": [[str(x.traceback[0]).split("site-packages/")[-1].replace(os.getcwd() + "/", ""), round(x.size / 1024), x.count] for x in snap.statistics("lineno")[:120]]}, open(f"{OUT}/trace_{tag}.json", "w"), indent=1)
def deeps(char):
    shot("in_game")
    for at in DEEP:
        time.sleep(max(0, T0 + at - time.time()))
        if char.session is None: return
        shot(str(at))
        if TRACE: deep_safe(char, str(at))   # the walk itself takes memory: never in the plain run before its end
def deep_safe(char, tag):
    try: deep(char, tag)
    except Exception as e: print("deep failed", tag, repr(e))
done = []
def finish(char):
    if done: return
    done.append(1); note("end of play"); tick(True); shot("end"); n0 = priv()
    gc.collect(); note("after gc.collect"); _libc.malloc_trim(0); note("after malloc_trim")
    if not TRACE: deep_safe(char, "end")
    sys._debugmallocstats()
    json.dump([[*k, v[0], round(v[1], 3), round(v[2], 3)] for k, v in sorted(agg.items(), key=lambda i: -i[1][2])], open(OUT + "/totals.json", "w"), indent=0)
line = open(OUT + "/timeline.jsonl", "w", buffering=1); ticks = [0]
def tick(full=False):
    d = roll(); r = {"t": round(time.time() - T0, 1), "priv": round((d["Private_Clean"] + d["Private_Dirty"]) / 1024, 2), "pss": round(d["Pss"] / 1024, 2), "rss": round(d["Rss"] / 1024, 2), "swap": round(d.get("Swap", 0) / 1024, 2), **heap()}
    if full or ticks[0] % 30 == 0: r["maps"] = maps()
    ticks[0] += 1; line.write(json.dumps(r) + "\n")
def ticker():
    while True: tick(); time.sleep(2 if time.time() - T0 < 120 else 10)
threading.Thread(target=ticker, daemon=True).start()
sys.path.insert(0, os.getcwd()); sys.argv = ["l2_agent", *agent]
with Span("step", "import l2_agent"): main = mod("l2_agent.__main__")
note("agent code imported"); install(); note("measuring hooks in")
if not TRACE: json.dump([[k[1], k[2], v[0], round(v[1], 3), round(v[2], 3)] for k, v in sorted(agg.items(), key=lambda i: -i[1][2]) if k[0] == "import"], open(OUT + "/imports.json", "w"), indent=0)
sys.exit(main.main())
