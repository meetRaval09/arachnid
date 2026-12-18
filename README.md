<p align="center">
  <img src="docs/logo.png" alt="Arachnid" width="560">
</p>

<p align="center">
  <a href="https://github.com/meetRaval09/arachnid/actions/workflows/tests.yml"><img src="https://github.com/meetRaval09/arachnid/actions/workflows/tests.yml/badge.svg" alt="Tests"></a>
  <a href="https://github.com/meetRaval09/arachnid/actions/workflows/docker.yml"><img src="https://github.com/meetRaval09/arachnid/actions/workflows/docker.yml/badge.svg" alt="Docker image"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-MIT-green.svg" alt="MIT licence"></a>
</p>

<h3 align="center">Finds the bugs that run without an error,<br>and fixes only what it can prove is harmless.</h3>

<p align="center">
  <img src="docs/arachnid-demo.gif" alt="Arachnid scanning a small project, listing what it found, then fixing only the safe typo" width="760">
</p>

Arachnid is an open-source bug finder and safe auto-fixer for web, Python, TypeScript, C and C++ projects,
including firmware for Arduino, ESP32 and STM32 boards. It reads
the whole project, reports each problem with its file and line, and changes a file only after a safety gate has
proven that the product still looks and behaves exactly the same.

Bugs it found are fixed upstream in **Angular**, **Quarkus**, **Keycloak** and **ASML Labs**
([details](docs/PROOF.md#merged-upstream)).

## Why Arachnid

- **It finds silent bugs.** Code that runs without an error and still does the wrong thing: `disabled="false"`
  that still disables, `499 + input.value` giving `"4991"`, a `<div>` the browser moves out of a paragraph, a
  `free()` skipped by a `continue`.
- **Its fixes are proven.** Each fix is tested on a copy: same pixels in a real browser, or provably the same
  program. Anything it cannot prove is left for you to decide.
- **Everything can be undone.** Every change is backed up and can be reverted byte for byte.
- **Your code stays local.** It runs on your machine or your own GitHub runner. Nothing is uploaded.

## How it works

| Step | What happens | Changes files? |
|---|---|---|
| **Scan** | About 25 checkers read every file and record each finding with its file and line | No |
| **Sort** | Findings become 🔴 alarms, 🟠 decisions, ✅ handled or 💡 ideas | No |
| **Fix** | Each fix is applied to a copy first and must pass the [safety gate](docs/CHECKS.md#the-safety-gate) | Only proven-safe fixes |
| **Undo** | Restores the last change from its backup | Restores |

The safety gate has no off switch, and it fails closed: if a fix cannot be proven safe, it is not applied.

## What it checks

| Area | Examples |
|---|---|
| **HTML** | markup the browser silently rewrites, `disabled="false"`, duplicate ids, broken forms, links to missing pages |
| **CSS** | misspelled properties and values, missing units, undefined variables, `//` comments, rules that never match |
| **JavaScript / TypeScript** | `if (x = 5)`, `x === NaN`, `forEach(async ...)`, real type errors from your own `tsc`, leftover `debugger;` |
| **Python** | `x == "a" or "b"`, `items = items.sort()`, `breakpoint()` left in, `assert` used as a login check |
| **C** | memory leaks, double frees, use after `free()`, buffer overflows, format-string holes, files never closed |
| **Security** | injection, XSS, leaked secrets, unsigned tokens, open API routes, libraries with known holes ([OSV](https://osv.dev)) |
| **Pages in a real browser** | JavaScript errors, 404s, pages wider than a phone, invisible or unreadable text |
| **Shorter code** | AI-style long code rewritten shorter, only when proven to be the same program |

The full list of checks is in [docs/CHECKS.md](docs/CHECKS.md).

## Proof

Each brutal test hides bugs in a realistic project and pairs it with a **clean twin**: the same project with every
bug fixed, plus correct code that only looks wrong. A test passes only if every bug is found on its exact line and
the clean twin gets **zero** findings. All of them run on every push.

| Test | Result |
|---|---|
| HTML: a shop with 38 hidden bugs | **38 / 38** · 0 false alarms |
| CSS: a studio site with 30 hidden bugs | **30 / 30** · 0 false alarms |
| C: an inventory program with 78 hidden bugs | **78 / 78** · 0 false alarms |
| Embedded: an Uno, an ESP32 and an STM32 (CubeMX) project with 32 hidden bugs | **32 / 32** · 0 false alarms |
| C++: a parcel depot with 47 hidden memory, container, thread and move bugs | **47 / 47** · 0 false alarms |
| JavaScript: 14 debugging leftovers | **14 / 14** · 0 false alarms |
| Python: 15 debugging leftovers | **15 / 15** · 0 false alarms |
| TypeScript: 5 type errors and 9 leftovers | **14 / 14** · 0 false alarms |
| Accuracy: 30 planted problems, 20 look-alikes | **30 / 30** · 0 false alarms |
| Six vulnerable training apps (OWASP Juice Shop, NodeGoat, ...) | **42 / 44** documented holes |
| Shorter code applied to 7 real libraries | about **5,500** of their own tests: identical results |

Methods and real-world results: [docs/PROOF.md](docs/PROOF.md).

## Quick start

**Python** (3.10 or newer):

```bash
git clone https://github.com/meetRaval09/arachnid.git
cd arachnid
pip install -r requirements.txt
python -m playwright install chromium

python arachnid.py scan "path/to/your/project"   # report only, changes nothing
python arachnid.py fix  "path/to/your/project"   # apply proven-safe fixes, backed up first
python arachnid.py undo                          # revert the last fix
```

**Docker** (no Python needed):

```bash
docker run --rm -it -v "path/to/your/project:/project" ghcr.io/meetraval09/arachnid scan
```

**GitHub Actions:** add [`github/arachnid.yml`](github/arachnid.yml) to your project as
`.github/workflows/arachnid.yml`. Every pull request is then checked and gets one comment with the results.

**Dashboard:** `python dashboard.py "path/to/your/project"` opens a local control room for scanning, fixing,
approving suggestions and setting up a team.

**Claude:** `arachnid_mcp.py` is an MCP connector, so Claude can scan a project and explain the findings.

Step-by-step setup for every option: [docs/SETUP.md](docs/SETUP.md).

## Promises

- Nothing is pushed to `main`. Every change on GitHub arrives as a pull request a person merges.
- No fix is applied unless the safety gate proves the product is unchanged.
- Suggestions that change code wait for your approval.
- Reports contain file names, line numbers and short descriptions only, never your code. Secrets are masked.

## Tests

```bash
python arachnid.py selftest   # fix, safety gate (incl. a one-pixel change), alarms, approvals, undo
python qa_accuracy.py         # 30 planted problems, 20 correct look-alikes
python qa_html_brutal.py      # 38 hidden HTML bugs + clean twin
python qa_css_brutal.py       # 30 hidden CSS bugs + clean twin
python qa_c_brutal.py         # 78 hidden C bugs + clean twin
python qa_embedded_brutal.py  # 32 hidden Arduino / ESP32 / STM32 bugs + clean twin
python qa_cpp_brutal.py       # 47 hidden C++ bugs + clean twin
python qa_js_brutal.py        # 14 JavaScript leftovers + clean twin
python qa_py_brutal.py        # 15 Python leftovers + clean twin
python qa_ts_brutal.py        # 14 TypeScript problems + clean twin (needs: npm install --no-save typescript@5.8.3)
python qa_slim_brutal.py      # shorter code: 22 proven rewrites, 15 traps untouched
python qa_regressions.py      # every reported false alarm stays fixed
python qa_mcp.py              # the Claude connector
python qa_stress.py           # 15 kinds of unusual projects
```

## Documentation

| Document | Contents |
|---|---|
| [docs/CHECKS.md](docs/CHECKS.md) | every check, the safety gate, security and shorter code in detail |
| [docs/PROOF.md](docs/PROOF.md) | how each test works, and results on real code |
| [docs/SETUP.md](docs/SETUP.md) | GitHub, Docker, Python, dashboard, team setup and the Claude connector |
| [docs/GUIDE.md](docs/GUIDE.md) | every setting and command in plain words |

## Licence

MIT, see [LICENSE](LICENSE). Bundles [pyspellchecker](https://github.com/barrust/pyspellchecker) by Tyler Barrus (MIT)
and the [Ponytail](https://github.com/DietrichGebert/ponytail) AI instructions by DietrichGebert (MIT).
