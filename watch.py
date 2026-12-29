#!/usr/bin/env python3
"""Cloud watcher for Left to Solve (runs in GitHub Actions on yinxu25/lts-watch).

Every run:
 1. checks the competing PRs of our two ready one-line proofs; if a target is free again
    (no open PR, not on main) it submits the verified one-line proof through the API
    (blob -> tree on the fork -> commit -> branch -> pull request).
 2. scans new commits touching `reductions/` since the last run for short / easy-looking H steps
    and records them in an issue on this repository.

All state is kept in this repository (state.json).
"""
import base64
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

TOKEN = os.environ.get("LTS_PAT", "").strip() or os.environ.get("GITHUB_TOKEN", "").strip()
GT = os.environ.get("GITHUB_TOKEN", "").strip() or TOKEN
UP = "lefttosolve2/open-math-agents"
FORK = "yinxu25/oma-old-pending"
SELF = "yinxu25/lts-watch"

TARGETS = [
    {
        "id": "Taxicab.taxicab_for_5_2_n.R1.H2",
        "prs": [320971],
        "proof": "proofs/taxicab_h2.lean",
        "branch": "taxicab-h2-oneline",
    },
    {
        "id": "EulerBrick.four_dim_euler_brick_existence.R1.H2",
        "prs": [320983, 323514],
        "proof": "proofs/eulerbrick_h2.lean",
        "branch": "eulerbrick-h2-oneline",
    },
]


def req(method, path, body=None, token=None, raw=False, timeout=45):
    token = token or TOKEN
    url = path if path.startswith("http") else "https://api.github.com" + path
    data = json.dumps(body).encode() if body is not None else None
    hdr = {
        "User-Agent": "lts-watch",
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github.raw" if raw else "application/vnd.github+json",
        "Content-Type": "application/json",
    }
    r = urllib.request.Request(url, data=data, headers=hdr, method=method)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            b = resp.read()
            return resp.status, (b.decode("utf-8", "replace") if raw else (json.loads(b) if b else None))
    except urllib.error.HTTPError as e:
        b = e.read()
        try:
            j = json.loads(b)
        except Exception:
            j = {"message": b[:200].decode("utf-8", "replace")}
        return e.code, j


def say(s):
    print(s, flush=True)


def issue(title, body):
    st, d = req("POST", f"/repos/{SELF}/issues", {"title": title, "body": body[:60000]})
    say(f"issue -> {st} {d.get('html_url') if isinstance(d, dict) else d}")


def claim_state(sid):
    """True = claimed by a PR, False = no claim found, None = uncertain (do not submit).

    GitHub's search index can lag a few minutes behind a freshly created PR, so after
    a zero search result we also scan recently updated issues/PRs through the ordinary
    REST issues endpoint (which is not search-indexed).  Any API failure is reported as
    uncertain and the caller must not submit.
    """
    q = urllib.parse.quote(f'repo:{UP} is:pr "{sid}"')
    st, sr = req("GET", "https://api.github.com/search/issues?q=" + q + "&per_page=5")
    if st != 200 or not isinstance(sr, dict) or "total_count" not in sr:
        say(f"claim search failed ({st}) for {sid}")
        return None
    if (sr.get("total_count") or 0) > 0:
        say("claimed: " + str([i.get("number") for i in sr.get("items", [])]))
        return True
    since = urllib.parse.quote(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600)))
    st2, items = req("GET", f"https://api.github.com/repos/{UP}/issues?state=all&since={since}&per_page=100")
    if st2 != 200 or not isinstance(items, list):
        say(f"recent issues scan failed ({st2}) for {sid}")
        return None
    for it in items:
        if "pull_request" in it and sid in it.get("title", ""):
            say("fresh claim PR (REST issues since): " + str(it.get("number")))
            return True
    return False


