#!/usr/bin/env python3
"""SIGMOD'27 E1 — Break-even point (Neo4j only).

Three approaches, one query type (monotonic), varying graph size |N| and density D.

Query (local consecutive-edge constraint on amounts along a length-k path):
  Q_mono : strictly increasing   (a_i  <  a_{i+1})

Approaches:
  Native  : (s)-[:TRANSFER*k..k]->(t) + list-comprehension WHERE on consecutive amounts
  EAN     : quantified motif (Account-Event-Account), WHERE on n.amount/m.amount
  Leveled : reachability on a Leveled graph (constraint baked into LIFT edges)

Native and EAN apply the strictly-increasing predicate in the WHERE clause; Leveled
bakes the operator into the graph structure (the LIFT edges).

Metric = Speedup vs Native query latency:
    Speedup_X = Latency_native_query / (BuildTime_X + Latency_X_query)
Native pays no build (it queries the input graph directly), matching the paper.

⚠️ RUN UNDER caffeinate. Timeouts are wall-clock but the runtime timer pauses during
sleep, so if the machine sleeps mid-query it is falsely killed at the 60s cap (spurious
T.O.). Wrap every run:  python3 e1_breakeven_neo4j.py ... & RUN=$!; caffeinate -dimsu -w
"$RUN"; wait "$RUN"  — and keep the lid open + on AC. See README.

Timeouts: 60s per build stage and per query (Neo4j driver `timeout=`).
Each query runs 10 times cold (query plan cache cleared before every run); we report
the trimmed mean (drop fastest + slowest, average the rest) and also keep the median
and per-cell raw runtimes — so transforms retain their runtime even when Native times out.

Graph source: gMark (topology from a single-type financial schema; density D set
via the schema out-distribution -> out-degree D, so E = D*|N|; amounts ~ U[1,1000]).
"""
import argparse
import csv
import glob
import multiprocessing
import os
import random
import statistics
import subprocess
import time
from collections import defaultdict

from neo4j import GraphDatabase, basic_auth
from neo4j.exceptions import Neo4jError, DriverError

# ---------------- config (override via environment) ----------------
URI  = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
USER = os.environ.get("NEO4J_USER", "neo4j")
PASS = os.environ.get("NEO4J_PASS", "neo4j")
DB   = os.environ.get("NEO4J_DB", "neo4j")
TIMEOUT = 60          # seconds, per build stage and per query
BUILD_BUDGET = 1800   # seconds, generous wall-clock backstop for a whole build (not the per-stage cap)
RUNS = 10             # measured runs per query
TRIM = 1              # drop the TRIM fastest and TRIM slowest, then average (trimmed mean)
BATCH = 50000         # rows per write transaction

N_VALUES = [100, 1000, 10000, 100000, 1000000]
D_VALUES = [1.0, 5.0, 10.0]
K_VALUES = [2, 4, 8, 16, 32, 64, 128, 256, 512, 1024, "unbounded"]
AMOUNT_MIN, AMOUNT_MAX = 1, 1000

# the single query type: strictly-increasing amounts along the path
CONSTRAINTS = {"mono": "<"}

GMARK_DIR = os.environ.get("GMARK_DIR") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "gmark")   # bundled in-repo (self-contained)

TRANSFERS_XML = """<generator>
  <graph><nodes>0</nodes></graph>
  <predicates><size>1</size><alias symbol="0">transfer</alias></predicates>
  <types><size>1</size><alias type="0">Account</alias></types>
  <schema>
    <source type="0">
      <target type="0" symbol="0" multiplicity="*">
        <indistribution type="uniform"><min>{d}</min><max>{d}</max></indistribution>
        <outdistribution type="uniform"><min>{d}</min><max>{d}</max></outdistribution>
      </target>
    </source>
  </schema>
  <workload id="0" size="0"/>
</generator>"""


