"""ZCTS-1 checks — ZoneConfluenceTimingStrategyXAU.pine.   PYTHONDONTWRITEBYTECODE=1 python3 tests/zcts_sim.py [random-seeds]

Runs the "ZCTS Logic" section of the strategy itself (plus the "ZCS Select" section), translated mechanically to Python by
tests/acc_pine.py (unchanged), on synthetic confirmed 5m bars, against a small broker model (tests/zcs_sim.py's TVBroker + market
entries: an order sent at a bar's close fills at the next bar's open). The zone feeds (request.* / input.source) are tests/zcs_sim.py's.
The timing signals are given as input per bar (the "ZCTS timing" sub-block = ZoneComboLabXAU's (B4) copy is removed and `tmNow`
is set from the bar's `sig`); that sub-block is checked against the Lab text byte for byte (S) and smoke-run for TA / TE (T).

  S. static: copies == ZCS / ZoneComboLabXAU byte for byte (timing block: indent +4, lt -> ltb, the tcStep call), requests (count, the
     flag around each, tuple total <= 127), strategy() settings, inputs (names / defaults), no 特殊波形 input, the table note, git status
  T. the timing block run in Python (TA / TE only): signals appear, tmNow == Lab's f_lbTim (e.eBar == bar_index)
  F. fixed cases of the instruction (single / AND 2 / AND 3+ / no common band / OR / unselected zones / AND over bars / signals before or
     on the contact bar / N-th bar valid, N+1 not / reset after expiry / no extension / no double orders / SL TP from the fill incl. gaps /
     zone dying on the signal bar / holding / filter / start / both directions / re-entry after a departure / direction OFF)
  C. random paths vs an independent oracle written from the spec (brute force over all zone tuples, its own contact / wait / order state,
     its own broker): per-bar unit state (contact, armed band, wait, flags), counters, trades
  G / D / E. ZCTS-1b: a wait ending on a bar does not start a new one from that bar's contact / data anomalies of ZD / ZE are not used
     for arming, starting a wait or ordering (old zones kept) / the TE setting stop only for the used 5-minute base with TE selected
  H. ZCTS-1c: unusable evidence is not used for contacts either (no lock from an unusable candidate, a lock of only unusable evidence is
     released, a partly unusable AND lock waits for the departure)
  ZA. ZCTS-2: ZA 2H / 8H / 12H = evidence IDs 26..28 (static: requests / UDT / ID tables; N fixed cases; equal to 8c942f6 with them OFF;
     the same registration rule as 1H / 4H / D; an unconfirmed HTF bar changes nothing before it is confirmed)
  K. causality: a run on the first half == the first half of the full run; fills only at the next bar's open
  X. mutations of the logic that the checks must catch

Evidence class: PINE_NOT_VERIFIED (no TradingView compiler / broker here; request.* / library semantics are not reproduced).
"""
import math
import os
import random
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import acc_pine as ap      # noqa: E402
import zcs_sim as zs       # noqa: E402   (tests/zcs_sim.py: TVBroker, feeds, ZCR-9 zone snapshots)

zr = zs.zr
ROOT = zs.ROOT
PINE = os.path.join(ROOT, "ZoneConfluenceTimingStrategyXAU.pine")
ZCS = os.path.join(ROOT, "ZoneConfluenceStrategyXAU.pine")
LAB = os.path.join(ROOT, "ZoneComboLabXAU.pine")
DOC = os.path.join(ROOT, "ZONE_CONFLUENCE_TIMING_STRATEGY_XAU_ja.md")
LB, LE = "// ==== ZCTS Logic (begin) ", "// ==== ZCTS Logic (end) "
SB, SE = "// ==== ZCS Select (begin) ", "// ==== ZCS Select (end) "
TB, TE_ = "    // ==== ZCTS timing (begin) ====", "    // ==== ZCTS timing (end) ===="
M1, M5 = 60_000, 300_000
T0 = zr.T0
MT = 0.01
GN = zs.GN + ["ZA-2H", "ZA-8H", "ZA-12H"]       # ZCTS-2: evidence IDs 26 / 27 / 28 = ZA tf 3 / 4 / 5
GI = {n: i for i, n in enumerate(GN)}
NEW_G = (26, 27, 28)
GATE = dict(zs.GATE)
GATE.update({f"zaUse{k}": [f"f{k}{x}" for x in "ulia"] for k in (4, 5, 6)})
OLD_REV = "8c942f6"         # ZCTS-1c: the version before ZCTS-2 (results with the new IDs OFF must be the same)
KINDS = ["TA", "TC", "TE", "TD"]
RESULTS = []
COVER = {}
tk, ticks, read = zs.tk, zs.ticks, zs.read


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))


def between(t, a, b):
    i = t.index(a)
    return t[t.index("\n", i) + 1:t.index(b, i)]


def logic_text(src, with_timing=False):
    lg = between(src, LB, LE)
    if not with_timing:
        i = lg.index(TB)
        j = lg.index(TE_, i) + len(TE_)
        lg = lg[:i] + lg[j:]
    return lg


def prog(src, with_timing=False):
    return ap.Translator().translate(ap.logical_lines(between(src, SB, SE) + "\n" + logic_text(src, with_timing)))


# ----------------------------------------------------------------------------------------------------------------
# broker: zcs_sim's TVBroker + market entries (sent at a close, filled at the next bar's open)
class MBroker(zs.TVBroker):
    def __init__(self):
        super().__init__()
        self.mkt = []

    def entry(self, id, direction, limit=None, oca_name=None, oca_type=None, comment=None):
        if limit is not None or oca_name is not None:
            raise ap.PineRuntimeError("only market entries are expected")
        self.mkt.append(dict(id=id, d=direction, comment=comment, bar=self.bar))
        self.log.append(("mkt", self.bar, id, direction, comment))

    def _open(self, o):
        super()._open(o)           # TP / SL of an open trade at a gap open (no limit orders exist)
        for m in self.mkt:
            if self.trade is not None:
                raise ap.PineRuntimeError("market entry while in a position (no reversal is expected)")
            self.trade = dict(id=m["id"], d=m["d"], px=o, bar=self.bar, lim=None, gap=False, xpx=None, xbar=None, why=None, obar=m["bar"])
            self.log.append(("fill", self.bar, m["id"], m["d"], o))
        self.mkt = []


# ----------------------------------------------------------------------------------------------------------------
def sel_inputs(zones, comb="OR", tims=("TC",), tim="OR"):
    out = {f"zsN{g:02d}": False for g in range(29)}
    for n in zones:
        out[f"zsN{GI[n]:02d}"] = True
    out.update(zsComb=comb, cTim=tim)
    for k, v in zip(("cTA", "cTC", "cTE", "cTD"), KINDS):
        out[k] = v in tims
    return out


def tm_of(sig):
    """sig: set of (kind name, side) -> tmNow (index (kind - 1) * 2 + (LONG 0 / SHORT 1))"""
    out = [False] * 8
    for kind, d in sig or ():
        out[KINDS.index(kind) * 2 + (0 if d == 1 else 1)] = True
    return out


def ustate(u):
    return (u.on, u.hb, u.ht, u.arm, u.aL if u.arm else None, u.aT if u.arm else None, u.w, u.wBar if u.w else None,
            tuple(KINDS[t] for t in range(4) if u.wf[t]) if u.w else ())


def ucount(u):
    return dict(ct=u.nCt, wait=u.nWait, exp=u.nExp, rel=u.nRel, sat=u.nSat, ord=u.nOrd, fill=u.nFill, badon=u.nBadOn, sk=tuple(u.nSk))


class Runner:
    """bars: dicts t, tc, o, h, l, c, feeds by name, m1 / m5, fb, sig (set of (kind, side))."""

    def __init__(self, zones, comb="OR", tims=("TC",), tim="OR", ov=None, src=None, feeds_all=False, with_timing=False):
        s = src if src is not None else read(PINE)
        self.code = compile(prog(s, with_timing), "<ZCTS>", "exec")
        inp = ap.inputs(s)
        inp.setdefault("zcStart", zr.START0)
        ov = dict(ov or {})
        for k in ("zcWarm", "zbWarm1"):
            if k not in ov:
                inp[k] = 0
        inp.update(sel_inputs(zones, comb, tims, tim))
        for k in ov:
            if k not in inp:
                raise KeyError(k)
        inp.update(ov)
        self.inp = inp
        self.with_timing = with_timing
        self.broker = br = MBroker()
        env = ap.make_env(ap.Broker(), [])

        def _insert(arr, i, v):
            if i is None or i < 0 or i > len(arr):
                raise ap.PineRuntimeError("array.insert out of bounds")
            arr.insert(i, v)
        env.update(inp)
        env.update(array__new=lambda n=0, v=None: [v] * n, array__insert=_insert, math__ceil=math.ceil, array__copy=lambda a: list(a),
                   array__indexof=lambda arr, v: arr.index(v) if v in arr else -1, array__includes=lambda arr, v: v in arr,
                   array__fill=lambda arr, v: arr.__setitem__(slice(None), [v] * len(arr)),
                   str__split=lambda s_, sep: s_.split(sep), str__tonumber=zr.tonum, zdProto=10001, math__round_to_mintick=lambda x: round(x / MT) * MT,
                   syminfo__mintick=MT, syminfo__timezone="UTC", hlRun=True, _VARS=set(), _VARIPS=set(), __first__=True,
                   strategy__entry=br.entry, strategy__exit=br.exit, strategy__cancel=br.cancel,
                   strategy__opentrades__entry_id=lambda i: br.trade["id"], strategy__opentrades__entry_bar_index=lambda i: br.trade["bar"],
                   strategy__closedtrades__entry_id=lambda i: br.closed[i]["id"], strategy__closedtrades__entry_bar_index=lambda i: br.closed[i]["bar"],
                   fbFlatBoth=inp["fbFlat"] == "両方向を許可", fbBand=None, labTe15T=None, labTe15B=None, labTe15t=None,
                   labC1=None, labO1=None, labH2=None, labL2=None, tdSetTxt="")
        scratch = dict(env)
        exec(compile(ap.Translator().translate(ap.logical_lines(between(s, SB, SE))), "<sel>", "exec"), scratch)
        self.need = {k: scratch.get(k, False) for k in GATE}       # (an old version has no zaUse4..6)
        self.need.update({k: scratch[k] for k in ("zeUse", "zeUse4", "zeUseD")})
        self.env = env
        self.feeds_all = feeds_all
        self.bi = -1
        self.hist = []
        self.zone_hist = []
        self.chk_n = self.chk_bad = self.anom = 0
        self.tm_hist = []
        self.prev = []

    def step(self, b):
        self.bi += 1
        e, br = self.env, self.broker
        o, h, l, c = b["o"], b["h"], b["l"], b["c"]
        if not (o is None or h is None or l is None or c is None or h < max(o, c) or l > min(o, c)):
            br.run_bar(self.bi, tk(o), tk(h), tk(l), tk(c))
        e.update(time=b["t"], time_close=b.get("tc", b["t"] + M5), bar_index=self.bi, barstate__isconfirmed=True, open=o, high=h, low=l, close=c,
                 zbMa1=b.get("m1"), zbMa2=b.get("m5"), fbBand=b.get("fb"),
                 strategy__position_size=br.position_size, strategy__opentrades=0 if br.trade is None else 1, strategy__closedtrades=len(br.closed))
        if self.with_timing:
            p1 = self.prev[-1] if self.prev else None
            p2 = self.prev[-2] if len(self.prev) > 1 else None
            e.update(labC1=p1["c"] if p1 else None, labO1=p1["o"] if p1 else None, labH2=p2["h"] if p2 else None, labL2=p2["l"] if p2 else None)
        else:
            e["tmNow"] = tm_of(b.get("sig"))
        for f in zr.FEEDS:
            if f not in zs.ZE_SRC:
                e[f] = None if not f.startswith("zgPk") else ""
        for flag, names in GATE.items():
            for f in names:
                if f != "zbMa1" and not f.startswith("zgPk"):
                    e[f] = None
        for flag, names in GATE.items():
            if self.need[flag] or self.feeds_all:
                for f in names:
                    if f != "zbMa1":
                        e[f] = b.get(f) if not f.startswith("zgPk") else b.get(f, "")
            elif flag == "zbUse1":
                e["zbMa1"] = None
        for f in zs.ZE_SRC:
            e[f] = b.get(f)
        br.bar = self.bi
        exec(self.code, e)
        e["__first__"] = False
        self.prev.append(b)
        self.hist.append({u.d: ustate(u) for u in e["ztUs"]})
        self.zone_hist.append(self.zones())
        if not (o is None or h is None or l is None or c is None or h < max(o, c) or l > min(o, c)):
            want = [False] * len(e["ztBadG"])     # the precheck (f_ztFeedChk at the start of the bar) == the states the copied register block set on this bar
            for k in range(4):
                want[9 + k] = e["lbZdStat"][k] in (8, 9)
            for k in range(2):
                want[13 + k] = e["lbZeStat"][k] == 9
            self.chk_n += 1
            self.chk_bad += 0 if list(e["ztBadG"]) == want else 1
            self.anom += sum(want)
        if self.with_timing:
            self.tm_hist.append(list(e["tmNow"]))
        return self

    def run(self, bars):
        for b in bars:
            self.step(b)
        return self

    def __getitem__(self, k):
        return self.env[k]

    def zones(self):
        """the active zones after this bar, as tests/zcs_sim.py's ZCR-9 snapshots (ZB excluded)"""
        out = []
        for g, ix in enumerate(self.env["zsIx"]):
            if g in (3, 4):
                continue
            for z in ix.z:
                out.append((z.id, z.gid, z.sub, z.tb, z.tt, z.inv, z.typ, z.tf))
        return sorted(out)

    def u(self, d):
        return next(x for x in self.env["ztUs"] if x.d == d)

    def counts(self):
        return {u.d: ucount(u) for u in self.env["ztUs"]}

    def trades(self):
        return [(t["id"], t["d"], t["px"], t["bar"], t["xpx"], t["xbar"], t["why"]) for t in self.broker.trades_all()]

    def mkts(self):
        return [x for x in self.broker.log if x[0] == "mkt"]


# ----------------------------------------------------------------------------------------------------------------
# independent oracle (from the spec)
qgid, elig = zs.qgid, zs.elig


def zd_stat(tt, lo, up, t):
    if tt is None:
        return 3
    if tt == 0:
        return 8
    if abs(tt) < 1e11 or abs(tt) >= t or tt != round(tt):
        return 9
    if tt < 0:
        return 2
    if lo is None or up is None or up <= lo:
        return 9
    return 1


def ze_bad(bar, k, tc):
    """True = state 9 (protocol / state / id / time / wave values not plausible) of the ZE timeframe k (0 4H / 1 D)"""
    x = "4" if k == 0 else "D"
    fo, fe, fd, fi, fs, ft = (bar.get(f"ze{x}{c}") for c in "OEDIST")
    if bar.get("zeProto") != 20001:
        return True
    if fs is None or fi is None or ft is None or fd is None:
        return True
    if fs != round(fs) or not 0 <= fs <= 3 or fi != round(fi) or fi < 0:
        return True
    if abs(ft) < 1e11 or ft > tc or ft != round(ft):
        return True
    if fs == 3:
        return fo is None or fe is None or fo == fe or fd not in (1, -1)
    return fo is not None or fe is not None or fd != 0


def bad_gids(bar, G, t, tc):
    out = set()
    for k in range(4):
        if 9 + k in G and zd_stat(bar.get(f"zdT{k + 1}"), bar.get(f"zdL{k + 1}"), bar.get(f"zdU{k + 1}"), t) in (8, 9):
            out.add(9 + k)
    for k in range(2):
        if 13 + k in G and ze_bad(bar, k, tc):
            out.add(13 + k)
    return out


