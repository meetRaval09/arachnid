# Privacy

Arachnid is a program you run yourself. This page describes exactly what it reads, stores and sends.

## What it reads

The files of the project folder you point it at. It reads them on your own computer, or on your own GitHub runner
when you use the GitHub workflow.

## What it stores

| Where | What |
|---|---|
| `reports/` inside the Arachnid folder | the findings of the last scan: file names, line numbers and short descriptions |
| `backups/` inside the Arachnid folder | copies of files before a fix, so `undo` can restore them |
| GitHub encrypted secrets | the team mail password, only if you set up email alerts on the Setup page |

GitHub logins used by the dashboard stay in memory and are never written to a file.

## What it sends

Nothing, unless you switch on one of these:

| Feature | What is sent | To whom |
|---|---|---|
| Known security holes (`vulncheck`) | library names and version numbers from your lock files | [OSV](https://osv.dev), a free public database |
| AI mode (`slim --ai`) | the functions it asks the AI to shorten | the AI command or API key you set yourself |
| Alerts on GitHub | file names, line numbers and one-line descriptions, never code; secrets are masked | GitHub, and your own mail server |
| Dashboard "On GitHub" panel | requests for your repository's workflow runs | GitHub |

Turn the outside lookup off with `"vulncheck": false` in `arachnid.config.json` or `ARACHNID_OFFLINE=1`.
The dashboard only accepts connections from your own computer (`127.0.0.1`).

## No tracking

Arachnid has no analytics, no telemetry and no account. The dashboard loads its fonts from Google Fonts; without
an internet connection it uses your system fonts instead.

## Terms

Arachnid is free and open source under the [MIT licence](../LICENSE). It is provided as is, without warranty.
