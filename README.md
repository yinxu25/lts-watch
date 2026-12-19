# lts-watch

Private-turned-public watcher for Left to Solve events.

- watch.py runs every 10 minutes via GitHub Actions.
- It watches (a) the competing PRs of two locally verified one-line proof steps
  and submits the proof through the API if the target becomes free again,
  and (b) new commits touching reductions/ for short, easy-looking H steps
  (recorded as issues here).
- State is in state.json. Secrets: LTS_PAT (GitHub token of the account).