def oracle(bars, prm, snaps, zones, comb, tims, tim):
    br = MBroker()
    half, warm1 = prm["zHalf"], prm["zbWarm1"]
    dep_t, dep_ms, xt, N = ticks(prm["zcDepW"]), prm["zcDepMin"] * M1, ticks(prm["zsX"]), prm["ztN"]
    G = sorted(GI[z] for z in zones)
    AND = comb == "AND" and len(G) > 1
    use_ma = (3 in G, 4 in G)
    dirs = ([1] if prm["ztUseL"] else []) + ([-1] if prm["ztUseS"] else []) if G else []
    U = {d: dict(on=False, hb=None, ht=None, outT=None, keys=[], arm=None, w=None,
                 n=dict(ct=0, wait=0, exp=0, rel=0, sat=0, ord=0, fill=0, badon=0), sk=[0] * 7) for d in dirs}
    badG = set()
    ma = [None, None]
    ma1n = 0
    zprev = []
    hist = []
    nbars = 0

    def zset(snap):
        zz = [dict(id=x[0], gid=x[1], sub=x[2], tb=x[3], tt=x[4], inv=x[5], typ=x[6], tf=x[7]) for x in snap]
        for k in (0, 1):
            if ma[k] is not None:
                zz.append(dict(id=k + 1, gid=3 + k, sub=0, tb=ma[k][0], tt=ma[k][1], inv=False, typ=1, tf=k))
        return zz

    def tuples(zz, d, filt):
        """all candidates [(cl, ct, ids, gs)] (AND: one zone per selected ID with a non-empty common band; OR: one zone)"""
        if not AND:
            return [(z["tb"], z["tt"], (z["id"],), (g,)) for g in G for z in zz if elig(z, g, d) and filt(z, g)]
        lists = [[z for z in zz if elig(z, g, d) and filt(z, g)] for g in G]
        out = []

        def rec(i, cl, ct, ids):
            if i == len(G):
                out.append((cl, ct, tuple(ids), tuple(G)))
                return
            for z in lists[i]:
                a, b = (z["tb"], z["tt"]) if i == 0 else (max(cl, z["tb"]), min(ct, z["tt"]))
                if a <= b:
                    rec(i + 1, a, b, ids + [z["id"]])
        rec(0, None, None, [])
        return out

    def skip(u, r):
        u["sk"][r] += 1

    def anybad(gs):
        return any(g in badG for g in gs)

    for k, bar in enumerate(bars):
        o, h, l, c = bar["o"], bar["h"], bar["l"], bar["c"]
        bad = o is None or h is None or l is None or c is None or h < max(o, c) or l > min(o, c)
        if not bad:
            br.run_bar(k, tk(o), tk(h), tk(l), tk(c))
        br.bar = k
        t, tc = bar["t"], bar.get("tc", bar["t"] + M5)
        for tr in br.trades_all():
            if tr["bar"] == k:
                U[tr["d"]]["n"]["fill"] += 1
        # evidence IDs unusable on this bar (data anomaly of the selected ZD / ZE timeframes; from the spec, independent of the strategy)
        if not bad:
            badG = bad_gids(bar, G, t, tc)
        w0 = {d: U[d]["w"] is not None for d in dirs}
        # (2) waits
        sig = bar.get("sig") or set()
        sats = []
        for d in dirs:
            u = U[d]
            w = u["w"]
            if w:
                for kind in tims:
                    if (kind, d) in sig:
                        w["f"].add(kind)
                ok = (len(tims) > 0 and all(x in w["f"] for x in tims)) if tim == "AND" else any(x in w["f"] for x in tims)
                if ok:
                    sats.append(d)
                elif k - w["bar"] >= N:
                    u["n"]["exp"] += 1
                    u["w"] = None
        live = tc >= prm["zcStart"] and nbars >= prm["zcWarm"]
        for d in sats:
            u = U[d]
            u["n"]["sat"] += 1
            fbv = bar.get("fb")
            fb_ok = not prm["fbUse"] or (fbv is not None and (fbv == d or (fbv == 0 and prm["fbFlat"] == "両方向を許可")))
            if len(sats) > 1:
                skip(u, 2)
            elif bad:
                skip(u, 5)
            elif anybad(g for _, g in u["w"]["zs"]):
                skip(u, 6)
            elif not live:
                skip(u, 4)
            elif br.trade is not None:
                skip(u, 1)
            elif not fb_ok:
                skip(u, 3)
            else:
                oid = "ZCTS-L" if d == 1 else "ZCTS-S"
                br.entry(oid, d)
                br.exit("X" + oid, from_entry=oid, profit=xt, loss=xt)
                u["n"]["ord"] += 1
            u["w"] = None
        # (3) contact (zones valid during this bar)
        zp = zset(zprev)
        byid = {z["id"]: z for z in zp}
        for d in dirs:
            u = U[d]
            if bad:
                u["outT"] = None
            elif u["arm"] is not None and (tk(l) <= u["arm"][1] if d == 1 else tk(h) >= u["arm"][0]) and not anybad(u["arm"][3]):
                a = u["arm"]
                u["n"]["ct"] += 1
                u.update(on=True, outT=None, hb=a[0], ht=a[1], keys=[(a[2], a[3])])
                if u["w"] is not None or w0[d]:
                    skip(u, 0)
                else:
                    u["w"] = dict(bar=k, band=(a[0], a[1]), zs=list(zip(a[2], a[3])), f=set())
                    u["n"]["wait"] += 1
            else:
                if u["arm"] is not None and (tk(l) <= u["arm"][1] if d == 1 else tk(h) >= u["arm"][0]):
                    skip(u, 6)            # reached an armed band whose evidence is unusable on this bar: no contact lock, no wait
                unk = False
                if u["on"]:
                    hull = None
                    allbad = len(u["keys"]) > 0
                    for ids, gs in u["keys"]:
                        allbad = allbad and all(g in badG for g in gs)
                        if anybad(gs):
                            continue              # a candidate with unusable evidence is not a candidate this bar
                        if any(i in (1, 2) and ma[i - 1] is None for i in ids):
                            unk = True
                            continue
                        zz = [byid.get(i) for i in ids]
                        if all(z is not None and elig(z, g, d) for z, g in zip(zz, gs)):
                            cl, ct = max(z["tb"] for z in zz), min(z["tt"] for z in zz)
                            if cl <= ct:
                                hull = (cl, ct) if hull is None else (min(hull[0], cl), max(hull[1], ct))
                    if hull is not None:
                        u["hb"], u["ht"] = hull
                    elif allbad:
                        u.update(on=False, outT=None)     # the lock came only from unusable evidence
                        u["n"]["badon"] += 1
                hT, lT = tk(h), tk(l)
                touched = [x for x in tuples(zp, d, lambda z, g: g not in badG) if x[0] <= hT and x[1] >= lT]
                if touched:
                    u.update(on=True, outT=None, hb=min(x[0] for x in touched), ht=max(x[1] for x in touched), keys=[(x[2], x[3]) for x in touched])
                elif u["on"]:
                    if unk or (u["ht"] >= lT and u["hb"] <= hT):
                        u["outT"] = None
                    else:
                        dist = lT - u["ht"] if lT > u["ht"] else u["hb"] - hT
                        if u["outT"] is None:
                            u["outT"] = t
                        if dist >= dep_t or tc - u["outT"] >= dep_ms:
                            COVER["dep"] = COVER.get("dep", 0) + 1
                            u.update(on=False, outT=None)
            u["arm"] = None
        # (4) zones after this bar
        if not bad:
            zprev = snaps[k]
            m1 = bar.get("m1") if use_ma[0] else None
            v1 = None
            if m1 is not None:
                ma1n += 1
                if ma1n > warm1:
                    v1 = m1
            if use_ma[0]:
                ma[0] = None if v1 is None else (tk(v1 - half), tk(v1 + half))
            if use_ma[1]:
                m5 = bar.get("m5")
                ma[1] = None if m5 is None else (tk(m5 - half), tk(m5 + half))
        zc_ = zset(zprev)
        byc = {z["id"]: z for z in zc_}
        # (5) release a wait whose zone died / changed its evidence ID (ZB zones never die)
        if not bad:
            for d in dirs:
                w = U[d]["w"]
                if w and any(i not in (1, 2) and (byc.get(i) is None or qgid(byc[i]) != g) for i, g in w["zs"]):
                    U[d]["n"]["rel"] += 1
                    U[d]["w"] = None
        # (6) arm
        cT = None if bad else tk(c)
        for d in dirs:
            u = U[d]
            if not bad and not u["on"]:
                def side_ok(z, g):
                    return not (15 <= g <= 18) or (cT > z["tt"] if d == 1 else cT < z["tb"])
                cs = [x for x in tuples(zc_, d, side_ok) if not anybad(x[3])]
                if d == 1:
                    cs = [x for x in cs if x[1] < cT]
                    best = max(cs, key=lambda x: (x[1], x[0], tuple(-i for i in x[2]))) if cs else None
                else:
                    cs = [x for x in cs if x[0] > cT]
                    best = min(cs, key=lambda x: (x[0], x[1], x[2])) if cs else None
                u["arm"] = best
        nbars += 1
        hist.append({d: (U[d]["on"], U[d]["hb"], U[d]["ht"], U[d]["arm"] is not None, U[d]["arm"][0] if U[d]["arm"] else None,
                         U[d]["arm"][1] if U[d]["arm"] else None, U[d]["w"] is not None, U[d]["w"]["bar"] if U[d]["w"] else None,
                         tuple(x for x in KINDS if U[d]["w"] and x in U[d]["w"]["f"])) for d in dirs})
    trades = [(t_["id"], t_["d"], t_["px"], t_["bar"], t_["xpx"], t_["xbar"], t_["why"]) for t_ in br.trades_all()]
    counts = {d: dict(U[d]["n"], sk=tuple(U[d]["sk"])) for d in dirs}
    return dict(hist=hist, trades=trades, counts=counts, broker=br)


def compare(r, orc):
    bad = []
    for k, (a, b) in enumerate(zip(r.hist, orc["hist"])):
        if a != b:
            bad.append(f"bar {k}: {a} vs {b}")
            break
    if len(r.hist) != len(orc["hist"]):
        bad.append("length")
    if r.trades() != orc["trades"]:
        bad.append(f"trades {r.trades()[:4]} vs {orc['trades'][:4]}")
    if r.counts() != orc["counts"]:
        bad.append(f"counts {r.counts()} vs {orc['counts']}")
    return not bad, "; ".join(bad)


def prm_of(r):
    return dict(r.inp)


def uses_new(r):
    return any(r.inp.get(f"zsN{g}") for g in NEW_G)


def snaps_of(bars, r):
    """the zone set after every bar for the oracle: ZCR-9's (tests/zcs_sim.py) when only IDs 0..25 are selected; with a new ZA timeframe
    (26..28, not in ZCR-9) the strategy's own zones (their registration rule is checked separately: N2 the same as ZA-1H / 4H / D)"""
    if uses_new(r):
        return r.zone_hist
    return zs.zcr_snaps(bars, r.need, prm_of(r))


def run_and_oracle(bars, zones, comb="OR", tims=("TC",), tim="OR", ov=None, src=None, **kw):
    r = Runner(zones, comb, tims, tim, ov, src=src, **kw).run(bars)
    orc = oracle(bars, prm_of(r), snaps_of(bars, r), zones, comb, tims, tim)
    return r, orc


# ----------------------------------------------------------------------------------------------------------------
# random data
def add_newza(bars):
    """ZCTS-2: feeds of the new ZA timeframes (as delivered: the confirmed 4 values) made from the existing ones with other prices:
    2H (f4*) = 1H + 3, 8H (f5*) = 4H - 2, 12H (f6*) = D + 1.5 (box IDs and forming flags as the source)"""
    for b in bars:
        for src, dst, off in ((1, 4, 3.0), (2, 5, -2.0), (3, 6, 1.5)):
            for x in "ia":
                if f"f{src}{x}" in b:
                    b[f"f{dst}{x}"] = b[f"f{src}{x}"]
            for x in "ul":
                if b.get(f"f{src}{x}") is not None:
                    b[f"f{dst}{x}"] = round(b[f"f{src}{x}"] + off, 2)
    return bars


NEW_SETUPS = [(["ZA-2H"], "OR"), (["ZA-2H", "ZA-8H"], "AND"), (["ZA-1H", "ZA-2H", "ZA-12H"], "AND"), (["ZA-8H", "ZA-12H", "ZC-D"], "OR"),
              (["ZA-2H", "ZC-1H"], "AND"), (["ZA-12H", "ZA-D", "ZB-5m"], "AND"), (["ZA-8H", "ZA-4H"], "OR"), (["ZA-2H", "ZA-8H", "ZA-12H", "ZC-4H"], "AND")]


def add_sig(bars, seed, p=0.06):
    rnd = random.Random(seed * 13 + 7)
    for b in bars:
        b["sig"] = {(kd, d) for kd in KINDS for d in (1, -1) if rnd.random() < p}
    return bars


POOL = [3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 14, 15, 16, 22, 23, 0, 1, 2, 19]
OVS = [dict(), dict(zsX=5, zcDepW=3.0, zcDepMin=15, ztN=3), dict(zsX=10, zHalf=1.0, fbUse=True, ztN=8),
       dict(zHalf=3.0, zcDepMin=20, fbUse=True, fbFlat="両方向を許可", zbWarm1=200, ztN=4),
       dict(zsX=5, zHalf=0.5, zcDepW=1.5, zcDepMin=10, zcWarm=300, ztN=2), dict(zsX=10, zcMax=3, ztN=6, zcStart=T0 + 400 * M5, ztUseS=False),
       dict(ztN=16, zcDepW=1.0, zcDepMin=10, zsX=5)]


def random_setup(seed, j=0):
    """setup j (0..2) of a seed: zones (k = 1..5 evidence IDs), AND / OR, timings, AND / OR, overrides"""
    rnd = random.Random(seed * 101 + j * 17 + 3)
    k = [[1, 2, 3], [2, 3, 4], [2, 3, 5], [1, 2, 3], [2, 4, 3], [3, 2, 1]][seed % 6][j % 3]
    pool = POOL if (seed + j) % 4 else list(range(26))
    if j == 2 and seed % 2 == 0:
        pool, k = [3, 4, 5, 6, 7, 8], 3 + seed % 4 // 2      # AND of 3 / 4 among ZB / ZC (dense)
    zones = [GN[g] for g in sorted(rnd.sample(pool, k))]
    comb = "AND" if (seed + j) % 3 or (j == 2 and seed % 2 == 0) else "OR"
    tims = tuple(sorted(rnd.sample(KINDS, rnd.choice([1, 2, 2, 3, 4])), key=KINDS.index))
    tim = "AND" if (seed + j) % 2 else "OR"
    if j == 3:      # ZCTS-2: the new ZA timeframes (single / AND 2 / AND 3+ / OR / with other kinds)
        zones, comb = NEW_SETUPS[seed % len(NEW_SETUPS)]
    return zones, comb, tims, tim, OVS[6] if j == 1 and seed % 3 == 0 else OVS[(seed + j) % 6]


SNAP_CACHE = {}
RANDOM_REF = {}


def add_anom(bars, seed):
    """data anomalies (ZCTS-1b): runs of bars with a ZD timeframe's time = 0 (state 8 = external OFF; the old POC is kept) and with a wrong
    ZE protocol (state 9; the old Fibonacci zones are kept)"""
    rnd = random.Random(seed * 29 + 11)
    n = len(bars)
    for _ in range(6):
        a, ln, k = rnd.randrange(n), rnd.randint(10, 80), rnd.randint(1, 4)
        for b in bars[a:a + ln]:
            b[f"zdT{k}"] = 0.0
    for _ in range(4):
        a, ln = rnd.randrange(n), rnd.randint(10, 80)
        for b in bars[a:a + ln]:
            b["zeProto"] = 0
    return bars


def random_case(seed, src=None, n5=2000, j=0):
    bars = add_newza(add_anom(add_sig(zs.zcs_bars(seed, n5), seed), seed))
    zones, comb, tims, tim, ov = random_setup(seed, j)
    r = Runner(zones, comb, tims, tim, ov, src=src).run(bars)
    key = (seed, n5, tuple(sorted(r.need.items())), r.inp["zHalf"], r.inp["zcMax"], r.inp["zbWarm1"])
    if key not in SNAP_CACHE:
        SNAP_CACHE[key] = snaps_of(bars, r)
    orc = oracle(bars, prm_of(r), SNAP_CACHE[key], zones, comb, tims, tim)
    return bars, (zones, comb, tims, tim, ov), r, orc


def next_open(bars, k):
    """(bar, open in ticks) of the first valid bar after bar k (the bar a market order sent at k's close fills on)"""
    for i in range(k + 1, len(bars)):
        b = bars[i]
        o, h, l, c = b["o"], b["h"], b["l"], b["c"]
        if not (o is None or h is None or l is None or c is None or h < max(o, c) or l > min(o, c)):
            return i, tk(o)
    return None


