#!/usr/bin/env python3
"""SIGMOD'27 E1 — Break-even point (Kùzu, EMBEDDED).

Kùzu sibling of e1_breakeven_neo4j.py. Same experiment, same graphs, same output
format (drops straight into the shared dashboard). Kùzu is in-process (a local DB
directory, no server), so it runs fully parallel to the Neo4j job with no conflict.

Query types (local consecutive-edge constraint on amounts along a length-k path):
  Q_mono     : strictly increasing   (a_i  <  a_{i+1})
  Q_distinct : consecutive distinct  (a_i <> a_{i+1})   (defined; E1 runs mono)

Approaches:
  Native  : (s)-[r:TRANSFER*k..k]->(t) + WHERE on consecutive amounts via
            properties(rels(p),'amount') and ALL(i IN range(...) WHERE ...).
  EAN     : Edge-as-Node (Account-OUT_->Event-IN_->Account), inline increasing
            constraint between consecutive Events. Kùzu has NO quantified path
            patterns (QPP), so the hinge motif is EXPLICITLY UNROLLED for each
            bounded k (constraint still checked inline, prevEvent.amount < next).
            ONE EAN graph serves every bounded k. See UNBOUNDED caveat below.
  Leveled : reachability on a Leveled graph (constraint baked into LIFT edges):
            (start{level:-1})-[:LIFT*k..k]->(end). Built once per constraint.

Metric = Speedup vs Native query latency:
    Speedup_X = Latency_native_query / (BuildTime_X + Latency_X_query)
Native pays no build (it queries the input graph directly), matching the paper.

Timeouts: 60s per build stage and per query (conn.set_query_timeout + wall clock).
Each query runs 10 times; we report the trimmed mean (drop fastest + slowest,
average the rest), and also keep the median and per-cell raw runtimes — so
transforms retain their runtime even where Native times out.

=== KÙZU CACHING CAVEAT (differs from Neo4j) ===
Neo4j cleared its query-PLAN cache before every cold run (CALL db.clearQueryCaches()).
Kùzu has no such command and keeps a warm BUFFER POOL (data pages stay cached in RAM
across runs within a config). We therefore measure "warm-buffer" latency rather than
fully-cold latency, and we add NO artificial warmups. The first run of each query bears
any plan-compile cost; the trimmed mean drops that single slowest run. This is a known,
documented difference — Kùzu numbers are best read against each other, and against the
Neo4j numbers only at the order-of-magnitude level.

=== KÙZU UNBOUNDED-EAN CAVEAT ===
The EAN hinge alternates two relationship tables (OUT_, IN_) per iteration. Kùzu's
recursive paths traverse a single rel pattern and cannot (a) alternate two rel tables
recursively nor (b) compare the previous vs. next Event amount across iterations (no
QPP, and recursive per-edge filters can't reference the prior hop). Bounded k is handled
by explicit unrolling; UNBOUNDED EAN is therefore NOT expressible in Kùzu on the
canonical EAN graph and is recorded as a transform failure (status "T.O.", count blank).
Native and Leveled unbounded both work via Kùzu's `*1..` (open upper bound).

Graph source: gMark (same generate_edges + seed as the Neo4j script -> identical edges).
"""
import argparse
import csv
import os
import shutil
import statistics
import sys
import tempfile
import time
from collections import defaultdict

import kuzu

# Reuse the EXACT graph source, ground-truth oracle, grids and trimmed-mean from the
# Neo4j script so edge sets (gMark + seed 42) and ground truth are byte-identical.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from e1_breakeven_neo4j import (  # noqa: E402
    generate_edges, dp_counts, trimmed_mean,
    K_VALUES, N_VALUES, D_VALUES, CONSTRAINTS, AMOUNT_MIN, AMOUNT_MAX,
    speedup, fmt, fmt2,
)

