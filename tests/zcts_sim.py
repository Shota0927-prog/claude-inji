"""ZCTS-1..3 checks — ZoneConfluenceTimingStrategyXAU.pine (+ LabTimingXAU.pine tcStepC).   PYTHONDONTWRITEBYTECODE=1 python3 tests/zcts_sim.py [random-seeds]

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
  W / W-C / W-K. ZCTS-3: execution on 15s / 30s / 1m chart bars. 1-minute charts are made by splitting 5-minute bars along the broker's path
     (open -> nearer extreme -> other extreme -> close). W = fixed cases (1分単独 / 5分単独 / 1分→5分 / AND with TE / deadline in 5-minute bars /
     contact-bar signals / warm-up in 5-minute bars / both directions / data anomaly / invalid bar / ZCTS-1b with 5-minute contacts / zones equal
     to the 5-minute chart), W-C = random 1-minute charts vs the oracle (contacts on chart bars or on 5-minute bars), W-K = the 5-minute chart
     equals dd5aaa1 (all setups), TA / TE / TD on a 1-minute chart equal dd5aaa1 on the 5-minute chart, causality on 1-minute bars
  L. the library's tcStepC (LabTimingXAU.pine's TC section translated): == tcStep on 5-minute bars; per chart bar (15s / 30s / 1m / 5m) == the
     standalone models (tests/sss_sim.py); single / sequences (order, reverse, same time, the wait limit exactly / over); unselected timeframes
  IMG. the circled-image frame (IMAGE_CASES, empty until the image and its data are given; `--image` prints the lines / TC / times)
  X. mutations of the logic (and of the library's tcStepC) that the checks must catch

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
CB, CE = "    // ==== ZCTS tc (begin) ====", "    // ==== ZCTS tc (end) ===="
OB, OE = "    // ==== ZCTS tco (begin) ====", "    // ==== ZCTS tco (end) ===="     # ZCTS-3c: the realtime open-time TC (library tcPeekOpen; given as input tcOpen)       # ZCTS-3: the per-chart-bar TC (library tcStepC; given as input tcNow)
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
    for a_, b_ in ((CB, CE), (OB, OE)):
        if a_ in lg:
            i = lg.index(a_)
            j = lg.index(b_, i) + len(b_)
            lg = lg[:i] + lg[j:]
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

    def tick(self, bi, px, prev, t):
        """ZCTS-3e: one tick of the history tick mode: the first tick of a bar = the open (gap exits, market orders fill); later ticks = TP / SL
        along the segment from the previous tick, then pending market orders fill at this tick's price"""
        self.bar = bi
        if prev is None:
            self._open(px)
        else:
            self._seg(prev, px)
            self._mkt(px)
        if self.trade is not None and self.trade["bar"] == bi and "t" not in self.trade:
            self.trade["t"] = t

    def _open(self, o):
        super()._open(o)           # TP / SL of an open trade at a gap open (no limit orders exist)
        self._mkt(o)

    def _mkt(self, o):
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


def tc_uses5(inp):
    """Python mirror of LabTimingXAU f_tcNeed(3): TC uses the 5-minute timeframe anywhere (fixed selection / HTF switch columns)"""
    if inp.get("tcHtfOn"):
        return any(inp.get(f"tcx{pn}{bi}{dd}3") and inp.get("tcPatA" if pn == "A" else "tcPatB") for pn in "AB" for bi in range(3) for dd in "SB")
    return bool((inp.get("tcPatA") and inp.get("tcU300")) or (inp.get("tcPatB") and inp.get("tcUB300")))


def zt4_of(inp):
    """ZCTS-4b zt4: TC only, no HTF switch, the fixed timeframes = 1 minute only or 5 minutes only"""
    a, b = inp.get("tcPatA"), inp.get("tcPatB")
    if not (inp["cTC"] and not inp["cTA"] and not inp["cTE"] and not inp["cTD"]) or inp.get("tcHtfOn"):
        return False
    if (a and (inp.get("tcU15") or inp.get("tcU30"))) or (b and (inp.get("tcUB15") or inp.get("tcUB30"))):
        return False
    return bool((a and inp.get("tcU60")) or (b and inp.get("tcUB60"))) != bool((a and inp.get("tcU300")) or (b and inp.get("tcUB300")))


def fine_of(inp):
    """ZCTS-3 ztFine: TC only and TC never uses 5 minutes -> contacts on chart bars"""
    return bool(inp["cTC"] and not inp["cTA"] and not inp["cTE"] and not inp["cTD"] and not tc_uses5(inp))


class Runner:
    """bars = chart bars: dicts t, tc, o, h, l, c, fb, sig (set of (kind, side); on a chart bar only TC is read, with the time tcT.get(side, t)).
    ZCTS-3: d5 (default True) = the chart bar closes the 5-minute bar b5 (default the bar itself = a 5-minute chart); the 5-minute bar holds the
    feeds by name, m1 / m5, and its sig (TA / TE / TD; for the old source also TC)."""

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
                   labC1=None, labO1=None, labH2=None, labL2=None, tdSetTxt="", ztFine=fine_of(inp),
                   ztTcOnly=bool(inp["cTC"] and not inp["cTA"] and not inp["cTE"] and not inp["cTD"]),
                   zt4=zt4_of(inp),
                   strategy__opentrades__entry_time=lambda i: br.trade.get("t", self.t_of[br.trade["bar"]]),
                   barstate__isrealtime=False, barstate__ishistory=True, timenow=None, tcOpen=[None, None], tcOpenA=[None, None], tcNowA=[None, None], tcNowO=[None, None], tcNowOA=[None, None],
                   strategy__closedtrades__exit_time=lambda i: br.closed[i].get("xt", self.t_of[br.closed[i]["xbar"]]),
                   str__format_time=lambda t, f, tz: __import__("datetime").datetime.fromtimestamp(t / 1000, tz=__import__("datetime").timezone.utc)
                   .strftime(f.replace("yyyy", "%Y").replace("MM", "%m").replace("dd", "%d").replace("HH", "%H").replace("mm", "%M").replace("ss", "%S")))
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
        self.t_of = []
        self.d5_idx = []
        self.n_exec = 0

    def tick(self, b, price, tc_open=None, t_now=None):
        """ZCTS-3c: a realtime update of the not yet confirmed chart bar b (calc_on_every_tick): a pending market order fills at this update's
        price first; the logic runs with barstate.isconfirmed = false; var state is rolled back afterwards (varip kept, orders kept).
        tc_open = {side: time} = the open-time TC of this bar (ltb.tcPeekOpen)."""
        import copy as _cp
        e, br = self.env, self.broker
        bi = self.bi + 1
        tnow = t_now if t_now is not None else b["t"] + 1000
        # ZCTS-3f: TP / SL of an open trade along the realtime updates (the first update = the open with gaps), then pending market orders
        first = getattr(self, "rt_bar", None) != bi
        br.bar = bi
        if first:
            br._open(tk(price))
        else:
            br._seg(self.rt_px, tk(price))
            br._mkt(tk(price))
        self.rt_px = tk(price)
        if br.trade is not None and br.trade["bar"] == bi and "t" not in br.trade:
            br.trade["t"] = tnow
        snap = _cp.deepcopy({k: e[k] for k in e["_VARS"]})
        self.rt_bar = bi
        e.update(time=b["t"], time_close=b.get("tc", b["t"] + M5), bar_index=bi, barstate__isconfirmed=False, barstate__isrealtime=True, barstate__ishistory=False,
                 open=b["o"], high=price, low=price, close=price, d5=False, timenow=tnow,
                 tcOpen=[(tc_open or {}).get(1), (tc_open or {}).get(-1)],
                 tcOpenA=[None if 1 in (b.get("patB") or ()) else (tc_open or {}).get(1), None if -1 in (b.get("patB") or ()) else (tc_open or {}).get(-1)],
                 strategy__position_size=br.position_size, strategy__opentrades=0 if br.trade is None else 1, strategy__closedtrades=len(br.closed))
        br.bar = bi
        exec(self.code, e)
        for k, v in snap.items():
            e[k] = v
        e.update(barstate__isrealtime=False, barstate__ishistory=True, tcOpen=[None, None])
        return self

    def step(self, b, ticks=None, ghost=None, rollback=True):
        """ticks (ZCTS-3e, the history tick mode = calc_on_every_history_tick): None = one execution at the close (the setting OFF); True = the
        broker path open -> nearer extreme -> other extreme -> close; or a list of prices starting with the open. The logic runs at each tick with
        the partial high / low / close (barstate.isconfirmed = true); var is rolled back to the bar start after each tick but the last (varip and
        orders kept); a market order fills at the next tick's price, TP / SL along the path between ticks. ghost = {tick index: [side]} = a TC
        that appears on that not-final tick only. rollback = False: no rollback (the R0 stop)."""
        self.bi += 1
        e, br = self.env, self.broker
        o, h, l, c = b["o"], b["h"], b["l"], b["c"]
        self.t_of.append(b["t"])
        self.cur = b
        okb = not (o is None or h is None or l is None or c is None or h < max(o, c) or l > min(o, c))
        if not okb:
            ticks = None          # an invalid bar (na / inconsistent OHLC): one execution without fills (as the setting OFF)
        if ticks is None and okb:
            br.run_bar(self.bi, tk(o), tk(h), tk(l), tk(c))
        d5 = b.get("d5", True)
        b5 = b.get("b5", b) if d5 else {}
        tc_chart = b.get("tc", b["t"] + M5)
        e.update(time=b["t"], time_close=tc_chart, bar_index=self.bi, barstate__isconfirmed=True, barstate__isrealtime=False, open=o, high=h, low=l, close=c,
                 zbMa1=b5.get("m1"), zbMa2=b5.get("m5"), fbBand=b.get("fb"), d5=d5,
                 b5t=b5.get("t"), b5tc=b5.get("tc", b5["t"] + M5) if d5 else None, b5o=b5.get("o"), b5h=b5.get("h"), b5l=b5.get("l"), b5c=b5.get("c"),
                 strategy__position_size=br.position_size, strategy__opentrades=0 if br.trade is None else 1, strategy__closedtrades=len(br.closed))
        sigc = b.get("sig") or set()
        tct = b.get("tcT") or {}
        e["tcNow"] = [tct.get(1, b["t"]) if ("TC", 1) in sigc else None, tct.get(-1, b["t"]) if ("TC", -1) in sigc else None]
        e["tcEdge"] = [tc_chart if ("TCE", 1) in sigc else None, tc_chart if ("TCE", -1) in sigc else None]     # mid STB at the chart close
        pb = b.get("patB") or ()       # ZCTS-4: sides whose TC on this bar is a pattern B signal (not pattern A)
        e["tcNowA"] = [None if 1 in pb else e["tcNow"][0], None if -1 in pb else e["tcNow"][1]]
        tco = b.get("tcO") or {}       # ZCTS-3e: the open-time TC of this bar (ltb.tcPeekOpen; read only by the early path)
        e["tcOpen"] = [tco.get(1), tco.get(-1)]
        e["tcOpenA"] = [None if 1 in pb else tco.get(1), None if -1 in pb else tco.get(-1)]
        e["tcNowO"], e["tcNowOA"] = list(e["tcOpen"]), list(e["tcOpenA"])     # ZCTS-4b: the bar-start signal at the confirmation (ltb.tcPeekOpen)
        p1 = self.prev[-1] if self.prev else None
        p2 = self.prev[-2] if len(self.prev) > 1 else None
        if d5:
            e.update(labC1=p1["c"] if p1 else None, labO1=p1["o"] if p1 else None, labH2=p2["h"] if p2 else None, labL2=p2["l"] if p2 else None)
        if not self.with_timing:
            e["tmNow"] = tm_of(b5.get("sig")) if d5 else [False] * 8
        b = b5 if d5 else {}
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
        rt_ = getattr(self, "rt_bar", None) == self.bi          # the confirmation of a bar that had realtime updates (tick()) is a realtime execution
        e["barstate__ishistory"] = not rt_
        e["barstate__isrealtime"] = rt_
        if ticks is None:
            exec(self.code, e)
        else:
            import copy as _cp
            if e["__first__"]:
                raise ValueError("the tick mode starts from the second bar")
            bb = self.cur
            path = ticks if isinstance(ticks, list) else ([o, h, l, c] if abs(h - o) < abs(l - o) else [o, l, h, c])
            snap = _cp.deepcopy({k: e[k] for k in e["_VARS"]})
            tc_final = (e["tcNow"], e["tcEdge"])
            n_t = len(path)
            step_ms = (bb.get("tc", bb["t"] + M5) - bb["t"]) // n_t
            prev = None
            for i, px in enumerate(path):
                tt = bb["t"] + i * step_ms
                br.tick(self.bi, tk(px), None if prev is None else tk(prev), tt)
                prev = px
                last = i == n_t - 1
                gh = (ghost or {}).get(i, ())
                e.update(high=max(path[:i + 1]), low=min(path[:i + 1]), close=px,
                         tcNow=tc_final[0] if last else [bb["t"] if 1 in gh else None, bb["t"] if -1 in gh else None],
                         tcEdge=tc_final[1] if last else [None, None],
                         strategy__position_size=br.position_size, strategy__opentrades=0 if br.trade is None else 1, strategy__closedtrades=len(br.closed))
                e["tcNowA"] = [None if 1 in pb else e["tcNow"][0], None if -1 in pb else e["tcNow"][1]]
                exec(self.code, e)
                self.n_exec += 1
                if not last and rollback:
                    for k, v in _cp.deepcopy(snap).items():
                        e[k] = v
        e["__first__"] = False
        if d5:
            self.prev.append(b5)
            self.d5_idx.append(self.bi)
        self.hist.append({u.d: ustate(u) for u in e["ztUs"]})
        self.zone_hist.append(self.zones())
        o, h, l, c = b5.get("o"), b5.get("h"), b5.get("l"), b5.get("c")
        if d5 and not (o is None or h is None or l is None or c is None or h < max(o, c) or l > min(o, c)):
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