# ---------------- gMark graph source ----------------
def generate_edges(n_nodes, density, seed=42):
    """Generate via gMark: out-degree = round(density) -> E = density*N. Amounts ~ U[1,1000]."""
    src = os.path.join(GMARK_DIR, "src")
    play = os.path.join(GMARK_DIR, "demo", "play", "play-graph.txt")
    schema = os.path.join(GMARK_DIR, "use-cases", "transfers.xml")
    with open(schema, "w") as f:
        f.write(TRANSFERS_XML.format(d=max(1, round(density))))
    for old in glob.glob(play + "*"):
        os.remove(old)
    subprocess.run(["./test", "-c", "../use-cases/transfers.xml",
                    "-g", "../demo/play/play-graph.txt",
                    "-w", "../demo/play/play-workload.xml",
                    "-r", "../demo/play", "-n", str(n_nodes)],
                   cwd=src, check=True, capture_output=True)
    rng = random.Random(seed * 1_000_003 + n_nodes * 31 + int(density * 10))
    edges = []
    for gf in sorted(glob.glob(play + "*")):
        with open(gf) as fin:
            for line in fin:
                parts = line.split()
                if len(parts) == 3:
                    edges.append((int(parts[0]), int(parts[2]),
                                  rng.randint(AMOUNT_MIN, AMOUNT_MAX)))
    return edges


# ---------------- ground truth (local DP) ----------------
def dp_counts(edges, op, kmax):
    cmp = lambda a, b: b > a                       # strictly increasing
    out = {}
    for i, (u, v, a) in enumerate(edges):
        out.setdefault(u, []).append(i)
    counts = {1: len(edges)}
    dp = {i: 1 for i in range(len(edges))}
    for k in range(2, kmax + 1):
        ndp = {}
        for i, (u, v, a) in enumerate(edges):
            c = dp.get(i, 0)
            if not c:
                continue
            for j in out.get(v, []):
                if cmp(a, edges[j][2]):
                    ndp[j] = ndp.get(j, 0) + c
        dp = ndp
        counts[k] = sum(dp.values())
    return counts


# ---------------- timeout-aware execution ----------------
class TimedOut(Exception):
    pass


def _is_timeout(e):
    s = str(e).lower()
    return "timed out" in s or "timeout" in s or "termination" in s


def write_stage(session, cypher, params=None, budget=TIMEOUT):
    # Any engine/driver error during a build stage (timeout, OOM, server death) => failed.
    t0 = time.perf_counter()
    try:
        session.run(cypher, params or {}, timeout=budget).consume()
    except (Neo4jError, DriverError):
        raise TimedOut()
    if time.perf_counter() - t0 > budget:
        raise TimedOut()


# ---------------- builders (batched) ----------------
def reset_db(session):
    session.run("MATCH (n) CALL (n) { DETACH DELETE n } IN TRANSACTIONS OF 10000 ROWS",
                timeout=TIMEOUT).consume()


def _accounts_and_rows(edges, with_eid=False):
    nodes = sorted({x for u, v, _ in edges for x in (u, v)})
    if with_eid:
        rows = [{"s": u, "t": v, "a": a, "eid": i} for i, (u, v, a) in enumerate(edges)]
    else:
        rows = [{"s": u, "t": v, "a": a} for u, v, a in edges]
    return nodes, rows


def build_native(session, edges):
    t0 = time.perf_counter()
    nodes, rows = _accounts_and_rows(edges)
    # index Account(id) so the per-edge MATCH below is a point lookup, not a full scan.
    # Without it the edge-load is O(N*E) and blows up at large N (Leveled avoids this via
    # its ls_sid constraint; Native/EAN previously relied on an incidental persisted index).
    write_stage(session, "CREATE CONSTRAINT acc_id IF NOT EXISTS "
                "FOR (a:Account) REQUIRE a.id IS UNIQUE")
    write_stage(session, "UNWIND $ids AS i CREATE (:Account {id:i})", {"ids": nodes})
    for i in range(0, len(rows), BATCH):
        write_stage(session,
            "UNWIND $rows AS r MATCH (u:Account{id:r.s}),(v:Account{id:r.t}) "
            "CREATE (u)-[:TRANSFER{amount:r.a}]->(v)", {"rows": rows[i:i + BATCH]})
    return time.perf_counter() - t0


