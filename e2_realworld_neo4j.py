#!/usr/bin/env python3
"""SIGMOD'27 E2 — Real-world data (Neo4j only).

Same break-even study as E1, but on real graphs instead of gMark synthetic:
  Bitcoin Alpha (~3.8k nodes / ~24k edges) and Bitcoin OTC (~5.9k / ~36k),
  the signed trust-rating networks from Kumar et al. 2016 (SNAP). The edge
  *rating* (an integer in [-10, +10]) is the amount the constraint orders on.

Query type (Q_mono): REACHABILITY under a strictly-increasing edge constraint —
"how many distinct (source, target) account pairs are joined by a strictly-increasing
path of length 1..k?". This is reachability (count distinct reachable targets),
NOT E1's exact-length path COUNT: real Bitcoin has only ~20 distinct rating
values but is dense, so the number of increasing *paths* explodes (counting them times
out for every approach, including Leveled). Reachability with `*1..k` + count(DISTINCT)
lets Neo4j prune the var-length expansion (it stops at already-seen endpoints) — which
is exactly the Leveled transform's structural advantage.

Approaches:
  Native  : per source, (s)-[:TRANSFER*1..k]->(t) + WHERE consecutive amounts increase,
            count DISTINCT reachable t (generate-then-filter baseline)
  EAN     : per source, quantified Account-Event-Account motif landing on an account,
            count DISTINCT reachable t
  Leveled : per start stage, (start)-[:LIFT*1..k]->(x), sum count(DISTINCT x.accId)
            (the constraint is structural, so this is pure pruned reachability)

Metric = Speedup vs Native query latency:
    Speedup_X = Latency_native_query / (BuildTime_X + Latency_X_query)
Native pays no build (it queries the input graph directly), matching the paper.

⚠️ RUN UNDER caffeinate. Timeouts are wall-clock but the runtime timer pauses during
sleep, so if the machine sleeps mid-query it is falsely killed at the 60s cap (spurious
T.O.). Wrap every run:  python3 e2_realworld_neo4j.py ... & RUN=$!; caffeinate -dimsu -w
"$RUN"; wait "$RUN"  — and keep the lid open + on AC. See README.

Timeouts: 60s per build stage and per query. Each query runs 10 times cold
(query plan cache cleared before every run); we report the trimmed mean (drop
fastest + slowest, average the rest) and also keep the median and per-cell raw
runtimes — so transforms retain their runtime even when Native times out.

This runner reuses E1's build/query/timing/validation machinery verbatim; the only
real differences are (1) the graph source (download + parse SNAP instead of gMark),
(2) the Leveled start-sentinel moves below the minimum amount because real ratings
are negative-inclusive (E1's `-1` sentinel would collide with a genuine -1 rating),
and (3) the grid is over datasets instead of N x density. One speedup CSV +
one *_raw.csv per dataset (e2_neo4j_<dataset>.csv).
"""
import argparse
import csv
import gzip
import io
import multiprocessing
import os
import statistics
import ssl
import tempfile
import time
import urllib.request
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

K_VALUES = [2, 4, 8, 16, 32, 64, 128, 256, 512, 1024, "unbounded"]

# Leveled start-sentinel: a level strictly below any real amount. Bitcoin ratings
# are in [-10, +10], so -100 is always < every rating (E1 used -1, valid only
# because gMark amounts were in [1, 1000]).
START_LEVEL = -100

# E2 is scoped to Q_mono (strictly increasing). op per query type:
# (native/EAN comparison, leveled LIFT condition).
CONSTRAINTS = {"mono": "<"}

# Real datasets: signed Bitcoin trust networks (Kumar et al. 2016, SNAP).
# CSV columns: SOURCE, TARGET, RATING(-10..+10), TIME.
DATASETS = {
    "alpha": "https://snap.stanford.edu/data/soc-sign-bitcoinalpha.csv.gz",
    "otc":   "https://snap.stanford.edu/data/soc-sign-bitcoinotc.csv.gz",
    # CollegeMsg: the ordered value is the message's calendar day (unix time // 86400)
    "collegemsg": "https://snap.stanford.edu/data/CollegeMsg.txt.gz",
}
CACHE_DIR = os.environ.get("BITCOIN_CACHE",
                           os.path.join(tempfile.gettempdir(), "sigmod27_bitcoin"))