def oracle(bars, prm, snaps, zones, comb, tims, tim, fine=None):
    """bars = chart bars (see Runner; a 5-minute chart when no bar has d5). snaps[k5] = the zones after the k5-th 5-minute bar.
    ZCTS-3 (from the spec): every chart bar: TC of the chart bar is accepted; on the chart bar closing a 5-minute bar (d5) also TA / TE / TD of
    that 5-minute bar, the N-th 5-minute bar expiry, the zone update, the release and (not fine) the contact / arming on the 5-minute bar;
    fine (TC only, no 5 minutes) = contacts / arming on every chart bar with its high / low / close. N counts 5-minute bars."""
    br = MBroker()
    fine = fine_of(prm) if fine is None else fine
    half, warm1 = prm["zHalf"], prm["zbWarm1"]
    dep_t, dep_ms, xt, N = ticks(prm["zcDepW"]), prm["zcDepMin"] * M1, ticks(prm["zsX"]), prm["ztN"]
    G = sorted(GI[z] for z in zones)
    AND = comb == "AND" and len(G) > 1
    use_ma = (3 in G, 4 in G)
    dirs = ([1] if prm["ztUseL"] else []) + ([-1] if prm["ztUseS"] else []) if G else []
    U = {d: dict(on=False, hb=None, ht=None, outT=None, keys=[], arm=None, w=None, w5=False,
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

    def invalid(o, h, l, c):
        return o is None or h is None or l is None or c is None or h < max(o, c) or l > min(o, c)

    for k, bar in enumerate(bars):
        o, h, l, c = bar["o"], bar["h"], bar["l"], bar["c"]
        badC = invalid(o, h, l, c)
        if not badC:
            br.run_bar(k, tk(o), tk(h), tk(l), tk(c))
        br.bar = k
        t, tc = bar["t"], bar.get("tc", bar["t"] + M5)
        d5 = bar.get("d5", True)
        b5 = bar.get("b5", bar) if d5 else None
        k5 = nbars                     # the 5-minute bar containing this chart bar (being processed when d5)
        bad5 = d5 and invalid(b5["o"], b5["h"], b5["l"], b5["c"])
        if d5:
            t5, tc5 = b5["t"], b5.get("tc", b5["t"] + M5)
        for tr in br.trades_all():
            if tr["bar"] == k:
                U[tr["d"]]["n"]["fill"] += 1
        # evidence IDs unusable (data anomaly of the selected ZD / ZE timeframes), decided on the 5-minute bars
        if d5 and not bad5:
            badG = bad_gids(b5, G, t5, tc5)
        w0 = {d: (U[d]["w"] is not None) if fine else U[d]["w5"] for d in dirs}
        # (2) waits: TC of this chart bar, TA / TE / TD of the 5-minute bar closing now
        sigc = bar.get("sig") or set()
        sig5 = (b5.get("sig") or set()) if d5 else set()
        sats = []
        ord2 = []
        for d in dirs:
            u = U[d]
            w = u["w"]
            if w:
                last = d5 and k5 - w["bar"] >= N
                for kind in tims:
                    if ((kind, d) in sigc or (last and ("TCE", d) in sigc)) if kind == "TC" else (kind, d) in sig5:
                        w["f"].add(kind)
                ok = (len(tims) > 0 and all(x in w["f"] for x in tims)) if tim == "AND" else any(x in w["f"] for x in tims)
                if ok:
                    sats.append(d)
                elif d5 and k5 - w["bar"] >= N:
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
            elif badC or bad5:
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
                ord2.append(d)
            u["w"] = None
        # (3) contact (zones valid during this bar): fine = this chart bar, else the 5-minute bar closing now
        cnow = fine or d5
        sat3 = []
        if cnow:
            cbad = badC if fine else bad5
            if fine:
                hh, ll, ct0, ct1 = h, l, t, tc
            else:
                hh, ll, ct0, ct1 = b5["h"], b5["l"], t5, tc5
            zp = zset(zprev)
            byid = {z["id"]: z for z in zp}
            for d in dirs:
                u = U[d]
                if cbad:
                    u["outT"] = None
                elif u["arm"] is not None and (tk(ll) <= u["arm"][1] if d == 1 else tk(hh) >= u["arm"][0]) and not anybad(u["arm"][3]):
                    a = u["arm"]
                    u["n"]["ct"] += 1
                    u.update(on=True, outT=None, hb=a[0], ht=a[1], keys=[(a[2], a[3])])
                    if u["w"] is not None or w0[d]:
                        skip(u, 0)
                    else:
                        u["w"] = dict(bar=k5, band=(a[0], a[1]), zs=list(zip(a[2], a[3])), f=set())
                        u["n"]["wait"] += 1
                        # ZCTS-3b: fine contact -> a TC established exactly at this chart bar's close is accepted on this bar
                        tct = bar.get("tcT") or {}
                        if (fine or set(tims) == {"TC"}) and "TC" in tims and ((("TC", d) in sigc and tct.get(d, t) == ct1) or ("TCE", d) in sigc):
                            u["w"]["f"].add("TC")
                            if ((len(tims) > 0 and all(x in u["w"]["f"] for x in tims)) if tim == "AND" else True):
                                sat3.append(d)
                else:
                    if u["arm"] is not None and (tk(ll) <= u["arm"][1] if d == 1 else tk(hh) >= u["arm"][0]):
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
                    hT, lT = tk(hh), tk(ll)
                    touched = [x for x in tuples(zp, d, lambda z, g: g not in badG) if x[0] <= hT and x[1] >= lT]
                    if touched:
                        u.update(on=True, outT=None, hb=min(x[0] for x in touched), ht=max(x[1] for x in touched), keys=[(x[2], x[3]) for x in touched])
                    elif u["on"]:
                        if unk or (u["ht"] >= lT and u["hb"] <= hT):
                            u["outT"] = None
                        else:
                            dist = lT - u["ht"] if lT > u["ht"] else u["hb"] - hT
                            if u["outT"] is None:
                                u["outT"] = ct0
                            if dist >= dep_t or ct1 - u["outT"] >= dep_ms:
                                COVER["dep"] = COVER.get("dep", 0) + 1
                                u.update(on=False, outT=None)
                u["arm"] = None
            if sat3:
                if len(sats) + len(sat3) > 1:
                    for d in ord2:                 # both directions on one bar: the (2) order is cancelled
                        oid = "ZCTS-L" if d == 1 else "ZCTS-S"
                        br.cancel(oid)
                        br.cancel("X" + oid)
                        U[d]["n"]["ord"] -= 1
                        skip(U[d], 2)
                for d in sat3:
                    u = U[d]
                    u["n"]["sat"] += 1
                    fbv = bar.get("fb")
                    fb_ok = not prm["fbUse"] or (fbv is not None and (fbv == d or (fbv == 0 and prm["fbFlat"] == "両方向を許可")))
                    if len(sats) + len(sat3) > 1:
                        skip(u, 2)
                    elif badC or bad5:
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
        # (4) zones after the 5-minute bar
        if d5 and not bad5:
            zprev = snaps[k5]
            m1 = b5.get("m1") if use_ma[0] else None
            v1 = None
            if m1 is not None:
                ma1n += 1
                if ma1n > warm1:
                    v1 = m1
            if use_ma[0]:
                ma[0] = None if v1 is None else (tk(v1 - half), tk(v1 + half))
            if use_ma[1]:
                m5 = b5.get("m5")
                ma[1] = None if m5 is None else (tk(m5 - half), tk(m5 + half))
        zc_ = zset(zprev)
        byc = {z["id"]: z for z in zc_}
        # (5) release a wait whose zone died / changed its evidence ID (ZB zones never die)
        if d5 and not bad5:
            for d in dirs:
                w = U[d]["w"]
                if w and any(i not in (1, 2) and (byc.get(i) is None or qgid(byc[i]) != g) for i, g in w["zs"]):
                    U[d]["n"]["rel"] += 1
                    U[d]["w"] = None
        # (6) arm (fine: this chart bar's close / else the 5-minute close)
        if cnow:
            cT = None if cbad else tk(c if fine else b5["c"])
            for d in dirs:
                u = U[d]
                if not cbad and not u["on"]:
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
        if d5:
            nbars += 1
            for d in dirs:
                U[d]["w5"] = U[d]["w"] is not None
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
    ck("F1 注文: 成行 (strategy.entry に limit なし)・ID ZCTS-L・コメントに方向・起点の根拠・帯・接触からの本数・成立したタイミング・条件の成立時刻 (ZCTS-3)。"
       "SL / TP = profit = loss = 1500 ティック",
       lg and lg[0][1] == 5 and lg[0][2] == "ZCTS-L" and lg[0][4] == "L ZC-D 4298-4302 +3 TC 成立 01:25:00" and ex and ex[0][4:6] == (1500, 1500), f"{lg} {ex}")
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
# ZCTS-3: execution on 15s / 30s / 1m chart bars (TC per chart bar; 5-minute basis kept)
NEW_BASE = "dd5aaa1"        # the version before ZCTS-3 (5-minute chart only)
TC1 = dict(tcHtfOn=False, tcPatA=True, tcU15=False, tcU30=False, tcU60=True, tcU300=False, tcPatB=False)     # TC 1分 単独 (fixed)
TC5 = dict(tcHtfOn=False, tcPatA=True, tcU15=False, tcU30=False, tcU60=False, tcU300=True, tcPatB=False)     # TC 5分 単独
TC15 = dict(tcHtfOn=False, tcPatA=True, tcU15=True, tcU30=False, tcU60=True, tcU300=True, tcPatB=False)      # TC 15秒→1分→5分


def split5(b):
    """5 one-minute (o, h, l, c) of a 5-minute bar along the broker's path (open -> the extreme nearer the open -> the other -> close; the high
    first when |h - o| < |l - o|, as tests/zcs_sim.py's TVBroker), so a 1-minute run sees the same price path. An invalid bar: 5 copies."""
    o, h, l, c = b["o"], b["h"], b["l"], b["c"]
    if o is None or h is None or l is None or c is None or h < max(o, c) or l > min(o, c):
        return [(o, h, l, c)] * 5
    near, far = (h, l) if (h - o) < (o - l) else (l, h)
    p = [o, near, round((near + far) / 2, 2), far, round((far + c) / 2, 2), c]
    return [(p[i], max(p[i], p[i + 1]), min(p[i], p[i + 1]), p[i + 1]) for i in range(5)]


def to_1m(bars5, m1rows=None, tc1=None):
    """1-minute chart bars of 5-minute bars (d5 on the 5th with b5 = the 5-minute bar; fb copied). m1rows = {(k5, j): (o, h, l, c)} replaces
    one-minute bars and the 5-minute bar's o / h / l / c are re-aggregated from its one-minute bars. tc1 = {(k5, j): [side, ...]} TC on 1m bars."""
    out = []
    for k5, b in enumerate(bars5):
        rows = split5(b)
        if m1rows:
            rows = [m1rows.get((k5, j), r) for j, r in enumerate(rows)]
            if any((k5, j) in m1rows for j in range(5)):
                b["o"], b["c"] = rows[0][0], rows[-1][3]
                b["h"], b["l"] = max(r[1] for r in rows), min(r[2] for r in rows)
        for j, (o, h, l, c) in enumerate(rows):
            t = b["t"] + j * M1
            cb = dict(t=t, tc=t + M1, o=o, h=h, l=l, c=c, d5=j == 4, fb=b.get("fb"), k5=k5, j=j,
                      sig={("TC", d) for d in ((tc1 or {}).get((k5, j), ()))})
            if j == 4:
                cb["b5"] = b
            out.append(cb)
    return out


def m1_rows_bars(rows5, feeds0, m1rows=None, tc1=None, sig5=None, start=4310.0, feeds=None, extra=None):
    """rows_bars (5-minute bar 0 = flat at start carrying feeds0) split into 1-minute chart bars"""
    b5 = rows_bars(rows5, feeds0, start=start, feeds=feeds, sig=sig5, extra=extra)
    return b5, to_1m(b5, m1rows, tc1)


def m1_trades(r):
    """trades of a 1-minute run with the bars mapped to 5-minute bars (entry bar // 5, exit bar // 5)"""
    return [(a, d, px, bar // 5, xpx, None if xb is None else xb // 5, why) for (a, d, px, bar, xpx, xb, why) in r.trades()]


def zcts3_cases(src=None):
    res = []

    def ck(name, ok, det=""):
        res.append((name, bool(ok), det))

    def run(zones, bars, comb="OR", tims=("TC",), tim="OR", ov=None, s_=None, **kw):
        return Runner(zones, comb, tims, tim, ov, src=s_ if s_ is not None else src, **kw).run(bars)

    def orc1(r, b1, b5, zones, comb="OR", tims=("TC",), tim="OR"):
        return compare(r, oracle(b1, prm_of(r), zs.zcr_snaps(b5, r.need, prm_of(r)), zones, comb, tims, tim))

    def tm(i):
        return zr.T0 + i * M1

    L, S = 1, -1
    TOUCH1 = (4308, 4308.5, 4301.5, 4305)           # a 1-minute bar touching ZC-D's top 4302
    rows = [UP] * 10
    # W1 TC 1分 単独 (fine): contact on the 1-minute bar (2, 1) = 11:00 + 11 min, TC on (2, 2) (not a 5-minute boundary) -> order at its close,
    #    filled at the open of (2, 3)
    b5, b1 = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows={(2, 1): TOUCH1}, tc1={(2, 2): [L]})
    r = run(["ZC-D"], b1, ov=TC1)
    ok, det = orc1(r, b1, b5, ["ZC-D"])
    u = r.u(1)
    tr = r.trades()
    ck("W1 1分単独 (TC 1分だけ = 細かい接触): 1分足 11 本目 (5分境界でない) の安値 4301.5 で接触 → 次の 1分足 (12 本目) の確定で TC 成立 → その確定で成行 → "
       "13 本目の始値で約定 (成立 00:12 → 発注 00:13 → 約定 00:13)。5分足の確定を待たない。オラクルと一致",
       r["ztFine"] and len(tr) == 1 and tr[0][3] == 13 and r.mkts()[0][1] == 12 and u.wTime == tm(11) and u.rCt == tm(11) and u.rSg == tm(12)
       and u.rPr == tm(12) and u.rOd == tm(13) and u.rFl == tm(13) and ok, f"{tr} {r.mkts()} {u.rCt} {u.rSg} {u.rOd} {u.rFl} {det}")
    # ZCTS-3b: contact and a TC established exactly at the close of the same 1-minute bar (fine mode)
    def at_close(b1, key, d=1, edge=False):
        for x in b1:
            if (x["k5"], x["j"]) == key:
                if edge:
                    x["sig"] = set(x["sig"]) | {("TCE", d)}
                else:
                    x["sig"] = set(x["sig"]) | {("TC", d)}
                    tt = dict(x.get("tcT") or {})
                    tt[d] = x["tc"]
                    x["tcT"] = tt
        return b1

    b5, b1 = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows={(2, 1): TOUCH1})
    at_close(b1, (2, 1))
    rb1 = run(["ZC-D"], b1, ov=TC1)
    okb1, detb1 = orc1(rb1, b1, b5, ["ZC-D"])
    ub = rb1.u(1)
    b5, b1e = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows={(2, 1): TOUCH1}, tc1={(2, 2): [L]})
    at_close(b1e, (2, 1), edge=True)
    rb1e = run(["ZC-D"], b1e, ov=TC1)
    ck("WB1 同じ 1分足で接触 → その確定時刻ちょうどに TC 成立: その確定 (00:12) で発注 → 次の 1分足 (00:12 の始値) で約定。切替時点 (確定時刻の合図) と "
       "始値の判定 (確定時刻ちょうどに確定した下位足の合図 tcEdge) の両方。次の足に同じ合図が出ても重複発注しない",
       len(rb1.mkts()) == 1 and rb1.mkts()[0][1] == 11 and rb1.trades()[0][3] == 12 and ub.nWait == 1 and ub.nOrd == 1 and ub.rCt == tm(11)
       and ub.rSg == tm(12) and ub.rOd == tm(12) and ub.rFl == tm(12) and okb1
       and len(rb1e.mkts()) == 1 and rb1e.mkts()[0][1] == 11 and rb1e.u(1).nOrd == 1 and orc1(rb1e, b1e, b5, ["ZC-D"])[0],
       f"{rb1.mkts()} {rb1.trades()} {ub.rCt} {ub.rSg} {ub.rOd} {ub.rFl} {rb1e.mkts()} {detb1}")
    b5, b1 = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows={(2, 1): TOUCH1}, tc1={(2, 0): [L], (2, 1): [L]})
    rb2 = run(["ZC-D"], b1, ov=TC1)
    ck("WB2 接触前 (00:10) の TC と、接触した 1分足の途中 (成立時刻 = その足の始まり 00:11) の TC は、今回の追加受付でも使わない (発注なし・待機は開始)",
       not rb2.mkts() and rb2.u(1).nWait == 1 and rb2.u(1).nSat == 0 and orc1(rb2, b1, b5, ["ZC-D"])[0], f"{rb2.mkts()}")
    b5, b1 = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows={(2, 1): TOUCH1})
    rb3 = run(["ZC-D"], b1, ov=TC1)
    ck("WB3 接触したが確定時刻の TC なし: 待機だけ開始 (発注なし、期限まで待つ)",
       not rb3.mkts() and rb3.u(1).nWait == 1 and rb3.u(1).nSat == 0 and orc1(rb3, b1, b5, ["ZC-D"])[0], f"{rb3.counts()}")
    # WB4: a wait active at the start of the bar ends (satisfied) on the bar where a new contact (after a departure) happens with a close TC
    AWAY = (4312, 4314, 4309, 4313)           # low 4309 >= 4302 + 5: departure by distance
    b5, b1 = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows={(2, 1): TOUCH1, (2, 2): AWAY, (2, 3): AWAY, (2, 4): TOUCH1})
    at_close(b1, (2, 4))
    rb4 = run(["ZC-D"], b1, ov=TC1)
    ub4 = rb4.u(1)
    ck("WB4 待機終了と接触が同じ足: 足の開始時点で待機中 (00:11 の接触) → 離脱後の 00:14 で再接触 + 確定時刻の TC → 既存の待機が成立して 1 回発注、"
       "新しい待機は作らない (見送り「待機中の接触」)",
       len(rb4.mkts()) == 1 and ub4.nWait == 1 and ub4.nOrd == 1 and ub4.nSk[0] == 1 and orc1(rb4, b1, b5, ["ZC-D"])[0],
       f"{rb4.mkts()} {rb4.counts()}")
    # WB5: skip conditions are kept for the contact-bar order (higher-TF filter / warm-up), and both directions on one bar are skipped
    b5, b1 = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows={(2, 1): TOUCH1})
    at_close(b1, (2, 1))
    for x in b1:
        x["fb"] = -1
    rb5a = run(["ZC-D"], b1, ov=dict(TC1, fbUse=True))
    b5, b1 = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows={(2, 1): TOUCH1})
    at_close(b1, (2, 1))
    rb5b = run(["ZC-D"], b1, ov=dict(TC1, zcWarm=50))
    ck("WB5 接触足の確定での発注にも既存の見送り条件 (上位足フィルター = 見送り 3、助走 = 見送り 4) が効き、待機は終わる (後で遅れて入らない)",
       not rb5a.mkts() and rb5a.u(1).nSk[3] == 1 and rb5a.u(1).nSat == 1 and not rb5b.mkts() and rb5b.u(1).nSk[4] == 1,
       f"{rb5a.counts()} {rb5b.counts()}")
    # ZCTS-3c ②: TC 5分単独 (5-minute contacts): contact on the 5-minute bar 2 + a TC established exactly at its close (00:15) -> order at that close
    #   (the chart bar 00:14) -> filled at 00:15 = the open of the 5-minute bar 3. A TC inside the bar (00:12 / 00:14 start) is not used.
    rows4c = [UP, TOUCH, UP, UP, UP, UP]
    b5, b1 = m1_rows_bars(rows4c, zr.zc(2, 1, 4300.0))
    at_close(b1, (2, 4))
    rc1 = run(["ZC-D"], b1, ov=TC5)
    b5x, b1x = m1_rows_bars(rows4c, zr.zc(2, 1, 4300.0), tc1={(2, 2): [L], (2, 4): [L]})
    rc2 = run(["ZC-D"], b1x, ov=TC5)
    b5y, b1y = m1_rows_bars(rows4c, zr.zc(2, 1, 4300.0))
    rc3 = run(["ZC-D"], b1y, ov=TC5)
    b5t, b1t = m1_rows_bars(rows4c, zr.zc(2, 1, 4300.0), sig5={})
    at_close(b1t, (2, 4))
    rc4 = run(["ZC-D"], b1t, tims=("TC", "TE"), ov=TC5)
    ck("WC1 5分単独: 接触した 5分足 2 の確定時刻 00:15 ちょうどに成立した TC → その確定 (チャート足 00:14) で発注 → 00:15 の始値 (5分足 3 の始値) で約定。"
       "5分足の途中の合図 (00:12・00:14 の始まり) は使わない / 確定時刻の TC なし = 待機だけ / TC 以外のタイミングも選ぶ設定 (TC + TE) では従来どおり使わない",
       len(rc1.mkts()) == 1 and rc1.mkts()[0][1] == 14 and rc1.trades()[0][3] == 15 and rc1.u(1).nWait == 1 and rc1.u(1).nOrd == 1
       and orc1(rc1, b1, b5, ["ZC-D"])[0] and not rc2.mkts() and rc2.u(1).nWait == 1 and orc1(rc2, b1x, b5x, ["ZC-D"])[0]
       and not rc3.mkts() and rc3.u(1).nWait == 1 and not rc4.mkts() and rc4.u(1).nWait == 1 and orc1(rc4, b1t, b5t, ["ZC-D"], tims=("TC", "TE"))[0],
       f"{rc1.mkts()} {rc1.trades()} {rc2.mkts()} {rc4.mkts()}")
    #   a wait active at the start of the 5-minute bar ends there; a new contact on that bar with a close TC does not create a new wait
    AW5 = (4308, 4314, 4307.5, 4313)
    rows4b = [UP, TOUCH, AW5, (4313, 4314, 4301.5, 4306), UP, UP]
    b5, b1 = m1_rows_bars(rows4b, zr.zc(2, 1, 4300.0), tc1={(4, 0): [L]})
    at_close(b1, (4, 4))
    rc5 = run(["ZC-D"], b1, ov=dict(TC5, ztN=12))
    ck("WC2 5分単独: 足の開始時点で待機中 → 同じ 5分足 4 で待機が成立して終了 + 再接触 + 確定時刻の TC → 発注は 1 回、新しい待機は作らない (待機中の接触)",
       len(rc5.mkts()) == 1 and rc5.u(1).nWait == 1 and rc5.u(1).nSk[0] == 1 and rc5.u(1).nOrd == 1 and orc1(rc5, b1, b5, ["ZC-D"])[0], f"{rc5.counts()} {rc5.mkts()}")
    # ZCTS-3c ①: realtime updates (calc_on_every_tick). The wait started on the 1-minute bar 00:11; the bar 00:12's open completes a TC (open-time
    #   start check): the first update of 00:12 orders, the next update's price fills (not the open, not back in time); the confirmation of 00:12 does
    #   not order again and counts the wait once (not as 保有中)
    def rt(b1, ri, ticks, ov=TC1, zones=("ZC-D",)):
        r = Runner(list(zones), "OR", ("TC",), "OR", ov, src=src)
        for i, b in enumerate(b1):
            if i == ri:
                for (px, tco, tn) in ticks:
                    r.tick(b, px, tco, tn)
            r.step(b)
        return r
    b5, b1 = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows={(2, 1): TOUCH1}, tc1={(2, 2): [L]})
    rr1 = rt(b1, 12, [(4305.0, {L: tm(12)}, tm(12) + 1000), (4305.4, {L: tm(12)}, tm(12) + 3000), (4305.6, {L: tm(12)}, tm(12) + 9000)])
    u1 = rr1.u(1)
    rh = run(["ZC-D"], b1, ov=TC1)
    ck("WR1 リアルタイム (毎更新): 始値で成立した TC (00:12) → 00:12 の最初の更新で発注 → 次の更新の価格 4305.40 で約定 (00:12:03。始値・成立時刻へ遡らない)。"
       "同じ足の後の更新・確定では出し直さない (発注 1・成立 1・約定 1・保有中の見送り 0)。同じ系列の履歴の実行は確定で判定 → 次の足 00:13 の始値で約定",
       len(rr1.mkts()) == 1 and rr1.mkts()[0][1] == 12 and rr1.trades()[0][2] == tk(4305.4) and rr1.trades()[0][3] == 12
       and u1.nOrd == 1 and u1.nSat == 1 and u1.nFill == 1 and u1.nSk[1] == 0 and u1.rSg == tm(12) and u1.rOd == tm(12) + 1000 and u1.rFl == tm(12) + 3000
       and not u1.w and rh.trades()[0][3] == 13, f"{rr1.mkts()} {rr1.trades()} {rr1.counts()} {u1.rOd} {u1.rFl} {rh.trades()}")
    b5, b1 = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows={(2, 1): TOUCH1}, tc1={(2, 2): [L]})
    for x in b1:
        x["fb"] = -1
    rr2 = rt(b1, 12, [(4305.0, {L: tm(12)}, tm(12) + 1000), (4305.4, {L: tm(12)}, tm(12) + 3000)], ov=dict(TC1, fbUse=True))
    b5, b1 = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows={(2, 1): TOUCH1}, tc1={(2, 2): [L]})
    rr3 = rt(b1, 11, [(4305.0, {L: tm(11)}, tm(11) + 1000)])
    ck("WR2 リアルタイムの早い発注も既存の見送り条件 (上位足フィルター) に従い、見送りは確定時の通常の処理で 1 回だけ数える。接触 (待機の開始) は早めない: "
       "接触した足 (00:11) の更新では待機が無いので発注しない",
       not rr2.mkts() and rr2.u(1).nSk[3] == 1 and rr2.u(1).nSat == 1 and len(rr3.mkts()) == 1 and rr3.mkts()[0][1] == 12,
       f"{rr2.counts()} {rr3.mkts()}")
    # W2 signals before the contact and on the contact 1-minute bar are not used; a signal later in the same 5-minute bar is
    b5, b1 = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows={(2, 1): TOUCH1}, tc1={(2, 0): [L], (2, 1): [L]})
    r2 = run(["ZC-D"], b1, ov=TC1)
    ok2, det2 = orc1(r2, b1, b5, ["ZC-D"])
    b5, b1 = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows={(2, 1): TOUCH1}, tc1={(2, 4): [L]})
    r3 = run(["ZC-D"], b1, ov=TC1)
    ck("W2 接触前 (1分足 10 本目) と接触した 1分足 (11 本目) の TC は使わない (発注なし)。接触した 5分足の中でも、接触の後の 1分足 (14 本目 = その 5分足の最後) の TC は使う",
       not r2.mkts() and r2.u(1).nWait == 1 and ok2 and len(r3.mkts()) == 1 and r3.mkts()[0][1] == 14, f"{r2.mkts()} {r3.mkts()} {det2}")
    # W3 the wait counts 5-minute bars: contact in the 5-minute bar 2 (0th) -> valid through the close of the 5-minute bar 8 (N = 6)
    res3 = {}
    for nm, pos in (("8分後", (3, 4)), ("期限の 5分足の最後の 1分足", (8, 4)), ("期限の次の 1分足", (9, 0))):
        b5, b1 = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows={(2, 1): TOUCH1}, tc1={pos: [L]})
        rr = run(["ZC-D"], b1, ov=TC1)
        res3[nm] = (len(rr.mkts()), rr.u(1).nExp, orc1(rr, b1, b5, ["ZC-D"])[0])
    ck("W3 待機 N = 6 は 5分足 6 本 (1分チャートでも 6 分にしない): 接触 (5分足 2 の中の 1分足) から 8 分後の TC も有効、期限の 5分足 (8) の最後の 1分足 (00:44) の TC も有効 "
       "(期限ちょうど = 受付が先)、次の 1分足 (00:45) は期限切れの後で無効",
       res3 == {"8分後": (1, 0, True), "期限の 5分足の最後の 1分足": (1, 0, True), "期限の次の 1分足": (0, 1, True)}, str(res3))
    # W4 TC 5分 単独 on a 1-minute chart (5-minute contacts): the 5-minute start signal of the bar 3 (at 00:15, delivered on its first 1-minute
    #    bar) -> order at 00:16, filled at 00:16 (the old 5-minute chart: in the 5-minute bar 3 -> filled at 00:20 = 5 minutes later)
    rows4 = [UP, TOUCH, UP, UP, UP, UP]
    b5, b1 = m1_rows_bars(rows4, zr.zc(2, 1, 4300.0), tc1={(3, 0): [L]})
    r4 = run(["ZC-D"], b1, ov=TC5)
    ok4, det4 = orc1(r4, b1, b5, ["ZC-D"])
    b5o = rows_bars(rows4, zr.zc(2, 1, 4300.0), sig={3: [("TC", L)]})
    old = OLD_SRC()
    r4o = run(["ZC-D"], b5o, ov=TC5, s_=old) if old else None
    ck("W4 5分単独 (TC 5分だけ、1分チャート): 接触は確定 5分足 (5分足 2)。5分足 3 の開始判定 (00:15) は最初の 1分足の確定で処理 → 00:16 に発注 → 00:16 の 1分足の始値で約定。"
       "旧版 (dd5aaa1、5分チャート) は 5分足 3 の確定まで待ち 00:20 に約定 (さらに 5 分待っていた)",
       not r4["ztFine"] and len(r4.trades()) == 1 and r4.trades()[0][3] == 16 and r4.u(1).rFl == tm(16) and r4.u(1).rSg == tm(15) and ok4
       and r4o is not None and r4o.trades()[0][3] == 4 and b5o[4]["t"] == tm(20), f"{r4.trades()} {r4o.trades() if r4o else None} {det4}")
    # W5 TC 1分→5分 (5-minute contacts): the sequence completes on the 1-minute bar (3, 2) -> order at its close (no wait for the 5-minute close)
    b5, b1 = m1_rows_bars(rows4, zr.zc(2, 1, 4300.0), tc1={(3, 2): [L]})
    r5 = run(["ZC-D"], b1, ov=dict(TC1, tcU300=True))
    ok5, det5 = orc1(r5, b1, b5, ["ZC-D"])
    ck("W5 1分→5分 (5分を含むので接触は確定 5分足): 揃った 1分足 (00:17、5分足 3 の 3 本目) の確定で発注 → 00:18 の始値で約定 (5分足の確定 00:20 を待たない)",
       len(r5.mkts()) == 1 and r5.mkts()[0][1] == 17 and r5.trades()[0][3] == 18 and ok5, f"{r5.mkts()} {det5}")
    # W6 5-minute contacts: a TC inside the contact 5-minute bar (before its close) and on its last 1-minute bar is not used
    b5, b1 = m1_rows_bars(rows4, zr.zc(2, 1, 4300.0), tc1={(2, 1): [L], (2, 4): [L]})
    r6 = run(["ZC-D"], b1, ov=TC5)
    ck("W6 5分の接触: 接触した 5分足の中 (00:11) と最後の 1分足 (00:14、接触の判定と同じ足) の TC は使わない (待機はその 5分足の確定で始まる)",
       not r6.mkts() and r6.u(1).nWait == 1 and orc1(r6, b1, b5, ["ZC-D"])[0], f"{r6.hist[10:16]}")
    # W7 AND with a 5-minute timing: TC on (3, 1) + TE on the 5-minute bar 4 -> order at the close of the 5-minute bar 4 (1-minute bar (4, 4))
    b5, b1 = m1_rows_bars(rows4, zr.zc(2, 1, 4300.0), tc1={(3, 1): [L]}, sig5={4: [("TE", L)]})
    r7 = run(["ZC-D"], b1, tims=("TC", "TE"), tim="AND", ov=TC5)
    ok7, det7 = orc1(r7, b1, b5, ["ZC-D"], tims=("TC", "TE"), tim="AND")
    ck("W7 AND (TC + TE): TC は 1分足 00:16 で成立済み、TE は 5分足 4 の確定 (00:25) で成立 → 揃った 00:25 のチャート足で発注・00:25 の始値で約定。成立時刻 = 遅い方 00:25",
       len(r7.mkts()) == 1 and r7.mkts()[0][1] == 24 and r7.trades()[0][3] == 25 and r7.u(1).rSg == tm(25) and ok7, f"{r7.mkts()} {r7.u(1).rSg} {det7}")
    # W8 no double order: TC on two consecutive 1-minute bars -> one order (the wait ends at the first)
    b5, b1 = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows={(2, 1): TOUCH1}, tc1={(2, 2): [L], (2, 3): [L], (3, 0): [L]})
    r8 = run(["ZC-D"], b1, ov=TC1)
    ck("W8 同じ待機から重複発注しない: 接触後の 1分足 3 本に TC → 発注 1 回 (最初の足)。成立後の合図は新しい待機が無いので使われない",
       len(r8.mkts()) == 1 and r8.u(1).nOrd == 1 and r8.u(1).nSat == 1 and orc1(r8, b1, b5, ["ZC-D"])[0], f"{r8.mkts()}")
    # W9 the warm-up counts 5-minute bars on a 1-minute chart
    b5, b1 = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows={(2, 1): TOUCH1}, tc1={(2, 2): [L]})
    r9a = run(["ZC-D"], b1, ov=dict(TC1, zcWarm=3))
    r9b = run(["ZC-D"], b1, ov=dict(TC1, zcWarm=2))
    ck("W9 助走本数は 5分足で数える: 1分足 12 本目の成立時点で処理済みの 5分足は 2 本 → 助走 3 なら見送り「発注開始前・助走」、助走 2 なら発注 (1分足 12 本ではない)",
       not r9a.mkts() and r9a.u(1).nSk[4] == 1 and len(r9b.mkts()) == 1, f"{r9a.counts()} {r9b.counts()}")
    # W10 LONG and SHORT satisfied on the same 1-minute bar -> both skipped
    both = zr.merge(zr.zc(2, 1, 4300.0), zr.zc(1, 1, 4320.0))
    rowsb = [(4310, 4311, 4309, 4310)] * 6
    b5, b1 = m1_rows_bars(rowsb, both, m1rows={(2, 1): (4310, 4318.5, 4301.5, 4310)}, tc1={(2, 3): [L, S]})
    r10 = run(["ZC-D", "ZC-4H"], b1, ov=TC1)
    ck("W10 LONG と SHORT が同じ 1分足で成立 → 両方見送り (「両方向同時」)",
       r10.u(1).nSk[2] == 1 and r10.u(-1).nSk[2] == 1 and not r10.mkts() and orc1(r10, b1, b5, ["ZC-D", "ZC-4H"])[0], f"{r10.counts()}")
    # W11 a data anomaly stops the order also on a 1-minute bar (the state is decided on the 5-minute bars)
    zdF = zr.zd(2, 4300.0)
    b5, b1 = m1_rows_bars(rows, zdF, m1rows={(2, 1): TOUCH1}, tc1={(4, 1): [L]}, feeds={3: {"zdT3": 0.0}})
    r11 = run(["ZD-D"], b1, ov=TC1)
    b5, b1b = m1_rows_bars(rows, zdF, m1rows={(2, 1): TOUCH1}, tc1={(3, 3): [L]}, feeds={3: {"zdT3": 0.0}})
    r11b = run(["ZD-D"], b1b, ov=TC1)
    ck("W11 データ異常 (状態は 5分足の確定で判定): 待機中に ZD-D が外部 OFF (状態 8) の 5分足 3 が確定した後の 1分足 (00:21) の TC → 発注しない "
       "(見送り「データ異常」、待機終了)。5分足 3 の確定前 (00:18) の TC は、その時点で確定している 5分足 2 までの状態 (正常) で発注",
       not r11.mkts() and r11.u(1).nSk[6] == 1 and r11.u(1).nWait == 1 and orc1(r11, b1, b5, ["ZD-D"])[0] and len(r11b.mkts()) == 1
       and orc1(r11b, b1b, b5, ["ZD-D"])[0], f"{r11.counts()} {r11b.counts()}")
    # W13 5-minute contacts: a wait that ends on a 1-minute bar (TC) inside the 5-minute bar 4 still counts as "waiting at the start of that
    #     5-minute bar" for the contact found at its close (ZCTS-1b: no new wait from that bar)
    rows13 = [UP, TOUCH, (4308, 4313, 4307.5, 4312), (4312, 4313, 4301.8, 4306), UP, UP]
    b5, b1 = m1_rows_bars(rows13, zr.zc(2, 1, 4300.0), tc1={(4, 0): [L]})
    r13 = run(["ZC-D"], b1, ov=dict(TC5, ztN=12))
    ck("W13 5分の接触 × ZCTS-1b: 5分足 4 の最初の 1分足の TC で待機が成立・終了 → 同じ 5分足 4 の確定で見つかった接触 (離脱後の武装に到達) は「待機中の接触」"
       "(その 5分足の開始時点で待機中だったため。新しい待機は始めない)",
       len(r13.mkts()) == 1 and r13.u(1).nWait == 1 and r13.u(1).nCt == 2 and r13.u(1).nSk[0] == 1 and orc1(r13, b1, b5, ["ZC-D"])[0], f"{r13.counts()}")
    # W14 a TC on an invalid 1-minute bar (high < max(open, close)) -> skipped as 不正足 (the wait ends)
    b5, b1 = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows={(2, 1): TOUCH1, (3, 1): (4308, 4307, 4306, 4308)}, tc1={(3, 1): [L]})
    r14 = run(["ZC-D"], b1, ov=TC1)
    ck("W14 不正な 1分足 (高値 < 始値・終値) で TC が揃った → 発注しない (見送り「不正足」、待機終了)",
       not r14.mkts() and r14.u(1).nSk[5] == 1 and r14.u(1).nWait == 1 and orc1(r14, b1, b5, ["ZC-D"])[0], f"{r14.counts()}")
    # W15 the deadline (fine, N = 6: contact in the 5-minute bar 2 -> the deadline is the close of the 5-minute bar 8 = 00:45): a mid-bar STB
    #     completed by the 15-second bar closing exactly at 00:45 (tcPeekC on the last 1-minute bar) is valid; a start-of-bar signal with t = 00:45
    #     (needs the open after the deadline; on the next 1-minute bar) and one 15 seconds later are not
    res15 = {}
    for nm, tc1, tce in (("期限ちょうどに確定した 15秒足の途中 STB", {}, (8, 4)), ("期限ちょうどの開始判定 (t = 00:45、次の 1分足で届く)", {(9, 0): [L]}, None),
                         ("期限を 15秒過ぎた途中 STB (00:45:15、次の 1分足)", {(9, 0): [L]}, None)):
        b5, b1 = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows={(2, 1): TOUCH1}, tc1=tc1)
        if tce:
            b1[tce[0] * 5 + tce[1]]["sig"].add(("TCE", L))
        if nm.startswith("期限を 15秒"):
            b1[45]["tcT"] = {L: tm(45) + 15_000}
        rr = run(["ZC-D"], b1, ov=TC1)
        res15[nm] = (len(rr.mkts()), rr.mkts()[0][1] if rr.mkts() else None, rr.u(1).rSg, orc1(rr, b1, b5, ["ZC-D"])[0])
    b5, b1 = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows={(2, 1): TOUCH1}, tc1={(5, 0): [L]})
    b1[24]["sig"].add(("TCE", L))
    b1[25]["tcT"] = {L: tm(25)}
    r15d = run(["ZC-D"], b1, ov=TC1)
    res15["期限でない 5分足の確定ちょうどの途中 STB (次の 1分足で受け付ける)"] = (len(r15d.mkts()), r15d.mkts()[0][1] if r15d.mkts() else None, r15d.u(1).rSg,
                                                                 orc1(r15d, b1, b5, ["ZC-D"])[0])
    ck("W15 期限ちょうど (接触 = 5分足 2 の中、期限 = 5分足 8 の確定 00:45): 00:45 に確定した 15秒足の途中 STB で揃った合図 (成立時刻 00:45 = 期限) は期限の 1分足 "
       "(00:44、確定 00:45) で受け付けて発注 (次の 1分足へ送らない)。成立時刻 00:45 の開始判定 (始値が期限の後) と 00:45:15 の合図は期限切れの後 = 発注しない",
       res15 == {"期限ちょうどに確定した 15秒足の途中 STB": (1, 44, tm(45), True), "期限ちょうどの開始判定 (t = 00:45、次の 1分足で届く)": (0, None, None, True),
                 "期限を 15秒過ぎた途中 STB (00:45:15、次の 1分足)": (0, None, None, True),
                 "期限でない 5分足の確定ちょうどの途中 STB (次の 1分足で受け付ける)": (1, 25, tm(25), True)}, str(res15))
    # W16 切替時点 (default): the TC of the 1-minute bar P is decided at P's close (t = P's time_close, given by tcStepX on the chart bar P).
    #     1分単独: contact 00:11, P = the 1-minute bar 00:12 closes 00:13 -> order 00:13 -> filled at 00:13 = the open of the bar N (the switch moment)
    b5, b1 = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows={(2, 1): TOUCH1}, tc1={(2, 2): [L]})
    b1[12]["tcT"] = {L: tm(13)}
    r16 = run(["ZC-D"], b1, ov=TC1)
    #     5分単独 (5-minute contacts): contact on the 5-minute bar 2; P = the 5-minute bar 3 closes 00:20 (its last 1-minute bar 00:19) -> order 00:20 ->
    #     filled 00:20 = the open of the 5-minute bar 4 (= its first 1-minute bar)
    b5b, b1b = m1_rows_bars(rows4, zr.zc(2, 1, 4300.0), tc1={(3, 4): [L]})
    b1b[19]["tcT"] = {L: tm(20)}
    r16b = run(["ZC-D"], b1b, ov=TC5)
    #     1分→5分: 1-minute P 00:16 (t 00:17) then the 5-minute P bar 3 (t 00:20) -> complete at 00:20 on the chart bar 00:19
    b5c, b1c = m1_rows_bars(rows4, zr.zc(2, 1, 4300.0), tc1={(3, 4): [L]})
    b1c[19]["tcT"] = {L: tm(20)}
    r16c = run(["ZC-D"], b1c, ov=dict(TC1, tcU300=True))
    ck("W16 切替時点 (既定): 1分単独 = 1分足 00:12 の確定 (00:13) で成立 → その確定で発注 → 00:13 の始値 (切替の瞬間) で約定。5分単独 = 5分足 3 の確定 (00:20、最後の 1分足 00:19) "
       "で発注 → 00:20 の始値 = 5分足 4 の始値で約定。1分→5分 = 揃った 00:20 で発注 → 00:20 に約定",
       r16.mkts()[0][1] == 12 and r16.trades()[0][3] == 13 and r16.u(1).rSg == tm(13) and r16.u(1).rFl == tm(13) and orc1(r16, b1, b5, ["ZC-D"])[0]
       and r16b.mkts()[0][1] == 19 and r16b.trades()[0][3] == 20 and r16b.u(1).rSg == tm(20) and r16b.u(1).rFl == tm(20) == b5b[4]["t"]
       and r16c.trades()[0][3] == 20, f"{r16.mkts()} {r16.trades()} {r16b.mkts()} {r16b.trades()} {r16c.trades()}")
    # W12 the zone values / registration times / 5-minute numbers on a 1-minute chart == on the 5-minute chart (new source, random path)
    bars5 = add_anom(add_sig(zs.zcs_bars(4, 700), 4), 4)
    z5 = Runner(["ZC-D", "ZD-1H", "ZF-FVG-4H", "ZB-5m", "ZE-D"], "OR", ("TE",), "OR", {}, src=src)
    z5.run(bars5)
    b1 = to_1m([dict(b) for b in bars5])
    z1 = Runner(["ZC-D", "ZD-1H", "ZF-FVG-4H", "ZB-5m", "ZE-D"], "OR", ("TE",), "OR", {}, src=src)
    z1.run(b1)
    zh1 = [z1.zone_hist[i] for i in z1.d5_idx]
    reg = lambda rr: sorted((z.id, z.gid, z.aBar, z.aTime) for ix in rr["zsIx"] for z in ix.z)      # noqa: E731
    ck("W12 実行足を 1分にしても Zone は同じ: 5分足ごとの有効 Zone (ID・根拠・向き・帯・iFVG)・登録した 5分足の番号と時刻・ZB の帯・データ異常の状態が 5分チャートと一致",
       zh1 == z5.zone_hist and reg(z1) == reg(z5) and len(z5.zone_hist) == 700 and sum(len(h) for h in z5.zone_hist) > 1000
       and list(z1["zcMaOk"]) == list(z5["zcMaOk"]) and list(z1["lbZdStat"]) == list(z5["lbZdStat"]) and z1.chk_bad == 0, f"{len(zh1)}")
    return res