def random_vs_oracle(seeds):
    tot = {}
    zok, zdet = True, ""
    for seed, j in [(sd, jj) for sd in seeds for jj in range(4)]:
        bars, setup, r, orc = random_case(seed, j=j)
        ok, det = compare(r, orc)
        cn = r.counts()
        for d, c in cn.items():
            for kk, v in c.items():
                if kk == "sk":
                    for i, x in enumerate(v):
                        tot[f"sk{i}"] = tot.get(f"sk{i}", 0) + x
                else:
                    tot[kk] = tot.get(kk, 0) + v
        tr = r.trades()
        tot["trades"] = tot.get("trades", 0) + len(tr)
        tot["tp"] = tot.get("tp", 0) + sum(1 for x in tr if x[6] == "TP")
        tot["sl"] = tot.get("sl", 0) + sum(1 for x in tr if x[6] == "SL")
        tot["gapx"] = tot.get("gapx", 0) + sum(1 for x in tr if x[6] in ("TP", "SL") and abs(x[4] - x[2]) != ticks(r.inp["zsX"]))
        tot["nodes"] = max(tot.get("nodes", 0), r["st"].maxNode)
        tot["fill_next_open"] = tot.get("fill_next_open", 0) + sum(1 for t in r.broker.trades_all() if next_open(bars, t["obar"]) == (t["bar"], t["px"]))
        if setup[1] == "AND" and len(setup[0]) >= 2:
            tot["and_wait"] = tot.get("and_wait", 0) + sum(c["wait"] for c in cn.values())
        if setup[1] == "AND" and len(setup[0]) >= 3:
            tot["and3_wait"] = tot.get("and3_wait", 0) + sum(c["wait"] for c in cn.values())
        if setup[3] == "AND" and len(setup[2]) >= 2:
            tot["timand_sat"] = tot.get("timand_sat", 0) + sum(c["sat"] for c in cn.values())
        tot["chk_n"] = tot.get("chk_n", 0) + r.chk_n
        tot["chk_bad"] = tot.get("chk_bad", 0) + r.chk_bad
        tot["anom"] = tot.get("anom", 0) + r.anom
        if uses_new(r):
            tot["new_wait"] = tot.get("new_wait", 0) + sum(c["wait"] for c in cn.values())
            tot["new_ord"] = tot.get("new_ord", 0) + sum(c["ord"] for c in cn.values())
            tot["new_zones"] = tot.get("new_zones", 0) + sum(r["zcNZone"][g] for g in NEW_G)
        elif zok:
            ref = RANDOM_REF.get((seed, j))
            if ref is None:
                ref = zs.zcr_snaps(bars, r.need, prm_of(r))
            if r.zone_hist != ref:
                k_ = next(i for i, (a_, b_) in enumerate(zip(r.zone_hist, ref)) if a_ != b_)
                zok, zdet = False, f"seed {seed}-{j} bar {k_}: {r.zone_hist[k_][:3]} vs {ref[k_][:3]}"
        check(f"C 乱数 seed {seed}-{j} == オラクル ({setup[0]} {setup[1]} / {setup[2]} {setup[3]} / {setup[4]})", ok and len(r.hist) == len(bars),
              f"counts={cn} trades={len(tr)} | {det}")
    check("C 新しい根拠 (ZA-2H / 8H / 12H) を選ばない乱数系列では、毎足の有効 Zone (ID・根拠 ID・向き・帯・iFVG) が ZCR-9 の Zone (tests/zcs_sim.py の写し) と一致 "
          "(根拠 ID 0..25 の範囲は不変)", zok, zdet)
    need = dict(new_wait=20, new_ord=5, new_zones=20, ct=150, wait=100, exp=40, rel=3, sat=40, ord=25, fill=25, sk0=2, sk1=3, sk3=5, sk6=1, badon=3, anom=200, trades=25, tp=8, sl=8, and_wait=20, and3_wait=5, timand_sat=5)
    check("C 乱数系列の合計で各機能が使われている (接触・待機開始・期限切れ・Zone 失効で解除・成立・発注・約定・見送り (待機中・保有中・フィルター・データ異常)・TP / SL・"
          "AND 2 根拠以上 / 3 根拠以上の待機・タイミング AND の成立)、約定はすべて発注した足の次の (有効な) 足の始値",
          all(tot.get(k, 0) >= v for k, v in need.items()) and tot["fill_next_open"] == tot["fill"],
          str({k: (tot.get(k, 0), v) for k, v in need.items() if tot.get(k, 0) < v}) + " " + str(tot))
    check("C データ異常の判定 (足の処理の最初の f_ztFeedChk) は、写しの登録ブロックがその足で決める ZD / ZE の状態 (zdBad = 8 / 9・zeBad = 9) と毎足一致 "
          "(乱数系列に ZD の時刻 0・ZE の protocol 不正の区間を入れて確認)",
          tot["chk_bad"] == 0 and tot["anom"] >= 200 and tot["chk_n"] > 10000, str(tot))
    COVER.update(tot)


# ----------------------------------------------------------------------------------------------------------------
# fixed cases
def rows_bars(rows, feeds0, start=4310.0, feeds=None, sig=None, extra=None):
    bars = zr.bars_from_rows(rows, feeds0, start=start, feeds=feeds)
    for i, b in enumerate(bars):
        b["sig"] = set((sig or {}).get(i, ()))
        for k, v in ((extra or {}).get(i, {})).items():
            b[k] = v
    return bars


BASE = zr.merge(zr.zc(2, 1, 4300.0), zr.zc(3, -1, 4301.0))      # ZC-D 4298..4302, ZC-W 4299..4303 -> common 4299..4302
UP = (4310, 4312, 4306, 4308)
FLAT = lambda p: (p, p + 0.5, p - 0.5, p)        # noqa: E731
TOUCH = (4306, 4307, 4301.5, 4305)               # low 4301.5 <= 4302: touches the LONG band top of BASE
P02, P99 = tk(4302), tk(4299)