TIMEOUT = 60          # seconds, per build stage and per query
RUNS = 10             # measured runs per query
# Wall-clock cap on the leveled Python materialization (the only build phase that can blow
# up super-linearly). Matches e1_breakeven_neo4j.BUILD_BUDGET (1800s) for cross-engine
# symmetry: Neo4j enforces it via a subprocess terminate() backstop; Kùzu is embedded/
# in-process, so we check the clock inside the LIFT loop instead. A pathological case
# (N=1M @ D=10) fails as bTO; the largest legitimate leveled build seen is ~98s.
BUILD_BUDGET = 1800
# NOTE: TRIM lives in e1_breakeven_neo4j (=1); trimmed_mean uses it.

# Kùzu caps a recursive relationship's upper bound at 30 hops (Binder exception beyond
# that, and an open `*1..` silently stops at depth 30). To reach k > 30 we CONCATENATE
# fixed-length recursive segments of <= MAXDEPTH each (verified exact vs the DP oracle).
MAXDEPTH = 30


def _segments(k):
    """Split path length k into recursive segments each <= MAXDEPTH (sum == k)."""
    out, r = [], k
    while r > MAXDEPTH:
        out.append(MAXDEPTH)
        r -= MAXDEPTH
    out.append(r)
    return out


# ---------------- timeout-aware execution ----------------
class TimedOut(Exception):
    pass


def _is_timeout(e):
    s = str(e).lower()
    return "timed out" in s or "timeout" in s or "interrupt" in s or "exceeded" in s


def exec_stage(conn, cypher, budget=TIMEOUT):
    """Run a build statement; any failure or overrun => stage failed (TimedOut)."""
    t0 = time.perf_counter()
    try:
        conn.execute(cypher)
    except Exception as e:
        raise TimedOut(str(e)[:160])
    if time.perf_counter() - t0 > budget:
        raise TimedOut(f"exceeded {budget}s")