_OLD = {}


def OLD_SRC(rev=NEW_BASE):
    if rev not in _OLD:
        try:
            _OLD[rev] = subprocess.run(["git", "show", f"{rev}:ZoneConfluenceTimingStrategyXAU.pine"], cwd=ROOT, capture_output=True, text=True,
                                       check=True).stdout
        except Exception:        # noqa: BLE001
            _OLD[rev] = None
    return _OLD[rev]


def add_tc1(b1, seed, p=0.03):
    rnd = random.Random(seed * 17 + 9)
    for b in b1:
        b["sig"] = {("TC", d) for d in (1, -1) if rnd.random() < p}
    return b1


Z3_SETUPS = [(["ZC-D", "ZC-W"], "OR", ("TC",), "OR", TC1), (["ZB-5m", "ZC-4H"], "AND", ("TC",), "OR", dict(TC1, tcU15=True)),
             (["ZC-1H", "ZD-4H", "ZF-FVG-1H"], "OR", ("TC",), "OR", TC5), (["ZC-D", "ZE-4H"], "OR", ("TC", "TE"), "OR", TC1),
             (["ZB-1m", "ZC-4H"], "OR", ("TC", "TA"), "AND", TC15), (["ZC-1H", "ZC-4H", "ZB-5m"], "AND", ("TC",), "OR", dict(TC1, ztN=3, zcDepMin=10))]


def zcts3_random(seeds):
    """random 1-minute charts (5-minute paths split along the broker path, random TC per 1-minute bar) vs the oracle"""
    tot = dict(trades=0, fine_wait=0, m5_wait=0, ord=0, exp=0, fine_ord=0)
    for seed in seeds:
        bars5 = add_anom(add_sig(zs.zcs_bars(seed, 600), seed), seed)
        for si, (zones, comb, tims, tim, ov) in enumerate(Z3_SETUPS):
            b5 = [dict(b) for b in bars5]
            b1 = add_tc1(to_1m(b5), seed * 10 + si)
            r = Runner(zones, comb, tims, tim, ov).run(b1)
            orc = oracle(b1, prm_of(r), zs.zcr_snaps(b5, r.need, prm_of(r)), zones, comb, tims, tim)
            ok, det = compare(r, orc)
            cn = r.counts()
            fine = r["ztFine"]
            tot["trades"] += len(r.trades())
            tot["ord"] += sum(c["ord"] for c in cn.values())
            tot["exp"] += sum(c["exp"] for c in cn.values())
            tot["fine_wait" if fine else "m5_wait"] += sum(c["wait"] for c in cn.values())
            tot["fine_ord"] += sum(c["ord"] for c in cn.values()) if fine else 0
            check(f"W-C 乱数 1分チャート seed {seed}-{si} ({zones} {comb} / {tims} {tim} / {'細かい接触' if fine else '5分の接触'}) == オラクル (毎 1分足の状態・取引・件数)",
                  ok and len(r.hist) == len(b1), f"{cn} {det}")
    check("W-C 乱数 1分チャートの合計で、細かい接触の待機・発注、5分の接触の待機、期限切れ、約定が起きている",
          tot["fine_wait"] >= 30 and tot["m5_wait"] >= 20 and tot["fine_ord"] >= 5 and tot["exp"] >= 10 and tot["trades"] >= 10, str(tot))


def zcts3_same_as_old():
    """ZCTS-3 vs the version before (dd5aaa1, 5-minute chart only)"""
    old = OLD_SRC()
    if old is None:
        check("W-K 旧版 (dd5aaa1) を読めない", False)
        return
    bad5, bad1, n5, n1, ntr5, ntr1, nz = [], [], 0, 0, 0, 0, 0
    for seed in (1, 2, 3, 4, 5, 6):
        for j in (0, 1, 2, 3):
            bars = add_newza(add_anom(add_sig(zs.zcs_bars(seed, 1200), seed), seed))
            zones, comb, tims, tim, ov = random_setup(seed, j)
            rn = Runner(zones, comb, tims, tim, ov).run(bars)
            ro = Runner(zones, comb, tims, tim, ov, src=old).run(bars)
            n5 += 1
            ntr5 += len(rn.trades())
            if not (rn.hist == ro.hist and rn.trades() == ro.trades() and rn.counts() == ro.counts() and rn.zone_hist == ro.zone_hist):
                bad5.append((seed, j))
            # the same setup without TC on a 1-minute chart (path-consistent split) == the old version on the 5-minute chart
            tims1 = tuple(x for x in tims if x != "TC") or ("TE",)
            b5 = [dict(b) for b in bars]
            for b in b5:
                b["sig"] = {x for x in (b.get("sig") or ()) if x[0] != "TC"}
            ro1 = Runner(zones, comb, tims1, tim, ov, src=old).run(b5)
            b1 = to_1m([dict(b) for b in b5])
            rn1 = Runner(zones, comb, tims1, tim, ov).run(b1)
            n1 += 1
            ntr1 += len(ro1.trades())
            nz += sum(len(h) for h in ro1.zone_hist)
            if not (m1_trades(rn1) == ro1.trades() and rn1.counts() == ro1.counts() and [rn1.hist[i] for i in rn1.d5_idx] == ro1.hist
                    and [rn1.zone_hist[i] for i in rn1.d5_idx] == ro1.zone_hist and len(rn1.d5_idx) == len(b5)):
                bad1.append((seed, j))
    check("W-K 5分チャートの結果は旧版 (dd5aaa1) と一致 (TC を含む乱数 6 系列 × 4 設定: 毎足の武装・接触・待機・成立済み、取引、件数、有効 Zone)",
          not bad5 and n5 == 24 and ntr5 > 10, f"{bad5} trades={ntr5}")
    check("W-K TC を選ばない設定 (TA / TE / TD) は 1分チャートでも旧版 (5分チャート) と一致: 約定 (5分足・価格)・決済 (価格・5分足)・件数・5分足ごとの状態と有効 Zone "
          "(1分足は 5分足の値動きを broker の経路どおりに分けたもの。次の 5分の最初の 1分足の始値 = 5分足の始値)",
          not bad1 and n1 == 24 and ntr1 > 10 and nz > 1000, f"{bad1} trades={ntr1}")


def zcts3c_hist_same():
    """ZCTS-3c: the history (one confirmed execution per bar) equals ff3b540 (5-minute chart random setups / 1-minute chart TC setups)"""
    old = OLD_SRC("ff3b540")
    if old is None:
        check("W-K 旧版 (ff3b540) を読めない", False)
        return
    bad, n, ntr = [], 0, 0
    for seed in (1, 2, 3):
        for j in (0, 1, 2, 3):
            bars = add_newza(add_anom(add_sig(zs.zcs_bars(seed, 800), seed), seed))
            zones, comb, tims, tim, ov = random_setup(seed, j)
            rn = Runner(zones, comb, tims, tim, ov).run(bars)
            ro = Runner(zones, comb, tims, tim, ov, src=old).run(bars)
            n += 1
            ntr += len(rn.trades())
            if not (rn.hist == ro.hist and rn.trades() == ro.trades() and rn.counts() == ro.counts()):
                bad.append(("5m", seed, j))
        bars5 = add_anom(add_sig(zs.zcs_bars(seed, 400), seed), seed)
        for si, (zones, comb, tims, tim, ov) in enumerate(Z3_SETUPS):
            if set(tims) == {"TC"} and not fine_of(dict(ap.inputs(read(PINE)), **sel_inputs(zones, comb, tims, tim), **ov)):
                continue           # TC only with 5-minute contacts: ② (the contact-bar close TC) is new in ZCTS-3c
            b1 = add_tc1(to_1m([dict(b) for b in bars5]), seed * 10 + si)
            rn = Runner(zones, comb, tims, tim, ov).run(b1)
            ro = Runner(zones, comb, tims, tim, ov, src=old).run(b1)
            n += 1
            ntr += len(rn.trades())
            if not (rn.hist == ro.hist and rn.trades() == ro.trades() and rn.counts() == ro.counts()):
                bad.append(("1m", seed, si))
    check("W-K ZCTS-3c: 履歴の実行 (足ごとに確定で 1 回) は ff3b540 と一致 (5分チャートの乱数 3 系列 × 4 設定、1分チャートの TC 設定。取引・件数・毎足の状態)",
          not bad and ntr > 10, f"{bad} n={n} trades={ntr}")


def run_ticks(zones, bars, comb="OR", tims=("TC",), tim="OR", ov=None, src=None, ticks=True, ghost=None, rollback=True):
    """ZCTS-3e: the history tick mode run (the first bar runs once: the tick mode starts from the second bar). ticks = True (the broker path),
    "open2" (open, open, then the broker path: the second tick at the open price), or a function bar -> price list"""
    r = Runner(list(zones), comb, tims, tim, ov, src=src)
    for i, b in enumerate(bars):
        tk_ = None
        if i > 0:
            o, h, l, c = b["o"], b["h"], b["l"], b["c"]
            if o is None or h is None or l is None or c is None:
                tk_ = None
            elif ticks == "open2":
                tk_ = [o, o] + ([h, l, c] if abs(h - o) < abs(l - o) else [l, h, c])
            elif callable(ticks):
                tk_ = ticks(b)
            else:
                tk_ = ticks
        r.step(b, ticks=tk_, ghost=(ghost or {}).get(i), rollback=rollback)
    return r


