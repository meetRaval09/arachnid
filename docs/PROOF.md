# Arachnid: proof

Back to the [README](../README.md).

## Merged upstream

Bugs found by Arachnid and fixed in other projects, reviewed and merged by their maintainers:

| Project | Pull request | Fix |
|---|---|---|
| Angular (Google) | [#72149](https://github.com/angular/angular/pull/72149) | the project zip download on angular.dev kept its memory forever (object URL never revoked) |
| Quarkus (Red Hat) | [#58489](https://github.com/quarkusio/quarkus/pull/58489) | two broken French translation files |
| Quarkus | [#58507](https://github.com/quarkusio/quarkus/pull/58507) | a Kafka download link kept its memory forever |
| Quarkus | [#58531](https://github.com/quarkusio/quarkus/pull/58531) | the Agroal download links had the same memory leak |
| Quarkus | [#58597](https://github.com/quarkusio/quarkus/pull/58597) | a duplicate "users" list silently ignored in a test realm |
| Quarkus | [#58609](https://github.com/quarkusio/quarkus/pull/58609) | five typos in code comments and READMEs |
| Quarkus | [#58610](https://github.com/quarkusio/quarkus/pull/58610) | two CSS rules in the docs stylesheet that had no effect |
| Keycloak (Red Hat) | [#55325](https://github.com/keycloak/keycloak/pull/55325) | three broken links in the contributor docs |
| ASML Labs | [dagster-delta #67](https://github.com/ASML-Labs/dagster-delta/pull/67) | four typos in the READMEs and a test comment |

## The tests, in numbers

Every number below comes from a test you can run yourself (the command is in the last column). The brutal tests run
again on every push, so if Arachnid ever gets worse, the badge above turns red.

| What was tested | Result | Run it |
|---|---|---|
| A shop website with **38 bugs hidden** in its HTML, forms, scripts and styles | **38 / 38** found on the exact line · **0** findings on the same site with the bugs fixed | `python qa_html_brutal.py` |
| A studio website with **30 hidden CSS bugs** | **30 / 30** found · **0** on the clean twin | `python qa_css_brutal.py` |
| A shop's JavaScript with **14 debugging leftovers** (`debugger;`, swallowed errors, errors thrown as text, timers never stopped, `console.log("here")`) | **14 / 14** found · **0** on the clean twin | `python qa_js_brutal.py` |
| A Python shop with **15 debugging leftovers** (`breakpoint()`, a remote debugger open to the network, `except Exception: pass`, a login check written with `assert`) | **15 / 15** found · **0** on the clean twin | `python qa_py_brutal.py` |
| A TypeScript shop with **5 real type errors** (only TypeScript's own checker can see them) and **9 leftovers** (`it.only`, `@ts-ignore`, the Node debugger in the start command and the Dockerfile, public source maps) | **14 / 14** found · **0** on the clean twin | `python qa_ts_brutal.py` |
| A C inventory program with **78 hidden bugs** (memory leaks, double frees, buffer overflows, a line read with `fgets()` used as a `printf` format, files left open, a back-door password in `strcmp()`) | **78 / 78** found · **0** on the clean twin, which also runs clean under AddressSanitizer | `python qa_c_brutal.py` |
| Three firmware projects with **32 hidden bugs**: a parking barrier on an Arduino Uno, a weather station on an ESP32, a water-tank controller on an STM32 made with CubeMX (interrupt flags not `volatile`, `delay()` and `HAL_Delay()` inside interrupts, `60 * 1000` on an Uno, a Wi-Fi password in the sketch, code outside the `USER CODE` markers, a UART receive never restarted, a watchdog never refreshed) | **32 / 32** found · **0** on the clean twin | `python qa_embedded_brutal.py` |
| A C++17 parcel depot with **47 hidden bugs** (memory freed the wrong way, `erase` inside a loop, a reference into a growing vector, a variable used after `std::move`, a thread never joined, a `<=` sort comparator, a class with no virtual destructor deleted through its base) | **47 / 47** found · **0** on the clean twin, which also runs clean under AddressSanitizer | `python qa_cpp_brutal.py` |
| AI-style long code, plus **15 traps** that only *look* shorter | **22 / 22** shorter versions found · **0** traps touched · **0** behaviour differences in 447 side-by-side calls | `python qa_slim_brutal.py` |
| **30 planted problems** and **20 correct look-alikes**, across languages | **30 / 30** found · **0** false complaints | `python qa_accuracy.py` |
| A change that moves a picture by **one pixel** | caught - the fix is **not** applied | `python arachnid.py selftest` |
| Six intentionally vulnerable training apps (OWASP NodeGoat, Juice Shop, DVNA, PyGoat, DVPWA, Vulpy) | **42 / 44** documented code holes found | see [Security](CHECKS.md#security) |
| Arachnid's shorter code applied to **7 real libraries** (click, boltons, more-itertools, sqlparse, cachetools, toolz, validator.js) | **~5,500** of their own tests: **exactly the same result** as before | see [Proof](#results-on-real-code) |
| About **2,250 real web pages** and **2,900 real CSS files** (Google Chrome and MDN samples, installed packages) | every new HTML/CSS decision was a **real bug** · **0** false alarms | see [Proof](#results-on-real-code) |
| **Quarkus** (Red Hat's Java framework), its Dev UI JavaScript | a real bug found and fixed - **merged** by the Dev UI lead, ships in Quarkus 4.1 | [quarkusio/quarkus#58411](https://github.com/quarkusio/quarkus/pull/58411) |

![Brutal tests: bugs hidden vs bugs found](charts/brutal-tests.png)

The dots sit exactly on top of the bars: every hidden bug was found. On the bug-free twin of each test project,
Arachnid reported **zero** findings.

## What is a "brutal test"?

Think of it like a teacher hiding mistakes in an exam paper, then checking whether the student finds every one,
**and** giving the student a perfect paper to see whether they wrongly mark anything as a mistake.

Each brutal test is a small, made-up project with bugs hidden on purpose, so deep that the page still opens and
nothing shows an error. Every brutal test also has a **clean twin**: the same project with every bug fixed, plus
correct code that *looks* like the bugs. A test passes only if Arachnid finds **every** bug on its exact line,
and finds **nothing at all** on the clean twin.

| Test | The made-up project | A few of the hidden bugs |
|---|---|---|
| **HTML** (38 bugs) | a small shop: 3 pages, 2 scripts, 1 style sheet | a comment written `-- >` instead of `-->`, so the whole product list silently disappears · two radio buttons named `shipping` and `Shipping`, so both can be picked · `499 + "1"` giving `"4991"` instead of `500` · a form sent with `method="POTS"` · a picture loaded from `C:\Users\...` that works only on the developer's own laptop |
| **CSS** (30 bugs) | a studio site: 1 page, 4 style sheets | `var(--brand-colour)` when the variable is spelled `--brand-color` · `@media (max-width: 768)` with no `px`, so the phone layout never turns on · `calc(100%-2rem)` with no spaces, which browsers ignore · `text-align: centre` · white text on a white background · a banner wider than a phone screen |
| **Shorter code** (22 + 15 traps) | a small project written the long, AI-style way in Python, JavaScript and TypeScript | 22 places that really can be shorter, and 15 **traps** that only *look* like they can - for example, a loop of decimal numbers, which `sum()` would add slightly differently. Arachnid must shorten the 22, leave all 15 traps alone, and the old and new code must give exactly the same answers when run side by side |
| **JavaScript leftovers** (14) | a small shop: a page with an inline script, 2 scripts, a React component, a TypeScript file | a `debugger;` that freezes the page for anyone with developer tools open · an empty `catch {}` that hides a broken saved cart · `throw "Item id is missing"` (text, not an Error, so no record of where it happened) · `console.time("total")` ended as `console.timeEnd("Total")` · a `console.group()` never closed · `console.log("got here!!")`. The clean twin is full of look-alikes that must stay quiet: `options.debugger = true`, a `catch` with a comment explaining it, `throw new Error(...)`, real log messages, a test file and a command-line tool that are allowed to log |
| **Python leftovers** (15) | a small shop: payments, a web server, a command-line tool, a background worker | a `breakpoint()` two `if`s deep inside a loop (the server just **hangs**, waiting for someone to type) · `pdb.set_trace` renamed to `stop()` when it was imported · `debugpy.listen(("0.0.0.0", 5678))`, a door into the running program for anyone on the network · `except (ValueError, Exception): pass` · `assert user.is_authenticated` (Python skips asserts with `-O`, so the login check vanishes) · logging left at DEBUG · `print(f"{order_id=}")`. The clean twin has look-alikes that must stay quiet: a pause behind `if os.environ.get(...)`, a debug shell opened on purpose with `--shell`, `queue.breakpoint(job)`, an `except` with a comment explaining it, asserts inside tests, a log level chosen from a setting |
| **TypeScript** (14) | a small TypeScript shop with tests, a `package.json`, a Dockerfile, docker-compose and a Vite build | 5 type errors from the project's own `tsc`: `item.prise` (should be `price`), text returned where a number was promised, a missing argument, `users.find(...).name` when nothing may be found, `status === "shiped"` (never true) · `@ts-ignore` with no reason · `@ts-nocheck` · `it.only` / `describe.only` / `fit` (every other test silently skipped, the run still looks green) · `node --inspect=0.0.0.0:9229` in the real start command, `--inspect-brk` in the Dockerfile (the container freezes on line 1) · `build: { sourcemap: true }` (your source code published). The clean twin has look-alikes that must stay quiet: an `@ts-ignore` that explains itself, `it.skip` / `xit`, `"it.only("` inside text, a `debug` and a `dev` script, `Dockerfile.dev`, `docker-compose.debug.yml`, `sourcemap: "hidden"`, a demo folder |
| **C** (78 bugs) | a small inventory program: 9 source files, 8 headers, a Makefile | a leak seen only through a second pointer · a `continue` that skips a `free()` · `i <= NAME_LEN` that writes one past the end · `while (c = getchar() != EOF)` · `$LABEL_PRINTER` pasted into `system()` · a reset token made with `rand()` |
| **Embedded** (32 bugs) | an Uno sketch, an ESP32 sketch and an STM32 CubeMX project (main.c, the interrupt file, a hand-written driver) | `bool carWaiting` set in an interrupt but not volatile · `logEvent()` called from a timer interrupt, and it prints to Serial · `5 * 60 * 1000` on an Uno (becomes a negative number) · `attachInterrupt(EXIT_PIN, ...)` · `HAL_GPIO_TogglePin` written just below `USER CODE END 3` · `uint8_t packet[4]` sent with `HAL_UART_Transmit_IT` from inside a function · port B initialised without `__HAL_RCC_GPIOB_CLK_ENABLE()`. The clean twin has look-alikes that must stay quiet: `5UL * 60 * 1000`, `attachInterrupt(1, ...)` written the old way, passwords read from `arduino_secrets.h`, a Wi-Fi wait with a time limit, a `static` buffer sent with `_IT` |
| **Accuracy** (30 + 20 look-alikes) | small files in several languages | 30 planted problems that must be found, and 20 pieces of correct code that look wrong, where Arachnid must stay quiet |

**Security test.** Six apps that security teams build *on purpose* with known holes, to train people. Their
authors list every hole, so we can count exactly how many Arachnid finds:

![Vulnerable training apps: 44 holes documented, 42 found](charts/security.png)

## Results on real code

Planted tests show a tool works on examples. These show it works on code nobody wrote for it.

### 1. Shorter code, on real libraries, with their own tests as the judge

Every proven shorter version Arachnid found was applied, without picking. Then each library's **own** test suite,
written by its own authors, was run before and after.

| Library | Edits Arachnid made | Lines shorter | Its own tests, before → after |
|---|---:|---:|---|
| [click](https://github.com/pallets/click) | 31 | 60 | 2,623 pass → **2,623 pass** |
| [boltons](https://github.com/mahmoud/boltons) | 103 | 150 | 621 pass → **621 pass** |
| [more-itertools](https://github.com/more-itertools/more-itertools) | 10 | 10 | 771 pass → **771 pass** |
| [sqlparse](https://github.com/andialbrecht/sqlparse) | 11 | 21 | 537 pass → **537 pass** |
| [cachetools](https://github.com/tkem/cachetools) | 12 | 12 | 416 pass → **416 pass** |
| [toolz](https://github.com/pytoolz/toolz) | 19 | 29 | 191 pass, 1 fail → **191 pass, 1 fail** (the same test, failing before Arachnid touched anything) |
| [validator.js](https://github.com/validatorjs/validator.js) | 10 | 10 | 323 pass → **323 pass** |

![Each library's own tests passing, before and after Arachnid](charts/library-tests.png)

![Lines of code removed in each library](charts/lines-removed.png)

What a change looks like (validator.js, `isIMEI`):

```diff
-  if (chk !== parseInt(str.substring(14, 15), 10)) {
-    return false;
-  }
-  return true;
+  return chk === parseInt(str.substring(14, 15), 10);
```

### 2. Real bugs found in real websites

**Merged upstream: [Quarkus #58411](https://github.com/quarkusio/quarkus/pull/58411).** Arachnid flagged a lead in
Quarkus's Dev UI (Red Hat's Java framework). Reading the code around it found a real bug: after downloading the
Kafka Streams topology, the message read " downloaded." with no file name, because the name was read before it was
set. The fix was reviewed and merged by the Dev UI lead and ships in Quarkus 4.1.

<a href="https://github.com/quarkusio/quarkus/pull/58411"><img src="quarkus-merged.png" alt="Quarkus pull request #58411, merged by phillip-kruger into quarkusio:main" width="760"></a>

**Also merged: [Quarkus #58447](https://github.com/quarkusio/quarkus/pull/58447).** While working in a Dev UI file
Arachnid had flagged, reading the code by hand turned up a second bug: the "Build step" column header used a
translation id that does not exist, so it was never translated. The fix uses the existing, already-translated id;
it was merged by the Dev UI lead.

<a href="https://github.com/quarkusio/quarkus/pull/58447"><img src="quarkus-merged-2.png" alt="Quarkus pull request #58447, merged by phillip-kruger into quarkusio:main" width="760"></a>

Arachnid read about 2,250 real pages (Google Chrome's and MDN's official sample sites) and about 2,900 real CSS files.
Every new HTML and CSS decision it raised was a real bug - for example:

| Where | What Arachnid found | Why it matters |
|---|---|---|
| Google Chrome samples, `media/controlslist.html` | `<a>` typed where `</a>` was meant | the browser nests the next link inside the first one |
| Google Chrome samples | a `<ul>`, a `<fieldset>` and a `<pre>` inside a `<p>` | the browser ends the paragraph early, so its styles stop applying |
| Google Chrome samples, `web-bluetooth/_includes/value-to-usb-vendor-name.html` | `für` saved as `fÃ¼r` | visitors see garbled text |
| Google Chrome samples, `css-custom-properties` | `var(--cell-color)` with no `--cell-color` anywhere | the colour silently disappears |
| MDN samples, `canvas/chroma-keying` | `<video ... />` | in HTML the `/` is ignored, so the video stays open and swallows what follows |
| a popular beginner-projects repository | a stylesheet link to `style.css` when the file is `dark-style.css` | the page loads with no styles |
| real CSS in installed packages | `display: hidden`, `0.8reml` | the browser ignores the whole line |

Earlier rounds found real bugs in matplotlib, scikit-learn, mermaid and Chrome's own developer tools.

### 3. An AI that is never trusted

The AI mode (`slim --ai`) is tested with scripted answers, some right and some subtly wrong. Each wrong one is
thrown away, with the input that proves it:

| The AI's shorter version | Thrown away because |
|---|---|
| `return sum(prices) / len(prices) if prices else 0` | for `[0.1, 0.2, 0.3]` it gives `0.19999999999999998` instead of `0.20000000000000004` (`sum()` adds decimals differently) |
| `return (code or "NONE").upper().strip()` | for `""` it gives `'NONE'` instead of `''` |
| `return list(set(values))` | for `[0, -1, 5]` it gives `[0, 5, -1]` instead of `[-1, 0, 5]` |
| a version that drops a rare discount code | the side-by-side test never reached that branch, so there is no evidence it is the same - rejected |

An AI answer is kept only if it is proven to be the same program, or if old and new code give the same results,
errors and output side by side and both versions had at least 90% of their lines run. Everything else is thrown away.

### 4. What testing caught in Arachnid itself

A tool that claims "the same product" has to be tested harder than the code it checks. These were found by the tests
above and fixed before release - and each one is now a permanent test case:

- **A list built inside `with suppress(...)`.** One shortening rule turned it into a one-line list. When the error
  was swallowed halfway, the list no longer existed. The more-itertools test suite caught it.
- **`sum()` is not the same on every Python.** Since Python 3.12 it adds decimals more precisely, so a test on 3.11
  cannot speak for 3.12. The AI mode now refuses such answers on older Python and says which Python every test used.
- **`//` inside `url(https://...)`.** The CSS syntax check took it for a comment and raised a false alarm.
- **Brand-new CSS.** `display: grid-lanes` (the new masonry layout) and `@function` were flagged until they were taught.