def _write_csv(path, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerows(rows)


def _fresh_conn(db_dir):
    """Fresh on-disk Kùzu DB so configs never interfere (gotcha 6)."""
    if os.path.exists(db_dir):
        shutil.rmtree(db_dir, ignore_errors=True)
    db = kuzu.Database(db_dir)
    conn = kuzu.Connection(db)
    conn.set_query_timeout(TIMEOUT * 1000)   # ms
    return db, conn


# ---------------- builders (DDL + COPY) ----------------
def build_native(conn, edges, tmp):
    """Load the input graph. Timed for raw output; NOT counted in the speedup denom."""
    t0 = time.perf_counter()
    nodes = sorted({x for u, v, _ in edges for x in (u, v)})
    _write_csv(os.path.join(tmp, "n_acc.csv"), [[n] for n in nodes])
    _write_csv(os.path.join(tmp, "n_tr.csv"), [[u, v, a] for u, v, a in edges])
    exec_stage(conn, "CREATE NODE TABLE Account(id INT64, PRIMARY KEY(id));")
    exec_stage(conn, "CREATE REL TABLE TRANSFER(FROM Account TO Account, amount INT64);")
    exec_stage(conn, f"COPY Account FROM '{os.path.join(tmp,'n_acc.csv')}';")
    exec_stage(conn, f"COPY TRANSFER FROM '{os.path.join(tmp,'n_tr.csv')}';")
    return time.perf_counter() - t0


def build_ean(conn, edges, tmp):
    t0 = time.perf_counter()
    nodes = sorted({x for u, v, _ in edges for x in (u, v)})
    _write_csv(os.path.join(tmp, "e_acc.csv"), [[n] for n in nodes])
    _write_csv(os.path.join(tmp, "e_ev.csv"), [[i, a] for i, (u, v, a) in enumerate(edges)])
    _write_csv(os.path.join(tmp, "e_out.csv"), [[u, i] for i, (u, v, a) in enumerate(edges)])
    _write_csv(os.path.join(tmp, "e_in.csv"), [[i, v] for i, (u, v, a) in enumerate(edges)])
    exec_stage(conn, "CREATE NODE TABLE EAN_Account(id INT64, PRIMARY KEY(id));")
    exec_stage(conn, "CREATE NODE TABLE EAN_Event(id INT64, amount INT64, PRIMARY KEY(id));")
    exec_stage(conn, "CREATE REL TABLE OUT_(FROM EAN_Account TO EAN_Event);")
    exec_stage(conn, "CREATE REL TABLE IN_(FROM EAN_Event TO EAN_Account);")
    exec_stage(conn, f"COPY EAN_Account FROM '{os.path.join(tmp,'e_acc.csv')}';")
    exec_stage(conn, f"COPY EAN_Event FROM '{os.path.join(tmp,'e_ev.csv')}';")
    exec_stage(conn, f"COPY OUT_ FROM '{os.path.join(tmp,'e_out.csv')}';")
    exec_stage(conn, f"COPY IN_ FROM '{os.path.join(tmp,'e_in.csv')}';")
    return time.perf_counter() - t0


def build_leveled(conn, edges, lift_op, tmp, budget=BUILD_BUDGET):
    """Compute stage nodes + deduped LIFT edges in Python (constraint baked into
    structure), then COPY. lift_op is '<' or '<>'. Mirrors the Neo4j precompute.

    The LIFT set can blow up super-linearly with density (each edge crosses every
    distinct earlier amount at its source). A wall-clock `budget` bounds this Python
    materialization so a pathological case (e.g. N=1M @ D=10) fails as a build T.O.
    (bTO) instead of grinding for hours — matching how Neo4j records the same cell."""
    t0 = time.perf_counter()
    incoming = defaultdict(set)
    nodes = set()
    for u, v, a in edges:
        incoming[v].add(a)
        nodes.add(u); nodes.add(v)

    stage_rows = [[f"{acc}:-1", acc, -1] for acc in nodes]
    for v, amts in incoming.items():
        for j in amts:
            stage_rows.append([f"{v}:{j}", v, j])

    cmp = (lambda ell, j: ell < j) if lift_op == "<" else (lambda ell, j: ell != j)
    lift = set()
    for idx, (u, v, j) in enumerate(edges):
        if (idx & 0xFFFF) == 0 and time.perf_counter() - t0 > budget:
            raise TimedOut(f"leveled transform exceeded {budget}s "
                           f"({idx}/{len(edges)} edges, {len(lift)} LIFT edges so far)")
        for ell in ({-1} | incoming[u]):
            if cmp(ell, j):
                lift.add((f"{u}:{ell}", f"{v}:{j}"))

    _write_csv(os.path.join(tmp, "l_st.csv"), stage_rows)
    # Stream the LIFT edges to CSV under the SAME wall-clock budget (this materialization,
    # not the loop above, is what blows up at N=1M @ D=10). Stream row-by-row so we never
    # build a giant intermediate list -> bounded memory, and bail as bTO if over budget.
    with open(os.path.join(tmp, "l_lf.csv"), "w", newline="") as _f:
        _w = csv.writer(_f)
        for _i, (a, b) in enumerate(lift):
            if (_i & 0xFFFF) == 0 and time.perf_counter() - t0 > budget:
                raise TimedOut(f"leveled LIFT-write exceeded {budget}s "
                               f"({_i}/{len(lift)} of {len(lift)} LIFT edges)")
            _w.writerow([a, b])
    exec_stage(conn, "CREATE NODE TABLE Leveled_Stage(sid STRING, accId INT64, level INT64, "
                     "PRIMARY KEY(sid));")
    exec_stage(conn, "CREATE REL TABLE LIFT(FROM Leveled_Stage TO Leveled_Stage);")
    exec_stage(conn, f"COPY Leveled_Stage FROM '{os.path.join(tmp,'l_st.csv')}';")
    exec_stage(conn, f"COPY LIFT FROM '{os.path.join(tmp,'l_lf.csv')}';")
    return time.perf_counter() - t0


# ---------------- queries (Kùzu Cypher) ----------------
def _native_filter(op):
    # Kùzu lists are 1-indexed; range() is inclusive. For amounts list `a` of length L,
    # compare consecutive pairs (a[1],a[2]) .. (a[L-1],a[L]); single-edge paths (L=1)
    # have an empty range -> ALL(...) is vacuously true (so unbounded counts all length>=1
    # increasing paths). `properties(rels(p),'amount')` spans every segment in path order.
    return ("WITH properties(rels(p),'amount') AS a "
            f"WHERE ALL(i IN range(0, size(a)-2) WHERE a[i+1] {op} a[i+2]) "
            "RETURN count(*) AS rows")


def q_native(k, op):
    """Generate-then-filter on the input graph. TRAIL = relationship-uniqueness (matches
    Neo4j's default; also avoids walk-explosion). k>30 via concatenated TRAIL segments."""
    if k == "unbounded":
        # `* TRAIL 1..` enumerates up to Kùzu's max depth (30); exact here because the
        # gMark graphs' longest strictly-increasing path is far below 30 (validated vs DP).
        return (f"MATCH p = (s:Account)-[r:TRANSFER* TRAIL 1..]->(t:Account) "
                f"{_native_filter(op)}")
    segs = _segments(k)
    parts = ["(s:Account)"]
    for i, ln in enumerate(segs):
        nxt = "(t:Account)" if i == len(segs) - 1 else f"(m{i}:Account)"
        parts.append(f"-[r{i}:TRANSFER* TRAIL {ln}..{ln}]->{nxt}")
    return f"MATCH p = {''.join(parts)} {_native_filter(op)}"


def q_ean(k, op):
    """Explicit unrolled hinge motif with inline consecutive-event predicates (Kùzu has no
    QPP). None => unsupported (unbounded). NOTE: Kùzu's planner crashes
    ('unordered_map::at: key not found') on these wide patterns at ~16 events, so EAN is
    only expressible for small k (k<=8 on this grid); larger k surface as a transform
    failure (status T.O.) and the 2-consecutive-timeout skip then stops the sweep."""
    if k == "unbounded":
        return None                       # inexpressible on the EAN graph in Kùzu (see header)
    parts = ["(a0:EAN_Account)"]
    for i in range(1, k + 1):
        parts.append(f"-[:OUT_]->(e{i}:EAN_Event)-[:IN_]->(a{i}:EAN_Account)")
    pattern = "".join(parts)
    where = " AND ".join(f"e{i}.amount {op} e{i+1}.amount" for i in range(1, k))
    where_clause = f"WHERE {where} " if where else ""
    return f"MATCH {pattern} {where_clause}RETURN count(*) AS rows"


def q_leveled(k, op=None):
    """Reachability on the Leveled graph (LIFT is a strict-level DAG, so walk==trail and
    no cycles). k>30 via concatenated segments. `end` is reserved in Kùzu -> use `en`."""
    if k == "unbounded":
        return ("MATCH (st:Leveled_Stage)-[:LIFT*1..]->(en:Leveled_Stage) "
                "WHERE st.level = -1 RETURN count(*) AS rows")
    segs = _segments(k)
    parts = ["(st:Leveled_Stage)"]
    for i, ln in enumerate(segs):
        nxt = "(en:Leveled_Stage)" if i == len(segs) - 1 else f"(m{i}:Leveled_Stage)"
        parts.append(f"-[:LIFT*{ln}..{ln}]->{nxt}")
    return f"MATCH {''.join(parts)} WHERE st.level = -1 RETURN count(*) AS rows"


# ---------------- timed query: RUNS runs ----------------
def time_query(conn, cypher):
    """Run `cypher` RUNS times. Returns (trimmed_mean_sec, count, median_sec, all_times)
    or (None, None, None, []) on timeout/unsupported. A None cypher (unsupported, e.g.
    unbounded EAN) is treated as a transform failure. Timeouts are deterministic, so we
    bail on the first one rather than burn RUNS*60s. No artificial warmups (see header)."""
    if cypher is None:
        return None, None, None, []
    times, count = [], None
    for _ in range(RUNS):
        try:
            t0 = time.perf_counter()
            res = conn.execute(cypher)
            rec = res.get_next() if res.has_next() else None
            dt = time.perf_counter() - t0
        except Exception:
            return None, None, None, []      # timeout / OOM / interrupt -> cell failed
        if dt > TIMEOUT:
            return None, None, None, []
        count = rec[0] if rec else 0
        times.append(dt)
    return trimmed_mean(times), count, statistics.median(times), times


def sweep_k(conn, qfn, label=""):
    """Time qfn(k) over all K_VALUES with early-stop: once two CONSECUTIVE bounded k both
    time out, mark remaining bounded k as T.O. without running. 'unbounded' always runs."""
    out = {}
    consec_to = 0
    stopped = False
    for k in K_VALUES:
        if k == "unbounded":
            out[k] = time_query(conn, qfn(k))
            continue
        if stopped:
            out[k] = (None, None, None, [])
            print(f"      [skip] {label} k={k}: extrapolated T.O. (2 consecutive timeouts)",
                  flush=True)
            continue
        res = time_query(conn, qfn(k))
        out[k] = res
        consec_to = consec_to + 1 if res[0] is None else 0
        if consec_to >= 2:
            stopped = True
    return out


# ---------------- per-config driver ----------------
def run_config(base_dir, n, d, approaches, constraints, validate=False):
    edges = generate_edges(n, d)
    kmax = max(k for k in K_VALUES if isinstance(k, int))
    gt = {c: dp_counts(edges, op, kmax) for c, op in constraints.items()} if validate else {}

    res, build = {}, {}

    def fail(approach):
        for c in constraints:
            build[(approach, c)] = None
            res[(approach, c)] = {k: (None, None, None, []) for k in K_VALUES}

    def with_db(suffix, fn):
        """Fresh embedded DB dir per (config, approach); explicitly closed + removed after,
        so the on-disk catalog never leaks into the next config (Kùzu keeps the dir until
        Database.close())."""
        tag = f"{n}_{int(d*10)}_{suffix}"
        db_dir = os.path.join(base_dir, f"db_{tag}")
        tmp = os.path.join(base_dir, f"tmp_{tag}")
        os.makedirs(tmp, exist_ok=True)
        db, conn = _fresh_conn(db_dir)
        try:
            return fn(conn, tmp)
        finally:
            try:
                conn.close()
                db.close()
            except Exception:
                pass
            shutil.rmtree(db_dir, ignore_errors=True)
            shutil.rmtree(tmp, ignore_errors=True)

    # Leveled (separate graph per constraint) and EAN (one graph, all constraints) first;
    # Native runs LAST so a heavy/crashing Native query never costs us the transform cells.
    if "leveled" in approaches:
        for c, op in constraints.items():
            lift_op = "<" if op == "<" else "<>"
            try:
                def _lev(conn, tmp, op=op, lift_op=lift_op):
                    b = build_leveled(conn, edges, lift_op, tmp)
                    r = sweep_k(conn, lambda k: q_leveled(k), f"leveled/{c}")
                    return b, r
                build[("leveled", c)], res[("leveled", c)] = with_db(f"lev_{c}", _lev)
            except (TimedOut, Exception) as e:
                print(f"      [build-fail] leveled/{c}: {type(e).__name__}: {str(e)[:120]}",
                      flush=True)
                build[("leveled", c)] = None
                res[("leveled", c)] = {k: (None, None, None, []) for k in K_VALUES}

    if "ean" in approaches:
        try:
            def _ean(conn, tmp):
                b = build_ean(conn, edges, tmp)
                rr = {}
                for c, op in constraints.items():
                    rr[c] = sweep_k(conn, lambda k, op=op: q_ean(k, op), f"ean/{c}")
                return b, rr
            b, rr = with_db("ean", _ean)
            for c in constraints:
                build[("ean", c)] = b
                res[("ean", c)] = rr[c]
        except (TimedOut, Exception) as e:
            print(f"      [build-fail] ean: {type(e).__name__}: {str(e)[:120]}", flush=True)
            fail("ean")

    if "native" in approaches:
        try:
            def _nat(conn, tmp):
                b = build_native(conn, edges, tmp)
                rr = {}
                for c, op in constraints.items():
                    rr[c] = sweep_k(conn, lambda k, op=op: q_native(k, op), f"native/{c}")
                return b, rr
            b, rr = with_db("nat", _nat)
            for c in constraints:
                build[("native", c)] = b
                res[("native", c)] = rr[c]
        except (TimedOut, Exception) as e:
            print(f"      [build-fail] native: {type(e).__name__}: {str(e)[:120]}", flush=True)
            fail("native")

    if validate and {"native", "ean", "leveled"} <= set(approaches):
        # 3-way engine agreement + mono vs DP oracle. EAN unbounded is unsupported (None),
        # excluded from the engine-agreement check at k=unbounded.
        for c in constraints:
            for k in K_VALUES:
                vals = [res[(a, c)][k][1] for a in ("native", "ean", "leveled")]
                eng = [v for v in vals if v is not None]
                if len(set(eng)) > 1:
                    print(f"    [val] {c} k={k} ENGINES DISAGREE: native/ean/leveled={vals}")
                elif c == "mono" and isinstance(k, int) and eng and eng[0] != gt[c].get(k, 0):
                    print(f"    [val] mono k={k} vs DP MISMATCH expect={gt[c].get(k,0)} got={eng[0]}")
            # unbounded should equal the DP total over all k; a shortfall means some
            # increasing path exceeds Kùzu's depth-30 cap (documented caveat).
            if c == "mono":
                nat_unb = res[("native", c)]["unbounded"][1]
                dp_full = dp_counts(edges, "<", 200)
                dp_total = sum(dp_full.values())
                if nat_unb is not None and nat_unb != dp_total:
                    print(f"    [val] mono unbounded DEPTH-CAP shortfall: native={nat_unb} "
                          f"vs DP_total={dp_total} (paths longer than {MAXDEPTH} hops exist)")
                elif nat_unb is not None:
                    print(f"    [val] mono unbounded == DP_total ({dp_total}); no >{MAXDEPTH}-hop paths")
        print("    [val] 3-way agreement checked (EAN unbounded unsupported); mono vs DP")

    return res, build


# ---------------- main (CSV output identical to the Neo4j script) ----------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--nodes", type=int, nargs="+", default=N_VALUES)
    ap.add_argument("--density", type=float, nargs="+", default=D_VALUES)
    ap.add_argument("--approaches", nargs="+", default=["native", "ean", "leveled"],
                    choices=["native", "ean", "leveled"])
    ap.add_argument("--constraints", nargs="+", default=["mono"], choices=list(CONSTRAINTS))
    ap.add_argument("--validate", action="store_true")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "e1_kuzu.csv"))
    ap.add_argument("--workdir", default=os.path.join(tempfile.gettempdir(), "kuzu_e1"))
    args = ap.parse_args()

    constraints = {c: CONSTRAINTS[c] for c in args.constraints}
    report = [a for a in ("ean", "leveled") if a in args.approaches]
    have_native = "native" in args.approaches
    os.makedirs(args.workdir, exist_ok=True)

    kcols = [str(k) for k in K_VALUES]
    rows_csv = []
    raw_rows = []

    def ms(x):
        return "" if x is None else round(x * 1000, 2)

    raw_path = args.out.replace(".csv", "_raw.csv")

    def flush():
        """Persist both CSVs atomically-enough after every config, so a crash/OOM on a
        later config never loses finished rows and the dashboard can pick up partials."""
        with open(args.out, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["query", "density", "nodes", "approach", "build_ms"] + kcols)
            for r in rows_csv:
                w.writerow([r["query"], r["density"], r["nodes"], r["approach"], r["build_ms"]]
                           + [r[k] for k in kcols])
        with open(raw_path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["query", "density", "nodes", "approach", "k", "build_ms",
                        "query_trimmed_mean_ms", "query_median_ms", "count", "status", "runs_ms"])
            w.writerows(raw_rows)

    for d in args.density:
        for n in args.nodes:
            print(f"\n=== N={n}  D={d}  (E~{round(d*n)}) ===", flush=True)
            t0 = time.perf_counter()
            res, build = run_config(args.workdir, n, d, args.approaches, constraints,
                                    validate=args.validate)
            print("  builds(s): " + " ".join(
                f"{a}/{c}={fmt2(build.get((a, c)))}"
                for a in args.approaches for c in constraints)
                + f" | wall {time.perf_counter()-t0:.0f}s", flush=True)
            for c in constraints:
                for approach in report:
                    line = {"query": c, "density": d, "nodes": n, "approach": approach,
                            "build_ms": fmt2(build.get((approach, c)))}
                    build_failed = build.get((approach, c)) is None   # build/materialize phase failed
                    for k in K_VALUES:
                        qx = res[(approach, c)][k][0]
                        nat_q = res[("native", c)][k][0] if have_native else None
                        # transform outcome code names the failing PHASE (b=build/transform, q=query).
                        # Kùzu has no OOM path, so codes are bTO / qTO only — same token family as Neo4j.
                        if qx is not None:
                            tcode = "ok"
                        elif build_failed:
                            tcode = "bTO"
                        else:
                            tcode = "qTO"                          # built fine, the query timed out
                        ncode = ("ok" if nat_q is not None else "TO") if have_native else "ok"
                        if tcode == "ok" and ncode == "ok":
                            denom = (build.get((approach, c)) or 0) + qx
                            line[str(k)] = f"{nat_q/denom:.2f}" if denom > 0 else "inf"
                        elif tcode == "ok":
                            line[str(k)] = "∞"                     # native failed, transform won
                        elif ncode == "ok":
                            line[str(k)] = tcode                   # transform failed, native fine
                        else:                                      # both failed -> transform+native
                            line[str(k)] = f"{tcode}+{ncode}"      # e.g. qTO+TO, bTO+TO
                    rows_csv.append(line)
                for approach in args.approaches:
                    bsec = build.get((approach, c))
                    for k in K_VALUES:
                        qmean, cnt, qmed, times = res[(approach, c)][k]
                        runs_ms = ";".join(f"{t*1000:.3f}" for t in (times or []))
                        raw_rows.append([c, d, n, approach, str(k), ms(bsec),
                                         ms(qmean), ms(qmed), "" if cnt is None else cnt,
                                         "T.O." if qmean is None else "ok", runs_ms])
            flush()   # checkpoint: persist everything through this N=n D=d before next config
            print(f"  [checkpoint] wrote results through N={n} D={d}", flush=True)

    flush()

    for c in constraints:
        for approach in report:
            print(f"\n{'='*120}\nSPEEDUP vs Native — {approach.upper()} — Q_{c}  "
                  f"(number=speedup; ∞=native failed & transform won; qTO/bTO=transform query/build "
                  f"timed out (native fine); X+Y=BOTH failed e.g. qTO+TO. Exact per-approach status in "
                  f"*_raw.csv)\n{'='*120}")
            hdr = f"{'D':>5} {'N':>9} {'build_ms':>9} | " + " ".join(f"{k:>7}" for k in kcols)
            print(hdr + "\n" + "-" * len(hdr))
            for r in rows_csv:
                if r["query"] == c and r["approach"] == approach:
                    print(f"{r['density']:>5} {r['nodes']:>9} {r['build_ms']:>9} | "
                          + " ".join(f"{r[k]:>7}" for k in kcols))
    print(f"\nspeedup CSV : {args.out}\nraw CSV     : {raw_path}")


if __name__ == "__main__":
    main()