def zcts3e_cases(src=None):
    """ZCTS-3e: the standard tester with calc_on_every_history_tick (the history tick mode, simulated)"""
    res = []

    def ck(name, ok, det=""):
        res.append((name, bool(ok), det))

    def tm(i):
        return zr.T0 + i * M1

    def mark(bars, idx, d=1, opn=True, tct=None):
        x = bars[idx]
        x["sig"] = set(x.get("sig") or ()) | {("TC", d)}
        if tct is not None:
            x["tcT"] = {d: tct}
        if opn:
            x["tcO"] = {d: x["t"]}
        return bars

    TOUCH1 = (4308, 4308.5, 4301.5, 4305)
    TOUCHS = (4312, 4318.5, 4311, 4314)          # high 4318.5 >= 4318: touches the SHORT band bottom of ZC-4H 4318..4322
    rows = [UP] * 10
    # E1 1分単独 LONG / SHORT: the 1-minute bar 00:12 opens and the open-time check completes the TC -> the first execution (tick 1, 00:12:00) orders
    #   -> filled at tick 2 (00:12:15, the path's next price), not at 00:13. Counted once (成立 1 / 発注 1 / 約定 1 / 保有中 0)
    b5, b1 = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows={(2, 1): TOUCH1, (2, 2): (4306.0, 4307, 4305.5, 4306.5)})
    mark(b1, 12)
    rL = run_ticks(["ZC-D"], b1, ov=TC1, src=src)
    uL = rL.u(1)
    b5, b1s = m1_rows_bars(rows, zr.zc(1, 1, 4320.0), m1rows={(2, 1): TOUCHS, (2, 2): (4314.0, 4315, 4313, 4314.5)})
    mark(b1s, 12, d=-1)
    rS = run_ticks(["ZC-4H"], b1s, ov=TC1, src=src)
    uS = rS.u(-1)
    ck("E1 履歴 tick モード 1分単独 LONG / SHORT: 新しい 1分足 00:12 の最初の実行 (始値の tick) で始値の TC が成立 → その実行で成行 → 次の tick (00:12:15) の価格で約定 "
       "(LONG 4305.5 / SHORT 4313。00:13 まで待たない・始値へ遡らない)。重複発注なし、成立・発注・約定は 1 回、保有中の見送りに数えない",
       rL.trades() == [("ZCTS-L", 1, tk(4305.5), 12, None, None, None)] and len(rL.mkts()) == 1 and rL.mkts()[0][1] == 12 and "始値" in rL.mkts()[0][4]
       and uL.rOd == tm(12) and uL.rFl == tm(12) + 15_000 and (uL.nSat, uL.nOrd, uL.nFill, uL.nSk[1]) == (1, 1, 1, 0)
       and rS.trades() == [("ZCTS-S", -1, tk(4313), 12, None, None, None)] and len(rS.mkts()) == 1 and (uS.nSat, uS.nOrd, uS.nFill) == (1, 1, 1),
       f"{rL.trades()} {rL.mkts()} {rL.counts()} {uL.rOd} {uL.rFl} {rS.trades()} {rS.counts()}")
    # E2 5分単独 (1-minute chart: the first 1-minute bar of the 5-minute bar 3 = 00:15; 5-minute chart: the bar 3) LONG / SHORT
    rows4c = [UP, TOUCH, UP, UP, UP, UP]
    b5, b1 = m1_rows_bars(rows4c, zr.zc(2, 1, 4300.0), m1rows={(3, 0): (4309.0, 4310, 4308.5, 4309.5)})
    mark(b1, 15)
    r2a = run_ticks(["ZC-D"], b1, ov=TC5, src=src)
    b5c = rows_bars(rows4c, zr.zc(2, 1, 4300.0))
    mark(b5c, 3)
    r2b = run_ticks(["ZC-D"], b5c, ov=TC5, src=src)
    b5s = rows_bars([UP, (4312, 4318.5, 4310, 4314), UP, UP, UP, UP], zr.zc(1, 1, 4320.0))
    mark(b5s, 3, d=-1)
    r2c = run_ticks(["ZC-4H"], b5s, ov=TC5, src=src)
    p3 = [b5c[3]["o"], b5c[3]["h"] if abs(b5c[3]["h"] - b5c[3]["o"]) < abs(b5c[3]["l"] - b5c[3]["o"]) else b5c[3]["l"]]
    q3 = [b5s[3]["o"], b5s[3]["h"] if abs(b5s[3]["h"] - b5s[3]["o"]) < abs(b5s[3]["l"] - b5s[3]["o"]) else b5s[3]["l"]]
    ck("E2 履歴 tick モード 5分単独: 1分チャートは 5分足 3 の最初の 1分足 00:15 の最初の実行で発注 → 次の tick 4308.5 で約定 (00:16 まで待たない)。"
       "5分チャートは 5分足 3 の最初の実行で発注 → 同じ 5分足の次の tick で約定 (LONG / SHORT)",
       r2a.trades() == [("ZCTS-L", 1, tk(4308.5), 15, None, None, None)] and len(r2a.mkts()) == 1
       and [t[:4] for t in r2b.trades()] == [("ZCTS-L", 1, tk(p3[1]), 3)] and r2b.mkts()[0][1] == 3
       and [t[:4] for t in r2c.trades()] == [("ZCTS-S", -1, tk(q3[1]), 3)] and r2c.mkts()[0][1] == 3,
       f"{r2a.trades()} {r2b.trades()} {r2c.trades()} {p3} {q3}")
    # E3 not at the open but inside the bar (00:12:30): not an open-time order. The confirmation-time processing decides at the last tick of 00:12
    #   (an 発注予定), orders at the first execution of 00:13, filled at its next tick. A TC that appears only on a middle tick of 00:12 (gone at the
    #   last tick) orders nothing
    b5, b1 = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows={(2, 1): TOUCH1, (2, 2): (4306.0, 4307, 4305.5, 4306.5)})
    mark(b1, 12, opn=False, tct=tm(12) + 30_000)
    r3 = run_ticks(["ZC-D"], b1, ov=TC1, src=src)
    b13 = b1[13]
    p13 = b13["h"] if abs(b13["h"] - b13["o"]) < abs(b13["l"] - b13["o"]) else b13["l"]
    b5, b1g = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows={(2, 1): TOUCH1, (2, 2): (4306.0, 4307, 4305.5, 4306.5)})
    r3g = run_ticks(["ZC-D"], b1g, ov=TC1, ghost={12: {1: [1], 2: [1]}}, src=src)
    ck("E3 始値では不成立・足の途中 (00:12:30) で成立: 始値の発注にしない。00:12 の最後の実行の判断 (発注予定) → 00:13 の最初の実行で発注 → 次の tick で約定 "
       "(従来の 00:13 の始値の代わりに 00:13 の 2 番目の tick)。途中の tick だけに出て最後の tick で消えた TC では発注しない",
       len(r3.mkts()) == 1 and r3.mkts()[0][1] == 13 and "始値" not in r3.mkts()[0][4] and r3.trades()[0][:4] == ("ZCTS-L", 1, tk(p13), 13)
       and r3.u(1).nOrd == 1 and r3.u(1).rOd == tm(13) and not r3g.mkts() and r3g.u(1).nSat == 0 and r3g.u(1).nWait == 1 and r3g.u(1).nExp == 1,
       f"{r3.mkts()} {r3.trades()} {r3g.mkts()} {r3g.counts()}")
    # E4 the higher-TF filter of the open-time order is the band at the bar start: a band turning blue only at the close of 00:12 does not allow
    #   the order at 00:12's first execution; the confirmation of 00:12 (blue) orders at 00:13's first execution
    b5, b1 = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows={(2, 1): TOUCH1, (2, 2): (4306.0, 4307, 4305.5, 4306.5)})
    mark(b1, 12)
    for i, x in enumerate(b1):
        x["fb"] = -1 if i < 12 else 1
    r4 = run_ticks(["ZC-D"], b1, ov=dict(TC1, fbUse=True), src=src)
    ck("E4 始値の発注の上位足フィルターは足の開始時点 (前の足の確定時) の帯: 00:12 の確定で青になる帯では 00:12 の最初の実行で発注しない。"
       "ZCTS-3f: 最初の実行で見送った始値の合図は、確定時の処理でも同じ理由 (フィルター) で見送る (再試行しない・後から入らない)",
       not r4.mkts() and r4.u(1).nSk[3] == 1 and r4.u(1).nSat == 1, f"{r4.mkts()} {r4.counts()}")
    # E5 R0: without the var rollback (the processing piles up within a bar) the script stops at the next bar
    try:
        run_ticks(["ZC-D"], b1[:20], ov=TC1, rollback=False, src=src)
        stopped = False
    except ap.PineScriptStopped as ex:
        stopped = "巻き戻っていない" in str(ex)
    ck("E5 足の中の実行で var が巻き戻らない場合 (途中の tick の処理が積み重なる) は次の足の最初の実行で停止する (runtime.error)", stopped)
    # E6 TC disabled (TE): the same decision (the 5-minute bar 3); the order at the first execution of the bar 4, filled at its next tick
    #   (the setting OFF: ordered at the close of 3, filled at the open of 4)
    b6 = rows_bars([UP, TOUCH, UP, UP, UP], zr.zc(2, 1, 4300.0), sig={3: [("TE", 1)]})
    r6t = run_ticks(["ZC-D"], b6, tims=("TE",), src=src)
    r6o = Runner(["ZC-D"], "OR", ("TE",), "OR", src=src).run(b6)
    p4 = b6[4]["h"] if abs(b6[4]["h"] - b6[4]["o"]) < abs(b6[4]["l"] - b6[4]["o"]) else b6[4]["l"]
    ck("E6 TC 無効 (TE だけ) の比較: 判断 (成立した 5分足 3・待機・件数) は設定 OFF と同じ。履歴 tick モードの約定は 5分足 4 の最初の実行で発注 → 次の tick "
       "(設定 OFF は 3 の確定で発注 → 4 の始値)",
       r6t.hist == r6o.hist and r6t.counts() == r6o.counts() and r6o.mkts()[0][1] == 3 and r6o.trades()[0][:4] == ("ZCTS-L", 1, tk(b6[4]["o"]), 4)
       and r6t.mkts()[0][1] == 4 and r6t.trades()[0][:4] == ("ZCTS-L", 1, tk(p4), 4) and r6t.u(1).rSg == r6o.u(1).rSg,
       f"{r6t.mkts()} {r6t.trades()} {r6o.mkts()} {r6o.trades()}")
    return res


def add_tco(b1, seed, p=0.5):
    """ZCTS-3e: mark a part of the TC signals established at the bar start (tcT default = the bar's time) as open-time (tcO)"""
    rnd = random.Random(seed * 31 + 5)
    for b in b1:
        o = {d: b["t"] for (k, d) in (b.get("sig") or ()) if k == "TC" and (b.get("tcT") or {}).get(d, b["t"]) == b["t"] and rnd.random() < p}
        if o:
            b["tcO"] = o
    return b1


def zcts3e_random():
    """ZCTS-3e: (1) the setting OFF (one execution per bar) == 2e861e6 even with open-time signals given; (2) the history tick mode with the
    second tick at the open (open, open, path) == the setting OFF (no open-time signals): the same decisions, waits, counts, zone registrations
    and trades (the deferred order fills at the open-priced second tick) — no duplicated processing over the ticks; (3) with open-time signals
    the tick mode orders them at the bar's first execution (fills inside that bar) and keeps one position / one order per wait"""
    old = OLD_SRC("2e861e6")
    bad1, bad2, bad3, n, ntr, nex, ne = [], [], [], 0, 0, 0, 0
    for seed in (1, 2):
        runs = []
        for j in (0, 1, 2):
            bars = add_tco(add_newza(add_anom(add_sig(zs.zcs_bars(seed, 500), seed), seed)), seed + j)
            zones, comb, tims, tim, ov = random_setup(seed, j)
            runs.append((bars, zones, comb, tims, tim, ov))
            tims1 = tuple(x for x in tims if x != "TC") or ("TE",)      # TC disabled (the comparison setting)
            runs.append((bars, zones, comb, tims1, tim, ov))
        bars5 = add_anom(add_sig(zs.zcs_bars(seed, 240), seed), seed)
        for si, (zones, comb, tims, tim, ov) in enumerate(Z3_SETUPS):
            runs.append((add_tco(add_tc1(to_1m([dict(b) for b in bars5]), seed * 10 + si), seed * 10 + si), zones, comb, tims, tim, ov))
        for (bars, zones, comb, tims, tim, ov) in runs:
            n += 1
            rf = Runner(zones, comb, tims, tim, ov).run(bars)
            if old is not None:
                ro = Runner(zones, comb, tims, tim, ov, src=old).run(bars)
                if not (rf.hist == ro.hist and rf.trades() == ro.trades() and rf.counts() == ro.counts()):
                    bad1.append((seed, zones, tims))
            nb = [dict(b) for b in bars]
            for b in nb:
                b.pop("tcO", None)
            rf2 = Runner(zones, comb, tims, tim, ov).run(nb)
            rt = run_ticks(zones, nb, comb, tims, tim, ov, ticks="open2")
            ntr += len(rf2.trades())
            nex += rt.n_exec
            if not (rt.hist == rf2.hist and rt.trades() == rf2.trades() and rt.counts() == rf2.counts() and rt.zone_hist == rf2.zone_hist):
                bad2.append((seed, zones, tims))
            if "TC" in tims:
                rt3 = run_ticks(zones, bars, comb, tims, tim, ov)
                pos, ok = 0, True
                for t_ in rt3.broker.trades_all():
                    if "始値" in (next((m[4] for m in rt3.mkts() if m[1] == t_["obar"] and m[2] == t_["id"]), "") or ""):
                        ne += 1
                        ok = ok and t_["bar"] == t_["obar"] and "tcO" in bars[t_["bar"]]
                    else:
                        ok = ok and t_["bar"] == t_["obar"]
                ok = ok and all(c["ord"] >= c["fill"] for c in rt3.counts().values())
                if not ok:
                    bad3.append((seed, zones))
    check("E-K 設定 OFF (履歴で 1 足 1 回) は 2e861e6 と一致 (始値の合図の入力があっても。5分チャートの乱数 + TC 無効の比較設定 + 1分チャートの TC 設定)",
          old is not None and not bad1, f"{bad1} n={n}")
    check("E-K 履歴 tick モード (2 番目の tick = 始値) は設定 OFF と一致: 毎足の状態・待機・成立済み・件数 (接触・待機開始・期限切れ・発注・約定)・有効 Zone の登録・取引。"
          "複数 tick の実行でも重複登録・待機本数の重複加算・重複発注なし (TC 無効の比較設定を含む)",
          not bad2 and ntr > 10 and nex > 3 * n * 100, f"{bad2} trades={ntr} exec={nex}")
    check("E-K 履歴 tick モード (始値の合図あり): 始値の発注は始値の合図のある足の最初の実行で出て同じ足の中で約定、ほかの発注 (発注予定) は決めた足の次の足の最初の実行で出て "
          "その足の中で約定。発注 >= 約定 (反転・同時保有なし = broker が検出)",
          not bad3 and ne > 3, f"{bad3} 始値の発注 {ne}")


def fix_env():
    """ZCTS-3f: the strategy's f_tcFix (TcFx / the first-update lines) + the library's f_evt / tcOpenMask, translated"""
    s, lib = read(PINE), read(LIBF)
    txt = blk(lib, "f_evt(float o, bool okP, int stP", "    [ms, mb, stS, sdS, sbS]\n") + "\n" + \
        blk(lib, "export tcOpenMask(", "    [ms, mb, stS]\n").replace("export ", "") + "\n" + \
        blk(s, "f_tcFix(ltb.TcLtf q, TcFx f, float v0) =>", "    true\n")
    env = ap.make_env(ap.Broker(), [])
    env.update(array__set=lambda a, i, v: a.__setitem__(i, v), tcSw=False, _VARS=set(), _VARIPS=set(), __first__=True)
    exec(compile(ap.Translator().translate(ap.logical_lines(txt)), "<fix>", "exec"), env)
    import types
    env["ltb"] = types.SimpleNamespace(tcOpenMask=env["tcOpenMask"])
    return env


def zcts3f_cases():
    """ZCTS-3f: (1) the open-mode start judgement with LINE1 / LINE2 at the first update of the new bar (SAT Band f_satBand evaluated with the
    new bar's high = low = close = open and volume = the first update's volume: tests/sss_sim.py sat_series); (2) realtime / history tick: only
    the first execution judges, a skip is not retried"""
    import types
    import sss_sim as ss
    res = []

    def ck(name, ok, det=""):
        res.append((name, bool(ok), det))

    env = fix_env()
    rng = random.Random(31)
    n_case = n_diff = n_ms = n_mb = n_st = 0
    bad = []
    for trial in range(1500):
        if trial % 10 == 0:
            # a trend, then the previous bar P with a long wick against it closing back (the LINE1 / LINE2 direction can turn at the new bar)
            dirn = rng.choice([1, -1])
            bars = []
            p = 2000.0
            for i in range(70):
                o = p
                if i < 69:
                    c = o - 0.4 * dirn + rng.gauss(0, 0.4)
                    h, lo = max(o, c) + rng.uniform(0, 0.4), min(o, c) - rng.uniform(0, 0.4)
                elif dirn == 1:
                    h, lo, c = o + rng.uniform(5, 12), o - rng.uniform(0, 0.5), o - rng.uniform(0, 0.4)
                else:
                    lo, h, c = o - rng.uniform(5, 12), o + rng.uniform(0, 0.5), o + rng.uniform(0, 0.4)
                bars.append(dict(o=o, h=h, l=lo, c=c, v=rng.uniform(50, 500)))
                p = c
        o_new = bars[-1]["c"] + rng.uniform(-6, 6)
        v0 = rng.uniform(0.5, 30.0)
        first = bars + [dict(o=o_new, h=o_new, l=o_new, c=o_new, v=v0)]          # the new bar at its first update
        ref = ss.sat_series(first)[-1]
        pv = ss.sat_series(bars)[-1]["prep"]                                         # the previous bar's f_satsPrep (P)
        sv = sum((b["h"] + b["l"] + b["c"]) / 3 * b["v"] for b in bars[-4:])
        vv = sum(b["v"] for b in bars[-4:])
        q = types.SimpleNamespace(t=[1000], o=[o_new], sp=[float(pv["st"]) if pv["okP"] else None], dp=[float(pv["sd"])], l1=[pv["l1s"]], l2=[pv["l2s"]],
                                  ms=[None], mb=[None], ss=[None], h20=[pv["hh20"]], w20=[pv["ll20"]], h9=[pv["hh9"]], w9=[pv["ll9"]])
        f = types.SimpleNamespace(t=1000, a1=pv["a1n"], a2=pv["a2n"], sv=sv, vv=vv, d1p=pv["d1"], d2p=pv["d2"], d1n=pv["d1s"], d2n=pv["d2s"])
        env["time"] = 1000
        env["f_tcFix"](q, f, v0)
        old = ss.f_evt(o_new, pv)
        pn = dict(pv, l1s=ref["l1"], l2s=ref["l2"])
        want = ss.f_evt(o_new, pn)
        n_case += 1
        ok = abs(q.l1[0] - ref["l1"]) < 1e-9 and abs(q.l2[0] - ref["l2"]) < 1e-9 and (q.ms[0], q.mb[0]) == want[:2] and q.ss[0] == ref["st"] == want[2]
        if not ok:
            bad.append((trial, q.l1[0], ref["l1"], q.ms[0], q.mb[0], q.ss[0], want[:3], ref["st"]))
        if old[:3] != want[:3]:
            n_diff += 1
        n_ms += 1 if want[0] else 0
        n_mb += 1 if want[1] else 0
        # the completed bar's high / low / close / volume are not inputs: the full bar gives other SAT Band values (state) in some cases
        full = bars + [dict(o=o_new, h=o_new + 3.0, l=o_new - 3.0, c=o_new + rng.uniform(-3, 3), v=400.0)]
        n_st += 1 if ss.sat_series(full)[-1]["st"] != ref["st"] or abs(ss.sat_series(full)[-1]["l1"] - ref["l1"]) > 1e-6 else 0
    ck("F1 「新しい足の始値で判定」の開始判定は、その足の最初の更新時点の LINE1 / LINE2 (SAT Band f_satBand を 高値 = 安値 = 終値 = 始値・出来高 = 最初の更新の出来高 "
       "で計算した値) と始値の比較: 線の値・開始帯 (赤 / 青 / フラット)・パターン A の SELL / BUY mask が SAT Band の最初の更新時点の値と一致 (乱数 400 系列)。"
       "前の足の基準値 (前の足の共通 Basis + anchor) とは判定が違う系列を含む。LONG / SHORT の mask が出る系列を含む",
       not bad and n_diff >= 3 and n_ms >= 3 and n_mb >= 3, f"{bad[:3]} diff={n_diff} ms={n_ms} mb={n_mb} n={n_case}")
    ck("F2 判定の入力は前の足までの確定データ・始値・最初の更新の出来高だけ (f_tcFix の引数)。完成後の高値・安値・終値・出来高で計算した SAT Band とは値が違う "
       "(= 完成した足の値を使っていない) 系列が多数ある。早い経路と確定時の処理は同じ値 (最初の実行の出来高 varip tcV0) で判定する",
       n_st > 100 and "varip float tcV0  = na" in read(PINE) and read(PINE).count("f_tcFix(tcO") == 4 and read(PINE).count("f_tcFix(tcQ") == 4
       and "float tcVo = barstate.isrealtime or zTick ? tcV0 : 0.0" in read(PINE) and "float tcVc = barstate.isrealtime or zTick ? tcV0 : 0.0" in read(PINE),
       f"{n_st}")

    def tm(i):
        return zr.T0 + i * M1

    def mark(bars, idx, d=1, opn=True):
        x = bars[idx]
        x["sig"] = set(x.get("sig") or ()) | {("TC", d)}
        if opn:
            x["tcO"] = {d: x["t"]}
        return bars

    TOUCH1 = (4308, 4308.5, 4301.5, 4305)
    OUT = (4303, 4304, 4302.5, 4303.5)
    rows = [UP] * 10
    # F3 skip at the first execution (holding), the position ends inside the bar (TP), the same open-time signal does not enter later
    #   (neither a later update nor the confirmation). Wait 1: contact 00:11 -> open TC 00:12 -> order -> position; departure, contact 00:18 (wait 2);
    #   00:19 opens with the open TC while holding -> skipped; TP inside 00:19 -> flat
    m1 = {(2, 1): TOUCH1, (2, 2): (4306.0, 4306.5, 4305.5, 4306.0), (2, 3): OUT, (2, 4): OUT, (3, 0): OUT, (3, 1): OUT, (3, 2): OUT,
          (3, 3): (4303, 4303.5, 4301.8, 4302.8), (3, 4): (4303, 4311, 4302.5, 4310)}
    b5, b1 = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows=m1)
    mark(b1, 12)
    mark(b1, 19)
    ov = dict(TC1, zsX=5, zcDepMin=5)
    rh = run_ticks(["ZC-D"], b1, ov=ov)
    rr = Runner(["ZC-D"], "OR", ("TC",), "OR", ov)
    for i, b in enumerate(b1):
        if i in (12, 19):
            rr.tick(b, b["o"], {1: b["t"]}, b["t"] + 1000)
            if i == 12:
                rr.tick(b, b["l"], {1: b["t"]}, b["t"] + 2000)
            else:
                rr.tick(b, 4311.0, {1: b["t"]}, b["t"] + 20_000)          # TP 4310.5 (from 4305.5) is reached -> flat
                rr.tick(b, 4310.0, {1: b["t"]}, b["t"] + 40_000)
        rr.step(b)
    uh, ur = rh.u(1), rr.u(1)
    ck("F3 最初の実行で保有中のため見送った始値の合図 (00:19) は、足の途中で TP により保有がなくなっても、後の更新でも確定時の処理でも入らない "
       "(見送り「保有中」1 回、発注は 00:12 の 1 回だけ)。履歴 tick モード・リアルタイムの両方",
       len(rh.mkts()) == 1 and rh.mkts()[0][1] == 12 and uh.nWait == 2 and uh.nSk[1] == 1 and uh.nSat == 2 and rh.trades()[0][5] == 19
       and len(rr.mkts()) == 1 and rr.mkts()[0][1] == 12 and ur.nWait == 2 and ur.nSk[1] == 1 and rr.trades()[0][5] == 19,
       f"{rh.mkts()} {rh.trades()} {rh.counts()} | {rr.mkts()} {rr.trades()} {rr.counts()}")
    # F4 realtime: the first update does not complete the TC; a later update would -> not retried (no order in the bar)
    b5, b1 = m1_rows_bars(rows, zr.zc(2, 1, 4300.0), m1rows={(2, 1): TOUCH1, (2, 2): (4306.0, 4307, 4305.5, 4306.5)})
    r4 = Runner(["ZC-D"], "OR", ("TC",), "OR", TC1)
    for i, b in enumerate(b1):
        if i == 12:
            r4.tick(b, 4306.0, None, b["t"] + 1000)
            r4.tick(b, 4306.2, {1: b["t"]}, b["t"] + 5000)
        r4.step(b)
    ck("F4 リアルタイムも最初の更新だけで判定: 最初の更新で不成立なら、後の更新で始値の合図が出ても発注しない (足の途中で再試行しない)",
       not r4.mkts() and r4.u(1).nWait == 1, f"{r4.mkts()}")
    # F5 the realtime order path at the first update: 1-minute / 5-minute, LONG / SHORT (filled at the next update's price)
    TOUCHS = (4312, 4318.5, 4311, 4314)
    got, want = {}, {}
    for nm, zones, feeds, m1r, idx, d, ovx in (("1分 LONG", ["ZC-D"], zr.zc(2, 1, 4300.0), {(2, 1): TOUCH1}, 12, 1, TC1),
                                               ("1分 SHORT", ["ZC-4H"], zr.zc(1, 1, 4320.0), {(2, 1): TOUCHS}, 12, -1, TC1),
                                               ("5分 LONG", ["ZC-D"], zr.zc(2, 1, 4300.0), {(2, j): TOUCH1 if j == 1 else UP for j in range(5)}, 15, 1, TC5),
                                               ("5分 SHORT", ["ZC-4H"], zr.zc(1, 1, 4320.0), {(2, j): TOUCHS if j == 1 else UP for j in range(5)}, 15, -1, TC5)):
        b5, b1 = m1_rows_bars(rows, feeds, m1rows=m1r)
        rx = Runner(zones, "OR", ("TC",), "OR", ovx)
        for i, b in enumerate(b1):
            if i == idx:
                rx.tick(b, b["o"], {d: b["t"]}, b["t"] + 1000)
                rx.tick(b, b["o"] + 0.4 * d, {d: b["t"]}, b["t"] + 3000)
            rx.step(b)
        got[nm] = ([m[1] for m in rx.mkts()], [(t[1], t[2], t[3]) for t in rx.trades()][:1], rx.u(d).nOrd)
        want[nm] = ([idx], [(d, tk(b1[idx]["o"] + 0.4 * d), idx)], 1)
    ck("F5 リアルタイムの最初の更新での発注: 1分単独 (00:12) / 5分単独 (5分足 3 の最初の 1分足 00:15)、LONG / SHORT → 次の更新の価格で約定、発注 1 回",
       got == want, f"{got}")
    return res