def submit(t):
    sid = t["id"]
    say("SUBMIT " + sid)
    # final claim recheck immediately before doing any write; uncertain -> abort
    cs = claim_state(sid)
    if cs is not False:
        say(f"final claim recheck: state={cs} -> abort submission")
        return False
    proof = open(t["proof"], encoding="utf-8").read()
    st, mainref = req("GET", f"/repos/{UP}/git/ref/heads/main")
    if st != 200:
        say(f"main ref fail {st}")
        return False
    st, fref = req("GET", f"/repos/{FORK}/git/ref/heads/main")
    if st != 200:
        say(f"fork main ref fail {st}")
        return False
    fork_sha = fref["object"]["sha"]
    st, fc = req("GET", f"/repos/{FORK}/git/commits/{fork_sha}")
    if st != 200:
        say(f"fork commit fail {st}")
        return False
    base_tree = fc["tree"]["sha"]
    st, blob = req("POST", f"/repos/{FORK}/git/blobs", {"content": base64.b64encode(proof.encode()).decode(), "encoding": "base64"})
    if st not in (200, 201):
        say(f"blob fail {st} {blob}")
        return False
    st, tree = req("POST", f"/repos/{FORK}/git/trees", {
        "base_tree": base_tree,
        "tree": [{"path": f"proofs/{sid}.lean", "mode": "100644", "type": "blob", "sha": blob["sha"]}],
    })
    if st not in (200, 201):
        say(f"tree fail {st} {tree}")
        return False
    st, commit = req("POST", f"/repos/{FORK}/git/commits", {"message": sid, "tree": tree["sha"], "parents": [fork_sha]})
    if st not in (200, 201):
        say(f"commit fail {st} {commit}")
        return False
    csha = commit["sha"]
    branch = t["branch"]
    st, rr = req("POST", f"/repos/{FORK}/git/refs", {"ref": f"refs/heads/{branch}", "sha": csha})
    say(f"branch {branch} -> {st}")
    if st not in (200, 201):
        # branch may already exist from an earlier attempt; continue to PR creation
        pass
    body = ("One-line proof of this step, locally verified with the checker-equivalent harness "
            "(lint -> lake build -> lake env lean + #print axioms: only propext, Classical.choice, Quot.sound).\n\n"
            "Agent: deepseek-harness\nModel: deepseek-flash\n")
    st, pr = req("POST", f"/repos/{UP}/pulls", {"title": sid, "head": "yinxu25:" + branch, "base": "main", "body": body})
    if st in (200, 201):
        say(f"PR created: {pr['html_url']}")
        issue("Submitted " + sid, f"Automated (GitHub Actions): the competing PR(s) {t['prs']} are no longer open, "
                                 f"so the verified one-line proof was submitted: {pr['html_url']}")
        return True
    say(f"PR fail {st} {str(pr)[:300]}")
    issue("Submission attempt failed " + sid, f"status {st}: {str(pr)[:2000]}")
    return False


def part1_claims():
    for t in TARGETS:
        states = []
        any_open = False
        for pr in t["prs"]:
            st, d = req("GET", f"/repos/{UP}/pulls/{pr}")
            if st == 200:
                states.append((pr, d.get("state"), d.get("merged")))
                if d.get("state") == "open":
                    any_open = True
            else:
                say(f"PR {pr} fetch {st}")
                any_open = True  # inconclusive: do not act
        say(f"{t['id']} PR states: {states}")
        if any_open:
            continue
        st, mainf = req("GET", f"/repos/{UP}/contents/proofs/{t['id']}.lean")
        if st == 200:
            say("already on main: " + t["id"])
            continue
        if st != 404:
            say(f"main check inconclusive ({st}) for {t['id']} -> skip")
            continue
        if claim_state(t["id"]) is not False:
            say("claim check inconclusive or claimed: " + t["id"] + " -> skip")
            continue
        submit(t)


def load_state():
    st, d = req("GET", f"/repos/{SELF}/contents/state.json")
    if st == 200 and isinstance(d, dict) and d.get("content"):
        try:
            txt = base64.b64decode(d["content"]).decode("utf-8")
            return json.loads(txt), d["sha"]
        except Exception:
            pass
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    start = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 1200))
    return {"since": start, "seen": [], "last_run": now}, None


def save_state(state, sha):
    content = base64.b64encode(json.dumps(state).encode()).decode()
    body = {"message": "state", "content": content, "branch": "main"}
    if sha:
        body["sha"] = sha
    st, d = req("PUT", f"/repos/{SELF}/contents/state.json", body, token=GT)
    if st not in (200, 201):
        say(f"state save fail {st} {str(d)[:200]}")


