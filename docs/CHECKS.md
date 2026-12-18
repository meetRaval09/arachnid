# Arachnid: every check

Back to the [README](../README.md).

## The safety gate

A fix is made on a temporary copy first. It is applied only when one of these proves nothing else changed:

- **Web projects:** the project is built before and after the fix, and every page is opened in a real headless
  browser at desktop and phone width. The files each page loads, its HTML, the position of every element, the
  browser errors and every pixel must be identical. Animations are frozen first, and a page that changes by itself
  between two loads cannot prove anything, so the fix is held back.
- **Code without pages:** the Python syntax trees (AST) are identical, or esbuild produces identical output for
  JavaScript, TypeScript and CSS, or the build output and the project's own tests give the same result.

If nothing can prove the fix is harmless (no browser, no build, no tests), it is not applied. There is no switch to
turn the gate off. When a batch of fixes fails, it is split in halves so one risky fix cannot hold back the safe
ones. Spelling fixes change visible text on purpose, so they skip the pixel check unless `--gate-spelling` is given.

## What it does

| | |
|---|---|
| **Finds** | hidden logic bugs, broken code, security holes, HTML the browser quietly rewrites, CSS the browser silently ignores, layout problems measured in a real browser, typos and brand spellings, duplicate and missing files, payments that never check the amount, leaked secrets, heavy pages, memory growth |
| **Fixes** | only what passes the **safety gate** (above) |
| **Shortens** | long, AI-style code into shorter code that is **proven** to be the same program ([slim](#shorter-code-the-same-product-slim)) |
| **Asks** | before anything that is a judgement call: suggestions wait for your approval |
| **Reports** | 🔴 alarms → 🟠 decisions → ✅ handled → 💡 ideas, each to the right person |
| **Undoes** | every change, byte for byte |

It works on any language. Python, JavaScript/TypeScript, HTML/CSS, C, JSON and Markdown get the deepest checks, and the
dependency files of npm, pip, Maven, Gradle, Go, Cargo, Composer, Bundler, NuGet, pub and SwiftPM are understood too.


## Hidden bugs it hunts

Code that runs without a single error and still does the wrong thing. These are reported for a person to decide,
never changed automatically. Each rule was tested on millions of lines of professional code so that it almost never
complains about correct code. (It found real bugs in matplotlib, scikit-learn, mermaid and Chrome's own tools.)

| Language | Examples |
|---|---|
| **Python** | `if x == "a" or "b"` (always true) · `items = items.sort()` (None) · `name.strip()` (result thrown away) · `"Hello {name}"` without `f` · `range(len(x) + 1)` · a `while` loop whose variable never changes · `int(input())` that crashes on letters · a default like `when=datetime.now()` that never updates · an error created but not raised · a grade function that returns nothing for low scores |
| **TypeScript** | real type errors, read from the project's **own** TypeScript (`tsc --noEmit`, nothing is written) · `@ts-ignore` with no reason, `@ts-nocheck` · `it.only` / `describe.only` / `fit` left in tests · `node --inspect` left in a start command, Dockerfile, docker-compose or Procfile (a debugging door into the server) · ideas: source maps published with the live site |
| **Python debugging leftovers** | `breakpoint()`, `pdb` / `ipdb` / `pudb` / IPython `embed()` left in (the program hangs, waiting for the keyboard) · `debugpy.listen()` or a remote pdb (a network door into the program) · `except Exception: pass` · `assert` guarding a login or a permission (gone with `python -O`) · ideas: `print(f"{x=}")` / `print("here")`, logging left at DEBUG |
| **JavaScript / TypeScript** | `if (x = 5)` · `x === NaN` · `typeof x === "numbr"` · `return` with the value on the next line · `fetch()` used without `await` · `forEach(async ...)` · `useEffect(async ...)` · `onClick={handle()}` · `i <= list.length` · `.lenght`, `innerHtml` · `getElementById("#menu")` · `new Date(2024, 12, 1)` · a duplicate `case` |
| **JavaScript debugging leftovers** | a `debugger;` left in the code (freezes the page for anyone with developer tools open) · an empty `catch {}` that hides errors · `throw "text"` instead of `throw new Error(...)` · `console.time()` with no matching `timeEnd()`, a `console.group()` never closed · ideas: `console.log("here")`-style lines left in page code |
| **HTML** | the same id twice · a `<label>` for a missing id · a quantity or price field that accepts negative numbers · a button that submits the form by accident · `type="emial"` · a script with a misspelled type · a script looking for an element no page has · `onclick` calling a function that does not exist |
| **HTML the browser quietly rewrites** | a `<div>`, list or table inside a `<p>` (the browser ends the paragraph early) · a link inside a link · a form inside a form · a button inside a button · `<div />` (stays open and swallows the rest) · text put directly inside `<table>` (moved above it) · an attribute quote that never closes · a stray `>` or `"` shown on the page · `&nbps;` (shown literally) · `&copy2024` (shown as ©2024) · CSS or scripts using `table > tr` (never matches) |
| **HTML forms, attributes and text** | `disabled="false"` (still disabled) · `data-userId` read as `dataset.userId` (undefined) · a file upload form without `multipart/form-data` (sends only the name) · form fields without `name` (never sent) · `title="Click "Here""` · `</br>` (an extra line break) · a `<div>` inside `<head>` (the rest of the head lands in the body) · garbled text like `â€™` from a wrong encoding · ideas: missing `<meta charset>`, non-`<li>` inside a list, h1 jumping to h4, `aria-hidden` on something clickable, `<base>` |
| **Pages, forms and scripts together** | a comment ended with `-- >` (hides the rest) · `media="pritn"` · `&amp;copy;` · links to missing pages and `#anchors` · `www.site.com` without https:// · `C:\Users\...` paths · `method="POTS"`, `type="buton"` (becomes submit) · `min` bigger than `max` · radio names `shipping` / `Shipping` · two `selected` options · `form="..."` pointing nowhere · a field named `submit` breaking `form.submit()` · `onclick` calling a function inside a module · `.value` on a `<span>` · a checkbox tested with `.value` · `499 + input.value` = `"4991"` · objects saved to `localStorage` · `r.json` without `()` · `transition: 0.3` without `s` |
| **File paths** | `img/Logo.PNG` when the file is `logo.png`: works on Windows and Mac, 404 on a Linux web server |
| **CSS** | misspelled properties (`widht`, `colr`) and values (`display: flexx`, `text-align: centre`) · impossible colours (`#ggg`) · sizes and times without units (`width: 100`, `transition: 0.3`) · units that do not exist (`10pxx`, `10 px`) · `var(--brand-colour)` when only `--brand-color` exists · `@media (max-width: 768)` without a unit · `calc(100%-2rem)` without spaces · `//` comments (CSS has none - the next rule dies) · a missing `;` · `@import` after other rules · a `{` never closed · also inside `<style>` blocks |
| **C** | memory never freed, freed twice, used after `free()`, or lost by `p = realloc(p, ...)` · a `return` that forgets to free or close · `malloc(sizeof(ptr))` (room for a pointer, not the thing) · `gets()`, `strcpy` of outside text into a fixed array, `scanf("%s")` with no width · outside text used as a `printf` format · `i <= N` one step too far · `if (x = 5)` · a stray `;` after `if` · a `case` with no `break` · `printf("%d", 3.5)` · a variable used before it has a value · `assert(fclose(f) == 0)` · a header with no include guard · a macro without brackets |
| **C++** | `new[]` freed with `delete`, `malloc` freed with `delete[]` · a class that owns memory but has no destructor · a base class without a virtual destructor deleted through a base pointer · `erase()` in a loop that keeps the old iterator · a container changed while a range-for walks over it · a reference into a vector kept while the vector grows · `std::remove` without `erase` · `i <= v.size()` · `v.size() - 1` on a container that can be empty · `(a + b).c_str()` kept after the temporary is gone · a variable used after `std::move` · a sort comparator with `<=` · `std::accumulate` of decimals from `0` · a `std::thread` never joined · a file, directory or socket never closed · memory allocated again in a loop or over a pointer that still holds memory · ideas: `map[key]` used only to look |
| **Arduino, ESP32, STM32** | a variable changed in an interrupt but not `volatile` · `Serial.print`, `delay()`, `String`, `HAL_Delay()` or a blocking `HAL_UART_Transmit()` inside an interrupt or HAL callback · a 4- or 8-byte value read while an interrupt can change it halfway · `millis() > start + 5000` and `HAL_GetTick() > start + 5000` (break after 49 days) · `int t = millis()` · `60 * 1000` on an Uno (an int stops at 32,767) · `attachInterrupt(pin, ...)` without `digitalPinToInterrupt` · an ESP32 interrupt without `IRAM_ATTR` · `while (digitalRead(pin) == LOW);` with no time limit · a String built in every `loop()` · STM32: code outside the CubeMX `USER CODE` markers (deleted by Generate Code, only when the project has its `.ioc`) · `HAL_UART_Receive_IT` not started again in its callback · a buffer inside a function sent with `_IT` / `_DMA` · a GPIO port used with its clock off · a watchdog never refreshed · IoT: a Wi-Fi or MQTT password in the sketch · an MQTT client whose `loop()` is never called · ideas: waiting for Wi-Fi with no time limit |
| **JSON** | the same key twice · `package.json` starting a file that does not exist |
| **Markdown** | links and pictures to missing files · links to headings that do not exist · a code block that never closes · `#Heading` without a space |

## Page health (opens your pages in a real browser)

What you would see with DevTools open on every page, done for you: JavaScript errors while a page loads (with the
file and line), errors written to the console, and pictures, styles, scripts or fonts that answer 404. It also
MEASURES the layout: a page wider than the screen (with the element that sticks out, at phone and desktop width),
`position: sticky` that can never stick, text in the same colour as its background, text too light to read, and
`z-index` that does nothing (pointing at the CSS line). Built projects
(Vite, React, ...) are built in a temporary copy first. Errors on pages that need your backend, or a permission the
test browser does not give (location, camera), are marked as ideas instead of decisions. To switch it off: `"pagecheck": false` in
`arachnid.config.json`, or `ARACHNID_NO_BROWSER=1`.

## Security

Arachnid reads your code the way an attacker would. Everything runs on your computer; only one optional check talks
to the internet, and it sends nothing but library names and versions.

| Check | What it finds |
|---|---|
| **Injection** | visitor input inside a database query (SQL and NoSQL), a shell command, `eval` / `new Function`, or a page template |
| **XSS** | text put into the page as HTML: `innerHTML`, `dangerouslySetInnerHTML`, `v-html`, `document.write`, Angular `bypassSecurityTrustHtml`, templates that print without escaping (`{{ x\|safe }}`, EJS `<%- %>`, `{{{ }}}`, `autoescape: false`) |
| **Secrets** | real-looking keys (AWS, GitHub, Stripe, OpenAI, Anthropic, Google, Slack, private keys ...), passwords written in code, a committed `.env` file |
| **XXE and ReDoS** | XML readers that load outside files (`noent: true`, external entities); text patterns like `([0-9]+)+` that freeze the server on a crafted input |
| **Broken trust** | login tokens accepted without checking the signature, passwords stored with md5/sha, guessable reset codes (`random`, `Math.random`), files, redirects and server requests chosen by the visitor, whole-request records (`User.create(req.body)`), debug mode, CSRF switched off, tokens in `localStorage` |
| **Open API routes** | routes that create, change or delete data with no visible login check, in Express, Next.js, Flask, FastAPI and Django REST framework |
| **Libraries with known holes** | every exact library version from your lock files, looked up in the free [OSV](https://osv.dev) database (npm, PyPI, Go, Cargo, RubyGems, Composer, Maven, NuGet, Pub), with the version to update to |

An **alarm** means the danger is clear (visitor input flows straight into a query, a real key is in the code, a
critical hole in a library you list). The rest are **decisions** for a person.

**Tested on real vulnerable apps:** the six training apps security teams use - OWASP NodeGoat, OWASP Juice Shop,
DVNA, PyGoat, DVPWA and Vulpy. Arachnid found **42 of their 44 documented code-level holes**. And on about 23,000
files of professional code it raised **zero** false alarms. To keep the library lookup off: `"vulncheck": false` in
`arachnid.config.json`, or `ARACHNID_OFFLINE=1`.

What it cannot do: it reads code, it does not attack your running app, and it cannot know your business rules (who
may see whose data). For an app that handles money or personal data, it does not replace a professional security review.

## Shorter code, the same product (slim)

AI assistants often write ten lines where three do the same. `python arachnid.py slim` finds those places and offers
the shorter version - **only when it can prove the program stays exactly the same**:

- **Python:** every rewrite is one of a small set of rules whose sameness is known (`if x: return True / else:
  return False`, a loop that only appends, a search loop that becomes `any()` / `all()`, a value stored only to be
  returned ...), and the new file must reduce to exactly the same "canonical" program as the old one.
- **JavaScript / TypeScript:** esbuild must read the old and the new file as the same program.
- **Never touched, on purpose:** code with your comment in it, lines that would become hard to read, test files, and
  every trap that only LOOKS shorter: `sum()` of decimals (since Python 3.12 it adds more precisely than a loop),
  `x or default` (wrong for `0` and `""`), reading a getter twice, a dropped `await`, a loop inside `try` or
  `with suppress(...)`, a loop variable used after the loop.

Nothing changes until you approve: `python arachnid.py approve <id>`, then `python arachnid.py apply-approved` checks
the proof again before a file is touched (`undo` puts it back).

**With an AI:** `python arachnid.py slim --ai` sends long functions to an AI together with the
[Ponytail](https://github.com/DietrichGebert/ponytail) rules ("the smallest correct solution"). Arachnid never
trusts the answer. Each one is either **proven** the same program, or **tested side by side**: the old and the new
function run on hundreds of inputs and must give identical results, result types, errors, printed output and changes
to the inputs - with at least 90% of the lines of both versions actually run. Everything else is thrown away. Set
`ARACHNID_AI_CMD` (any AI command line, for example `claude -p`) or `ANTHROPIC_API_KEY`; the key is never stored.

Measured on real libraries: see [Proof](PROOF.md#results-on-real-code).