def zcts4_cases():
    """ZCTS-4: the wait control of TC-only settings (minimal cases): the deadline in time, the opposite breakout A / B / C, re-entry A / B / C,
    discarded signals and no duplicate orders"""
    res = []

    def ck(name, ok, det=""):
        res.append((name, bool(ok), det))

    def tm(i):
        return zr.T0 + i * M1

    def run(m1rows, sig, ov=TC1, rows=None, fb=None, tct=None, patB=()):
        b5, b1 = m1_rows_bars(rows or [UP] * 12, zr.zc(2, 1, 4300.0), m1rows=m1rows)
        for i in sig:
            b1[i]["sig"] = set(b1[i]["sig"]) | {("TC", 1)}
        for i, t in (tct or {}).items():
            b1[i]["sig"] = set(b1[i]["sig"]) | {("TC", 1)}
            b1[i]["tcT"] = {1: t}
        for i in patB:
            b1[i]["patB"] = {1}
        if fb:
            for i, x in enumerate(b1):
                x["fb"] = fb(i)
        return Runner(["ZC-D"], "OR", ("TC",), "OR", ov).run(b1)

    def mk(r):
        return [m[1] for m in r.mkts()]

    TOUCH1 = (4308, 4308.5, 4301.5, 4305)
    AWAY = (4312, 4314, 4309, 4313)
    # D1 deadline, 1-minute contact (00:11, confirmed 00:12) -> deadline 00:42: the open-time signal of the bar 00:42 (= the deadline) is valid,
    #    00:43 is not; an additional contact (after a departure, 00:13) does not extend
    ra = run({(2, 1): TOUCH1}, [42])
    rb = run({(2, 1): TOUCH1}, [43])
    rc = run({(2, 1): TOUCH1, (2, 2): AWAY, (2, 3): TOUCH1}, [43])
    ck("Z1 待機期限 (1分の接触 00:11、確定 00:12 → 期限 00:42): 成立時刻 = 期限ちょうど (00:42) の合図は有効、00:43 は無効 (期限切れ 1)。"
       "待機中の追加接触 (離脱後 00:13) で延長しない (00:43 は無効・待機中の接触 1)",
       mk(ra) == [42] and ra.u(1).wDead == tm(42) and not mk(rb) and rb.u(1).nExp == 1 and not mk(rc) and rc.u(1).nSk[0] == 1 and rc.u(1).nWait == 1,
       f"{mk(ra)} {mk(rb)} {rb.counts()} {mk(rc)} {rc.counts()}")
    # D2 deadline, 5-minute contact (5-minute bar 2, confirmed 00:15) -> deadline 00:45
    rows4c = [UP, TOUCH] + [UP] * 10
    rd = run({}, [45], ov=TC5, rows=rows4c)
    re_ = run({}, [46], ov=TC5, rows=rows4c)
    ck("Z2 待機期限 (5分の接触 = 5分足 2、確定 00:15 → 期限 00:45 = 従来の 5分足 6 本と同じ時刻): 00:45 の合図は有効、00:46 は無効",
       mk(rd) == [45] and rd.u(1).wDead == tm(45) and not mk(re_) and re_.u(1).nExp == 1, f"{mk(rd)} {mk(re_)} {re_.counts()}")
    # B1..B3 breakout (LONG: the contact band's lower edge 4298), judged on the confirmed close of the contact bar timeframe (1 minute here)
    BRK = (4300, 4300.5, 4296, 4297)      # close 4297 < 4298
    WICK = (4300, 4300.5, 4296, 4299)     # low below, close 4299 inside -> not a breakout
    BACK = (4299.5, 4300.5, 4299, 4300)   # close 4300 >= 4298 -> back inside
    BRK2 = (4297, 4297.5, 4296.5, 4297)   # still below
    rA = run({(2, 1): TOUCH1, (2, 2): BRK}, [13], ov=dict(TC1, ztBrM="A"))
    rC = run({(2, 1): TOUCH1, (2, 2): BRK}, [13], ov=dict(TC1, ztBrM="C"))
    rCw = run({(2, 1): TOUCH1, (2, 2): WICK}, [13], ov=dict(TC1, ztBrM="C"))
    rB = run({(2, 1): TOUCH1, (2, 2): BRK, (2, 3): BRK2, (2, 4): BACK}, [13, 15], ov=dict(TC1, ztBrM="B"))
    rB2 = run({(2, 1): TOUCH1, (2, 2): BRK, (2, 3): BRK2, (2, 4): BACK}, [13], ov=dict(TC1, ztBrM="B"))
    rB3 = run({(2, 1): TOUCH1, (2, 2): BRK, (2, 3): BRK2, (2, 4): BACK}, [14], ov=dict(TC1, ztBrM="B"))
    ck("Z3 突き抜け (LONG = 下限 4298 を確定終値で下回る): A = 入れる / C = 突き抜けた確定足で待機解除 (後の合図で入らない)・ヒゲだけ (終値 4299) では解除しない / "
       "B = 制限中 (00:13) の合図は破棄、終値が下限以上に戻った後 (00:14 の確定) の新しい合図 (00:15) で入る。制限中の合図を復帰後に使わない。"
       "制限中に確定した足 (00:14) の合図も破棄 (合図の可否は直前に確定した足の状態)",
       mk(rA) == [13] and not mk(rC) and rC.u(1).nBrk == 1 and not rC.u(1).w and mk(rCw) == [13]
       and mk(rB) == [15] and rB.u(1).nBrkD == 1 and rB.u(1).nBrk == 1 and not mk(rB2) and rB2.u(1).nBrkD == 1 and rB2.u(1).w is False
       and not mk(rB3) and rB3.u(1).nBrkD == 1,
       f"{mk(rA)} {mk(rC)} {rC.counts()} {mk(rCw)} {mk(rB)} {rB.u(1).nBrkD} {mk(rB2)} {mk(rB3)}")
    # R re-entry (X = 5): the signal 00:12 -> order -> filled 00:13 (4304) -> TP 4309 in 00:14 -> flat
    E12 = (4304, 4305, 4303, 4304)
    E13 = (4304, 4305, 4303.5, 4304.5)
    E14 = (4305, 4310, 4304.5, 4309.5)
    Q = (4309.5, 4310, 4309, 4309.5)
    base = {(2, 1): TOUCH1, (2, 2): E12, (2, 3): E13, (2, 4): E14, (3, 0): Q, (3, 1): Q, (3, 2): Q}
    rRB = run(base, [12, 16], ov=dict(TC1, zsX=5, ztReM="B"))
    rRBp = run(base, [12, 16], ov=dict(TC1, zsX=5, ztReM="B"), patB=[16])
    rRBh = run(base, [12, 13], ov=dict(TC1, zsX=5, ztReM="B"))
    rRBx = run(base, [12, 14], ov=dict(TC1, zsX=5, ztReM="B"))
    rRBd = run(base, [12, 43], ov=dict(TC1, zsX=5, ztReM="B"))
    rRA = run(base, [12, 16], ov=dict(TC1, zsX=5, ztReM="A"))
    reb = dict(base)
    reb.update({(3, 0): AWAY, (3, 1): TOUCH1})       # departure (00:15) and a new contact (00:16) within the first wait's deadline
    rRA2 = run(reb, [12, 17], ov=dict(TC1, zsX=5, ztReM="A"))
    rRC2 = run(reb, [12, 17], ov=dict(TC1, zsX=5, ztReM="C"))
    ck("Z4 再エントリー: B = 決済 (00:14 の TP) 後に成立したパターン A の新しい合図 (00:16) で再エントリー (期限は延長しない)。パターン B の合図・保有中 (00:13) の合図・"
       "決済の足 (00:14) の合図・期限後 (00:43) の合図では入らない / A = 発注した待機は終わり、決済後の合図では入らない。離脱後の新しい接触 (00:16) の待機なら入る / "
       "C = 最初のエントリーの期限 (00:42) までは新しい接触でも待機を作らない",
       mk(rRB) == [12, 16] and rRB.u(1).nRe == 1 and rRB.u(1).wDead == tm(42) and mk(rRBp) == [12] and mk(rRBh) == [12] and mk(rRBx) == [12]
       and mk(rRBd) == [12] and mk(rRA) == [12] and mk(rRA2) == [12, 17] and rRA2.u(1).nWait == 2 and mk(rRC2) == [12] and rRC2.u(1).nReB == 1
       and rRC2.u(1).nWait == 1,
       f"B {mk(rRB)} {mk(rRBp)} {mk(rRBh)} {mk(rRBx)} {mk(rRBd)} A {mk(rRA)} {mk(rRA2)} C {mk(rRC2)} {rRC2.counts()}")
    # S skipped signals are discarded and the wait goes on; no reuse of the same signal; a new signal is required
    rS1 = run({(2, 1): TOUCH1}, [12], ov=dict(TC1, fbUse=True), fb=lambda i: -1 if i < 13 else 1)
    rS2 = run({(2, 1): TOUCH1}, [12], ov=dict(TC1, fbUse=True), fb=lambda i: -1 if i < 13 else 1, tct={13: tm(12)})
    rS3 = run({(2, 1): TOUCH1}, [12, 16], ov=dict(TC1, fbUse=True), fb=lambda i: -1 if i < 13 else 1)
    ck("Z5 見送り・重複: フィルターで見送った合図 (00:12) は破棄、待機は継続 (見送り 1・破棄 1・待機中)。同じ合図 (成立 00:12) を次の足でも受け取っても使わない / "
       "フィルターが変わった後も古い合図で遅れて入らず、新しい合図 (00:16) で入る (発注 1 回)",
       not mk(rS1) and rS1.u(1).nSk[3] == 1 and rS1.u(1).nDrop == 1 and rS1.u(1).nExp == 1 and not mk(rS2) and mk(rS3) == [16] and rS3.u(1).nOrd == 1,
       f"{mk(rS1)} {rS1.counts()} {mk(rS2)} {mk(rS3)}")
    return res


def zcts4b_cases():
    """ZCTS-4b: the paths not yet run in ZCTS-4 (re-entry B by the open-time order, SHORT breakout / re-entry, breakout on 5-minute contacts),
    the deadline-bar open-time signal, and the other settings keep f2e7fb2's wait management"""
    res = []

    def ck(name, ok, det=""):
        res.append((name, bool(ok), det))

    def tm(i):
        return zr.T0 + i * M1

    def bars_of(m1rows, sig=(), d=1, feeds=None, rows=None, tct=None, tco=()):
        b5, b1 = m1_rows_bars(rows or [UP] * 12, feeds or zr.zc(2, 1, 4300.0), m1rows=m1rows)
        for i in sig:
            b1[i]["sig"] = set(b1[i]["sig"]) | {("TC", d)}
        for i, t in (tct or {}).items():
            b1[i]["sig"] = set(b1[i]["sig"]) | {("TC", d)}
            b1[i]["tcT"] = {d: t}
        for i in tco:
            b1[i]["tcO"] = {d: b1[i]["t"]}
        return b1

    def mk(r):
        return [m[1] for m in r.mkts()]

    TOUCH1 = (4308, 4308.5, 4301.5, 4305)
    # G1 re-entry B by the open-time order (history tick mode): the first order (00:12 mid-bar signal -> planned -> 00:13 first execution, filled at
    #    its next tick 4303.5), TP 4308.5 in 00:14; 00:16 opens with a pattern A signal -> ordered at 00:16's first execution, filled inside 00:16;
    #    the confirmation of 00:16 does not order it again
    E12 = (4304, 4305, 4303, 4304)
    E13 = (4304, 4305, 4303.5, 4304.5)
    E14 = (4305, 4310, 4304.5, 4309.5)
    Q = (4309.5, 4310, 4309, 4309.5)
    base = {(2, 1): TOUCH1, (2, 2): E12, (2, 3): E13, (2, 4): E14, (3, 0): Q, (3, 1): Q, (3, 2): Q}
    b1 = bars_of(base, sig=[16], tct={12: tm(12) + 30_000}, tco=[16])
    rg = run_ticks(["ZC-D"], b1, ov=dict(TC1, zsX=5, ztReM="B"))
    ug = rg.u(1)
    ck("G1 再エントリー B の始値発注 (履歴 tick モード): 決済 (00:14) 後、00:16 の始値のパターン A の合図 → 00:16 の最初の実行で発注 → 同じ足の次の tick で約定。"
       "確定時に同じ合図で重複発注しない (発注 2 = 最初 + 再エントリー 1)",
       mk(rg) == [13, 16] and [t[3] for t in rg.trades()] == [13, 16] and "始値" in rg.mkts()[1][4] and ug.nOrd == 2 and ug.nRe == 1 and ug.nWait == 1 and ug.nExp == 1,
       f"{rg.mkts()} {rg.trades()} {rg.counts()} {ug.nRe}")
    # G2 SHORT (ZC-4H 4318..4322, contact 00:11 high 4318.5): breakout = a confirmed close above the upper edge 4322
    TS = (4312, 4318.5, 4311, 4314)
    SBRK = (4320, 4324, 4319.5, 4323)
    SBRK2 = (4323, 4323.5, 4322.5, 4323)
    SBACK = (4321, 4321.5, 4320, 4321)
    SWICK = (4320, 4324, 4319.5, 4321)
    fs = zr.zc(1, 1, 4320.0)
    run = lambda m, sig, ov: Runner(["ZC-4H"], "OR", ("TC",), "OR", ov).run(bars_of(m, sig=sig, d=-1, feeds=fs))      # noqa: E731
    sB = run({(2, 1): TS, (2, 2): SBRK, (2, 3): SBRK2, (2, 4): SBACK}, [13, 15], dict(TC1, ztBrM="B"))
    sB2 = run({(2, 1): TS, (2, 2): SBRK, (2, 3): SBRK2, (2, 4): SBACK}, [13], dict(TC1, ztBrM="B"))
    sC = run({(2, 1): TS, (2, 2): SBRK}, [13], dict(TC1, ztBrM="C"))
    sCw = run({(2, 1): TS, (2, 2): SWICK}, [13], dict(TC1, ztBrM="C"))
    SE12 = (4316, 4317, 4315, 4316)
    SE13 = (4316, 4316.5, 4315, 4315.5)
    SE14 = (4315, 4315.5, 4310, 4310.5)
    SQ = (4310.5, 4311, 4310, 4310.5)
    sbase = {(2, 1): TS, (2, 2): SE12, (2, 3): SE13, (2, 4): SE14, (3, 0): SQ, (3, 1): SQ, (3, 2): SQ}
    sR = run(sbase, [12, 16], dict(TC1, zsX=5, ztReM="B"))
    sRh = run(sbase, [12, 13], dict(TC1, zsX=5, ztReM="B"))
    ck("G2 SHORT: 突き抜け B = 上限 4322 より上で確定 (00:12) → 制限、制限中 (00:13) の合図は破棄、上限以下に戻った後 (00:14) の新しい合図 (00:15) で入る / "
       "C = 突き抜けで解除・ヒゲだけ (終値 4321) では解除しない / 再エントリー B = 決済 (00:14 の TP) 後のパターン A の新しい合図 (00:16) で再エントリー、保有中の合図では入らない",
       mk(sB) == [15] and sB.u(-1).nBrkD == 1 and not mk(sB2) and not mk(sC) and sC.u(-1).nBrk == 1 and mk(sCw) == [13]
       and mk(sR) == [12, 16] and sR.u(-1).nRe == 1 and mk(sRh) == [12],
       f"{mk(sB)} {mk(sB2)} {mk(sC)} {mk(sCw)} {mk(sR)} {mk(sRh)}")
    # G3 breakout on 5-minute contacts (TC 5分単独): judged on the confirmed 5-minute close (the 5-minute bar 3 closes 4297 < 4298 = breakout;
    #    a 5-minute bar whose 1-minute closes go below but which closes at 4299 is not)
    rows3 = [UP, TOUCH, (4300, 4301, 4296, 4297)] + [UP] * 9
    rows3w = [UP, TOUCH, (4300, 4301, 4296, 4299)] + [UP] * 9
    r5 = lambda rows, ov: Runner(["ZC-D"], "OR", ("TC",), "OR", ov).run(bars_of({}, sig=[25], rows=rows))       # noqa: E731
    g3c = r5(rows3, dict(TC5, ztBrM="C"))
    g3w = r5(rows3w, dict(TC5, ztBrM="C"))
    m1c = [c for (_, _, _, c) in split5(dict(o=4300, h=4301, l=4296, c=4299))]
    ck("G3 5分の接触の突き抜け: 判定は 5分足の確定終値 (5分足 3 の終値 4297 < 下限 4298 → C で解除、後の合図で入らない)。1分足の終値が下限を下回っても 5分足の終値 4299 が"
       "下限以上なら突き抜けにしない (待機継続 → 合図で入る)",
       not mk(g3c) and g3c.u(1).nBrk == 1 and mk(g3w) == [25] and g3w.u(1).nBrk == 0 and min(m1c) < 4298,
       f"{mk(g3c)} {g3c.counts()} {mk(g3w)} {m1c}")
    # G4 the bar starting at the deadline (00:42): the open-time signal (00:42 = the deadline) and a later signal in the same bar (00:42:30) ->
    #    the open-time one is used (the confirmation; setting OFF history)
    b1 = bars_of({(2, 1): TOUCH1}, tct={42: tm(42) + 30_000}, tco=[42])
    g4 = Runner(["ZC-D"], "OR", ("TC",), "OR", TC1).run(b1)
    b1n = bars_of({(2, 1): TOUCH1}, tct={42: tm(42) + 30_000})
    g4n = Runner(["ZC-D"], "OR", ("TC",), "OR", TC1).run(b1n)
    ck("G4 期限ちょうどの足 (00:42 開始) に始値の合図 (成立 00:42 = 期限) と足の途中の合図 (00:42:30) がある → 始値の合図で入る (成立時刻 00:42)。途中の合図だけなら入らない",
       mk(g4) == [42] and g4.u(1).rSg == tm(42) and not mk(g4n) and g4n.u(1).nExp == 1, f"{mk(g4)} {g4.u(1).rSg} {mk(g4n)}")
    # G5 the other settings keep f2e7fb2's wait management (TC 15秒→1分→5分 / TC + TE, with a ZCTS-4 mode set)
    old = OLD_SRC("f2e7fb2")
    bars5 = add_anom(add_sig(zs.zcs_bars(3, 300), 3), 3)
    bad = []
    for zones, comb, tims, tim, ov in ((["ZC-D", "ZC-W"], "OR", ("TC",), "OR", TC15), (["ZC-D", "ZE-4H"], "OR", ("TC", "TE"), "OR", TC1)):
        b1 = add_tc1(to_1m([dict(b) for b in bars5]), 5)
        rn = Runner(zones, comb, tims, tim, dict(ov, ztBrM="C", ztReM="B")).run(b1)
        ro = Runner(zones, comb, tims, tim, ov, src=old).run(b1)
        if not (rn.hist == ro.hist and rn.trades() == ro.trades() and rn.counts() == ro.counts() and not rn["zt4"]):
            bad.append((tims, len(rn.trades()), len(ro.trades())))
    ck("G5 サッツバンド単独 1分 / 5分以外 (TC 15秒→1分→5分、TC + TE) は、突き抜け C・再エントリー B を選んでも f2e7fb2 と同じ (毎足の状態・取引・件数。5分足 N 本の期限・見送りで終了)",
       old is not None and not bad, str(bad))
    return res


def zcts3_causality():
    bars5 = add_anom(add_sig(zs.zcs_bars(7, 500), 7), 7)
    b1 = add_tc1(to_1m([dict(b) for b in bars5]), 7)
    full = Runner(["ZC-D", "ZC-W", "ZB-5m"], "OR", ("TC",), "OR", TC1).run(b1)
    half = Runner(["ZC-D", "ZC-W", "ZB-5m"], "OR", ("TC",), "OR", TC1).run(b1[:1200])
    cut = lambda tt: [t[:4] + (t[4:] if t[5] is not None and t[5] < 1199 else ()) for t in tt if t[3] < 1199]      # noqa: E731
    check("W-K 1分チャートの因果性: 前半だけの実行 == 全体実行の前半 (毎 1分足の状態・約定・前半の決済)。約定は発注した 1分足の次の (有効な) 1分足の始値だけ",
          full.hist[:1200] == half.hist and cut(full.trades()) == cut(half.trades()) and len(half.trades()) > 0
          and all(next_open(b1, t["obar"]) == (t["bar"], t["px"]) for t in full.broker.trades_all()), f"{len(half.trades())}")


# ----------------------------------------------------------------------------------------------------------------
# ZCTS-3: the library's TC per chart bar (LabTimingXAU.pine tcStepC, translated) vs tcStep (5-minute bars) and the standalone models
LIBF = os.path.join(ROOT, "LabTimingXAU.pine")
S15 = 15_000


def lib_env():
    s = read(LIBF)
    a = s.index("// TC サッツバンド転換: 状態・設定・入力")
    b = s.index("// TD ストキャスMTF (Lab LAB-19 の写し")
    txt = s[a:b].replace("export type", "type").replace("\nexport ", "\n")
    env = ap.make_env(ap.Broker(), [])
    env.update(array__new=lambda n=0, v=None: [v] * n, array__copy=lambda a_: list(a_), array__includes=lambda arr, v: v in arr,
               array__insert=lambda arr, i, v: arr.insert(i, v))
    exec(compile(ap.Translator().translate(ap.logical_lines(txt)), "<LabTimingXAU TC>", "exec"), env)
    import copy as _cp
    env["TcState"].copy = lambda self: _cp.copy(self)          # Pine's built-in UDT copy() (shallow)
    return env


def pack16(p):
    p = tuple(p) + (None, 0, 0)[len(p) - 13:] if len(p) < 16 else tuple(p)
    return [p[0], p[1] or 0, p[2] or 0, p[3], p[4], p[5], p[6], p[7], p[8], p[9], p[10], p[11], p[12], p[13], p[14] or 0, p[15] or 0]


def tc_cfg(env, useA=None, useB=None, wait=5):
    A, B = useA or (False,) * 4, useB or (False,) * 4
    return env["TcCfg"].new(wait, useA is not None, *A, useB is not None, *B, True, True, True, True, False, [False] * 48)


def ltf(env, packs, rows=None):
    cols = list(zip(*[pack16(p) for p in packs])) if packs else [()] * 16
    cols = [list(c) for c in cols]
    if rows is None:
        return env["TcLtf"].new(*cols, None, None, None, None)
    return env["TcLtf"].new(*cols, [r["h"] for r in rows], [r["l"] for r in rows], [r["c"] for r in rows], [r["TC"] for r in rows])