def build_ean(session, edges):
    t0 = time.perf_counter()
    nodes, rows = _accounts_and_rows(edges, with_eid=True)
    # index EAN_Account(id) so the per-edge MATCH is a point lookup (see build_native).
    write_stage(session, "CREATE CONSTRAINT ean_acc_id IF NOT EXISTS "
                "FOR (a:EAN_Account) REQUIRE a.id IS UNIQUE")
    write_stage(session, "UNWIND $ids AS i CREATE (:EAN_Account {id:i})", {"ids": nodes})
    for i in range(0, len(rows), BATCH):
        write_stage(session,
            "UNWIND $rows AS r MATCH (u:EAN_Account{id:r.s}),(v:EAN_Account{id:r.t}) "
            "CREATE (u)-[:OUT]->(e:EAN_Event{id:r.eid,amount:r.a})-[:IN_]->(v)",
            {"rows": rows[i:i + BATCH]})
    return time.perf_counter() - t0


def build_leveled(session, edges, lift_op):
    """Build Leveled graph: compute stage nodes + deduped LIFT edges in Python,
    then bulk CREATE against an indexed stage key. ~26x faster than per-edge MERGE,
    verified to produce identical query counts. lift_op is '<' (strictly increasing)."""
    t0 = time.perf_counter()
    incoming = defaultdict(set)
    nodes = set()
    for u, v, a in edges:
        incoming[v].add(a)
        nodes.add(u); nodes.add(v)

    # stage nodes: level -1 for every account + each unique incoming amount
    stage_rows = [{"sid": f"{acc}:-1", "acc": acc, "lvl": -1} for acc in nodes]
    for v, amts in incoming.items():
        for j in amts:
            stage_rows.append({"sid": f"{v}:{j}", "acc": v, "lvl": j})

    # LIFT edges (deduped): for each transfer (u,v,j), each level ell of u with ell < j
    cmp = lambda ell, j: ell < j                   # strictly increasing
    lift = set()
    for u, v, j in edges:
        for ell in ({-1} | incoming[u]):
            if cmp(ell, j):
                lift.add((f"{u}:{ell}", f"{v}:{j}"))
    lift_rows = [{"a": a, "b": b} for a, b in lift]

    write_stage(session, "CREATE CONSTRAINT ls_sid IF NOT EXISTS "
                "FOR (s:Leveled_Stage) REQUIRE s.sid IS UNIQUE")
    for i in range(0, len(stage_rows), BATCH):
        write_stage(session,
            "UNWIND $rows AS r CREATE (:Leveled_Stage {sid:r.sid, accId:r.acc, level:r.lvl})",
            {"rows": stage_rows[i:i + BATCH]})
    for i in range(0, len(lift_rows), BATCH):
        write_stage(session,
            "UNWIND $rows AS r MATCH (a:Leveled_Stage{sid:r.a}),(b:Leveled_Stage{sid:r.b}) "
            "CREATE (a)-[:LIFT]->(b)", {"rows": lift_rows[i:i + BATCH]})
    return time.perf_counter() - t0


# ---------------- queries ----------------
def q_native(k, op):
    rng = "*" if k == "unbounded" else f"*{k}..{k}"
    return (f"MATCH p = (s:Account)-[:TRANSFER{rng}]->(t:Account) "
            "WITH [r IN relationships(p) | r.amount] AS amts "
            f"WHERE ALL(i IN range(0, size(amts)-2) WHERE amts[i] {op} amts[i+1]) "
            "RETURN count(*) AS rows")


def q_ean(k, op):
    motif = ("( (n:EAN_Event)-[:IN_]->(acc:EAN_Account)-[:OUT]->(m:EAN_Event) "
             f"WHERE n.amount {op} m.amount )")
    quant = "*" if k == "unbounded" else f"{{{k-1},{k-1}}}"
    return (f"MATCH p = (s:EAN_Account)-[:OUT]->(first:EAN_Event) {motif}{quant} "
            "RETURN count(p) AS rows")


def q_leveled(k, op=None):
    rng = "*" if k == "unbounded" else f"*{k}..{k}"
    return (f"MATCH (start:Leveled_Stage {{level:-1}})-[:LIFT{rng}]->(end:Leveled_Stage) "
            "RETURN count(*) AS rows")