def fixed_suite(src=None):
    res = []

    def ck(name, ok, det=""):
        res.append((name, bool(ok), det))

    def run(zones, bars, comb="OR", tims=("TC",), tim="OR", ov=None, **kw):
        return Runner(zones, comb, tims, tim, ov, src=src, **kw).run(bars)

    def orc_ok(r, bars, zones, comb="OR", tims=("TC",), tim="OR"):
        o = oracle(bars, prm_of(r), snaps_of(bars, r), zones, comb, tims, tim)
        return compare(r, o)

    L = lambda kind: (kind, 1)        # noqa: E731
    S = lambda kind: (kind, -1)       # noqa: E731
    # F1 a single zone (ZC-D 4298..4302): armed at the top after bar 1, contact at bar 2 (low 4301.5), wait 1..6 = bars 3..8,
    #    TC LONG at bar 5 -> market at the close of bar 5, filled at bar 6's open, TP = fill + 15
    rows = [UP, TOUCH, UP, UP, UP, (4308, 4309, 4307, 4308), (4308, 4324, 4307, 4323)]
    b1 = rows_bars(rows, zr.zc(2, 1, 4300.0), sig={5: [L("TC")]})
    r = run(["ZC-D"], b1)
    ok, det = orc_ok(r, b1, ["ZC-D"])
    u = r.u(1)
    ck("F1 Zone 単独 (ZC-D 4298〜4302): 終値が帯より上で上端 4302 を武装 → 次の足の安値 4301.5 で接触 → 待機。3 本目の TC (LONG) で成立 → 成行は次の足の始値 4308 で約定、"
       "TP = 約定価格 + 15 = 4323。オラクルと一致",
       r.hist[1][1][3:6] == (True, tk(4298), P02) and r.hist[2][1][6:8] == (True, 2)
       and r.trades() == [("ZCTS-L", 1, tk(4308), 6, tk(4323), 7, "TP")] and u.nCt == 1 and u.nWait == 1 and u.nOrd == 1 and ok,
       f"{r.hist[:3]} {r.trades()} {det}")
    lg = r.mkts()
    ex = [x for x in r.broker.log if x[0] == "exit"]
    ck("F1 注文: 成行 (strategy.entry に limit なし)・ID ZCTS-L・コメントに方向・起点の根拠・帯・接触からの本数・成立したタイミング。SL / TP = profit = loss = 1500 ティック",
       lg and lg[0][1] == 5 and lg[0][2] == "ZCTS-L" and lg[0][4] == "L ZC-D 4298-4302 +3 TC" and ex and ex[0][4:6] == (1500, 1500), f"{lg} {ex}")
    # F2 AND of 2 (ZC-D x ZC-W, common 4299..4302): armed at 4302 (the common top), contact, TC -> order
    b2 = rows_bars([UP, TOUCH, UP, (4308, 4309, 4307, 4308)], BASE, sig={3: [L("TC")]})
    r = run(["ZC-D", "ZC-W"], b2, "AND")
    ok, det = orc_ok(r, b2, ["ZC-D", "ZC-W"], "AND")
    ck("F2 2 根拠 AND (ZC-D 4298〜4302 × ZC-W 4299〜4303): 共通帯 4299〜4302 の上端 4302 を武装、接触で待機 (起点 = 共通帯・2 つの Zone)、TC で発注。オラクルと一致",
       r.hist[0][1][3:6] == (True, P99, P02) and r.hist[2][1][6:8] == (True, 2) and len(r.mkts()) == 1 and ok, f"{r.hist[:3]} {det}")
    # F3 AND of 3 (+ ZD-D 4299.5..4303.5 by default half 2 around center 4301.5): common 4299.5..4302 ; ZA etc not selected
    f3 = zr.merge(BASE, zr.zd(2, 4301.5))
    b3 = rows_bars([UP, TOUCH, UP, UP], f3, sig={3: [L("TC")]})
    r = run(["ZC-D", "ZC-W", "ZD-D"], b3, "AND")
    ok, det = orc_ok(r, b3, ["ZC-D", "ZC-W", "ZD-D"], "AND")
    b3b = rows_bars([UP, TOUCH, UP, UP], zr.merge(BASE, zr.zd(2, 4306.5)), sig={3: [L("TC")]})
    r2 = run(["ZC-D", "ZC-W", "ZD-D"], b3b, "AND")
    ck("F3 3 根拠 AND (ZC-D × ZC-W × ZD-D 4299.5〜4303.5): 3 つ全部の共通帯 4299.5〜4302 を武装・接触・発注。ZD-D を 4304.5〜4308.5 に置くと 3 つの共通帯が無く"
       "武装も待機もしない (2 つだけ重なっても不可)",
       r.hist[0][1][3:6] == (True, tk(4299.5), P02) and len(r.mkts()) == 1 and ok and not any(h[1][3] for h in r2.hist)
       and r2.u(1).nWait == 0 and not r2.mkts(), f"{r.hist[:2]} {r2.hist[:2]} {det}")
    # F4 no common band: A and B touched at different times (no accumulation); OR with the same zones does start a wait
    nov = zr.merge(zr.zc(2, 1, 4300.0), zr.zc(3, -1, 4290.0))          # ZC-D 4298..4302, ZC-W 4288..4292
    rows4 = [UP, TOUCH, (4305, 4306, 4300, 4301), (4301, 4302, 4291, 4295), (4295, 4300, 4294, 4299), (4299, 4300, 4298, 4299)]
    b4 = rows_bars(rows4, nov, sig={i: [L("TC"), S("TC")] for i in range(1, 7)})
    r = run(["ZC-D", "ZC-W"], b4, "AND")
    ro = run(["ZC-D", "ZC-W"], b4, "OR")
    ok, det = orc_ok(r, b4, ["ZC-D", "ZC-W"], "AND")
    ck("F4 共通帯が無い AND (ZC-D 4298〜4302 と ZC-W 4288〜4292): 別々の時刻に両方へ触れても武装・接触・待機・発注しない。同じ系列の OR は接触して待機する",
       all(not h[d][3] and not h[d][6] for h in r.hist for d in h) and not r.mkts() and sum(c["wait"] for c in r.counts().values()) == 0
       and ro.u(1).nWait >= 1 and ok, f"{r.counts()} {ro.counts()} {det}")
    # F5 OR: the nearest band is armed; one touch of two bands (ZC-D 4298..4302 and ZC-W 4299..4303 touched together) = one contact
    b5 = rows_bars([UP, (4306, 4307, 4298, 4305), UP, UP], BASE, sig={3: [L("TC"), L("TE")]})
    r = run(["ZC-D", "ZC-W"], b5, "OR", tims=("TC", "TE"))
    ok, det = orc_ok(r, b5, ["ZC-D", "ZC-W"], "OR", ("TC", "TE"))
    ck("F5 OR: 方向ごとに最も近い帯 1 つ (ZC-W 4299〜4303 の上端 4303) を武装。1 本の足で 2 つの帯に触れても接触 1 件・待機 1 件。同じ足の TC と TE で発注は 1 回",
       r.hist[0][1][3:6] == (True, P99, tk(4303)) and r.u(1).nCt == 1 and r.u(1).nWait == 1 and len(r.mkts()) == 1 and ok, f"{r.hist[:2]} {r.counts()} {det}")
    # F6 unselected zones do not change anything (adding / removing ZD-D and ZA-D zones overlapping the band)
    ex6 = zr.merge(BASE, zr.zd(2, 4300.5, half=0.5), zr.za(2, 4300.8, 4296.0, 7))
    rows6 = [UP, TOUCH, UP, (4308, 4309, 4300.5, 4302), (4302, 4303, 4290, 4291), UP]
    sig6 = {3: [L("TC")], 5: [S("TC")]}
    ra = run(["ZC-D", "ZC-W"], rows_bars(rows6, BASE, sig=sig6), "AND")
    rb = run(["ZC-D", "ZC-W"], rows_bars(rows6, ex6, sig=sig6), "AND", feeds_all=True)
    ck("F6 選択外の Zone (ZD-D 4300〜4301・ZA-D の辺) を追加しても (取得値を全部与えても)、武装・接触・待機・発注・取引は同じ (帯を狭めない・条件を変えない)",
       ra.hist == rb.hist and ra.trades() == rb.trades() and ra.counts() == rb.counts() and ra.u(1).nWait == 1, f"{ra.hist[:3]} {rb.hist[:3]}")
    # F7 timing AND over different bars: TA at wait bar 2, TC at wait bar 4 -> satisfied at bar 4
    rows7 = [UP, TOUCH] + [UP] * 6
    b7 = rows_bars(rows7, BASE, sig={4: [L("TA")], 6: [L("TC")]})
    r = run(["ZC-D"], b7, tims=("TA", "TC"), tim="AND")
    ok, det = orc_ok(r, b7, ["ZC-D"], "OR", ("TA", "TC"), "AND")
    ck("F7 タイミング AND が別々の足で成立 (接触後 2 本目 TA・4 本目 TC) → 4 本目の確定で成立・発注 (TA の成立を待機中だけ記憶)",
       r.hist[4][1][8] == ("TA",) and r.mkts() and r.mkts()[0][1] == 6 and r.u(1).nSat == 1 and ok, f"{r.hist[3:7]} {r.mkts()} {det}")
    # F8 signals before the contact and on the contact bar are not used
    b8 = rows_bars([UP, TOUCH, UP, UP, UP, UP, UP, UP, UP], BASE, sig={1: [L("TA")], 2: [L("TC"), L("TA")], 3: [L("TC")]})
    r = run(["ZC-D"], b8, tims=("TA", "TC"), tim="AND")
    b8b = rows_bars([UP, TOUCH, UP, UP], BASE, sig={2: [L("TC")]})
    r2 = run(["ZC-D"], b8b)
    ck("F8 接触前 (0 本目より前) の合図と接触足 (0 本目) の合図は採用しない: 接触前の TA・接触足の TA / TC があっても 1 本目の TC だけでは AND 不成立 (期限切れ)。"
       "OR で接触足だけに TC → 発注なし",
       not r.mkts() and r.u(1).nExp == 1 and r.hist[3][1][8] == ("TC",) and not r2.mkts() and r2.hist[2][1][6], f"{r.hist[:5]} {r2.hist}")
    # F9 N-th bar valid, N+1 not (N = 6: contact bar 2 -> bars 3..8)
    rows9 = [UP, TOUCH] + [UP] * 8
    r_n = run(["ZC-D"], rows_bars(rows9, BASE, sig={8: [L("TC")]}))
    r_n1 = run(["ZC-D"], rows_bars(rows9, BASE, sig={9: [L("TC")]}))
    r_n3 = run(["ZC-D"], rows_bars(rows9, BASE, sig={5: [L("TC")]}), ov=dict(ztN=3))
    ck("F9 待機本数 N = 6: 接触足 2 → 6 本目 (足 8) の合図は有効 (発注)、7 本目 (足 9) は無効 (足 8 で期限切れ)。N = 3 なら足 5 が最後",
       len(r_n.mkts()) == 1 and r_n.mkts()[0][1] == 8 and not r_n1.mkts() and r_n1.u(1).nExp == 1 and not r_n1.hist[8][1][6]
       and r_n1.hist[7][1][6] and len(r_n3.mkts()) == 1, f"{r_n.mkts()} {r_n1.hist[6:10]}")
    # F10 after an expiry no flag is left: TA in wait 1, expiry; the next wait gets only TC -> no order
    rows10 = [UP, TOUCH, UP, UP, (4308, 4309, 4320, 4320) if False else (4308, 4316, 4307, 4315), (4315, 4316, 4314, 4315),
              (4315, 4316, 4314, 4315), (4315, 4316, 4314, 4315), (4315, 4316, 4301.5, 4306), UP, UP]
    b10 = rows_bars(rows10, BASE, sig={3: [L("TA")], 9: [L("TC")], 10: [L("TC")]})
    r = run(["ZC-D"], b10, tims=("TA", "TC"), tim="AND", ov=dict(ztN=3))
    ok, det = orc_ok(r, b10, ["ZC-D"], "OR", ("TA", "TC"), "AND")
    ck("F10 期限切れで成立履歴をリセット: 1 回目の待機で TA 成立 → 期限切れ。離脱 → 2 回目の接触の待機では TC だけ → AND 不成立 (前の TA を持ち越さない)",
       r.u(1).nWait == 2 and r.u(1).nExp >= 1 and not r.mkts() and ok, f"{r.counts()} {r.hist} {det}")
    # F11 an extra contact during a wait does not extend it (departure by 5$ then a new touch while waiting)
    rows11 = [UP, TOUCH, (4308, 4313, 4307.5, 4312), (4312, 4313, 4301.0, 4306), UP, UP, UP, UP, UP, UP]
    b11 = rows_bars(rows11, BASE, sig={9: [L("TC")]})
    r = run(["ZC-D"], b11, ov=dict(ztN=6))
    ok, det = orc_ok(r, b11, ["ZC-D"])
    ck("F11 待機中の追加接触 (離脱後に再び武装した帯へ到達) は待機を延長も置換もしない: 見送り「待機中の接触」に数え、最初の接触から 6 本目 (足 8) で期限切れ。"
       "足 9 の合図では発注しない",
       r.u(1).nCt == 2 and r.u(1).nWait == 1 and r.u(1).nSk[0] == 1 and r.hist[8][1][6] is False and r.u(1).nExp == 1 and not r.mkts() and ok,
       f"{r.hist} {r.counts()} {det}")
    # F12 LONG and SHORT satisfied on the same bar -> both skipped; multiple timings on one bar -> one order
    both = zr.merge(zr.zc(2, 1, 4300.0), zr.zc(1, 1, 4320.0))        # ZC-D 4298..4302 (LONG below), ZC-4H 4318..4322 (SHORT above)
    b12 = rows_bars([(4310, 4311, 4309, 4310), (4310, 4318.5, 4301.5, 4310), UP, (4310, 4311, 4309, 4310)], both,
                    sig={3: [L("TC"), S("TC")]})
    r = run(["ZC-D", "ZC-4H"], b12, "OR")
    ok, det = orc_ok(r, b12, ["ZC-D", "ZC-4H"], "OR")
    ck("F12 LONG と SHORT の待機が同じ足で成立 → 両方見送り (理由「両方向同時」、反転・同時保有なし)。オラクルと一致",
       r.u(1).nSat == 1 and r.u(-1).nSat == 1 and r.u(1).nSk[2] == 1 and r.u(-1).nSk[2] == 1 and not r.mkts() and ok, f"{r.counts()} {det}")
    # F13 SL / TP from the actual fill price incl. a gap open (no relocation to the band)
    b13 = rows_bars([UP, TOUCH, UP, (4320, 4321, 4319, 4320), (4320, 4336, 4318, 4335)], BASE, sig={3: [L("TC")]})
    r = run(["ZC-D"], b13)
    b13b = rows_bars([UP, TOUCH, UP, (4296, 4297, 4295, 4296), (4296, 4297, 4270, 4275)], BASE, sig={3: [L("TC")]})
    r2 = run(["ZC-D"], b13b, ov=dict(zsX=10))
    b13c = rows_bars([UP, TOUCH, UP, (4308, 4309, 4307, 4308), (4280, 4281, 4278, 4279)], BASE, sig={3: [L("TC")]})
    r3 = run(["ZC-D"], b13c)
    ck("F13 SL / TP は実約定価格から: ギャップで始値 4320 に約定 → TP 4335 (帯の 4302 基準ではない)。始値 4296 に約定・X = 10 → SL 4286。"
       "保有中に次の始値が SL を越えた (4280) → その始値で決済 (損失は X より大きい)",
       r.trades() == [("ZCTS-L", 1, tk(4320), 4, tk(4335), 5, "TP")] and r2.trades() == [("ZCTS-L", 1, tk(4296), 4, tk(4286), 5, "SL")]
       and r3.trades() == [("ZCTS-L", 1, tk(4308), 4, tk(4280), 5, "SL")], f"{r.trades()} {r2.trades()} {r3.trades()}")
    # F14 zone dying on the signal bar: the signal is processed first; a wait whose zone died earlier is released
    fv = zr.merge(zr.zf(0, T0 - 12 * M5, 4310.0, d=1, top=4303.0, bot=4296.0))
    rows14 = [UP, (4306, 4307, 4302.5, 4305), UP, UP, UP]
    b14 = rows_bars(rows14, fv, feeds={3: zr.zf(0, T0 - 6 * M5, 4290.0)}, sig={3: [L("TC")]})
    r = run(["ZF-FVG-1H"], b14)
    b14b = rows_bars(rows14, fv, feeds={3: zr.zf(0, T0 - 6 * M5, 4290.0)}, sig={4: [L("TC")]})
    r2 = run(["ZF-FVG-1H"], b14b)
    ok, det = orc_ok(r2, b14b, ["ZF-FVG-1H"])
    ck("F14 起点の Zone (上昇 FVG) が iFVG に変わる足と TC が同じ足 → 合図を先に処理して発注。合図が次の足なら、変わった足で待機を解除して発注しない (Zone 失効で解除 1)",
       len(r.mkts()) == 1 and r.mkts()[0][1] == 3 and not r2.mkts() and r2.u(1).nRel == 1 and ok, f"{r.hist} {r2.hist} {det}")
    # F15 holding / filter / start skip
    rows15 = [UP, TOUCH, UP, UP, (4310, 4316, 4307.5, 4315), (4315, 4316, 4301.5, 4306), (4306, 4310, 4304, 4309), UP]
    b15 = rows_bars(rows15, BASE, sig={3: [L("TC")], 7: [L("TC")]})
    r = run(["ZC-D"], b15, ov=dict(zsX=15, zcDepW=5.0))
    rf = run(["ZC-D"], rows_bars([UP, TOUCH, UP, UP], BASE, sig={3: [L("TC")]}, extra={i: {"fb": -1} for i in range(5)}), ov=dict(fbUse=True))
    rs = run(["ZC-D"], rows_bars([UP, TOUCH, UP, UP], BASE, sig={3: [L("TC")]}), ov=dict(zcWarm=4))
    ck("F15 見送り: 上位足が赤 (SHORT のみ) → LONG は「上位足フィルター」、助走中 → 「発注開始前・助走」。どちらも待機は終了 (後で遅れて入らない)",
       not rf.mkts() and rf.u(1).nSk[3] == 1 and not rf.hist[-1][1][6] and not rs.mkts() and rs.u(1).nSk[4] == 1, f"{rf.counts()} {rs.counts()}")
    ok, det = orc_ok(r, b15, ["ZC-D"])
    ck("F15 保有中 (足 4 の始値 4310 で約定) に離脱 → 再接触した待機が成立 → 見送り「保有中」(追加・反転なし、その待機は終了)。オラクルと一致",
       r.u(1).nOrd == 1 and r.u(1).nWait == 2 and r.u(1).nSk[1] == 1 and len(r.trades()) == 1 and r.trades()[0][4] is None and ok,
       f"{r.counts()} {r.trades()} {det}")
    # F16 re-entry only after a departure: touch, (no departure) touch again -> no new contact; after 5$ away -> new contact
    rows16 = [UP, TOUCH, (4305, 4306, 4302.5, 4305), (4305, 4306, 4301.8, 4305), (4308, 4313, 4307.5, 4312), (4312, 4313, 4301.5, 4306)]
    b16 = rows_bars(rows16, BASE)
    r = run(["ZC-D"], b16, ov=dict(ztN=1))
    ok, det = orc_ok(r, b16, ["ZC-D"])
    ck("F16 再エントリー (ZCS の離脱規則): 接触中は武装しない (帯の近くに居続けても、待機が終わっても新しい接触にならない)。帯から 5 ドル以上離れて離脱した足の終わりに"
       "武装し、次の到達で 2 回目の接触・待機",
       r.u(1).nCt == 2 and r.u(1).nWait == 2 and r.hist[4][1][0] and not r.hist[4][1][3] and not r.hist[5][1][0] and r.hist[5][1][3]
       and r.hist[6][1][6:8] == (True, 6) and ok, f"{r.hist} {r.counts()} {det}")
    # F17 direction OFF / no zone selected
    r = run(["ZC-D"], rows_bars([UP, TOUCH, UP], BASE, sig={3: [L("TC")]}), ov=dict(ztUseL=False))
    r0 = run([], rows_bars([UP, TOUCH, UP], BASE, sig={3: [L("TC")]}))
    ck("F17 LONG を OFF → LONG の武装・接触・待機なし (SHORT だけ)。Zone を 1 つも選ばない (初期) → 何もしない",
       [u.d for u in r["ztUs"]] == [-1] and not r.mkts() and r0["ztUs"] == [] and not r0.mkts() and not any(r0.need.values()), f"{r.hist}")
    # F18 SHORT mirrored
    b18 = rows_bars([(4290, 4292, 4288, 4291), (4291, 4300, 4290, 4295), (4295, 4296, 4290, 4291), (4291, 4292, 4275, 4276)], BASE, start=4290.0,
                    sig={3: [S("TE")]})
    r = run(["ZC-D", "ZC-W"], b18, "AND", tims=("TE",))
    ck("F18 SHORT: 終値が帯より下 → 共通帯の下端 4299 を武装、高値 4300 で接触、TE (SHORT) で発注 → 次の始値 4291 で約定、TP 4276",
       r.hist[0][-1][3:6] == (True, P99, P02) and r.trades() == [("ZCTS-S", -1, tk(4291), 4, tk(4276), 4, "TP")], f"{r.hist} {r.trades()}")
    # F19 unselected timing kinds are ignored; the opposite direction's signal is ignored
    r = run(["ZC-D"], rows_bars([UP, TOUCH, UP, UP, UP], BASE, sig={3: [L("TA"), S("TC")], 4: [L("TD")]}), tims=("TC",))
    ck("F19 選んでいないタイミング (TA・TD) と逆方向 (SHORT の TC) の合図は LONG の待機に使わない", not r.mkts() and r.hist[4][1][8] == (), f"{r.hist}")
    # F20 normal FVG: the close must be outside the FVG (LONG above its top), as ZCS
    fvz = zr.merge(zr.zc(2, 1, 4300.0), zr.zf(0, T0 - 12 * M5, 4310.0, d=1, top=4310.0, bot=4290.0))
    r = run(["ZC-D", "ZF-FVG-1H"], rows_bars([FLAT(4305)], fvz, start=4305.0), "AND")
    r2 = run(["ZC-D", "ZF-FVG-1H"], rows_bars([FLAT(4312)], fvz, start=4312.0), "AND")
    ck("F20 通常 FVG (上昇 4290〜4310) × ZC-D の AND: 終値 4305 (共通帯 4298〜4302 より上だが FVG の中) では武装しない。終値 4312 (FVG の上) なら 4302 を武装 (ZCS と同じ)",
       not r.hist[0][1][3] and not r.hist[1][1][3] and r2.hist[0][1][3:6] == (True, tk(4298), P02), f"{r.hist} {r2.hist}")
    # F21 AND ties: two candidates with the same top (4300): the higher bottom wins (ZCS order: top, then bottom, then IDs)
    tie = zr.merge(zr.zc(2, 1, 4298.0), zr.zc(3, -1, 4299.0), zr.zc(3, 1, 4301.0))   # ZC-D 4296..4300, ZC-W 4297..4301 / 4299..4303
    b21 = rows_bars([FLAT(4310)], tie, start=4310.0)
    r = run(["ZC-D", "ZC-W"], b21, "AND")
    ok, det = orc_ok(r, b21, ["ZC-D", "ZC-W"], "AND")
    ck("F21 AND で上端が同じ候補が 2 つ (4297〜4300 と 4299〜4300): 下端が高い 4299〜4300 を武装 (ZCS の f_zsBest と同じ順)。オラクルと一致",
       r.hist[0][1][3:6] == (True, tk(4299), tk(4300)) and ok, f"{r.hist} {det}")
    # F22 contact band = the range of all touched candidates (ZCS): touching ZC-D 4304..4308 and ZC-W 4298..4302 -> 4298..4308
    two = zr.merge(zr.zc(2, 1, 4306.0), zr.zc(3, -1, 4300.0))
    rows22 = [(4315, 4316, 4312, 4313), (4313, 4314, 4307, 4310), (4310, 4310, 4300, 4301), (4297.5, 4297.8, 4296, 4297), (4297, 4297.8, 4296, 4297)]
    b22 = rows_bars(rows22, two, start=4315.0)
    r = run(["ZC-D", "ZC-W"], b22, "OR", ov=dict(ztN=1))
    ok, det = orc_ok(r, b22, ["ZC-D", "ZC-W"], "OR")
    ck("F22 接触の帯 = 触れた候補帯の範囲 (ZCS): 2 つの帯 (4304〜4308・4298〜4302) に触れた後は 4298〜4308。下端の 0.2 ドル外側では離脱しない (5 ドル未満)",
       r.hist[3][1][:3] == (True, tk(4298), tk(4308)) and r.hist[4][1][0] and r.hist[5][1][0] and ok, f"{r.hist} {det}")
    # ---- ZCTS-1b (1): a wait that ends on a bar does not let that bar's contact start a new one
    rowsG = [UP, TOUCH, (4308, 4313, 4307.5, 4312), (4312, 4313, 4308, 4312), (4312, 4313, 4301.0, 4306), UP, UP, UP]
    rg1 = run(["ZC-D"], rows_bars(rowsG, BASE, sig={6: [L("TC")]}), ov=dict(ztN=3))
    rg2 = run(["ZC-D"], rows_bars(rowsG, BASE, sig={5: [L("TC")], 6: [L("TC")]}), ov=dict(ztN=3))
    rg3 = run(["ZC-D"], rows_bars(rowsG, BASE, sig={6: [L("TC")]}), ov=dict(ztN=2))
    okg1, dg1 = orc_ok(rg1, rows_bars(rowsG, BASE, sig={6: [L("TC")]}), ["ZC-D"])
    okg3, dg3 = orc_ok(rg3, rows_bars(rowsG, BASE, sig={6: [L("TC")]}), ["ZC-D"])
    ck("G1 N 本目 (足 5) の期限切れと追加接触が同じ足: 待機を始め直さない (見送り「待機中の接触」)。次の足の合図でも発注しない。オラクルと一致",
       rg1.u(1).nCt == 2 and rg1.u(1).nWait == 1 and rg1.u(1).nExp == 1 and rg1.u(1).nSk[0] == 1 and not rg1.hist[5][1][6] and rg1.hist[5][1][0]
       and not rg1.mkts() and okg1, f"{rg1.hist} {rg1.counts()} {dg1}")
    ck("G2 条件成立 (足 5 で発注) と追加接触が同じ足: 別の待機を作らない (発注 1 回・待機開始 1 回・見送り「待機中の接触」1)",
       rg2.u(1).nOrd == 1 and rg2.u(1).nWait == 1 and rg2.u(1).nSk[0] == 1 and len(rg2.mkts()) == 1 and not rg2.hist[5][1][6], f"{rg2.hist} {rg2.counts()}")
    ck("G3 足の開始時点で待機していなければ (N = 2 で足 4 に期限切れ済み)、離脱後の新しい接触 (足 5) から通常どおり待機し、合図で発注",
       rg3.u(1).nWait == 2 and rg3.hist[5][1][6:8] == (True, 5) and len(rg3.mkts()) == 1 and okg3, f"{rg3.hist} {rg3.counts()} {dg3}")
    # ---- ZCTS-1b (2): data anomalies (ZE 4H wave 4400 -> 4200: 0.5 level 4300 -> zone 4298..4302; ZD-D POC 4300 -> 4298..4302)
    zeF = zr.ze(0, 4400.0, 4200.0, -1, 5)
    rowsD = [UP, TOUCH, UP, UP, UP]
    bad_ze = {"zeProto": 0}
    rd0 = run(["ZE-4H"], rows_bars(rowsD, zeF, sig={3: [L("TC")]}))
    rd1 = run(["ZE-4H"], rows_bars(rowsD, zeF, feeds={1: bad_ze}, sig={3: [L("TC")]}))
    okd1, dd1 = orc_ok(rd1, rows_bars(rowsD, zeF, feeds={1: bad_ze}, sig={3: [L("TC")]}), ["ZE-4H"])
    ck("D1 有効なフィボの取得後に接続異常 (protocol 不正 = 状態 9) → 旧 Zone (4 本) は保持するが、その足から武装・待機・発注に使わない (正常なら 4302 を武装して発注)",
       rd0.hist[0][1][3:6] == (True, tk(4298), P02) and len(rd0.mkts()) == 1 and len(rd1["lbZeZ"]) == 4 and list(rd1["lbZeStat"]) == [9, 0]
       and not any(h[1][3] or h[1][6] for h in rd1.hist[1:]) and not rd1.mkts() and okd1, f"{rd1.hist} {dd1}")
    rd2 = run(["ZE-4H"], rows_bars(rowsD, zeF, feeds={2: bad_ze, 3: {"zeProto": 20001}}, sig={3: [L("TC")]}))
    ck("D2 武装した後、到達した足 (足 2) が異常 → 接触中にも待機にもしない (見送り「データ異常」、接触数に数えない)。復旧した足 3 の合図でも発注しない",
       rd2.u(1).nCt == 0 and rd2.u(1).nWait == 0 and rd2.u(1).nSk[6] == 1 and not rd2.hist[2][1][0] and not rd2.mkts(), f"{rd2.hist} {rd2.counts()}")
    sigD = {3: [L("TC")], 4: [L("TC")]}
    bD = rows_bars(rowsD, zeF, feeds={3: bad_ze, 4: {"zeProto": 20001}}, sig=sigD)
    rd3 = run(["ZE-4H"], bD)
    okd3, dd3 = orc_ok(rd3, bD, ["ZE-4H"])
    ck("D3 待機中、異常になった足 (足 3) でタイミングが完成 → 発注せず待機を終了 (見送り「データ異常」)。復旧後 (足 4) の合図で遅れて発注しない。オラクルと一致",
       rd3.u(1).nWait == 1 and rd3.u(1).nSat == 1 and rd3.u(1).nSk[6] == 1 and not rd3.mkts() and not rd3.hist[3][1][6] and okd3, f"{rd3.hist} {rd3.counts()} {dd3}")
    zcF = zr.zc(2, 1, 4300.0)
    noise = zr.merge(zeF, zr.zd(2, 4300.0), {"zeProto": 0, "zdT3": 0.0})
    rn0 = run(["ZC-D"], rows_bars(rowsD, zcF, sig={3: [L("TC")]}))
    rn1 = run(["ZC-D"], rows_bars(rowsD, zr.merge(zcF, noise), sig={3: [L("TC")]}), feeds_all=True)
    ck("D4 選択外の根拠 (ZE-4H・ZD-D) の異常は結果に影響しない (ZC-D だけを選ぶと、異常な取得値を全部与えても同じ)",
       rn0.hist == rn1.hist and rn0.trades() == rn1.trades() and len(rn0.mkts()) == 1 and not any(rn1["ztBadG"]), f"{rn0.hist} {rn1.hist}")
    zcLow = zr.zc(2, 1, 4290.0)
    bO = rows_bars([UP, (4308, 4309, 4291.5, 4295), UP, UP], zr.merge(zeF, zcLow, bad_ze), sig={3: [L("TC")]})
    ro = run(["ZC-D", "ZE-4H"], bO, "OR")
    oko, do_ = orc_ok(ro, bO, ["ZC-D", "ZE-4H"], "OR")
    ck("D5 OR (ZE-4H × ZC-D): ZE が異常の間は ZE の帯 (4302) を除いて正常な ZC-D の帯 (4288〜4292) を武装し、接触・待機・発注は通常どおり",
       ro.hist[0][1][3:6] == (True, tk(4288), tk(4292)) and ro.u(1).nWait == 1 and len(ro.mkts()) == 1 and ro.mkts()[0][4].startswith("L ZC-D ") and oko,
       f"{ro.hist} {ro.mkts()} {do_}")
    bA = rows_bars(rowsD, zr.merge(zeF, zcF), feeds={1: bad_ze}, sig={3: [L("TC")]})
    ra = run(["ZC-D", "ZE-4H"], bA, "AND")
    oka, da = orc_ok(ra, bA, ["ZC-D", "ZE-4H"], "AND")
    ck("D7 AND (ZC-D × ZE-4H、共通帯 4298〜4302): 足 0 は武装、ZE が異常になった足 1 からは組合せに異常な根拠を含むので武装・待機・発注しない",
       ra.hist[0][1][3] and not any(h[1][3] or h[1][6] for h in ra.hist[1:]) and not ra.mkts() and oka, f"{ra.hist} {da}")
    # ---- ZCTS-1c: unusable evidence in contacts (OR: A = ZC-D 4298..4302 normal, B = ZE-4H 0.5 level 4310 -> 4308..4312)
    zeB = zr.ze(0, 4410.0, 4210.0, -1, 6)
    fAB = zr.merge(zeB, zcF)
    selAB = ["ZC-D", "ZE-4H"]
    rowsH1 = [(4320, 4321, 4315, 4316), (4316, 4317, 4309, 4311), (4311, 4312, 4301, 4305), UP, UP]
    bH1 = rows_bars(rowsH1, fAB, feeds={1: bad_ze}, sig={4: [L("TC")]}, start=4320.0)
    rh1 = run(selAB, bH1, "OR")
    okh1, dh1 = orc_ok(rh1, bH1, selAB, "OR")
    ck("H1 OR: B (ZE-4H) が異常で旧 Zone が残っている間、B の帯だけへの接触 (足 2) は接触中にならず、正常な A (ZC-D 4302) の武装を妨げない → A への到達で待機・発注",
       rh1.hist[0][1][3:6] == (True, tk(4308), tk(4312)) and not rh1.hist[2][1][0] and rh1.hist[2][1][3:6] == (True, tk(4298), P02)
       and rh1.u(1).nWait == 1 and len(rh1.mkts()) == 1 and rh1.mkts()[0][4].startswith("L ZC-D ") and okh1, f"{rh1.hist} {rh1.counts()} {dh1}")
    rowsH2 = [(4320, 4321, 4311, 4316), (4316, 4317, 4301, 4305), UP, UP]
    bH2 = rows_bars(rowsH2, fAB, feeds={1: bad_ze}, sig={3: [L("TC")]}, start=4320.0)
    rh2 = run(selAB, bH2, "OR")
    okh2, dh2 = orc_ok(rh2, bH2, selAB, "OR")
    ck("H2 B の帯 (4312) で武装した次の足が B の異常の足で、その足で到達 → 接触中にも待機にもしない (見送り「データ異常」)。A は通常どおり武装 → 到達で待機・発注",
       rh2.hist[0][1][3:6] == (True, tk(4308), tk(4312)) and not rh2.hist[1][1][0] and rh2.u(1).nSk[6] == 1 and rh2.u(1).nCt == 1 and rh2.u(1).nWait == 1
       and len(rh2.mkts()) == 1 and rh2.mkts()[0][4].startswith("L ZC-D ") and okh2, f"{rh2.hist} {rh2.counts()} {dh2}")
    rowsH3 = [(4320, 4321, 4311, 4316), (4316, 4317, 4313, 4314), (4314, 4315, 4313, 4314), (4314, 4315, 4301, 4305), UP, UP]
    bH3 = rows_bars(rowsH3, fAB, feeds={3: bad_ze}, sig={5: [L("TC")]}, start=4320.0)
    rh3 = run(selAB, bH3, "OR", ov=dict(ztN=1))
    okh3, dh3 = orc_ok(rh3, bH3, selAB, "OR")
    ck("H3 B への正常な接触で接触中 (足 1) → B が異常になった足 3 でその接触中を解除 (「異常による接触解除」1、離脱には数えない) → A を武装し、足 4 の到達で待機・発注",
       rh3.hist[1][1][0] and rh3.hist[2][1][0] and not rh3.hist[3][1][0] and rh3.hist[3][1][3:6] == (True, tk(4298), P02) and rh3.u(1).nBadOn == 1
       and rh3.u(1).nWait == 2 and len(rh3.mkts()) == 1 and rh3.mkts()[0][4].startswith("L ZC-D ") and okh3, f"{rh3.hist} {rh3.counts()} {dh3}")
    rowsH4 = [(4320, 4321, 4311, 4316), (4316, 4317, 4309, 4311), (4311, 4312, 4309, 4311), (4311, 4312, 4309, 4311)]
    bH4 = rows_bars(rowsH4, fAB, feeds={3: bad_ze, 4: {"zeProto": 20001}}, start=4320.0)
    rh4 = run(selAB, bH4, "OR", ov=dict(ztN=1))
    okh4, dh4 = orc_ok(rh4, bH4, selAB, "OR")
    ck("H4 B の復旧: 異常の足 3 で接触中を解除 → 復旧した足 4 で価格がまだ B の帯 (4308〜4312) にあれば、その足の接触で再び接触中になる "
       "(武装した帯への到達ではないので待機は始まらない。次の待機は離脱 → 武装 → 到達から)",
       rh4.hist[2][1][0] and not rh4.hist[3][1][0] and rh4.hist[4][1][0] and not rh4.hist[4][1][3] and rh4.u(1).nWait == 1 and rh4.u(1).nBadOn == 1 and okh4,
       f"{rh4.hist} {rh4.counts()} {dh4}")
    bH5 = rows_bars([UP, TOUCH, UP, (4308, 4313, 4307.5, 4312), UP], zr.merge(zeF, zcF), feeds={3: bad_ze})
    rh5 = run(["ZC-D", "ZE-4H"], bH5, "AND", ov=dict(ztN=1))
    okh5, dh5 = orc_ok(rh5, bH5, ["ZC-D", "ZE-4H"], "AND")
    ck("H5 AND (ZC-D × ZE-4H) の接触中に ZE だけが異常 (一部の根拠だけ) → 接触中は解除せず、前の帯 (4298〜4302) のまま離脱 (足 4 で 5 ドル以上) を待つ",
       rh5.hist[2][1][:3] == (True, tk(4298), P02) and rh5.hist[3][1][:3] == (True, tk(4298), P02) and not rh5.hist[4][1][0] and rh5.u(1).nBadOn == 0
       and rh5.u(1).nWait == 1 and okh5,
       f"{rh5.hist} {rh5.counts()} {dh5}")
    zdF = zr.zd(2, 4300.0)
    bZ = rows_bars(rowsD, zdF, feeds={3: {"zdT3": 0.0}, 4: {"zdT3": float(T0 - 3_600_000)}}, sig=sigD)
    rz = run(["ZD-D"], bZ)
    okz, dz = orc_ok(rz, bZ, ["ZD-D"])
    ck("D6 ZD-D (POC 4298〜4302) の待機中に、その時間足が外部 OFF (状態 8 = zdBad) の足でタイミング完成 → 発注せず終了、復旧後も遅れて発注しない (旧 POC は保持)",
       rz.u(1).nWait == 1 and rz.u(1).nSk[6] == 1 and not rz.mkts() and okz and any(z for z in [rz["lbPocCur"][2]] if z is not None and not z.dead),
       f"{rz.hist} {rz.counts()} {dz}")
    return res