def run_lib(env, T, b15, tfs, cms, useA=None, useB=None, old=False, drop=None):
    """tcStepC on chart bars of cms ms (or tcStep on 5-minute bars with old=True). drop = rank whose data is replaced by junk (unselected).
    Returns {(chart bar start, p, d): latest time}"""
    st = env["tcNew"]()
    cfg = tc_cfg(env, useA, useB)
    starts = sorted({t - t % cms for t in T})
    rk = {r: dict(zip(tfs[r][0], tfs[r][1])) for r in range(4)}
    if drop is not None:
        rk[drop] = {k: (k, 2, 2, 1.0, 1, 1, 0.5, 0.5, None, None, None, None, k - 1, 0, 7, 7) for k in rk[drop]}
    out = {}
    for cs in starts:
        ce = cs + cms
        idx = [i for i, t in enumerate(T) if cs <= t < ce]
        rows = [dict(h=b15[i]["h"], l=b15[i]["l"], c=b15[i]["c"], TC=T[i] + S15) for i in idx]
        q15 = ltf(env, [rk[0][T[i]] for i in idx], rows)
        qs = [ltf(env, [rk[r][k] for k in sorted(rk[r]) if cs <= k < ce]) for r in (1, 2, 3)]
        env.update(time=cs, time_close=ce)
        if old:
            p5 = pack16(rk[3][cs])
            sig = env["tcStep"](st, cfg, q15, qs[0], qs[1], env["TcCur"].new(*p5), None, None, None, None, None, None, None, None)
        else:
            sig = env["tcStepC"](st, cfg, q15, qs[0], qs[1], qs[2], cms, None, None, None, None, None, None, None, None)
        for q, v in enumerate(sig):
            if v is not None:
                out[(cs, q // 2, q % 2)] = v
    return out


def model_sig(T, b15, tfs, cms, useA=None, useB=None):
    """the standalone models (tests/sss_sim.py mid_model = 帯→フラット / model_b = フラット→帯): completion time = the latest event of the
    completed sequence; reported on the chart bar containing it. Key (chart bar start, pattern, d 0 SELL / 1 BUY)."""
    import sss_sim as ss
    out = {}
    for p, sig in ((0, ss.mid_model(T, b15, tfs, use=useA)[0] if useA else []), (1, ss.model_b(tfs, useB)[0] if useB else [])):
        for (_x, dr, times) in sig:
            t = max(times)
            key = (t - t % cms, p, 0 if dr == "SELL" else 1)
            out[key] = max(out.get(key, t), t)
    last = max(t - t % cms for t in T)
    return {k: v for k, v in out.items() if k[0] <= last}


def lib_cases():
    import sss_sim as ss
    from datetime import datetime, timezone
    env = lib_env()
    T0_ = int(datetime(2026, 1, 5, 1, 0, tzinfo=timezone.utc).timestamp() * 1000)
    settings = [((False, False, True, False), None), ((False, False, False, True), None), ((True, False, True, False), None),
                ((False, True, True, True), None), (None, (False, True, True, False)), ((True, True, True, False), (False, False, True, True)),
                ((True, True, True, True), (True, True, True, True))]
    same_old = n_old = agree = n_runs = nsig = 0
    diffs = []
    per_tf = {}
    for seed in (515, 522, 526):
        rng = ss.random.Random(seed)
        b15 = ss.regime_bars(rng, 960, vol=rng.choice([0.3, 0.8]))
        T = [T0_ + i * S15 for i in range(len(b15))]
        tfs = ss.series_tfs(T, b15)
        for useA, useB in settings:
            o5 = run_lib(env, T, b15, tfs, 300_000, useA, useB, old=True)
            n5 = run_lib(env, T, b15, tfs, 300_000, useA, useB)
            n_old += 1
            same_old += o5 == n5
            for cms in (15_000, 30_000, 60_000, 300_000):
                got = run_lib(env, T, b15, tfs, cms, useA, useB)
                exp = model_sig(T, b15, tfs, cms, useA, useB)
                n_runs += 1
                nsig += len(exp)
                per_tf[cms] = per_tf.get(cms, 0) + len(exp)
                agree += got == exp
                if got != exp and len(diffs) < 3:
                    diffs.append((seed, cms, useA, useB, sorted(set(got.items()) ^ set(exp.items()))[:3]))
    check("L ライブラリ tcStepC (/3 で追加) を 5分足ごとに呼ぶと、既存の tcStep (/2) と毎足同じ合図 (3 系列 × 7 設定。両パターン・単独 / 複数の時間足)",
          same_old == n_old == 21, f"{same_old}/{n_old}")
    check("L tcStepC をチャート足 (15秒 / 30秒 / 1分 / 5分) ごとに呼んだ合図 (成立時刻・パターン・方向・報告するチャート足) == 単体インジの独立モデル "
          "(tests/sss_sim.py の mid_model / model_b: 選んだ時間足を短い順に揃える・同時刻・待ち時間・成立記録の消去)",
          agree == n_runs and nsig > 100 and all(v > 10 for v in per_tf.values()), f"{agree}/{n_runs} {per_tf} {diffs}")
    # unselected timeframes do not change the result
    same_u, n_u, chg = True, 0, 0
    for seed in (515, 522, 526):
        rng = ss.random.Random(seed)
        b15 = ss.regime_bars(rng, 960, vol=rng.choice([0.3, 0.8]))
        T = [T0_ + i * S15 for i in range(len(b15))]
        tfs = ss.series_tfs(T, b15)
        a = run_lib(env, T, b15, tfs, 60_000, (False, False, True, False))
        same_u &= a == run_lib(env, T, b15, tfs, 60_000, (False, False, True, False), drop=1) == run_lib(env, T, b15, tfs, 60_000, (False, False, True, False), drop=3)
        n_u += len(a)
        chg += run_lib(env, T, b15, tfs, 60_000, (False, True, True, False), drop=1) != run_lib(env, T, b15, tfs, 60_000, (False, True, True, False))
    check("L 選んでいない時間足 (1分単独での 30秒・5分) のデータを変えても合図は同じ (3 系列)。選んだ 30秒のデータを変えると変わる",
          same_u and n_u >= 3 and chg >= 1, f"{n_u} {chg}")
    # hand-made sequences on a 1-minute chart (帯→フラット SELL starts; 15秒 / 30秒 / 1分 / 5分)
    H = 3600_000

    def hm(h_, mi, se=0):
        return T0_ - T0_ % (24 * H) + h_ * H + mi * M1 + se * 1000

    def seqcase(starts, use, n=80, cms=60_000):
        T, b15, tfs = ss.hand_case(hm(1, 0), n, {}, {}, starts)
        return run_lib(env, T, b15, tfs, cms, use)
    one = seqcase({(2, hm(1, 3)): (2, 0)}, (False, False, True, False))
    five = seqcase({(3, hm(1, 5)): (2, 0)}, (False, False, False, True))
    order = seqcase({(2, hm(1, 3)): (2, 0), (3, hm(1, 5)): (2, 0)}, (False, False, True, True))
    rev = seqcase({(3, hm(1, 5)): (2, 0), (2, hm(1, 7)): (2, 0)}, (False, False, True, True))
    same = seqcase({(2, hm(1, 5)): (2, 0), (3, hm(1, 5)): (2, 0)}, (False, False, True, True))
    edge = seqcase({(0, hm(1, 2, 0)): (2, 0), (2, hm(1, 7)): (2, 0)}, (True, False, True, False))
    over = seqcase({(0, hm(1, 1, 45)): (2, 0), (2, hm(1, 7)): (2, 0)}, (True, False, True, False))
    sec = seqcase({(0, hm(1, 2, 15)): (2, 0)}, (True, False, False, False), cms=15_000)
    check("L 単独: 1分単独は 1分足の開始判定 01:03 がその 1分足 (01:03) で成立 (5分境界でない)。5分単独は 5分足の開始判定 01:05 が最初の 1分足 01:05 で成立 "
          "(5分足の確定 01:10 を待たない)。15秒単独を 15秒チャートで → 01:02:15 の 15秒足で成立",
          one == {(hm(1, 3), 0, 0): hm(1, 3)} and five == {(hm(1, 5), 0, 0): hm(1, 5)} and sec == {(hm(1, 2, 15), 0, 0): hm(1, 2, 15)}, f"{one} {five} {sec}")
    check("L 複数足 (1分→5分): 正しい順 (1分 01:03 → 5分 01:05) は 01:05 で成立 / 逆順 (5分 01:05 → 1分 01:07) は成立しない / 同時刻 (01:05 の 1分と 5分) は短い足から "
          "処理して成立 / 待ち時間ちょうど (15秒 01:02:00 → 1分 01:07:00 = 5 分) は成立、超過 (01:01:45 → 01:07:00) は成立しない",
          order == {(hm(1, 5), 0, 0): hm(1, 5)} and rev == {} and same == {(hm(1, 5), 0, 0): hm(1, 5)} and edge == {(hm(1, 7), 0, 0): hm(1, 7)} and over == {},
          f"{order} {rev} {same} {edge} {over}")
    # a mid-bar STB flip whose 15-second close does not satisfy the flat band (the price went through and came back) -> no signal
    SP = (0, 0, 0, 100.0, 1, 1, 90.0, 110.0, 120.0, 95.0, 118.0, 96.0)
    T, b15, tfs = ss.hand_case(hm(1, 0), 40, {(2, hm(1, 1)): SP}, {hm(1, 1, 15): (100.2, 94.0, 99.0)})
    yes = run_lib(env, T, b15, tfs, 60_000, (False, False, True, False))
    T, b15, tfs = ss.hand_case(hm(1, 0), 40, {(2, hm(1, 1)): SP}, {hm(1, 1, 15): (100.2, 88.0, 89.0)})
    no = run_lib(env, T, b15, tfs, 60_000, (False, False, True, False))
    T, b15, tfs = ss.hand_case(hm(1, 0), 80, {(3, hm(1, 5)): SP}, {hm(1, 7, 15): (100.2, 94.0, 99.0)})
    m1c = run_lib(env, T, b15, tfs, 60_000, (False, False, False, True))
    m5c = run_lib(env, T, b15, tfs, 300_000, (False, False, False, True))
    T, b15, tfs = ss.hand_case(hm(1, 0), 80, {(3, hm(1, 5)): SP}, {hm(1, 10, 15): (100.2, 94.0, 99.0)})
    m1n = run_lib(env, T, b15, tfs, 60_000, (False, False, False, True))
    T, b15, tfs = ss.hand_case(hm(1, 0), 40, {(1, hm(1, 1, 30)): SP}, {hm(1, 1, 0): (100.2, 94.0, 99.0)})
    w30 = run_lib(env, T, b15, tfs, 60_000, (False, True, False, False))
    T, b15, tfs = ss.hand_case(hm(1, 0), 40, {(1, hm(1, 1, 30)): SP}, {hm(1, 1, 30): (100.2, 94.0, 99.0)})
    w30b = run_lib(env, T, b15, tfs, 60_000, (False, True, False, False))
    check("L 1分チャートの中の 30秒足: 30秒足 01:01:30 の途中 STB には、その足の中の 15秒足 (01:01:30 / 01:01:45) だけを使う (同じ 1分足の前の 30秒足の 15秒足 "
          "01:01:00 の転換では成立しない。01:01:30 の 15秒足の転換なら 01:01:45 で成立)",
          w30 == {} and w30b == {(hm(1, 1), 0, 0): hm(1, 1, 45)}, f"{w30} {w30b}")
    check("L 5分足の途中 STB を 1分チャートで: 01:05 の 5分足の中の 15秒足 01:07:15 (確定 01:07:30) で転換 → 01:07 の 1分足で成立 (5分チャートでは 01:05 の 5分足で "
          "同じ成立時刻)。次の 5分足 (01:10) の中の 15秒足は 01:05 の 5分足の途中 STB に使わない",
          m1c == {(hm(1, 7), 0, 0): hm(1, 7, 30)} and m5c == {(hm(1, 5), 0, 0): hm(1, 7, 30)} and m1n == {}, f"{m1c} {m5c} {m1n}")
    # tcPeekC: a mid STB on the 15-second bar closing at the chart bar's close (01:02:00) is seen on that chart bar (01:01) without changing the state;
    # tcStepC reports it on the next chart bar as before. A start-of-bar signal at 01:02:00 is not seen by the peek.
    def peek_run(T, b15, tfs, cms, useA):
        env2 = env
        st_ = env2["tcNew"]()
        cfg = tc_cfg(env2, useA)
        rk = {r: dict(zip(tfs[r][0], tfs[r][1])) for r in range(4)}
        outS, outP = {}, {}
        for cs in sorted({t - t % cms for t in T}):
            ce = cs + cms
            idx = [i for i, t in enumerate(T) if cs <= t < ce]
            rows = [dict(h=b15[i]["h"], l=b15[i]["l"], c=b15[i]["c"], TC=T[i] + S15) for i in idx]
            q15 = ltf(env2, [rk[0][T[i]] for i in idx], rows)
            qs = [ltf(env2, [rk[r][k] for k in sorted(rk[r]) if cs <= k < ce]) for r in (1, 2, 3)]
            env2.update(time=cs, time_close=ce)
            sig = env2["tcStepC"](st_, cfg, q15, qs[0], qs[1], qs[2], cms, None, None, None, None, None, None, None, None)
            pk = env2["tcPeekC"](st_, cfg)
            for q, v in enumerate(sig):
                if v is not None:
                    outS[(cs, q // 2, q % 2)] = v
            for q, v in enumerate(pk):
                if v is not None:
                    outP[(cs, q // 2, q % 2)] = v
        return outS, outP
    T, b15, tfs = ss.hand_case(hm(1, 0), 40, {(2, hm(1, 1)): SP}, {hm(1, 1, 45): (100.2, 94.0, 99.0)})
    pS, pP = peek_run(T, b15, tfs, 60_000, (False, False, True, False))
    T, b15, tfs = ss.hand_case(hm(1, 0), 40, {}, {}, {(2, hm(1, 2)): (2, 0)})
    sS, sP = peek_run(T, b15, tfs, 60_000, (False, False, True, False))
    hit = miss = same = 0
    for seed in (515, 522, 526):
        rng = ss.random.Random(seed)
        b15 = ss.regime_bars(rng, 960, vol=rng.choice([0.3, 0.8]))
        T = [T0_ + i * S15 for i in range(len(b15))]
        tfs = ss.series_tfs(T, b15)
        for useA in ((True, False, True, False), (True, True, True, True), (False, True, True, False)):
            oS, oP = peek_run(T, b15, tfs, 60_000, useA)
            same += oS == run_lib(env, T, b15, tfs, 60_000, useA)
            for (cs, p, d), v in oP.items():
                if oS.get((cs + 60_000, p, d)) == v:
                    hit += 1
                else:
                    miss += 1
    check("L tcPeekC (/3): 1分足 01:01 の確定時刻 01:02:00 ちょうどに確定した 15秒足の途中 STB で揃う合図を 01:01 の足で返す (tcStepC は従来どおり 01:02 の足で報告)。"
          "成立時刻 01:02:00 の開始判定は返さない (始値が後)。状態を変えない (呼んでも tcStepC の結果は同じ)、返した合図は次のチャート足の tcStepC の結果と一致 (乱数)",
          pP == {(hm(1, 1), 0, 0): hm(1, 2)} and pS == {(hm(1, 2), 0, 0): hm(1, 2)} and sP == {} and sS == {(hm(1, 2), 0, 0): hm(1, 2)}
          and same == 9 and miss == 0, f"{pP} {pS} {sP} {sS} same={same} hit={hit} miss={miss}")
    check("L 採用条件を満たさない転換: 1分足の途中で 15秒足の安値が直前20本の安値 (95) を割り STB が赤に変わっても、その 15秒足の確定時の終値 (89) が 3 本すべての下 "
          "(赤帯 = フラットでない) なら成立しない。終値 99 (フラット) なら 15秒足の確定時刻 01:01:30 で成立 (途中の値・未確定の足は使わない)",
          yes == {(hm(1, 1), 0, 0): hm(1, 1, 30)} and no == {}, f"{yes} {no}")



# ---- ZCTS-3 切替時点 (tcEvtX / tcStepX) ----------------------------------------------------------------------------------------
def xpacks(T, b15):
    """per rank: {P close time: the tcEvtX pack of bar P} (the next bar's start check with P's close in place of the next open), from the
    standalone mirror (tests/sss_sim.py sat_series / f_evt / edge_mask)"""
    import sss_sim as ss
    out = {}
    for rank, step in ((0, S15), (1, 30_000), (2, M1), (3, 5 * M1)):
        g = {}
        for t, b in zip(T, b15):
            k = t - t % step
            if k not in g:
                g[k] = dict(o=b["o"], h=b["h"], l=b["l"], c=b["c"], v=b["v"])
            else:
                x = g[k]
                x["h"], x["l"], x["c"], x["v"] = max(x["h"], b["h"]), min(x["l"], b["l"]), b["c"], x["v"] + b["v"]
        ks = sorted(g)
        bars = [g[k] for k in ks]
        ser = ss.sat_series(bars)
        d = {}
        for j, k in enumerate(ks):
            pr, P = ser[j]["prep"], ser[j]
            o = bars[j]["c"]
            ms, mb, stS, sdS, _ = ss.f_evt(o, pr)
            ma, mz = ss.edge_mask(P["l1"] if pr["okP"] else None, P["l2"], P["stb"], P["d1"], P["d2"], P["sd"], pr["d1s"], pr["d2s"], sdS)
            t = k + step
            d[t] = (t, ms, mb, o, pr["st"] if pr["okP"] else None, pr["sd"], pr["l1s"], pr["l2s"], pr["hh20"], pr["ll20"], pr["hh9"], pr["ll9"], t, stS, ma, mz)
        out[rank] = d
    return out


def run_libX(env, T, b15, tfs, xp, cms, useA=None, useB=None, cut=None):
    """tcStepX on chart bars of cms ms. xp = xpacks (or hand-made {rank: {P close: pack}}). cut: stop after this chart bar start"""
    st = env["tcNew"]()
    xs = env["tcXNew"]()
    cfg = tc_cfg(env, useA, useB)
    rk = {r: dict(zip(tfs[r][0], tfs[r][1])) for r in range(4)}
    out = {}
    for cs in sorted({t - t % cms for t in T}):
        if cut is not None and cs > cut:
            break
        ce = cs + cms
        idx = [i for i, t in enumerate(T) if cs <= t < ce]
        rows = [dict(h=b15[i]["h"], l=b15[i]["l"], c=b15[i]["c"], TC=T[i] + S15) for i in idx]
        q15 = ltf(env, [rk[0][T[i]] for i in idx], rows)
        qs = [ltf(env, [rk[r][k] for k in sorted(rk[r]) if cs <= k < ce]) for r in (1, 2, 3)]
        ws = [ltf(env, [xp[r][k] for k in sorted(xp.get(r, {})) if cs < k <= ce]) for r in range(4)]
        env.update(time=cs, time_close=ce)
        sig = env["tcStepX"](st, xs, cfg, q15, qs[0], qs[1], qs[2], ws[0], ws[1], ws[2], ws[3], cms, None, None, None, None, None, None, None, None)
        for q, v in enumerate(sig):
            if v is not None:
                out[(cs, q // 2, q % 2)] = v
    return out


def model_sigX(T, b15, tfs, xp, useA):
    """pattern 帯→フラット in 切替時点: the standalone model mid_model fed with start packs whose masks = the 切替時点 masks (lines, judged with
    P's close) + the start-of-bar STB bit (mask 4, judged with N's open as before); the mid-bar STB keeps N's open. Returns {(p, d, t)}"""
    import sss_sim as ss
    tf2 = {}
    for r in range(4):
        ks, packs = tfs[r]
        np_ = []
        for k, pk in zip(ks, packs):
            x = xp[r].get(k)
            xm, xb = (x[1] or 0, x[2] or 0) if x else (0, 0)
            ms = xm + (4 if (pk[1] or 0) % 8 >= 4 else 0)
            mb = xb + (4 if (pk[2] or 0) % 8 >= 4 else 0)
            np_.append((pk[0], ms, mb) + tuple(pk[3:]))
        tf2[r] = (ks, np_)
    out = set()
    for (_x, dr, times) in ss.mid_model(T, b15, tf2, use=useA)[0]:
        out.add((0, 0 if dr == "SELL" else 1, max(times)))
    return out


def libo_cases():
    """ZCTS-3c: tcPeekOpen (the open-time start check on a copy of the state)"""
    import sss_sim as ss
    from datetime import datetime, timezone
    env = lib_env()
    env["TcX"].copy = lambda self: __import__("copy").copy(self)
    T0_ = int(datetime(2026, 1, 5, 1, 0, tzinfo=timezone.utc).timestamp() * 1000)

    def run(T, b15, tfs, cms, useA, sw=False, xp=None):
        st = env["tcNew"]()
        xs = env["tcXNew"]()
        cfg = tc_cfg(env, useA)
        rk = {r: dict(zip(tfs[r][0], tfs[r][1])) for r in range(4)}
        lens = (S15, 30_000, M1, 5 * M1)
        out, pk = {}, {}
        for cs in sorted({t - t % cms for t in T}):
            ce = cs + cms
            env.update(time=cs, time_close=ce)
            # the open-time packs: timeframes >= the chart bar that start at cs (H / L / C / TC of the 15-second row = na)
            qo = []
            for r in range(4):
                ps = [rk[r][cs]] if lens[r] >= cms and cs in rk[r] else []
                qo.append(ltf(env, ps, [dict(h=None, l=None, c=None, TC=None)] * len(ps)) if r == 0 else ltf(env, ps))
            po = env["tcPeekOpen"](st, xs, cfg, sw, qo[0], qo[1], qo[2], qo[3], cms, None, None, None, None, None, None, None, None)
            for q, v in enumerate(po):
                if v is not None and v == cs:
                    pk[(cs, q // 2, q % 2)] = v
            idx = [i for i, t in enumerate(T) if cs <= t < ce]
            rows = [dict(h=b15[i]["h"], l=b15[i]["l"], c=b15[i]["c"], TC=T[i] + S15) for i in idx]
            q15 = ltf(env, [rk[0][T[i]] for i in idx], rows)
            qs = [ltf(env, [rk[r][k] for k in sorted(rk[r]) if cs <= k < ce]) for r in (1, 2, 3)]
            if sw:
                ws = [ltf(env, [xp[r][k] for k in sorted(xp.get(r, {})) if cs < k <= ce]) for r in range(4)]
                sig = env["tcStepX"](st, xs, cfg, q15, qs[0], qs[1], qs[2], ws[0], ws[1], ws[2], ws[3], cms, None, None, None, None, None, None, None, None)
            else:
                sig = env["tcStepC"](st, cfg, q15, qs[0], qs[1], qs[2], cms, None, None, None, None, None, None, None, None)
            for q, v in enumerate(sig):
                if v is not None:
                    out[(cs, q // 2, q % 2)] = v
        return out, pk
    same = sub = npk = 0
    for seed in (515, 522, 526):
        rng = ss.random.Random(seed)
        b15 = ss.regime_bars(rng, 960, vol=rng.choice([0.3, 0.8]))
        T = [T0_ + i * S15 for i in range(len(b15))]
        tfs = ss.series_tfs(T, b15)
        for useA in ((False, False, True, False), (False, False, False, True), (False, False, True, True)):
            out, pk = run(T, b15, tfs, 60_000, useA)
            same += out == run_lib(env, T, b15, tfs, 60_000, useA)
            sub += all(out.get(k) == v for k, v in pk.items())
            npk += len(pk)
    H = 3600_000

    def hm(h_, mi, se=0):
        return T0_ - T0_ % (24 * H) + h_ * H + mi * M1 + se * 1000
    T, b15, tfs = ss.hand_case(hm(1, 0), 80, {}, {}, {(2, hm(1, 3)): (2, 0)})
    o1, p1 = run(T, b15, tfs, 60_000, (False, False, True, False))
    T, b15, tfs = ss.hand_case(hm(1, 0), 80, {}, {}, {(2, hm(1, 3)): (4, 0)})
    o2, p2 = run(T, b15, tfs, 60_000, (False, False, True, False), sw=True, xp={0: {}, 1: {}, 2: {}, 3: {}})
    check("L tcPeekOpen (/3、ZCTS-3c): 1分足 01:03 の始値で成立する開始判定 → その 1分足の始値の時点 (状態の写しの上) で 01:03 を返す (tcStepC はその足の確定で同じ "
          "01:03)。切替時点では始値でしか判定できない STB の開始時の転換 (mask 4) を始値の時点で返す。呼んでも状態は変わらない (乱数 3 系列 × 3 設定で tcStepC の結果が同じ)、"
          "返した合図はすべてその足の確定の結果に含まれる",
          p1 == {(hm(1, 3), 0, 0): hm(1, 3)} and o1 == {(hm(1, 3), 0, 0): hm(1, 3)} and p2 == {(hm(1, 3), 0, 0): hm(1, 3)} and o2 == p2
          and same == 9 and sub == 9 and npk >= 1, f"{p1} {o1} {p2} {o2} same={same} sub={sub} npk={npk}")


def libx_cases():
    import sss_sim as ss
    from datetime import datetime, timezone
    env = lib_env()
    T0_ = int(datetime(2026, 1, 5, 1, 0, tzinfo=timezone.utc).timestamp() * 1000)
    H = 3600_000

    def hm(h_, mi, se=0):
        return T0_ - T0_ % (24 * H) + h_ * H + mi * M1 + se * 1000
    agree = n = nsig = 0
    diffs = []
    perturb_ok = 0
    for seed in (515, 522, 526):
        rng = ss.random.Random(seed)
        b15 = ss.regime_bars(rng, 960, vol=rng.choice([0.3, 0.8]))
        T = [T0_ + i * S15 for i in range(len(b15))]
        tfs = ss.series_tfs(T, b15)
        xp = xpacks(T, b15)
        for useA in ((False, False, True, False), (False, False, False, True), (True, False, True, False), (True, True, True, True)):
            exp = model_sigX(T, b15, tfs, xp, useA)
            for cms in (15_000, 60_000, 300_000):
                got = {(p, d, v) for (cs, p, d), v in run_libX(env, T, b15, tfs, xp, cms, useA).items()}
                last = max(T) + S15
                exp_c = {x for x in exp if x[2] < last - cms}
                got_c = {x for x in got if x[2] < last - cms}
                n += 1
                nsig += len(exp_c)
                agree += got_c == exp_c
                if got_c != exp_c and len(diffs) < 3:
                    diffs.append((seed, useA, cms, sorted(got_c ^ exp_c)[:3]))
    check("L 切替時点 (tcStepX): 揃った合図の成立時刻・パターン・方向 == 独立モデル (mid_model に「線の転換は前の足の終値で判定・STB の始値ギャップは始値で判定」"
          "の開始 mask を与えたもの。3 系列 × 4 設定 × 15秒 / 1分 / 5分チャート)",
          agree == n and nsig > 30, f"{agree}/{n} sig={nsig} {diffs}")
    # no use of bar N: changing everything from a time X on does not change any signal reported on chart bars that close at or before X
    n_base = n_chk = 0
    for seed in (515, 522, 526):
        rng = ss.random.Random(seed)
        b15 = ss.regime_bars(rng, 960, vol=rng.choice([0.3, 0.8]))
        T = [T0_ + i * S15 for i in range(len(b15))]
        for useA, useB in (((False, False, True, False), None), ((True, True, True, True), None), (None, (False, True, True, False))):
            base = run_libX(env, T, b15, ss.series_tfs(T, b15), xpacks(T, b15), 60_000, useA, useB)
            n_base += len(base)
            for cut_i in (400, 520, 700, 880):
                b2 = [dict(b) for b in b15]
                for b in b2[cut_i:]:
                    b.update(o=b["o"] + 7.3, h=b["h"] + 9.1, l=b["l"] - 4.2, c=b["c"] - 3.3)
                alt = run_libX(env, T, b2, ss.series_tfs(T, b2), xpacks(T, b2), 60_000, useA, useB)
                X = T[cut_i]
                n_chk += 1
                perturb_ok += {k: v for k, v in base.items() if k[0] + 60_000 <= X} == {k: v for k, v in alt.items() if k[0] + 60_000 <= X}
    check("L 切替時点は足 N の値を使わない: ある時刻 X 以後の 15秒足 (足 N 以後の始値・高安・終値) を全部変えても、X までに確定したチャート足の合図は同じ "
          "(3 系列 × 3 設定 (帯→フラット 1分単独 / 全時間足、フラット→帯 30秒→1分) × 4 か所)", perturb_ok == n_chk == 36 and n_base >= 5, f"{perturb_ok}/{n_chk} {n_base}")
    # hand cases: a LINE flip judged at P's close (1-minute bar 01:02 closes 01:03:00)
    def XP(t, ms=0, mb=0, stS=0, ma=0, mz=0, stP=1):
        return (t, ms, mb, 100.0, stP, 1, 90.0, 110.0, None, None, None, None, t, stS, ma, mz)
    T, b15, tfs = ss.hand_case(hm(1, 0), 80, {}, {})
    one = run_libX(env, T, b15, tfs, {0: {}, 1: {}, 2: {hm(1, 3): XP(hm(1, 3), ms=2)}, 3: {}}, 60_000, (False, False, True, False))
    old_one = run_lib(env, *ss.hand_case(hm(1, 0), 80, {}, {}, {(2, hm(1, 3)): (2, 0)}), 60_000, (False, False, True, False))
    five = run_libX(env, T, b15, tfs, {0: {}, 1: {}, 2: {}, 3: {hm(1, 5): XP(hm(1, 5), ms=1)}}, 60_000, (False, False, False, True))
    seq = run_libX(env, T, b15, tfs, {0: {}, 1: {}, 2: {hm(1, 3): XP(hm(1, 3), ms=2)}, 3: {hm(1, 5): XP(hm(1, 5), ms=1)}}, 60_000, (False, False, True, True))
    rev = run_libX(env, T, b15, tfs, {0: {}, 1: {}, 2: {hm(1, 7): XP(hm(1, 7), ms=2)}, 3: {hm(1, 5): XP(hm(1, 5), ms=1)}}, 60_000, (False, False, True, True))
    gap = run_libX(env, *ss.hand_case(hm(1, 0), 80, {}, {}, {(2, hm(1, 3)): (4, 0)}), {0: {}, 1: {}, 2: {}, 3: {}}, 60_000, (False, False, True, False))
    check("L 切替時点の固定ケース (1分チャート): 1分単独 = 1分足 01:02 の確定 (01:03:00) で LINE2 の転換 → 01:02 のチャート足で成立 01:03:00 (既存の始値判定は 01:03 の足)。"
          "5分単独 = 5分足 01:00 の確定 (01:05:00) → 01:04 の 1分足で成立。1分→5分 = 01:03 → 01:05 で 01:04 の足で成立 / 逆順 (5分 01:05 → 1分 01:07) は不成立。"
          "STB の始値ギャップ (mask 4) は始値で判定するので 01:03 の足で成立 (遅れる)",
          one == {(hm(1, 2), 0, 0): hm(1, 3)} and old_one == {(hm(1, 3), 0, 0): hm(1, 3)} and five == {(hm(1, 4), 0, 0): hm(1, 5)}
          and seq == {(hm(1, 4), 0, 0): hm(1, 5)} and rev == {} and gap == {(hm(1, 3), 0, 0): hm(1, 3)}, f"{one} {old_one} {five} {seq} {rev} {gap}")

# ----------------------------------------------------------------------------------------------------------------
# ZCTS-3: frame for checking the circled image (the image is not here yet). Give 15-second bars (CSV: time ms UTC or ISO, open, high, low, close,
# volume) around the marked time, the time (UTC) and the TC timeframe (15 / 30 / 60 / 300 s):
#   PYTHONDONTWRITEBYTECODE=1 python3 tests/zcts_sim.py --image bars15.csv "2026-12-01 10:23" 60
# It prints, for the target bars around the mark, f_satBand's LINE1 / LINE2 / STB (value / direction: +1 = Bull = green #068C8C, -1 = Bear = red)
# and the band, which line changed direction at which bar (the bar giving the information vs the bar whose line is drawn changed), the TC start
# masks of both patterns (帯→フラット: band P -> flat at the start + a line flip below / above the open; フラット→帯: the edge line flip) and the
# mid-bar STB of 帯→フラット, and for a signal at t: the chart bar that processes it, the order time and the fill time on 15s / 1m / 5m charts.
# IMAGE_CASES = [(csv path, "YYYY-mm-dd HH:MM[:SS]" UTC, timeframe seconds, expected side "BUY" / "SELL")] are checked when given.
IMAGE_CASES = []


def image_case(path, mark, tf_s, quiet=False):
    import csv
    import sss_sim as ss
    from datetime import datetime, timezone

    def ms(x):
        x = x.strip()
        if x.isdigit():
            return int(x)
        return int(datetime.fromisoformat(x.replace("Z", "")).replace(tzinfo=timezone.utc).timestamp() * 1000)
    rows = [r for r in csv.reader(open(path, encoding="utf-8")) if r and not r[0].lower().startswith("time")]
    T = [ms(r[0]) for r in rows]
    b15 = [dict(o=float(r[1]), h=float(r[2]), l=float(r[3]), c=float(r[4]), v=float(r[5]) if len(r) > 5 else 1.0) for r in rows]
    tfs = ss.series_tfs(T, b15)
    rank = {15: 0, 30: 1, 60: 2, 300: 3}[int(tf_s)]
    ks, packs = tfs[rank]
    step = int(tf_s) * 1000
    agg = {}
    for t, b in zip(T, b15):
        k = t - t % step
        g = agg.setdefault(k, dict(o=b["o"], h=b["h"], l=b["l"], c=b["c"], v=0.0))
        g["h"], g["l"], g["c"], g["v"] = max(g["h"], b["h"]), min(g["l"], b["l"]), b["c"], g["v"] + b["v"]
    bars = [agg[k] for k in ks]
    ser = ss.sat_series(bars)
    tm = ms(mark)
    j0 = max(1, min(range(len(ks)), key=lambda j: abs(ks[j] - tm)) - 3)
    hms = lambda t: datetime.fromtimestamp(t / 1000, tz=timezone.utc).strftime("%m-%d %H:%M:%S")      # noqa: E731
    out = []
    for j in range(j0, min(len(ks), j0 + 7)):
        P, N = ser[j - 1], ser[j]
        pk = packs[j]
        flips = [nm for nm, a, b in (("LINE1", P["d1"], N["d1"]), ("LINE2", P["d2"], N["d2"]), ("STB", P["sd"], N["sd"])) if a != b]
        out.append(f"{hms(ks[j])} 足 o {bars[j]['o']:.2f} c {bars[j]['c']:.2f} | LINE1 {N['l1'] or 0:.2f} ({N['d1']:+d}) LINE2 {N['l2'] or 0:.2f} ({N['d2']:+d}) "
                   f"STB {N['stb'] or 0:.2f} ({N['sd']:+d}) 帯 {N['st']:+d} | 方向が変わった線: {', '.join(flips) or 'なし'} "
                   f"(LINE1 / LINE2 は 1 本前の足 {hms(ks[j - 1])} の確定値で決まり、この足から描かれる。STB はこの足の高値・安値) | "
                   f"開始判定 SELL mask {pk[1]} BUY mask {pk[2]} (1 LINE1 / 2 LINE2 / 4 STB) フラット→帯 端の線 SELL {pk[14]} BUY {pk[15]}")
    sigA = ss.mid_model(T, b15, tfs, use=tuple(i == rank for i in range(4)))[0]
    sigB = ss.model_b(tfs, tuple(i == rank for i in range(4)))[0]
    found = []
    for p, sig in ((0, sigA), (1, sigB)):
        for (_x, dr, times) in sig:
            t = max(times)
            if abs(t - tm) <= 3 * step:
                found.append((p, dr, t))
    for p, dr, t in sorted(found, key=lambda x: x[2]):
        line = f"TC {('帯→フラット', 'フラット→帯＋端の線転換')[p]} {dr} 成立 {hms(t)}"
        for cms in (15_000, 60_000, 300_000):
            proc = t - t % cms + cms           # the chart bar containing t is processed at its close; the order fills at the next bar's open
            line += f" | {cms // 1000}秒チャート: 処理・発注 {hms(proc)} → 約定 {hms(proc)} (次の足の始値)"
        out.append(line)
    if not quiet:
        print("\n".join(out))
    return found, out

# ----------------------------------------------------------------------------------------------------------------
MUTATIONS = [
    ("接触足の合図を使う (待機の開始を (2) の前にする代わりに、開始時に同じ足の合図を立てる)", "                    u.nWait += 1\n",
     "                    u.nWait += 1\n                    for t = 0 to 3\n                        if array.get(ztTs, t) and array.get(tmNow, t * 2 + (u.d == 1 ? 0 : 1))\n"
     "                            array.set(u.wf, t, true)\n"),
    ("期限を N + 1 本目にする", "else if d5 and b5i - u.wBar >= ztN", "else if d5 and b5i - u.wBar > ztN"),
    ("期限切れで成立済みを消さない", "        array.set(u.wf, t, false)\n", "        array.set(u.wf, t, array.get(u.wf, t))\n"),
    ("待機中の接触で待機を作り直す (延長)", "                if u.w or array.get(w0, i)\n                    f_ztSkip(u, 0)\n", "                if false\n                    f_ztSkip(u, 0)\n"),
    ("タイミング AND を OR にする", "    ztAndT ? sel and all : any", "    any"),
    ("逆方向の合図も受け付ける", "int sd = u.d == 1 ? 0 : 1", "int sd = 0"),
    ("両方向同時でも発注する", "int r = nSat > 1 or eoNow ? 2 :", "int r = nSat > 9 or eoNow ? 2 :"),
    ("保有中でも発注する", "strategy.position_size != 0 ? 1 :", "false ? 1 :"),
    ("AND の共通帯を選択外の根拠で狭める代わりに、共通帯の上端を最初の根拠の上端にする", "int  qT = lv == 0 ? z.tt : math.min(array.get(iT, lv - 1), z.tt)",
     "int  qT = lv == 0 ? z.tt : array.get(iT, lv - 1)"),
    ("AND の共通区間の空チェックを外す", "bool ok = qL <= qT and f_zsOk(z, g, u.d) and f_zsFvgSide(z, g, u.d, c)", "bool ok = f_zsOk(z, g, u.d) and f_zsFvgSide(z, g, u.d, c)"),
    ("接触中でも武装する", "if not cBad and not u.on\n                if f_ztBest(u, ztFine ? cC : cT)", "if not cBad\n                if f_ztBest(u, ztFine ? cC : cT)"),
    ("Zone の失効で待機を解除しない", "            if u.w and f_ztGone(u)", "            if false and f_ztGone(u)"),
    ("LONG で上端が最も低い候補を選ぶ", "r := ct > u.cT or (ct == u.cT and cl > u.cL) or (same and lowId)", "r := ct < u.cT or (ct == u.cT and cl > u.cL) or (same and lowId)"),
    ("FVG の接近条件 (終値が FVG の外) を外す", "    not array.get(ZS_FVG, g) or (d == 1 ? c > z.tt : c < z.tb)", "    true"),
    ("離脱時間を外す", "if dist >= zcDepT or t1 - u.outT >= zcDepMs", "if dist >= zcDepT"),
    ("SL / TP の値幅を 2 倍にする", "strategy.exit(\"X\" + u.id, from_entry = u.id, profit = zsXT, loss = zsXT, comment_profit = \"TP\", comment_loss = \"SL\")\n                    u.nOrd += 1",
     "strategy.exit(\"X\" + u.id, from_entry = u.id, profit = zsXT * 2, loss = zsXT, comment_profit = \"TP\", comment_loss = \"SL\")\n                    u.nOrd += 1"),
    ("上位足フィルターを見ない", "not f_zsFbOk(u.d) ? 3 : -1", "false ? 3 : -1"),
    ("AND 探索の打ち切りを強くしすぎる (最良と同じ上端の枝も切る)", "(not fnd or qT >= u.cT)", "(not fnd or qT > u.cT)"),
    ("OR の打ち切りで索引の幅の最大を使わない", "if fnd and (u.d == 1 ? z.tb + ix.maxW < u.cT : z.tb > u.cL)", "if fnd and (u.d == 1 ? z.tb < u.cT : z.tb > u.cL)"),
    ("接触の帯を触れた候補の範囲でなく最初の候補だけにする", "            hb2 := t == 0 ? cl : math.min(hb2, cl)\n", "            hb2 := t == 0 ? cl : hb2\n"),
    ("ZCTS-1b: 足の開始時点の待機を見ない (同じ足の待機終了の後に新しい待機を始める)", "                if u.w or array.get(w0, i)\n", "                if u.w\n"),
    ("ZCTS-1b: 武装でデータ異常の根拠を除かない", "            if no > 0 and not array.get(ztBadG, g)", "            if no > 0"),
    ("ZCTS-1b: AND の武装でデータ異常を見ない", "    else if k > 1 and not f_ztAnyBad(zsG)", "    else if k > 1"),
    ("ZCTS-1b: 発注時のデータ異常を見ない", "badO ? 5 : f_ztAnyBad(u.wg) ? 6 :", "badO ? 5 :"),
    ("ZCTS-1b: ZD の外部 OFF (状態 8) を異常にしない", "array.set(ztBadG, 9 + k, z1 == 8 or z1 == 9)", "array.set(ztBadG, 9 + k, z1 == 9)"),
    ("ZCTS-1c C1: 異常な候補への到達でも接触中にする", "            else if u.arm and (u.d == 1 ? cL <= u.aT : cH >= u.aL) and not f_ztAnyBad(u.ag)",
     "            else if u.arm and (u.d == 1 ? cL <= u.aT : cH >= u.aL)"),
    ("ZCTS-1c C2: OR の接触候補から異常な根拠を除かない", "            if m > 0 and not array.get(ztBadG, g)\n                int j = f_zsLower(ix, l - ix.maxW)",
     "            if m > 0\n                int j = f_zsLower(ix, l - ix.maxW)"),
    ("ZCTS-1c C3: 接触の帯の置き直しで異常な候補も使う", "    [cl, ct, bd ? 3 : ma ? 2 : ok and cl <= ct ? 1 : 0]", "    [cl, ct, ma ? 2 : ok and cl <= ct ? 1 : 0]"),
    ("ZCTS-1c C4: 異常な根拠だけに由来する接触中を解除しない", "        else if allB\n", "        else if false\n"),
    ("ZCTS-2: 新しい ZA の根拠 ID を 0..2 にする", "array<int>  ZS_ZAG = array.from(0, 1, 2, 26, 27, 28)", "array<int>  ZS_ZAG = array.from(0, 1, 2, 0, 1, 2)"),
    ("ZCTS-2: 箱数を時間足で共有する (8H に 4H の箱数)", "k == 3 ? zaKeep4 : k == 4 ? zaKeep5 : zaKeep6", "k == 3 ? zaKeep4 : k == 4 ? zaKeep2 : zaKeep6"),
    ("ZCTS-2: 追加の時間足を登録しない", "        for k = 0 to 5\n            int   aid = array.get(fI, k)", "        for k = 0 to 2\n            int   aid = array.get(fI, k)"),
    ("ZCTS-2: 索引を範囲判定に戻す (g >= 22 → g - 7)", "    array.get(zsIx, array.get(ZS_IXG, g))", "    array.get(zsIx, g >= 22 ? g - 7 : g)"),
    ("ZCTS-3: TC を 5分足の処理の足 (d5) でだけ受け付ける (5分足の確定まで待つ)", "bool hit = t == 1 ? not na(array.get(tcNow, sd)) or tcE : d5 and",
     "bool hit = t == 1 ? d5 and not na(array.get(tcNow, sd)) or tcE : d5 and"),
    ("ZCTS-3: 期限ちょうどに確定した途中 STB を受け付けない", "bool tcE = t == 1 and lastB and", "bool tcE = false and lastB and"),
    ("ZCTS-3: 期限ちょうどの確認を期限でない足にも使う", "    bool lastB = d5 and b5i - u.wBar >= ztN\n", "    bool lastB = true\n"),
    ("ZCTS-3: 細かい接触をしない (接触は 5分足の処理の足だけ)", "    bool cNow = ztFine or d5\n", "    bool cNow = d5\n"),
    ("ZCTS-3: 待機の期限をチャート足の本数で数える", "                    u.wBar  := b5i\n", "                    u.wBar  := bar_index\n"),
    ("ZCTS-3: 5分の接触で、今の 5分足の開始時点の待機 (u.w5) を見ない", "array.set(w0, i, ztFine ? u.w : u.w5)", "array.set(w0, i, u.w)"),
    ("ZCTS-3: 不正なチャート足でも発注する", "    bool badO = badC or bad5\n", "    bool badO = bad5\n"),
    ("ZCTS-3: 細かい接触でも武装を 5分足の終値で", "if f_ztBest(u, ztFine ? cC : cT)", "if f_ztBest(u, cT)"),
    ("ZCTS-3: 期限切れを 5分足以外の足でも数える", "else if d5 and b5i - u.wBar >= ztN", "else if b5i - u.wBar >= ztN"),
]
MUTATIONS += [
    ("ZCTS-3c: 5分の接触足の確定時刻の TC を受け付けない", "if cTC and (ztFine or ztTcOnly)", "if cTC and ztFine"),
    ("ZCTS-3c: 早い発注を varip に記録しない (同じ足の後の更新・確定で出し直す)", "                ztEoT := time\n", "                ztEoT := ztEoT\n"),
    ("ZCTS-3c: 早い発注の待機を確定時に発注済みとして終えない", "            if u.w and not na(ztEoT) and ztEoT == time and ztEoD == u.d and ztEoW == u.nWait",
     "            if false and u.w and not na(ztEoT) and ztEoT == time and ztEoD == u.d and ztEoW == u.nWait"),
    ("ZCTS-3c: 早い経路で既存の見送り条件 (上位足フィルター) を見ない", "not (not fbUse or (not na(ztFbP) and (ztFbP == u.d or (ztFbP == 0 and fbFlatBoth)))) ? 3 : -1",
     "false ? 3 : -1"),
    ("ZCTS-3e: 履歴 tick モードでも確定時の処理の発注をその場で出す (途中の tick で注文)", "bool zDefer = barstate.ishistory and zTick", "bool zDefer = false"),
    ("ZCTS-3e: 発注予定を毎実行で消さない (次の足以降も出し直す)", "        ztPoT := time\n    ztPdId := \"\"", "        ztPoT := time"),
]
LIB_MUTATIONS = [
    ("ZCTS-3c ライブラリ: tcPeekOpen が状態の写しでなく元の状態で処理する", "    TcState x = f_tcCloneS(s)\n    array<int> r = na", "    TcState x = s\n    array<int> r = na"),
    ("ZCTS-3 ライブラリ: 切替時点でも確定時刻ちょうどのイベントを次のチャート足へ送る", "            f_tcSeqRun(s, c, p, d, true)\n", "            f_tcSeqRun(s, c, p, d, false)\n"),
    ("ZCTS-3 ライブラリ: 切替時点で STB の始値ギャップ (mask 4) を捨てる", "                        f_tcEmit(tsx, tcg, 0, s0, 1, i, 1, f_tcBit4(ms), f_tcBit4(mb), s0)",
     "                        f_tcEmit(tsx, tcg, 0, s0, 1, i, 1, 0, 0, s0)"),
    ("ZCTS-3 ライブラリ: 前のチャート足で始まった対象足の続きを処理しない (1分チャートで 5分足の途中 STB を 2 本目以降の 1分足で失う)",
     "            if span and n15 > 0 and not na(cur) and cur < time", "            if false and span and n15 > 0 and not na(cur) and cur < time"),
    ("ZCTS-3 ライブラリ: このチャート足で始まった対象足に、その開始より前の 15秒足も使う", "\n                            if tr >= s0 and tr < e0 and", "\n                            if tr < e0 and"),
    ("ZCTS-3 ライブラリ: 15秒足の行を対象足の終了以後まで使う", "                        if tr >= cur and tr < e1 and array.get(tsx.q15.TC, r) <= e1",
     "                        if tr >= cur and array.get(tsx.q15.TC, r) <= e1 + 300000"),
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
            fs = fixed_suite(m) + za2_cases(m) + zcts3_cases(m) + zcts3e_cases(m)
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
        if not caught:
            for seed in (1, 2):
                try:
                    bars5 = add_anom(add_sig(zs.zcs_bars(seed, 400), seed), seed)
                    for si, (zones, comb, tims, tim, ov) in enumerate(Z3_SETUPS):
                        b5 = [dict(b) for b in bars5]
                        b1 = add_tc1(to_1m(b5), seed * 10 + si)
                        r = Runner(zones, comb, tims, tim, ov, src=m).run(b1)
                        if not compare(r, oracle(b1, prm_of(r), zs.zcr_snaps(b5, r.need, prm_of(r)), zones, comb, tims, tim))[0]:
                            caught.append(f"W-C seed {seed}-{si}")
                            break
                except Exception as ex:        # noqa: BLE001
                    caught.append("W-C raised " + repr(ex)[:60])
                if caught:
                    break
        check(f"X 変異「{name}」を検出", bool(caught), ", ".join(caught))


def lib_mutations():
    global LIBF
    src = read(LIBF)
    import tempfile
    for name, a, b in LIB_MUTATIONS:
        if src.count(a) < 1:
            check(f"X 変異「{name}」: 対象の文字列がライブラリにある", False, a)
            continue
        with tempfile.NamedTemporaryFile("w", suffix=".pine", delete=False, encoding="utf-8") as f:
            f.write(src.replace(a, b, 1))
            tmp = f.name
        keep = LIBF
        LIBF = tmp
        n0 = len(RESULTS)
        try:
            lib_cases()
            libx_cases()
            libo_cases()
            caught = [x[0][:20] for x in RESULTS[n0:] if not x[1]]
        except Exception as ex:        # noqa: BLE001
            caught = ["raised " + repr(ex)[:60]]
        finally:
            del RESULTS[n0:]
            LIBF = keep
            os.unlink(tmp)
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


REN5 = [("bar_index", "b5i"), ("time_close", "b5tc"), ("time", "b5t"), ("open", "b5o"), ("high", "b5h"), ("low", "b5l"), ("close", "b5c")]


def ren5(x):
    """ZCTS-3: the 5-minute copies read the processed 5-minute bar: bar_index / time / time_close / open / high / low / close -> b5i / b5t / b5tc /
    b5o / b5h / b5l / b5c (identifiers in code only; comments and strings unchanged)"""
    out = []
    for ln in x.split("\n"):
        code = ap.strip_comment(ln)
        if not code.strip():
            out.append(ln)
            continue
        i = ln.index(code.rstrip()[-1], len(code.rstrip()) - 1) + 1 if code.strip() else 0
        head, tail = ln[:len(code)], ln[len(code):]
        parts = re.split(r'("[^"]*")', head)
        for k in range(0, len(parts), 2):
            for a_, b_ in REN5:
                parts[k] = re.sub(r"(?<![\w.])" + a_ + r"(?![\w(])", b_, parts[k])
        out.append("".join(parts) + tail)
    return "\n".join(out)


ZCS_COPIES = [
    ("import (ライブラリ・別名 ltb)", "import sekine3310/LabTimingXAU/2 as ltb", "import sekine3310/LabTimingXAU/2 as ltb"),
    ("入力 01 上位足フィルター", 'var string G_FB = "01 · 上位足サッツバンド フィルター"', "fbFlat = input.string("),
    ("入力 Zone (Z01〜Z02g-3)", "// ---- 入力: Zone (ZCR-9 と同じ入力名・初期値", "(本数は日足の bar_index)"),
    ("ZCS Select 区間 (zaUse1 = zsN00 ... 必要な種類・時間足)", "// ==== ZCS Select (begin)", "// ==== ZCS Select (end)"),
    ("取得 (ZA / ZB / ZC / ZD / ZF / ZG の request・上位足フィルター)", "// ---- 取得 (必要な種類・時間足だけ。", 'bool fbFlatBoth = fbFlat == "両方向を許可"'),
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
    ("TC の状態・設定 (tcS / tcCfg。lt → ltb)", "var lt.TcState tcS = lt.tcNew()", "tcxB1B0, tcxB1B1, tcxB1B2, tcxB1B3, tcxB2S0", "ltb"),
    ("TD の設定の表示文字列 tdSetTxt", "// TD で使った設定 (検証表示用)", '(tdHfRev15 ? " 15分" : "")', None),
    ("型 LbTev / LbDtW / LbDt", "// タイミング 1 個 (成立足 = 0 本目)", "    int   raEnd               // 取り消した反転待ちの元の期限", None),
    ("型 LbFvg", "// TA: 監視中の 5分足 FVG (ACC-5A AcFvg と同じ)", "    float hi", None),
    ("タイミングの状態 (lbTevs〜lbFvDn)", "var array<LbTev>  lbTevs  = array.new<LbTev>()", "var LbFvg lbFvDn = na", None),
    ("TE の関数 (f_teInSeg / f_teNear / f_teWave / f_teWaveInit / f_teApHit / f_teDtNg)",
     "// LAB-14 (TE 5分基準): DoubleTripleTopBottomXAU の f_inSeg / f_wave / f_waveInit / f_dtNg と同じ判定", "    g.tf == 0 and g.side == -1 and not (g.lvl - g.tMid", None),
    ("f_tcPName", "f_tcPName(int p) =>", '    p == 0 ? "帯→フラット"', None),
    ("f_lbTim (その確定 5分足で新しく成立した合図: e.eBar == bar_index → b5i)", "// タイミング: 方向・種類が合い、未使用・待機の開始以後・有効期限内の最新の位置 (-1 = なし)。", "                r := i", "r"),
    ("(B4) TA FVG 吸収 (期限 → 吸収 → 新しい FVG。字下げ +4)", "    if not na(lbFvUp)", "lbFvDn := LbFvg.new(st.fvSeq, -1, bar_index, high, labL2)", "ind4r"),
    ("(B4) TE 短期 DTB (字下げ +4)", "    // TE: 短期 DTB (5分 / 15分基準・実体ベース)。", "    st.nTE += (teDetL ? 1 : 0) + (teDetS ? 1 : 0)", "ind4r"),
    ("(B4) TD 1分合図の取り出し (字下げ +4)", "    // TD: この確定 5分足の中の 1分合図", '                 str.format_time(tq, "HH:mm", syminfo.timezone) + " [" + tdSetTxt + "]"))', "ind4r"),
    ("(B4) 古い合図を外す", "    int ne0 = array.size(lbTevs)", "    st.maxTevs := math.max(st.maxTevs, array.size(lbTevs))", "r"),
]
REN5_COPIES = ("Zone の関数 (f_zaUse〜f_zsMaIdx: 登録・索引・f_zcGid・f_zsOk・f_zsFvgSide)", "Zone の登録・更新・失効ブロック (LAB register + ZB の帯・索引。字下げも同じ)")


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
        "取得 (ZA / ZB / ZC / ZD / ZF / ZG の request・上位足フィルター)": [(za_old, za_new)],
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
    want = ["pyramiding                      = 0", "process_orders_on_close         = false", "calc_on_every_tick              = true",
            "calc_on_order_fills             = false", "commission_value                = 0", "slippage                        = 0",
            "dynamic_requests                = true", "calc_on_every_history_tick      = true", "use_bar_magnifier               = true",
            "default_qty_type                = strategy.fixed", "default_qty_value               = 1",
            "initial_capital                 = 10000", "margin_long                     = 0", "margin_short                    = 0"]
    check("S strategy() の約定設定: pyramiding 0・確定足で 1 回・process_orders_on_close false (成行は次の足の始値)・手数料 0・スリッページ 0・1 単位・"
          "初期資金 10000・証拠金 0・dynamic_requests true・ZCTS-3e: calc_on_every_history_tick true・use_bar_magnifier true", all(w in head for w in want), str([w for w in want if w not in head]))
    z2 = z2_diffs(s, zcs)
    z3 = {"import (ライブラリ・別名 ltb)": [("import sekine3310/LabTimingXAU/2 as ltb", "import sekine3310/LabTimingXAU/3 as ltb")],
          "取得 (ZA / ZB / ZC / ZD / ZF / ZG の request・上位足フィルター)": [
              ("float zbMa2 = ta.ema(close, zbLen2)\n", "float zbMa2 = na      // ZCTS-3: 5分足 EMA (5分足の評価の中で ta.ema(close, zbLen2)) は下の B5 で受け取り、"
               "5分足を処理する足で入れる\n")]}
    for name, a, b in ZCS_COPIES:
        y = blk(zcs, a, b)
        x = blk(s, "import sekine3310/LabTimingXAU/3 as ltb", "import sekine3310/LabTimingXAU/3 as ltb") if name == "import (ライブラリ・別名 ltb)" else blk(s, a, b)
        subs = z2.get(name, []) + z3.get(name, [])
        ok_s = all(y.count(o) == 1 for o, _ in subs)
        for o, n_ in subs:
            y = y.replace(o, n_)
        if name == "import (ライブラリ・別名 ltb)":
            x = x.split("  //")[0]
            y = y.split("  //")[0]
        if name in REN5_COPIES:
            y = ren5(y)
        check("S 写し (ZCS と byte 一致" + (f"。ZCTS-2 / 3 の意図した差分 {len(subs)} 箇所だけ違う" if subs else "") +
              ("。ZCTS-3: 5分足の値への置き換え (bar_index / time / time_close / open / high / low / close → b5i / b5t / b5tc / b5o / b5h / b5l / b5c) だけ違う"
               if name in REN5_COPIES else "") + "): " + name,
              ok_s and x == y and len(y) > 30, f"{len(x)} {len(y)}")
    for name, a, b, op in LAB_COPIES:
        y = blk(lab, a, b)
        y = ltb(y) if op == "ltb" else ind4(ren5(ltb(y))) if op == "ind4r" else ren5(y) if op == "r" else y
        if name.startswith("入力 03a〜03e"):
            # ZCTS-3 (intended): tcHtfOn defaults to OFF (the fixed timeframes work by default) and the TC judgement time input follows it
            o_ = blk(lab, "tcHtfOn = input.bool(", "OFF: 上のパターンごとの時間足を使う。\")")
            n_ = blk(s, "tcHtfOn = input.bool(", "途中 STB (15秒足の確定) はどちらも同じ。\")")
            y = y.replace(o_, n_) if y.count(o_) == 1 and n_.startswith("tcHtfOn = input.bool(false,") and "tcWhen = input.string(TC_WHEN_X" in n_ else "x"
        x = blk(s, (ltb(a) if op == "ltb" else a) if op != "ind4r" else "    " + a.replace("\n", "\n    "), ren5(b) if op in ("r", "ind4r") else b)
        check("S 写し (ZoneComboLabXAU と byte 一致" + ("、字下げ +4" if op == "ind4r" else "、lt → ltb" if op == "ltb" else "") +
              ("。ZCTS-3: 5分足の値への置き換えだけ違う" if op in ("r", "ind4r") else "") + "): " + name, x == y and len(y) > 30, f"{len(x)} {len(y)}")
    # ZCTS-1b: the TE setting stop = Lab's 5-minute stop gated by cTE; the 15-minute stop is not copied (intended difference, fixed here)
    lab_stop = blk(lab, "if teMxUse5 and teMx5 < teD5", 'runtime.error("ZCL TE: 15分基準の最大離れ幅').split("\n")
    my_stop = blk(s, "if cTE and teMxUse5 and teMx5 < teD5", 'runtime.error("ZCL TE: 5分基準の最大離れ幅').split("\n")
    check("S TE の設定矛盾の停止 (意図した差分): Lab の 5分基準の 2 行の if に「cTE and」を付けただけ (メッセージは同じ)。15分基準の停止は写さない "
          "(15分基準は登録も取得もしないため)",
          lab_stop[0] == "if teMxUse5 and teMx5 < teD5" and my_stop == ["if cTE and teMxUse5 and teMx5 < teD5", lab_stop[1]]
          and "teMx15 < teD15" not in code and len(lab_stop) == 4, str(my_stop))
    # the timing block = exactly the Lab copies + the gates + the tcStep call + the tmNow extraction
    tb = between(s, TB, TE_)
    named = {n_: (a, b) for n_, a, b, _ in LAB_COPIES}
    pieces = [ind4(ren5(ltb(blk(lab, *named[n_])))) for n_ in ("(B4) TA FVG 吸収 (期限 → 吸収 → 新しい FVG。字下げ +4)", "(B4) TE 短期 DTB (字下げ +4)",
                                                                  "(B4) TD 1分合図の取り出し (字下げ +4)")] + [ren5(blk(lab, *named["(B4) 古い合図を外す"]))]
    rest = tb
    for p_ in pieces:
        rest = rest.replace(p_, "@", 1)
    rest_lines = [ln for ln in rest.split("\n") if ln.strip() and not ln.strip().startswith("//")]
    want_rest = ["    array<bool> tmNow = array.new_bool(8, false)", "    if cTA and d5", "@", "    if cTE and d5", "@", "    if cTD and d5", "@", "@",
                 "    for kd = 1 to 4", "        for s = 0 to 1",
                 "            array.set(tmNow, (kd - 1) * 2 + s, d5 and kd != 2 and f_lbTim(kd, s == 0 ? 1 : -1) >= 0)"]
    check("S タイミングの処理 (5分基準) = Lab (B4) の写し 4 つ (TA / TE / TD・古い合図を外す。5分足の値への置き換えだけ) + 選んだものだけ・d5 だけの if + tmNow "
          "(= Lab の f_lbTim。TA / TE / TD だけ)。TC は Lab の 5分足ごとの取り出しを写さず、チャート足ごとの「ZCTS tc」(ltb.tcStepC) に置き換えた",
          rest_lines == want_rest, str(rest_lines))
    cb = between(s, CB, CE)
    cb_code = [ln.strip() for ln in cb.split("\n") if ln.strip() and not ln.strip().startswith("//")]
    check("S ZCTS-3 TC (チャート足ごと): ltb.tcStepC に TcState / TcCfg (Lab と同じ)・15秒 / 30秒 / 1分 / 5分の TcLtf・チャート足の長さ・上位足 8 値 (Lab と同じ並び) を渡し、"
          "方向ごとに 2 パターンの遅い成立時刻を tcNow (0 LONG = BUY / 1 SHORT = SELL) に入れるだけ (発注しない)。ZCTS-3b: 確定時刻ちょうどの合図 (tcPeekC) は "
          "期限の 5分足と細かい接触 (ztFine) の足で調べる",
          "array<int> tcPk   = (d5 or ztFine) and not tcSw ? ltb.tcPeekC(tcS, tcCfg) : array.new_int(4, na)" in cb_code and cb_code[2] == "if cTC"
          and cb_code[3:8] == ["float tcVc = barstate.isrealtime or zTick ? tcV0 : 0.0", "f_tcFix(tcQ15, tcFx15, tcVc)", "f_tcFix(tcQ30, tcFx30, tcVc)",
                               "f_tcFix(tcQ60, tcFx60, tcVc)", "f_tcFix(tcQ300, tcFx300, tcVc)"] and " ".join(cb_code[8:10]) ==
          "array<int> tcSigT = tcSw ? ltb.tcStepX(tcS, tcXs, tcCfg, tcQ15, tcQ30, tcQ60, tcQ300, tcW15, tcW30, tcW60, tcW300, ZC_CMS, tcH1t, tcH1b, tcH1n, "
          "tcH2t, tcH2b, tcH2n, tcHc, tcHcn) : ltb.tcStepC(tcS, tcCfg, tcQ15, tcQ30, tcQ60, tcQ300, ZC_CMS, tcH1t, tcH1b, tcH1n, tcH2t, tcH2b, tcH2n, tcHc, tcHcn)"
          and "array.set(tcNow, d == 0 ? 1 : 0, tq)" in cb and "strategy." not in cb and "lt.tcStep(tcS, tcCfg" in blk(lab, "    array<int> tcSigT = lt.tcStep(", "tcHc, tcHcn)"),
          str(cb_code[:3]))
    # TC acquisition: same functions / timeframes / options as Lab
    lab_code = "\n".join(ap.strip_comment(x) for x in lab.split("\n"))
    lt_req = re.findall(r"request\.security_lower_tf\(syminfo\.tickerid, \"(\w+)\", lt\.(\w+)\(", re.sub(r"\n\s+", " ", lab_code))
    my_req = re.findall(r"request\.security_lower_tf\(syminfo\.tickerid, \"(\w+)\", ltb\.(\w+)\(", re.sub(r"\n\s+", " ", code))
    check("S TC / TD の下位足取得は Lab と同じ時間足・同じ関数 (15S tcEvt15 / 30S tcEvt / 1 tcEvt / 1 tdSig)・ignore_invalid_timeframe = true。"
          "上位足は tcHtfTf で ltb.htfBand() (lookahead_on。8 値を UDT TcHtf に詰める)。TD の引数は Lab と同じ",
          lt_req == [("15S", "tcEvt15"), ("30S", "tcEvt"), ("1", "tcEvt"), ("1", "tdSig")] and my_req == [("15S", "tcEvt15"), ("1", "tdSig")]
          and re.findall(r'request\.security_lower_tf\(syminfo\.tickerid, "(\w+)", (f_tcCurX?Req)\(\)', code) ==
          [("30S", "f_tcCurReq"), ("1", "f_tcCurReq"), ("15S", "f_tcCurXReq"), ("30S", "f_tcCurXReq"), ("1", "f_tcCurXReq")]
          and "[t, ms, mb, o, sp, dp, l1, l2, h20, w20, h9, w9, tc, ss, ma, mz] = ltb.tcEvt()" in code and code.count("ignore_invalid_timeframe = true") == 7
          and "tcHt := request.security(syminfo.tickerid, tcHtfTf, f_tcHtfReq(), lookahead = barmerge.lookahead_on)" in code
          and "[h1t, h1b, h1n, h2t, h2b, h2n, hc, hcn] = ltb.htfBand()" in code
          and re.sub(r"\s+", " ", blk(lab, "lt.tdSig(tdKPer", "ignore_invalid_timeframe = true)")).split("lt.tdSig")[1]
          == re.sub(r"\s+", " ", blk(s, '"1", ltb.tdSig(tdKPer', "ignore_invalid_timeframe = true)")).split("ltb.tdSig")[1]
          and re.sub(r"\s+", " ", blk(s, "f_tdReq() =>", "td15Mode == TD_DECEL, tdHfUse")).split("ltb.tdSig(")[1].replace("[d0, t0, s0] = ", "")
          .startswith("tdKPer, tdDPer, tdSlow, tdUpLv, tdLoLv, tdReachN, tdMinMv, td5Mid, td5Mode == TD_DECEL, td15Use, td15Mid, td15Mode == TD_DECEL"),
          str(my_req))
    check("S TE の 15分足は request しない (Lab LAB-15 で 15分基準は登録しない。labTe15T / labTe15B / labTe15t = na)",
          "float labTe15T = na" in code and "int   labTe15t = na" in code and '"15", [math.max(open[1]' not in code)
    check("S import は Lab と同じライブラリの /3 (= /2 + tcStepC / tcPeekC / tcUses)、別名 ltb (写しのローカル変数 lt と同名にしない)。lt. は残っていない",
          "\nimport sekine3310/LabTimingXAU/3 as ltb " in s and not re.search(r"\blt\.", code) and "int   lt = " in code)
    # requests: count, the gate around each, tuple total
    lines = code.split("\n")
    flags = []
    for i, ln in enumerate(lines):
        if re.search(r"request\.\w+\(", ln):
            j = i - 1
            while not re.match(r"^\s*(if|else if|else)\b", lines[j]) or len(lines[j]) - len(lines[j].lstrip()) >= len(ln) - len(ln.lstrip()) and not \
                    lines[j].lstrip().startswith(("if ", "else")):
                j -= 1
            k = j
            while lines[k].startswith(" "):
                k -= 1
            flags.append(lines[k].strip())
    n_req = len(re.findall(r"request\.\w+\(", code))
    flat_code = re.sub(r"=\n\s+request", "= request", code)
    tup = [len(m.split(",")) for m in re.findall(r"^\s+\[([\w, ]+)\] = request\.", flat_code, re.M)]
    single = n_req - len(tup)
    want_flags = ["if zaUse1", "if zaUse2", "if zaUse3", "if zaUse4", "if zaUse5", "if zaUse6", "if zbUse1", "if zcUse1", "if zcUse2", "if zcUse3", "if zcUse4",
                  "if zdUse1", "if zdUse2", "if zdUse3", "if zdUse4", "if zfUse1", "if zfUse2", "if zfUse3", "if zfUse4", "if zgUse1", "if zgUse4", "if zgUseD",
                  "if fbUse", "if hlRun"] + ["if cTC"] * 7 + ["if cTC and tcSw"] * 6 + ["if cTD and hlRun and barstate.isconfirmed"] * 2
    check("S request 39 件 (上限 40。ZCTS-3 で +11: 5分足 B5 1・TC の上位足扱い 30秒 / 1分 / 5分 3・TD の秒チャート用 1・切替時点の 15秒 / 30秒 / 1分 / 5分 6)。"
          "どれも if <必要 / 選択> の中 (TC は時間足ごとにチャート足との長さで 下位足配列 / チャート自身 / 上位足のどれか 1 つ)。タプル要素 75 (ZC 16 + ZD 12 + ZF 24 + "
          "TC 15秒 20 + TD 3。TC 30秒 / 1分の下位足は UDT の配列に変更)、単独の戻り値 25 (ZA の UDT 6・ZB-1m・ZG 3・フィルター・TC 上位足・B5・TC TcCur 3・TD・"
          "TC 30秒 / 1分の UDT 配列 2・切替時点 6) = 100 (上限 127)",
          n_req == 39 and flags == want_flags and sum(tup) == 75 and single == 25 and sum(tup) + single <= 127, f"{n_req} {flags} {tup} {single}")
    lg = "\n".join(ap.strip_comment(x) for x in logic_text(s).split("\n"))
    _lt = logic_text(s)
    _i, _j = _lt.index("// ==== ZCTS early (begin) ===="), _lt.index("// ==== ZCTS early (end) ====")
    main_if = "\n".join(ap.strip_comment(x) for x in (_lt[:_i] + _lt[_j:]).split("\n"))
    early = "\n".join(ap.strip_comment(x) for x in _lt[_i:_j].split("\n"))
    check("S Logic 区間 (タイミングの写しを除く) に request / ta. / 履歴参照なし。strategy.entry は成行 (limit / stop なし) 4 か所 ((2) の待機の成立と ZCTS-3b の "
          "接触足の確定時刻の成立は確定した足の処理 (if hlRun and barstate.isconfirmed) の中で、履歴 tick モード (zDefer) では発注予定にする。"
          "ZCTS-3e の発注予定の発注と、早い発注 (リアルタイムのまだ確定していない更新 / 履歴 tick モードの足の最初の実行) は確定時の処理より前の「ZCTS early」)、"
          "strategy.exit は profit / loss (ティック) 4 か所、strategy.cancel は ZCTS-3b の両方向同時の取り消し 2 か所だけ (履歴 tick モードは予定を消す)、strategy.close なし。"
          "早い経路は Zone・5分足・接触・武装・待機の開始 / 期限を扱わない",
          not re.search(r"\brequest\.|\bta\.", lg) and not re.search(r"\w\[", lg) and lg.count("strategy.entry(") == 4 and "limit" not in lg
          and main_if.count("strategy.entry(") == 2 and "\nif hlRun and barstate.isconfirmed\n" in main_if and main_if.count("if zDefer\n") == 3
          and "(na(ztEoT) or ztEoT != time) and zFirst and (barstate.isrealtime or (barstate.ishistory and zTick))" in early.replace("\n     ", " ")
          and early.count("strategy.entry(") == 2 and "if zFirst and (na(ztPoT) or ztPoT != time)" in early
          and _lt.index("// ==== ZCTS early (end) ====") < _lt.index("\nif hlRun and barstate.isconfirmed\n")
          and not any(w in early for w in ("f_lbAdd", "u.nWait +=", "u.w     := true", "f_ztEnd", "st.nBars +=", "f_ztContact", "u.arm  "))
          and "stop =" not in lg and lg.count("strategy.exit(") == 4 and lg.count("profit = zsXT, loss = zsXT") == 4
          and not re.search(r"strategy\.(close|close_all|cancel_all)\(", code) and code.count("strategy.cancel(") == 2
          and "strategy.cancel(u.id)" in code and 'strategy.cancel("X" + u.id)' in code)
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
          len(shared_z) >= 75 and all(mi[k] == zi[k] for k in shared_z) and len(shared_l) >= 100
          and all(mi[k] == li[k] for k in shared_l if k != "tcHtfOn") and mi["tcHtfOn"] is False and li["tcHtfOn"] is True and mi["tcWhen"] == "TC_WHEN_X" and 'TC_WHEN_X = "切替時点 (前の足の確定で判定)"' in s
          and all(k in shared_l for k in ("cTA", "cTC", "cTE", "cTD", "cTim")) and mi["ztN"] == 6 and mi["ztWm"] == 30 and mi["ztUseL"] and mi["ztUseS"],
          f"{len(shared_z)} {len(shared_l)} {[k for k in shared_z if mi[k] != zi[k]]} {[k for k in shared_l if mi[k] != li[k]]}")
    labels = re.findall(r'input\.\w+\([^,]+, "([^"]+)"', code)
    check("S 特殊波形: 入力欄は作らない (未実装)。説明と表に「未実装」と明記",
          not any("特殊波形" in x for x in labels) and "特殊波形: 未実装" in s and "特殊波形: リポジトリに該当する実装が見つからないため未実装" in s)
    check("S 診断の表: 選択 Zone と AND / OR、タイミングと AND / OR、方向・N、接触時刻・経過本数・成立済み / 未成立、件数 (接触・待機開始・期限切れ・発注・約定)、"
          "見送り理由、「チャートに読み込まれた足だけの診断値。Deep Backtesting の取引一覧・成績とは対象期間が違う」",
          all(w in s for w in ("Zone 条件", "タイミング", "N = ", "接触 \" + str.format_time(u.wTime", "成立済み", "未成立", "待機開始", "期限切れ", "発注",
                                "約定", "見送り", "チャートに読み込まれた足だけの診断値。Deep Backtesting の取引一覧・成績とは対象期間が違う")) and code.count("table.new(") == 1)
    # git status
    mine = {"ZoneConfluenceTimingStrategyXAU.pine", "tests/zcts_sim.py", "ZONE_CONFLUENCE_TIMING_STRATEGY_XAU_ja.md", "LabTimingXAU.pine"}
    try:
        stt = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        lines_ = [x for x in stt.split("\n") if x.strip() and "__pycache__" not in x]
        other = [x for x in lines_ if not (x[:2] in ("??", " M", "M ", "MM", "A ") and x[3:] in mine)]
        check("S git status: 追加・変更はこのストラテジーの 3 ファイルとライブラリ LabTimingXAU.pine (/3 の追加分) だけ (ZCS・ZCR・ZoneComboLab ほか既存ファイルは 1 バイトも変更なし)",
              not other, str(lines_))
    except Exception as ex:        # noqa: BLE001
        check("S git status", False, repr(ex))


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--image":
        image_case(sys.argv[2], sys.argv[3], sys.argv[4] if len(sys.argv) > 4 else "60")
        return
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
    for name, ok, det in zcts3_cases():
        check(name, ok, det)
    lib_cases()
    libx_cases()
    libo_cases()
    zcts3_random(seeds[:4])
    zcts3_same_as_old()
    zcts3_causality()
    zcts3c_hist_same()
    for name, ok, det in zcts3e_cases():
        check(name, ok, det)
    zcts3e_random()
    for name, ok, det in zcts3f_cases():
        check(name, ok, det)
    for name, ok, det in zcts4_cases():
        check(name, ok, det)
    for name, ok, det in zcts4b_cases():
        check(name, ok, det)
    for path, mark, tf_s, side in IMAGE_CASES:
        found, _ = image_case(path, mark, tf_s, quiet=True)
        check(f"IMG 丸付き画像 {mark} ({tf_s}秒): {side} の TC が成立", any(dr == side for _, dr, _ in found), str(found))
    random_vs_oracle(seeds)
    causality()
    mutations()
    lib_mutations()
    bad = 0
    for name, ok, det in RESULTS:
        print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  " + det))
        bad += 0 if ok else 1
    print(f"{len(RESULTS) - bad}/{len(RESULTS)} passed")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