# ---------------- timed query: RUNS cold runs ----------------
def trimmed_mean(times):
    """Average after dropping the TRIM fastest and TRIM slowest (robust to outliers)."""
    s = sorted(times)
    if len(s) > 2 * TRIM:
        s = s[TRIM:-TRIM]
    return statistics.mean(s)


def _query_worker(conn, cypher):
    """Child process: own driver, run the query, send (elapsed_sec, count)."""
    try:
        drv = GraphDatabase.driver(URI, auth=basic_auth(USER, PASS))
        with drv.session(database=DB) as s:
            t0 = time.perf_counter()
            rec = s.run(cypher).single()
            dt = time.perf_counter() - t0
            cnt = rec[0] if rec else 0
        drv.close()
        conn.send((dt, cnt))
    except Exception as e:                  # noqa: BLE001
        conn.send(("err", str(e)[:80]))
    finally:
        conn.close()


def hard_query(cypher, budget=TIMEOUT):
    """Run a query under a HARD wall-clock cap in a separate process. Returns
    (elapsed_sec, count) or None on timeout/error. Terminating the child drops its Bolt
    connection, which forces Neo4j to abort the runaway query — unlike the driver's soft
    `timeout=`, which dense variable-length expansions can ignore (they never yield)."""
    parent, child = multiprocessing.Pipe()
    p = multiprocessing.Process(target=_query_worker, args=(child, cypher), daemon=True)
    p.start()
    child.close()
    got = parent.poll(budget)
    if got:
        try:
            res = parent.recv()
        except EOFError:
            res = None
        p.join(3)
        if isinstance(res, tuple) and len(res) == 2 and res[0] != "err":
            return res
        return None
    p.terminate()                            # hard timeout -> kill the query
    p.join(3)
    return None


def _build_worker(conn, approach, n, d, lift_op):
    """Child process: regenerate the same graph, reset DB, build it. Sends the build
    time. Runs in its own process so a build OOM is contained (and detectable) rather
    than killing the whole run."""
    try:
        edges = generate_edges(n, d)
        drv = GraphDatabase.driver(URI, auth=basic_auth(USER, PASS))
        with drv.session(database=DB) as s:
            reset_db(s)
            if approach == "native":
                b = build_native(s, edges)
            elif approach == "ean":
                b = build_ean(s, edges)
            else:
                b = build_leveled(s, edges, lift_op)
        drv.close()
        conn.send(("ok", b))
    except MemoryError:
        conn.send(("oom",))
    except (TimedOut, Neo4jError, DriverError) as e:
        conn.send(("to", str(e)[:80]))
    except Exception as e:                    # noqa: BLE001
        conn.send(("to", str(e)[:80]))
    finally:
        conn.close()


def hard_build(approach, n, d, lift_op=None, budget=BUILD_BUDGET):
    """Build a graph in a subprocess so we control it: returns
    ('ok', build_seconds) | ('oom',) | ('to',). An OS OOM-kill of the child (exit < 0)
    is reported as OOM; a build-stage timeout / server error as T.O."""
    parent, child = multiprocessing.Pipe()
    p = multiprocessing.Process(target=_build_worker, args=(child, approach, n, d, lift_op), daemon=True)
    p.start()
    child.close()
    if parent.poll(budget):
        try:
            res = parent.recv()
        except EOFError:
            res = None
        p.join(5)
        if res and res[0] == "ok":
            return ("ok", res[1])
        if res and res[0] == "oom":
            return ("oom",)
        if res and res[0] == "to":
            return ("to",)
        # child died without sending -> killed by the OS (OOM) most likely
        return ("oom",) if (p.exitcode or 0) < 0 else ("to",)
    p.terminate()                            # exceeded the generous backstop -> treat as T.O.
    p.join(5)
    return ("to",)


