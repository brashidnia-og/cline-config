import json,collections,statistics,sys
R=json.load(open(sys.argv[1]))
agg=collections.defaultdict(collections.Counter); n=collections.Counter(); t=collections.defaultdict(list)
for r in R:
    v=r["variant"]; n[v]+=1
    if "error" in r: agg[v]["ERROR"]+=1; continue
    t[v].append(r["time"]); agg[v]["pass_all"]+=r["pass_all"]
    for k,ok in r["grades"].items(): agg[v][k]+=ok
    if v=="skill+script": agg[v]["script ok"]+=(r.get("script_exit")==0); agg[v]["attempts total"]+=r.get("attempts",0)
for v in ("baseline","skill-manual","skill+script"):
    print(f"\n== {v} n={n[v]} median {statistics.median(t[v]) if t[v] else 0:.0f}s")
    for k,c in agg[v].items(): print(f"  {k}: {c}/{n[v]}")
for r in R:
    if r["variant"]=="skill+script" and r.get("script_exit")!=0: print("\nSCRIPT FAIL", r["task"], r["run"], r.get("script_err"))