# ---------------- real-world graph source ----------------
def load_bitcoin(dataset):
    """Download (and cache) a SNAP Bitcoin signed network, return edges as
    (src, dst, rating) with rating the integer trust score. Node ids are the
    dataset's own integer ids (kept as-is; builders/oracle key on them directly)."""
    url = DATASETS[dataset]
    os.makedirs(CACHE_DIR, exist_ok=True)
    cache = os.path.join(CACHE_DIR, f"bitcoin_{dataset}.csv.gz")
    if not os.path.exists(cache):
        try:
            with urllib.request.urlopen(url) as resp:
                data = resp.read()
        except urllib.error.URLError as e:
            # Some networks (corporate proxies / sandboxes) inject a self-signed cert
            # into the TLS chain. The dataset is public and integrity-non-critical, so
            # retry once with verification disabled rather than failing the whole run.
            if not isinstance(getattr(e, "reason", None), ssl.SSLError):
                raise
            print(f"[warn] TLS verification failed for {url}; retrying unverified.", flush=True)
            ctx = ssl._create_unverified_context()
            with urllib.request.urlopen(url, context=ctx) as resp:
                data = resp.read()
        with open(cache, "wb") as f:
            f.write(data)
    edges = []
    if dataset == "collegemsg":
        # "src dst unixtime" per line; the day is the ordered value (193 distinct)
        with gzip.open(cache, "rt") as f:
            for line in f:
                if line.startswith("#") or not line.strip():
                    continue
                u, v, t = line.split()[:3]
                edges.append((int(u), int(v), int(t) // 86400))
        return edges
    with gzip.open(cache, "rt") as f:
        for row in csv.reader(f):
            if len(row) < 3 or row[0].startswith("#"):
                continue
            try:
                u, v, rating = int(row[0]), int(row[1]), int(float(row[2]))
            except ValueError:
                continue
            edges.append((u, v, rating))
    return edges


# ---------------- ground truth (local DP) ----------------
def dp_reach(edges, op, kmax):
    """Ground truth for the reachability metric: cumulative number of distinct
    (source, target) account pairs joined by a constrained path of length 1..k.

    A token (s, v, last) = "reachable from source s, currently at node v, last edge
    amount = last". Tokens are deduplicated, so the frontier is bounded by the Leveled
    graph size, and the strictly-increasing constraint kills depth quickly (only ~20
    distinct ratings). Cumulative pair set is bounded by N^2, so only run under
    --validate (it is opt-in)."""
    cmp = (lambda a, b: b > a) if op == "<" else (lambda a, b: b != a)
    out = {}
    for (u, v, a) in edges:
        out.setdefault(u, []).append((v, a))
    pairs, frontier = set(), set()
    for (u, v, a) in edges:                  # length 1
        frontier.add((u, v, a))
        pairs.add((u, v))
    counts = {1: len(pairs)}
    for k in range(2, kmax + 1):
        nf = set()
        for (s, v, la) in frontier:
            for (w, a2) in out.get(v, ()):
                if cmp(la, a2):
                    nf.add((s, w, a2))
                    pairs.add((s, w))
        frontier = nf
        counts[k] = len(pairs)
        if not frontier:                     # saturated: no longer path can add a pair
            for kk in range(k + 1, kmax + 1):
                counts[kk] = len(pairs)
            break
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
    # index Account(id) so the per-edge MATCH is a point lookup, not an O(N) scan
    # (Leveled indexes via its ls_sid constraint; Native/EAN need the same).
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
    then bulk CREATE against an indexed stage key. lift_op is '<' or '<>'.
    Stage levels are the (negative-inclusive) real amounts; START_LEVEL is the
    below-minimum start sentinel."""
    t0 = time.perf_counter()
    incoming = defaultdict(set)
    nodes = set()
    for u, v, a in edges:
        incoming[v].add(a)
        nodes.add(u); nodes.add(v)

    # stage nodes: START_LEVEL for every account + each distinct incoming amount
    stage_rows = [{"sid": f"{acc}:{START_LEVEL}", "acc": acc, "lvl": START_LEVEL} for acc in nodes]
    for v, amts in incoming.items():
        for j in amts:
            stage_rows.append({"sid": f"{v}:{j}", "acc": v, "lvl": j})

    # LIFT edges (deduped): for each transfer (u,v,j), each level ell of u with ell <op> j
    cmp = (lambda ell, j: ell < j) if lift_op == "<" else (lambda ell, j: ell != j)
    lift = set()
    for u, v, j in edges:
        for ell in ({START_LEVEL} | incoming[u]):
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


# ---------------- queries (reachability: distinct (s,t) pairs, length 1..k) ----------------
def q_native(k, op):
    rng = "*" if k == "unbounded" else f"*1..{k}"
    return ("MATCH (s:Account) "
            f"CALL (s) {{ MATCH p = (s)-[:TRANSFER{rng}]->(t:Account) "
            "WITH t, [r IN relationships(p) | r.amount] AS amts "
            f"WHERE ALL(i IN range(0, size(amts)-2) WHERE amts[i] {op} amts[i+1]) "
            "RETURN DISTINCT t } "
            "RETURN count(*) AS rows")


def q_ean(k, op):
    unit = ("(n:EAN_Event)-[:IN_]->(acc:EAN_Account)-[:OUT]->(m:EAN_Event) "
            f"WHERE n.amount {op} m.amount")
    quant = "*" if k == "unbounded" else f"{{0,{k-1}}}"
    return ("MATCH (s:EAN_Account) "
            f"CALL (s) {{ MATCH (s)-[:OUT]->(first:EAN_Event) ( {unit} ){quant} "
            "(lastE:EAN_Event)-[:IN_]->(t:EAN_Account) "
            "RETURN DISTINCT t } "
            "RETURN count(*) AS rows")


def q_leveled(k, op=None):
    rng = "*" if k == "unbounded" else f"*1..{k}"
    return (f"MATCH (start:Leveled_Stage {{level:{START_LEVEL}}}) "
            f"CALL (start) {{ MATCH (start)-[:LIFT{rng}]->(x:Leveled_Stage) "
            "RETURN count(DISTINCT x.accId) AS reach } "
            "RETURN sum(reach) AS rows")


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


def _build_worker(conn, approach, dataset, lift_op):
    """Child process: reload the same dataset, reset DB, build it. Sends the build
    time. Runs in its own process so a build OOM is contained (and detectable) rather
    than killing the whole run."""
    try:
        edges = load_bitcoin(dataset)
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


def hard_build(approach, dataset, lift_op=None, budget=BUILD_BUDGET):
    """Build a graph in a subprocess so we control it: returns
    ('ok', build_seconds) | ('oom',) | ('to',). An OS OOM-kill of the child (exit < 0)
    is reported as OOM; a build-stage timeout / server error as T.O."""
    parent, child = multiprocessing.Pipe()
    p = multiprocessing.Process(target=_build_worker, args=(child, approach, dataset, lift_op), daemon=True)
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


# ---------------- per-dataset driver ----------------
def run_config(driver, dataset, approaches, constraints, validate=False):
    kmax = max(k for k in K_VALUES if isinstance(k, int))
    if validate:
        edges = load_bitcoin(dataset)            # only the main needs edges (for the DP oracle)
        gt = {c: dp_reach(edges, op, kmax) for c, op in constraints.items()}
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
                lift_op = "<" if op == "<" else "<>"
                if settle("leveled", [c], hard_build("leveled", dataset, lift_op)):
                    try:
                        res[("leveled", c)] = sweep_k(s, lambda k: q_leveled(k), f"leveled/{c}")
                    except broad:
                        mark_failed("leveled", [c])

        if "ean" in approaches:                # one graph, all constraints
            if settle("ean", list(constraints), hard_build("ean", dataset)):
                for c, op in constraints.items():
                    try:
                        res[("ean", c)] = sweep_k(s, lambda k, op=op: q_ean(k, op), f"ean/{c}")
                    except broad:
                        mark_failed("ean", [c])

        if "native" in approaches:             # riskiest query -> last
            if settle("native", list(constraints), hard_build("native", dataset)):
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


def fmt2(x):
    return "T.O." if x is None else f"{x:.1f}"


# ---------------- main ----------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--datasets", nargs="+", default=list(DATASETS), choices=list(DATASETS))
    ap.add_argument("--approaches", nargs="+", default=["native", "ean", "leveled"],
                    choices=["native", "ean", "leveled"])
    ap.add_argument("--constraints", nargs="+", default=list(CONSTRAINTS),
                    choices=list(CONSTRAINTS))
    ap.add_argument("--validate", action="store_true")
    ap.add_argument("--out-dir", default=os.path.join(os.path.dirname(__file__), "results"))
    args = ap.parse_args()

    constraints = {c: CONSTRAINTS[c] for c in args.constraints}
    report = [a for a in ("ean", "leveled") if a in args.approaches]  # rows we report
    have_native = "native" in args.approaches

    driver = GraphDatabase.driver(URI, auth=basic_auth(USER, PASS))
    kcols = [str(k) for k in K_VALUES]
    os.makedirs(args.out_dir, exist_ok=True)

    def ms(x):
        return "" if x is None else round(x * 1000, 2)

    for dataset in args.datasets:
        edges = load_bitcoin(dataset)
        n_nodes = len({x for u, v, _ in edges for x in (u, v)})
        n_edges = len(edges)
        print(f"\n=== dataset={dataset}  (N={n_nodes}, E={n_edges}) ===", flush=True)
        t0 = time.perf_counter()
        res, build, oom = run_config(driver, dataset, args.approaches, constraints, validate=args.validate)
        print("  builds(s): " + " ".join(
            f"{a}/{c}={'OOM' if (a,c) in oom else fmt2(build.get((a, c)))}"
            for a in args.approaches for c in constraints)
            + f" | wall {time.perf_counter()-t0:.0f}s", flush=True)

        rows_csv, raw_rows = [], []
        for c in constraints:
            for approach in report:
                line = {"query": c, "approach": approach,
                        "build_ms": "OOM" if (approach, c) in oom else ms(build.get((approach, c)))}
                for k in K_VALUES:
                    qx = res[(approach, c)][k][0]
                    nat_q = res[("native", c)][k][0] if have_native else None
                    is_oom = (approach, c) in oom
                    build_failed = build.get((approach, c)) is None
                    # phase-aware transform-failure code (matches E1 vocabulary):
                    #   build (transformation) failed -> bTO / bOOM ; query failed -> qTO / qOOM
                    if qx is not None:
                        tcode = "ok"
                    elif build_failed:
                        tcode = "bOOM" if is_oom else "bTO"
                    else:
                        tcode = "qOOM" if is_oom else "qTO"
                    # native pays no build, so its failure is always a query timeout/OOM
                    ncode = ("ok" if nat_q is not None else
                             ("OOM" if ("native", c) in oom else "TO")) if have_native else "ok"
                    if tcode == "ok" and ncode == "ok":
                        denom = (build.get((approach, c)) or 0) + qx
                        line[str(k)] = f"{nat_q/denom:.2f}" if denom > 0 else "inf"
                    elif tcode == "ok":
                        line[str(k)] = "∞"                     # native failed, transform won
                    elif ncode == "ok":
                        line[str(k)] = tcode                   # transform failed, native fine (qTO/bTO/...)
                    else:                                      # both failed -> name both, native side last
                        line[str(k)] = f"{tcode}+{ncode}"      # e.g. qTO+TO / bTO+TO / qTO+OOM
                rows_csv.append(line)
            # raw runtimes for EVERY approach (incl native), every k -> kept at ∞ cells
            for approach in args.approaches:
                bsec = build.get((approach, c))
                is_oom = (approach, c) in oom
                for k in K_VALUES:
                    qmean, cnt, qmed, times = res[(approach, c)][k]
                    runs_ms = ";".join(f"{t*1000:.3f}" for t in (times or []))
                    status = "ok" if qmean is not None else ("OOM" if is_oom else "T.O.")
                    raw_rows.append([c, dataset, n_nodes, n_edges, approach, str(k),
                                     "OOM" if is_oom else ms(bsec), ms(qmean), ms(qmed),
                                     "" if cnt is None else cnt, status, runs_ms])

        sp_path = os.path.join(args.out_dir, f"e2_neo4j_{dataset}.csv")
        with open(sp_path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["query", "dataset", "nodes", "edges", "approach", "build_ms"] + kcols)
            for r in rows_csv:
                w.writerow([r["query"], dataset, n_nodes, n_edges, r["approach"], r["build_ms"]]
                           + [r[k] for k in kcols])

        raw_path = os.path.join(args.out_dir, f"e2_neo4j_{dataset}_raw.csv")
        with open(raw_path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["query", "dataset", "nodes", "edges", "approach", "k", "build_ms",
                        "query_trimmed_mean_ms", "query_median_ms", "count", "status", "runs_ms"])
            w.writerows(raw_rows)

        for c in constraints:
            for approach in report:
                print(f"\n{'='*120}\nSPEEDUP vs Native — {approach.upper()} — Q_{c} — {dataset}  "
                      f"(number=speedup; ∞=native failed & transform won; T.O./OOM=transform timed out / OOM "
                      f"(native fine); X+Y=BOTH failed e.g. TO+OOM. Exact per-approach status in *_raw.csv)\n{'='*120}")
                hdr = f"{'build_ms':>9} | " + " ".join(f"{k:>7}" for k in kcols)
                print(hdr + "\n" + "-" * len(hdr))
                for r in rows_csv:
                    if r["query"] == c and r["approach"] == approach:
                        print(f"{r['build_ms']:>9} | " + " ".join(f"{r[k]:>7}" for k in kcols))
        print(f"\nspeedup CSV : {sp_path}\nraw CSV     : {raw_path}")

    driver.close()


if __name__ == "__main__":
    main()
