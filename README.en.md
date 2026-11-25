<div align="center">

**English** · [中文](README.md)

<img src="frontend/public/favicon.svg" alt="Maieutor logo" width="68" />

# Maieutor · 启问

**Learn how to learn.** · *不替你学，教你会学*

**Maieutor plugs into the notes and tools you already use, learns how you study, and coaches you with the methods that actually work for you.**

An open-source, self-hosted AI learning coach (formerly Mnemox).

[Live demo](https://maieutor.wlohf.com) · [Self-host](#self-host-in-5-minutes) · [Docs](docs/README.md) · [MIT License](LICENSE)

</div>

## Preview

These are real screenshots of the sign-in and registration screens. The full “demo data → Today → evidence → review” walkthrough GIF will be added after isolated end-to-end verification succeeds. No production learner data is used.

<p align="center">
  <img src="docs/assets/maieutor-login.png" alt="Maieutor sign-in screen (Chinese UI)" width="49%" />
  <img src="docs/assets/maieutor-register.png" alt="Maieutor registration screen (Chinese UI)" width="49%" />
</p>

## Three highlights

- **Questions before ready-made answers:** Socratic coaching and Feynman-style explanation help you test your understanding.
- **Remembers where you got stuck:** connects materials, mistakes, daily plans and spaced review to your next useful action.
- **Traceable suggestions, confirm-before-write:** inspect source records and approve drafts before saving new notes, tasks, or mistakes.

**Works with ChatGPT, too.** Learn in ChatGPT while Maieutor captures memory candidates and review cues through its MCP integration. This does not require setting up an additional Maieutor model key.

## Self-host in 5 minutes

Install Docker and Docker Compose, then run:

~~~bash
git clone https://github.com/wlohf/Maieutor.git && cd Maieutor
cp .env.example .env && nano .env
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --build
~~~

During line 2, replace **DB_PASSWORD** with a strong random database password and **SECRET_KEY** with a random string of at least 32 characters. For example: <code>python -c "import secrets; print(secrets.token_urlsafe(48))"</code>. Never commit your .env file.

Open [http://localhost](http://localhost) and create an account.

**Configure AI in the web app**, in first-run onboarding or **Settings → AI Models**. Paste your own model provider API key. Logged-in users do not configure native AI through .env.

See the [deployment guide](docs/deployment.md) for public hosting, security and upgrades.

## Features

- **AI learning coach:** multi-turn conversations, on-demand tools, cross-conversation recall, confirm-before-write drafts.
- **Materials and notes:** imports, search and evidence-backed references.
- **Planning and focus:** daily actions, goals, focus sessions and reflection.
- **Active recall:** mistake notebook, review cards and spaced repetition.
- **Learning insights:** events, progress, learner profiles and sourced suggestions.
- **Integrations:** ChatGPT MCP/OAuth and optional sync tools.

## FAQ

**Do I need an API key?** Materials, planning, focus, review and demo data work without one. Native AI conversations require your own model key; the ChatGPT MCP workflow can reuse an existing ChatGPT experience.

**Forgot your password?** If your site has not configured email delivery, ask an administrator to create a one-time reset link in **Settings → User administration**. Administrators can run `python -m app.cli.accounts reset-link <username>` from the backend directory (or `docker compose exec backend python -m app.cli.accounts reset-link <username>` in Docker). Use `set-password <username>` to reset a password interactively on the server. Previous sessions are revoked after a password reset.

**How do I enable password reset and email verification?** Email is optional. Configure SMTP_HOST, SMTP_FROM, and PUBLIC_BASE_URL, plus SMTP_PORT, SMTP_USERNAME, SMTP_PASSWORD, and SMTP_SECURITY (starttls, ssl, or none) as needed, then restart the backend. Without those three required settings, users can still obtain one-time password reset links from an administrator. Keep SMTP credentials out of version control. After setup, use **Settings → User administration → Email → Send test email** to check delivery.

**Who is an administrator, and how is registration controlled?** On a fresh installation the first registered user becomes an administrator. On an existing installation **no user is automatically promoted**; use `python -m app.cli.accounts promote <username>` to explicitly designate one. Administrators can then manage users, invite codes, reset links, and open/invite-only/closed sign-ups in **Settings → User administration**. SMTP is not required for these functions.

**How can I export data or delete my account?** Under **Settings → Account → Your data**, export learning records, notes and original uploaded files. The ZIP is downloadable for 24 hours by default and excludes passwords and API keys. To delete your account, enter your password and exact username in **Danger zone**. Sign-in is disabled immediately; SQL rows, vector/graph projections and uploads are then removed by a durable, retryable job. Failures remain pending rather than being misreported as completed. Previous database backups have a maximum age of 14 days; **self-hosted administrators must enable the independent retention timer**. Never replace the independent data/account_deletions.jsonl journal while restoring an old database; run python -m app.cli.accounts reapply-deletions before reopening the service. See [Backup and recovery](docs/daily-backup.md). Trusted server administrators can inspect, retry, or initiate deletion via list-deletions, retry-deletion, or delete USERNAME --yes.

**Where is my data?** In your instance's database and volumes. You manage backups and access control; see [deployment](docs/deployment.md).

**Why is no update available?** A private or unpublished repository might not expose the release manifest. Maieutor handles missing manifests quietly.

**Want to contribute?** Read the [technical baseline](docs/technical.md), [archived overview](docs/readme-technical-archive.md), [contribution guide](CONTRIBUTING.md) or [documentation index](docs/README.md).

## License

[MIT](LICENSE) allows commercial use, copying, modification and distribution when copyright and license notices are retained. MIT does **not require** publication of network-hosted modifications.

**About the name:** 启问 draws on Confucius's emphasis on inquiry; Maieutor alludes to Socratic *maieutics*: helping learners arrive at understanding through good questions.
