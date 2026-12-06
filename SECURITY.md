# Security

## Reporting a vulnerability

Please do **not** open a public issue. Use **Security → Report a vulnerability** on this repository (a private advisory). You will get an answer within a few days.

## How your keys are handled

- All keys are **GitHub Actions secrets**, encrypted by GitHub and masked as `***` in logs. Nothing secret is ever committed.
- `tools/setup_secrets.py` passes each key straight from Google's OAuth response, or from your hidden keyboard input, to `gh secret set`. It does not print keys or write them to disk.
- The `post` and `check` jobs receive the repository's secrets as `toJSON(secrets)`, so you can add channels without editing workflows. **Keep only this publisher's secrets in this repository.**
- The YouTube token can upload videos and read the channel's name (`youtube.upload`, `youtube.readonly`). Revoke it at <https://myaccount.google.com/permissions>.
- For the external trigger, use a **fine-grained** personal access token limited to this repository with only **Actions: read and write**.
- No workflow uses `pull_request_target`, so pull requests from forks never see your secrets.

## Things to keep in mind

- In a public repository, **queued videos and their captions are public** before they are posted (Releases and `queue.json`). Queue only what you are about to publish.
- Never put your OAuth client JSON (`client_secret_*.json`) in the repository. `.gitignore` excludes it as a precaution.
- If a key leaks: revoke it at the provider (Google, Buffer, GitHub), then set a new one with `tools/setup_secrets.py`.
- The workflows use GitHub's own actions (`actions/checkout`, `actions/upload-pages-artifact`, `actions/deploy-pages`, `actions/setup-python`) pinned to major versions. For stricter supply-chain control, pin them to commit SHAs in your copy.
