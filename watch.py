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

    return st in (200, 201)


def submit(t):
    sid = t["id"]
    say("SUBMIT " + sid)
    proof = open(t["proof"], encoding="utf-8").read()

    # Fail closed: re-check all known competing PRs and the upstream proof
    # immediately before creating any objects. A failed request is not proof
    # that a claim is free.
    for pr in t["prs"]:
        check, data = req("GET", f"/repos/{UP}/pulls/{pr}")
        if check != 200:
            say(f"preflight inconclusive: PR {pr} fetch {check}; refusing submission")
            return False
        if data.get("state") == "open":
            say(f"preflight: competing PR #{pr} is still open; refusing submission")
            return False
    check, existing = req("GET", f"/repos/{UP}/contents/proofs/{t['id']}.lean")
    if check == 200:
        say("preflight: proof already exists on upstream main: " + sid)
        return False
    if check != 404:
        say(f"preflight inconclusive: upstream proof check {check}; refusing submission")
        return False
    q = urllib.parse.quote(f'repo:{UP} is:pr is:open "{sid}"')
    check, search = req("GET", "https://api.github.com/search/issues?q=" + q + "&per_page=5")
    if check != 200:
        say(f"preflight inconclusive: open-PR search {check}; refusing submission")
        return False
    if (search.get("total_count") or 0) > 0:
        say("preflight: matching open PR exists; refusing submission")
        return False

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
        # Never open a PR from a stale branch after a failed ref creation.
        get_st, current = req("GET", f"/repos/{FORK}/git/ref/heads/{branch}")
        if get_st != 200:
            say(f"branch creation/update inconclusive ({st}); ref lookup {get_st}; refusing PR")
            return False
        patch_st, patched = req("PATCH", f"/repos/{FORK}/git/refs/heads/{branch}", {"sha": csha, "force": False})
        if patch_st not in (200, 201):
            say(f"branch update failed {patch_st} {str(patched)[:300]}; refusing PR")
            return False

    # Last-moment guard closes most of the race window between the first
    # preflight and PR creation. Search/API errors must stop the submission.
    check, search = req("GET", "https://api.github.com/search/issues?q=" + q + "&per_page=5")
    if check != 200:
        say(f"final open-PR search inconclusive ({check}); branch left for inspection, no PR opened")
        return False
    if (search.get("total_count") or 0) > 0:
        say("final check: matching open PR appeared; no PR opened")
        return False
    check, existing = req("GET", f"/repos/{UP}/contents/proofs/{sid}.lean")
    if check == 200:
        say("final check: proof reached upstream main; no PR opened")
        return False
    if check != 404:
        say(f"final proof check inconclusive ({check}); no PR opened")
        return False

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
        q = urllib.parse.quote(f'repo:{UP} is:pr is:open "{t["id"]}"')
        st, sr = req("GET", "https://api.github.com/search/issues?q=" + q + "&per_page=5")
        if st != 200:
            say(f"claim search inconclusive ({st}); refusing automatic submission for {t['id']}")
            continue
        if (sr.get("total_count") or 0) > 0:
            say("claimed again: " + str([i.get("number") for i in sr.get("items", [])]))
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
    seen = set(state.get("seen", []))
    cands = []
    new_shas = []
    commits = []
    page = 1
    # Read every page in the time window; do not silently drop work after 100.
    while True:
        st, batch = req(
            "GET",
            f"/repos/{UP}/commits?path=reductions&since={urllib.parse.quote(since)}&per_page=100&page={page}"
        )
        if st != 200 or not isinstance(batch, list):
            say(f"commit scan inconclusive on page {page}: HTTP {st}; state not advanced")
            return 1
        commits.extend(batch)
        if len(batch) < 100:
            break
        page += 1
        if page > 100:
            say("commit scan safety limit reached; state not advanced")
            return 1

    for c in commits:
        if c["sha"] in seen:
            continue
        new_shas.append(c["sha"])
        st2, detail = req("GET", f"/repos/{UP}/commits/{c['sha']}")
        if st2 != 200 or not isinstance(detail, dict):
            say(f"commit detail inconclusive for {c['sha'][:10]}: HTTP {st2}; state not advanced")
            return 1
        for f in detail.get("files", []) or []:
            fn = f.get("filename", "")
            if not (fn.startswith("reductions/") and fn.endswith(".lean")):
                continue
            code, raw = req("GET", f"/repos/{UP}/contents/{urllib.parse.quote(fn)}?ref={c['sha']}", raw=True)
            if code != 200 or not isinstance(raw, str) or len(raw) < 10:
                say(f"file read inconclusive for {fn} at {c['sha'][:10]}: HTTP {code}; state not advanced")
                return 1
            base = os.path.basename(fn)[:-5]
            for sid, t in extract_h(raw, base):
                if interesting(t):
                    cands.append({"id": sid, "text": t[:400], "commit": c["sha"], "msg": c["commit"]["message"].splitlines()[0][:100]})

    say(f"new commits: {len(new_shas)}; candidates: {len(cands)}")
    if cands:
        body = "\n\n".join(f"**{x['id']}** (commit {x['commit'][:10]} {x['msg']})\n{x['text']}" for x in cands[:40])
        if not issue(f"LTS candidate steps {state['last_run']}", body):
            say("candidate issue creation failed; state not advanced so candidates will be retried")
            return 1

    # Persist only after the full scan succeeds and the report call is attempted.
    if commits:
        newest = max(c["commit"]["committer"]["date"] for c in commits)
        if newest > since:
            state["since"] = newest
    state["seen"] = (state.get("seen", []) + new_shas)[-300:]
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