def za2_cases(src=None):
    """ZCTS-2: ZA 2H / 8H / 12H (evidence IDs 26 / 27 / 28)"""
    res = []

    def ck(name, ok, det=""):
        res.append((name, bool(ok), det))

    def run(zones, bars, comb="OR", tims=("TC",), tim="OR", ov=None, **kw):
        return Runner(zones, comb, tims, tim, ov, src=src, **kw).run(bars)

    def orc_ok(r, bars, zones, comb="OR", tims=("TC",), tim="OR"):
        return compare(r, oracle(bars, prm_of(r), snaps_of(bars, r), zones, comb, tims, tim))

    L = ("TC", 1)
    rows = [UP, TOUCH, UP, (4308, 4309, 4307, 4308), UP]
    sig = {3: [L]}
    b2h = zr.za(3, 4300.0, 4290.0, 11)                 # ZA-2H box: upper edge 4298..4302 (sub 1), lower 4288..4292 (sub -1)
    b8h = zr.za(4, 4301.0, 4280.0, 12)                 # ZA-8H upper 4299..4303
    b12 = zr.za(5, 4300.5, 4270.0, 13)                 # ZA-12H upper 4298.5..4302.5
    b1h = zr.za(0, 4299.5, 4260.0, 14)                 # ZA-1H upper 4297.5..4301.5
    cases = [("単独 ZA-2H", ["ZA-2H"], "OR", b2h, (tk(4298), P02)),
             ("単独 ZA-8H", ["ZA-8H"], "OR", b8h, (tk(4299), tk(4303))),
             ("単独 ZA-12H", ["ZA-12H"], "OR", b12, (tk(4298.5), tk(4302.5))),
             ("2 根拠 AND ZA-2H × ZA-8H (共通 4299〜4302)", ["ZA-2H", "ZA-8H"], "AND", zr.merge(b2h, b8h), (tk(4299), P02)),
             ("3 根拠 AND ZA-2H × ZA-8H × ZA-12H (共通 4299〜4302)", ["ZA-2H", "ZA-8H", "ZA-12H"], "AND", zr.merge(b2h, b8h, b12), (tk(4299), P02)),
             ("4 根拠 AND ZA-1H × ZA-2H × ZA-8H × ZC-D (既存のアキュム・別の種類と。共通 4299〜4301.5)", ["ZA-1H", "ZA-2H", "ZA-8H", "ZC-D"], "AND",
              zr.merge(b1h, b2h, b8h, zr.zc(2, 1, 4300.0)), (tk(4299), tk(4301.5))),
             ("OR ZA-8H と ZA-12H (終値に近い上端 = ZA-8H の 4303)", ["ZA-8H", "ZA-12H"], "OR", zr.merge(b8h, b12), (tk(4299), tk(4303)))]
    for nm, zones, comb, feeds, band in cases:
        bb = rows_bars(rows, feeds, sig=sig)
        r = run(zones, bb, comb)
        ok, det = orc_ok(r, bb, zones, comb)
        ck(f"N1 {nm}: 武装帯 {band[0] * MT:.2f}〜{band[1] * MT:.2f}・接触で待機・TC で発注 (次の始値で約定)。オラクルと一致", r.hist[0][1][3:6] == (True,) + band
           and r.u(1).nWait == 1 and len(r.mkts()) == 1 and len(r.trades()) == 1 and ok, f"{r.hist[:3]} {r.trades()} {det}")
    # the evidence IDs of the new zones and no misjudgment as FVG / iFVG / ZG
    r = run(["ZA-2H", "ZA-8H", "ZA-12H"], rows_bars([UP], zr.merge(b2h, b8h, b12)), "OR")
    zz = r.zones()
    lowb = zr.za(3, 4330.0, 4300.0, 21)               # lower edge 4298..4302 (sub -1), upper 4328..4332
    rl = run(["ZA-2H"], rows_bars([UP], lowb))
    ck("N2 新しい Zone の根拠 ID は ZA-2H = 26 / ZA-8H = 27 / ZA-12H = 28 (種類 0 = ZA・tf 3 / 4 / 5・各箱の上辺 / 下辺)、索引も 26..28 (iFVG の 22..25 の読み替えを受けない)。"
       "通常 FVG の向きの条件を受けない: 箱の下辺 (sub = −1) にも LONG で武装",
       sorted((z[1], z[6], z[7], z[2]) for z in zz) == [(26, 0, 3, -1), (26, 0, 3, 1), (27, 0, 4, -1), (27, 0, 4, 1), (28, 0, 5, -1), (28, 0, 5, 1)]
       and [len(r["zsIx"][g].z) for g in (26, 27, 28)] == [2, 2, 2] and list(r["zcNZone"])[26:] == [2, 2, 2] and sum(list(r["zcNZone"])[:26]) == 0
       and rl.hist[0][1][3:6] == (True, tk(4298), P02), f"{zz} {rl.hist}")
    # the number of boxes per timeframe is independent (8H keeps 2, 2H / 12H keep 1)
    f0 = zr.merge(zr.za(3, 4400.0, 4390.0, 1), zr.za(4, 4410.0, 4395.0, 1), zr.za(5, 4420.0, 4405.0, 1))
    fl = {2: zr.merge(zr.za(3, 4380.0, 4370.0, 2), zr.za(4, 4385.0, 4375.0, 2), zr.za(5, 4386.0, 4376.0, 2)),
          4: zr.merge(zr.za(3, 4360.0, 4350.0, 3), zr.za(4, 4365.0, 4355.0, 3), zr.za(5, 4366.0, 4356.0, 3))}
    r = run(["ZA-2H", "ZA-8H", "ZA-12H"], rows_bars([UP] * 5, f0, feeds=fl), "OR", ov=dict(zaKeep5=2))
    cnt = {g: sum(1 for z in r.zones() if z[1] == g) for g in NEW_G}
    ctr8 = sorted({z[3] for z in r.zones() if z[1] == 27})
    ck("N3 箱数・保持・失効は時間足ごとに独立: 8H だけ箱数 2 → 8H は最新 2 箱 (4 Zone)、2H・12H は最新 1 箱 (2 Zone)。古い箱の辺は外れる",
       cnt == {26: 2, 27: 4, 28: 2} and r["st"].nAccOut == 2 + 4 + 4 and len(ctr8) == 4 and min(ctr8) == tk(4353), f"{cnt} {r['st'].nAccOut} {ctr8}")
    # the same registration rule as the existing timeframes: ZA-1H feeds given as ZA-2H -> the same zones (ID / band / edge) and the same trades
    bars = add_sig(zs.zcs_bars(3, 1500), 3)
    for src_k, dst_k, old_n, new_n in ((1, 4, "ZA-1H", "ZA-2H"), (2, 5, "ZA-4H", "ZA-8H"), (3, 6, "ZA-D", "ZA-12H")):
        b2 = []
        for b in bars:
            c_ = {k: v for k, v in b.items() if not re.match(r"f[1-6][ulia]$", k)}
            for x in "ulia":
                if f"f{src_k}{x}" in b:
                    c_[f"f{dst_k}{x}"] = b[f"f{src_k}{x}"]
            b2.append(c_)
        ra = run([old_n, "ZC-D"], bars, "OR", tims=("TC", "TE"))
        rb = run([new_n, "ZC-D"], b2, "OR", tims=("TC", "TE"))
        g0, g1, t0, t1 = src_k - 1, 26 + dst_k - 4, src_k - 1, dst_k - 1
        rel = [[(z[0], g1 if z[1] == g0 else z[1], z[2], z[3], z[4], z[5], z[6], t1 if (z[6] == 0 and z[7] == t0) else z[7]) for z in h] for h in ra.zone_hist]
        ck(f"N4 登録の規則が既存と同じ: {old_n} の取得値を {new_n} に与えると、毎足の Zone (根拠 ID・tf だけ読み替え)・武装・接触・待機・取引が一致",
           rel == rb.zone_hist and ra.hist == rb.hist and ra.trades() == rb.trades() and sum(len(h) for h in rb.zone_hist) > 100 and len(ra.trades()) > 0,
           f"{len(ra.trades())} {len(rb.trades())}")
    return res


