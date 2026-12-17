"""
Live smoke test for the job source adapters. Run it on a machine with internet access:

    python -m jobflow.sources.check               # every source
    python -m jobflow.sources.check remotive      # one source

It makes one small request per source (two for Arbeitnow, to test its visa filter),
prints what came back, and exits with 1 if a source returns no usable jobs.
The output holds no secrets, so it is safe to paste into a chat.
"""

import copy
import json
import sys
from collections import Counter
from typing import Any, Dict, List

import httpx

from . import SOURCES
from .base import make_client
from .filters import filter_jobs, load_configs


def check_source(client: httpx.Client, name: str, config: Dict[str, Any]) -> bool:
    cfg = copy.deepcopy(config)
    opts = cfg.setdefault("source_options", {}).setdefault(name, {})
    opts.update({"pages": 1, "delay": 0})
    if opts.get("queries"):
        opts["queries"] = opts["queries"][:1]

    print(f"\n=== {name} ===")
    try:
        jobs = SOURCES[name](client).fetch(cfg)
    except Exception as e:
        print(f"FAILED: {type(e).__name__}: {e}")
        return False

    total = len(jobs)
    with_description = sum(1 for j in jobs if len(j["job_description"]) >= 200)
    print(f"jobs returned: {total}")
    print(f"with a description of 200+ characters: {with_description}")
    print(f"with a salary: {sum(1 for j in jobs if j['salary_min'])}")
    print(f"pass the title and location filters: {len(filter_jobs(jobs, cfg))}")
    if jobs:
        print("fields in the first raw item:", sorted(json.loads(jobs[0]["raw_data"])))
        print("sample titles:", [j["job_title"] for j in jobs[:3]])
        if any(j["_location_restrictions"] for j in jobs):
            places = Counter(", ".join(j["_location_restrictions"]) or "(none)" for j in jobs)
            print("location restrictions, top 5:", places.most_common(5))

    if name == "arbeitnow":
        plain = copy.deepcopy(cfg)
        plain["source_options"]["arbeitnow"]["visa_sponsorship"] = False
        try:
            everything = SOURCES[name](client).fetch(plain)
            same = {j["application_url"] for j in everything} == {j["application_url"] for j in jobs}
            print(f"first page without the visa filter: {len(everything)} jobs "
                  f"(identical to the filtered page: {same} - True means the filter did nothing)")
        except Exception as e:
            print(f"unfiltered request FAILED: {type(e).__name__}: {e}")

    return total > 0 and with_description >= 0.8 * total


def main(argv: List[str]) -> int:
    names = argv or list(SOURCES)
    unknown = [n for n in names if n not in SOURCES]
    if unknown:
        print(f"Unknown source(s): {', '.join(unknown)}. Available: {', '.join(SOURCES)}")
        return 2

    configs = load_configs()
    ok = True
    with make_client() as client:
        for name in names:
            config = next((c for c in configs.values() if name in c["sources"]), None)
            if config is None:
                print(f"\n=== {name} ===\nnot listed in any country config")
                ok = False
                continue
            ok = check_source(client, name, config) and ok
    print("\nALL OK" if ok else "\nSOME CHECKS FAILED - send this output back")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