def time_query(session, cypher):
    """Run the query RUNS times cold (plan cache cleared each run) under a HARD per-run cap.
    Returns (trimmed_mean_sec, count, median_sec, all_times) or (None,None,None,[]) on timeout.
    Bail on the first timeout (cost is deterministic, so it would only time out again)."""
    times, count = [], None
    for i in range(RUNS):
        try:
            session.run("CALL db.clearQueryCaches()").consume()
        except (Neo4jError, DriverError):
            pass
        if i == 0:
            # first run under a HARD wall-clock cap (catches a true hang the soft timeout misses)
            res = hard_query(cypher, TIMEOUT)
            if res is None:
                return None, None, None, []
            dt, count = res
        else:
            # run 1 proved the query is tractable; measure the rest in-process (soft cap backstop)
            try:
                t0 = time.perf_counter()
                rec = session.run(cypher, timeout=TIMEOUT).single()
                dt = time.perf_counter() - t0
            except (Neo4jError, DriverError):
                return None, None, None, []
            if dt > TIMEOUT:
                return None, None, None, []
            count = rec[0] if rec else 0
        times.append(dt)
    return trimmed_mean(times), count, statistics.median(times), times


def sweep_k(session, qfn, label=""):
    """Time qfn(k) over all K_VALUES with early-stop: once two CONSECUTIVE bounded k
    both time out, mark every remaining bounded k as T.O. without running them
    (their generate cost only grows with k). 'unbounded' is ALWAYS measured.
    Skipped cells are logged as extrapolated-T.O. for transparency."""
    out = {}
    consec_to = 0
    stopped = False
    for k in K_VALUES:
        if k == "unbounded":
            out[k] = time_query(session, qfn(k))      # never skip unbounded
            continue
        if stopped:
            out[k] = (None, None, None, [])            # extrapolated T.O.
            print(f"      [skip] {label} k={k}: extrapolated T.O. (2 consecutive timeouts)", flush=True)
            continue
        res = time_query(session, qfn(k))
        out[k] = res
        consec_to = consec_to + 1 if res[0] is None else 0
        if consec_to >= 2:
            stopped = True
    return out


# ---------------- per-config driver ----------------
def run_config(driver, n, d, approaches, constraints, validate=False):
    kmax = max(k for k in K_VALUES if isinstance(k, int))
    if validate:
        edges = generate_edges(n, d)              # only the main needs edges (for the DP oracle)
        gt = {c: dp_counts(edges, op, kmax) for c, op in constraints.items()}
    else:
        gt = {}

    # res[(approach, constraint)][k] = (avg_sec, count); build[(approach, constraint)] = sec
    res, build, oom = {}, {}, set()   # oom = (approach, constraint) pairs that ran out of memory
    broad = (TimedOut, Neo4jError, DriverError)

    def mark_failed(approach, cs):
        for c in cs:
            build[(approach, c)] = None
            res[(approach, c)] = {k: (None, None, None, []) for k in K_VALUES}

    def settle(approach, cs, r):
        """Record the outcome of hard_build(); return True if it built OK."""
        if r[0] == "ok":
            for c in cs:
                build[(approach, c)] = r[1]
            return True
        mark_failed(approach, cs)
        if r[0] == "oom":
            oom.update((approach, c) for c in cs)
            print(f"      [OOM] {approach}: out of memory building the graph", flush=True)
        return False

    with driver.session(database=DB) as s:
        # The build runs in its own subprocess (so an OOM/crash is controlled, not fatal);
        # queries run here on the resulting graph. Native (riskiest) goes last.
        if "leveled" in approaches:            # separate graph per constraint
            for c, op in constraints.items():
                lift_op = "<"                       # strictly increasing
                if settle("leveled", [c], hard_build("leveled", n, d, lift_op)):
                    try:
                        res[("leveled", c)] = sweep_k(s, lambda k: q_leveled(k), f"leveled/{c}")
                    except broad:
                        mark_failed("leveled", [c])

        if "ean" in approaches:                # one graph, all constraints
            if settle("ean", list(constraints), hard_build("ean", n, d)):
                for c, op in constraints.items():
                    try:
                        res[("ean", c)] = sweep_k(s, lambda k, op=op: q_ean(k, op), f"ean/{c}")
                    except broad:
                        mark_failed("ean", [c])

        if "native" in approaches:             # riskiest query -> last
            if settle("native", list(constraints), hard_build("native", n, d)):
                for c, op in constraints.items():
                    try:
                        res[("native", c)] = sweep_k(s, lambda k, op=op: q_native(k, op), f"native/{c}")
                    except broad:
                        mark_failed("native", [c])
        try:
            reset_db(s)
        except broad:
            pass

    if validate and {"native", "ean", "leveled"} <= set(approaches):
        # Gate: the 3 implementations must agree; mono also checked vs DP (trail semantics).
        for c in constraints:
            for k in K_VALUES:
                vals = [res[(a, c)][k][1] for a in ("native", "ean", "leveled")]
                eng = [v for v in vals if v is not None]
                if len(set(eng)) > 1:
                    print(f"    [val] {c} k={k} ENGINES DISAGREE: native/ean/leveled={vals}")
                elif c == "mono" and isinstance(k, int) and eng and eng[0] != gt[c].get(k, 0):
                    print(f"    [val] mono k={k} vs DP MISMATCH expect={gt[c].get(k,0)} got={eng[0]}")
        print("    [val] 3-way agreement checked; mono also checked vs DP")

    return res, build, oom