def za2_off_same_as_old():
    """ZCTS-2: with the new IDs OFF the results equal the version before (8c942f6), on the random setups (records / trades / counts / zones)"""
    try:
        old = subprocess.run(["git", "show", f"{OLD_REV}:ZoneConfluenceTimingStrategyXAU.pine"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    except Exception as ex:        # noqa: BLE001
        check("ZA-K 追加 3 足 OFF で修正前 (8c942f6) と一致", False, repr(ex))
        return
    bad, n, ntr = [], 0, 0
    for seed in (1, 2, 3, 4, 5, 6):
        for j in (0, 1, 2):
            bars = add_newza(add_anom(add_sig(zs.zcs_bars(seed, 1500), seed), seed))
            zones, comb, tims, tim, ov = random_setup(seed, j)
            rn = Runner(zones, comb, tims, tim, ov).run(bars)
            ro = Runner(zones, comb, tims, tim, ov, src=old).run(bars)
            n += 1
            ntr += len(rn.trades())
            if not (rn.hist == ro.hist and rn.trades() == ro.trades() and rn.counts() == ro.counts() and rn.zone_hist == ro.zone_hist):
                bad.append((seed, j))
    check("ZA-K 追加 3 足を OFF にした設定は修正前 (8c942f6) と一致 (乱数 6 系列 × 3 設定: 毎足の武装・接触・待機・成立済み、取引、診断件数、有効 Zone)",
          not bad and n == 18 and ntr > 10, f"{bad} trades={ntr}")


def za2_htf_unconfirmed():
    """ZCTS-2: a model of the request (f_acConfirmed's [1] in the HTF + lookahead_on): a 5m bar inside HTF bar m receives the state of HTF
    bar m - 1. Changing the state of the HTF bar still forming does not change anything before it is confirmed."""
    per = 24                       # 2H = 24 five-minute bars
    rnd = random.Random(77)
    n_htf = 30
    states = []
    aid, up, lo = 1, 4300.0, 4290.0
    for m in range(n_htf):
        if m % 5 == 0:
            aid += 1
            up, lo = 4300.0 + rnd.uniform(-8, 8), 4290.0 + rnd.uniform(-8, 8)
        states.append((round(up, 2), round(lo, 2), aid, 1 if m % 5 < 3 else 0))

    def bars_of(st_):
        out = []
        rnd2 = random.Random(5)
        p = 4310.0
        for i in range(n_htf * per):
            o = p
            c = round(o + rnd2.uniform(-4, 4), 2)
            h, l = round(max(o, c) + rnd2.uniform(0, 3), 2), round(min(o, c) - rnd2.uniform(0, 3), 2)
            b = dict(t=T0 + i * M5, o=o, h=h, l=l, c=c, sig={("TC", 1)} if i % 7 == 0 else set())
            m = i // per
            if m >= 1:
                u_, l_, a_, f_ = st_[m - 1]
                b.update(f4u=u_, f4l=l_, f4i=a_, f4a=f_)
            out.append(b)
            p = c
        return out
    base = bars_of(states)
    r0 = Runner(["ZA-2H"], "OR", ("TC",), "OR").run(base)
    ok_all, n_chk = True, 0
    for m in (6, 12, 21):
        st2 = list(states)
        st2[m] = (st2[m][0] + 25.0, st2[m][1] - 30.0, st2[m][2] + 1000, 1 - st2[m][3])
        r1 = Runner(["ZA-2H"], "OR", ("TC",), "OR").run(bars_of(st2))
        cut = (m + 1) * per          # the first 5m bar of HTF bar m + 1 receives HTF bar m's state
        same = r0.hist[:cut] == r1.hist[:cut] and r0.zone_hist[:cut] == r1.zone_hist[:cut] and \
            [t for t in r0.trades() if t[3] < cut] == [t for t in r1.trades() if t[3] < cut]
        changed = r0.zone_hist[cut:] != r1.zone_hist[cut:]
        ok_all &= same and changed
        n_chk += 1
    check("ZA-K 未確定の上位足 (形成中の 2H 足) の値を変えても、その足が確定するまでの Zone 採用・武装・接触・待機・取引は同じ (確定した後の足からは変わる)。"
          "取得のモデル = 上位足側の [1] + lookahead_on で、5分足は直前に確定した上位足の値だけを受け取る",
          ok_all and n_chk == 3 and r0.counts()[1]["wait"] > 0 and len(r0.trades()) > 0, f"{r0.counts()}")


def settings_cases():
    """ZCTS-1b (3): the TE setting stop only when TE is selected (5-minute base); the unused 15-minute base never stops the script"""
    bars = rows_bars([UP, TOUCH, UP], BASE, sig={3: [("TC", 1)]})

    def stops(ov, tims):
        try:
            Runner(["ZC-D"], "OR", tims, "OR", ov).run(bars)
            return False
        except ap.PineScriptStopped:
            return True
    bad5 = dict(teMxUse5=True, teMx5=3.0, teD5=5.0)
    bad15 = dict(teMxUse15=True, teMx15=3.0, teD15=9.0)
    check("E TE (DT/DB) を選ばなければ 5分基準の矛盾設定 (最大 3 < 最低 5) でも停止しない / 未使用の 15分基準の矛盾設定では TE を選んでも停止しない / "
          "TE を選んだときの 5分基準の矛盾は runtime.error で停止",
          not stops(bad5, ("TC",)) and not stops(bad15, ("TC", "TE")) and not stops(bad15, ("TC",)) and stops(bad5, ("TE",)) and stops(bad5, ("TC", "TE")))


# ----------------------------------------------------------------------------------------------------------------
def causality():
    bars = add_sig(zs.zcs_bars(5, 1600), 5)
    zones, comb, tims, tim, ov = random_setup(3, 1)
    full = Runner(zones, comb, tims, tim, ov).run(bars)
    half = Runner(zones, comb, tims, tim, ov).run(bars[:800])
    ft = [t for t in full.trades() if t[3] < 799]
    check("K 前半だけの実行 == 全体実行の前半 (武装・接触・待機・成立済み・約定)", full.hist[:800] == half.hist
          and ft == [t for t in half.trades() if t[3] < 799] and len(half.trades()) > 0 and len(half.mkts()) > 0, f"{len(half.trades())}")
    check("K 約定は発注した足の次の足の始値だけ (過去の価格・成立足の価格へ遡らない)",
          all(next_open(bars, t["obar"]) == (t["bar"], t["px"]) for t in full.broker.trades_all()) and full.broker.trades_all())


def timing_smoke():
    """the ZCTS timing block itself (Lab (B4) copy) in Python with TA and TE ON (TC / TD need the library / lower TF: not run here)"""
    bars = add_sig(zs.zcs_bars(2, 1500), 2)
    for i, b in enumerate(bars):          # the Lab block has no bad-bar handling (Pine's na comparisons are false; the translator raises)
        if next_open(bars, i - 1) != (i, tk(b["o"]) if b["o"] is not None else None):
            p_ = bars[i - 1]["c"]
            b.update(o=p_, h=p_, l=p_, c=p_)
    r = Runner(["ZC-D"], "OR", ("TA", "TE"), "OR", with_timing=True).run(bars)
    n_ta, n_te = r["st"].nTA, r["st"].nTE
    tmh = r.tm_hist
    kinds = {KINDS[i // 2] for row in tmh for i, v in enumerate(row) if v}
    check("T タイミングの写し (TA / TE) を Python で実行: 合図が出る (TA FVG 吸収・TE ダブル) / tmNow は TA・TE だけ / 合図の数と一致",
          n_ta > 5 and n_te > 5 and kinds <= {"TA", "TE"} and sum(row[0] or row[1] for row in tmh) <= n_ta and sum(any(row[i] for i in (0, 1)) for row in tmh) > 0
          and sum(row[4] + row[5] for row in tmh) == n_te, f"TA {n_ta} TE {n_te} {kinds}")


# ----------------------------------------------------------------------------------------------------------------
MUTATIONS = [
    ("接触足の合図を使う (待機の開始を (2) の前にする代わりに、開始時に同じ足の合図を立てる)", "                    u.nWait += 1\n",
     "                    u.nWait += 1\n                    for t = 0 to 3\n                        if array.get(ztTs, t) and array.get(tmNow, t * 2 + (u.d == 1 ? 0 : 1))\n"
     "                            array.set(u.wf, t, true)\n"),
    ("期限を N + 1 本目にする", "else if bar_index - u.wBar >= ztN", "else if bar_index - u.wBar > ztN"),
    ("期限切れで成立済みを消さない", "        array.set(u.wf, t, false)\n", "        array.set(u.wf, t, array.get(u.wf, t))\n"),
    ("待機中の接触で待機を作り直す (延長)", "                if u.w or array.get(w0, i)\n                    f_ztSkip(u, 0)\n", "                if false\n                    f_ztSkip(u, 0)\n"),
    ("タイミング AND を OR にする", "    ztAndT ? sel and all : any", "    any"),
    ("逆方向の合図も受け付ける", "int sd = u.d == 1 ? 0 : 1", "int sd = 0"),
    ("両方向同時でも発注する", "int r = nSat > 1 ? 2 :", "int r = nSat > 9 ? 2 :"),
    ("保有中でも発注する", "strategy.position_size != 0 ? 1 :", "false ? 1 :"),
    ("AND の共通帯を選択外の根拠で狭める代わりに、共通帯の上端を最初の根拠の上端にする", "int  qT = lv == 0 ? z.tt : math.min(array.get(iT, lv - 1), z.tt)",
     "int  qT = lv == 0 ? z.tt : array.get(iT, lv - 1)"),
    ("AND の共通区間の空チェックを外す", "bool ok = qL <= qT and f_zsOk(z, g, u.d) and f_zsFvgSide(z, g, u.d, c)", "bool ok = f_zsOk(z, g, u.d) and f_zsFvgSide(z, g, u.d, c)"),
    ("接触中でも武装する", "if not bad and not u.on\n                if f_ztBest(u, cT)", "if not bad\n                if f_ztBest(u, cT)"),
    ("Zone の失効で待機を解除しない", "            if u.w and f_ztGone(u)", "            if false and f_ztGone(u)"),
    ("LONG で上端が最も低い候補を選ぶ", "r := ct > u.cT or (ct == u.cT and cl > u.cL) or (same and lowId)", "r := ct < u.cT or (ct == u.cT and cl > u.cL) or (same and lowId)"),
    ("FVG の接近条件 (終値が FVG の外) を外す", "    not array.get(ZS_FVG, g) or (d == 1 ? c > z.tt : c < z.tb)", "    true"),
    ("離脱時間を外す", "if dist >= zcDepT or time_close - u.outT >= zcDepMs", "if dist >= zcDepT"),
    ("SL / TP の値幅を 2 倍にする", "profit = zsXT, loss = zsXT", "profit = zsXT * 2, loss = zsXT"),
    ("上位足フィルターを見ない", "not f_zsFbOk(u.d) ? 3 : -1", "false ? 3 : -1"),
    ("AND 探索の打ち切りを強くしすぎる (最良と同じ上端の枝も切る)", "(not fnd or qT >= u.cT)", "(not fnd or qT > u.cT)"),
    ("OR の打ち切りで索引の幅の最大を使わない", "if fnd and (u.d == 1 ? z.tb + ix.maxW < u.cT : z.tb > u.cL)", "if fnd and (u.d == 1 ? z.tb < u.cT : z.tb > u.cL)"),
    ("接触の帯を触れた候補の範囲でなく最初の候補だけにする", "            hb2 := t == 0 ? cl : math.min(hb2, cl)\n", "            hb2 := t == 0 ? cl : hb2\n"),
    ("ZCTS-1b: 足の開始時点の待機を見ない (同じ足の待機終了の後に新しい待機を始める)", "                if u.w or array.get(w0, i)\n", "                if u.w\n"),
    ("ZCTS-1b: 武装でデータ異常の根拠を除かない", "            if no > 0 and not array.get(ztBadG, g)", "            if no > 0"),
    ("ZCTS-1b: AND の武装でデータ異常を見ない", "    else if k > 1 and not f_ztAnyBad(zsG)", "    else if k > 1"),
    ("ZCTS-1b: 発注時のデータ異常を見ない", "bad ? 5 : f_ztAnyBad(u.wg) ? 6 :", "bad ? 5 :"),
    ("ZCTS-1b: ZD の外部 OFF (状態 8) を異常にしない", "array.set(ztBadG, 9 + k, z1 == 8 or z1 == 9)", "array.set(ztBadG, 9 + k, z1 == 9)"),
    ("ZCTS-1c C1: 異常な候補への到達でも接触中にする", "            else if u.arm and (u.d == 1 ? lT <= u.aT : hT >= u.aL) and not f_ztAnyBad(u.ag)",
     "            else if u.arm and (u.d == 1 ? lT <= u.aT : hT >= u.aL)"),
    ("ZCTS-1c C2: OR の接触候補から異常な根拠を除かない", "            if m > 0 and not array.get(ztBadG, g)\n                int j = f_zsLower(ix, l - ix.maxW)",
     "            if m > 0\n                int j = f_zsLower(ix, l - ix.maxW)"),
    ("ZCTS-1c C3: 接触の帯の置き直しで異常な候補も使う", "    [cl, ct, bd ? 3 : ma ? 2 : ok and cl <= ct ? 1 : 0]", "    [cl, ct, ma ? 2 : ok and cl <= ct ? 1 : 0]"),
    ("ZCTS-1c C4: 異常な根拠だけに由来する接触中を解除しない", "        else if allB\n", "        else if false\n"),
    ("ZCTS-2: 新しい ZA の根拠 ID を 0..2 にする", "array<int>  ZS_ZAG = array.from(0, 1, 2, 26, 27, 28)", "array<int>  ZS_ZAG = array.from(0, 1, 2, 0, 1, 2)"),
    ("ZCTS-2: 箱数を時間足で共有する (8H に 4H の箱数)", "k == 3 ? zaKeep4 : k == 4 ? zaKeep5 : zaKeep6", "k == 3 ? zaKeep4 : k == 4 ? zaKeep2 : zaKeep6"),
    ("ZCTS-2: 追加の時間足を登録しない", "        for k = 0 to 5\n            int   aid = array.get(fI, k)", "        for k = 0 to 2\n            int   aid = array.get(fI, k)"),
    ("ZCTS-2: 索引を範囲判定に戻す (g >= 22 → g - 7)", "    array.get(zsIx, array.get(ZS_IXG, g))", "    array.get(zsIx, g >= 22 ? g - 7 : g)"),
]


def mutations():
    src = read(PINE)
    for name, a, b in MUTATIONS:
        if src.count(a) < 1:
            check(f"X 変異「{name}」: 対象の文字列が本体にある", False, a)
            continue
        m = src.replace(a, b, 1)
        caught = []
        try:
            fs = fixed_suite(m) + za2_cases(m)
            if not all(x[1] for x in fs):
                caught.append("F:" + next(x[0] for x in fs if not x[1])[:14])
        except Exception as ex:        # noqa: BLE001
            caught.append("F raised " + repr(ex)[:60])
        if not caught:
            for seed in (1, 2, 3, 4):
                try:
                    _, _, r, orc = random_case(seed, src=m, n5=1200)
                    ok, _ = compare(r, orc)
                    if not ok:
                        caught.append(f"C seed {seed}")
                        break
                except Exception as ex:        # noqa: BLE001
                    caught.append("C raised " + repr(ex)[:60])
                    break
        check(f"X 変異「{name}」を検出", bool(caught), ", ".join(caught))


# ----------------------------------------------------------------------------------------------------------------
def blk(t, a, b):
    """whole lines from the line containing a (first occurrence) to the line containing the first b after it"""
    i = t.index(a)
    ls = t.rindex("\n", 0, i) + 1
    j = t.index(b, i)
    le = t.find("\n", j + len(b) - 1)
    return t[ls:le if le >= 0 else len(t)]


def ind4(x):
    return "\n".join(("    " + ln) if ln.strip() else ln for ln in x.split("\n"))


def ltb(x):
    return re.sub(r"\blt\.", "ltb.", x)


ZCS_COPIES = [
    ("import (ライブラリ・別名 ltb)", "import sekine3310/LabTimingXAU/2 as ltb", "import sekine3310/LabTimingXAU/2 as ltb"),
    ("入力 01 上位足フィルター", 'var string G_FB = "01 · 上位足サッツバンド フィルター"', "fbFlat = input.string("),
    ("入力 Zone (Z01〜Z02g-3)", "// ---- 入力: Zone (ZCR-9 と同じ入力名・初期値", "(本数は日足の bar_index)"),
    ("ZCS Select 区間 (zaUse1 = zsN00 ... 必要な種類・時間足)", "// ==== ZCS Select (begin)", "// ==== ZCS Select (end)"),
    ("取得 (ZA / ZB / ZC / ZD / ZF / ZG の request・上位足フィルター・hlRun)", "// ---- 取得 (必要な種類・時間足だけ。", "bool hlRun = timeframe.isminutes"),
    ("型 LbZone / LbAcc / ZsIdx", "// Zone 1 個。先頭 12 項目と inv / dead / zgUse / zgShow は Lab の LbZone と同じ並び・意味", "    int           maxW = 0     // 入れた帯の幅の最大"),
    ("ZC_GN / EPS / dsZone / ZC_M1", "array<string> ZC_GN = array.from(", "int    ZC_M1   = 60000"),
    ("Zone の状態配列 (zcMa〜zcMaUnk)", "var array<LbZone> zcMa       = array.new<LbZone>()", "var array<int>    zcMaUnk    = array.new_int(2, 0)"),
    ("f_zcTicks と閾値", "// 閾値 (ティック。値幅が指定幅以上になる最初のティック)", "int        zsXT    = f_zcTicks(zsX)"),
    ("Zone の関数 (f_zaUse〜f_zsMaIdx: 登録・索引・f_zcGid・f_zsOk・f_zsFvgSide)", "f_zaUse(int k) =>", "            ix.maxW := math.max(ix.maxW, mz.tt - mz.tb)"),
    ("f_zsFbOk (上位足フィルター)", "// 上位足サッツバンドで方向 d の新規注文を許可するか", "    not fbUse or (not na(fbBand)"),
    ("約定の確認 (closedtrades / opentrades の entry_bar_index)", '    string fid = ""', "            fid := strategy.opentrades.entry_id(nOt - 1)"),
    ("Zone の登録・更新・失効ブロック (LAB register + ZB の帯・索引。字下げも同じ)", "    if not bad\n        // ---- (3) この足の確定情報で", "        f_zsMaIdx()"),
]
LAB_COPIES = [
    ("入力 03a〜03e (TA / TC / TC 上位足切替 48 欄 / TD / TE)", 'var string G_TA = "03a · TA 5分足 FVG 吸収 (ACC-5A)"', "制限 ON で最大が最低未満の設定はエラーで停止する", None),
    ("TA の 5分足の確定済みの値 (labC1 / labO1 / labH2 / labL2)", "float labC1 = close[1]", "float labL2 = low[2]", None),
    ("TC の状態・設定 (tcS / tcCfg。lt → ltb)", "var lt.TcState tcS = lt.tcNew()", "tcxB1B0, tcxB1B1, tcxB1B2, tcxB1B3, tcxB2S0", "ltb"),
    ("TD の設定の表示文字列 tdSetTxt", "// TD で使った設定 (検証表示用)", '(tdHfRev15 ? " 15分" : "")', None),
    ("型 LbTev / LbDtW / LbDt", "// タイミング 1 個 (成立足 = 0 本目)", "    int   raEnd               // 取り消した反転待ちの元の期限", None),
    ("型 LbFvg", "// TA: 監視中の 5分足 FVG (ACC-5A AcFvg と同じ)", "    float hi", None),
    ("タイミングの状態 (lbTevs〜lbFvDn)", "var array<LbTev>  lbTevs  = array.new<LbTev>()", "var LbFvg lbFvDn = na", None),
    ("TE の関数 (f_teInSeg / f_teNear / f_teWave / f_teWaveInit / f_teApHit / f_teDtNg)",
     "// LAB-14 (TE 5分基準): DoubleTripleTopBottomXAU の f_inSeg / f_wave / f_waveInit / f_dtNg と同じ判定", "    g.tf == 0 and g.side == -1 and not (g.lvl - g.tMid", None),
    ("f_tcPName", "f_tcPName(int p) =>", '    p == 0 ? "帯→フラット"', None),
    ("f_lbTim (その確定 5分足で新しく成立した合図: e.eBar == bar_index)", "// タイミング: 方向・種類が合い、未使用・待機の開始以後・有効期限内の最新の位置 (-1 = なし)。", "                r := i", None),
    ("(B4) TA FVG 吸収 (期限 → 吸収 → 新しい FVG。字下げ +4)", "    if not na(lbFvUp)", "lbFvDn := LbFvg.new(st.fvSeq, -1, bar_index, high, labL2)", "ind4"),
    ("(B4) TC 合図の取り出し (字下げ +4)", '    for d = 0 to 1\n        string tcTx = ""', "array.push(lbTevs, LbTev.new(st.tSeq, 2, d == 0 ? -1 : 1, bar_index", "ind4"),
    ("(B4) TE 短期 DTB (字下げ +4)", "    // TE: 短期 DTB (5分 / 15分基準・実体ベース)。", "    st.nTE += (teDetL ? 1 : 0) + (teDetS ? 1 : 0)", "ind4"),
    ("(B4) TD 1分合図の取り出し (字下げ +4)", "    // TD: この確定 5分足の中の 1分合図", '                 str.format_time(tq, "HH:mm", syminfo.timezone) + " [" + tdSetTxt + "]"))', "ind4"),
    ("(B4) 古い合図を外す", "    int ne0 = array.size(lbTevs)", "    st.maxTevs := math.max(st.maxTevs, array.size(lbTevs))", None),
]


def z2_diffs(s, zcs):
    """ZCTS-2: the intended differences from the ZCS copies (ZA 2H / 8H / 12H = evidence IDs 26..28, the ZA UDT requests, the ID tables)"""
    za_old = blk(zcs, "float f1u = na", "    f3a := r3")
    za_new = blk(s, "// ZCTS-2: ZA は 6 足", "[f6u, f6l, f6i, f6a] = f_zaGet(za6)")
    return {
        "入力 Zone (Z01〜Z02g-3)": [
            ('var string G_ZA = "Z02a · ZA アキュム (1H / 4H / D)"', 'var string G_ZA = "Z02a · ZA アキュム (1H / 4H / D / 2H / 8H / 12H)"'),
            ('zaKeep2 = input.int(1, "4時間足: 最新から採用する箱数", minval = 1, group = G_ZA)\n',
             'zaKeep2 = input.int(1, "4時間足: 最新から採用する箱数", minval = 1, group = G_ZA)\n'
             'zaKeep4 = input.int(1, "2時間足: 最新から採用する箱数", minval = 1, group = G_ZA)\n'
             'zaKeep5 = input.int(1, "8時間足: 最新から採用する箱数", minval = 1, group = G_ZA)\n'
             'zaKeep6 = input.int(1, "12時間足: 最新から採用する箱数", minval = 1, group = G_ZA)\n')],
        "ZCS Select 区間 (zaUse1 = zsN00 ... 必要な種類・時間足)": [
            ("bool zaUse3 = zsN02\n", "bool zaUse3 = zsN02\nbool zaUse4 = zsN26        // ZCTS-2: ZA-2H (ZA の tf 3)\n"
             "bool zaUse5 = zsN27        // ZCTS-2: ZA-8H (tf 4)\nbool zaUse6 = zsN28        // ZCTS-2: ZA-12H (tf 5)\n")],
        "取得 (ZA / ZB / ZC / ZD / ZF / ZG の request・上位足フィルター・hlRun)": [(za_old, za_new)],
        "ZC_GN / EPS / dsZone / ZC_M1": [('"ZF-iFVG-W")', '"ZF-iFVG-W",\n     "ZA-2H", "ZA-8H", "ZA-12H")')],
        "Zone の状態配列 (zcMa〜zcMaUnk)": [
            ("var array<int>    lbAccLast  = array.new_int(3, na)",
             "var array<int>    lbAccLast  = array.new_int(6, na)       // ZCTS-2: ZA の 6 足 (tf 0 1H / 1 4H / 2 D / 3 2H / 4 8H / 5 12H)"),
            ("array.new_int(26, 0)     // 根拠 ID ごとの登録本数 (ZB は 0。ZF は FVG の ID 15..18 に数える)",
             "array.new_int(29, 0)     // 根拠 ID ごとの登録本数 (ZB は 0。ZF は FVG の ID 15..18 に数える。ZCTS-2: 29 根拠)")],
        "Zone の関数 (f_zaUse〜f_zsMaIdx: 登録・索引・f_zcGid・f_zsOk・f_zsFvgSide)": [
            ("    k == 0 ? zaUse1 : k == 1 ? zaUse2 : zaUse3", "    k == 0 ? zaUse1 : k == 1 ? zaUse2 : k == 2 ? zaUse3 : k == 3 ? zaUse4 : k == 4 ? zaUse5 : zaUse6"),
            ("    k == 0 ? zaKeep1 : k == 1 ? zaKeep2 : zaKeep3", "    k == 0 ? zaKeep1 : k == 1 ? zaKeep2 : k == 2 ? zaKeep3 : k == 3 ? zaKeep4 : k == 4 ? zaKeep5 : zaKeep6"),
            ("    z.gid := z.typ == 0 ? z.tf :", "    z.gid := z.typ == 0 ? array.get(ZS_ZAG, z.tf) :"),
            ("// 根拠 ID g (0..25) の索引\nf_zsIxOf(int g) =>\n    array.get(zsIx, g >= 22 ? g - 7 : g)",
             "// 根拠 ID g (0..28) の索引 (ZCTS-2: 範囲判定 g >= 22 をやめて対応表 ZS_IXG。iFVG 22..25 → FVG の索引 15..18、ほかは自分の ID)\n"
             "f_zsIxOf(int g) =>\n    array.get(zsIx, array.get(ZS_IXG, g))"),
            ("(g < 15 or g > 18 or z.sub == d)", "(not array.get(ZS_FVG, g) or z.sub == d)"),
            ("    g < 15 or g > 18 or (d == 1 ? c > z.tt : c < z.tb)", "    not array.get(ZS_FVG, g) or (d == 1 ? c > z.tt : c < z.tb)")],
        "Zone の登録・更新・失効ブロック (LAB register + ZB の帯・索引。字下げも同じ)": [
            ("array.from(f1u, f2u, f3u)", "array.from(f1u, f2u, f3u, f4u, f5u, f6u)"), ("array.from(f1l, f2l, f3l)", "array.from(f1l, f2l, f3l, f4l, f5l, f6l)"),
            ("array.from(f1i, f2i, f3i)", "array.from(f1i, f2i, f3i, f4i, f5i, f6i)"), ("array.from(f1a, f2a, f3a)", "array.from(f1a, f2a, f3a, f4a, f5a, f6a)"),
            ("        for k = 0 to 2\n            int   aid = array.get(fI, k)", "        for k = 0 to 5\n            int   aid = array.get(fI, k)")],
    }


def za2_static():
    """ZCTS-2 static checks: the ZA requests (confirmed HTF values only), the ID tables, the 29 evidence IDs"""
    s, zcs = read(PINE), read(ZCS)
    code = "\n".join(ap.strip_comment(x) for x in s.split("\n"))
    one = lambda t: re.sub(r"\s+", " ", t)        # noqa: E731
    old_args = one(blk(zcs, 'request.security(syminfo.tickerid, "60", f_acConfirmed(', "lookahead = barmerge.lookahead_on)")).split("f_acConfirmed(")[1].split("),")[0]
    req_body = one(blk(s, "f_zaReq() =>", "    ZaBox.new(u, l, i, a)"))
    reqs = re.findall(r'^if (zaUse\d)\n    (za\d) := request\.security\(syminfo\.tickerid, "(\w+)",\s+f_zaReq\(\), lookahead = barmerge\.lookahead_on\)$', code, re.M)
    check("ZA-S 取得: 6 足とも if zaUseN の中で request.security(syminfo.tickerid, 時間足, f_zaReq(), lookahead_on) (60 / 240 / D は従来の時間足、追加は 120 / 480 / 720)。"
          "f_zaReq は上位足の式の中で f_acConfirmed (ZCS と同じ関数・同じ引数。[1] は f_acConfirmed の中だけ) の 4 値を UDT ZaBox に詰めるだけ",
          reqs == [("zaUse1", "za1", "60"), ("zaUse2", "za2", "240"), ("zaUse3", "za3", "D"), ("zaUse4", "za4", "120"), ("zaUse5", "za5", "480"), ("zaUse6", "za6", "720")]
          and f"[u, l, i, a] = f_acConfirmed({old_args})" in req_body and "[" not in req_body.split("=", 1)[1].replace("[u, l, i, a]", "")
          and blk(s, "f_acConfirmed(simple int rangeLen", "    [_u[1], _l[1], _i[1], _a[1]]") == blk(zcs, "f_acConfirmed(simple int rangeLen", "    [_u[1], _l[1], _i[1], _a[1]]"),
          str(reqs))
    get_fn = blk(s, "f_zaGet(ZaBox b) =>", "[f6u, f6l, f6i, f6a] = f_zaGet(za6)")
    check("ZA-S 5分足側は UDT の 4 値を取り出すだけ (履歴参照 [n] なし = 二重にずらさない。na は 4 値とも na)",
          not re.search(r"\w\[\d", get_fn) and all(f"[f{n}u, f{n}l, f{n}i, f{n}a] = f_zaGet(za{n})" in get_fn for n in range(1, 7)))
    env = dict(ap.make_env(ap.Broker(), []))
    exec(compile(ap.Translator().translate(ap.logical_lines(blk(s, "f_zaGet(ZaBox b) =>", "    [u, l, i, a]"))), "<zaget>", "exec"), env)

    class Box:
        def __init__(self, u, l, i, a):
            self.u, self.l, self.i, self.a = u, l, i, a
    check("ZA-S f_zaGet (Python に変換して実行): 受け取った UDT の上限・下限・箱 ID・形成中フラグをそのまま返す (取得なし = na 4 つ)",
          env["f_zaGet"](Box(4302.5, 4290.0, 1767580800001, 1)) == (4302.5, 4290.0, 1767580800001, 1) and env["f_zaGet"](None) == (None, None, None, None))
    check("ZA-S plot は 3 本のまま (Data Window のみ)・描画は表 1 つ", len(re.findall(r"^plot\(", code, re.M)) == 3 and code.count("table.new(") == 1)
    zn = re.findall(r'^zsN(\d\d) = input\.bool\((true|false), "([^"]+)"', code, re.M)
    kp = re.findall(r'^zaKeep(\d) = input\.int\((\d+), "([^"]+)"', code, re.M)
    check("ZA-S 入力: Zone 条件 29 個 (zsN00..zsN28。26 / 27 / 28 = ZA-2H / ZA-8H / ZA-12H、初期 OFF)、箱数は時間足別に 6 個 (追加 3 足も初期 1)",
          sorted((int(a), n) for a, _, n in zn) == list(enumerate(GN)) and all(v == "false" for _, v, _ in zn)
          and sorted((int(a), int(v)) for a, v, _ in kp) == [(k, 1) for k in range(1, 7)], f"{zn[-3:]} {kp}")
    tabs = {}
    for nm in ("ZS_ZAG", "ZS_IXG", "ZS_FVG"):
        m = re.search(nm + r" = array\.from\((.*?)\)\n", code, re.S)
        tabs[nm] = [x.strip() for x in m.group(1).replace("\n", " ").split(",")] if m else []
    ixg = [int(x) for x in tabs["ZS_IXG"]] if tabs["ZS_IXG"] else []
    old_ix = [g - 7 if g >= 22 else g for g in range(26)]
    fvg = [x == "true" for x in tabs["ZS_FVG"]]
    check("ZA-S 根拠 ID の対応表 (範囲判定の置き換え): 索引の位置 ZS_IXG は 0..25 で従来の g >= 22 ? g - 7 : g と同じ・26..28 は自分の位置、通常 FVG ZS_FVG は 15..18 だけ "
          "(従来の g < 15 or g > 18 と同じ判定。26..28 は FVG でない)、ZA の tf → 根拠 ID は 0 / 1 / 2 / 26 / 27 / 28。範囲判定 (g >= 22・g < 15 or g > 18) は残っていない",
          ixg[:26] == old_ix and ixg[26:] == [26, 27, 28] and fvg == [15 <= g <= 18 for g in range(29)] and tabs["ZS_ZAG"] == ["0", "1", "2", "26", "27", "28"]
          and "g >= 22" not in code and "g < 15 or g > 18" not in code and "for g = 0 to 28" in code and "array.new_bool(29, false)" in code, str(tabs))


def static():
    s = read(PINE)
    zcs, lab = read(ZCS), read(LAB)
    code = "\n".join(ap.strip_comment(x) for x in s.split("\n"))
    check("S strategy() 単体 (indicator なし)・//@version=6・alert なし・PINE_NOT_VERIFIED を冒頭に明記",
          s.startswith("//@version=6\n") and len(re.findall(r"^strategy\(", code, re.M)) == 1 and "indicator(" not in code
          and not re.search(r"\balert(condition)?\s*\(", code) and "PINE_NOT_VERIFIED" in s[:600])
    head = code[code.index("strategy("):code.index("import ")]
    want = ["pyramiding                      = 0", "process_orders_on_close         = false", "calc_on_every_tick              = false",
            "calc_on_order_fills             = false", "commission_value                = 0", "slippage                        = 0",
            "dynamic_requests                = true", "default_qty_type                = strategy.fixed", "default_qty_value               = 1",
            "initial_capital                 = 10000", "margin_long                     = 0", "margin_short                    = 0"]
    check("S strategy() の約定設定: pyramiding 0・確定足で 1 回・process_orders_on_close false (成行は次の足の始値)・手数料 0・スリッページ 0・1 単位・"
          "初期資金 10000・証拠金 0・dynamic_requests true", all(w in head for w in want), str([w for w in want if w not in head]))
    z2 = z2_diffs(s, zcs)
    for name, a, b in ZCS_COPIES:
        x, y = blk(s, a, b), blk(zcs, a, b)
        subs = z2.get(name, [])
        ok_s = all(y.count(o) == 1 for o, _ in subs)
        for o, n_ in subs:
            y = y.replace(o, n_)
        check("S 写し (ZCS と byte 一致" + (f"。ZCTS-2 の意図した差分 {len(subs)} 箇所だけ違う" if subs else "") + "): " + name,
              ok_s and x == y and len(y) > 30, f"{len(x)} {len(y)}")
    for name, a, b, op in LAB_COPIES:
        y = blk(lab, a, b)
        y = ltb(y) if op == "ltb" else ind4(ltb(y)) if op == "ind4" else y
        x = blk(s, (ltb(a) if op else a) if op != "ind4" else "    " + a.replace("\n", "\n    "), b)
        check("S 写し (ZoneComboLabXAU と byte 一致" + ("、字下げ +4" if op == "ind4" else "、lt → ltb" if op else "") + "): " + name, x == y and len(y) > 30,
              f"{len(x)} {len(y)}")
    # ZCTS-1b: the TE setting stop = Lab's 5-minute stop gated by cTE; the 15-minute stop is not copied (intended difference, fixed here)
    lab_stop = blk(lab, "if teMxUse5 and teMx5 < teD5", 'runtime.error("ZCL TE: 15分基準の最大離れ幅').split("\n")
    my_stop = blk(s, "if cTE and teMxUse5 and teMx5 < teD5", 'runtime.error("ZCL TE: 5分基準の最大離れ幅').split("\n")
    check("S TE の設定矛盾の停止 (意図した差分): Lab の 5分基準の 2 行の if に「cTE and」を付けただけ (メッセージは同じ)。15分基準の停止は写さない "
          "(15分基準は登録も取得もしないため)",
          lab_stop[0] == "if teMxUse5 and teMx5 < teD5" and my_stop == ["if cTE and teMxUse5 and teMx5 < teD5", lab_stop[1]]
          and "teMx15 < teD15" not in code and len(lab_stop) == 4, str(my_stop))
    # the timing block = exactly the Lab copies + the gates + the tcStep call + the tmNow extraction
    tb = between(s, TB, TE_)
    pieces = [ind4(ltb(blk(lab, a, b))) for _, a, b, op in LAB_COPIES[10:14]] + [blk(lab, *LAB_COPIES[14][1:3])]
    rest = tb
    for p_ in pieces:
        rest = rest.replace(p_, "@", 1)
    rest_lines = [ln for ln in rest.split("\n") if ln.strip() and not ln.strip().startswith("//")]
    want_rest = ["    array<bool> tmNow = array.new_bool(8, false)", "    if cTA", "@", "    if cTC",
                 "        array<int> tcSigT = ltb.tcStep(tcS, tcCfg, tcQ15, tcQ30, tcQ60, tcQ5, tcH1t, tcH1b, tcH1n, tcH2t, tcH2b, tcH2n, tcHc, tcHcn)",
                 "@", "    if cTE", "@", "    if cTD", "@", "@", "    for kd = 1 to 4", "        for s = 0 to 1",
                 "            array.set(tmNow, (kd - 1) * 2 + s, f_lbTim(kd, s == 0 ? 1 : -1) >= 0)"]
    lab_call = re.sub(r"\s+", " ", blk(lab, "    array<int> tcSigT = lt.tcStep(", "tcH1t, tcH1b, tcH1n, tcH2t, tcH2b, tcH2n, tcHc, tcHcn)"))
    check("S タイミングの処理 = Lab (B4) の写し 5 つ + 選んだものだけの if + TC の呼び出し + tmNow (= Lab の f_lbTim) だけ。TC の呼び出しは Lab と同じ関数・同じ引数の並び "
          "(下位足 15秒 / 30秒 / 1分 → TcLtf、5分 → TcCur、上位足 8 値)",
          rest_lines == want_rest and "lt.tcStep(tcS, tcCfg, lt.TcLtf.new(tq15t" in lab_call and "lt.TcCur.new(tq5t" in lab_call
          and lab_call.endswith("tcH1t, tcH1b, tcH1n, tcH2t, tcH2b, tcH2n, tcHc, tcHcn)"), str(rest_lines))
    # TC acquisition: same functions / timeframes / options as Lab
    lab_code = "\n".join(ap.strip_comment(x) for x in lab.split("\n"))
    lt_req = re.findall(r"request\.security_lower_tf\(syminfo\.tickerid, \"(\w+)\", lt\.(\w+)\(", re.sub(r"\n\s+", " ", lab_code))
    my_req = re.findall(r"request\.security_lower_tf\(syminfo\.tickerid, \"(\w+)\", ltb\.(\w+)\(", re.sub(r"\n\s+", " ", code))
    check("S TC / TD の下位足取得は Lab と同じ時間足・同じ関数 (15S tcEvt15 / 30S tcEvt / 1 tcEvt / 1 tdSig)・ignore_invalid_timeframe = true。"
          "上位足は tcHtfTf で ltb.htfBand() (lookahead_on。8 値を UDT TcHtf に詰める)。TD の引数は Lab と同じ",
          lt_req == my_req == [("15S", "tcEvt15"), ("30S", "tcEvt"), ("1", "tcEvt"), ("1", "tdSig")] and code.count("ignore_invalid_timeframe = true") == 4
          and "tcHt := request.security(syminfo.tickerid, tcHtfTf, f_tcHtfReq(), lookahead = barmerge.lookahead_on)" in code
          and "[h1t, h1b, h1n, h2t, h2b, h2n, hc, hcn] = ltb.htfBand()" in code
          and re.sub(r"\s+", " ", blk(lab, "lt.tdSig(tdKPer", "ignore_invalid_timeframe = true)")).split("lt.tdSig")[1]
          == re.sub(r"\s+", " ", blk(s, "ltb.tdSig(tdKPer", "ignore_invalid_timeframe = true)")).split("ltb.tdSig")[1], str(my_req))
    check("S TE の 15分足は request しない (Lab LAB-15 で 15分基準は登録しない。labTe15T / labTe15B / labTe15t = na)",
          "float labTe15T = na" in code and "int   labTe15t = na" in code and '"15", [math.max(open[1]' not in code)
    check("S import は Lab と同じライブラリ、別名 ltb (写しのローカル変数 lt と同名にしない)。lt. は残っていない",
          "\nimport sekine3310/LabTimingXAU/2 as ltb " in s and not re.search(r"\blt\.", code) and "int   lt = " in code)
    # requests: count, the gate around each, tuple total
    lines = code.split("\n")
    flags = []
    for i, ln in enumerate(lines):
        if re.search(r"request\.\w+\(", ln):
            j = i - 1
            while not lines[j].startswith("if "):
                j -= 1
            flags.append(lines[j][3:].strip())
    n_req = len(re.findall(r"request\.\w+\(", code))
    flat_code = re.sub(r"=\n\s+request", "= request", code)
    tup = [len(m.split(",")) for m in re.findall(r"^\s+\[([\w, ]+)\] = request\.", flat_code, re.M)]
    single = len(re.findall(r"^\s+\w+ := request\.", code, re.M))
    check("S request 28 件 (上限 40): ZA 6 (1H / 4H / D / 2H / 8H / 12H) + ZB-1m 1 + ZC 4 + ZD 4 + ZF 4 + ZG 3 + フィルター 1 + TC 4 + TD 1。どれも if <必要 / 選択> の中。"
          "タプル要素 ZC 16 + ZD 12 + ZF 24 + TC 20 + 16 + 16 + TD 3 = 107、単独の戻り値 12 (ZA の UDT 6・ZB-1m・ZG 3・フィルター UDT・TC 上位足 UDT) = 119 (上限 127)",
          n_req == 28 and flags == ["zaUse1", "zaUse2", "zaUse3", "zaUse4", "zaUse5", "zaUse6", "zbUse1", "zcUse1", "zcUse2", "zcUse3", "zcUse4", "zdUse1", "zdUse2", "zdUse3", "zdUse4",
                                    "zfUse1", "zfUse2", "zfUse3", "zfUse4", "zgUse1", "zgUse4", "zgUseD", "fbUse", "cTC", "cTC", "cTC", "cTC", "cTD"]
          and sum(tup) == 107 and single == 12, f"{n_req} {flags} {tup} {single}")
    lg = "\n".join(ap.strip_comment(x) for x in logic_text(s).split("\n"))
    check("S Logic 区間 (タイミングの写しを除く) に request / ta. / 履歴参照なし。strategy.entry は成行 (limit / stop なし) 1 か所、strategy.exit は profit / loss (ティック) 1 か所、"
          "strategy.close / cancel なし",
          not re.search(r"\brequest\.|\bta\.", lg) and not re.search(r"\w\[", lg) and lg.count("strategy.entry(") == 1 and "limit" not in lg
          and "stop =" not in lg and lg.count("strategy.exit(") == 1 and "profit = zsXT, loss = zsXT" in lg and not re.search(r"strategy\.(close|close_all|cancel|cancel_all)\(", code))
    # inputs
    mi, zi, li = ap.inputs(s), ap.inputs(zcs), ap.inputs(lab)
    zn = re.findall(r'^zsN(\d\d) = input\.bool\((true|false), "([^"]+)"', code, re.M)
    zc_gn = re.findall(r'"([^"]+)"', re.search(r"array<string> ZC_GN = array\.from\((.*?)\)\n", s, re.S).group(1))
    check("S Zone 条件の入力: 29 個 (zsN00..zsN28 = ZC_GN の名前、根拠 ID の順。ZA-2H / 8H / 12H は ZA-D の次の行に並べる)、初期は全 OFF、組合せ AND / OR (初期 OR)",
          sorted((int(a), n) for a, _, n in zn) == list(enumerate(GN)) and zc_gn == GN and all(v == "false" for _, v, _ in zn) and mi["zsComb"] == "OR"
          and 'options = ["AND", "OR"]' in blk(s, "zsComb = input.string(", "group = G_ZS"))
    shared_z = [k for k in mi if k in zi]
    shared_l = [k for k in mi if k in li]
    check("S 入力の初期値: ZCS と同じ名前の入力 (Zone・値幅 X 15・離脱 5 ドル / 30 分・発注開始・助走 6000・フィルター) は ZCS と同じ、Lab と同じ名前の入力 "
          "(TA / TC / TD / TE の詳細・タイミングの選択 cTA OFF / cTC ON / cTE ON / cTD OFF・結合 OR) は Lab と同じ。待機本数 N 初期 6・LONG / SHORT とも有効",
          len(shared_z) >= 75 and all(mi[k] == zi[k] for k in shared_z) and len(shared_l) >= 100 and all(mi[k] == li[k] for k in shared_l)
          and all(k in shared_l for k in ("cTA", "cTC", "cTE", "cTD", "cTim")) and mi["ztN"] == 6 and mi["ztUseL"] and mi["ztUseS"],
          f"{len(shared_z)} {len(shared_l)} {[k for k in shared_z if mi[k] != zi[k]]} {[k for k in shared_l if mi[k] != li[k]]}")
    labels = re.findall(r'input\.\w+\([^,]+, "([^"]+)"', code)
    check("S 特殊波形: 入力欄は作らない (未実装)。説明と表に「未実装」と明記",
          not any("特殊波形" in x for x in labels) and "特殊波形: 未実装" in s and "特殊波形: リポジトリに該当する実装が見つからないため未実装" in s)
    check("S 診断の表: 選択 Zone と AND / OR、タイミングと AND / OR、方向・N、接触時刻・経過本数・成立済み / 未成立、件数 (接触・待機開始・期限切れ・発注・約定)、"
          "見送り理由、「チャートに読み込まれた足だけの診断値。Deep Backtesting の取引一覧・成績とは対象期間が違う」",
          all(w in s for w in ("Zone 条件", "タイミング", "N = ", "接触 \" + str.format_time(u.wTime", "成立済み", "未成立", "待機開始", "期限切れ", "発注",
                                "約定", "見送り", "チャートに読み込まれた足だけの診断値。Deep Backtesting の取引一覧・成績とは対象期間が違う")) and code.count("table.new(") == 1)
    # git status
    mine = {"ZoneConfluenceTimingStrategyXAU.pine", "tests/zcts_sim.py", "ZONE_CONFLUENCE_TIMING_STRATEGY_XAU_ja.md"}
    try:
        stt = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        lines_ = [x for x in stt.split("\n") if x.strip() and "__pycache__" not in x]
        other = [x for x in lines_ if not (x[:2] in ("??", " M", "M ", "MM", "A ") and x[3:] in mine)]
        check("S git status: 追加・変更はこのストラテジーの 3 ファイルだけ (ZCS・ZCR・ZoneComboLab ほか既存ファイルは 1 バイトも変更なし)", not other, str(lines_))
    except Exception as ex:        # noqa: BLE001
        check("S git status", False, repr(ex))


def main():
    seeds = [int(x) for x in sys.argv[1:]] or [1, 2, 3, 4, 5, 6, 7, 8]
    static()
    timing_smoke()
    for name, ok, det in fixed_suite():
        check(name, ok, det)
    settings_cases()
    za2_static()
    for name, ok, det in za2_cases():
        check("ZA-" + name, ok, det)
    za2_off_same_as_old()
    za2_htf_unconfirmed()
    random_vs_oracle(seeds)
    causality()
    mutations()
    bad = 0
    for name, ok, det in RESULTS:
        print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  " + det))
        bad += 0 if ok else 1
    print(f"{len(RESULTS) - bad}/{len(RESULTS)} passed")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
