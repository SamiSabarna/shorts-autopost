# Contributing

Thanks for helping. Bug reports, docs fixes and new features are all welcome.

## Ground rules

- **No dependencies.** `publish.py` and `tools/` use only the Python standard library and the `gh` CLI. That is a feature: users never install anything, and the workflows have no supply chain to audit.
- **`publish.py` stays one file.** It is what users read when something goes wrong.
- **Never post twice.** Any change to the posting flow must keep the rule "commit the id right after each platform succeeds".
- **Python 3.10+.**

## Development

```bash
python -m unittest discover -s tests -v      # all tests; no network, no secrets
python publish.py --status                   # read the local queue
python publish.py --post --dry-run           # print the exact API payloads for due rows
python tools/manage.py add clip.mp4 --dry-run
```

Tests cover the decisions (what is due, payloads, slots, config validation, merging). Add one for every behaviour you change. Network calls go through `http()` in `publish.py`, so they are easy to mock.

To try a change end to end, use your own copy of the template with a private YouTube video (`--privacy private`) and the **check** workflow.

## Pull requests

1. Open an issue first for anything larger than a fix, so we can agree on the approach.
2. Keep PRs focused, describe what you tested, and update the docs (`docs/`, `README.md`) when behaviour changes.
3. Never include real tokens, channel ids or videos in issues, tests or PRs.

## Ideas

- Instagram carousels and Stories, YouTube playlists, first comments
- Other posting back ends next to Buffer (a direct Meta Graph API path for accounts that have one)
- A weekly summary of posted videos