def speedup(nat_q, build_x, q_x):
    # ∞        : native timed out, transform succeeded   -> transform wins
    # T.O.     : transform timed out, native succeeded    -> transform loses
    # T.O.both : BOTH native and transform timed out      -> neither works
    # number   : both ran; speedup = native_q / (build + transform_q)
    transform_failed = q_x is None or build_x is None
    native_failed = nat_q is None
    if transform_failed and native_failed:
        return "T.O.both"
    if transform_failed:
        return "T.O."
    if native_failed:
        return "∞"
    denom = build_x + q_x
    return nat_q / denom if denom > 0 else float("inf")


def fmt(x):
    return x if isinstance(x, str) else f"{x:.2f}"


def fmt2(x):
    return "T.O." if x is None else f"{x:.1f}"


# ---------------- main ----------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--nodes", type=int, nargs="+", default=N_VALUES)
    ap.add_argument("--density", type=float, nargs="+", default=D_VALUES)
    ap.add_argument("--approaches", nargs="+", default=["native", "ean", "leveled"],
                    choices=["native", "ean", "leveled"])
    ap.add_argument("--constraints", nargs="+", default=list(CONSTRAINTS),
                    choices=list(CONSTRAINTS))
    ap.add_argument("--validate", action="store_true")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "e1_results.csv"))
    args = ap.parse_args()

    constraints = {c: CONSTRAINTS[c] for c in args.constraints}
    report = [a for a in ("ean", "leveled") if a in args.approaches]  # rows we report
    have_native = "native" in args.approaches

    driver = GraphDatabase.driver(URI, auth=basic_auth(USER, PASS))
    kcols = [str(k) for k in K_VALUES]
    rows_csv = []
    raw_rows = []   # per (approach, k) build + query runtimes, kept even when native T.O.

    def ms(x):
        return "" if x is None else round(x * 1000, 2)

    def write_outputs(out_path, kcols, rows_csv, raw_rows):
        """Atomically (re)write the speedup + raw CSVs from everything accumulated so far.
        Called after each N (checkpoint) and once at the end, so a crash/OOM mid-density
        never loses completed N rows. Temp-file + os.replace => readers never see a
        half-written file."""
        tmp = out_path + ".tmp"
        with open(tmp, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["query", "density", "nodes", "approach", "build_ms"] + kcols)
            for r in rows_csv:
                w.writerow([r["query"], r["density"], r["nodes"], r["approach"], r["build_ms"]]
                           + [r[k] for k in kcols])
        os.replace(tmp, out_path)

        raw_path = out_path.replace(".csv", "_raw.csv")
        rtmp = raw_path + ".tmp"
        with open(rtmp, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["query", "density", "nodes", "approach", "k", "build_ms",
                        "query_trimmed_mean_ms", "query_median_ms", "count", "status", "runs_ms"])
            w.writerows(raw_rows)
        os.replace(rtmp, raw_path)
        return raw_path

    for d in args.density:
        for n in args.nodes:
            print(f"\n=== N={n}  D={d}  (E~{round(d*n)}) ===", flush=True)
            t0 = time.perf_counter()
            res, build, oom = run_config(driver, n, d, args.approaches, constraints, validate=args.validate)
            print("  builds(s): " + " ".join(
                f"{a}/{c}={'OOM' if (a,c) in oom else fmt2(build.get((a, c)))}"
                for a in args.approaches for c in constraints)
                + f" | wall {time.perf_counter()-t0:.0f}s", flush=True)
            for c in constraints:
                for approach in report:
                    line = {"query": c, "density": d, "nodes": n, "approach": approach,
                            "build_ms": "OOM" if (approach, c) in oom else ms(build.get((approach, c)))}
                    build_failed = build.get((approach, c)) is None   # build/materialize phase failed
                    for k in K_VALUES:
                        qx = res[(approach, c)][k][0]
                        nat_q = res[("native", c)][k][0] if have_native else None
                        # transform outcome code (names the failing PHASE: b=build/transformation, q=query)
                        if qx is not None:
                            tcode = "ok"
                        elif build_failed:
                            tcode = "bOOM" if (approach, c) in oom else "bTO"
                        else:
                            tcode = "qTO"                          # built fine, the query timed out
                        # native has no build phase -> ok / OOM / TO
                        ncode = ("ok" if nat_q is not None else
                                 ("OOM" if ("native", c) in oom else "TO")) if have_native else "ok"
                        if tcode == "ok" and ncode == "ok":
                            denom = (build.get((approach, c)) or 0) + qx
                            line[str(k)] = f"{nat_q/denom:.2f}" if denom > 0 else "inf"
                        elif tcode == "ok":
                            line[str(k)] = "∞"                     # native failed, transform won
                        elif ncode == "ok":
                            line[str(k)] = tcode                   # transform failed, native fine
                        else:                                      # both failed -> transform+native
                            line[str(k)] = f"{tcode}+{ncode}"      # e.g. qTO+TO, bTO+TO, bOOM+TO
                    rows_csv.append(line)
                # raw runtimes for EVERY approach (incl native), every k -> kept at ∞ cells
                for approach in args.approaches:
                    bsec = build.get((approach, c))
                    is_oom = (approach, c) in oom
                    for k in K_VALUES:
                        qmean, cnt, qmed, times = res[(approach, c)][k]
                        # keep ALL individual run times (ms, ;-separated) for future re-analysis
                        runs_ms = ";".join(f"{t*1000:.3f}" for t in (times or []))
                        status = "ok" if qmean is not None else ("OOM" if is_oom else "T.O.")
                        raw_rows.append([c, d, n, approach, str(k), "OOM" if is_oom else ms(bsec),
                                         ms(qmean), ms(qmed), "" if cnt is None else cnt,
                                         status, runs_ms])
            # checkpoint: persist everything completed so far (atomic) before moving to the
            # next N, so a crash/OOM never loses finished rows and the dashboard can pick up
            # partial results.
            write_outputs(args.out, kcols, rows_csv, raw_rows)
            print(f"  [checkpoint] wrote results through N={n} D={d}", flush=True)

    raw_path = write_outputs(args.out, kcols, rows_csv, raw_rows)

    for c in constraints:
        for approach in report:
            print(f"\n{'='*120}\nSPEEDUP vs Native — {approach.upper()} — Q_{c}  "
                  f"(number=speedup; ∞=native failed & transform won; T.O./OOM=transform timed out / OOM "
                  f"(native fine); X+Y=BOTH failed e.g. TO+OOM. Exact per-approach status in *_raw.csv)\n{'='*120}")
            hdr = f"{'D':>5} {'N':>9} {'build_ms':>9} | " + " ".join(f"{k:>7}" for k in kcols)
            print(hdr + "\n" + "-" * len(hdr))
            for r in rows_csv:
                if r["query"] == c and r["approach"] == approach:
                    print(f"{r['density']:>5} {r['nodes']:>9} {r['build_ms']:>9} | "
                          + " ".join(f"{r[k]:>7}" for k in kcols))
    print(f"\nspeedup CSV : {args.out}\nraw CSV     : {raw_path}")
    driver.close()


if __name__ == "__main__":
    main()