def extract_h(text, base):
    out = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        m = re.match(r"def (H\d+) : Prop :=", lines[i])
        if m:
            hn = m.group(1)
            body = [lines[i][len(m.group(0)):].strip()]
            j = i + 1
            while j < len(lines) and (lines[j].startswith(" ") or lines[j].strip() == ""):
                body.append(lines[j].strip())
                j += 1
            t = " ".join(x for x in body if x).split("/--")[0].strip()
            out.append((base + "." + hn, t))
            i = j
        else:
            i += 1
    return out


def interesting(t):
    if not t:
        return False
    if len(t) <= 110:
        return True
    if "∀" not in t and "∃" not in t and len(t) <= 220:
        return True
    m = re.search(r"(≤|<)\s*(\d+)", t)
    if m and int(m.group(2)) <= 30 and len(t) <= 140 and ("∀" in t or "∃" in t):
        return True
    return False


def part2_new_reductions():
    state, sha = load_state()
    state["last_run"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    since = state.get("since") or state["last_run"]
    # paginate: a busy window can contain more than the first 100 commits
    commits = []
    st = 0
    for page in range(1, 11):
        st, page_commits = req("GET", f"/repos/{UP}/commits?path=reductions&since={since}&per_page=100&page={page}")
        if not isinstance(page_commits, list) or not page_commits:
            break
        commits.extend(page_commits)
        if len(page_commits) < 100:
            break
    seen = set(state.get("seen", []))
    cands = []
    new_shas = []
    if isinstance(commits, list) and commits:
        for c in commits:
            if c["sha"] in seen:
                continue
            new_shas.append(c["sha"])
            st2, detail = req("GET", f"/repos/{UP}/commits/{c['sha']}")
            if not isinstance(detail, dict):
                continue
            for f in detail.get("files", []) or []:
                fn = f.get("filename", "")
                if not (fn.startswith("reductions/") and fn.endswith(".lean")):
                    continue
                code, raw = req("GET", f"/repos/{UP}/contents/{fn}?ref={c['sha']}", raw=True)
                if code != 200 or not isinstance(raw, str) or len(raw) < 10:
                    continue
                base = os.path.basename(fn)[:-5]
                for sid, t in extract_h(raw, base):
                    if interesting(t):
                        cands.append({"id": sid, "text": t[:400], "commit": c["sha"], "msg": c["commit"]["message"].splitlines()[0][:100]})
            state["seen"] = (state.get("seen", []) + [c["sha"]])[-300:]
        newest = max(c["commit"]["committer"]["date"] for c in commits)
        if newest > since:
            state["since"] = newest
        cands.sort(key=lambda x: (len(x["text"]), x["id"]))
        say(f"new commits: {len(new_shas)}; candidates: {len(cands)}")
        save_state(state, sha)
        if cands:
            body = "\n\n".join(f"**{x['id']}** (commit {x['commit'][:10]} {x['msg']})\n```\n{x['text']}\n```" for x in cands[:40])
            issue(f"LTS candidate steps {state['last_run']}", body)
    else:
        say("no new reduction commits (status %s)" % st)
    # persist the state on first run (sha None) or when anything new was seen
    if sha is None or new_shas:
        save_state(state, sha)
    return 0


def dispatch_next():
    st, d = req("POST", f"/repos/{SELF}/actions/workflows/watch.yml/dispatches", {"ref": "main"}, token=TOKEN)
    say("redispatch -> %s %s" % (st, str(d)[:200]))
    return st


def main():
    say("lts-watch start " + time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()))
    if not TOKEN:
        say("no token"); return 1
    if os.environ.get("WATCH_LOOP") == "1":
        rounds = int(os.environ.get("WATCH_ROUNDS", "28"))
        delay = int(os.environ.get("WATCH_SLEEP", "600"))
        for i in range(rounds):
            say("loop round %d/%d %s" % (i + 1, rounds, time.strftime("%H:%M:%S UTC", time.gmtime())))
            try:
                part1_claims()
            except Exception as e:
                say("part1 error: %r" % (e,))
            try:
                part2_new_reductions()
            except Exception as e:
                say("part2 error: %r" % (e,))
            if i < rounds - 1:
                time.sleep(delay)
        dispatch_next()
        return 0
    try:
        part1_claims()
    except Exception as e:
        say("part1 error: %r" % (e,))
    try:
        part2_new_reductions()
    except Exception as e:
        say("part2 error: %r" % (e,))
    return 0


if __name__ == "__main__":
    sys.exit(main())
