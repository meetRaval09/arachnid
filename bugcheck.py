#!/usr/bin/env python3
"""
ARACHNID - BUG HUNTER  (looks only, never changes anything)
===========================================================
    python bugcheck.py [folder]
    python bugcheck.py [folder] --rules        list every rule with an example

The other checks find code that is BROKEN (it does not even run) or USELESS (it does nothing).  This one hunts the
worst kind: code that runs perfectly, shows no error, and quietly does the WRONG thing.

    if answer == "yes" or "y":          always true - "y" on its own counts as true
    items = items.sort()                items is now None - sort() changes the list and returns nothing
    name.strip()                        does nothing - the cleaned text is thrown away
    return                              (in JavaScript, a line break after return returns NOTHING)
        total
    document.getElementById("#menu")    finds nothing - the # belongs to CSS selectors, not ids
    width: 100;                         ignored by the browser - 100 what? px? %?

Languages: Python, JavaScript, TypeScript, HTML, CSS, JSON, Markdown, C.

Nothing is ever changed.  Every finding is a DECISION for a person (or an IDEA for small polish), because fixing a
logic mistake changes what the program does - only the owner knows what was meant.  Each rule was chosen so that
it is almost never wrong: if a case could reasonably be intended, it is left alone.
"""
import argparse
import ast
import json
import os
import posixpath
import re
import subprocess
import sys
import urllib.parse
from html.parser import HTMLParser
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import dedupe  # noqa: E402
import ledger  # noqa: E402

MAX_SIZE = 1_500_000
TEST_PATH = re.compile(r"(^|/)(tests?|__tests__|spec|specs|e2e|cypress|fixtures?|mocks?)(/|$)|(^|/)test_[^/]*$|(^|/)tests?\.[jt]sx?$|"
                       r"_test\.py$|\.(test|spec)\.[jt]sx?$", re.I)

# kind: (pile, title, why it matters, what to do)        pile: "decision" (warning) or "idea" (info)
RULES = {
    # ---------------------------------------------------------------- Python
    "py-or-literal": ("decision", "a condition that is always true",
                      "`x == \"a\" or \"b\"` means `(x == \"a\") or \"b\"`, and \"b\" on its own always counts as true",
                      "write `x == \"a\" or x == \"b\"`, or `x in (\"a\", \"b\")`"),
    "py-none-result": ("decision", "a value that is always None",
                       "sort(), append(), extend(), reverse(), insert() and random.shuffle() change the list in place and give back None",
                       "call it on its own line, or use sorted(...) / a copy if you need the result"),
    "py-no-effect": ("decision", "a line that does nothing",
                     "text is never changed in place: strip(), lower(), replace() ... give back a NEW text, and here it is thrown away",
                     "keep the result, e.g. `name = name.strip()`"),
    "py-missing-self": ("decision", "a method that crashes when it is called",
                        "a function inside a class gets the object as its first value; with no parameters at all, calling it fails",
                        "add `self` as the first parameter, or mark it @staticmethod"),
    "py-method-not-called": ("decision", "a test that is always true",
                             "the method is named but not called (no brackets), and a method itself always counts as true",
                             "add the brackets: `if self.is_valid():`"),
    "py-return-in-init": ("decision", "a crash when the object is created",
                          "__init__ must not return a value - Python raises TypeError",
                          "remove the value from the return, or move the logic out of __init__"),
    "py-return-in-finally": ("decision", "an error that silently disappears",
                             "return / break / continue inside `finally` throws away any error that was on its way out",
                             "move it out of the finally block"),
    "py-unreachable": ("decision", "code that can never run",
                       "it comes right after a return / raise / break / continue in the same block",
                       "remove it, or move it before that line if it was meant to run"),
    "py-missing-f": ("decision", "text that shows {name} literally",
                     "the text has {placeholders} with names from this function, but no f in front, so the braces are printed as they are",
                     "put an f before the quote: f\"...\""),
    "py-len-impossible": ("decision", "a length check that never changes anything",
                          "a length is never below 0, so `len(x) < 0` is always false and `len(x) >= 0` always true",
                          "check what was meant - usually `== 0` or `> 0`"),
    "py-off-by-one": ("decision", "a loop that goes one step too far",
                      "range(len(x) + 1) reaches the position len(x), which does not exist - IndexError on the last step",
                      "use range(len(x))"),
    "py-float-equal": ("decision", "a decimal comparison that can fail",
                       "decimals like 0.1 or 19.99 are stored approximately, so `==` can be false although the numbers look equal",
                       "compare with a small tolerance (math.isclose), or use whole numbers (paise/cents) or Decimal"),
    "py-loop-never-ends": ("decision", "a loop that never ends",
                           "the loop checks a variable that is never changed inside the loop, and nothing inside stops it",
                           "change the variable inside the loop (e.g. `i += 1`), or add a break"),
    "py-input-unchecked": ("decision", "a crash on unexpected input",
                           "int(input()) / float(input()) stops the program with ValueError as soon as someone types a letter",
                           "wrap it in try/except ValueError and ask again"),
    "py-bare-except": ("idea", "errors (and Ctrl+C) silently swallowed",
                       "`except:` with only `pass` hides every error - even the ones you need to know about",
                       "catch the specific error you expect, or at least log it"),
    "py-self-assign": ("idea", "an assignment that does nothing",
                       "a variable is set to itself", "check which value was meant"),
    "py-stale-default": ("decision", "a default value that never updates",
                         "defaults are calculated ONCE, when the function is created - every later call gets that same old time / id / random value",
                         "use `=None` and calculate the value inside the function"),
    "py-exception-not-raised": ("decision", "an error that is created but never raised",
                                "the error object is made and thrown away - the program just continues",
                                "add `raise` in front"),
    "py-modify-while-looping": ("decision", "a loop that skips or repeats items",
                                "the list is changed while the loop walks over it, so items are skipped (remove) or the loop grows (append)",
                                "loop over a copy: `for x in list(items):`, or build a new list"),
    "py-float-index": ("decision", "a crash when this position is used",
                       "`/` always gives a decimal (5/2 = 2.5), and a decimal cannot be a position in a list",
                       "use `//` for whole-number division"),
    "py-find-gt-zero": ("idea", "a search that misses the first position",
                        "find()/index() give 0 when the match is at the very start, and `> 0` treats that as 'not found'",
                        "use `>= 0`, `!= -1`, or `in`"),
    "py-falls-through": ("decision", "a function that sometimes returns nothing",
                         "some paths return a value, but if none of the conditions match the function ends and gives back None",
                         "add a final return (or raise) for the remaining cases"),
    "py-breakpoint-left": ("decision", "a debugger pause left in the code",
                           "breakpoint() / pdb.set_trace() STOPS the program and waits for someone to type at the keyboard - "
                           "a server, a scheduled job or a test run simply hangs",
                           "remove the line (it was only needed while you were hunting the bug)"),
    "py-remote-debug-left": ("decision", "a remote debugger switched on in the code",
                             "debugpy.listen() / a remote pdb opens a network door: whoever reaches that port can look inside "
                             "the running program and run code in it",
                             "remove it, or only switch it on from an environment variable on your own computer"),
    "py-except-pass": ("idea", "errors silently swallowed",
                       "`except Exception: pass` hides every error from this block, so if it breaks, nobody ever finds out why",
                       "at least log it (`logging.exception(...)`), catch only the error you expect, or add a comment saying why it is safe"),
    "py-assert-guard": ("decision", "a safety check written with assert",
                        "Python skips every assert when it runs with -O (optimised mode), so this check silently disappears",
                        "use `if not ...: raise PermissionError(...)` (or ValueError) instead of assert"),
    "py-debug-print": ("idea", "debugging prints left in the code",
                       "prints like `print(f\"{x=}\")` or `print(\"here\")` were written while hunting a bug and now show up for every user",
                       "remove the ones that were only for debugging, or use logging.debug()"),
    "py-debug-logging": ("idea", "logging left at DEBUG level",
                         "DEBUG level writes every internal detail to the log - slow, noisy, and it can leak private data",
                         "use INFO by default and switch DEBUG on from a setting or a --verbose option"),
    # ---------------------------------------------------------------- JavaScript / TypeScript
    "js-assign-in-condition": ("decision", "a condition that changes a value instead of comparing it",
                               "a single = puts a value in; the condition then only checks that value",
                               "use === to compare (or wrap in extra brackets if the assignment is intended)"),
    "js-nan-compare": ("decision", "a NaN check that never works",
                       "NaN is never equal to anything, not even to NaN", "use Number.isNaN(x)"),
    "js-bad-typeof": ("decision", "a typeof check that is always false",
                      "typeof only ever gives: undefined, object, boolean, number, bigint, string, symbol, function",
                      "fix the spelling of the type name"),
    "js-or-literal": ("decision", "a condition that is always true",
                      "`x === \"a\" || \"b\"` means `(x === \"a\") || \"b\"`, and \"b\" alone always counts as true",
                      "write `x === \"a\" || x === \"b\"`, or `[\"a\", \"b\"].includes(x)`"),
    "js-new-literal-compare": ("decision", "a comparison that is never true",
                               "`[]` and `{}` create a NEW empty list/object, which is never the same object as x",
                               "to test for empty use x.length === 0 or Object.keys(x).length === 0"),
    "js-typo-property": ("decision", "a misspelled built-in name",
                         "JavaScript does not complain about an unknown property - it is simply undefined, or creates a new useless one",
                         "use the correct spelling"),
    "js-length-call": ("decision", "a crash: length is not a function",
                       "`.length` is a number, not something you call", "remove the brackets: `.length`"),
    "js-id-selector": ("decision", "an element lookup that always finds nothing",
                       "getElementById wants the bare id (`menu`), and getElementsByClassName the bare class; # and . belong to CSS selectors",
                       "remove the # / . - or use querySelector(\"#menu\")"),
    "js-on-event": ("decision", "an event listener that never fires",
                    "addEventListener uses event names without 'on' (\"click\", not \"onclick\")", "remove the 'on'"),
    "js-return-newline": ("decision", "a return that gives back nothing",
                          "JavaScript ends the statement at a line break after `return`, so the value on the next line is never returned",
                          "start the value on the same line as return: `return (`"),
    "js-fetch-not-awaited": ("decision", "a response used before it arrives",
                             "fetch() gives back a Promise; without await (or .then) the response is not there yet",
                             "write `await fetch(...)`"),
    "js-foreach-async": ("decision", "async work that is not waited for",
                         "forEach does not wait for async functions - the code after it runs before they finish",
                         "use `for (const x of list) { await ... }` or `await Promise.all(list.map(...))`"),
    "js-async-effect": ("decision", "a React effect that cannot clean up",
                        "useEffect must return nothing or a cleanup function; an async function returns a Promise",
                        "define an async function inside the effect and call it"),
    "js-handler-called": ("decision", "a handler that runs immediately",
                          "with brackets the function runs NOW (while the page is drawn / the line runs), and its result becomes the handler",
                          "pass the function itself, or wrap it: `() => handle(x)`"),
    "js-off-by-one": ("decision", "a loop that goes one step too far",
                      "`i <= list.length` reaches list[list.length], which does not exist (undefined)",
                      "use `i < list.length`"),
    "js-no-effect": ("decision", "a line that does nothing",
                     "text and list methods like trim(), toUpperCase(), replace(), filter(), slice() give back a NEW value, and here it is thrown away",
                     "keep the result, e.g. `name = name.trim()`"),
    "js-plus-equals": ("decision", "`=+` where `+=` was probably meant",
                       "`x =+ 1` sets x to 1; it does not add 1", "write `x += 1` (or `x = +y` if a number conversion is meant)"),
    "js-duplicate-case": ("decision", "a switch case that can never run",
                          "the same case value appears twice; only the first one is ever used", "remove or change the duplicate"),
    "js-index-of-gt-zero": ("idea", "a search that misses the first position",
                            "indexOf() gives 0 when the item is first, and `> 0` treats that as 'not found'",
                            "use `>= 0`, `!== -1`, or includes()"),
    "js-bad-month": ("decision", "a date in the wrong month",
                     "months in new Date() count from 0 (January = 0, December = 11); 12 rolls over to January of the next year",
                     "subtract 1 from the month"),
    "js-debugger-left": ("decision", "a `debugger;` left in the code",
                         "for anyone who has the browser's developer tools open, the page FREEZES on this line until they press resume",
                         "remove the line (it was only needed while you were hunting the bug)"),
    "js-empty-catch": ("idea", "an error that is silently swallowed",
                       "an empty catch {} hides every error from this block, so if it breaks, nobody ever finds out why",
                       "at least log it (`console.error(e)`), or add a comment saying why the error is safe to ignore"),
    "js-throw-text": ("idea", "an error thrown as plain text",
                      "`throw \"...\"` throws text, not an Error: there is no record of where it happened, and `e.message` is undefined",
                      "write `throw new Error(\"...\")`"),
    "js-console-timer": ("idea", "a console timer or group that is never closed",
                         "console.time() needs a matching console.timeEnd() with the same name (and group() a groupEnd()), otherwise "
                         "nothing is measured, the console warns, or every later message ends up inside the group",
                         "add the matching timeEnd(\"name\") / groupEnd(), or remove the leftover"),
    "js-console-log-left": ("idea", "debugging messages left in page code",
                            "console.log lines written while hunting a bug show up in every visitor's console",
                            "remove the ones that were only for debugging"),
    "ts-type-error": ("decision", "a TypeScript type error",
                      "TypeScript's own checker (tsc) says this line cannot work as written - the kind of bug that only shows up when it runs",
                      "fix the line so the types match (the message says what TypeScript expected)"),
    "ts-ignore-no-reason": ("idea", "a type error switched off without a reason",
                            "@ts-ignore hides whatever error is on the next line - today's and every future one - and nobody knows why it is there",
                            "fix the error, or use `// @ts-expect-error <why>` so the reason is written down and TypeScript tells you once it is fixed"),
    "ts-nocheck": ("idea", "type checking switched off for a whole file",
                   "@ts-nocheck turns TypeScript off for every line of this file, so its bugs are never caught",
                   "remove it and fix the errors it was hiding, one by one"),
    "test-only-left": ("decision", "a test run narrowed to one test",
                       "`.only` (or fit / fdescribe) was left in after debugging a test: the test runner now runs ONLY this one and silently "
                       "skips every other test in the file - the run still looks green",
                       "remove `.only` (write `it(` instead of `it.only(`)"),
    "node-inspect-left": ("decision", "the Node.js debugger switched on for the real server",
                          "--inspect opens a debugging port: anyone who can reach it can look inside the running server and run code in it. "
                          "--inspect-brk also freezes the app on its first line until a debugger connects",
                          "remove --inspect from this start command; keep it in a separate `debug` script you run on your own computer"),
    "sourcemap-public": ("idea", "your original source code is published with the site",
                         "this build setting puts source maps on the live website, so anyone can read your original code, comments included",
                         "turn them off for the live build, or use `hidden` maps that you upload to your error tracker only"),
    # ---------------------------------------------------------------- C
    "c-leak": ("decision", "memory that is never given back",
               "the memory from malloc/calloc/strdup is not freed, returned or stored before the function ends, so every call loses it for good",
               "call free() on it once you are done with it (before every return)"),
    "c-leak-early-return": ("decision", "a return that forgets to free memory",
                            "this way out of the function skips the free() the other ways out do, so the memory is lost each time it happens",
                            "free it before this return too, or jump to one shared clean-up label (`goto fail;`)"),
    "c-use-after-free": ("decision", "memory used after it was freed",
                         "after free() the memory belongs to the system again and may already hold something else, so reading or writing it "
                         "gives garbage or crashes, sometimes only on other machines",
                         "use it before the free(), or keep what you need (for a list: save `next` first) and then free"),
    "c-double-free": ("decision", "the same memory freed twice",
                      "the second free() corrupts the memory manager: a crash or strange errors later, far from this line",
                      "free it once; set the pointer to NULL right after free() if it can be freed again"),
    "c-no-null-check": ("decision", "new memory used without checking it exists",
                        "malloc/calloc/realloc/strdup give back NULL when no memory is left, and this line then writes through NULL and crashes",
                        "check it first: `if (p == NULL) return ...;`"),
    "c-sizeof-pointer": ("decision", "room for a pointer instead of the thing itself",
                         "sizeof of a pointer is only 4 or 8 bytes, so the memory is too small for what is stored in it and writes run past the end",
                         "use `sizeof(*p)` (the size of what p points to)"),
    "c-realloc-self": ("decision", "a realloc that can lose the old memory",
                       "when realloc fails it gives back NULL and the old memory stays where it was, but `p = realloc(p, n)` has just overwritten "
                       "the only pointer to it: it can never be freed and p is now NULL",
                       "put the result in a new variable first: `tmp = realloc(p, n); if (tmp == NULL) { ... } p = tmp;`"),
    "c-gets": ("decision", "gets() can never be used safely",
               "gets() cannot be told how big the buffer is, so any line longer than it writes over the memory next to it; it was removed from C in 2011",
               "use `fgets(buf, sizeof(buf), stdin)` (and remove the '\\n' it keeps)"),
    "c-overflow": ("decision", "text from outside copied into a fixed-size box",
                   "the text comes from the user, the command line or the environment, so it can be any length; when it is longer than the "
                   "array, the copy writes past its end - the classic buffer overflow attackers use",
                   "use `snprintf(buf, sizeof(buf), ...)`, or check `strlen()` against `sizeof(buf)` before copying"),
    "c-overflow-param": ("idea", "a copy that trusts the caller's text length",
                         "this function copies text it was given into a fixed-size array without checking its length; it is safe only "
                         "while every caller passes short text",
                         "use `snprintf(buf, sizeof(buf), \"%s\", text)`, or check `strlen(text) < sizeof(buf)` first"),
    "c-scanf-no-width": ("decision", "scanf reading text with no size limit",
                         "`%s` (and `%[...]`) keeps writing until the input word ends, however long it is, so a long input overflows the buffer",
                         "give a width one less than the buffer: `%31s` for `char buf[32]`"),
    "c-format-string": ("decision", "outside text used as a printf format",
                        "printf reads `%` in its first text as instructions: a `%s` or `%n` typed by a user makes it read or even write memory",
                        "print it as data: `printf(\"%s\", text)` or `fputs(text, stdout)`"),
    "c-off-by-one": ("decision", "a loop that runs one step too far",
                     "an array of N has places 0 to N-1; with `<=` the last turn uses place N, which belongs to something else",
                     "use `<` instead of `<=`"),
    "c-strlen-no-room": ("decision", "no room for the end-of-text marker",
                         "strlen() does not count the '\\0' that ends every C string, and strcpy writes it anyway, one byte past the memory",
                         "allocate `strlen(s) + 1`"),
    "c-assign-in-condition": ("decision", "`=` where `==` was meant",
                              "a single = puts the value into the variable, and the condition is then true whenever that value is not 0 - "
                              "so the check never really compares anything",
                              "use `==` to compare; if you do mean to assign, wrap it in extra brackets: `if ((x = f()))`"),
    "c-empty-body": ("decision", "a stray semicolon that empties an if or loop",
                     "`if (x);` - the `;` is a complete (empty) statement, so it is all the if controls; the block below runs every time",
                     "remove the `;` after the closing bracket"),
    "c-fallthrough": ("decision", "a switch case with no break",
                      "without `break` the program does not stop at the end of a case: it runs straight on into the next case's lines too",
                      "add `break;` at the end of the case, or a `/* fall through */` comment if it is meant"),
    "c-fopen-no-null-check": ("decision", "a file used without checking it opened",
                              "fopen gives back NULL when the file is missing, locked or not allowed, and the next file call then crashes",
                              "check it first: `if (f == NULL) { perror(path); return -1; }`"),
    "c-file-leak": ("decision", "a file that is never closed",
                    "every open file uses one of a limited number of slots, and text written to it may sit unsaved in memory until fclose; "
                    "a program that keeps doing this runs out of files or loses data",
                    "call fclose() when you are done with it"),
    "c-file-leak-early-return": ("decision", "a return that leaves a file open",
                                 "this way out of the function skips the fclose() the other ways out do, so the file stays open (and anything "
                                 "written may not be saved)",
                                 "close it before this return too, or jump to one shared clean-up label"),
    "c-debug-print": ("idea", "debugging prints left in the code",
                      "prints like `printf(\"here\\n\")` were written while hunting a bug and now show up for every user",
                      "remove them, or keep them only inside `#ifdef DEBUG ... #endif`"),
    "c-pause-left": ("decision", "a \"press any key\" pause left in the program",
                     "`system(\"pause\")` and a bare `getch();` only keep a console window open while testing; for anyone else the program "
                     "stops and waits, `system` starts a whole command shell, and `pause` does not even exist outside Windows",
                     "remove it (run the program from a terminal instead), or keep it only inside `#ifdef DEBUG`"),
    "c-assert-side-effect": ("decision", "real work hidden inside assert()",
                             "assert() is removed completely when the program is built for release (with NDEBUG), so whatever the "
                             "line DOES - read the file, take the lock, move the counter - disappears with it",
                             "do the work on its own line, then check the result: `size_t got = fread(...); assert(got == n);`"),
    "c-assert-check": ("decision", "assert used as the only check that something worked",
                       "malloc, fopen and getenv can fail on any user's machine, but assert is removed in release builds, so there "
                       "the failure is not caught at all",
                       "check it with an if: `if (p == NULL) { ... return -1; }` (keep assert for things that can never happen)"),
    "c-no-include-guard": ("decision", "a header pulled in twice, with no include guard",
                           "a source file includes this header two times (directly or through other headers), so its struct / typedef "
                           "is defined twice and the build fails with confusing 'redefinition' errors",
                           "wrap the whole header in `#ifndef NAME_H` / `#define NAME_H` ... `#endif` (or add `#pragma once` at the top)"),
    "c-include-guard-maybe": ("idea", "a header without an include guard",
                              "another header includes this one, so any file that includes both gets its struct / typedef twice and "
                              "stops compiling - one #include away from breaking",
                              "wrap the whole header in `#ifndef NAME_H` / `#define NAME_H` ... `#endif` (or add `#pragma once` at the top)"),
    "emb-missing-volatile": ("decision", "a variable shared with an interrupt but not volatile",
                             "the compiler may keep a copy of it in a register, so the main loop goes on reading the old value and "
                             "never sees what the interrupt changed",
                             "declare it `volatile`: `volatile bool pressed = false;`"),
    "emb-slow-isr": ("decision", "slow work inside an interrupt",
                     "while an interrupt runs, everything else waits: delay() never ends there (its clock is stopped), Serial can "
                     "lock up, and malloc / String can break the heap that the main code is using",
                     "only set a flag or save a value in the interrupt, and do the printing / waiting / memory work in loop()"),
    "emb-torn-read": ("decision", "a shared value read in two halves",
                      "this chip moves only one byte at a time, so the interrupt can change the value between the halves - you "
                      "get a mix of the old and new number (a rare, random glitch)",
                      "copy it with interrupts paused: `noInterrupts(); unsigned long c = count; interrupts();` (or ATOMIC_BLOCK)"),
    "emb-millis-overflow": ("decision", "a timer check that breaks after 49 days",
                            "millis() (and HAL_GetTick() on an STM32) counts up to 4,294,967,295 and then starts again at 0; "
                            "`millis() > start + 1000` is then "
                            "wrong for a while, so the device stops (or never stops) doing things on time",
                            "always compare the time that passed: `if (millis() - start >= 1000)`"),
    "emb-millis-type": ("decision", "the time stored in a too-small variable",
                        "millis() gives an unsigned long; putting it into an int, long or float makes it overflow (or lose "
                        "precision) much sooner, and time checks start failing",
                        "store times in `unsigned long` (or uint32_t)"),
    "emb-wait-forever": ("decision", "waiting forever for a pin, a sensor or a flag",
                         "if the button, sensor, network or interrupt never answers (a loose wire, a dead part), the device "
                         "hangs on this line and never recovers",
                         "add a time limit: `unsigned long t = millis(); while (!ready && millis() - t < 500) {}` and handle the failure"),
    "emb-string-in-loop": ("decision", "a String built again and again in loop()",
                           "each String + or new String asks for heap memory; on a 2 KB board the free memory slowly breaks into "
                           "small pieces, and after hours or days the board crashes or resets",
                           "use a fixed char buffer and snprintf(), or call `.reserve()` once in setup()"),
    "emb-heap-in-loop": ("idea", "heap memory asked for on every turn of loop()",
                         "String building, malloc or new in loop() runs thousands of times a second; over days the free memory can "
                         "break into pieces even on bigger boards",
                         "reuse one buffer made in setup(), or use a fixed char array and snprintf()"),
    "emb-int-overflow": ("decision", "a number too big for an int on this board",
                         "on an Uno (and other 8-bit boards) an int holds only up to 32,767, and `60 * 1000` is worked out as an int "
                         "before it is stored - it becomes -5,536, so the timing is wrong",
                         "mark one number as long: `60 * 1000UL` (or `60000UL`)"),
    "emb-interrupt-number": ("decision", "a pin number given where an interrupt number is expected",
                             "attachInterrupt() takes the interrupt number, not the pin: on an Uno pin 2 is interrupt 0 and pin 3 is "
                             "interrupt 1, so this watches the wrong pin (or none at all)",
                             "write `attachInterrupt(digitalPinToInterrupt(pin), ...)`"),
    "emb-isr-no-iram": ("decision", "an interrupt function that is not kept in fast memory",
                        "on an ESP32 / ESP8266 the program normally runs from flash; while the flash is busy (Wi-Fi, saving "
                        "settings) an interrupt outside IRAM cannot run and the board crashes and restarts",
                        "mark the interrupt function `void IRAM_ATTR name()`"),
    "emb-cubemx-outside-user-code": ("decision", "code written outside the USER CODE markers",
                                     "STM32CubeMX rewrites this file every time you change a setting and press Generate Code; "
                                     "everything outside `/* USER CODE BEGIN ... */` and `/* USER CODE END ... */` is deleted",
                                     "move these lines between a USER CODE BEGIN / END pair"),
    "emb-uart-not-rearmed": ("decision", "a UART receive that is started only once",
                             "HAL_UART_Receive_IT() listens for one message only; the callback runs, and if it does not start the "
                             "receive again, every byte after the first message is lost",
                             "call HAL_UART_Receive_IT(...) again at the end of HAL_UART_RxCpltCallback()"),
    "emb-dma-stack-buffer": ("decision", "a buffer that disappears while it is still being sent",
                             "_IT and _DMA calls return at once and keep sending (or filling) the buffer in the background; this "
                             "buffer lives inside the function, so it is gone - and reused - the moment the function returns",
                             "make the buffer `static` or global, or use the blocking call without _IT / _DMA"),
    "emb-gpio-no-clock": ("decision", "a GPIO port used with its clock switched off",
                          "every STM32 port starts with its clock off; until __HAL_RCC_GPIOx_CLK_ENABLE() runs, HAL_GPIO_Init() "
                          "does nothing and the pin never changes",
                          "call __HAL_RCC_GPIOx_CLK_ENABLE() (x = the port letter) before HAL_GPIO_Init()"),
    "emb-watchdog-not-fed": ("decision", "a watchdog that is started but never fed",
                             "a watchdog restarts the chip unless the program 'feeds' it in time; nothing here ever feeds it, so "
                             "the board restarts again and again",
                             "call HAL_IWDG_Refresh() / wdt_reset() / esp_task_wdt_reset() in the main loop"),
    "emb-wifi-wait": ("idea", "waiting for Wi-Fi with no time limit",
                      "if the router is off or the password changed, the device waits here forever; that is fine when it can do "
                      "nothing without the network, but any sensor, relay or display it also runs stops until the network is back",
                      "give up after a while: `unsigned long t = millis(); while (WiFi.status() != WL_CONNECTED && millis() - t < "
                      "15000) delay(500);` and carry on offline (or restart)"),
    "emb-wifi-password": ("decision", "a Wi-Fi or MQTT password written in the code",
                          "anyone who can see the code (a public GitHub repo, a shared zip) can join your network or your broker",
                          "move it to a secrets file that is not uploaded (arduino_secrets.h listed in .gitignore)"),
    "emb-mqtt-no-loop": ("decision", "an MQTT client that is never given time to run",
                         "the client only reads messages and answers the broker's 'are you there?' while its loop() / poll() runs; "
                         "without it, nothing subscribed ever arrives and the broker drops the connection",
                         "call `client.loop();` (PubSubClient) or `mqttClient.poll();` (ArduinoMqttClient) in loop()"),
    "c-handle-leak": ("decision", "a directory, socket or file descriptor that is never closed",
                      "a program may only hold about 1024 of these at once; a server that leaks one per request stops accepting "
                      "connections after a while",
                      "close() / closedir() it on every way out of the function"),
    "c-leak-loop": ("decision", "memory asked for on every turn of a loop",
                    "each turn overwrites the pointer from the turn before without freeing it, so a long loop eats memory until the program "
                    "is killed",
                    "free / delete it at the end of each turn, or ask for it once before the loop"),
    "c-leak-overwrite": ("decision", "new memory put in a pointer that still held memory",
                         "the pointer was the only way to reach the old block; once it points somewhere new, the old block can never be "
                         "freed",
                         "free() / delete the old block first, or use a second pointer"),
    "cpp-delete-mismatch": ("decision", "memory given back the wrong way",
                            "new[] must be paired with delete[], new with delete and malloc with free; mixing them is undefined "
                            "behaviour - destructors can be skipped and the heap corrupted",
                            "use the matching pair, or better a std::vector / std::unique_ptr"),
    "cpp-thread-not-joined": ("decision", "a thread that is never joined",
                              "destroying a std::thread that is still joinable calls std::terminate(), which stops the whole program",
                              "call .join() (or .detach()) before it goes out of scope, or use std::jthread"),
    "cpp-no-destructor": ("decision", "a class that owns memory but never gives it back",
                          "the class gets memory with new, but without a destructor nothing ever deletes it",
                          "add a destructor that deletes it - or hold it in a std::unique_ptr / std::vector and let C++ do it"),
    "cpp-no-virtual-dtor": ("decision", "a base class without a virtual destructor",
                            "deleting a derived object through a base-class pointer only runs the base destructor; the derived part "
                            "(and anything it owns) leaks - formally it is undefined behaviour",
                            "add `virtual ~Base() = default;` to the base class"),
    "cpp-erase-in-loop": ("decision", "erase() inside a loop that keeps using the old iterator",
                          "erase makes the iterator it was given invalid; the loop's ++it then walks through freed memory",
                          "write `it = c.erase(it);` and only do ++it when nothing was erased"),
    "cpp-modify-in-range-for": ("decision", "a container changed while a range-for walks over it",
                                "adding or removing items can move the container's memory, so the loop's hidden iterator points at "
                                "freed memory",
                                "collect the changes and apply them after the loop, or loop with an index"),
    "cpp-dangling-element-ref": ("decision", "a reference into a vector kept while the vector grows",
                                 "push_back / insert / resize may move all of the vector's items to new memory; references, pointers and "
                                 "iterators taken before then point at freed memory",
                                 "take the reference again after the vector grows, keep an index instead, or reserve() first"),
    "cpp-remove-no-erase": ("decision", "std::remove without erase",
                            "std::remove only shifts the kept items to the front; the container keeps its size and the removed items "
                            "are still at the end",
                            "`v.erase(std::remove(v.begin(), v.end(), x), v.end());` (or std::erase in C++20)"),
    "cpp-index-past-end": ("decision", "a loop that reads one item past the end",
                           "valid positions are 0 to size()-1; `i <= size()` also reads position size(), which is not part of the "
                           "container",
                           "use `i < v.size()`"),
    "cpp-size-minus-one": ("decision", "size() - 1 on a container that can be empty",
                           "size() is unsigned: for an empty container size() - 1 is not -1 but about 18 quintillion, so the loop runs "
                           "far past the end",
                           "check `!v.empty()` first, or write `i + 1 < v.size()`"),
    "cpp-dangling-cstr": ("decision", "a pointer into a temporary string",
                          "the temporary string is destroyed at the end of the line, so the pointer / string_view points at freed "
                          "memory",
                          "keep the std::string in a named variable for as long as you use its c_str()"),
    "cpp-use-after-move": ("decision", "a variable used after its contents were moved away",
                           "after std::move(x) the object is in an unspecified state (a string or vector is usually empty), so the "
                           "later use reads nothing or garbage",
                           "use it before the move, or give it a new value first"),
    "cpp-sort-nonstrict": ("decision", "a sort comparator that says true for equal items",
                           "std::sort needs a strict ordering (<, not <=); with <= it can read past the end of the array and crash",
                           "use < (or >) in the comparator"),
    "cpp-accumulate-int": ("decision", "a sum of decimals that throws the decimals away",
                           "std::accumulate's running total has the type of its start value; 0 is an int, so every decimal number is cut "
                           "to a whole number",
                           "start from 0.0 (or 0.0f)"),
    "cpp-map-index-lookup": ("idea", "map[key] used only to look",
                             "operator[] inserts the key with an empty value when it is missing, so a check quietly grows the map (and "
                             "does not compile on a const map)",
                             "use find(), count() or contains() to only look"),
    "c-fallthrough-maybe": ("idea", "a switch case that runs into the next one",
                            "there is no `break` at the end of this case, so the next case's lines run too; that can be meant, but then "
                            "C programmers mark it so readers (and the compiler) know",
                            "add `break;`, or a `/* fall through */` comment if running on is intended"),
    "c-uninitialized": ("decision", "a variable used before it has a value",
                        "a local variable in C starts with whatever bytes were left in memory, so reading it before setting it gives "
                        "random results that change from run to run",
                        "give it a starting value where it is declared, e.g. `int total = 0;`"),
    "c-format-mismatch": ("decision", "printf told the wrong type",
                          "printf trusts the % code, not the variable: `%d` with a long, double or size_t reads the wrong number of "
                          "bytes and prints nonsense (or crashes)",
                          "use the matching code: %d int, %ld long, %zu size_t, %f double, %s text, %p pointer"),
    "c-macro-parens": ("decision", "a macro without brackets",
                       "a macro pastes text, it does not calculate first: with `#define SQ(x) x*x`, SQ(1+2) becomes 1+2*1+2 = 5, not 9",
                       "put brackets around every parameter and around the whole result: `#define SQ(x) ((x) * (x))`"),
    # ---------------------------------------------------------------- HTML
    "html-duplicate-id": ("decision", "the same id twice on one page",
                          "an id must be unique; scripts and labels only ever find the first element", "give each element its own id"),
    "html-duplicate-attribute": ("decision", "an attribute written twice on one tag",
                                 "the browser keeps only the first one and silently ignores the other", "keep one"),
    "html-label-target": ("decision", "a label connected to nothing",
                          "<label for=\"x\"> needs an element with id=\"x\"; clicking the label does nothing and screen readers cannot connect them",
                          "make the for and the id match"),
    "html-negative-number": ("decision", "a number field that accepts negative values",
                             "a quantity, price or amount field without min lets people type -5 (the browser accepts it)",
                             "add min=\"0\" (or min=\"1\") - and check it again on the server"),
    "html-button-submits": ("decision", "a button that also submits the form",
                            "inside a <form>, a <button> without type is a SUBMIT button - clicking it reloads/sends the page as well as running onclick",
                            "add type=\"button\" if it should only run its script"),
    "html-bad-input-type": ("decision", "an input with a misspelled type",
                            "an unknown type silently becomes a plain text box, so its checks (email, number, date ...) are lost",
                            "use one of the real input types"),
    "html-bad-script-type": ("decision", "a script that never runs",
                             "a script with an unknown type is ignored by the browser", "use type=\"module\" or leave type out"),
    "html-missing-element": ("decision", "a script looks for an element that does not exist",
                             "no page or component in the project has this id, so the lookup gives null and the next line crashes",
                             "fix the id, or add the element"),
    "html-missing-function": ("decision", "a click that calls a function that does not exist",
                              "no script in the project defines this function, so the click shows an error in the console and does nothing",
                              "fix the name, or add the function"),
    "html-p-closed-early": ("decision", "a block inside a paragraph",
                            "a <p> cannot hold blocks such as <div>, <ul>, <table> or headings: the browser silently ENDS the "
                            "paragraph before the block, so the block is no longer inside it (its paragraph styles are lost) "
                            "and the later </p> becomes an extra empty paragraph",
                            "change the <p> to a <div>, or close the paragraph before the block"),
    "html-link-in-link": ("decision", "a link inside a link",
                          "links cannot be nested: the browser ENDS the first link where the second one starts, so part of "
                          "what you meant to be clickable is not", "close the first link before the second, or use one link"),
    "html-form-in-form": ("decision", "a form inside a form",
                          "the browser IGNORES the inner <form> tag completely: its fields are sent with the OUTER form, "
                          "to the outer form's address", "close the first form before starting the second"),
    "html-button-in-button": ("decision", "a button inside a button",
                              "the browser ENDS the first button where the second one starts, so the page does not have the "
                              "shape you wrote", "close the first button before the second"),
    "html-interactive-inside": ("idea", "something clickable inside a button or link",
                                "a link, button or form field inside a <button> or <a> is not allowed; which one receives the "
                                "click differs between browsers, and screen readers announce it badly",
                                "put them next to each other instead of one inside the other"),
    "html-li-outside-list": ("decision", "a list item without a list",
                             "an <li> must be inside <ul>, <ol> or <menu>; on its own it is laid out wrongly and screen "
                             "readers do not treat it as a list", "wrap the items in <ul> (or <ol>)"),
    "html-self-closing": ("decision", "a tag that cannot close itself",
                          "in HTML the / in <div /> is IGNORED: the element stays open and swallows everything after it "
                          "(only empty elements like <br>, <img>, <input> may be written this way)",
                          "write the closing tag: <div></div>"),
    "html-outside-table-cell": ("decision", "content that the browser moves OUT of the table",
                                "text or elements placed directly inside <table> or <tr> (not inside a <td>/<th>) are "
                                "taken out and shown ABOVE the table - View Source and Inspect disagree",
                                "put it inside a <td> / <th>, or in a <caption>"),
    "html-unclosed-quote": ("decision", "an attribute quote that never closes",
                            "everything up to the next quote mark - including other tags - is swallowed into this "
                            "attribute, so those tags disappear from the page", "add the missing closing quote"),
    "html-stray-character": ("decision", "a stray character shown on the page",
                             "an extra > or quote after a tag is shown to visitors as text (or becomes a broken attribute)",
                             "remove the extra character"),
    "html-bad-entity": ("decision", "a character code the browser does not know",
                        "an unknown &code; is shown literally on the page (for example the text '&nbps;')",
                        "fix the spelling of the code"),
    "html-ambiguous-entity": ("decision", "text that the browser turns into a symbol",
                              "browsers read some codes even without the ; at the end, so '&copy2024' shows as '\u00a92024' "
                              "and '&reg=1' as '\u00ae=1'", "write & as &amp; in this text"),
    "css-table-tr": ("decision", "a style or selector for table rows that never matches",
                     "browsers always put rows inside a <tbody> (even if you did not write one), so `table > tr` finds "
                     "nothing", "use `table tr` or `table > tbody > tr`"),
    "html-boolean-false": ("decision", "boolean attribute is present - it stays active",
                           "for disabled, checked, hidden, required ... only whether the attribute is THERE counts; "
                           "disabled=\"false\" still disables", "remove the attribute to switch it off"),
    "html-data-case": ("decision", "a data- attribute with capital letters, read from a script",
                       "HTML turns attribute names into lowercase, so data-userId becomes data-userid and the script's "
                       "dataset.userId is undefined", "write it data-user-id (it is then read as dataset.userId)"),
    "html-file-form": ("decision", "a file upload form that sends only the file NAME",
                       "a form with a file field needs method=\"post\" and enctype=\"multipart/form-data\"; without them "
                       "the server receives the name of the file but not the file", "add method=\"post\" enctype=\"multipart/form-data\" to the <form>"),
    "html-field-no-name": ("decision", "a form field whose value is never sent",
                           "when the form is submitted, only fields with a name are sent to the server", "add name=\"...\" to the field"),
    "html-tag-in-head": ("decision", "a visible tag inside <head>",
                         "the browser ENDS <head> at this tag, so the head tags written after it (meta, link, title ...) "
                         "end up in the body, where some of them no longer work", "move the tag into <body>"),
    "html-end-br": ("decision", "</br> adds an extra line break",
                    "there is no closing tag for <br>; browsers read </br> as ANOTHER <br>", "write <br>"),
    "html-nested-quote": ("decision", "a quote inside an attribute that cuts it short",
                          "a \" inside a \"...\" value ends the value there; the rest becomes broken attributes",
                          "write the inner quotes as &quot; or use ' around the value"),
    "text-garbled": ("decision", "garbled characters in the text",
                     "text like \u00e2\u20ac\u2122 is what \u2019 or \u00e9 turn into when a file is saved in one character "
                     "encoding and read in another; visitors see the garbage", "retype the character, and save the file as UTF-8"),
    "html-no-charset": ("idea", "the page does not say its character encoding",
                        "the page has letters outside plain English; without <meta charset=\"utf-8\"> some servers make them "
                        "show as garbage (\u00e2\u20ac\u2122)", "add <meta charset=\"utf-8\"> as the first tag in <head>"),
    "html-list-child": ("idea", "something other than <li> directly inside a list",
                        "only <li> belongs directly inside <ul> / <ol>; screen readers count the items wrongly",
                        "wrap it in an <li>"),
    "html-heading-skip": ("idea", "a heading level is skipped",
                          "headings work like a table of contents (h1 > h2 > h3); jumping from h1 to h4 confuses screen "
                          "readers and search engines", "use the next level, and change the size with CSS"),
    "html-aria-hidden-focus": ("idea", "a hidden-from-screen-readers element that can still be clicked or tabbed to",
                               "aria-hidden=\"true\" hides it from screen readers, but keyboard users still land on it - "
                               "and hear nothing", "remove aria-hidden, or add tabindex=\"-1\""),
    "html-base-tag": ("idea", "a <base> tag changes every relative path on the page",
                      "all links, pictures and scripts written without a leading / are looked up from the <base> address, "
                      "not next to the page", "make sure that is intended; Arachnid checks only the / paths on this page"),
    "html-bad-media": ("decision", "a stylesheet for a screen type that does not exist",
                       "the browser does not know this media type, so the stylesheet (or @media block) NEVER applies",
                       "fix the spelling (screen, print, all ...)"),
    "html-comment-unclosed": ("decision", "a comment that never closes",
                              "a comment ends only at -->; with '-- >' (a space) or no end, everything after it - tags, "
                              "text, buttons - is hidden inside the comment", "write the end as -->"),
    "html-double-escaped": ("decision", "a character code written twice",
                            "&amp;copy; shows the text '&copy;' on the page instead of the symbol", "write &copy; (only one &amp;)"),
    "html-bad-form-method": ("decision", "a form method that does not exist",
                             "an unknown method is silently treated as GET: the form data is put into the address bar "
                             "instead of being posted", "use method=\"post\" or method=\"get\""),
    "html-bad-button-type": ("decision", "a button with a misspelled type",
                             "an unknown type makes the button a SUBMIT button: clicking it sends the form",
                             "use type=\"button\", \"submit\" or \"reset\""),
    "html-min-max": ("decision", "a field whose minimum is bigger than its maximum",
                     "no value can ever pass the check, so the form can never be sent", "swap or fix min and max"),
    "html-radio-name": ("decision", "one group of radio buttons with two different names",
                        "radio buttons only work as a group when the name is EXACTLY the same; with a different capital "
                        "letter they are separate groups, so the visitor can tick both", "use exactly the same name"),
    "html-multi-selected": ("decision", "two options marked selected",
                            "a list that allows one choice keeps only the LAST selected option", "keep selected on one option"),
    "html-form-shadow": ("decision", "a field named like a form command",
                         "a field called name=\"submit\" (or id) replaces form.submit, so form.submit() in the script "
                         "crashes with 'form.submit is not a function'", "rename the field, e.g. name=\"send\""),
    "html-form-missing": ("decision", "a field or button connected to a form that does not exist",
                          "form=\"...\" must be the id of a form on the page; otherwise the button does nothing",
                          "make form=\"...\" match the form's id"),
    "html-missing-anchor": ("decision", "a link to a place on the page that does not exist",
                            "#name jumps to the element with id=\"name\"; there is none, so the click does nothing",
                            "match the link and the id"),
    "html-missing-page": ("decision", "a link to a page that does not exist",
                          "visitors who click it get a 404 (Not found) page", "fix the link, or add the page"),
    "html-no-scheme": ("decision", "a web address without https://",
                       "without https:// the browser treats www.site.com as a FILE on your own site, and shows 404",
                       "write https://www..."),
    "html-local-path": ("decision", "a path on your own computer",
                        "C:\\... and file:/// paths only exist on the computer that wrote the page; everybody else "
                        "(and the live site) gets nothing", "put the file in the project and use a relative path"),
    "html-module-handler": ("decision", "a click calls a function that is hidden inside a module",
                            "functions in <script type=\"module\"> are NOT visible to onclick=\"...\"; the click shows "
                            "'... is not defined' in the console", "attach the click in the module (addEventListener), or "
                            "add window.NAME = NAME"),
    "html-hidden-price": ("idea", "a price sent from a hidden field",
                          "visitors can change hidden fields (DevTools) and pay any price they like - unless the server "
                          "looks the price up again", "send only the product id, and take the price from the server"),
    "js-value-on-text": ("decision", ".value on an element that has no value",
                         "only form fields (input, select, textarea ...) have .value; on a <span>/<div> reading gives "
                         "undefined and writing changes nothing on screen", "use .textContent"),
    "js-checkbox-value": ("decision", "a checkbox tested with .value",
                          "a checkbox's .value is its fixed text ('on'), never empty, so the test is ALWAYS true",
                          "use .checked"),
    "js-value-plus": ("decision", "a number added to a form value - the result is TEXT",
                      "a form field's .value is always text, so + glues them together: 499 + \"1\" gives \"4991\"",
                      "convert first: Number(x.value) or x.valueAsNumber"),
    "js-storage-object": ("decision", "an object saved to storage as '[object Object]'",
                          "localStorage only keeps text; an object or list is saved as the useless text '[object Object]'",
                          "save JSON.stringify(value), read with JSON.parse(...)"),
    "js-json-not-called": ("decision", "a .json (or .text) that is never called",
                           "without () you get the FUNCTION, not the data, so the next step works with nothing",
                           "write r.json()"),
    "css-missing-time-unit": ("decision", "a time without s or ms",
                              "transition / animation times need a unit; `0.3` alone makes the browser ignore the whole line",
                              "write 0.3s"),
    "css-zindex-no-position": ("idea", "z-index that may have no effect",
                               "z-index only works on positioned elements (position: relative/absolute/fixed/sticky) or "
                               "flex/grid children", "add position: relative if it is needed"),
    "css-undefined-var": ("decision", "a CSS variable that is never defined",
                          "var(--name) with no --name anywhere makes the whole line invalid, so the colour, size or space "
                          "silently disappears", "define the variable, fix its spelling, or give a fallback: var(--name, 8px)"),
    "css-media-no-unit": ("decision", "a screen-size rule without a unit",
                          "(max-width: 600) has no unit, so the browser NEVER applies this block", "write 600px"),
    "css-calc-spacing": ("decision", "calc() needs spaces around + and -",
                         "calc(100%-20px) is read as two numbers with nothing between them, so the whole line is ignored",
                         "write calc(100% - 20px)"),
    "css-line-comment": ("decision", "a // comment in CSS",
                         "CSS has no // comments: the browser reads it as part of the next rule and throws that rule away",
                         "use /* ... */"),
    "css-missing-semicolon": ("decision", "a missing ; between two styles",
                              "without the ; both lines run together into one broken value, and BOTH are ignored", "add the ;"),
    "css-late-import": ("decision", "an @import that is ignored",
                        "@import only works at the very top of a style sheet; after any other rule the browser skips it",
                        "move the @import to the top"),
    "css-bad-keyword": ("decision", "a value this style does not accept",
                        "the browser ignores the whole line when the value is not one it knows (DevTools shows a yellow warning)",
                        "fix the spelling of the value"),
    "css-bad-unit": ("decision", "a size with a unit that does not exist",
                     "units must touch the number and be real units (px, rem, %, s ...); otherwise the whole line is ignored",
                     "fix the unit"),
    "html-old-tag": ("idea", "an outdated HTML tag",
                     "this tag was removed from HTML; it still works in browsers today but may stop, and screen readers "
                     "ignore its meaning", "use CSS instead (text-align, font-family, animation ...)"),
    "html-zoom-blocked": ("idea", "zooming is switched off on phones",
                          "user-scalable=no / maximum-scale=1 stops people with poor eyesight from zooming in",
                          "remove user-scalable=no and maximum-scale from the viewport tag"),
    "html-no-doctype": ("idea", "the page has no <!doctype html>",
                        "without it browsers use 'quirks mode', where some sizes and layouts behave differently", "add <!doctype html> as the first line"),
    "html-no-viewport": ("idea", "the page is not set up for phones",
                         "without <meta name=\"viewport\"> phones show a zoomed-out desktop page",
                         "add <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"),
    "html-no-lang": ("idea", "the page does not say its language",
                     "screen readers and translators guess the language", "add lang=\"en\" (or your language) to <html>"),
    "html-no-title": ("idea", "the page has no title",
                      "the browser tab and search results show the file name instead", "add <title>...</title> in <head>"),
    "html-img-alt": ("idea", "a picture without a description",
                     "screen readers cannot describe it, and nothing is shown if it fails to load", "add alt=\"...\" (alt=\"\" for decoration)"),
    # ---------------------------------------------------------------- CSS
    "css-unknown-property": ("decision", "a misspelled style property",
                             "the browser silently skips properties it does not know, so this style never applies",
                             "use the correct property name"),
    "css-bad-color": ("decision", "a colour the browser cannot read",
                      "a # colour needs 3, 4, 6 or 8 digits from 0-9 and a-f; anything else is ignored", "fix the colour code"),
    "css-missing-unit": ("decision", "a size without a unit",
                         "apart from 0, sizes need a unit (px, rem, %, ...); `width: 100` is ignored by the browser",
                         "add the unit, e.g. 100px"),
    "css-duplicate-property": ("idea", "the same property twice in one rule",
                               "only the last one counts, so the first value never shows", "keep the one you want"),
    # ---------------------------------------------------------------- JSON
    "json-duplicate-key": ("decision", "the same key twice",
                           "only the LAST value is kept; the other one is silently thrown away", "keep one key"),
    "json-missing-file": ("decision", "package.json points to a file that does not exist",
                          "`npm start` (or importing the package) fails because this file is not there", "fix the path"),
    "json-bad-package-name": ("decision", "a package name npm refuses",
                              "npm package names must be lowercase, without spaces", "use lowercase letters, numbers, - and _"),
    "json-unpinned": ("idea", "a dependency without a version",
                      "\"*\" or \"latest\" installs whatever is newest, so tomorrow's install can break without any change on your side",
                      "use a version range such as ^1.2.3"),
    # ---------------------------------------------------------------- Markdown
    "md-broken-link": ("decision", "a link or picture to a file that does not exist",
                       "readers get a 404 page or a broken picture", "fix the path"),
    "md-broken-anchor": ("decision", "a link to a heading that does not exist",
                         "the link jumps nowhere", "match the heading text (lowercase, spaces become -)"),
    "md-unclosed-fence": ("decision", "a code block that never ends",
                          "everything after the opening ``` is shown as code", "add the closing ```"),
    "md-heading-space": ("decision", "a heading that is shown as plain text",
                         "a heading needs a space after the # (`# Title`, not `#Title`)", "add the space"),
    "md-link-gap": ("decision", "a link that is shown as plain text",
                    "there must be no space between ] and ( in [text](link)", "remove the space"),
    "md-link-space": ("decision", "a link with a space in its address",
                      "a space ends the address, so the link is cut off", "write the space as %20, or rename the file"),
}



def _uses_electron(root):
    try:
        pj = json.loads((Path(root) / "package.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return False
    return isinstance(pj, dict) and any(isinstance(pj.get(k), dict) and "electron" in pj[k] for k in ("dependencies", "devDependencies"))

def add(out, rel, line, kind, detail):
    out.append({"file": rel, "line": int(line or 0), "kind": kind, "detail": detail})


# =================================================================================================== Python
STR_NO_EFFECT = {"strip", "lstrip", "rstrip", "lower", "upper", "title", "capitalize", "casefold", "swapcase", "zfill",
                 "center", "ljust", "rjust", "removeprefix", "removesuffix", "expandtabs"}
NONE_RESULT = {"sort", "append", "extend", "reverse", "insert"}
STALE_CALLS = re.compile(r"(^|\.)(now|utcnow|today|time|time_ns|uuid1|uuid4|random|randint|token_hex|token_urlsafe|monotonic)$")
EXITS = re.compile(r"(^|\.)(exit|_exit|quit|abort)$")
LOGGERS = {"print", "write", "info", "warning", "warn", "error", "debug", "exception", "critical", "append", "send", "set_text",
           "setText", "insert", "add_row", "title", "set_title", "showinfo", "showerror", "showwarning", "label", "Label"}


def _dotted(f):
    parts = []
    while isinstance(f, ast.Attribute):
        parts.append(f.attr)
        f = f.value
    if isinstance(f, ast.Name):
        parts.append(f.id)
    return ".".join(reversed(parts))


def _terminates(stmts):
    for s in stmts:
        if isinstance(s, (ast.Return, ast.Raise)):
            return True
        if isinstance(s, ast.If) and s.orelse and _terminates(s.body) and _terminates(s.orelse):
            return True
        if isinstance(s, (ast.With, ast.AsyncWith)) and _terminates(s.body):
            return True
        if isinstance(s, ast.Try) and ((_terminates(s.body) and all(_terminates(h.body) for h in s.handlers)
                                        and (not s.orelse or _terminates(s.orelse))) or _terminates(s.finalbody)):
            return True
        if isinstance(s, ast.While) and isinstance(s.test, ast.Constant) and s.test.value and \
                not any(isinstance(n, ast.Break) for n in _walk_same_function(s)):
            return True
        if isinstance(s, ast.Expr) and isinstance(s.value, ast.Call) and EXITS.search(_dotted(s.value.func) or ""):
            return True
        if hasattr(ast, "Match") and isinstance(s, ast.Match):
            if any(isinstance(c.pattern, ast.MatchAs) and c.pattern.pattern is None for c in s.cases) and \
                    all(_terminates(c.body) for c in s.cases):
                return True
    return False


def _walk_same_function(node):
    """Like ast.walk, but does not go into nested functions, classes or lambdas."""
    todo = list(ast.iter_child_nodes(node))
    while todo:
        n = todo.pop()
        yield n
        if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            todo.extend(ast.iter_child_nodes(n))


def _local_names(fn):
    names = {a.arg for a in fn.args.args + fn.args.kwonlyargs + getattr(fn.args, "posonlyargs", [])}
    for a in (fn.args.vararg, fn.args.kwarg):
        if a:
            names.add(a.arg)
    for n in _walk_same_function(fn):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            names.add(n.id)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            names |= {(a.asname or a.name).split(".")[0] for a in n.names}
    return names


def _is_nonempty_literal(n):
    return isinstance(n, ast.Constant) and not isinstance(n.value, bool) and n.value not in (None, 0, "", b"") and \
        isinstance(n.value, (str, bytes, int, float))


def check_python(rel, text):
    try:
        return _check_python(rel, text)
    except RecursionError:
        return []


def _check_python(rel, text):
    out = []
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return out
    parent = {}
    for node in ast.walk(tree):
        for ch in ast.iter_child_nodes(node):
            parent[ch] = node
    modules = {(a.asname or a.name).split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | \
              {(a.asname or a.name) for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    kinds_of = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign):
            v = n.value
            if isinstance(v, ast.Call) and isinstance(v.func, ast.Attribute) and v.func.attr in NONE_RESULT:
                continue                        # `items = items.sort()` is the very mistake we look for - not evidence
            k = ("list" if isinstance(v, (ast.List, ast.ListComp)) or isinstance(v, ast.Call) and _dotted(v.func) in ("list", "sorted")
                 or isinstance(v, ast.Call) and isinstance(v.func, ast.Attribute) and v.func.attr in ("split", "splitlines", "readlines", "keys")
                 else "str" if isinstance(v, (ast.JoinedStr,)) or isinstance(v, ast.Constant) and isinstance(v.value, str)
                 or isinstance(v, ast.Call) and (_dotted(v.func) in ("input", "str") or isinstance(v.func, ast.Attribute) and
                                                 v.func.attr in ("strip", "lower", "upper", "read", "decode", "format", "join", "replace"))
                 else "other")
            for t in n.targets:
                if isinstance(t, ast.Name):
                    kinds_of.setdefault(t.id, set()).add(k)
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for a in n.args.args + n.args.kwonlyargs:
                ann = ast.unparse(a.annotation) if a.annotation else ""
                kinds_of.setdefault(a.arg, set()).add("str" if ann == "str" else "list" if ann.startswith(("list", "List")) else "param")
        elif isinstance(n, (ast.For, ast.comprehension)):
            for t in ast.walk(n.target):
                if isinstance(t, ast.Name):
                    kinds_of.setdefault(t.id, set()).add("other")

    def holds(name, kind):
        k = kinds_of.get(name, set())
        return kind in k and k <= {kind, "param"} if kind == "str" else k == {kind}

    uses_pandas = bool(re.search(r"^\s*(import pandas|from pandas|import polars)", text, re.M))
    module_funcs = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    module_assigned = {t.id for n in ast.walk(tree) if isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign))
                       for t in ([n.target] if not isinstance(n, ast.Assign) else n.targets) if isinstance(t, ast.Name)}

    def enclosing_fn(node):
        p = parent.get(node)
        while p is not None and not isinstance(p, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            p = parent.get(p)
        return p

    def in_try_body(node):
        child, p = node, parent.get(node)
        while p is not None and not isinstance(p, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)):
            if isinstance(p, ast.Try) and child in p.body and p.handlers:
                return True
            child, p = p, parent.get(p)
        return False

    tests = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.If, ast.While, ast.IfExp, ast.Assert)):
            tests.add(id(n.test))
        elif isinstance(n, ast.comprehension):
            tests |= {id(c) for c in n.ifs}

    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        # --- always-true "or"
        if id(node) in tests:
            cond = node.operand if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not) else node
            if isinstance(cond, ast.BoolOp) and isinstance(cond.op, ast.Or) and \
                    any(isinstance(v, ast.Compare) and isinstance(v.ops[0], (ast.Eq, ast.NotEq, ast.In)) for v in cond.values):
                lit = [v for v in cond.values if _is_nonempty_literal(v)]
                if lit:
                    add(out, rel, line, "py-or-literal", "`or %s` is always true" % ast.unparse(lit[0])[:40])
            if isinstance(cond, ast.Compare) and len(cond.comparators) == 1 and isinstance(cond.ops[0], (ast.Eq, ast.NotEq)) \
                    and isinstance(cond.comparators[0], ast.BoolOp) and isinstance(cond.comparators[0].op, ast.Or) \
                    and all(isinstance(v, ast.Constant) for v in cond.comparators[0].values):
                add(out, rel, line, "py-or-literal", "`== (%s)` only ever compares with the first value" % ast.unparse(cond.comparators[0])[:40])
            # --- method / function used without brackets
            for v in ([cond] + (cond.values if isinstance(cond, ast.BoolOp) else [])):
                v = v.operand if isinstance(v, ast.UnaryOp) and isinstance(v.op, ast.Not) else v
                if isinstance(v, ast.Attribute) and isinstance(v.value, ast.Name) and v.value.id == "self":
                    cls = parent.get(enclosing_fn(node))
                    if isinstance(cls, ast.ClassDef):
                        for d in cls.body:
                            if isinstance(d, (ast.FunctionDef, ast.AsyncFunctionDef)) and d.name == v.attr and not d.decorator_list \
                                    and not any((isinstance(t, ast.Attribute) and t.attr == v.attr or isinstance(t, ast.Name) and t.id == v.attr)
                                                and isinstance(t.ctx, ast.Store) for t in ast.walk(cls)):
                                add(out, rel, line, "py-method-not-called", "`self.%s` without ()" % v.attr)
                elif isinstance(v, ast.Name) and v.id in module_funcs and v.id not in module_assigned:
                    fns, fn = [], enclosing_fn(node)
                    while fn is not None:
                        fns.append(fn)
                        fn = enclosing_fn(fn)
                    if not any(v.id in _local_names(f) for f in fns if not isinstance(f, ast.Lambda)):
                        add(out, rel, line, "py-method-not-called", "`%s` is a function; without () it is always true" % v.id)
        if isinstance(node, (ast.Assign, ast.Return)) and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Attribute):
            m = node.value.func.attr
            recv = node.value.func.value
            if isinstance(recv, ast.Name) and recv.id in modules:
                pass
            elif m in NONE_RESULT and isinstance(recv, ast.Name) and (holds(recv.id, "list") or (
                    m in ("sort", "append", "extend", "reverse") and not uses_pandas and kinds_of.get(recv.id) <= {"param", "list"}
                    and not (m in ("sort", "reverse") and node.value.args)
                    and not (m == "reverse" and node.value.keywords)
                    and all(k.arg in ("key", "reverse") for k in node.value.keywords)
                    and not re.search(r"(?i)df|frame|table|series|data|arr|tensor|index|matrix|query|qs$", recv.id) and not recv.id[:1].isupper()
                    and isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == recv.id for t in node.targets))):
                add(out, rel, line, "py-none-result", "`%s(...)` gives back None" % ast.unparse(node.value.func)[:50])
        if isinstance(node, (ast.Assign, ast.Return)) and isinstance(node.value, ast.Call) and (_dotted(node.value.func) == "random.shuffle" or
                _dotted(node.value.func) == "shuffle" and re.search(r"^\s*from random import [^\n]*\bshuffle\b", text, re.M)):
            add(out, rel, line, "py-none-result", "`shuffle(...)` gives back None")
        # --- result thrown away
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            c = node.value
            recv = c.func.value if isinstance(c.func, ast.Attribute) else None
            if isinstance(c.func, ast.Attribute) and not c.keywords and (
                    (c.func.attr in STR_NO_EFFECT and (isinstance(recv, ast.Constant) and isinstance(recv.value, str)
                                                       or isinstance(recv, ast.Name) and holds(recv.id, "str")
                                                       or isinstance(recv, ast.Name) and kinds_of.get(recv.id) == {"param"} and
                                                       c.func.attr in ("strip", "lstrip", "rstrip", "lower", "upper", "casefold")))
                    or (c.func.attr == "replace" and len(c.args) >= 2 and isinstance(recv, ast.Name) and holds(recv.id, "str"))) and \
                    not (isinstance(recv, ast.Name) and recv.id in modules):
                add(out, rel, line, "py-no-effect", "`%s(...)` - the result is thrown away" % ast.unparse(c.func)[:50])
            elif isinstance(c.func, ast.Name) and c.func.id in ("sorted", "reversed"):
                add(out, rel, line, "py-no-effect", "`%s(...)` - the result is thrown away" % c.func.id)
            elif isinstance(c.func, ast.Name) and re.fullmatch(r"[A-Z]\w*(Error|Exception)", c.func.id):
                add(out, rel, line, "py-exception-not-raised", "`%s(...)` without raise" % c.func.id)
        # --- methods
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and isinstance(parent.get(node), ast.ClassDef):
            a = node.args
            cls = parent.get(node)
            called_on_self = any(isinstance(x, ast.Call) and isinstance(x.func, ast.Attribute) and x.func.attr == node.name and
                                 isinstance(x.func.value, ast.Name) and x.func.value.id == "self" for x in ast.walk(cls))
            if not node.decorator_list and not a.args and not a.vararg and not getattr(a, "posonlyargs", []) and called_on_self:
                add(out, rel, line, "py-missing-self", "`def %s()` has no self" % node.name)
            if node.name == "__init__":
                for r in _walk_same_function(node):
                    if isinstance(r, ast.Return) and r.value is not None and not (isinstance(r.value, ast.Constant) and r.value.value is None) \
                            and not (isinstance(r.value, ast.Call) and isinstance(r.value.func, ast.Attribute) and r.value.func.attr == "__init__"):
                        add(out, rel, r.lineno, "py-return-in-init", "__init__ returns a value")
        # --- stale defaults
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for d in node.args.defaults + [x for x in node.args.kw_defaults if x is not None]:
                if isinstance(d, ast.Call) and STALE_CALLS.search(_dotted(d.func) or ""):
                    add(out, rel, d.lineno, "py-stale-default", "default `%s` is calculated only once" % ast.unparse(d)[:50])
            # --- a function that sometimes returns nothing
            rets = [r for r in _walk_same_function(node) if isinstance(r, ast.Return)]
            has_yield = any(isinstance(r, (ast.Yield, ast.YieldFrom)) for r in _walk_same_function(node))
            if rets and not has_yield and node.body and not _terminates(node.body) and \
                    all(r.value is not None and not (isinstance(r.value, ast.Constant) and r.value.value is None) for r in rets):
                last = node.body[-1]
                while isinstance(last, ast.If) and len(last.orelse) == 1 and isinstance(last.orelse[0], ast.If):
                    last = last.orelse[0]                       # follow the elif chain to its end
                chain, cur = [], node.body[-1]
                while isinstance(cur, ast.If):
                    chain.append(cur)
                    cur = cur.orelse[0] if len(cur.orelse) == 1 and isinstance(cur.orelse[0], ast.If) else None
                thresholds = len(chain) >= 2 and all(isinstance(c.test, ast.Compare) and all(isinstance(o, (ast.Lt, ast.LtE, ast.Gt, ast.GtE))
                                                                                         for o in c.test.ops) for c in chain)
                if thresholds and isinstance(last, ast.If) and not last.orelse and all(_terminates(c.body) for c in chain):
                    add(out, rel, line, "py-falls-through", "`%s` returns None when no branch matches" % node.name)
        # --- finally
        if isinstance(node, ast.Try) and node.finalbody:
            for s in node.finalbody:
                for n in [s] + list(_walk_same_function(s)):
                    if isinstance(n, (ast.Return, ast.Break, ast.Continue)):
                        if isinstance(n, (ast.Break, ast.Continue)) and any(isinstance(p, (ast.For, ast.While)) for p in _walk_same_function(s)):
                            continue            # belongs to a loop inside the finally block
                        add(out, rel, n.lineno, "py-return-in-finally", "`%s` inside finally" % type(n).__name__.lower())
        # --- unreachable
        for field in ("body", "orelse", "finalbody"):
            stmts = getattr(node, field, None)
            if isinstance(stmts, list) and stmts and isinstance(stmts[0], ast.stmt):
                for i, s in enumerate(stmts[:-1]):
                    if isinstance(s, (ast.Return, ast.Raise, ast.Continue, ast.Break)):
                        nxt = stmts[i + 1]
                        if not (isinstance(nxt, ast.Expr) and isinstance(nxt.value, (ast.Constant, ast.Yield, ast.YieldFrom, ast.Await))):
                            add(out, rel, nxt.lineno, "py-unreachable", "after `%s` on line %d" % (type(s).__name__.lower(), s.lineno))
                        break
        # --- missing f
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and "{" in node.value and not isinstance(parent.get(node), ast.JoinedStr):
            fn = enclosing_fn(node)
            p = parent.get(node)
            ph = re.findall(r"\{([A-Za-z_]\w*)(?:\.\w+|\[[^\]]*\])?(?:![rsa])?(?::[^{}]*)?\}", node.value)
            if fn is not None and ph and not re.search(r"\{\{|\}\}", node.value) and isinstance(p, ast.Call) and node in p.args \
                    and not p.keywords and not any(isinstance(x, ast.Dict) for x in p.args):   # template APIs fill {x} from a dict
                fname = p.func.attr if isinstance(p.func, ast.Attribute) else (p.func.id if isinstance(p.func, ast.Name) else "")
                if fname in LOGGERS or (isinstance(parent.get(p), ast.Raise)):
                    if all(x in _local_names(fn) for x in ph) and not (isinstance(p.func, ast.Attribute) and p.func.attr in ("format", "format_map")):
                        add(out, rel, node.lineno, "py-missing-f", "{%s} is printed as it is" % ph[0])
        # --- comparisons
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            l, op, r = node.left, node.ops[0], node.comparators[0]
            is_len = lambda x: isinstance(x, ast.Call) and isinstance(x.func, ast.Name) and x.func.id == "len"
            zero = lambda x: isinstance(x, ast.Constant) and x.value == 0 and not isinstance(x.value, bool)
            if (is_len(l) and zero(r) and isinstance(op, (ast.Lt, ast.GtE))) or (zero(l) and is_len(r) and isinstance(op, (ast.Gt, ast.LtE))):
                add(out, rel, line, "py-len-impossible", "`%s`" % ast.unparse(node)[:50])
            fl = [x for x in (l, r) if isinstance(x, ast.Constant) and isinstance(x.value, float)]
            if isinstance(op, (ast.Eq, ast.NotEq)) and fl and not float(fl[0].value * 64).is_integer():
                add(out, rel, line, "py-float-equal", "`%s`" % ast.unparse(node)[:50])
            if isinstance(op, ast.Gt) and zero(r) and isinstance(l, ast.Call) and isinstance(l.func, ast.Attribute) and l.func.attr in ("find", "index", "rfind"):
                add(out, rel, line, "py-find-gt-zero", "`%s`" % ast.unparse(node)[:50])
        # --- loops
        if isinstance(node, ast.For) and isinstance(node.target, ast.Name) and isinstance(node.iter, ast.Call) and _dotted(node.iter.func) == "range":
            a = node.iter.args
            end = a[-1] if len(a) in (1, 2) else None
            if isinstance(end, ast.BinOp) and isinstance(end.op, ast.Add) and isinstance(end.right, ast.Constant) and end.right.value == 1 \
                    and isinstance(end.left, ast.Call) and _dotted(end.left.func) == "len" and end.left.args and isinstance(end.left.args[0], ast.Name):
                seq, i = end.left.args[0].id, node.target.id
                if any(isinstance(s, ast.Subscript) and isinstance(s.value, ast.Name) and s.value.id == seq and isinstance(s.slice, ast.Name)
                       and s.slice.id == i for s in ast.walk(node)):
                    add(out, rel, line, "py-off-by-one", "range(len(%s) + 1) with %s[%s]" % (seq, seq, i))
        if isinstance(node, ast.For) and isinstance(node.iter, ast.Name) and not any(
                isinstance(x, ast.Name) and x.id == node.iter.id and isinstance(x.ctx, ast.Store) for x in _walk_same_function(node)):
            seq, target = node.iter.id, node.target.id if isinstance(node.target, ast.Name) else None
            loop_nodes = list(_walk_same_function(node))
            leaves = any(isinstance(x, (ast.Break, ast.Return, ast.Raise)) for x in loop_nodes)
            for c in loop_nodes:
                if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and isinstance(c.func.value, ast.Name) and c.func.value.id == seq:
                    if c.func.attr == "remove" and target and len(c.args) == 1 and isinstance(c.args[0], ast.Name) and c.args[0].id == target and not leaves:
                        add(out, rel, c.lineno, "py-modify-while-looping", "`%s.remove(%s)` while looping over %s - the next item is skipped" % (seq, target, seq))
                        break
        if isinstance(node, ast.While) and isinstance(node.test, ast.Compare) and \
                all(isinstance(o, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)) for o in node.test.ops):
            parts = [node.test.left] + node.test.comparators
            simple = all(isinstance(x, (ast.Name, ast.Constant)) or (isinstance(x, ast.Call) and _dotted(x.func) == "len"
                         and len(x.args) == 1 and isinstance(x.args[0], ast.Name)) for x in parts)
            names = {x.id for x in parts if isinstance(x, ast.Name)}
            lens = {x.args[0].id for x in parts if isinstance(x, ast.Call) and x.args and isinstance(x.args[0], ast.Name)}
            body_nodes = [n for s in node.body + node.orelse for n in [s] + list(_walk_same_function(s))]
            changed = {n.id for n in body_nodes if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del))}
            touched = {n.value.id for n in body_nodes if isinstance(n, (ast.Attribute, ast.Subscript)) and isinstance(n.value, ast.Name)} | \
                      {a.id for n in body_nodes if isinstance(n, ast.Call) for a in n.args if isinstance(a, ast.Name)}
            stops = any(isinstance(n, (ast.Break, ast.Return, ast.Raise, ast.Yield, ast.YieldFrom, ast.Global, ast.Nonlocal, ast.Await))
                        or isinstance(n, ast.Call) and EXITS.search(_dotted(n.func) or "") for n in body_nodes)
            unknown_calls = any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id not in ("print", "len", "str", "int", "float")
                                for n in body_nodes)
            if simple and (names or lens) and not ((names | lens) & changed) and not (lens & touched) and not stops \
                    and not (lens and unknown_calls) \
                    and any(not isinstance(x, ast.Constant) for x in parts) and (names - {x.id for x in parts[1:] if isinstance(x, ast.Name)} or lens or names):
                left = parts[0]
                if isinstance(left, (ast.Name, ast.Call)):
                    add(out, rel, line, "py-loop-never-ends", "`while %s` - nothing inside the loop changes it" % ast.unparse(node.test)[:40])
        # --- input validation
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("int", "float") and node.args and \
                isinstance(node.args[0], ast.Call) and _dotted(node.args[0].func) == "input" and not in_try_body(node):
            add(out, rel, line, "py-input-unchecked", "`%s(input(...))` without try" % node.func.id)
        # --- bare except: pass
        if isinstance(node, ast.ExceptHandler) and node.type is None and all(isinstance(s, ast.Pass) or
                                                                            isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) for s in node.body):
            add(out, rel, node.lineno, "py-bare-except", "`except: pass`")
        # --- x = x
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) and \
                isinstance(node.value, ast.Name) and node.targets[0].id == node.value.id and enclosing_fn(node) is not None:
            add(out, rel, line, "py-self-assign", "`%s = %s`" % (node.value.id, node.value.id))
        # --- list[a / b]
        if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.BinOp) and isinstance(node.slice.op, ast.Div) and not uses_pandas:
            if not isinstance(node.value, ast.Name) or not re.search(r"(?i)(df|frame|data|path|dir|root)", node.value.id):
                add(out, rel, line, "py-float-index", "`%s`" % ast.unparse(node)[:50])
    _py_debug_leftovers(rel, text, tree, parent, module_funcs, out)
    return out


PY_TEST_FILE = re.compile(r"(?i)(^|/)(tests?|testing|__tests__)/|(^|/)(test_[^/]*|[^/]*_tests?|conftest)\.py$")
PY_PAUSE = {"breakpoint", "pdb.set_trace", "ipdb.set_trace", "pudb.set_trace", "debugpy.breakpoint", "pdbpp.set_trace",
            "IPython.embed", "embed", "trepan.api.debug", "wdb.set_trace"}
PY_REMOTE = {"debugpy.listen", "debugpy.wait_for_client", "pydevd.settrace", "pydevd_pycharm.settrace", "rpdb.set_trace",
             "remote_pdb.set_trace", "RemotePdb", "remote_pdb.RemotePdb", "web_pdb.set_trace", "madbg.set_trace", "ptvsd.enable_attach",
             "ptvsd.wait_for_attach"}
PY_GUARD = re.compile(r"(?i)debug|verbose|pdb|breakpoint|trace|attach|environ|getenv|settings\.|config|DEV\b|args\.|opts?\.|flag")
GUARDED_NAMES = re.compile(r"(?i)^(is_admin|is_superuser|is_staff|is_authenticated|is_authorized|is_authorised|is_logged_in|"
                           r"logged_in|authenticated|authorized|authorised|has_perm|has_perms|has_permission|has_permissions|"
                           r"has_access|check_password|verify_password|is_paid|is_verified|check_permission|check_permissions)$")


def _py_debug_leftovers(rel, text, tree, parent, module_funcs, out):
    """Things left behind while debugging Python by hand. Reported for a person to decide, never changed."""
    lines = text.split("\n")
    imports = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                imports[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
        elif isinstance(n, ast.ImportFrom) and n.module:
            for a in n.names:
                imports[a.asname or a.name] = n.module + "." + a.name

    def name_of(f):
        d = _dotted(f)
        if not d:
            return ""
        head, _, rest = d.partition(".")
        full = imports.get(head, head)
        return full + ("." + rest if rest else "")

    def guarded(node):
        """Inside `if DEBUG:` / `if os.environ.get(...)` / a function made for debugging / an except that is a crash hook."""
        k = parent.get(node)
        while k is not None:
            if isinstance(k, (ast.If, ast.IfExp, ast.While)) and PY_GUARD.search(ast.unparse(k.test)):
                return True
            if isinstance(k, (ast.FunctionDef, ast.AsyncFunctionDef)) and re.search(r"(?i)debug|pdb|trace|breakpoint|excepthook|post_?mortem", k.name):
                return True
            k = parent.get(k)
        return False

    test_file = bool(PY_TEST_FILE.search(rel))
    prints = []
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        if isinstance(node, ast.Call):
            nm = name_of(node.func)
            short = _dotted(node.func)
            if (nm in PY_PAUSE or short in PY_PAUSE) and not (short in module_funcs) and not guarded(node):
                if short == "embed" and not nm.startswith("IPython"):
                    pass
                elif short == "breakpoint" and imports.get("breakpoint"):
                    pass                                # some other library's breakpoint()
                else:
                    add(out, rel, line, "py-breakpoint-left", "`%s()`" % short)
            elif (nm in PY_REMOTE or short in PY_REMOTE) and not guarded(node):
                add(out, rel, line, "py-remote-debug-left", "`%s(...)`" % short)
            # logging at DEBUG level, written as a plain value (not chosen from a setting)
            elif nm in ("logging.basicConfig",) or isinstance(node.func, ast.Attribute) and node.func.attr == "setLevel" and \
                    re.fullmatch(r"(logging\.)?(getLogger\(\s*(['\"](root)?['\"])?\s*\)|root)", ast.unparse(node.func.value)):
                lv = [kw.value for kw in node.keywords if kw.arg == "level"] if nm == "logging.basicConfig" else node.args[:1]
                if any(kw.arg == "handlers" for kw in node.keywords):
                    lv = []                             # the handlers decide what is shown - DEBUG here only lets them choose
                if lv and re.fullmatch(r"(logging\.)?DEBUG|['\"]DEBUG['\"]|10", ast.unparse(lv[0])) and not test_file and not guarded(node):
                    add(out, rel, line, "py-debug-logging", "`%s`" % ast.unparse(node)[:60])
            # print(f"{x=}") / print("here")
            elif short == "print" and node.args and not test_file and not guarded(node):
                a0 = node.args[0]
                seg = ast.get_source_segment(text, a0) or ""
                if isinstance(a0, ast.JoinedStr) and re.search(r"\{[^{}]*[^=!<>{}]=\s*(![rsa])?(:[^{}]*)?\}", seg):
                    prints.append(node)
                elif isinstance(a0, ast.Constant) and isinstance(a0.value, str) and LEFTOVER_MSG.match(a0.value) and \
                        a0.value.strip() not in ("", "-" * len(a0.value.strip()), "=" * len(a0.value.strip())):
                    prints.append(node)
        # except Exception: pass
        if isinstance(node, ast.ExceptHandler) and node.type is not None and \
                all(isinstance(s, ast.Pass) or isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) for s in node.body):
            types = node.type.elts if isinstance(node.type, ast.Tuple) else [node.type]
            if any(_dotted(x) in ("Exception", "BaseException") for x in types):
                end = getattr(node, "end_lineno", node.lineno)
                fn = parent.get(node)
                while fn is not None and not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    fn = parent.get(fn)
                body = "\n".join(lines[node.lineno - 1:end])
                tr = parent.get(node)
                one = tr.body[0] if isinstance(tr, ast.Try) and len(tr.body) == 1 else None
                tiny = isinstance(one, (ast.Import, ast.ImportFrom)) or isinstance(one, ast.Expr) and isinstance(one.value, ast.Call) and \
                    re.search(r"(?i)(^|[._])(close|remove|unlink|rmdir|rmtree|kill|terminate|cancel|shutdown|flush|delete|release|"
                              r"unregister|disconnect|stop|join|cleanup|clean_?up|setlocale|chmod|chown|unlock|detach|dispose|"
                              r"destroy|free|reset|restore|unsubscribe|discard)$", _dotted(one.value.func) or "")
                if "#" not in body and not tiny and not (fn is not None and fn.name in ("__del__", "__exit__", "__repr__", "close", "cleanup")):
                    add(out, rel, node.lineno, "py-except-pass", "`except %s: pass`" % ast.unparse(node.type)[:40])
        # assert used to guard access or money (not in tests, where assert is the whole point)
        if isinstance(node, ast.Assert) and not test_file and not rel.endswith("_test.py"):
            names = {x.id for x in ast.walk(node.test) if isinstance(x, ast.Name)} | \
                    {x.attr for x in ast.walk(node.test) if isinstance(x, ast.Attribute)} | \
                    {_dotted(x.func).split(".")[-1] for x in ast.walk(node.test) if isinstance(x, ast.Call) and _dotted(x.func)}
            hit = sorted(n for n in names if GUARDED_NAMES.search(n))
            fn = parent.get(node)
            while fn is not None and not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fn = parent.get(fn)
            if hit and fn is not None and not re.match(r"(?i)test", fn.name):
                add(out, rel, line, "py-assert-guard", "`assert %s`" % ast.unparse(node.test)[:50])
    if prints:
        add(out, rel, prints[0].lineno, "py-debug-print",
            "%d debugging print%s (first here)" % (len(prints), "" if len(prints) == 1 else "s"))


# =================================================================================================== JavaScript / TypeScript
REGEX_BEFORE = set("(,=:[!&|?{};+-*%~^")
REGEX_WORDS = {"return", "typeof", "case", "in", "of", "new", "delete", "void", "throw", "else", "do", "await", "yield", "instanceof"}


def js_lex(text):
    """Returns (code, strings): code has comments blanked and the INSIDE of strings / templates / regexes blanked
    (quotes kept, newlines kept, same length), so patterns only ever see real code.  strings = [(start, end)] of
    every quoted text's inside, to read the real text back when a rule needs it."""
    out, strings, i, n = list(text), [], 0, len(text)
    last = ""                                   # last significant code character / word before the current position

    def blank(a, b):
        for k in range(a, b):
            if out[k] != "\n":
                out[k] = " "
    while i < n:
        c = text[i]
        nx = text[i + 1] if i + 1 < n else ""
        if c == "/" and nx == "/":
            j = text.find("\n", i)
            j = n if j < 0 else j
            blank(i, j)
            i = j
            continue
        if c == "/" and nx == "*":
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            blank(i, j)
            i = j
            continue
        if c in "'\"`":
            j = i + 1
            while j < n and text[j] != c:
                if text[j] == "\\":
                    j += 1
                elif c != "`" and text[j] == "\n":
                    break
                j += 1
            strings.append((i + 1, min(j, n)))
            blank(i + 1, min(j, n))
            i = j + 1
            last = "a"
            continue
        if c == "/" and (last == "" or last in REGEX_BEFORE or last in REGEX_WORDS):
            j, cls = i + 1, False
            while j < n and text[j] != "\n":
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == "[":
                    cls = True
                elif text[j] == "]":
                    cls = False
                elif text[j] == "/" and not cls:
                    break
                j += 1
            if j < n and text[j] == "/":
                blank(i + 1, j)
                i = j + 1
                while i < n and text[i].isalpha():
                    i += 1
                last = "a"
                continue
        if c.isalnum() or c in "_$":
            j = i
            while j < n and (text[j].isalnum() or text[j] in "_$"):
                j += 1
            last = text[i:j]
            i = j
            continue
        if not c.isspace():
            last = c
        i += 1
    return "".join(out), strings


def _match_close(code, i):
    """code[i] is ( [ or { - index of the matching closer (or len)."""
    pairs = {"(": ")", "[": "]", "{": "}"}
    stack = []
    for j in range(i, len(code)):
        ch = code[j]
        if ch in pairs:
            stack.append(pairs[ch])
        elif ch in ")]}":
            if not stack or stack.pop() != ch:
                return len(code)
            if not stack:
                return j
    return len(code)


def _split_top(expr, sep):
    """Split expr on sep (e.g. '||') at bracket depth 0 -> [(offset, part)]."""
    parts, depth, start, i = [], 0, 0, 0
    while i < len(expr):
        ch = expr[i]
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif depth == 0 and expr.startswith(sep, i):
            parts.append((start, expr[start:i]))
            i += len(sep)
            start = i
            continue
        i += 1
    parts.append((start, expr[start:]))
    return parts


JS_TYPEOF = {"unknown", "undefined", "object", "boolean", "number", "bigint", "string", "symbol", "function"}
JS_TYPOS = {"lenght": "length", "lengh": "length", "legnth": "length", "lenth": "length", "innerHtml": "innerHTML",
            "innerHtmL": "innerHTML", "textcontent": "textContent", "innertext": "innerText", "getElementByID": "getElementById",
            "getElementbyId": "getElementById", "getElementsByClass": "getElementsByClassName", "querySelectorall": "querySelectorAll",
            "queryselector": "querySelector", "addEventlistener": "addEventListener", "addeventlistener": "addEventListener",
            "preventdefault": "preventDefault", "stopPropogation": "stopPropagation", "toLowercase": "toLowerCase",
            "toUppercase": "toUpperCase", "tolowercase": "toLowerCase", "touppercase": "toUpperCase", "tostring": "toString",
            "indexof": "indexOf", "foreach": "forEach", "stringfy": "stringify", "Stringify": "stringify", "Parse": "parse",
            "appendchild": "appendChild", "removechild": "removeChild", "createelement": "createElement", "setattribute": "setAttribute",
            "getattribute": "getAttribute", "classlist": "classList", "onclik": "onclick", "subString": "substring", "charat": "charAt",
            "tofixed": "toFixed", "parseint": "parseInt", "parsefloat": "parseFloat", "Round": "round", "Floor": "floor", "Ceil": "ceil",
            "Random": "random", "Log": "log"}
NO_EFFECT_JS = {"trim", "trimStart", "trimEnd", "toUpperCase", "toLowerCase", "toLocaleUpperCase", "toLocaleLowerCase",
                "replace", "replaceAll", "slice", "concat", "filter", "substring", "substr", "padStart", "padEnd",
                "repeat", "toFixed", "split", "flat", "toSorted", "toReversed"}
HANDLER_FACTORY = re.compile(r"(bind|debounce|throttle|memo|Handler|^make|^create|^get|^use|^curry|^on[A-Z]|Callback|^handleSubmit$)", re.I)


def _line(text, off):
    return text.count("\n", 0, off) + 1


def check_js(rel, text):
    try:
        return _check_js(rel, text)
    except RecursionError:
        return []


def _check_js(rel, text):
    out = []
    lines_ = text.split("\n")
    if max((len(x) for x in lines_), default=0) > 2000 or len(text) / max(1, len(lines_)) > 200:
        return out                                  # minified / bundled file - not written by a person
    if re.search(r"(?i)(^|/)(jquery|bootstrap|materialize|three|lodash|underscore|d3|chart|moment|popper|highlight|prism|codemirror|"
                 r"leaflet|swiper|select2|datatables|socket\.io)([.-][\w.-]*)?\.js$", rel) or "/vendor/" in "/" + rel or \
            (len(text) > 15000 and re.search(r"/\*!|@license|Copyright \(c\)|MIT License", text[:800])):
        return out                                  # someone else's bundled library
    code, strings = js_lex(text)
    is_jsx = rel.lower().endswith((".jsx", ".tsx")) or bool(re.search(r"<[A-Z][\w.]*[\s/>]|</\w+>", code))

    def string_at(pos):
        """Text inside the quote that starts at code[pos]."""
        for a, b in strings:
            if a == pos + 1:
                return text[a:b]
        return None

    # --- conditions: if (...) / while (...)
    for m in re.finditer(r"\b(if|while)\s*\(", code):
        start = m.end() - 1
        end = _match_close(code, start)
        cond = code[start + 1:end]
        line = _line(text, m.start())
        inner = cond.strip()
        if not (inner.startswith("(") and _match_close(inner, 0) == len(inner) - 1) and len(_split_top(cond, ",")) == 1:
            # ((x = y)) means "I know"; (a = 1, b = 2, ...) is generated code
            depth, k = 0, 0
            while k < len(cond):
                ch = cond[k]
                if ch in "([{":
                    depth += 1
                elif ch in ")]}":
                    depth -= 1
                elif ch == "=" and depth == 0:
                    prev, nxt = cond[k - 1] if k else "", cond[k + 1] if k + 1 < len(cond) else ""
                    rhs = re.split(r"&&|\|\||\)|,|;", cond[k + 1:])[0].strip()
                    plain = re.fullmatch(r"-?\d[\d.]*|(['\"])\s*\1|true|false|null|undefined", rhs) or \
                        (m.group(1) == "if" and re.fullmatch(r"[A-Za-z_$][\w$]*", rhs) and rhs not in ("this", "arguments"))
                    if prev not in "=!<>+-*/%&|^?" and nxt not in "=>" and plain:
                        add(out, rel, line, "js-assign-in-condition", "`%s`" % " ".join(text[start + 1:end].split())[:60])
                        break
                    if nxt == "=":
                        k += 2 if k + 2 < len(cond) and cond[k + 2] == "=" else 1
                k += 1
        ors = _split_top(cond, "||")
        if len(ors) > 1 and any(re.search(r"[=!]==?", p) for _, p in ors):
            for off, p in ors:
                ps = p.strip()
                q = re.fullmatch(r"(['\"])\s*\1", ps)              # a quoted text (its inside is blanked)
                if q:
                    real = string_at(start + 1 + off + p.index(ps[0]))
                    if real:
                        add(out, rel, line, "js-or-literal", "`|| \"%s\"` is always true" % real[:30])
                        break
                elif re.fullmatch(r"-?[1-9]\d*(\.\d+)?", ps):
                    add(out, rel, line, "js-or-literal", "`|| %s` is always true" % ps)
                    break
    # --- comparisons
    for m in re.finditer(r"[=!]==?\s*NaN\b|\bNaN\s*[=!]==?", code):
        add(out, rel, _line(text, m.start()), "js-nan-compare", "`%s`" % m.group(0))
    for m in re.finditer(r"\btypeof\s+[\w$.\[\]?]+\s*[=!]==?\s*(['\"])", code):
        s = string_at(m.end() - 1)
        if s is not None and s not in JS_TYPEOF:
            add(out, rel, _line(text, m.start()), "js-bad-typeof", "typeof ... === \"%s\"" % s[:20])
    for m in re.finditer(r"(['\"])\s*\1\s*[=!]==?\s*typeof\b", code):
        s = string_at(m.start())
        if s is not None and s not in JS_TYPEOF:
            add(out, rel, _line(text, m.start()), "js-bad-typeof", "\"%s\" === typeof ..." % s[:20])
    for m in re.finditer(r"[=!]==?\s*(\[\s*\]|\{\s*\})(?!\s*[.\[])", code):
        add(out, rel, _line(text, m.start()), "js-new-literal-compare", "`%s`" % m.group(0))
    for m in re.finditer(r"\.(indexOf|search|findIndex)\s*\(", code):
        end = _match_close(code, m.end() - 1)
        if re.match(r"\s*>\s*0(?![\d.])", code[end + 1:end + 8]):
            add(out, rel, _line(text, m.start()), "js-index-of-gt-zero", "`.%s(...) > 0`" % m.group(1))
    # --- typos in built-in names
    for m in re.finditer(r"\.\s*([A-Za-z]+)\b", code):
        w = m.group(1)
        if w in JS_TYPOS and len(re.findall(r"\.\s*%s\b" % re.escape(w), code)) < 3 and not re.match(r"\s*:", code[m.end():m.end() + 3]) and \
                not re.search(r"(this\.%s\s*=|\b%s\s*:|\b(get|set)\s+%s\b|^\s*%s\s*[=(;]|\b%s\s*\([^)]*\)\s*\{)" % ((re.escape(w),) * 5), code, re.M):
            if w in ("Parse", "Stringify", "stringfy") and not code[max(0, m.start() - 4):m.start()] == "JSON":
                continue
            if w in ("Round", "Floor", "Ceil", "Random") and not code[max(0, m.start() - 4):m.start()] == "Math":
                continue
            if w == "Log" and not code[max(0, m.start() - 7):m.start()] == "console":
                continue
            ln = text.split("\n")[_line(text, m.start()) - 1]
            if JS_TYPOS[w] in ln:
                continue                            # both spellings on purpose: cfg.innerHtml || cfg.innerHTML
            add(out, rel, _line(text, m.start()), "js-typo-property", "`.%s` should be `.%s`" % (w, JS_TYPOS[w]))
    for m in re.finditer(r"(['\"]\s*['\"]|\]|\b(?:\w*(?:list|items|arr|array|names|text|str|string|word|words|rows|values|keys|chars))\b)\s*\.length\s*\(", code, re.I):
        add(out, rel, _line(text, m.start()), "js-length-call", "`.length()`")
    # --- DOM lookups and events
    for m in re.finditer(r"\b(getElementById|getElementsByClassName|getElementsByTagName)\s*\(\s*(['\"])", code):
        s = string_at(m.end() - 1)
        if s and (m.group(1) == "getElementById" and s[:1] in "#." or m.group(1) == "getElementsByClassName" and s[:1] in ".#"):
            add(out, rel, _line(text, m.start()), "js-id-selector", "%s(\"%s\")" % (m.group(1), s[:30]))
    for m in re.finditer(r"\baddEventListener\s*\(\s*(['\"])", code):
        s = string_at(m.end() - 1)
        if s and re.fullmatch(r"on[a-z]+", s) and s not in ("online", "one"):
            add(out, rel, _line(text, m.start()), "js-on-event", "addEventListener(\"%s\")" % s)
    # --- return + line break
    for m in re.finditer(r"(?m)^([ \t]*)return[ \t]*\n(?:[ \t]*\n)*([ \t]+)(?=[\w$(\[{!'\"`-])", code):
        nxt = code[m.end():m.end() + 12]
        if len(m.group(2).expandtabs(4)) > len(m.group(1).expandtabs(4)) and not re.match(r"(case|default)\b", nxt):
            add(out, rel, _line(text, m.start()), "js-return-newline", "`return` alone on its line")
    # --- promises
    for m in re.finditer(r"\b(const|let|var)\s+([\w$]+)\s*=\s*fetch\s*\(", code):
        name = m.group(2)
        rest = code[m.end():m.end() + 3000]
        if not re.search(r"\b%s\s*\.\s*then\b|await\s+%s\b|return\s+%s\s*(;|\n|$)|Promise\.\w+\(" % ((re.escape(name),) * 3), rest) and \
                re.search(r"\b%s\s*\.\s*(json|text|ok|status|blob|headers)\b" % re.escape(name), rest):
            add(out, rel, _line(text, m.start()), "js-fetch-not-awaited", "`%s = fetch(...)` used without await" % name)
    for m in re.finditer(r"(?<![\w$.])fetch\s*\(", code):
        end = _match_close(code, m.end() - 1)
        before = code[max(0, m.start() - 12):m.start()]
        if re.match(r"\s*\.\s*(json|text|blob)\s*\(", code[end + 1:end + 20]) and "await" not in before:
            add(out, rel, _line(text, m.start()), "js-fetch-not-awaited", "`fetch(...).json()` - the Promise has no .json()")
    for m in re.finditer(r"\.forEach\s*\(\s*async\b", code):
        add(out, rel, _line(text, m.start()), "js-foreach-async", "`.forEach(async ...)`")
    for m in re.finditer(r"\buse(Layout)?Effect\s*\(\s*async\b", code):
        add(out, rel, _line(text, m.start()), "js-async-effect", "`useEffect(async ...)`")
    # --- handlers called instead of passed
    if is_jsx:
        for m in re.finditer(r"\bon[A-Z]\w*\s*=\s*\{\s*([A-Za-z_$][\w$.]*)\s*\(", code):
            end = _match_close(code, m.end() - 1)
            if re.match(r"\s*\}", code[end + 1:end + 4]) and not HANDLER_FACTORY.search(m.group(1).split(".")[-1]):
                add(out, rel, _line(text, m.start()), "js-handler-called", "`%s` runs while the page is drawn" % " ".join(text[m.start():end + 2].split())[:50])
    for m in re.finditer(r"\b(setTimeout|setInterval)\s*\(\s*([A-Za-z_$][\w$.]*)\s*\(", code):
        end = _match_close(code, m.end() - 1)
        if re.match(r"\s*,", code[end + 1:end + 4]) and m.group(2) not in ("function", "async") and not HANDLER_FACTORY.search(m.group(2).split(".")[-1]):
            add(out, rel, _line(text, m.start()), "js-handler-called", "`%s(%s(...), ...)` runs it now" % (m.group(1), m.group(2)))
    for m in re.finditer(r"\baddEventListener\s*\(\s*(['\"])\s*\1\s*,\s*([A-Za-z_$][\w$.]*)\s*\(", code):
        end = _match_close(code, m.end() - 1)
        if re.match(r"\s*[,)]", code[end + 1:end + 4]) and not HANDLER_FACTORY.search(m.group(2).split(".")[-1]):
            add(out, rel, _line(text, m.start()), "js-handler-called", "`addEventListener(..., %s(...))` runs it now" % m.group(2))
    # --- loops
    for m in re.finditer(r"\bfor\s*\(\s*(?:let|var)?\s*([\w$]+)\s*=\s*0\s*;\s*\1\s*<=\s*([\w$.]+)\.length\s*;", code):
        body = code[m.end():m.end() + 2000]
        if re.search(r"\b%s\s*\[\s*%s\s*\]" % (re.escape(m.group(2)), re.escape(m.group(1))), body):
            add(out, rel, _line(text, m.start()), "js-off-by-one", "`%s <= %s.length`" % (m.group(1), m.group(2)))
    # --- results thrown away (a statement that is only `x.trim()` etc.)
    for m in re.finditer(r"(?m)^[ \t]*([\w$]+(?:\.[\w$]+)*)\.(%s)\s*\(" % "|".join(NO_EFFECT_JS), code):
        end = _match_close(code, m.end() - 1)
        after = code[end + 1:end + 40]
        prev = code[:m.start()].rstrip()
        args_ = code[m.end():end]
        if m.group(2) in ("replace", "replaceAll") and re.search(r"\bfunction\b|=>", args_):
            continue                                # replace(re, fn) used to walk through matches
        if re.search(r"(?i)(location|router|history|navigation|navigator|nav|editor|doc|range|selection|cm|view|classList|relList|sandbox)$", m.group(1)):
            continue                                # location.replace(url) navigates; editor.replace(...) edits
        if re.match(r"[ \t]*;?[ \t]*(\n|$|//)", after) and not re.match(r"\s*\.", after) and (prev == "" or prev[-1] in ";{}") \
                and m.group(1) not in ("this", "super", "console", "Object", "Array", "Promise", "window", "document", "$", "jQuery", "_", "app", "router"):
            add(out, rel, _line(text, m.start()), "js-no-effect", "`%s.%s(...)` - the result is thrown away" % (m.group(1)[:30], m.group(2)))
    for m in re.finditer(r"[\w$\]\)]\s+=([+-])\s+[\w$(]", code):
        add(out, rel, _line(text, m.start()), "js-plus-equals", "`=%s` - did you mean `%s=`?" % (m.group(1), m.group(1)))
    # --- switch with the same case twice
    for m in re.finditer(r"\bswitch\s*\(", code):
        pe = _match_close(code, m.end() - 1)
        bs = code.find("{", pe)
        if bs < 0:
            continue
        be = _match_close(code, bs)
        seen, depth, k = {}, 0, bs + 1
        for cm in re.finditer(r"[{}]|\bcase\s+((['\"])\s*\2|[\w$.-]+)\s*:", code[bs + 1:be]):
            tok = cm.group(0)
            if tok == "{":
                depth += 1
                continue
            if tok == "}":
                depth -= 1
                continue
            if depth:
                continue
            val = cm.group(1)
            if cm.group(2):
                val = repr(string_at(bs + 1 + cm.start(1)))
            if val in seen:
                add(out, rel, _line(text, bs + 1 + cm.start()), "js-duplicate-case", "case %s also on line %d" % (val[:30], seen[val]))
            else:
                seen[val] = _line(text, bs + 1 + cm.start())
    # --- months from 0
    for m in re.finditer(r"\bnew\s+Date\s*\(\s*(\d{4})\s*,\s*(\d{1,2})\s*[,)]", code):
        if int(m.group(2)) >= 12:
            add(out, rel, _line(text, m.start()), "js-bad-month", "new Date(%s, %s, ...) - month %s does not exist" % (m.group(1), m.group(2), m.group(2)))
    _debug_leftovers(rel, text, code, string_at, out)
    return out


TS_SKIP_CODES = {"TS2307", "TS2688", "TS7016", "TS2792", "TS2875", "TS1259", "TS1479", "TS2580", "TS2582", "TS2591", "TS2593", "TS2867", "TS2868"}   # missing packages / setup, not code bugs
TSC_LINE = re.compile(r"^(?P<file>[^\s(][^(]*?)\((?P<line>\d+),(?P<col>\d+)\): error (?P<code>TS\d+): (?P<msg>.*)$")
INSPECT = re.compile(r"--inspect(?:-brk|-wait)?(?:=(?P<addr>[^\s\"'&;|]+))?")
FOCUS = re.compile(r"(?<![\w$.])(?:(?:it|test|describe|context|suite|specify)\.only|fit|fdescribe|fcontext)\s*\(")
TEST_NAME = re.compile(r"(?i)\.(test|spec|e2e|cy)\.[cm]?[jt]sx?$|(^|/)(tests?|__tests__|spec|specs|e2e|cypress)/")


def _find_tsc(root, folder):
    """The project's OWN TypeScript (its version, its rules) - or one named in ARACHNID_TSC (used by the tests)."""
    d = folder
    while True:
        for name in (("tsc.cmd", "tsc") if os.name == "nt" else ("tsc",)):
            c = d / "node_modules" / ".bin" / name
            if c.exists():
                return str(c)
        if d == root or d.parent == d:
            break
        d = d.parent
    env = os.environ.get("ARACHNID_TSC")
    return env if env and Path(env).exists() else None


def ts_project_checks(root, texts, all_files):
    """Project-level TypeScript and test-runner checks: real type errors from the project's own `tsc`, `.only` left in
    tests, and the Node.js debugger left in start commands. All are reported; nothing is changed (tsc runs with --noEmit
    and writes no build-info file)."""
    out = []
    root = Path(root)
    configs = sorted(r for r in all_files if posixpath.basename(r) == "tsconfig.json" and "node_modules/" not in r)[:6]
    seen = set()
    for cfg in configs:
        folder = root / posixpath.dirname(cfg) if posixpath.dirname(cfg) else root
        tsc = _find_tsc(root, folder)
        if not tsc or os.environ.get("ARACHNID_NO_TSC"):
            continue
        cmd = [tsc, "--noEmit", "--incremental", "false", "--composite", "false", "--pretty", "false", "-p", str(folder / "tsconfig.json")]
        try:
            r = subprocess.run(cmd, cwd=str(folder), capture_output=True, text=True, timeout=300,
                               shell=(os.name == "nt" and tsc.lower().endswith(".cmd")))
        except (OSError, subprocess.TimeoutExpired):
            continue
        count = 0
        for ln in (r.stdout + "\n" + r.stderr).splitlines():
            m = TSC_LINE.match(ln.strip())
            if not m or m.group("code") in TS_SKIP_CODES or m.group("code").startswith(("TS5", "TS6", "TS18003")):
                continue
            path = (folder / m.group("file")).resolve()
            try:
                rel = path.relative_to(root.resolve()).as_posix()
            except ValueError:
                continue
            if "node_modules/" in rel or rel.endswith(".d.ts") or (rel, m.group("line"), m.group("code")) in seen:
                continue
            seen.add((rel, m.group("line"), m.group("code")))
            count += 1
            if count <= 60:
                add(out, rel, int(m.group("line")), "ts-type-error", "%s: %s" % (m.group("code"), m.group("msg")[:140]))
    for rel, text in texts.items():
        if not rel.lower().endswith((".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts")) or \
                not (TEST_NAME.search(rel) or TEST_PATH.search(rel)) or "node_modules/" in rel:
            continue
        code, _ = js_lex(text)
        for m in FOCUS.finditer(code):
            add(out, rel, _line(text, m.start()), "test-only-left", "`%s`" % code[m.start():m.end()].rstrip("( "))

    def inspect_in(rel, line, cmdtext):
        m = INSPECT.search(cmdtext)
        if m:
            addr = m.group("addr") or ""
            where = " - open to the whole network" if addr.startswith(("0.0.0.0", "[::]", "::")) else ""
            add(out, rel, line, "node-inspect-left", "`%s`%s" % (m.group(0), where))
    for rel, text in texts.items():
        if posixpath.basename(rel) != "package.json" or "node_modules/" in rel:
            continue
        try:
            scripts = json.loads(text).get("scripts") or {}
        except (ValueError, AttributeError):
            continue
        for name, cmdtext in scripts.items():
            if not isinstance(cmdtext, str) or re.search(r"(?i)debug|inspect|dev|watch|test|profil", name):
                continue                                # a script made for debugging on your own computer
            pos = text.find('"%s"' % name)
            inspect_in(rel, _line(text, max(pos, 0)), cmdtext)
    for rel in all_files:
        base = posixpath.basename(rel).lower()
        if "node_modules/" in rel or not (base.startswith("dockerfile") or base.endswith(".dockerfile") or base == "procfile" or
                                          re.match(r"(docker-)?compose[\w.-]*\.ya?ml$", base)):
            continue
        if "debug" in base or ".dev" in base or "-dev" in base:
            continue
        try:
            text = (root / rel).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for i, ln in enumerate(text.split("\n"), 1):
            s = ln.strip()
            if s.startswith("#") or not re.search(r"\bnode\b|NODE_OPTIONS|nodemon|ts-node|\btsx\b", s):
                continue
            inspect_in(rel, i, s)
    return out


TEST_FILE = re.compile(r"(?i)(^|/)(tests?|__tests__|spec|e2e|cypress|playwright|stories|__mocks__)(/|$)|[._-](test|spec|stories)\.[jt]sx?$")
LEFTOVER_MSG = re.compile(r"(?i)^\s*(?:here|here\s*\d+|(?:i'?m |got |made it |we'?re )?here!*|test(?:ing)?\s*\d*|asdf\w*|x{2,}|a{3,}|"
                          r"debug\s*\d*|check(?:point)?\s*\d*|it works|works|working|reached|inside|called|yay|wtf|"
                          r"hello|hi|foo|bar|\d{1,3})\s*[!.:?]*\s*$")
DEBUG_GUARD = re.compile(r"(?i)\b(debug|verbose|dev(elopment)?|__DEV__|isDev|logging|log_?level|trace)\b")


def _debug_leftovers(rel, text, code, string_at, out):
    """Things left behind while hunting a bug by hand: a debugger statement, an error swallowed in silence, an error
    thrown as text, console timers / groups that never close, console.log lines in page code. Reported, never fixed."""
    low = text.lower()
    if len(text) > 300000 or "emscripten" in low or re.search(r"@generated|auto-?generated|do not edit", low[:3000]):
        return                                      # written by a compiler, not by a person
    low_rel = rel.lower()
    demo = bool(re.search(r"(^|/)(playground|fixtures?|__fixtures__|examples?|samples?|demos?)(/|$)", low_rel))
    if low_rel.endswith((".ts", ".tsx", ".mts", ".cts")):
        for m in re.finditer(r"(?m)(?://|/\*+)\s*@ts-ignore\b([^\n]*)", text):
            why = re.sub(r"\*/.*$|[\s:.,;\-*]+", " ", m.group(1)).strip()
            if len(why) < 4:
                add(out, rel, _line(text, m.start()), "ts-ignore-no-reason", "`@ts-ignore` with no reason")
        m = re.search(r"(?m)^\s*(?://|/\*+)\s*@ts-nocheck\b", "\n".join(text.split("\n")[:15]))
        if m and not demo:
            add(out, rel, _line(text, m.start()), "ts-nocheck", "`@ts-nocheck` at the top of the file")
    base = "" if demo else posixpath.basename(low_rel)       # a demo / test fixture is not the live site
    if re.match(r"vite\.config\.", base):
        m = re.search(r"\bbuild\s*:\s*\{[^{}]*?\bsourcemap\s*:\s*(true|['\"]inline['\"])", text)
        if m:
            add(out, rel, _line(text, m.start(1)), "sourcemap-public", "`build: { sourcemap: %s }`" % m.group(1))
    elif re.match(r"next\.config\.", base):
        m = re.search(r"\bproductionBrowserSourceMaps\s*:\s*true", text)
        if m:
            add(out, rel, _line(text, m.start()), "sourcemap-public", "`productionBrowserSourceMaps: true`")
    elif re.match(r"webpack\.", base) and ("prod" in base or re.search(r"\bmode\s*:\s*['\"]production['\"]", text)):
        m = re.search(r"\bdevtool\s*:\s*['\"]((?:inline-|eval-|cheap-|module-)*source-map)['\"]", text)
        if m:
            add(out, rel, _line(text, m.start()), "sourcemap-public", "`devtool: '%s'` in the production build" % m.group(1))
    # debugger; - only the statement (the word cannot be anything else outside strings, except a property / key)
    for m in re.finditer(r"(?<![.\w$])debugger\b(?!\s*[:(=.])", code):
        add(out, rel, _line(text, m.start()), "js-debugger-left", "`debugger` statement")
    # catch (e) {} with nothing inside - not even a comment saying why
    for m in re.finditer(r"\bcatch\s*(?:\(\s*(?!_\w*\s*\)|ignored?\s*\)|_?unused\w*\s*\))[^()]*\))?\s*\{", code):
        close = _match_close(code, m.end() - 1)
        if close < len(code) and not code[m.end():close].strip() and not text[m.end():close].strip():
            add(out, rel, _line(text, m.start()), "js-empty-catch", "`catch {}` with nothing inside")
    # throw "text"
    for m in re.finditer(r"(?<![.\w$])throw\s+(['\"`])", code):
        s = string_at(m.start(1))
        add(out, rel, _line(text, m.start()), "js-throw-text", "`throw %s...%s`" % (m.group(1), m.group(1)) if s is None
            else "`throw %s%s%s`" % (m.group(1), s[:30], m.group(1)))
    # console.time / timeEnd and group / groupEnd
    started, ended, dynamic = {}, set(), False
    for m in re.finditer(r"\bconsole\.(time|timeEnd|timeLog)\s*\(\s*(['\"`]?)", code):
        if not m.group(2):
            dynamic = dynamic or not re.match(r"\s*\)", code[m.end():m.end() + 3])
            label = "default" if re.match(r"\s*\)", code[m.end():m.end() + 3]) else None
        else:
            label = string_at(m.end() - 1)
            if label is None or "${" in label:
                dynamic, label = True, None
        if label is None:
            continue
        if m.group(1) == "time":
            started.setdefault(label, _line(text, m.start()))
        else:
            ended.add(label)
    if not dynamic:
        for label, line in started.items():
            if label not in ended:
                add(out, rel, line, "js-console-timer", "console.time(\"%s\") is never ended" % label[:30])
    opens = [m for m in re.finditer(r"\bconsole\.group(?:Collapsed)?\s*\(", code)]
    closes = len(re.findall(r"\bconsole\.groupEnd\s*\(", code))
    if len(opens) > closes:
        add(out, rel, _line(text, opens[closes].start()), "js-console-timer",
            "%d console.group() but %d groupEnd()" % (len(opens), closes))
    # console.log in page code (one finding per file, never in tests, tools or code that logs on purpose)
    is_page = rel.lower().endswith((".jsx", ".tsx", ".vue", ".svelte", ".html.js", ".htm.js")) or \
        bool(re.search(r"\b(document|window)\.\w", code))
    if is_page and not TEST_FILE.search(rel) and not re.search(r"\bprocess\.(argv|stdout|exit)\b|#!\s*/usr/bin/env\s+node", text[:4000] + code):
        hits = []
        for m in re.finditer(r"(?<![.\w$])console\.(log|debug)\s*\(\s*(['\"`])", code):
            msg = string_at(m.end() - 1)
            close = _match_close(code, m.end() - code[m.start():m.end()][::-1].find("(") - 1)
            if msg is None or not LEFTOVER_MSG.match(msg) or code[m.end() + len(msg) + 1:close].strip(" \n,") and \
                    not re.match(r"(?i)\s*(here|x+|test|debug|check)", msg):
                continue                            # a real message ("Saved 3 items") is not a leftover
            ls = code.rfind("\n", 0, m.start())
            near = code[max(0, code.rfind("\n", 0, max(0, ls - 1) - 1)):m.start()]
            if not DEBUG_GUARD.search(near):
                hits.append(m)
        if hits:
            add(out, rel, _line(text, hits[0].start()), "js-console-log-left",
                "%d console.log line%s (first here)" % (len(hits), "" if len(hits) == 1 else "s"))


# =================================================================================================== HTML
INPUT_TYPES = {"button", "checkbox", "color", "date", "datetime-local", "email", "file", "hidden", "image", "month", "number",
               "password", "radio", "range", "reset", "search", "submit", "tel", "text", "time", "url", "week", "datetime"}
SCRIPT_TYPES = {"", "text/javascript", "module", "application/javascript", "application/ecmascript", "text/ecmascript",
                "application/x-javascript", "text/jsx", "text/babel", "text/typescript", "importmap", "speculationrules"}
TEMPLATE_MARK = re.compile(r"\{\{|\{%|<%|\$\{|\[\[|@\{|\{#")
NUMBER_FIELD = re.compile(r"(?i)(qty|quantity|amount|price|total|count|age|weight|stock|units|seats|guests|tickets|items|pay)")


CONTROL_FLOW = re.compile(r"\{%|<%|<\?|\{\{\s*[#/^]|\{#|@(if|for|switch|else|foreach|section)\b|\bng-template\b|\*ng(If|For)")
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr", "keygen",
        "basefont", "bgsound", "frame", "image"}
KNOWN_TAGS = VOID | set("""a abbr address article aside audio b bdi bdo blockquote body button canvas caption cite code colgroup data
datalist dd del details dfn dialog div dl dt em fieldset figcaption figure footer form h1 h2 h3 h4 h5 h6 head header hgroup html i
iframe ins kbd label legend li main map mark menu meter nav noscript object ol optgroup option output p picture pre progress q rp rt
ruby s samp script search section select slot small span strong style sub summary sup table tbody td template textarea tfoot th
thead time title tr u ul var video center font marquee""".split())
CLOSES_P = set("""address article aside blockquote center details dialog dir div dl fieldset figcaption figure footer form h1 h2 h3 h4
h5 h6 header hgroup hr main menu nav ol pre search section summary ul listing xmp plaintext li dd dt""".split())
SCOPE_STOP = {"applet", "caption", "html", "table", "td", "th", "marquee", "object", "template", "svg", "math"}
HEAD_OK = {"meta", "link", "title", "style", "script", "base", "noscript", "template", "head", "html", "body"}
TABLE_PARTS = {"table", "tbody", "thead", "tfoot", "tr"}
TABLE_OK = {"caption", "colgroup", "col", "thead", "tbody", "tfoot", "tr", "td", "th", "script", "template", "style", "form"}
OLD_TAGS = {"center", "font", "marquee", "blink", "big", "strike", "tt", "frame", "frameset", "acronym", "applet", "basefont", "dir",
            "isindex", "spacer", "xmp", "listing", "plaintext"}
PLAIN_ATTRS = {"href", "src", "class", "id", "type", "name", "for", "rel", "action", "method", "width", "height", "lang", "target",
               "role", "srcset", "media", "charset"}


class _Page(HTMLParser):
    """Reads a page roughly the way a browser builds it, keeping track of which elements are open, so that the places
    where the browser silently REWRITES the page (ends a paragraph early, ignores a form, moves text out of a table)
    can be pointed out."""

    def __init__(self, quirks_unknown=True):
        super().__init__(convert_charrefs=True)
        self.tags = []              # (tag, [(name, value)], line, inside a form)
        self.scripts = []           # (attrs, code, first line)
        self.styles = []            # (css, first line)
        self.form_depth = 0
        self.in_script = None
        self.in_style = None
        self.buf = []
        self.decl = False
        self.stack = []             # open elements: (tag, line)
        self.nest = []              # (line, kind, detail)  - where the browser rewrites the page
        self.p_closer = None        # (tag, line, p line): a block that silently ended a paragraph
        self.unparsed = []          # (line, text) - a tag that never ends
        self.forms = []             # {"attrs", "line", "fields": [(tag, attrs, line)]}
        self.form_stack = []
        self.head_closer = None     # (tag, line) - a body tag that ended <head> early
        self.after_head_close = []  # head-only tags that came after it
        self.end_br = []
        self.headings = []          # (level, line)
        self.select = None          # [line, multiple, [selected option lines]]
        self.multi_selected = []    # (select line, option lines)

    # ---- helpers
    def _in(self, names, stop=SCOPE_STOP):
        for t, ln in reversed(self.stack):
            if t in names:
                return (t, ln)
            if t in stop:
                return None
        return None

    def _pop_to(self, names, stop=SCOPE_STOP):
        if self._in(names, stop) is None:
            return False
        while self.stack:
            t, _ = self.stack.pop()
            if t in names:
                return True
        return False

    def _foreign(self):
        return any(t in ("svg", "math") for t, _ in self.stack)

    def handle_decl(self, decl):
        if decl.lower().startswith("doctype"):
            self.decl = True

    def _structure(self, tag, line):
        if self._foreign():
            return
        top = self.stack[-1][0] if self.stack else ""
        if top in ("ul", "ol") and tag not in ("li", "script", "template"):
            self.nest.append((line, "html-list-child", "<%s> directly inside <%s>" % (tag, top)))
        if self._in({"head"}, {"body"}) and tag not in HEAD_OK:
            if self.head_closer is None:
                self.head_closer = (tag, line)
            self._pop_to({"head"}, {"html"})
        elif self.head_closer and tag in ("meta", "link", "title", "base"):
            self.after_head_close.append((tag, line))
        if re.fullmatch(r"h[1-6]", tag):
            self.headings.append((int(tag[1]), line))
        if top in TABLE_PARTS and tag not in TABLE_OK and not (tag == "input"):
            self.nest.append((line, "html-outside-table-cell", "<%s> directly inside <%s>" % (tag, top)))
        if tag in CLOSES_P or (tag == "table" and self.decl):
            pl = self._in({"p"}, SCOPE_STOP | {"button"})
            if pl:
                self._pop_to({"p"}, SCOPE_STOP | {"button"})
                self.p_closer = (tag, line, pl[1])
        if tag == "p":
            self.p_closer = None
        if tag == "a":
            outer = self._in({"a"}, {"table", "td", "th", "template", "caption"})
            if outer:
                self.nest.append((line, "html-link-in-link", "the link on line %d is still open" % outer[1]))
                self._pop_to({"a"}, {"table", "td", "th", "template", "caption"})
        if tag == "form":
            outer = self._in({"form"}, {"template"})
            if outer:
                self.nest.append((line, "html-form-in-form", "the form on line %d is still open" % outer[1]))
        if tag == "button":
            outer = self._in({"button"})
            if outer:
                self.nest.append((line, "html-button-in-button", "the button on line %d is still open" % outer[1]))
                self._pop_to({"button"})
        if tag in ("a", "button", "input", "select", "textarea") and (tag != "input" or True):
            host = self._in({"button", "a"} - ({tag} if tag in ("a", "button") else set()), {"table", "td", "th", "template", "svg"})
            if host and not (tag == "input" and host[0] == "a"):
                self.nest.append((line, "html-interactive-inside", "<%s> inside the <%s> from line %d" % (tag, host[0], host[1])))
        if tag == "li":
            if self._in({"li"}, SCOPE_STOP | {"ul", "ol", "menu"}):
                self._pop_to({"li"}, SCOPE_STOP | {"ul", "ol", "menu"})
            if not any(t in ("ul", "ol", "menu", "dir", "template") for t, _ in self.stack):
                self.nest.append((line, "html-li-outside-list", "<li>"))
        if tag in ("dd", "dt"):
            self._pop_to({"dd", "dt"}, SCOPE_STOP | {"dl"})
        if tag in ("option",):
            self._pop_to({"option"}, SCOPE_STOP | {"select", "datalist", "optgroup"})
        if tag == "optgroup":
            self._pop_to({"option", "optgroup"}, SCOPE_STOP | {"select"})
        if tag == "tr":
            self._pop_to({"td", "th", "tr"}, {"table", "tbody", "thead", "tfoot", "template"})
        if tag in ("td", "th"):
            self._pop_to({"td", "th"}, {"tr", "table", "template"})
        if tag in ("tbody", "thead", "tfoot"):
            self._pop_to({"td", "th", "tr", "tbody", "thead", "tfoot"}, {"table", "template"})

    def _options(self, tag, attrs, line):
        if tag == "select":
            self.select = [line, "multiple" in dict(attrs), []]
        elif tag == "option" and self.select is not None and "selected" in dict(attrs):
            self.select[2].append(line)

    def handle_starttag(self, tag, attrs):
        line = self.getpos()[0]
        self._options(tag, attrs, line)
        self.tags.append((tag, attrs, line, self.form_depth))
        self._structure(tag, line)
        self._form_field(tag, attrs, line)
        if tag == "form":
            self.form_depth += 1
        if tag == "script":
            self.in_script = (dict(attrs), line)
            self.buf = []
        if tag == "style":
            self.in_style = line
            self.buf = []
        if tag not in VOID:
            self.stack.append((tag, line))

    def _form_field(self, tag, attrs, line):
        if tag == "form" and not self.form_stack:
            self.forms.append({"attrs": dict(attrs), "line": line, "fields": []})
            self.form_stack.append(len(self.forms) - 1)
        elif tag in ("input", "select", "textarea") and self.form_stack:
            self.forms[self.form_stack[-1]]["fields"].append((tag, dict(attrs), line))

    def handle_startendtag(self, tag, attrs):
        line = self.getpos()[0]
        self.tags.append((tag, attrs, line, self.form_depth))
        self._form_field(tag, attrs, line)
        if tag in VOID and not self._foreign():
            self._structure(tag, line)
        if tag in VOID or self._foreign() or tag not in KNOWN_TAGS:
            return
        self.nest.append((line, "html-self-closing", "<%s ... />" % tag))
        self.handle_starttag_open(tag, attrs, line)

    def handle_starttag_open(self, tag, attrs, line):
        # <div/> really is an OPEN <div> for the browser - keep reading the page the way the browser does
        self._structure(tag, line)
        if tag == "form":
            self.form_depth += 1
        self.stack.append((tag, line))

    def handle_endtag(self, tag):
        line = self.getpos()[0]
        if tag == "select" and self.select is not None:
            if not self.select[1] and len(self.select[2]) > 1:
                self.multi_selected.append((self.select[0], self.select[2]))
            self.select = None
        if tag == "br" and not self._foreign():
            self.end_br.append(line)
        if tag == "form" and self.form_depth:
            self.form_depth -= 1
            if self.form_depth == 0 and self.form_stack:
                self.form_stack.pop()
        if tag == "script" and self.in_script:
            self.scripts.append((self.in_script[0], "".join(self.buf), self.in_script[1]))
            self.in_script = None
        if tag == "style" and self.in_style:
            self.styles.append(("".join(self.buf), self.in_style))
            self.in_style = None
        if tag == "p":
            if self._in({"p"}, SCOPE_STOP | {"button"}):
                self._pop_to({"p"}, SCOPE_STOP | {"button"})
            elif self.p_closer and not self._foreign():
                t, ln, pl = self.p_closer
                self.nest.append((ln, "html-p-closed-early", "<%s> inside the <p> from line %d" % (t, pl)))
                self.p_closer = None
            return
        stop = SCOPE_STOP - {tag}
        if tag in ("tr", "tbody", "thead", "tfoot"):
            stop = {"table", "template"}
        self._pop_to({tag}, stop)

    def handle_data(self, data):
        if self.in_script is not None or self.in_style is not None:
            self.buf.append(data)
            return
        if self.stack and self.stack[-1][0] in TABLE_PARTS and data.strip(" \t\r\n\f") and not self._foreign():
            self.nest.append((self.getpos()[0], "html-outside-table-cell",
                              "the text \"%s\" directly inside <%s>" % (data.strip()[:30], self.stack[-1][0])))


TAG_RE = re.compile(r"<[a-zA-Z][^\s/>]*(?:\s+[^\s=/>\"']+(?:\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s>]+))?)*\s*/?>")
_MASKS = [re.compile(r"<!--.*?-->", re.S), re.compile(r"<(script|style)\b.*?</\1\s*>", re.S | re.I), re.compile(r"<\?.*?\?>", re.S),
          re.compile(r"<%.*?%>", re.S), re.compile(r"\{\{.*?\}\}", re.S), re.compile(r"\{%.*?%\}", re.S),
          re.compile(r"\$\{[^}]*\}"), re.compile(r"<!\[CDATA\[.*?\]\]>", re.S), re.compile(r"<!doctype[^>]*>", re.I)]
_ENT = None


def _entities():
    global _ENT
    if _ENT is None:
        import html.entities
        full = {k[:-1] for k in html.entities.html5 if k.endswith(";")}
        legacy = sorted((k for k in html.entities.html5 if not k.endswith(";")), key=len, reverse=True)
        _ENT = (full, legacy)
    return _ENT


def _blank(m):
    return re.sub(r"[^\n]", " ", m.group(0))


def _html_text_traps(rel, text):
    """Character traps in the visible text of a page: unknown &codes;, &copy2024-style surprises, a stray >."""
    out = []
    code = text
    for rx in _MASKS:
        code = rx.sub(_blank, code)
    # a tag followed by one extra >   e.g.  <div class="box">>
    for m in TAG_RE.finditer(code):
        e = m.end()
        name = re.match(r"<([a-zA-Z][\w-]*)", m.group(0)).group(1)
        if code[e:e + 1] == ">" and code[e + 1:e + 2] != ">" and "=" in m.group(0) and \
                re.match(r"[ \t]*(\n|$)", code[e + 1:e + 40]) and not re.match(r"\s*</%s\s*>" % re.escape(name), code[e + 1:e + 80], re.I):
            add(out, rel, _line(text, e), "html-stray-character", "an extra > after %s" % m.group(0)[:40])
    textonly = TAG_RE.sub(_blank, code)
    full, legacy = _entities()
    shown = re.sub(r"<(code|pre|kbd|samp|xmp|textarea)\b.*?</\1\s*>", _blank, text, flags=re.S | re.I)
    for rx in _MASKS[1:]:
        shown = rx.sub(_blank, shown)
    shown = TAG_RE.sub(_blank, re.sub(r"<!--.*?-->", _blank, shown, flags=re.S))
    dbl = [m for m in re.finditer(r"&amp;([A-Za-z][A-Za-z0-9]*);", shown) if m.group(1) in full and m.group(1) != "amp"]
    if 0 < len(dbl) <= 3 and not re.search(r"&amp;#", shown):      # many of them = a page that SHOWS the codes on purpose
        m = dbl[0]
        add(out, rel, _line(text, m.start()), "html-double-escaped", "`%s` shows \"&%s;\" as text" % (m.group(0), m.group(1)))
    nocode = re.sub(r"<(script|style)\b.*?</\1\s*>", _blank, text, flags=re.S | re.I)
    pos = 0
    while True:
        a = nocode.find("<!--", pos)
        if a < 0:
            break
        b = nocode.find("-->", a + 4)
        body = nocode[a + 4:b if b >= 0 else len(nocode)]
        bad = re.search(r"--[ \t]+>|--!?\s+>", body)
        if bad and re.search(r"<[a-zA-Z]", body[bad.end():]):
            add(out, rel, _line(text, a + 4 + bad.start()), "html-comment-unclosed", "`%s` does not end the comment, so the "
                "page is hidden up to line %s" % (bad.group(0).strip(), _line(text, b) if b >= 0 else "the end"))
        elif b < 0 and re.search(r"<[a-zA-Z]", body):
            add(out, rel, _line(text, a), "html-comment-unclosed", "the comment is never closed - the rest of the page is hidden")
        if b < 0:
            break
        pos = b + 3
    for m in re.finditer(r"&([A-Za-z][A-Za-z0-9]*)(;?)", textonly):
        name, semi = m.group(1), m.group(2)
        line = _line(text, m.start())
        if semi:
            if name in full:
                continue
            hit = next((k for k in legacy if name.startswith(k)), None)
            if hit:
                add(out, rel, line, "html-bad-entity", "`&%s;` - the browser shows it as \"%s%s;\"" % (name, _unescape("&" + hit), name[len(hit):]))
                continue
            close = sorted((_typo_distance(name, k), k) for k in full if abs(len(k) - len(name)) <= 2)
            close = [k for dist, k in close if dist <= (1 if len(name) <= 3 else 2)][:1]
            add(out, rel, line, "html-bad-entity", "`&%s;`%s" % (name, (" - did you mean `&%s;`?" % close[0]) if close else ""))
        else:
            hit = next((k for k in legacy if name.startswith(k)), None)
            nxt = textonly[m.end():m.end() + 1]
            if hit and (len(name) > len(hit) or nxt == "="):
                add(out, rel, line, "html-ambiguous-entity", "`&%s%s` is shown as \"%s%s%s\"" % (name, nxt if nxt == "=" else "", _unescape("&" + hit), name[len(hit):], nxt if nxt == "=" else ""))
    return out


def _unescape(s):
    import html
    return html.unescape(s)


BOOLEAN_ATTRS = {"disabled", "checked", "readonly", "hidden", "required", "selected", "multiple", "autofocus", "novalidate",
                 "async", "defer", "open", "inert", "controls", "autoplay", "loop", "muted", "reversed", "nomodule",
                 "formnovalidate", "playsinline", "allowfullscreen", "default", "ismap", "itemscope"}
FIELD_NO_NAME_OK = {"submit", "button", "reset", "image"}
GARBLED = re.compile("â€[™œ”“˜–—¦¢¡¹ºšž]|â€\u009d"
                     "|Ã[©¨ª«¤¶¼±§¡³­º¸¢´»¹Ÿ–„œ]"
                     "|Â[ °©®·»«£½¼µ]")


MEDIA_TYPES = {"all", "screen", "print", "speech", "tv", "handheld", "projection", "braille", "embossed", "aural", "tty"}


def _bad_media(media):
    """'' if fine, else ' - did you mean ...?' text for an unknown media type."""
    for part in media.split(","):
        w = part.strip().lower()
        w = re.sub(r"^(only|not)\s+", "", w)
        m = re.match(r"([a-z][a-z-]*)\b", w)
        if not m or m.group(1) in MEDIA_TYPES or m.group(1) == "and":
            continue
        close = [t for t in sorted(MEDIA_TYPES) if _typo_distance(m.group(1), t) <= 2]
        return " - `%s` is not a media type%s" % (m.group(1), (", did you mean `%s`?" % close[0]) if close else "")
    return ""


def _html_more(rel, text, p, out):
    for tag, attrs, line, _ in p.tags:
        d = dict(attrs)
        if tag in KNOWN_TAGS:
            for a, v in attrs:
                if a in BOOLEAN_ATTRS and v is not None and v.strip().lower() in ("false", "no", "off", "0"):
                    add(out, rel, line, "html-boolean-false", "<%s %s=\"%s\">" % (tag, a, v))
        if d.get("aria-hidden", "").lower() == "true" and tag in ("a", "button", "input", "select", "textarea") \
                and d.get("tabindex") != "-1" and "disabled" not in d and not (tag == "a" and "href" not in d) \
                and (d.get("type") or "").lower() != "hidden":
            add(out, rel, line, "html-aria-hidden-focus", "<%s aria-hidden=\"true\">" % tag)
        if tag == "base" and d.get("href"):
            add(out, rel, line, "html-base-tag", "<base href=\"%s\">" % d["href"][:40])
    for f in p.forms:
        fa = f["attrs"]
        action = (fa.get("action") or "").strip()
        sends = action and not re.match(r"(#|javascript:)", action, re.I) and not TEMPLATE_MARK.search(action)
        if not sends:
            continue                     # handled by a script (fetch / FormData), which works without these
        files = [x for x in f["fields"] if x[0] == "input" and (x[1].get("type") or "").lower() == "file"]
        if files and ((fa.get("method") or "get").lower() != "post" or (fa.get("enctype") or "").lower() != "multipart/form-data"):
            add(out, rel, f["line"], "html-file-form", "<form action=\"%s\"> has a file field (line %d)" % (action[:30], files[0][2]))
        for tag, d, line in f["fields"]:
            if tag == "input" and (d.get("type") or "text").lower() in FIELD_NO_NAME_OK:
                continue
            if not d.get("name") and "form" not in d and not any(k.startswith((":", "[", "v-", "ng-", "x-", "wire:", "th:", "asp-")) for k in d):
                add(out, rel, line, "html-field-no-name", "<%s%s> in the form from line %d" % (
                    tag, (" id=\"%s\"" % d["id"][:20]) if d.get("id") else "", f["line"]))
    radios = {}
    for tag, attrs, line, in_form in p.tags:
        d = dict(attrs)
        if TEMPLATE_MARK.search(" ".join(str(v) for v in d.values() if v)):
            continue
        if d.get("media") is not None and tag in ("link", "style", "source"):
            bad = _bad_media(d["media"])
            if bad:
                add(out, rel, line, "html-bad-media", "media=\"%s\"%s" % (d["media"][:30], bad))
        if tag == "form" and d.get("method") is not None and d["method"].strip().lower() not in ("get", "post", "dialog"):
            add(out, rel, line, "html-bad-form-method", "method=\"%s\" (sent as GET)" % d["method"][:15])
        if tag == "button" and d.get("type") is not None and d["type"].strip().lower() not in ("submit", "button", "reset", "menu"):
            add(out, rel, line, "html-bad-button-type", "type=\"%s\" - this button SUBMITS the form" % d["type"][:15])
        if tag == "input" and d.get("min") and d.get("max"):
            lo, hi = d["min"].strip(), d["max"].strip()
            try:
                bigger = float(lo) > float(hi)
            except ValueError:
                bigger = len(lo) == len(hi) and re.fullmatch(r"[\d:T-]+", lo + hi) is not None and lo > hi
            if bigger:
                add(out, rel, line, "html-min-max", "min=\"%s\" max=\"%s\"" % (lo[:12], hi[:12]))
        if tag == "input" and (d.get("type") or "").lower() == "radio" and d.get("name"):
            radios.setdefault(d["name"].lower(), []).append((d["name"], line))
        if tag == "input" and (d.get("type") or "").lower() == "hidden" and in_form and \
                re.fullmatch(r"(?i)[\w-]*(price|amount|total|cost|subtotal|discount)[\w-]*", d.get("name") or "") and \
                not re.search(r"(?i)currency|_id$|-id$|code", d.get("name") or ""):
            add(out, rel, line, "html-hidden-price", "<input type=\"hidden\" name=\"%s\" value=\"%s\">" % (d["name"][:20], (d.get("value") or "")[:10]))
        for a in ("href", "src", "action", "poster", "data"):
            v = (d.get(a) or "").strip()
            if not v:
                continue
            if re.match(r"(?i)www\.[a-z0-9-]+\.[a-z]", v):
                add(out, rel, line, "html-no-scheme", "%s=\"%s\"" % (a, v[:40]))
            elif re.match(r"(?i)([a-z]:[\\/]|file:/|\\\\)", v):
                add(out, rel, line, "html-local-path", "%s=\"%s\"" % (a, v[:50]))
    for name, seen in radios.items():
        spellings = sorted({n for n, _ in seen})
        if len(spellings) > 1:
            first = seen[0][0]
            other = next(x for x in seen if x[0] != first)
            add(out, rel, other[1], "html-radio-name", "name=\"%s\" here, but name=\"%s\" on line %d" % (other[0], first, seen[0][1]))
    for sel_line, opts in p.multi_selected:
        add(out, rel, opts[-1], "html-multi-selected", "the <select> from line %d has %d selected options" % (sel_line, len(opts)))
    ids = {(dict(a).get("id") or "") for t, a, _, _ in p.tags}
    for tag, attrs, line, _ in p.tags:
        f = dict(attrs).get("form")
        if f and tag in ("input", "button", "select", "textarea", "fieldset", "output", "object") and f not in ids:
            add(out, rel, line, "html-form-missing", "form=\"%s\" - no form has that id" % f[:30])
    if p.head_closer and p.after_head_close:
        t, ln = p.head_closer
        add(out, rel, ln, "html-tag-in-head", "<%s> - and <%s> on line %d ends up in the body" % (t, p.after_head_close[0][0], p.after_head_close[0][1]))
    for ln in p.end_br:
        add(out, rel, ln, "html-end-br", "</br>")
    if p.headings:
        prev = None
        for lvl, ln in p.headings:
            if prev is not None and lvl > prev + 2:
                add(out, rel, ln, "html-heading-skip", "<h%d> right after <h%d>" % (lvl, prev))
                break
            prev = lvl
    tagnames = {t[0] for t in p.tags}
    if "head" in tagnames and not any(t[0] == "meta" and ("charset" in dict(t[1]) or (dict(t[1]).get("http-equiv") or "").lower() == "content-type")
                                      for t in p.tags):
        visible = re.sub(r"<(script|style)\b.*?</\1\s*>|<!--.*?-->", " ", text, flags=re.S | re.I)
        if re.search(r"[^\x00-\x7f]", visible):
            add(out, rel, 1, "html-no-charset", "")


def check_garbled(rel, text, out):
    """Mojibake: characters saved as UTF-8 and read back as Windows-1252 (or the other way round)."""
    for m in GARBLED.finditer(text):
        ctx = text[max(0, m.start() - 60):m.end() + 60]
        if re.search(r"mojibake|encod|decod|garbl|latin-?1|cp1252|windows-1252|charset", ctx, re.I):
            continue                         # text ABOUT the problem (a fix list, a test), not the problem
        a = text.rfind("\n", 0, m.start()) + 1
        snippet = re.sub(r"<[^>]*>", " ", text[max(a, m.start() - 25):m.end() + 25]).replace("\n", " ").strip()
        add(out, rel, _line(text, m.start()), "text-garbled", "`%s` in \"%s\"" % (m.group(0), snippet))
        return

def check_html(rel, text):
    out = []
    p = _Page()
    try:
        p.feed(text)
        rest = p.rawdata[p.rawdata.find("<") if "<" in p.rawdata else 0:]
        m = re.match(r"<([a-zA-Z][\w-]*)\s[^>]*?=\s*([\"'])", rest)
        if m and m.group(2) not in rest[m.end():]:      # the page ends inside a tag: its quote is never closed
            p.unparsed.append((p.getpos()[0], rest[:40].replace("\n", " ")))
        p.close()
    except Exception:
        return out, p
    templated = bool(TEMPLATE_MARK.search(text))
    ids = {}
    tagnames = [t[0] for t in p.tags]
    for tag, attrs, line, in_form in p.tags:
        names = [a for a, _ in attrs]
        dup = {a for a in names if names.count(a) > 1}
        for a in sorted(dup) if not templated else []:
            add(out, rel, line, "html-duplicate-attribute", "<%s %s=... %s=...>" % (tag, a, a))
        d = dict(attrs)
        i = (d.get("id") or "").strip()
        if i and not TEMPLATE_MARK.search(i):
            if i in ids and not templated:
                add(out, rel, line, "html-duplicate-id", "id=\"%s\" is also used on line %d" % (i[:30], ids[i]))
            ids.setdefault(i, line)
        if tag == "input":
            t = (d.get("type") or "text").strip().lower()
            if t not in INPUT_TYPES and not TEMPLATE_MARK.search(t):
                add(out, rel, line, "html-bad-input-type", "type=\"%s\"" % t[:20])
            if t == "number" and "min" not in d and NUMBER_FIELD.search((d.get("name") or "") + " " + (d.get("id") or "")):
                add(out, rel, line, "html-negative-number", "<input type=\"number\" name=\"%s\"> has no min" % (d.get("name") or d.get("id") or "")[:30])
        if tag == "button" and in_form and "type" not in d and any(a.startswith("on") for a in d):
            add(out, rel, line, "html-button-submits", "<button onclick=...> inside a form, without type")
        if tag == "script":
            t = (d.get("type") or "").strip().lower()
            if t not in SCRIPT_TYPES and re.search(r"java|script|ecma|modul", t):
                add(out, rel, line, "html-bad-script-type", "type=\"%s\"" % t[:30])
        if tag == "img" and "alt" not in d:
            add(out, rel, line, "html-img-alt", "<img src=\"%s\">" % (d.get("src") or "")[:40])
    if not templated:
        for tag, attrs, line, _ in p.tags:
            d = dict(attrs)
            if tag == "label" and d.get("for") and d["for"] not in ids:
                add(out, rel, line, "html-label-target", "<label for=\"%s\"> - no element has that id" % d["for"][:30])
    full_page = "html" in tagnames or "head" in tagnames
    if full_page and not templated:
        if not p.decl:
            add(out, rel, 1, "html-no-doctype", "")
        html_tag = next((t for t in p.tags if t[0] == "html"), None)
        if html_tag and "lang" not in dict(html_tag[1]):
            add(out, rel, html_tag[2], "html-no-lang", "")
        if "head" in tagnames:
            if not any(t[0] == "meta" and (dict(t[1]).get("name") or "").lower() == "viewport" for t in p.tags):
                add(out, rel, 1, "html-no-viewport", "")
            if "title" not in tagnames:
                add(out, rel, 1, "html-no-title", "")
    if not CONTROL_FLOW.search(text):
        broken = {ln for ln, _ in p.unparsed} | {ln for t, attrs, ln, _ in p.tags for a, v in attrs if v and a in PLAIN_ATTRS and re.search(r"<[/a-zA-Z!]", v)}
        for line, kind, detail in p.nest:
            m = re.search(r"line (\d+)", detail)
            if m and int(m.group(1)) in broken:
                continue                        # only an echo of the quote that was never closed
            add(out, rel, line, kind, detail)
        for line, snippet in p.unparsed:
            add(out, rel, line, "html-unclosed-quote", "`%s` - the quote is never closed" % snippet)
    quote_broken = {ln for ln, _ in p.unparsed} | {ln for t, at, ln, _ in p.tags for a, v in at
                                                   if v and a in PLAIN_ATTRS and re.search(r"<[/a-zA-Z!]", v)}
    for tag, attrs, line, _ in p.tags:
        for a, v in attrs:
            if a and set(a) <= set("\"'"):
                add(out, rel, line, "html-stray-character", "an extra %s in <%s ...>" % (a, tag))
            elif a and re.search(r"[\"']", a) and not templated and line not in quote_broken:
                prev = next(((x, y) for x, y in reversed(attrs[:attrs.index((a, v))]) if y is not None), None)
                add(out, rel, line, "html-nested-quote", ("%s=\"%s\" ends before %s" % (prev[0], prev[1][:25], a.strip("\"'")[:20]))
                    if prev else "<%s ... %s>" % (tag, a[:20]))
            elif a in PLAIN_ATTRS and v and not TEMPLATE_MARK.search(v) and not re.match(r"\s*(data|javascript):", v, re.I) and \
                    (re.search(r"<[/a-zA-Z!]", v) or re.search(r"[\"']\s+[a-zA-Z-]+\s*=\s*[\"']", v)):
                add(out, rel, line, "html-unclosed-quote", "%s=\"%s...\" on <%s>" % (a, v.replace("\n", " ")[:25], tag))
        if tag == "meta" and (dict(attrs).get("name") or "").lower() == "viewport" and \
                re.search(r"user-scalable\s*=\s*(no|0)\b|maximum-scale\s*=\s*1(\.0*)?(?![\d.])", dict(attrs).get("content") or "", re.I):
            add(out, rel, line, "html-zoom-blocked", dict(attrs).get("content")[:60])
    if not CONTROL_FLOW.search(text):
        _html_more(rel, text, p, out)
    seen_old = set()
    for tag, attrs, line, _ in p.tags:
        if tag in OLD_TAGS and tag not in seen_old:
            seen_old.add(tag)
            add(out, rel, line, "html-old-tag", "<%s>" % tag)
    out += _html_text_traps(rel, text)
    for css, line in p.styles:
        for f in check_css(rel, css):
            f["line"] += line - 1
            out.append(f)
    # inline scripts are JavaScript too
    for attrs, code, line in p.scripts:
        t = (attrs.get("type") or "").lower()
        if attrs.get("src") or t not in SCRIPT_TYPES or not code.strip():
            continue
        for f in check_js(rel + ".js", code):
            f["line"] += line - 1
            f["file"] = rel
            out.append(f)
    return out, p


# =================================================================================================== CSS
CSS_PROPS = set("""
accent-color align-content align-items align-self align-tracks all anchor-name animation animation-composition animation-delay
animation-direction animation-duration animation-fill-mode animation-iteration-count animation-name animation-play-state
animation-range animation-timeline animation-timing-function appearance aspect-ratio backdrop-filter backface-visibility background
background-attachment background-blend-mode background-clip background-color background-image background-origin background-position
background-position-x background-position-y background-repeat background-size block-size border border-block border-block-color
border-block-end border-block-end-color border-block-end-style border-block-end-width border-block-start border-block-start-color
border-block-start-style border-block-start-width border-block-style border-block-width border-bottom border-bottom-color
border-bottom-left-radius border-bottom-right-radius border-bottom-style border-bottom-width border-collapse border-color
border-end-end-radius border-end-start-radius border-image border-image-outset border-image-repeat border-image-slice
border-image-source border-image-width border-inline border-inline-color border-inline-end border-inline-end-color
border-inline-end-style border-inline-end-width border-inline-start border-inline-start-color border-inline-start-style
border-inline-start-width border-inline-style border-inline-width border-left border-left-color border-left-style border-left-width
border-radius border-right border-right-color border-right-style border-right-width border-spacing border-start-end-radius
border-start-start-radius border-style border-top border-top-color border-top-left-radius border-top-right-radius border-top-style
border-top-width border-width bottom box-decoration-break box-shadow box-sizing break-after break-before break-inside caption-side
caret-color clear clip clip-path clip-rule color color-interpolation color-interpolation-filters color-scheme column-count column-fill
column-gap column-rule column-rule-color column-rule-style column-rule-width column-span column-width columns contain
contain-intrinsic-block-size contain-intrinsic-height contain-intrinsic-inline-size contain-intrinsic-size contain-intrinsic-width
container container-name container-type content content-visibility counter-increment counter-reset counter-set cursor cx cy d direction
display dominant-baseline empty-cells fill fill-opacity fill-rule filter flex flex-basis flex-direction flex-flow flex-grow flex-shrink
flex-wrap float flood-color flood-opacity font font-display font-family font-feature-settings font-kerning font-language-override
font-optical-sizing font-palette font-size font-size-adjust font-stretch font-style font-synthesis font-variant font-variant-alternates
font-variant-caps font-variant-east-asian font-variant-ligatures font-variant-numeric font-variant-position font-variation-settings
font-weight forced-color-adjust gap grid grid-area grid-auto-columns grid-auto-flow grid-auto-rows grid-column grid-column-end
grid-column-gap grid-column-start grid-gap grid-row grid-row-end grid-row-gap grid-row-start grid-template grid-template-areas
grid-template-columns grid-template-rows hanging-punctuation height hyphenate-character hyphens image-orientation image-rendering
inline-size inset inset-block inset-block-end inset-block-start inset-inline inset-inline-end inset-inline-start isolation
justify-content justify-items justify-self left letter-spacing lighting-color line-break line-clamp line-height list-style
list-style-image list-style-position list-style-type margin margin-block margin-block-end margin-block-start margin-bottom
margin-inline margin-inline-end margin-inline-start margin-left margin-right margin-top marker marker-end marker-mid marker-start
mask mask-border mask-clip mask-composite mask-image mask-mode mask-origin mask-position mask-repeat mask-size mask-type math-depth
math-style max-block-size max-height max-inline-size max-width min-block-size min-height min-inline-size min-width mix-blend-mode
object-fit object-position offset offset-anchor offset-distance offset-path offset-position offset-rotate opacity order orphans outline
outline-color outline-offset outline-style outline-width overflow overflow-anchor overflow-block overflow-clip-margin overflow-inline
overflow-wrap overflow-x overflow-y overscroll-behavior overscroll-behavior-block overscroll-behavior-inline overscroll-behavior-x
overscroll-behavior-y padding padding-block padding-block-end padding-block-start padding-bottom padding-inline padding-inline-end
padding-inline-start padding-left padding-right padding-top page page-break-after page-break-before page-break-inside paint-order
perspective perspective-origin place-content place-items place-self pointer-events position position-anchor position-area
position-try print-color-adjust quotes r resize right rotate row-gap ruby-align ruby-position rx ry scale scroll-behavior scroll-margin
scroll-margin-block scroll-margin-bottom scroll-margin-inline scroll-margin-left scroll-margin-right scroll-margin-top scroll-padding
scroll-padding-block scroll-padding-bottom scroll-padding-inline scroll-padding-left scroll-padding-right scroll-padding-top
scroll-snap-align scroll-snap-stop scroll-snap-type scroll-timeline scrollbar-color scrollbar-gutter scrollbar-width
shape-image-threshold shape-margin shape-outside shape-rendering speak stop-color stop-opacity stroke stroke-dasharray
stroke-dashoffset stroke-linecap stroke-linejoin stroke-miterlimit stroke-opacity stroke-width tab-size table-layout text-align
text-align-last text-anchor text-combine-upright text-decoration text-decoration-color text-decoration-line text-decoration-skip-ink
text-decoration-style text-decoration-thickness text-emphasis text-emphasis-color text-emphasis-position text-emphasis-style
text-indent text-justify text-orientation text-overflow text-rendering text-shadow text-size-adjust text-transform text-underline-offset
text-underline-position text-wrap text-wrap-mode text-wrap-style top touch-action transform transform-box transform-origin
transform-style transition transition-behavior transition-delay transition-duration transition-property transition-timing-function
translate unicode-bidi user-select vector-effect vertical-align view-timeline view-transition-name visibility white-space
white-space-collapse widows width will-change word-break word-spacing word-wrap writing-mode x y z-index zoom src unicode-range
size marks bleed ascent-override descent-override line-gap-override size-adjust font-named-instance base-palette override-colors
syntax inherits initial-value navigation types field-sizing interpolate-size reading-flow text-spacing-trim text-autospace
""".split())
CSS_LENGTH_PROPS = set("""width height min-width min-height max-width max-height margin margin-top margin-right margin-bottom margin-left
padding padding-top padding-right padding-bottom padding-left top right bottom left font-size border-width border-radius gap row-gap
column-gap letter-spacing word-spacing outline-width outline-offset text-indent flex-basis border-top-width border-right-width
border-bottom-width border-left-width inset""".split())


def _typo_distance(a, b, limit=2):
    """Number of single-letter mistakes (wrong, missing, extra, or two letters swapped) between a and b."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev2, prev = None, list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if prev2 is not None and i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        prev2, prev = prev, cur
    return prev[-1]


def _closest_prop(prop):
    allowed = 1 if len(prop) <= 7 else 2
    best = min(CSS_PROPS, key=lambda k: (_typo_distance(prop, k, allowed), k))
    return best if _typo_distance(prop, best, allowed) <= allowed else None


def _css_strip(text):
    out = re.sub(r"/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)
    return re.sub(r"(['\"])(?:\\.|(?!\1).)*\1", lambda m: m.group(1) + " " * (len(m.group(0)) - 2) + m.group(1), out)


def _decls(body, base_off):
    """[(offset, prop, value)] of the declarations in one { } block."""
    res, depth, start = [], 0, 0
    for k, ch in enumerate(body + ";"):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == ";" and depth <= 0:
            part = body[start:k]
            if ":" in part:
                prop, val = part.split(":", 1)
                if prop.strip() and re.fullmatch(r"\s*-?-?[A-Za-z][\w-]*\s*", prop):
                    res.append((base_off + start + (len(part) - len(part.lstrip())), prop.strip().lower(), val.strip()))
            start = k + 1
    return res


TABLE_TR = re.compile(r"\btable\s*>\s*tr\b(?![\w-])")


CSS_GLOBAL = {"inherit", "initial", "unset", "revert", "revert-layer"}
_ALIGN = {"normal", "stretch", "center", "start", "end", "flex-start", "flex-end", "self-start", "self-end", "left", "right",
          "baseline", "first", "last", "safe", "unsafe", "space-between", "space-around", "space-evenly", "anchor-center", "legacy"}
CSS_KEYWORDS = {
    "display": {"block", "inline", "inline-block", "flex", "inline-flex", "grid", "inline-grid", "none", "contents", "flow-root",
                "list-item", "table", "inline-table", "table-row", "table-cell", "table-column", "table-row-group",
                "table-header-group", "table-footer-group", "table-column-group", "table-caption", "ruby", "ruby-text",
                "run-in", "flow", "math", "ruby-base", "ruby-base-container", "ruby-text-container", "-webkit-box",
                "-webkit-inline-box", "-ms-flexbox", "-ms-inline-flexbox", "-moz-box", "-ms-grid", "-ms-inline-grid", "subgrid",
                "masonry", "grid-lanes", "inline-grid-lanes", "inline-list-item", "-webkit-flex", "-webkit-inline-flex", "-moz-inline-box", "-moz-inline-stack"},
    "position": {"static", "relative", "absolute", "fixed", "sticky", "-webkit-sticky"},
    "float": {"left", "right", "none", "inline-start", "inline-end"},
    "clear": {"left", "right", "both", "none", "inline-start", "inline-end"},
    "visibility": {"visible", "hidden", "collapse"},
    "overflow": {"visible", "hidden", "scroll", "auto", "clip", "overlay"},
    "overflow-x": {"visible", "hidden", "scroll", "auto", "clip", "overlay"},
    "overflow-y": {"visible", "hidden", "scroll", "auto", "clip", "overlay"},
    "box-sizing": {"border-box", "content-box", "padding-box"},
    "flex-direction": {"row", "row-reverse", "column", "column-reverse"},
    "flex-wrap": {"nowrap", "wrap", "wrap-reverse"},
    "justify-content": _ALIGN, "align-items": _ALIGN, "align-self": _ALIGN | {"auto"}, "align-content": _ALIGN,
    "justify-items": _ALIGN, "justify-self": _ALIGN | {"auto"}, "place-items": _ALIGN, "place-content": _ALIGN,
    "text-align": {"left", "right", "center", "justify", "start", "end", "match-parent", "justify-all", "-webkit-center",
                   "-moz-center", "-webkit-left", "-webkit-right", "-khtml-center"},
    "text-transform": {"none", "uppercase", "lowercase", "capitalize", "full-width", "full-size-kana", "math-auto"},
    "font-style": {"normal", "italic", "oblique"},
    "white-space": {"normal", "nowrap", "pre", "pre-wrap", "pre-line", "break-spaces", "collapse", "preserve", "preserve-breaks",
                    "preserve-spaces", "wrap", "-moz-pre-wrap", "-o-pre-wrap", "-pre-wrap"},
    "pointer-events": {"auto", "none", "visiblepainted", "visiblefill", "visiblestroke", "visible", "painted", "fill", "stroke",
                       "all", "bounding-box"},
    "object-fit": {"fill", "contain", "cover", "none", "scale-down"},
    "resize": {"none", "both", "horizontal", "vertical", "block", "inline"},
    "user-select": {"none", "auto", "text", "all", "contain", "element"},
    "table-layout": {"auto", "fixed"},
    "border-collapse": {"collapse", "separate"},
    "list-style-position": {"inside", "outside"},
    "backface-visibility": {"visible", "hidden"},
    "direction": {"ltr", "rtl"},
    "word-break": {"normal", "break-all", "keep-all", "break-word", "auto-phrase"},
    "overflow-wrap": {"normal", "break-word", "anywhere"},
    "scroll-behavior": {"auto", "smooth"},
}
CSS_UNITS = {"px", "em", "rem", "vh", "vw", "vmin", "vmax", "vb", "vi", "svh", "lvh", "dvh", "svw", "lvw", "dvw", "svmin", "svmax",
             "lvmin", "lvmax", "dvmin", "dvmax", "ch", "ex", "cap", "ic", "lh", "rlh", "rex", "rch", "ric", "rcap", "cm", "mm", "q",
             "in", "pt", "pc", "deg", "rad", "grad", "turn", "s", "ms", "hz", "khz", "dpi", "dpcm", "dppx", "x", "fr", "cqw", "cqh",
             "cqi", "cqb", "cqmin", "cqmax", "e"}
UNIT_FREE_PROPS = re.compile(r"^(font-family|content|grid-template-areas|grid-area|animation|animation-name|counter-|will-change|"
                             r"font-feature-settings|font-variation-settings|quotes|src|unicode-range|transition-property|"
                             r"list-style-type|font$|mask|filter|-)")


def _css_depths(code):
    """brace depth at every position of the (comment/string-blanked) CSS"""
    d, out = 0, []
    for ch in code:
        out.append(d)
        if ch == "{":
            d += 1
        elif ch == "}":
            d = max(0, d - 1)
    return out


def check_css_more(rel, text, code, out):
    code_nourl = re.sub(r"url\([^)]*\)", lambda m: "url(" + " " * (len(m.group(0)) - 5) + ")", code)
    depth = _css_depths(code_nourl)
    # // comments
    for m in re.finditer(r"(?m)^[ \t]*//[^\n]*", code_nourl):
        if depth[m.start()] == 0:
            add(out, rel, _line(text, m.start()), "css-line-comment", "`%s` - the rule after it is thrown away" % m.group(0).strip()[:40])
        elif not m.group(0).rstrip().endswith(";"):
            add(out, rel, _line(text, m.start()), "css-line-comment", "`%s` - it swallows the next line" % m.group(0).strip()[:40])
    # @import after other rules
    seen_rule = None
    for m in re.finditer(r"@import\b|@charset\b|@layer\s+[\w\s,.-]+;|[^\s{};@][^{};]*\{", code_nourl):
        if m.group(0).startswith("@import"):
            if seen_rule is not None and depth[m.start()] == 0:
                add(out, rel, _line(text, m.start()), "css-late-import", "after the rule on line %d" % seen_rule)
        elif not m.group(0).startswith("@") and depth[m.start()] == 0 and seen_rule is None:
            seen_rule = _line(text, m.start())
    # media queries without units
    for m in re.finditer(r"@(media|container)\b[^{;]*", code_nourl):
        for q in re.finditer(r"\(\s*((?:min-|max-)?(?:width|height|inline-size|block-size))\s*:\s*(-?\d*\.?\d+)\s*\)", m.group(0)):
            if float(q.group(2)) != 0:
                add(out, rel, _line(text, m.start()), "css-media-no-unit", "`(%s: %s)` - %s what? (px, em ...)" % (q.group(1), q.group(2), q.group(2)))
    for m in re.finditer(r"\{([^{}]*)\}", code_nourl):
        for off, prop, val in _decls(m.group(1), m.start(1)):
            if prop.startswith("--"):
                continue
            line = _line(text, off)
            v = re.sub(r"\s*!important\s*$", "", val, flags=re.I)
            # two declarations run together (missing ;)
            mm = re.search(r"(?:^|\s)([a-z-]+)\s*:\s*\S", v)
            if mm and mm.group(1) in CSS_PROPS and "(" not in v[:mm.start()] and not re.search(r"\w:\w", mm.group(0)):
                add(out, rel, line, "css-missing-semicolon", "`%s: %s` - no ; before `%s`" % (prop, v[:mm.start()].strip()[:20], mm.group(1)))
                continue
            # calc() spacing
            for cm in re.finditer(r"\b(?:calc|clamp|min|max)\((.*)\)", v):
                inner = cm.group(1)
                inner = re.sub(r"var\([^()]*\)", "V", inner)
                if re.search(r"(\d|%|[a-zA-Z]|\))[+-](\d|\.\d|\(|V)", re.sub(r"\d[eE][+-]\d", "0", inner)) and \
                        not re.search(r"[a-zA-Z]-[a-zA-Z]", inner.replace("V", "")) or \
                        re.search(r"(\d|%|[a-zA-Z]|\))\s+[+-](\d|\.\d|V)", inner):
                    add(out, rel, line, "css-calc-spacing", "`%s`" % cm.group(0)[:40])
                    break
            # keywords
            allowed = CSS_KEYWORDS.get(prop)
            if allowed and "(" not in v and not TEMPLATE_MARK.search(v):
                for tok in re.split(r"[\s,]+", v.lower()):
                    if tok and tok not in allowed and tok not in CSS_GLOBAL and not tok.startswith(("-", "$")) and not re.match(r"\.?\d", tok):
                        close = sorted((_typo_distance(tok, k), k) for k in allowed)
                        hint = (" - did you mean `%s`?" % close[0][1]) if close and close[0][0] <= 2 else ""
                        add(out, rel, line, "css-bad-keyword", "`%s: %s`%s" % (prop, v[:30], hint))
                        break
            # units
            if not UNIT_FREE_PROPS.match(prop) and not TEMPLATE_MARK.search(v):
                vv = re.sub(r"url\([^)]*\)|#[0-9a-fA-F]+\b|\"[^\"]*\"|'[^']*'|var\([^()]*\)", " ", v)
                bad = None
                for um in re.finditer(r"(?<![\w.#-])(-?\d*\.?\d+)([a-zA-Z]+)\b", vv):
                    if um.group(2).lower() not in CSS_UNITS:
                        bad = "`%s` - %s is not a unit" % (um.group(0), um.group(2))
                        break
                if not bad:
                    um = re.search(r"(?<![\w.#-])(-?\d*\.?\d+)\s+(px|em|rem|vh|vw|%|ms|deg)\b", vv)
                    if um:
                        bad = "`%s` - the unit must touch the number" % um.group(0)
                if bad:
                    add(out, rel, line, "css-bad-unit", bad)


def css_variable_checks(texts):
    """var(--name) where --name is defined nowhere in the project"""
    out = []
    defined, uses, external, families = set(), [], False, set()
    for rel, t in texts.items():
        ext = rel.rsplit(".", 1)[-1].lower()
        if ext not in ("css", "html", "htm", "js", "mjs", "jsx", "ts", "tsx", "vue", "svelte", "scss", "less"):
            continue
        defined |= set(re.findall(r"(--[A-Za-z0-9_-]+)\s*:", t))
        defined |= set(re.findall(r"@property\s+(--[\w-]+)", t))
        for fm in re.finditer(r"@function\s+--[\w-]+\s*\(([^)]*)\)", t):
            defined |= set(re.findall(r"--[\w-]+", fm.group(1)))   # @function --x(--size, --tint): its inputs
        defined |= set(re.findall(r"""setProperty\(\s*["'`](--[\w-]+)""", t))
        defined |= set(re.findall(r"""["'`](--[\w-]+)["'`]\s*[:\]]""", t))
        if ext in ("scss", "less", "vue", "svelte", "jsx", "tsx"):
            external = True                           # styles that are built or injected: can't see every definition
        if re.search(r"""<link[^>]+href=["'](https?:)?//[^"']+\.css|@import\s+(url\()?["']?(?!\.|/)[\w@]|import\s+["'][^."'/][^"']*\.css["']""", t):
            external = True
        for lm in re.finditer(r"""<link\b[^>]*\bhref=["']([^"']+\.css)(?:\?[^"']*)?["']""", t):
            href = lm.group(1)
            local = posixpath.normpath(posixpath.join(posixpath.dirname(rel), href.lstrip("/")))
            if re.search(r"\{|\$|//", href) or local not in texts:
                external = True                       # a style sheet from a library or a server path: its variables are out of sight
                families |= {w.lower() for w in re.findall(r"[A-Za-z]{3,}", href)}
        if ext in ("css", "html", "htm"):
            code = _css_strip(t) if ext == "css" else t
            for m in re.finditer(r"var\(\s*(--[A-Za-z0-9_-]+)\s*\)", code):
                uses.append((rel, t, m))
    for rel, t, m in uses:
        name = m.group(1)
        if name in defined or name[2:].split("-")[0].lower() in families:
            continue                                  # --lumo-... with lumo.css linked: defined by that library
        close = sorted((_typo_distance(name, d), d) for d in defined if abs(len(d) - len(name)) <= 2)
        close = [d for dist, d in close if dist <= 2]
        if external and not close:
            continue                                  # may come from a framework or a library style sheet
        add(out, rel, _line(t, m.start()), "css-undefined-var", "`%s` is never defined%s" % (
            m.group(0), (" - did you mean `%s`?" % close[0]) if close else ""))
    return out


def check_css(rel, text, rendered=None):
    out = []
    code = _css_strip(text)
    if "#{" in code or re.search(r"(^|\n)\s*[$@][\w-]+\s*:", code):
        return out                                   # Sass / Less syntax inside a .css file - not plain CSS
    check_css_more(rel, text, code, out)
    for m in re.finditer(r"@media\s+([^{;]+)\{", code):
        bad = _bad_media(m.group(1))
        if bad:
            add(out, rel, _line(text, m.start()), "html-bad-media", "`@media %s`%s" % (m.group(1).strip()[:30], bad))
    positioned, zrules = set(), []
    for m in re.finditer(r"([^{};]*)\{([^{}]*)\}", code):
        sel = m.group(1).strip()
        props = {pr for _, pr, _ in _decls(m.group(2), 0)}
        if "position" in props:
            positioned |= set(re.findall(r"[.#][\w-]+", sel))
        if "z-index" in props and "position" not in props and not sel.startswith("@"):
            zrules.append((sel, m.start(2) + m.group(2).find("z-index")))
    flex_file = re.search(r"display\s*:\s*(inline-)?(flex|grid)", code)
    for sel, off in zrules:
        last = [re.split(r"[\s>+~]+", x.strip())[-1] for x in sel.split(",")]
        marks = set(re.findall(r"[.#][\w-]+", " ".join(last)))
        roots = [re.split(r"[\s>+~]+", x.strip()) for x in sel.split(",")]
        widget = rendered is not None and all(len(r) > 1 and re.findall(r"[.#]([\w-]+)", r[0]) and
                                              not any(n in rendered for n in re.findall(r"[.#]([\w-]+)", r[0])) for r in roots)
        if widget:
            continue                                  # #swagger-ui .x: restyling markup a library builds - its layout (flex?) is out of sight
        if marks and not (marks & positioned) and not flex_file and not re.search(r":(before|after)\b|dialog|popover|\[open\]", sel):
            add(out, rel, _line(text, off), "css-zindex-no-position", "`%s` has z-index but no position" % sel[:40])
    for m in TABLE_TR.finditer(re.sub(r"\{[^{}]*\}", lambda b: re.sub(r"[^\n]", " ", b.group(0)), code)):
        add(out, rel, _line(text, m.start()), "css-table-tr", "`%s`" % m.group(0).strip())
    for m in re.finditer(r"\{([^{}]*)\}", code):
        body = m.group(1)
        decls = _decls(body, m.start(1))
        seen = {}
        for off, prop, val in decls:
            line = _line(text, off)
            v = re.sub(r"\s*!important\s*$", "", val, flags=re.I)
            if prop.startswith("-"):
                continue
            if prop not in CSS_PROPS:
                close = _closest_prop(prop)
                if close:
                    add(out, rel, line, "css-unknown-property", "`%s` - did you mean `%s`?" % (prop, close))
                continue
            for hm in re.finditer(r"(?<![\w-])#([0-9A-Za-z]+)\b", re.sub(r"url\([^)]*\)", "", v)):
                h = hm.group(1)
                if len(h) not in (3, 4, 6, 8) or not re.fullmatch(r"[0-9a-fA-F]+", h):
                    add(out, rel, line, "css-bad-color", "`%s: %s`" % (prop, v[:40]))
                    break
            if prop in ("transition", "transition-duration", "transition-delay", "animation-duration", "animation-delay"):
                bare = [t for t in re.split(r"[\s,]+", re.sub(r"\([^)]*\)", "", v)) if re.fullmatch(r"-?(\d+\.?\d*|\.\d+)", t) and float(t) != 0]
                if bare:
                    add(out, rel, line, "css-missing-time-unit", "`%s: %s` - %s what? (s or ms)" % (prop, v[:30], bare[0]))
            if prop in CSS_LENGTH_PROPS and "(" not in v:
                bad = [t for t in v.split() if re.fullmatch(r"-?(\d+\.?\d*|\.\d+)", t) and float(t) != 0]
                if bad and not any(f["kind"] == "css-bad-unit" and f["line"] == line for f in out):
                    add(out, rel, line, "css-missing-unit", "`%s: %s` - %s what?" % (prop, v[:30], bad[0]))
            if prop in seen and seen[prop][1] != v and "(" not in v + seen[prop][1] and \
                    not re.search(r"-(webkit|moz|ms|o)-", v + seen[prop][1]) and "!important" not in (val + seen[prop][2]).lower():
                add(out, rel, line, "css-duplicate-property", "`%s` is also set on line %d (to %s)" % (prop, seen[prop][0], seen[prop][1][:20]))
            seen[prop] = (line, v, val)
    return out


# =================================================================================================== JSON
BUILD_DIRS = ("dist/", "build/", "lib/", "out/", "es/", "cjs/", "esm/", "umd/", ".next/", "public/build/")



def _installed_pkg(path, pj):
    """'node_modules/@scope/pkg/x.js' -> is that package listed in package.json (so npm install brings the file)?"""
    rest = path.split("node_modules/", 1)[1].split("/")
    name = "/".join(rest[:2]) if rest[0].startswith("@") else rest[0]
    return any(name in (pj.get(k) or {}) for k in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies")
               if isinstance(pj.get(k), dict))

def check_json(rel, text, project_root, files):
    out = []
    dups = []

    def hook(pairs):
        keys = [k for k, _ in pairs]
        for k in {k for k in keys if keys.count(k) > 1}:
            dups.append(k)
        return dict(pairs)
    try:
        data = json.loads(text, object_pairs_hook=hook)
    except ValueError:
        return out                                   # broken JSON is the syntax check's job
    for k in sorted(set(dups)):
        hits = [mm.start() for mm in re.finditer(r'"%s"\s*:' % re.escape(k), text)]
        add(out, rel, _line(text, hits[1]) if len(hits) > 1 else 1, "json-duplicate-key", "\"%s\"" % k[:40])
    if posixpath.basename(rel) == "package.json" and isinstance(data, dict):
        base = posixpath.dirname(rel)

        def exists(p):
            p = posixpath.normpath(posixpath.join(base, p))      # not lstrip("./"): it eats the dot of ".opencode/"
            if p in files or any(f.startswith(p.rstrip("/") + "/") for f in files) or \
                    any(f == p + ext for f in files for ext in (".js", ".ts", ".mjs", ".cjs", "/index.js")):
                return True
            disk = os.path.join(str(project_root), *p.split("/"))       # hidden folders are not in the file list
            return any(os.path.exists(disk + ext) for ext in ("", ".js", ".ts", ".mjs", ".cjs", "/index.js"))
        for key in ("main", "module", "browser"):
            v = data.get(key)
            if isinstance(v, str) and v and not re.sub(r"^(?:\./)+", "", v).startswith(BUILD_DIRS) and not exists(v):
                hit = re.search(r'"%s"\s*:' % key, text)
                add(out, rel, _line(text, hit.start()) if hit else 1, "json-missing-file", "\"%s\": \"%s\"" % (key, v[:50]))
        for name, cmd in (data.get("scripts") or {}).items():
            if not isinstance(cmd, str):
                continue
            for sm in re.finditer(r"\b(?:node|nodemon|ts-node|tsx|python3?|deno run|bun)\s+(?:--?[\w-]+(?:=\S+)?\s+)*([\w./-]+\.(?:js|mjs|cjs|ts|py))\b", cmd):
                target = sm.group(1)
                if "node_modules/" in target and _installed_pkg(target, data):
                    continue                # node_modules/electron/install.js appears with npm install
                if not re.sub(r"^(?:\./)+", "", target).startswith(BUILD_DIRS) and not exists(target):
                    hit = re.search(r'"%s"\s*:' % re.escape(name), text)
                    add(out, rel, _line(text, hit.start()) if hit else 1, "json-missing-file", "script \"%s\" runs %s" % (name, target))
        nm = data.get("name")
        if isinstance(nm, str) and (nm != nm.lower() or " " in nm):
            hit = re.search(r'"name"\s*:', text)
            add(out, rel, _line(text, hit.start()) if hit else 1, "json-bad-package-name", "\"%s\"" % nm[:40])
        for sect in ("dependencies", "devDependencies"):
            for dep, ver in (data.get(sect) or {}).items():
                if isinstance(ver, str) and ver.strip() in ("*", "latest", "x", ""):
                    hit = re.search(r'"%s"\s*:' % re.escape(dep), text)
                    add(out, rel, _line(text, hit.start()) if hit else 1, "json-unpinned", "\"%s\": \"%s\"" % (dep, ver))
    return out


# =================================================================================================== Markdown
def _slug(h):
    h = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", h)                                    # pictures (badges) in headings
    h = re.sub(r"<[^>]+>|`|\*|\[([^\]]*)\]\([^)]*\)", lambda m: m.group(1) or "", h)
    h = re.sub(r"(?<![\w])_+(?=\S)|(?<=\S)_+(?![\w])", "", h).strip().lower()           # _emphasis_ is not part of the name
    h = re.sub(r"[^\w\- ]", "", h, flags=re.U)
    return h.replace(" ", "-")


def _md_parts(text):
    """(lines with code blocks/inline code blanked, [slugs of headings], unclosed fence line or None)"""
    lines = text.split("\n")
    out, slugs, counts = [], [], {}
    fence, fence_line = None, None
    for i, ln in enumerate(lines):
        fm = re.match(r"^ {0,3}(`{3,}|~{3,})", ln)
        if fm and fm.group(1)[0] == "`" and "`" in ln.strip()[len(fm.group(1)):]:
            fm = None                                    # not a fence: a backtick fence's line holds no other backtick
        if fm and fm.group(1)[0] == "~" and len(ln.strip()) > 6 and ln.strip().endswith("~~~"):
            fm = None                                    # Franklin.jl raw HTML on one line: ~~~<h4>Title</h4>~~~
        if fence:
            out.append("")
            if fm and fm.group(1)[0] == fence[0] and len(fm.group(1)) >= len(fence) and not ln.strip()[len(fm.group(1)):].strip():
                fence = None
            continue
        if fm:
            fence, fence_line = fm.group(1), i + 1
            out.append("")
            continue
        clean = re.sub(r"`[^`\n]*`", lambda m: " " * len(m.group(0)), ln)
        out.append(clean)
        hm = re.match(r"^ {0,3}#{1,6}\s+(.+?)\s*#*\s*$", ln)
        prev = lines[i - 1] if i else ""
        if not hm and re.match(r"^ {0,3}(=+|-+)\s*$", ln) and prev.strip() and out[-2:-1] != [""] and \
                not re.match(r"^ {0,3}([-*+]\s|\d+[.)]\s|#|>|\||(=+|-+)\s*$)", prev):
            hm = re.match(r"\s*(.+?)\s*$", prev)          # "Keycloak server" + a line of ----- under it = a heading
        if hm:
            s = _slug(hm.group(1))
            n = counts.get(s, 0)
            counts[s] = n + 1
            slugs.append(s if n == 0 else "%s-%d" % (s, n))
    for m in re.finditer(r"<[a-z][^>]*\b(?:name|id)\s*=\s*[\"']([^\"']+)", text, re.I):
        slugs.append(m.group(1).lower())
    for m in re.finditer(r"<[a-z][\w-]*-[\w-]*\s[^>]*\btitle\s*=\s*\"([^\"]+)\"", text, re.I):
        slugs.append(_slug(m.group(1)))          # docs-site components: <docs-step title="Create Hello World"> makes #create-hello-world
    for m in re.finditer(r"^\[\^([^\]]+)\]:", text, re.M):                              # footnotes
        slugs += ["fn-" + m.group(1).lower(), "user-content-fn-" + m.group(1).lower()]
    return out, slugs, (fence_line if fence else None)


def _md_exists(cand, files):
    cand = cand.rstrip("/")
    return any(c in files for c in (cand, cand + ".md", cand + ".mdx", cand + "/README.md", cand + "/index.md", cand + ".html")) \
        or any(f.startswith(cand + "/") for f in files)


def _md_site_root_link(path, base, files):
    """Docs sites (angular.dev, Docusaurus, MkDocs ...) often write links from the content root, without ./ or ../
    and without .md: [guide](guide/di/overview). True = found that way, None = a generated page we cannot check
    (its first folder exists nowhere above this file), False = really missing."""
    if path.startswith("."):
        return False
    named_file = "." in path.rstrip("/").rsplit("/", 1)[-1]
    path = path.lstrip("/")
    if not path:
        return None                              # "/" - the site's home page
    if _md_exists(posixpath.normpath(posixpath.join(base, path)), files):
        return True
    if not named_file:
        # no file name, just a route (/guide/signals/resource, api/core/inject): docs sites map routes to pages in
        # their own config, so a route that is not a file here proves nothing - say nothing rather than guess
        parts = base.split("/") if base else []
        for k in range(len(parts), -1, -1):
            anc = "/".join(parts[:k])
            if _md_exists(posixpath.join(anc, path) if anc else path, files):
                return True
        return None
    first = path.split("/")[0]
    parts = base.split("/") if base else []
    known_root = False
    for k in range(len(parts), -1, -1):
        anc = "/".join(parts[:k])
        cand = posixpath.join(anc, path) if anc else path
        if _md_exists(cand, files):
            return True
        if "/" in path and _md_exists(posixpath.join(anc, first) if anc else first, files):
            known_root = True
    if known_root:
        return False                             # guide/ exists, but guide/that-page does not: a real broken link
    if "." in path.rsplit("/", 1)[-1]:
        return False                             # a file name (x.md, logo.png) that is nowhere: missing
    return None if "/" in path or base else False


def check_md(rel, text, files, slugs_of):
    out = []
    lines, slugs, open_fence = _md_parts(text)
    if open_fence:
        add(out, rel, open_fence, "md-unclosed-fence", "the ``` on line %d is never closed" % open_fence)
    base = posixpath.dirname(rel)
    has_headings = len(slugs) > 0
    for i, ln in enumerate(lines, 1):
        if has_headings and re.match(r"^#{1,6}[A-Za-z][^#\n]{2,}$", ln):
            add(out, rel, i, "md-heading-space", "`%s`" % ln[:40])
        for m in re.finditer(r"(?<!\])\[([^\]\n]+)\][ \t]+\((https?://[^)\s]+|\.{0,2}/?[\w./-]+\.(?:md|png|jpe?g|gif|svg|html|pdf))\)", ln):
            add(out, rel, i, "md-link-gap", "`[%s] (%s)`" % (m.group(1)[:20], m.group(2)[:30]))
        for m in re.finditer(r"!?\[(?:[^\[\]\n]|\[[^\]\n]*\])*\]\(([^)\n]*)\)", ln):
            raw = m.group(1).strip()
            if raw.startswith("<") and raw.endswith(">"):
                target = raw[1:-1]
            else:
                tm = re.match(r"^(\S+)(\s+([\"'(]).*)?$", raw)
                if not raw:
                    continue
                if not tm:
                    add(out, rel, i, "md-link-space", "`(%s)`" % raw[:40])
                    continue
                target = tm.group(1)
            if not target or re.match(r"^([a-z][a-z0-9+.-]*:|//)", target, re.I) or TEMPLATE_MARK.search(target):
                continue
            path, _, frag = target.partition("#")
            path = urllib.parse.unquote(path.split("?")[0])
            if not path:
                if frag and frag.lower() not in slugs and has_headings and not frag.lower().startswith(("fn-", "user-content-", "l")) or \
                        frag and frag.lower().startswith("l") and not re.fullmatch(r"l\d+(-l\d+)?", frag.lower()) and frag.lower() not in slugs and has_headings:
                    add(out, rel, i, "md-broken-anchor", "#%s" % frag[:40])
                continue
            full = posixpath.normpath(path.lstrip("/") if path.startswith("/") else posixpath.join(base, path))
            if full.startswith(".."):
                continue                             # outside the project (e.g. ../../issues on GitHub)
            if full not in files and not any(f.startswith(full.rstrip("/") + "/") for f in files):
                site = _md_site_root_link(path, base, files)
                if site is True:
                    continue                         # a docs-site link written from the content root: guide/di/x -> content/guide/di/x.md
                if site is None:
                    continue                         # a page the site makes at build time (api/core/X, cli/build): nothing to check
                add(out, rel, i, "md-broken-link", "`%s` does not exist" % path[:50])
            elif frag and full.lower().endswith(".md") and full in slugs_of and slugs_of[full] and frag.lower() not in slugs_of[full]:
                add(out, rel, i, "md-broken-anchor", "%s#%s" % (path[:30], frag[:30]))
    return out


# =================================================================================================== across files
JS_LOOKUP = re.compile(r"""\b(?:getElementById\s*\(\s*(['"])([\w:-]+)\1|querySelector(?:All)?\s*\(\s*(['"])#([\w-]+)\3\s*\))""")
INLINE_HANDLER = re.compile(r"""\son[a-z]+\s*=\s*(["'])\s*([A-Za-z_$][\w$]*)\s*\(""", re.I)
GLOBAL_FUNCS = {"alert", "confirm", "prompt", "print", "close", "open", "setTimeout", "setInterval", "clearTimeout", "fetch",
                "eval", "parseInt", "parseFloat", "Number", "String", "Boolean", "encodeURIComponent", "decodeURIComponent",
                "scrollTo", "scroll", "blur", "focus", "stop", "postMessage", "requestAnimationFrame", "void", "if", "return"}


def check_project(texts, pages):
    """Rules that need the whole project: element ids looked up by scripts, functions called from onclick."""
    out = []
    web = {r: t for r, t in texts.items() if r.rsplit(".", 1)[-1].lower() in ("html", "htm", "js", "mjs", "cjs", "jsx", "ts", "tsx", "vue", "svelte")}
    has_markup = any(r.rsplit(".", 1)[-1].lower() in ("html", "htm", "jsx", "tsx", "vue", "svelte") for r in web)
    if has_markup:
        dynamic_ids = any(re.search(r"""\bid\s*=\s*\{(?!\s*["'])|\bid\s*=\s*["'][^"']*(\$\{|\{\{)|\.id\s*=\s*[^"'\s]|setAttribute\(\s*["']id["']\s*,\s*[^"'\s]""", t)
                          for t in web.values())
        if not dynamic_ids:
            all_web = "\n".join(web.values())
            for r, t in web.items():
                if r.rsplit(".", 1)[-1].lower() in ("html", "htm") and r not in pages:
                    continue
                for m in JS_LOOKUP.finditer(t):
                    name = m.group(2) or m.group(4)
                    pat = re.compile(r"""\bid\s*[=:]\s*\{?\s*["'`]%s["'`]|\.id\s*=\s*["'`]%s["'`]|setAttribute\(\s*["']id["']\s*,\s*["'`]%s["'`]|\bid=%s\b"""
                                     % ((re.escape(name),) * 4))
                    if not pat.search(all_web):
                        add(out, r, _line(t, m.start()), "html-missing-element", "#%s is not on any page" % name[:40])
    js_defs = "\n".join(t for r, t in web.items() if not r.lower().endswith((".html", ".htm"))) + "\n" + \
              "\n".join(code for p in pages.values() for _, code, _ in p.scripts)
    external = any(re.search(r"""<script[^>]+src\s*=\s*["'](https?:)?//""", t, re.I) for r, t in texts.items() if r.lower().endswith((".html", ".htm")))
    if not external:
        for r, t in texts.items():
            if not r.lower().endswith((".html", ".htm")) or TEMPLATE_MARK.search(t):
                continue
            for m in INLINE_HANDLER.finditer(t):
                fn = m.group(2)
                if fn in GLOBAL_FUNCS or t[m.end(2):m.end(2) + 1] == ".":
                    continue
                if not re.search(r"""\bfunction\s+%s\b|\b(?:const|let|var)\s+%s\b|\b%s\s*[:=]\s*(?:async\s*)?(?:function\b|\(|[\w$]+\s*=>)|window\.%s\s*=|\bclass\s+%s\b|^\s*(?:async\s+)?%s\s*\([^)]*\)\s*\{"""
                                 % ((re.escape(fn),) * 6), js_defs, re.M):
                    add(out, r, _line(t, m.start()), "html-missing-function", "%s() is not defined in any script" % fn)
    return out


# =================================================================================================== page + script together
VALUE_TAGS = {"input", "select", "textarea", "button", "output", "option", "li", "meter", "progress", "data", "param"}
DOM_GET = r"""(?:document\.)?(?:getElementById\(\s*["'`]([\w-]+)["'`]\s*\)|querySelector\(\s*["'`]#([\w-]+)["'`]\s*\))"""
SCRIPT_EXTS = ("js", "mjs", "cjs", "jsx", "ts", "tsx")


def _script_view(rel, text):
    """Only the JavaScript of a file (for a page: its <script> blocks), with line numbers unchanged."""
    if rel.rsplit(".", 1)[-1].lower() not in ("html", "htm"):
        return text
    keep = [" " if ch != "\n" else "\n" for ch in text]
    for m in re.finditer(r"<script\b([^>]*)>(.*?)</script\s*>", text, re.S | re.I):
        if re.search(r"""type\s*=\s*["']?(?!(text/javascript|module|application/javascript)\b)[\w/+-]""", m.group(1), re.I):
            continue
        keep[m.start(2):m.end(2)] = list(m.group(2))
    for m in re.finditer(r"""\son[a-z]+\s*=\s*"([^"]*)\"""", text):
        keep[m.start(1):m.end(1)] = list(m.group(1))
    return "".join(keep)


def deep_checks(texts, pages, files):
    out = []
    # which element each id belongs to (only ids that mean the same thing on every page)
    id_tag = {}
    for rel, page in pages.items():
        for tag, attrs, line, _ in page.tags:
            d = dict(attrs)
            if d.get("id") and not TEMPLATE_MARK.search(d["id"]):
                id_tag.setdefault(d["id"], set()).add((tag, (d.get("type") or "text").lower() if tag == "input" else ""))
    id_tag = {k: next(iter(v)) for k, v in id_tag.items() if len(v) == 1}
    all_code = {rel: _script_view(rel, t) for rel, t in texts.items()
                if rel.rsplit(".", 1)[-1].lower() in SCRIPT_EXTS + ("html", "htm") and not TEST_PATH.search(rel)}
    submit_call = re.compile(r"\.(submit|reset)\(\s*\)")

    def page_calls_submit(rel, text):
        """Does a script ON THIS PAGE call form.submit() / form.reset()?  Only the page's own scripts and the script
        files it loads count - a .submit() in some other file of the project (a vendored library, another page)
        cannot reach this page's form."""
        if submit_call.search(_script_view(rel, text)):
            return True
        base = posixpath.dirname(rel)
        for sm in re.finditer(r"""<script\b[^>]*?\bsrc\s*=\s*["']?([^"'\s>?#]+)""", text, re.I):
            src = sm.group(1)
            if re.match(r"(?i)^(?:[a-z][\w+.-]*:|//)", src) or TEMPLATE_MARK.search(src):
                continue
            if src.startswith("/"):
                tail = src.lstrip("/")
                hits = [k for k in all_code if k == tail or k.endswith("/" + tail)]
            else:
                k = posixpath.normpath(posixpath.join(base, src))
                hits = [k] if k in all_code else []
            if any(submit_call.search(all_code[h]) for h in hits):
                return True
        return False
    for rel, c in all_code.items():
        if not c.strip():
            continue
        names = {}
        for m in re.finditer(r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*" + DOM_GET, c):
            names[m.group(1)] = m.group(2) or m.group(3)
        reassigned = {n for n in names if len(re.findall(r"\b%s\s*=[^=]" % re.escape(n), c)) > 1}
        for m in re.finditer(r"(?:" + DOM_GET + r"|\b([A-Za-z_$][\w$]*))\.value\b(?!As|Of)", c):
            idn = m.group(1) or m.group(2) or (names.get(m.group(3)) if m.group(3) not in reassigned else None)
            if not idn or idn not in id_tag:
                continue
            tag, typ = id_tag[idn]
            line = _line(c, m.start())
            if tag in KNOWN_TAGS and tag not in VALUE_TAGS and "-" not in tag:
                add(out, rel, line, "js-value-on-text", "#%s is a <%s>" % (idn, tag))
                continue
            before = c[max(0, m.start() - 40):m.start()]
            after = c[m.end():m.end() + 12]
            if tag == "input" and typ in ("checkbox", "radio") and \
                    (re.search(r"(\bif|\bwhile)\s*\(\s*!?\s*$|&&\s*$|\|\|\s*$", before) and re.match(r"\s*(\)|&&|\|\||\?)", after)):
                add(out, rel, line, "js-checkbox-value", "#%s is a checkbox - use .checked" % idn)
                continue
            if tag in ("input", "select", "textarea") and typ not in ("checkbox", "radio"):
                stmt_start = max(c.rfind(ch, 0, m.start()) for ch in ";{\n")
                left = c[stmt_start + 1:m.start()]
                right = c[m.end():m.end() + 30].split("\n")[0]
                if re.search(r"""["'`]""", left + right.split(";")[0]) or re.search(r"(Number|parseInt|parseFloat|\+)\s*\(?\s*$", left.rstrip()[:-1] if left.rstrip().endswith("+") else left):
                    continue
                num_left = re.search(r"([*/%-]\s*[\w.)\]]+|\b\d+(\.\d+)?)\s*\+\s*$", left)
                num_right = re.match(r"\s*\+\s*\d", right)
                if num_left or num_right:
                    add(out, rel, line, "js-value-plus", "`...%s` - .value is text" % c[m.start():m.end() + 6].split("\n")[0].strip()[:40])
        objs = {m.group(1) for m in re.finditer(r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:\{|\[|new\s+(Map|Set|Date)\b)", c)}
        for m in re.finditer(r"\b(?:localStorage|sessionStorage)\.setItem\(\s*[^,()]+,\s*([A-Za-z_$][\w$]*|\{|\[)", c):
            v = m.group(1)
            if v in ("{", "[") or (v in objs and not re.search(r"\b%s\s*=\s*JSON\.stringify" % re.escape(v), c)):
                add(out, rel, _line(c, m.start()), "js-storage-object", "`%s` is an object/list" % v)
        for m in re.finditer(r"\.then\(\s*\(?\s*([A-Za-z_$][\w$]*)\s*\)?\s*=>\s*\1\.(json|text|blob|arrayBuffer|formData)\s*\)|"
                             r"=\s*await\s+([A-Za-z_$][\w$]*)\.(json|text|blob|arrayBuffer|formData)\s*;", c):
            add(out, rel, _line(c, m.start()), "js-json-not-called", "`.%s` without ()" % (m.group(2) or m.group(4)))
    # functions behind onclick that live only in modules
    scripts_text = "\n".join(all_code.values())
    for rel, page in pages.items():
        text = texts.get(rel, "")
        if TEMPLATE_MARK.search(text):
            continue
        classic, module = [], []
        for attrs, code_, _ in page.scripts:
            (module if (attrs.get("type") or "").lower() == "module" else classic).append(code_)
        for tag, attrs, line, _ in page.tags:
            d = dict(attrs)
            if tag == "script" and d.get("src") and not re.match(r"(?i)(https?:)?//", d["src"]):
                src = d["src"].split("?")[0]
                path = posixpath.normpath(src.lstrip("/") if src.startswith("/") else posixpath.join(posixpath.dirname(rel), src))
                (module if (d.get("type") or "").lower() == "module" else classic).append(texts.get(path, ""))
        mod, cls = "\n".join(module), "\n".join(classic)
        if not mod.strip():
            continue
        # read the handlers from the text itself, so that tags hidden by a BROKEN comment (-- >) count too
        visible = re.sub(r"<!--(?:(?!--\s+>).)*?-->", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)
        for hm in re.finditer(r"""\s(on[a-z]+)\s*=\s*"([^"]*)\"""", visible):
            a, v, line = hm.group(1), hm.group(2), _line(text, hm.start())
            if True:
                fm = re.match(r"\s*(?:return\s+)?([A-Za-z_$][\w$]*)\s*\(", v)
                if not fm or fm.group(1) in GLOBAL_FUNCS:
                    continue
                fn = re.escape(fm.group(1))
                define = r"\bfunction\s+%s\b|\b(?:const|let|var|class)\s+%s\b" % (fn, fn)
                if re.search(define, mod) and not re.search(define, cls) and \
                        not re.search(r"\b(window|globalThis|self)\s*\.\s*%s\s*=|Object\.assign\(\s*(window|globalThis)" % fn, scripts_text):
                    add(out, rel, line, "html-module-handler", "%s=\"%s\" - %s() is defined only inside a type=\"module\" script" % (a, v[:30], fm.group(1)))
    # links to pages and places that do not exist
    lower_files = {f.lower() for f in files}
    generated = any(posixpath.basename(f) in ("_config.yml", ".eleventy.js", "eleventy.config.js", "hugo.toml", "astro.config.mjs",
                                              "next.config.js", "gatsby-config.js", "svelte.config.js", "nuxt.config.ts") for f in files)
    for rel, page in pages.items():
        text = texts.get(rel, "")
        if TEMPLATE_MARK.search(text) or CONTROL_FLOW.search(text):
            continue
        here_ids = {(dict(a).get("id") or "") for _, a, _, _ in page.tags} | {(dict(a).get("name") or "") for t, a, _, _ in page.tags if t == "a"}
        calls_submit = None                          # worked out only for pages that have a field named submit / reset
        for tag, attrs, line, in_form in page.tags:
            d = dict(attrs)
            if in_form and tag in ("input", "button", "select", "textarea") and \
                    ((d.get("name") or "") in ("submit", "reset") or (d.get("id") or "") in ("submit", "reset")):
                if calls_submit is None:
                    calls_submit = page_calls_submit(rel, text)
            if in_form and tag in ("input", "button", "select", "textarea") and calls_submit and \
                    ((d.get("name") or "") in ("submit", "reset") or (d.get("id") or "") in ("submit", "reset")):
                add(out, rel, line, "html-form-shadow", "%s=\"%s\" inside a form, and a script calls form.%s()" % (
                    "name" if d.get("name") in ("submit", "reset") else "id", d.get("name") or d.get("id"), d.get("name") or d.get("id")))
            if tag != "a" or not d.get("href"):
                continue
            href = d["href"].strip()
            if href.startswith("#"):
                frag = urllib.parse.unquote(href[1:])
                if frag and frag != "top" and not frag.startswith(("/", "!")) and frag not in here_ids and \
                        not re.search(r"""["'`]#?%s["'`]""" % re.escape(frag), scripts_text):
                    add(out, rel, line, "html-missing-anchor", "href=\"%s\" - no element on this page has id=\"%s\"" % (href[:30], frag[:30]))
                continue
            if generated or re.match(r"(?i)[a-z][a-z0-9+.-]*:|//|/", href):
                continue
            target = href.split("#")[0].split("?")[0]
            if not re.search(r"(?i)\.html?$", target):
                continue
            path = posixpath.normpath(posixpath.join(posixpath.dirname(rel), urllib.parse.unquote(target)))
            stem = path.rsplit(".", 1)[0]
            if path.lower() in lower_files or any((stem + e) in files for e in (".md", ".markdown", ".njk", ".pug", ".ejs", ".hbs", ".liquid", ".php")):
                continue
            add(out, rel, line, "html-missing-page", "href=\"%s\" - there is no %s" % (href[:40], path))
    return out

# =================================================================================================== run
# =================================================================================================== C
C_ALLOCS = ("malloc", "calloc", "realloc", "strdup", "strndup")
C_CTRL = {"if", "while", "for", "switch", "return", "sizeof", "else", "do", "case", "goto", "defined", "_Alignof", "alignof", "typeof"}
# functions that only read or write INTO a buffer - passing a pointer to them never hands the memory over
C_BORROW = {"memcpy", "memmove", "memset", "memcmp", "memchr", "strcpy", "strncpy", "strcat", "strncat", "strlen", "strnlen", "strcmp",
            "strncmp", "strcasecmp", "strncasecmp", "strchr", "strrchr", "strstr", "strpbrk", "strspn", "strcspn", "strtok", "strtok_r",
            "printf", "fprintf", "sprintf", "snprintf", "vsnprintf", "vsprintf", "puts", "fputs", "fwrite", "fread", "fgets", "sscanf",
            "fscanf", "scanf", "read", "write", "recv", "send", "atoi", "atol", "atoll", "atof", "strtol", "strtoul", "strtoll", "strtoull",
            "strtod", "strtof", "toupper", "tolower", "isalpha", "isdigit", "isspace", "isalnum", "perror", "qsort", "bsearch", "assert"}
# of those, the ones whose result is a plain number (storing it never keeps the pointer)
C_SCALAR = {"strlen", "strnlen", "strcmp", "strncmp", "strcasecmp", "strncasecmp", "memcmp", "strspn", "strcspn", "printf", "fprintf",
            "sprintf", "snprintf", "vsnprintf", "puts", "fputs", "fwrite", "fread", "sscanf", "fscanf", "read", "write", "recv", "send",
            "atoi", "atol", "atoll", "atof", "strtol", "strtoul", "strtoll", "strtoull", "strtod", "strtof"}
# writing through the FIRST argument of these is a dereference
C_WRITES_ARG1 = {"memcpy", "memmove", "memset", "strcpy", "strncpy", "strcat", "strncat", "sprintf", "snprintf", "vsnprintf", "fgets",
                 "fread", "read", "recv"}
C_STOP = {"return", "goto", "break", "continue", "exit", "abort", "_exit", "longjmp", "siglongjmp", "__builtin_unreachable"}
C_DECL = re.compile(r"(?:(?<=[;{}(,])|^)\s*((?:(?:const|static|volatile|register|struct|union|enum|unsigned|signed|long|short)\s+)*"
                    r"([A-Za-z_]\w*)\s*(?:const\s*)?)(\*+)\s*(?:const\s+)?([A-Za-z_]\w*)\s*(?=[=;,)\[])", re.M)
C_OPENERS = ("fopen", "fdopen", "tmpfile")
C_ALLOC_AT = re.compile(r"(?<![\w.>])([A-Za-z_]\w*)\s*=(?!=)\s*(?:\(\s*[\w\s]+\*+\s*\)\s*)?(%s)\s*\(" % "|".join(C_ALLOCS + C_OPENERS))
# the standard calls that take an open FILE * and only use it
C_STDIO = {"fprintf", "vfprintf", "fputs", "fgets", "fread", "fwrite", "fscanf", "fseek", "fseeko", "ftell", "ftello", "rewind", "fflush",
           "fclose", "getc", "putc", "fgetc", "fputc", "ungetc", "setvbuf", "setbuf", "fileno", "feof", "ferror", "clearerr", "getline",
           "getdelim", "fgetpos", "fsetpos", "flockfile", "funlockfile", "fstat"}
C_SELF_REALLOC = re.compile(r"(?<![\w.>])([A-Za-z_][\w.\->\[\]]*?)\s*=(?!=)\s*(?:\(\s*[\w\s]+\*+\s*\)\s*)?realloc\s*\(\s*([^,;]+?)\s*,")
C_FREE = re.compile(r"(?<![\w.>])free\s*\(\s*([A-Za-z_]\w*(?:\s*(?:->|\.)\s*[A-Za-z_]\w*)*)\s*\)\s*;")


def _c_strip(text):
    """Comments, the inside of strings / char literals and preprocessor lines blanked (positions and newlines kept)."""
    out, i, n = list(text), 0, len(text)

    def blank(a, b):
        for k in range(a, min(b, n)):
            if out[k] != "\n":
                out[k] = " "
    line_start = True
    while i < n:
        c = text[i]
        if c == "\n":
            line_start, i = True, i + 1
            continue
        if line_start and c == "#":
            j = i
            while True:
                e = text.find("\n", j)
                e = n if e < 0 else e
                if e > j and text[e - 1] == "\\" and e < n:
                    j = e + 1
                    continue
                break
            blank(i, e)
            i = e
            continue
        if not c.isspace():
            line_start = False
        if text.startswith("//", i):
            e = text.find("\n", i)
            e = n if e < 0 else e
            blank(i, e)
            i = e
        elif text.startswith("/*", i):
            e = text.find("*/", i + 2)
            e = n if e < 0 else e + 2
            blank(i, e)
            i = e
        elif c in "\"'":
            j = i + 1
            while j < n and text[j] != c and text[j] != "\n":
                j += 2 if text[j] == "\\" else 1
            blank(i + 1, j)
            i = j + 1
        else:
            i += 1
    return "".join(out)


def _c_match_open(s, j):
    """s[j] is ')' - index of the matching '(' (or -1)."""
    depth = 0
    for k in range(j, -1, -1):
        if s[k] == ")":
            depth += 1
        elif s[k] == "(":
            depth -= 1
            if depth == 0:
                return k
    return -1


def _c_functions(s):
    """[(name, params, body_start, body_end)] - body_start is the '{', body_end the matching '}'."""
    out, i, n = [], 0, len(s)
    while i < n:
        if s[i] != "{":
            i += 1
            continue
        close = _match_close(s, i)
        k = i - 1
        while k >= 0 and s[k].isspace():
            k -= 1
        if k >= 0 and s[k] == ")":
            o = _c_match_open(s, k)
            m = re.search(r"([A-Za-z_]\w*)\s*$", s[max(0, o - 200):o]) if o > 0 else None
            if m and m.group(1) not in C_CTRL:
                out.append((m.group(1), s[o + 1:k], i, close))
                i = close + 1
                continue
        i += 1                                   # struct / extern "C" / initializer: look inside it
    return out


def _c_stmt_start(s, i, lo):
    k = i - 1
    while k >= lo and s[k] not in ";{}":
        k -= 1
    return k + 1


def _c_enclosing_block(s, i, lo):
    """Index of the innermost '{' (at or after lo) that is still open at i."""
    depth = 0
    for k in range(i - 1, lo - 1, -1):
        if s[k] == "}":
            depth += 1
        elif s[k] == "{":
            if depth == 0:
                return k
            depth -= 1
    return lo


def _c_guard(s, i, lo):
    """The condition of the if/while that directly controls the statement at i ('' if none)."""
    st = _c_stmt_start(s, i, lo)
    pre = s[st:i]
    m = re.search(r"\b(?:if|while)\s*\(", pre)
    if m:
        o = st + m.end() - 1
        return s[o + 1:_match_close(s, o)]
    b = _c_enclosing_block(s, i, lo)
    k = b - 1
    while k > lo and s[k].isspace():
        k -= 1
    if k > lo and s[k] == ")":
        o = _c_match_open(s, k)
        if o > 0 and re.search(r"\b(?:if|while)\s*$", s[max(0, o - 200):o]):
            return s[o + 1:k]
    return ""


def _c_block_head(s, b, lo):
    """Keyword in front of the block that opens at s[b] ('for', 'while', 'do', 'if', 'switch', 'else' or '')."""
    k = b - 1
    while k > lo and s[k].isspace():
        k -= 1
    if k > lo and s[k] == ")":
        o = _c_match_open(s, k)
        m = re.search(r"\b(for|while|if|switch)\s*$", s[max(lo, o - 200):o]) if o > 0 else None
        return m.group(1) if m else ""
    m = re.search(r"\b(do|else)\s*$", s[max(lo, b - 200):b])
    return m.group(1) if m else ""


def _c_failed_path(s, r, v, alloc_at, blk, lo):
    """The statement at r only runs when v is NULL (inside if (!v) / if ((v = f()) == NULL), at any depth)."""
    st = _c_stmt_start(s, r, lo)
    m = re.search(r"\b(?:if|while)\s*\(", s[st:r])
    spans = []
    if m:
        o = st + m.end() - 1
        spans.append((o, _match_close(s, o)))
    b = _c_enclosing_block(s, r, lo)
    while b > blk:
        k = b - 1
        while k > lo and s[k].isspace():
            k -= 1
        if s[k] == ")":
            o = _c_match_open(s, k)
            if o > 0 and re.search(r"\b(?:if|while)\s*$", s[max(lo, o - 200):o]):
                spans.append((o, k))
        b = _c_enclosing_block(s, b, lo)
    for o, c in spans:
        cond = s[o + 1:c]
        if o < alloc_at < c:
            return True                          # if ((fp = fopen(...)) == NULL) { return; }: nothing was opened
        if _c_null_test(cond, v) and "||" not in _c_top_level(cond):
            return True                          # (if (!a || !b) return: when only b failed, a is still open / allocated)
    return False


def _c_null_test(cond, v):
    v = re.escape(v)
    return bool(re.search(r"!\s*%s\b(?!\s*(?:->|\.|\[))|\b%s\s*==\s*(?:NULL|0|nullptr)\b|\b(?:NULL|0)\s*==\s*%s\b" % (v, v, v), cond))


def _c_call_of(s, i, lo):
    """Name of the function whose argument list holds position i (None if not inside a call)."""
    depth = 0
    for k in range(i - 1, lo - 1, -1):
        ch = s[k]
        if ch in ")]":
            depth += 1
        elif ch in "([":
            if depth == 0:
                if ch == "[":
                    return None
                m = re.search(r"([A-Za-z_]\w*)\s*$", s[max(lo, k - 200):k])
                return m.group(1) if m else None
            depth -= 1
        elif ch in ";{}" and depth == 0:
            return None
    return None


def _c_first_arg(s, i, lo):
    """True if position i is the first argument of the call around it."""
    k = i - 1
    while k >= lo and s[k].isspace():
        k -= 1
    return k >= lo and s[k] == "("


def _c_call_args_hold(s, i, j):
    """The name at s[i:j] is a whole argument (not part of a bigger expression like p == NULL)."""
    k = i - 1
    while k >= 0 and s[k].isspace():
        k -= 1
    after = s[j:j + 2].lstrip()
    return k >= 0 and s[k] in "(," and after[:1] in (",", ")")


def _c_deref(s, i, j):
    """The name at s[i:j] is dereferenced right here (p->x, p[i], *p)."""
    after = s[j:j + 3].lstrip()
    if after.startswith(("->", "[")):
        return True
    k = i - 1
    while k >= 0 and s[k].isspace():
        k -= 1
    if k >= 0 and s[k] == "*":
        k2 = k - 1
        while k2 >= 0 and s[k2].isspace():
            k2 -= 1
        return k2 < 0 or s[k2] in "(=,;{}!&|+-?:" or s[max(0, k2 - 5):k2 + 1].endswith("return")
    return False


def _c_names(s, a, b, v):
    return [(m.start(), m.end()) for m in re.finditer(r"(?<![\w.>])%s\b" % re.escape(v), s[a:b])]


def _c_types(params, body):
    """name -> (base type, number of *) for pointer variables declared in the parameters or the body."""
    types, local = {}, {}
    for part in params.split(","):
        m = re.search(r"([A-Za-z_]\w*)\s*(?:const\s*)?(\*+)\s*(?:const\s+)?([A-Za-z_]\w*)\s*(\[\s*\])?\s*$", part.strip())
        if m:
            types[m.group(3)] = (m.group(1), len(m.group(2)) + bool(m.group(4)))
    for m in C_DECL.finditer(body):
        name = m.group(4)
        if m.group(2) in C_CTRL or name in C_CTRL:
            continue
        types[name] = (m.group(2), len(m.group(3)))
        local[name] = "static" in m.group(1)
    return types, local


def _c_macro_words(text):
    """Every name used inside a #define (a macro may free or keep a pointer where the checks cannot see it)."""
    words, cont = set(), False
    for ln in text.split("\n"):
        if cont or re.match(r"\s*#\s*define\b", ln):
            words.update(re.findall(r"[A-Za-z_]\w*", ln))
            cont = ln.rstrip().endswith("\\")
    return words


def _c_bails(s, cond_open, lo):
    """The if (...) at cond_open gives up the program on NULL (abort/exit/assert or a handler with no way back)."""
    c = _match_close(s, cond_open)
    k = c + 1
    while k < len(s) and s[k].isspace():
        k += 1
    stop = _match_close(s, k) if k < len(s) and s[k] == "{" else s.find(";", k)
    body = s[k:stop + 1]
    return not re.search(r"\b(?:return|goto|break|continue)\b", body)


C_ARRAY = re.compile(r"(?:(?<=[;{}(])|^)[ \t]*(?:(?:static|const|volatile|unsigned|signed|struct|union|enum|register)\s+)*"
                     r"([A-Za-z_]\w*)\s+([A-Za-z_]\w*)\s*\[\s*([^\]\[;{}=]+?)\s*\]\s*(?=[;=,])", re.M)
C_PRINTF_CONV = re.compile(r"%[-+ #0']*(\*|\d+)?(?:\.(\*|\d*))?(?:hh|h|ll|l|L|j|z|t)?([diouxXeEfFgGaAcspn%])")
C_SCANF_CONV = re.compile(r"%(\*)?(\d+)?(m)?(?:hh|h|ll|l|L|j|z|t)?(\[\^?\]?[^\]]*\]|[A-Za-z%])")
C_STRLEN_SUM = r"\s*strlen\s*\([^()]*\)(?:\s*\+\s*strlen\s*\([^()]*\))*\s*(?:\*\s*sizeof\s*\(\s*char\s*\)\s*)?"
# where the format text sits in each printf-style call
C_FMT_AT = {"printf": 0, "vprintf": 0, "fprintf": 1, "dprintf": 1, "sprintf": 1, "vfprintf": 1, "vsprintf": 1, "syslog": 1,
            "snprintf": 2, "vsnprintf": 2}


def _c_arrays(code):
    """name -> size text for the one-dimensional arrays declared in code."""
    out = {}
    for m in C_ARRAY.finditer(code):
        if m.group(1) in C_CTRL or m.group(1) in ("return", "goto", "case"):
            continue
        out[m.group(2)] = re.sub(r"\s+", "", m.group(3))
    return out


def _c_args(s, o):
    """s[o] is the '(' of a call - [(start, end)] of each argument."""
    c = _match_close(s, o)
    parts, depth, st = [], 0, o + 1
    for k in range(o + 1, c):
        ch = s[k]
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append((st, k))
            st = k + 1
    parts.append((st, c))
    return parts


def _c_literal(text, a, b):
    """The text inside the string literal(s) at text[a:b], or None if that argument is not just string literals."""
    seg = text[a:b].strip()
    lit = r'(?:L|u8|u|U)?"((?:[^"\\\n]|\\.)*)"'
    if not re.match(lit, seg) or re.sub(lit, "", seg).strip():
        return None
    return "".join(re.findall(lit, seg))


def _c_buffer_checks(s, text, b0, b1, params, types, file_arrays, report):
    arrays = dict(file_arrays)
    arrays.update(_c_arrays(s[b0:b1]))
    body = s[b0:b1]
    # text that comes from outside the program: char * parameters, argv, getenv(), and buffers filled by input calls
    pnames = set(re.findall(r"([A-Za-z_]\w*)\s*(?:\[\s*\])?\s*(?=,|$)", params))
    outside = {n for n in pnames if n in types and types[n][0] in ("char", "wchar_t")}
    outside |= {m.group(1) for m in re.finditer(r"(?<![\w.>])([A-Za-z_]\w*)\s*=\s*(?:\([^()]*\)\s*)?(?:getenv|secure_getenv)\s*\(", body)}
    outside |= {m.group(1) for m in re.finditer(r"(?<![\w.>])(?:fgets|gets)\s*\(\s*([A-Za-z_]\w*)\s*[,)]", body)}
    outside |= {m.group(1) for m in re.finditer(r"(?<![\w.>])(?:read|recv)\s*\(\s*[^,()]+,\s*([A-Za-z_]\w*)\s*,", body)}

    def from_outside(expr):
        e = expr.strip()
        m = re.fullmatch(r"(?:\(\s*(?:const\s+)?char\s*\*\s*\)\s*)?([A-Za-z_]\w*)", e)
        if m:
            n = m.group(1)
            return n if n in outside and (types.get(n, ("", 0))[1] == 1 or n in arrays) else None
        m = re.fullmatch(r"([A-Za-z_]\w*)\s*\[[^\]]+\]", e)
        if m and m.group(1) in pnames and types.get(m.group(1), ("", 0)) == ("char", 2):
            return m.group(1)
        m = re.fullmatch(r"(?:secure_)?getenv\s*\(.*\)", e, re.S)
        return "getenv" if m else None

    def checked(name, pos):
        return bool(re.search(r"\b(?:strlen|strnlen)\s*\(\s*%s\s*[,)]" % re.escape(name), s[b0:pos]))

    # 7 - gets(): no way to say how big the buffer is
    for m in re.finditer(r"(?<![\w.>])gets\s*\(", body):
        report(b0 + m.start(), "c-gets", "gets() reads a whole line, however long, into a buffer of fixed size")

    for m in re.finditer(r"(?<![\w.>])([A-Za-z_]\w*)\s*\(", body):
        fn, o = m.group(1), b0 + m.end() - 1
        if fn not in ("strcpy", "strcat", "sprintf", "scanf", "fscanf", "sscanf") and fn not in C_FMT_AT:
            continue
        args = _c_args(s, o)
        # 8 - copying outside text into a fixed array with no length check
        if fn in ("strcpy", "strcat", "sprintf") and len(args) >= 2:
            dst = s[args[0][0]:args[0][1]].strip()
            if dst in arrays:
                srcs = []
                if fn != "sprintf":
                    srcs = [args[1]]
                else:
                    fmt = _c_literal(text, *args[1])
                    k = 2
                    for cv in C_PRINTF_CONV.finditer(fmt or ""):
                        if cv.group(3) == "%":
                            continue
                        k += (cv.group(1) == "*") + (cv.group(2) == "*")
                        if cv.group(3) == "s" and cv.group(2) is None and k < len(args):
                            srcs.append(args[k])
                        k += 1
                for a, e in srcs:
                    name = from_outside(s[a:e])
                    if name and (name == "getenv" or not checked(name, o)):
                        if name in pnames and name != "argv" and types.get(name, ("", 0))[1] == 1:
                            report(b0 + m.start(), "c-overflow-param", "`%s` copies `%s` (passed in by the caller, any length) into `%s`, which "
                                   "holds only %s, with no length check" % (fn, s[a:e].strip()[:40], dst, arrays[dst]))
                        else:
                            report(b0 + m.start(), "c-overflow", "`%s` copies `%s` (text from outside the program) into `%s`, which holds only "
                                   "%s, with no length check" % (fn, s[a:e].strip()[:40], dst, arrays[dst]))
                        break
        # 9 - %s / %[ in scanf with no width: the input decides how much is written
        if fn in ("scanf", "fscanf", "sscanf"):
            fi = 0 if fn == "scanf" else 1
            fmt = _c_literal(text, *args[fi]) if fi < len(args) else None
            for cv in C_SCANF_CONV.finditer(fmt or ""):
                if cv.group(4)[0] in "s[" and not cv.group(1) and not cv.group(2) and not cv.group(3):
                    report(b0 + m.start(), "c-scanf-no-width", "`%%%s` in %s() has no width, so a long input writes past the end of the buffer"
                           % (cv.group(4)[:12], fn))
                    break
        # 10 - printf(text): text from outside used as the format
        if fn in C_FMT_AT and fn not in ("vprintf", "vfprintf", "vsprintf", "vsnprintf"):
            fi = C_FMT_AT[fn]
            if len(args) == fi + 1 and _c_literal(text, *args[fi]) is None and from_outside(s[args[fi][0]:args[fi][1]]):
                report(b0 + m.start(), "c-format-string", "`%s` (text from outside) is used as the format of %s(); any %% in it is read as an instruction"
                       % (s[args[fi][0]:args[fi][1]].strip()[:40], fn))

    # 11 - for (i = 0; i <= N; i++) over an array of N: the last turn writes one slot past the end
    for lm in re.finditer(r"\bfor\s*\(", body):
        o = b0 + lm.end() - 1
        c = _match_close(s, o)
        parts = s[o + 1:c].split(";")
        if len(parts) != 3:
            continue
        cm = re.fullmatch(r"\s*([A-Za-z_]\w*)\s*<=\s*(.+?)\s*", parts[1])
        if not cm:
            continue
        v, limit = cm.group(1), re.sub(r"\s+", "", cm.group(2))
        if not re.fullmatch(r"\s*(?:%s\s*\+\+|\+\+\s*%s|%s\s*\+=\s*1)\s*" % ((re.escape(v),) * 3), parts[2]):
            continue
        k = c + 1
        while k < b1 and s[k].isspace():
            k += 1
        stop = _match_close(s, k) if s[k] == "{" else s.find(";", k)
        for am in re.finditer(r"(?<![\w.>])([A-Za-z_]\w*)\s*\[\s*%s\s*\]" % re.escape(v), s[k:stop + 1]):
            if arrays.get(am.group(1)) == limit:
                report(o, "c-off-by-one", "`%s <= %s` also runs with %s = %s, but `%s` has only %s places (0 to %s - 1)"
                       % (v, cm.group(2).strip(), v, cm.group(2).strip(), am.group(1), cm.group(2).strip(), cm.group(2).strip()))
                break

    # 12 - malloc(strlen(s)) then strcpy: no room for the '\0' at the end
    for m in C_ALLOC_AT.finditer(s, b0, b1):
        v, fn = m.group(1), m.group(2)
        if fn != "malloc":
            continue
        o = m.end() - 1
        arg = s[o + 1:_match_close(s, o)]
        short = bool(re.fullmatch(C_STRLEN_SUM, arg))
        if not short and re.fullmatch(r"\s*[A-Za-z_]\w*\s*", arg):
            sets = list(re.finditer(r"(?<![\w.>])%s\s*=(?!=)\s*([^;]*);" % re.escape(arg.strip()), s[b0:m.start()]))
            short = bool(sets) and bool(re.fullmatch(C_STRLEN_SUM, sets[-1].group(1)))
        if short and re.search(r"(?<![\w.>])(?:strcpy|strcat|sprintf)\s*\(\s*%s\s*," % re.escape(v), s[m.end():b1]):
            report(m.start(), "c-strlen-no-room", "`%s` gets exactly strlen() bytes, then a string is copied in: its closing '\\0' lands one byte past the end"
                   % v)

C_SCALAR_DECL = re.compile(r"(?:(?<=[;{}])|^)[ \t]*((?:(?:const|volatile|register|unsigned|signed|short|long)\s+)*"
                           r"(?:int|char|short|long|float|double|size_t|ssize_t|unsigned|signed|bool|_Bool|u?int(?:8|16|32)_t|ptrdiff_t))"
                           r"(?![\w])[ \t]+([^;{}\n]+);", re.M)
C_FMT_FULL = re.compile(r"%[-+ #0']*(\*|\d+)?(?:\.(\*|\d*))?(hh|h|ll|l|L|j|z|t|q)?([diouxXeEfFgGaAcspn%])")
C_NORETURN = re.compile(r"^\s*(?:break|return|goto|continue)\b|\b(?:exit|_exit|abort|longjmp|siglongjmp|err|errx|__builtin_unreachable|"
                        r"__builtin_trap|panic|die|fatal|BUG|unreachable)\s*\(|fall_?through|FALL_?THROUGH", re.I)


def _c_type_class(tp, stars, is_array=False):
    """What printf needs for a variable of this declared type."""
    tp = re.sub(r"\s+", " ", tp.replace("const", "").replace("volatile", "").replace("register", "")).strip()
    if stars or is_array:
        if stars == 1 and tp in ("char", "signed char", "unsigned char") or (is_array and not stars and tp == "char"):
            return "str"
        return "ptr" if stars else None
    if "double" in tp or "float" in tp:
        return None if "long double" in tp else "double"
    if tp in ("size_t", "ssize_t"):
        return "size"
    if "long long" in tp:
        return "llong"
    if "long" in tp:
        return "long"
    if re.fullmatch(r"(?:unsigned |signed )?(?:int|char|short|short int)|unsigned|signed|bool|_Bool|u?int(?:8|16|32)_t", tp):
        return "int"
    return None


def _c_scalars(code):
    """name -> (type text, stars, has value at declaration, declaration end) for simple variables declared in code."""
    out = {}
    for m in C_SCALAR_DECL.finditer(code):
        tp, rest = m.group(1), m.group(2)
        if re.match(r"\s*(?:return|else|case)\b", tp):
            continue
        depth, st, parts = 0, 0, []
        for k, ch in enumerate(rest):
            if ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth -= 1
            elif ch == "," and depth == 0:
                parts.append(rest[st:k])
                st = k + 1
        parts.append(rest[st:])
        for p in parts:
            dm = re.fullmatch(r"\s*(\**)\s*([A-Za-z_]\w*)\s*(\[[^\]]*\])?\s*(=.*)?", p, re.S)
            if dm:
                out[dm.group(2)] = (tp, len(dm.group(1)), bool(dm.group(4)), m.end(), bool(dm.group(3)))
    return out


def _c_logic_checks(s, text, b0, b1, params, report, macro_words=frozenset(), paste_macros=(), noreturn_fns=frozenset()):
    body = s[b0:b1]
    # 12 - if (x = 5): an assignment where a comparison was meant
    for m in re.finditer(r"(?<![\w.>])(if|while)\s*\(", body):
        o = b0 + m.end() - 1
        c = _match_close(s, o)
        inner = s[o + 1:c]
        st = inner.strip()
        lead = len(inner) - len(inner.lstrip())
        if st.startswith("(") and _match_close(s, o + 1 + lead) == o + lead + len(st):
            continue                             # if ((x = f())): the extra brackets say "yes, I mean to assign"
        depth = 0
        for k, ch in enumerate(inner):
            if ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth -= 1
            elif ch == "=" and depth == 0 and (k == 0 or inner[k - 1] not in "=!<>+-*/%&|^") and inner[k + 1:k + 2] != "=":
                lhs, rhs = inner[:k].strip(), inner[k + 1:].strip()
                rhs_text = re.sub(r"\s+", "", text[o + 1 + k + 1:c])
                surely = re.fullmatch(r"-?(?:0[xX][0-9a-fA-F]+|\d+(?:\.\d+)?)[uUlLfF]*|'.{1,2}'|NULL|true|false|[A-Z][A-Z0-9_]+", rhs_text) \
                    or re.search(r"==|!=|<=|>=|(?<![<\-])<(?![<=])|(?<![>\-])>(?![>=])", _c_top_level(rhs))
                if not surely or not re.fullmatch(r"[A-Za-z_][\w.\->\[\]]*", lhs) or "," in _c_top_level(inner):
                    break                        # if (p = malloc(n)) / while (node = next(node)): old style, but on purpose
                report(o + 1 + k, "c-assign-in-condition", "`%s` gives `%s` a new value instead of comparing it (== compares)"
                       % (re.sub(r"\s+", " ", st)[:50], lhs[:30]))
                break
    # 13 - if (x); / for (...); { ... }: a stray semicolon is the whole body
    for m in re.finditer(r"(?<![\w.>])(if|for|while)\s*\(", body):
        kw, o = m.group(1), b0 + m.end() - 1
        c = _match_close(s, o)
        rest = s[c + 1:c + 200]
        sm = re.match(r"[ \t]*;", rest)
        if not sm:
            continue
        after = rest[sm.end():].lstrip()
        if kw == "if":
            if after.startswith("else"):
                continue
        else:
            if not after.startswith("{"):
                continue                         # for (n = 0; s[n]; n++);  - an empty loop on purpose
            if kw == "while":
                k = b0 + m.start() - 1
                while k > b0 and s[k].isspace():
                    k -= 1
                if s[k] == "}" and _c_block_head(s, _c_match_open_brace(s, k), b0) == "do":
                    continue                     # the end of do { ... } while (x);
        report(c + 1 + sm.end() - 1, "c-empty-body", "the `;` right after `%s (...)` is its whole body, so the lines below run %s"
               % (kw, "every time" if kw == "if" else "only once, after the loop"))
    # 14 - a case that runs on into the next one
    for m in re.finditer(r"(?<![\w.>])switch\s*\(", body):
        o = b0 + m.end() - 1
        c = _match_close(s, o)
        k = c + 1
        while k < b1 and s[k].isspace():
            k += 1
        if s[k] != "{":
            continue
        end = _match_close(s, k)
        labels, depth, i = [], 0, k + 1
        while i < end:
            ch = s[i]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            elif depth == 0 and (ch == "c" or ch == "d") and s[i - 1] in " \t\n;{}:":
                lm = re.match(r"(case\b[^:]*|default\s*):(?!:)", s[i:end])
                if lm:
                    labels.append((i, i + lm.end()))
                    i += lm.end()
                    continue
            i += 1
        falls = []
        for (a0, a1), (n0, n1) in zip(labels, labels[1:]):
            seg = s[a1:n0]
            if not seg.strip():
                continue                         # case 'A': case 'a':  - two names for one case
            tail = seg.rstrip()
            if tail.endswith("}"):
                ob = _c_match_open_brace(s, a1 + len(tail) - 1)
                if _c_block_head(s, ob, b0):
                    continue                     # ends with if/for/while/switch: cannot tell every path
                inner_tail = s[ob + 1:a1 + len(tail) - 1].rstrip()
                tail_start = ob + 1
                tail = inner_tail
            else:
                tail_start = a1
            tail = re.sub(r"(?:\s*;)+$", ";", tail)          # break;;  - extra empty statements
            if not tail.endswith(";"):
                continue
            pos = tail_start + len(tail) - 1
            k, depth = pos - 1, 0                 # walk back over whole (), [] and {} groups to the start of the last statement
            while k >= tail_start:
                ch = s[k]
                if ch in ")]}":
                    depth += 1
                elif ch in "([{":
                    depth -= 1
                elif depth == 0 and ch == ";":
                    break
                k -= 1
            stmt = s[k + 1:pos]
            top = _c_top_level(stmt)
            if C_NORETURN.search(top) or re.search(r"(?:^|[\s)])(?:break|return|goto|continue)\b", top) or \
                    re.search(r"\b\w*(?:die|fatal|panic|abort|exit|bug|usage|unreachable|throw|croak|longjmp)\w*\s*\(", stmt, re.I) or \
                    re.search(r"\bassert\s*\(\s*(?:0|false|!)", stmt) or re.match(r"\s*(?:if|else|for|while|do|switch)\b", stmt) or \
                    any(re.search(r"(?<![\w.>])%s\s*\(" % re.escape(f), stmt) for f in noreturn_fns) or \
                    re.search(r"\bnot_?reached\b|\b[A-Z_]*(?:RET|RETURN|FAIL|GOTO|BREAK|BAIL|ABORT|EXIT)[A-Z_]*\s*\(|\bbail\w*\s*\(", stmt) or \
                    re.search(r"fall|thr(?:ough|u)|no\s*break|nobreak|not\s*reached|notreached|unreachable", text[pos:n0], re.I):
                continue
            label = re.sub(r"\s+", " ", text[n0:n1])
            falls.append((n0, n1, label, stmt))
        if len(falls) >= 3:
            continue                             # case 32: ... case 31: ...: a cascade on purpose (Duff's device style)
        for n0, n1, label, stmt in falls:
            lm = re.match(r"\s*([A-Za-z_][\w.\->\[\]]*)\s*=(?!=)", stmt)
            nm = re.match(r"\s*([A-Za-z_][\w.\->\[\]]*)\s*=(?!=)", s[n1:n1 + 200])
            if lm and nm and re.sub(r"\s+", "", lm.group(1)) == re.sub(r"\s+", "", nm.group(1)):
                report(n0, "c-fallthrough", "the case above has no `break`: it runs on into `%s`, which at once overwrites `%s` - "
                       "so the case above never has any effect" % (label[:30], lm.group(1).strip()))
            else:
                report(n0, "c-fallthrough-maybe", "the case above has no `break` and no `/* fall through */` note, so it runs on into `%s` as well"
                       % label[:30])
    # 15 - a variable read before it was ever given a value
    scal = _c_scalars(body)
    nested_fn = bool(re.search(r"\bauto\s+(?:inline\s+)?[A-Za-z_]", body))   # GNU nested functions: a body inside a body
    paste_macro_used = any(re.search(r"(?<![\w.>])%s\s*\(" % re.escape(pm), body) for pm in paste_macros)
    for name, (tp, stars, has_value, dend, is_arr) in scal.items():
        if has_value or is_arr or _c_decl_count(body, name) > 1 or name in macro_words or paste_macro_used or nested_fn:
            continue
        decl_end = b0 + dend
        blk = _c_enclosing_block(s, decl_end, b0)
        blk_end = _match_close(s, blk) if blk > b0 else b1
        for om in re.finditer(r"(?<![\w.>])%s\b" % re.escape(name), s[decl_end:blk_end]):
            i = decl_end + om.start()
            j = decl_end + om.end()
            if text[i:j] != name:
                break
            if re.search(r"\b(?:struct|union|enum|goto)\s+$", s[max(b0, i - 10):i]) or re.match(r"\s*:(?!:)", s[j:]):
                continue                         # struct cpu / goto name / name: - a tag or label, not this variable
            st0 = _c_stmt_start(s, i, b0)
            if re.search(r"\b(?:__asm__|__asm|asm)\b", s[st0:i]):
                break                            # inline assembly fills it in
            after = s[j:j + 40].lstrip()
            if after.startswith("=") and not after.startswith("=="):
                break                            # given a value first
            if s[max(b0, i - 3):i].rstrip().endswith("&"):
                break                            # &x handed to a function that fills it in
            pre = s[max(b0, i - 40):i]
            if re.search(r"\bsizeof\s*\(?[\s*&(]*$", pre):
                continue
            call = _c_call_of(s, i, b0)
            if call and call not in C_CTRL and call not in C_BORROW and call not in C_FMT_AT:
                break                            # a macro or function may set it: cannot tell
            if re.match(r"\s*\[", s[j:]) or re.match(r"\s*(?:->|\.)", s[j:]):
                break
            fh = list(re.finditer(r"\bfor\s*\(", s[max(b0, i - 300):i]))
            if fh:
                fo = max(b0, i - 300) + fh[-1].end() - 1
                if _match_close(s, fo) > i and s[fo:i].count(";") >= 2:
                    break                        # the step of a for loop runs after its body: textual order is not run order
            lb, outer_loop = _c_enclosing_block(s, i, b0), None
            while lb > b0 and lb >= blk:
                if _c_block_head(s, lb, b0) in ("for", "while", "do"):
                    outer_loop = lb               # keep going: the outermost loop inside the declaring block
                lb = _c_enclosing_block(s, lb, b0)
            if outer_loop is not None:
                ctrl = None                       # if (x > best) { best = x; }: the write only happens after this read
                im = list(re.finditer(r"\b(?:if|while)\s*\(", s[max(b0, i - 300):i]))
                if im:
                    io = max(b0, i - 300) + im[-1].end() - 1
                    ic = _match_close(s, io)
                    if ic > i:
                        k = ic + 1
                        while k < b1 and s[k].isspace():
                            k += 1
                        ctrl = (k, _match_close(s, k) if s[k] == "{" else s.find(";", k))
                loop_end = _match_close(s, outer_loop)
                free_writes = [w.start() + j for w in re.finditer(r"(?<![\w.>])%s\s*=(?!=)" % re.escape(name), s[j:loop_end])
                               if not (ctrl and ctrl[0] <= w.start() + j <= ctrl[1])]
                if free_writes:
                    break                        # set on an earlier turn of the loop, read on a later one
            report(i, "c-uninitialized", "`%s` is read here before it was ever given a value, so it holds whatever was in memory" % name)
            break
    # 16 - printf("%d", some_long): the format code does not match the variable's type
    pscal = _c_scalars(";" + ";".join(params.split(",")) + ";")
    known = dict(pscal)
    known.update(scal)
    arrays_here = {m.group(2): m.group(1) for m in C_ARRAY.finditer(body)}
    for m in re.finditer(r"(?<![\w.>])(printf|fprintf|sprintf|snprintf|dprintf)\s*\(", body):
        fn, o = m.group(1), b0 + m.end() - 1
        args = _c_args(s, o)
        fi = C_FMT_AT[fn]
        if fi >= len(args):
            continue
        fmt = _c_literal(text, *args[fi])
        if fmt is None:
            continue
        k = fi + 1
        for cv in C_FMT_FULL.finditer(fmt):
            conv, ln = cv.group(4), cv.group(3) or ""
            if conv == "%":
                continue
            k += (cv.group(1) == "*") + (cv.group(2) == "*")
            if k >= len(args):
                break
            arg = s[args[k][0]:args[k][1]].strip()
            k += 1
            if not re.fullmatch(r"[A-Za-z_]\w*", arg):
                continue
            if _c_decl_count(body, arg) > 1 or (arg in pscal and _c_decl_count(body, arg) > 0) or \
                    re.search(r"(?:,|\b[A-Za-z_]\w*)\s*\*+\s*%s\s*[,;=\[]" % re.escape(arg), body):
                continue                         # the same name declared twice: cannot tell which one this is
            if arg in known:
                have = _c_type_class(known[arg][0], known[arg][1], known[arg][4])
            elif arg in arrays_here:
                have = _c_type_class(arrays_here[arg], 0, True)
            else:
                continue
            if conv in "diouxXc":
                need = {"": "int", "hh": "int", "h": "int", "l": "long", "ll": "llong", "z": "size"}.get(ln)
                if conv == "c" and ln:
                    need = None
            elif conv in "eEfFgGaA":
                need = "double" if ln in ("", "l") else None
            elif conv == "s":
                need = "str" if not ln else None
            elif conv == "p":
                need = "ptr"
            else:
                need = None
            if need is None or have is None:
                continue
            if need == have or (need == "ptr" and have == "str"):
                continue
            names = {"int": "an int", "long": "a long", "llong": "a long long", "size": "a size_t", "double": "a double", "str": "text",
                     "ptr": "a pointer"}
            report(b0 + m.start(), "c-format-mismatch", "`%s` expects %s, but `%s` is %s"
                   % (cv.group(0), names[need], arg, names[have]))
            break


def _c_top_level(expr):
    """expr with everything inside brackets removed (so only its top level is left)."""
    out, depth = [], 0
    for ch in expr:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def _c_decl_count(body, name):
    """How many times name is declared (any type) in this function."""
    return len(re.findall(r"(?:(?<=[;{}(,])|^)[ \t]*(?!(?:return|else|case|goto|sizeof|do)\b)(?:[A-Za-z_]\w*[ \t]+)+\**[ \t]*%s[ \t]*(?=[=;,\[)])"
                          % re.escape(name), body, re.M))


def _c_match_open_brace(s, j):
    """s[j] is '}' - index of the matching '{'."""
    depth = 0
    for k in range(j, -1, -1):
        if s[k] == "}":
            depth += 1
        elif s[k] == "{":
            depth -= 1
            if depth == 0:
                return k
    return 0


def _c_macro_checks(text, report):
    """#define SQ(x) x * x: a parameter that is not in brackets next to * / % or -."""
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        ln, start = lines[i], i
        while ln.rstrip().endswith("\\") and i + 1 < len(lines):
            i += 1
            ln = ln.rstrip()[:-1] + " " + lines[i]
        i += 1
        m = re.match(r"\s*#\s*define\s+([A-Za-z_]\w*)\(([^)]*)\)(.*)", ln)
        if not m:
            continue
        name, params = m.group(1), [p.strip() for p in m.group(2).split(",")]
        body = re.sub(r"/\*.*?\*/|//.*$", " ", m.group(3)).strip()
        body = re.sub(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'', '""', body)
        if ";" in body or "{" in body:
            continue                             # a statement / declaration macro, not a calculation
        for p in params:
            if not re.fullmatch(r"[A-Za-z_]\w*", p):
                continue
            pe = re.escape(p)
            if re.search(r"(?<![\w#])%s\s*(?:->|\.(?!\.)|\[|(?:[-+*/%%&|^]|<<|>>)?=(?!=)|\+\+|--)|(?:\+\+|--|&|\bstruct\s+|\bunion\s+|\benum\s+)\s*%s\b"
                         % (pe, pe), body) or re.search(r"(?:^|[(,=!?:]|\breturn)\s*\*\s*%s\b" % pe, body):
                continue                         # used as a pointer, a variable to change, or a type: callers pass a plain name
            bad = None
            for om in re.finditer(r"(?<![\w#])%s\b(?!\s*##)" % re.escape(p), body):
                a, e = om.start(), om.end()
                if body[max(0, a - 2):a] == "##":
                    continue
                before = body[:a].rstrip()
                after = body[e:].lstrip()
                prev, nxt = before[-1:], after[:1]
                if prev == "(" and nxt == ")":
                    continue
                if nxt == "*":
                    rest2 = after[1:]
                    if not rest2.strip() or rest2.lstrip()[:1] in (")", ",", "*") or \
                            (body[e:e + 1] == " " and rest2[:1] not in (" ", "\t") and rest2[:1].isalpha()):
                        continue                 # T *  /  (T *)  /  T *name: a type, not a multiplication
                if prev == "*" and body[a - 1:a] == "*" and re.search(r"[A-Za-z_]\w*\s+\*$", before):
                    continue                     # T *name: declaring a pointer, not multiplying
                ops = ("*", "/", "%")
                unary_minus = prev == "-" and before[-2:-1] not in ("-",)
                if nxt in ops or prev in ops or unary_minus:
                    bad = "%s%s%s" % (before[-3:].lstrip() if prev else "", p, after[:3].rstrip() if nxt else "")
                    break
            if bad:
                call = ", ".join("1 + 2" if q == p else q for q in params)
                pasted = re.sub(r"\s+", " ", re.sub(r"(?<![\w#])%s\b" % re.escape(p), "1 + 2", body))
                report(sum(len(l) + 1 for l in lines[:start]), "c-macro-parens",
                       "`%s` has no brackets around it, so %s(%s) becomes `%s` - the operator next to it grabs only the 2"
                       % (p, name, call, pasted[:70]))
                break

C_PURE_CALL = re.compile(r"^(?:strlen|strnlen|strcmp|strncmp|strcasecmp|memcmp|strchr|strrchr|strstr|abs|labs|llabs|fabs|isalpha|isdigit|"
                         r"isalnum|isspace|isupper|islower|isprint|isxdigit|offsetof|sizeof|_Alignof|alignof|is_\w+|has_\w+|\w*_is_\w+|"
                         r"\w*valid\w*|\w*_count|\w*_len|\w*_size|\w*empty\w*|[A-Z][A-Z0-9_]*)$")
C_DOING_CALL = re.compile(r"(?i)^(?:f(?:read|write|open|close|seek|flush|gets|puts|printf|scanf)|read|write|open|close|printf|scanf|puts|"
                          r"gets|malloc|calloc|realloc|free|strdup|remove|rename|unlink|mkdir|rmdir|chdir|system|exec[lv]p?e?|fork|send|"
                          r"recv|connect|bind|listen|accept|pthread_(?:mutex|rwlock|spin)_\w*lock|pthread_(?:create|join|once)|sem_(?:wait|post)|"
                          r"(?:init|save|write|send|push|pop|insert|remove|delete|create|destroy|alloc|lock|unlock|register|flush|append)_\w+|"
                          r"\w+_(?:init|save|write|send|push|pop|insert|remove|delete|create|destroy|alloc|lock|unlock|register|flush|append))$")


def _c_pp_regions(text):
    """[(start offset, end offset, condition)] of every #if / #ifdef / #ifndef block (an #else turns it into 'not cond')."""
    out, stack, pos = [], [], 0
    for ln in text.split("\n"):
        m = re.match(r"\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b(.*)", ln)
        if m:
            kw, cond = m.group(1), m.group(2).strip()
            if kw in ("if", "ifdef", "ifndef"):
                stack.append([pos, ("!" if kw == "ifndef" else "") + cond])
            elif kw in ("elif", "else") and stack:
                start, c = stack.pop()
                out.append((start, pos, c))
                stack.append([pos, ("!(%s)" % c) if kw == "else" else cond])
            elif kw == "endif" and stack:
                start, c = stack.pop()
                out.append((start, pos, c))
        pos += len(ln) + 1
    for start, c in stack:
        out.append((start, len(text), c))
    return out


DEBUG_WORD = re.compile(r"(?i)\b\w*(?:debug|verbose|trace|dbg|devel|testing|dump|log)\w*\b")


def _c_leftover_checks(rel, text, s, funcs, out, assert_always_on=False):
    regions = _c_pp_regions(text)

    def debug_only(pos):
        return any(a <= pos < b and DEBUG_WORD.search(c) and not c.startswith("!") for a, b, c in regions)
    # 19 - printf("here") / puts("test") left from bug hunting
    hits = []
    for m in re.finditer(r"(?<![\w.>])(printf|puts|fprintf|fputs)\s*\(", s):
        o = m.end() - 1
        args = _c_args(s, o)
        fi = {"printf": 0, "puts": 0, "fprintf": 1, "fputs": 0}[m.group(1)]
        if fi >= len(args):
            continue
        msg = _c_literal(text, *args[fi])
        if msg is None:
            continue
        msg = re.sub(r"\\[nrt]", " ", msg).strip()
        if not (LEFTOVER_MSG.match(msg) or re.match(r"(?i)^(?:debug|dbg)\s*[:>\]-]", msg) or re.match(r"(?i)^(?:here|reached|got here)\b", msg)):
            continue
        if debug_only(m.start()) or DEBUG_GUARD.search(s[max(0, s.rfind("\n", 0, max(0, s.rfind("\n", 0, m.start()) - 1))):m.start()]):
            continue
        if len(args) > fi + 1 and not re.match(r"(?i)\s*(here|debug|dbg|reached)", msg):
            continue                             # printf("%d", x) - a real output line, not a "here" marker
        hits.append(m)
    if hits:
        add(out, rel, _line(text, hits[0].start()), "c-debug-print",
            "%d debugging print%s like `%s` (first here)" % (len(hits), "" if len(hits) == 1 else "s",
                                                           re.sub(r"\s+", " ", text[hits[0].start():_match_close(s, hits[0].end() - 1) + 1])[:40]))
    # 19 - system("pause") / getch(); only there to keep the window open
    for m in re.finditer(r"(?<![\w.>])system\s*\(", s):
        args = _c_args(s, m.end() - 1)
        lit = _c_literal(text, *args[0]) if args else None
        if lit is not None and lit.strip().lower() == "pause" and not debug_only(m.start()):
            add(out, rel, _line(text, m.start()), "c-pause-left",
                "`system(\"%s\")` - waits for a key on Windows only; elsewhere it prints an error, and it runs a whole shell to do it" % lit)
    for m in re.finditer(r"(?<=[;{}])\s*(_?getch|getche)\s*\(\s*\)\s*;", s):
        if not debug_only(m.start()):
            add(out, rel, _line(text, m.start(1)), "c-pause-left",
                "`%s();` with its key thrown away - only there to keep the console window open" % m.group(1))
    for fname, params, b0, b1 in funcs:
        if fname != "main":
            continue
        m = re.search(r"(?<=[;{}])\s*(getchar)\s*\(\s*\)\s*;\s*return\b[^;]*;\s*$", s[b0 + 1:b1])
        if m and not debug_only(b0 + 1 + m.start(1)):
            add(out, rel, _line(text, b0 + 1 + m.start(1)), "c-pause-left",
                "`getchar();` right before main() ends - only there to keep the console window open")
    # 20 - assert(...) doing real work, or used as the only check of something that can fail at run time
    for fname, params, b0, b1 in (() if assert_always_on or re.search(r"(?m)^\s*#\s*define\s+assert\s*\(", text) else funcs):
        for m in re.finditer(r"(?<![\w.>])assert\s*\(", s[b0:b1]):
            o = b0 + m.end() - 1
            c = _match_close(s, o)
            expr = s[o + 1:c]
            if re.fullmatch(r"\s*(?:0|false|!\s*\"?.*|1)\s*", text[o + 1:c]) or re.match(r'\s*!?\s*"', text[o + 1:c]):
                continue                         # assert(0) / assert(!"unreachable"): a marker, not a check
            top = expr
            side = re.search(r"(?<![=!<>])=(?!=)|\+\+|--|[-+*/%&|^]=", top)
            calls = [cm.group(1) for cm in re.finditer(r"(?<![\w.>])([A-Za-z_]\w*)\s*\(", expr) if cm.group(1) not in C_CTRL]
            doing = [n for n in calls if not C_PURE_CALL.match(n) and C_DOING_CALL.match(n)]
            if side or doing:
                what = ("`%s(...)`" % doing[0]) if doing else "`%s`" % re.sub(r"\s+", " ", text[o + 1:c]).strip()[:40]
                add(out, rel, _line(text, m.start() + b0), "c-assert-side-effect",
                    "%s is inside assert(), so a release build (with NDEBUG) skips the work itself, not just the check" % what)
                continue
            name = re.fullmatch(r"\s*(?:!\s*)?\(?\s*([A-Za-z_]\w*)\s*(?:!=\s*(?:NULL|0|nullptr)\s*)?\)?\s*", expr)
            if not name:
                continue
            v = name.group(1)
            src = list(re.finditer(r"(?<![\w.>])%s\s*=(?!=)\s*(?:\([^()]*\)\s*)?(malloc|calloc|realloc|strdup|strndup|fopen|fdopen|tmpfile|"
                                   r"getenv|opendir|popen)\s*\(" % re.escape(v), s[b0:b0 + m.start()]))
            if src:
                add(out, rel, _line(text, m.start() + b0), "c-assert-check",
                    "`assert(%s)` is the only check that %s() worked; a release build (with NDEBUG) removes it, so a failure "
                    "crashes later instead" % (re.sub(r"\s+", " ", expr).strip()[:30], src[-1].group(1)))


def check_c(rel, text, assert_always_on=False):
    out = []
    s = _c_strip(text)
    macro_words = _c_macro_words(text)
    joined = re.sub(r"\\\n", " ", text)
    paste_macros = [m.group(1) for m in re.finditer(r"(?m)^[ \t]*#[ \t]*define[ \t]+([A-Za-z_]\w*)\(.*##", joined)]
    pp_alt = [m.start() for m in re.finditer(r"(?m)^[ \t]*#[ \t]*(?:else|elif|elifdef|elifndef)\b", text)]
    funcs = _c_functions(s)
    top = list(s)
    for _, _, f0, f1 in funcs:
        top[f0:f1 + 1] = [" "] * (f1 + 1 - f0)
    file_arrays = _c_arrays("".join(top))
    noreturn_fns = set(re.findall(r"(?:_Noreturn|noreturn\)*|NORETURN)\s+(?:[A-Za-z_]\w*[\s*]+)*?([A-Za-z_]\w*)\s*\(", text))
    for fname, _, f0, f1 in funcs:                 # a function of this file whose last line ends the program never returns
        if re.search(r"\b(?:exit|_exit|abort|longjmp)\s*\([^;]*\)\s*;\s*$", s[f0 + 1:f1]):
            noreturn_fns.add(fname)
    for fname, params, b0, b1 in funcs:
        body = s[b0:b1 + 1]
        types, local = _c_types(params, body)
        lines_done = set()

        def report(pos, kind, detail):
            ln = _line(text, pos)
            if (ln, kind) not in lines_done:
                lines_done.add((ln, kind))
                add(out, rel, ln, kind, detail)

        # 6 - p = realloc(p, n): if realloc fails the only pointer to the old block is overwritten with NULL
        for m in C_SELF_REALLOC.finditer(s, b0, b1):
            if re.sub(r"\s+", "", m.group(1)) == re.sub(r"\s+", "", m.group(2)):
                e = s.find(";", m.end())
                nxt = re.match(r"\s*(?:(assert|g_assert|ASSERT)\b|(if)\s*\()", s[e + 1:b1]) if e > 0 else None
                lhs = re.sub(r"\s+", "", m.group(1))
                if nxt and nxt.group(2):
                    o = e + 1 + nxt.end() - 1
                    if not _c_null_test(re.sub(r"\s+", "", s[o + 1:_match_close(s, o)]), lhs):
                        nxt = None
                elif nxt and lhs not in re.sub(r"\s+", "", s[e + 1:s.find(";", e + 1)]):
                    nxt = None
                if nxt and (nxt.group(1) or _c_bails(s, e + 1 + nxt.end() - 1, b0)):
                    continue                     # a failed realloc ends the program here, so nothing is left to leak
                if nxt and nxt.group(2):
                    o = e + 1 + nxt.end() - 1
                    k = _match_close(s, o) + 1
                    while k < b1 and s[k].isspace():
                        k += 1
                    blk = s[k:(_match_close(s, k) if s[k] == "{" else s.find(";", k)) + 1]
                    kept = [f.group(1) for f in re.finditer(r"(?<![\w.>])free\s*\(\s*([A-Za-z_]\w*)\s*\)", blk)]
                    if any(re.search(r"(?<![\w.>])%s\s*=(?!=)\s*%s\s*;" % (re.escape(w), re.escape(m.group(2).strip())), s[b0:m.start()])
                           for w in kept):
                        continue                 # the old pointer was saved first and is freed when realloc fails
                report(m.start(1), "c-realloc-self", "`%s = realloc(%s, ...)` loses the old memory when realloc fails"
                       % (m.group(1).strip(), m.group(2).strip()))

        for m in C_ALLOC_AT.finditer(s, b0, b1):
            v, fn = m.group(1), m.group(2)
            if v in C_CTRL:
                continue
            is_file = fn in C_OPENERS
            release = "fclose" if is_file else "free"
            borrow = (C_BORROW | C_STDIO) if is_file else C_BORROW
            pre = s[_c_stmt_start(s, m.start(1), b0):m.start(1)].strip()
            if pre.endswith("*") and not re.search(r"[A-Za-z_]\w*\s*\*+$", pre):
                continue                         # *out = malloc(...): the result goes to the caller, not to a local
            call_open = m.end() - 1
            call_close = _match_close(s, call_open)
            args = s[call_open + 1:call_close]
            # 5 - malloc(sizeof(p)) / malloc(sizeof(T *)) for a T *p: only room for a pointer, not for what it points to
            if fn in ("malloc", "calloc", "realloc") and v in types and types[v][1] == 1 and types[v][0] != "void":
                sm = re.search(r"\bsizeof\s*(?:\(\s*%s\s*\)|\s%s\b(?!\s*(?:->|\.|\[)))" % (re.escape(v), re.escape(v)), args)
                tm = re.search(r"\bsizeof\s*\(\s*(?:const\s+)?(?:struct\s+|union\s+|enum\s+)?([A-Za-z_]\w*)\s*(\*+)\s*\)", args)
                if sm:
                    report(call_open + 1 + sm.start(), "c-sizeof-pointer",
                           "`sizeof(%s)` is the size of the pointer, not of the %s it points to" % (v, types[v][0]))
                elif tm and len(tm.group(2)) == 1 and tm.group(1) == types[v][0]:
                    report(call_open + 1 + tm.start(), "c-sizeof-pointer",
                           "`%s` is the size of a pointer, but `%s` points to a whole %s" % (tm.group(0), v, types[v][0]))
            self_realloc = fn == "realloc" and re.sub(r"\s+", "", args.split(",")[0]) == v
            end = s.find(";", call_close)
            end = b1 if end < 0 or end > b1 else end
            uses = [(b0 + a, b0 + e) for a, e in _c_names(s, b0, b1 + 1, v) if b0 + a > end]
            # 4 - the first thing done with the new memory dereferences it, with no check that the allocation worked
            wrapped = s[call_close + 1:call_close + 4].lstrip().startswith(")")
            if uses and not wrapped and not self_realloc:
                i, j = uses[0]
                call = _c_call_of(s, i, b0)
                if is_file:
                    if call in C_STDIO and _c_call_args_hold(s, i, j):
                        report(i, "c-fopen-no-null-check", "`%s` comes from %s(), which gives NULL when the file cannot be opened, and "
                               "%s() uses it here without checking" % (v, fn, call))
                elif _c_deref(s, i, j) or (call in C_WRITES_ARG1 and _c_first_arg(s, i, b0)):
                    report(i, "c-no-null-check", "`%s` comes from %s() and is used here before checking it is not NULL" % (v, fn))
            # 1 - a local block that is never freed, returned or handed on
            if v not in local or local[v] or self_realloc or v in macro_words or (is_file and fname == "main"):
                continue                         # (a file left open in main() is closed by the system when the program ends)
            escaped, handed, names, k = False, False, [v], 0
            while k < len(names) and not escaped:
                w = names[k]
                k += 1
                for a, e in _c_names(s, b0, b1 + 1, w):
                    a, e = b0 + a, b0 + e
                    st = _c_stmt_start(s, a, b0)
                    stmt_end = s.find(";", a)
                    stmt = s[st:stmt_end if stmt_end > 0 else b1]
                    if re.search(r"\breturn\b", s[st:a]) and _c_call_of(s, a, st) not in (C_SCALAR | C_STDIO if is_file else C_SCALAR) \
                            or s[max(b0, a - 2):a].rstrip().endswith("&"):
                        escaped = True           # return p hands it to the caller (return strlen(p) does not)
                        break
                    am = re.search(r"(?<![=!<>+\-*/%&|^])=(?!=)", stmt)
                    if am and st + am.end() <= a:
                        lhs = stmt[:am.start()].strip()
                        if not re.fullmatch(r"(?:[\w\s]*\*+\s*)?%s" % re.escape(w), lhs):
                            rhs = stmt[am.end():].strip()
                            al = re.search(r"(?:^|[(,]\s*)(?:[\w\s]*\*+\s*)?([A-Za-z_]\w*)$", lhs)
                            if al and al.group(1) in local and not local[al.group(1)] and not re.search(r"->|\.|\[", lhs) and \
                                    re.fullmatch(r"(?:\([\w\s*]+\)\s*)?%s(?:\s*[+-]\s*[\w\s]+)?" % re.escape(w), rhs):
                                if al.group(1) not in names:   # q = p: a second name for the same memory, follow it too
                                    names.append(al.group(1))
                                continue
                            if _c_call_of(s, a, st) not in borrow:   # x = p, s->buf = p, x = keep(p): someone else holds it now
                                escaped = True
                                break
                    call = _c_call_of(s, a, b0)
                    if call and call != release and call not in borrow and call not in C_CTRL:
                        handed = True
            if escaped:
                continue
            frees = [b0 + f.start() for f in re.finditer(r"(?<![\w.>])%s\s*\(\s*(?:%s)\s*\)" % (release, "|".join(map(re.escape, names))), s[b0:b1])]
            if not frees:
                if not handed:
                    if is_file:
                        report(m.start(), "c-file-leak", "`%s` is opened with %s() but never closed, returned or stored anywhere" % (v, fn))
                    else:
                        report(m.start(), "c-leak", "`%s` gets memory from %s() but it is never freed, returned or stored anywhere" % (v, fn))
                continue
            blk = _c_enclosing_block(s, m.start(), b0)
            blk_end = _match_close(s, blk)
            blk_loop = _c_block_head(s, blk, b0) in ("for", "while", "do")
            for r in re.finditer(r"(?<![\w.])(return|continue)\b", s[end:blk_end]):
                kw, r = r.group(1), end + r.start()
                r_end = s.find(";", r)
                if any(m.start() < f < r_end for f in frees) or _c_failed_path(s, r, v, m.start(), blk, b0):
                    continue
                if kw == "continue":
                    if not blk_loop:
                        continue
                    inner, nested = _c_enclosing_block(s, r, b0), False
                    while inner > blk:               # a continue of a loop inside this one does not leave this block
                        if _c_block_head(s, inner, b0) in ("for", "while", "do"):
                            nested = True
                            break
                        inner = _c_enclosing_block(s, inner, b0)
                    if nested:
                        continue
                if is_file:
                    report(r, "c-file-leak-early-return", "this %s leaves the file `%s` (opened with %s() above) open" % (kw, v, fn))
                else:
                    report(r, "c-leak-early-return", "this %s leaves `%s` (from %s() above) without freeing it" % (kw, v, fn))

        # 2 + 3 - using or freeing memory again after free(p) / free(s->buf)
        for fm in C_FREE.finditer(s, b0, b1):
            v = re.sub(r"\s+", "", fm.group(1))
            parts = re.split(r"->|\.", v)
            base = parts[0]
            seps = re.findall(r"->|\.", v)
            path_re = re.compile(re.escape(parts[0]) + "".join(r"\s*%s\s*%s" % (re.escape(sp), re.escape(p)) for sp, p in zip(seps, parts[1:]))
                                 + r"\b(?!\s*(?:->|\.)\s*\w)" if len(parts) > 1 else re.escape(v) + r"\b")
            st = _c_stmt_start(s, fm.start(), b0)
            if ")" in s[st:fm.start()] or re.search(r"\belse\s*$", s[st:fm.start()]):
                continue                         # the only statement of an if / loop: freed on one path only
            i, depth = fm.end(), 0
            if s[i:i + 20].lstrip().startswith("else"):
                continue
            while i < b1:
                ch = s[i]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    if depth == 0:
                        break
                    depth -= 1
                elif ch.isalpha() or ch == "_":
                    w = re.match(r"[A-Za-z_]\w*", s[i:]).group(0)
                    prev = s[i - 1] if i else ""
                    if prev in ".>" or prev.isalnum() or prev == "_":
                        i += len(w)
                        continue
                    if w not in ("case", "default") and re.match(r"[A-Za-z_]\w*\s*:(?!:)", s[i:]) and \
                            s[max(0, i - 200):i].rstrip()[-1:] in (";", "{", "}"):
                        break                    # a goto label: the code below it is reached by other paths too
                    if w in C_STOP and depth == 0:
                        if w != "break":
                            break
                        blk, head = _c_enclosing_block(s, i, b0), ""
                        while blk > b0:              # break: the path goes on after the loop / switch it leaves
                            head = _c_block_head(s, blk, b0)
                            if head in ("for", "while", "do", "switch"):
                                break
                            blk = _c_enclosing_block(s, blk, b0)
                        if blk <= b0 or head not in ("for", "while", "do", "switch"):
                            break
                        i = _match_close(s, blk) + 1
                        if head == "do":
                            semi = s.find(";", i)
                            i = semi + 1 if semi > 0 else b1
                        continue
                    if w == "sizeof":
                        p = s.find("(", i)
                        if p >= 0 and not s[i + 6:p].strip():
                            i = _match_close(s, p) + 1
                            continue
                    if w == base and any(fm.end() < p < i for p in pp_alt):
                        break                    # an #else / #elif in between: the two lines never both run
                    if w == base:
                        pm = path_re.match(s, i)
                        j = pm.end() if pm else i + len(w)
                        after = s[j:j + 3].lstrip()
                        if after.startswith("=") and not after.startswith("=="):
                            break                # given a new value
                        if s[max(b0, i - 2):i].rstrip().endswith("&"):
                            break                # address handed out: anything can change it
                        call = _c_call_of(s, i, b0)
                        if not pm:
                            if call and call not in C_CTRL and call not in C_BORROW and call != "free":
                                break            # the owner is handed to a function that may set a new value
                            i = j
                            continue
                        if call == "free" and re.match(r"\s*\)", s[j:]):
                            report(i, "c-double-free", "`%s` was already freed above (line %d)" % (v, _line(text, fm.start())))
                            break
                        if _c_deref(s, i, j) or (call in C_BORROW and _c_call_args_hold(s, i, j)):
                            report(i, "c-use-after-free", "`%s` is used here after free(%s) on line %d" % (v, v, _line(text, fm.start())))
                            break
                        if call and call not in C_CTRL:
                            break                # handed to another function: cannot tell what it does with it
                        i = j
                        continue
                    i += len(w)
                    continue
                i += 1

        # 2 - for (n = head; n; n = n->next) free(n);  - the step reads n after it was freed
        for lm in re.finditer(r"\bfor\s*\(", s[b0:b1]):
            o = b0 + lm.end() - 1
            c = _match_close(s, o)
            parts = s[o + 1:c].split(";")
            if len(parts) != 3:
                continue
            sm = re.fullmatch(r"\s*([A-Za-z_]\w*)\s*=\s*\1\s*->\s*\w+\s*", parts[2])
            if not sm:
                continue
            v = sm.group(1)
            k = c + 1
            while k < b1 and s[k].isspace():
                k += 1
            stop = _match_close(s, k) if s[k] == "{" else s.find(";", k)
            if re.search(r"(?<![\w.>])free\s*\(\s*%s\s*\)" % re.escape(v), s[k:stop + 1]):
                report(b0 + lm.start(), "c-use-after-free",
                       "the loop frees `%s`, then its step `%s` reads the memory it just freed" % (v, parts[2].strip()))

        # 7 - 12: text and buffers
        _c_buffer_checks(s, text, b0, b1, params, types, file_arrays, report)
        # 12 - 16 (logic slips): = for ==, stray ;, fall-through, value never set, wrong printf code
        _c_logic_checks(s, text, b0, b1, params, report, macro_words, paste_macros, noreturn_fns)
    # 17 - macro parameters without brackets
    _c_macro_checks(text, lambda pos, kind, detail: add(out, rel, _line(text, pos), kind, detail))
    # 19 - 21: debugging leftovers, assert doing real work, headers without include guards
    _c_leftover_checks(rel, text, s, funcs, out, assert_always_on)
    return out



def _c_guarded(text):
    head = re.sub(r"/\*.*?\*/|//[^\n]*", "", text, flags=re.S)
    if re.search(r"(?m)^\s*#\s*pragma\s+once\b", head):
        return True
    top = head[:max(2000, len(head) * 2 // 5)]
    for m in re.finditer(r"(?m)^\s*#\s*(?:ifndef\s+(\w+)|if\s+!\s*defined\s*\(?\s*(\w+)\s*\)?)\s*$", top):
        if re.search(r"(?m)^\s*#\s*define\s+%s\b" % re.escape(m.group(1) or m.group(2)), head[m.end():m.end() + 300]):
            return True
    return False


def c_include_guards(texts):
    """21 - headers with no include guard. Proven (decision) when some .c file really pulls the header in twice;
    a warning-to-check (idea) when it is included from another header, so pulling it in twice is one #include away."""
    from collections import defaultdict
    out = []
    heads = {r: t for r, t in texts.items() if r.lower().endswith(".h") and not TEST_PATH.search(r)}
    if not heads:
        return out
    by_base = defaultdict(list)
    for r in texts:
        if r.lower().endswith((".h", ".c")):
            by_base[posixpath.basename(r)].append(r)
    incs = {}
    for r, t in texts.items():
        if r.lower().endswith((".h", ".c")):
            lst = []
            regions = _c_pp_regions(t)
            gm = re.search(r"(?m)^\s*#\s*ifndef\s+(\w+)", t)
            own = gm.group(1) if gm and _c_guarded(t) else None
            for m in re.finditer(r'(?m)^[ \t]*#[ \t]*include[ \t]*"([^"]+)"', t):
                if any(a <= m.start() < b and c != "!" + (own or "") for a, b, c in regions):
                    continue                     # only on some platforms / settings: cannot tell if both copies are pulled in
                p = posixpath.normpath(posixpath.join(posixpath.dirname(r), m.group(1)))
                if p in texts:
                    lst.append(p)
                elif len(by_base.get(posixpath.basename(m.group(1)), [])) == 1:
                    lst.append(by_base[posixpath.basename(m.group(1))][0])
            incs[r] = lst
    unguarded = {}
    for r, t in heads.items():
        if _c_guarded(t):
            continue
        s = _c_strip(t)
        regions = _c_pp_regions(t)
        dm = next((d for d in re.finditer(r"(?m)^[ \t]*(?:typedef\b|(?:struct|union|enum)\s+\w*\s*\{|(?:static\s+)?inline\b[^;]*\)\s*\{)", s)
                   if not any(a <= d.start() < b for a, b, _ in regions)), None)
        if dm:                                   # (definitions inside #if blocks: a header made to be included in different modes)
            unguarded[r] = re.sub(r"\s+", " ", t[dm.start():dm.start() + 40]).strip().split("{")[0].strip()[:40]
    nog_dir, all_dir = defaultdict(int), defaultdict(int)
    for r, t in heads.items():
        all_dir[posixpath.dirname(r)] += 1
        nog_dir[posixpath.dirname(r)] += not _c_guarded(t)
    unguarded = {r: w for r, w in unguarded.items()
                 if not (all_dir[posixpath.dirname(r)] >= 4 and nog_dir[posixpath.dirname(r)] * 2 > all_dir[posixpath.dirname(r)])}
    if not unguarded:
        return out                               # most headers in that folder have no guard: each is included once, on purpose
    twice = {}
    for c in (r for r in texts if r.lower().endswith(".c") and not TEST_PATH.search(r)):
        counts, seen = defaultdict(int), set()

        def walk(f, depth):
            for h in incs.get(f, ()):
                if h in unguarded:
                    counts[h] += 1
                elif h in seen:
                    continue
                else:
                    seen.add(h)
                if depth < 30:
                    walk(h, depth + 1)
        walk(c, 0)
        for h, n in counts.items():
            if n > 1:
                twice.setdefault(h, c)
    from_header = {h for f, lst in incs.items() if f.lower().endswith(".h") for h in lst if h in unguarded}
    for h, what in sorted(unguarded.items()):
        if h in twice:
            add(out, h, 1, "c-no-include-guard", "`%s` reaches this header twice, and with no include guard its `%s` is defined twice"
                % (twice[h], what))
        elif h in from_header:
            add(out, h, 1, "c-include-guard-maybe", "this header has no include guard but is included from another header; "
                "a file that includes both gets its `%s` twice" % what)
    return out


# =================================================================================================== C on microcontrollers
EMB_MARK = re.compile(r"#\s*include\s*[<\"](?:Arduino\.h|avr/|util/atomic|esp_|freertos/|stm32|WiFi\.h|Wire\.h|SPI\.h)|"
                      r"\b(?:attachInterrupt|IRAM_ATTR|pinMode|digitalWrite|digitalRead|noInterrupts|ATOMIC_BLOCK|xTaskCreate|"
                      r"\w+_IRQHandler|HAL_\w+Callback|HAL_Init|HAL_GPIO_Init|HAL_IWDG_Init|wdt_enable|PubSubClient|MqttClient|HAL_GetTick|HAL_Delay|"
                      r"HAL_(?:UART|USART|I2C|SPI|GPIO|TIM|ADC|DMA)_\w+)\b|"
                      r"\bISR\s*\(|USER CODE BEGIN|\bWiFi\s*\.\s*begin\s*\(")
EMB_WIDE = re.compile(r"#\s*include\s*[<\"](?:esp_|ESP8266\w*\.h|ESP32\w*\.h|freertos/|WiFi\w*\.h|stm32|Zigbee|BLE\w*\.h|RMaker|BluetoothSerial|HTTPClient|"
                      r"WebServer|ETH\.h|PPP\.h|Matter|OpenThread|Preferences\.h|SPIFFS|LittleFS|USB\.h|mbed|pico/|hardware/|driver/|"
                      r"Console\.h|Network\w*\.h)|\b(?:ESP_OK|esp_err_t)\b|"
                      r"\b(?:IRAM_ATTR|ESP32|ESP8266|xTaskCreate|portENTER_CRITICAL|__disable_irq|HAL_\w+|"
                      r"ARDUINO_ARCH_(?:ESP|SAMD|RP2040|STM32|MBED)\w*)\b|\bSerial\d?\s*\.\s*printf\s*\(")   # Serial.printf: 32-bit cores only
WIFI_COND = re.compile(r"WiFi\s*\.\s*status\s*\(|!\s*\w+\s*\.\s*connected\s*\(|WiFi\s*\.\s*isConnected\s*\(")
# the chip maker's own driver library (stm32f4xx_hal_uart.c, stm32l4xx_ll_gpio.c, ...): not the project's code
VENDOR_HAL = re.compile(r"(?i)(?:^|/)stm32\w*_(?:hal|ll)(?:_\w+)?\.[ch]$|(?:^|/)(?:Drivers|CMSIS)/")
ESP_MARK = re.compile(r"\b(?:IRAM_ATTR|ICACHE_RAM_ATTR|ESP32|ESP8266|hw_timer_t|timerBegin|gpio_isr_handler_add|ARDUINO_ARCH_ESP\w*)\b|"
                      r"#\s*include\s*[<\"](?:esp_|ESP8266\w*\.h|ESP32\w*\.h|WiFi\.h)|\bESP\s*\.\s*\w+\s*\(")
EMB_BYTE_TYPES = re.compile(r"^(?:bool|boolean|char|byte|uint8_t|int8_t|unsigned char|signed char|u8|s8|uint8|int8|U8|S8|BYTE|UCHAR|u_char)$")
EMB_WIDE64 = re.compile(r"^(?:long long|unsigned long long|uint64_t|int64_t|double|long double)$")
EMB_SLOW = re.compile(r"(?<![\w.>])(String)\s+[A-Za-z_]\w*\s*[=(;]|(?<![\w.>])(delay|vTaskDelay|HAL_Delay|osDelay|HAL_(?:UART|USART|I2C|SPI)_(?:Transmit|Receive|TransmitReceive|Master_Transmit|Master_Receive|Mem_Read|Mem_Write)|"
                      r"Serial\d?\s*\.\s*(?:print|println|printf|write|flush|begin|read\w*|parse\w*)|printf|sprintf|"
                      r"snprintf|puts|malloc|calloc|realloc|free|Wire\s*\.\s*\w+|SD\s*\.\s*\w+|WiFi\s*\.\s*\w+|String|"
                      r"\w*[Ff]ile\s*\.\s*(?:print|write|read)\w*)\s*\(|(?<![\w.>])(new)\s+[A-Za-z_]")
EMB_CRIT_ON = re.compile(r"(?<![\w.>])(?:noInterrupts|cli|__disable_irq|portDISABLE_INTERRUPTS|taskDISABLE_INTERRUPTS)\s*\(\s*\)|"
                         r"(?<![\w.>])(?:portENTER_CRITICAL\w*|taskENTER_CRITICAL\w*|vPortEnterCritical)\s*\(")
EMB_CRIT_OFF = re.compile(r"(?<![\w.>])(?:interrupts|sei|__enable_irq|portENABLE_INTERRUPTS|taskENABLE_INTERRUPTS)\s*\(\s*\)|"
                          r"(?<![\w.>])(?:portEXIT_CRITICAL\w*|taskEXIT_CRITICAL\w*|vPortExitCritical)\s*\(")


def _emb_globals(top):
    """name -> (qualifiers + type text, base type, declaration offset) for variables declared outside functions."""
    out = {}
    for m in re.finditer(r"(?m)^[ \t]*((?:(?:static|volatile|const|extern|unsigned|signed|long|short|struct|DRAM_ATTR|RTC_DATA_ATTR)\s+)*)"
                         r"([A-Za-z_]\w*(?:\s*<[^;<>]*>)?)\s+(?![=,\[])([^;(){}]+);", top):
        quals, tp, rest = m.group(1), m.group(2), m.group(3)
        if tp in ("return", "typedef", "using", "namespace", "class", "enum", "union", "else", "goto") or "typedef" in quals:
            continue
        base = re.sub(r"\s+", " ", (quals.replace("static", "").replace("volatile", "").replace("const", "").replace("extern", "")
                                    .replace("DRAM_ATTR", "").replace("RTC_DATA_ATTR", "") + " " + tp)).strip()
        for part in re.split(r",(?![^()]*\))", rest):
            dm = re.match(r"\s*(\**)\s*(?:volatile\s+)?([A-Za-z_]\w*)\s*(\[[^\]]*\])?\s*(?:=.*)?$", part, re.S)
            if dm:
                out[dm.group(2)] = (quals + tp + (" volatile" if re.search(r"\*\s*volatile", part) else ""), base if not dm.group(1)
                                    else base + " *", m.start(2), bool(dm.group(3)))
    return out


def _emb_isrs(s, text, funcs):
    """Names of the functions that run as interrupt handlers."""
    names = set()
    for m in re.finditer(r"(?<![\w.>])(?:attachInterrupt|attachInterruptArg)\s*\(", s):
        args = _c_args(s, m.end() - 1)
        if len(args) >= 2:
            names.add(s[args[1][0]:args[1][1]].strip().lstrip("&").strip())
    for m in re.finditer(r"(?<![\w.>])(?:timerAttachInterrupt|gpio_isr_handler_add|esp_intr_alloc|attachInterruptVector)\s*\(", s):
        for x, y in _c_args(s, m.end() - 1)[1:]:
            names.add(s[x:y].strip().lstrip("&").strip())
    out = set()
    for fname, params, b0, b1 in funcs:
        hdr = s[max(s.rfind(";", 0, b0), s.rfind("}", 0, b0), 0):b0]
        iram = re.search(r"\bIRAM_ATTR\b", hdr) and re.search(r"(?i)isr|irq|interrupt|^on[A-Z]|handler", fname)
        if fname in ("ISR", "SIGNAL", "INTERRUPT_HANDLER") or fname in names or iram or re.search(r"__attribute__\s*\(\(\s*interrupt", hdr) \
                or re.search(r"_IRQHandler$|^HAL_\w+Callback$", fname):
            out.add((fname, b0))
    return out


def _emb_access(s, b0, b1, name):
    """[(position, is_write)] of every use of a global inside one function body."""
    out = []
    for m in re.finditer(r"(?<![\w.>])%s\b" % re.escape(name), s[b0:b1]):
        i, j = b0 + m.start(), b0 + m.end()
        after = s[j:j + 4]
        while after[:1] == "[":
            j = _match_close(s, j) + 1
            after = s[j:j + 4]
        after = s[j:j + 40].lstrip()
        before = s[max(b0, i - 3):i].rstrip()
        w = bool(re.match(r"(?:[-+*/%&|^]|<<|>>)?=(?!=)|\+\+|--", after)) or before.endswith(("++", "--"))
        out.append((i, w))
    return out


def _non_esp_branch(text, line_no):
    """Is this line inside an #if / #elif branch written for a non-ESP board (AVR, SAMD, nRF, RP2040, STM32)?"""
    depth, lines = 0, text.split("\n")[:max(0, line_no - 1)]
    for ln in reversed(lines):
        t = ln.strip()
        if re.match(r"#\s*endif\b", t):
            depth += 1
        elif re.match(r"#\s*if", t):
            if depth == 0:
                return bool(re.search(r"AVR|SAMD|NRF|RP2040|STM32|TEENSY|MEGA", t)) and not re.search(r"ESP", t)
            depth -= 1
        elif re.match(r"#\s*(?:elif|else)\b", t) and depth == 0:
            return bool(re.search(r"AVR|SAMD|NRF|RP2040|STM32|TEENSY|MEGA", t)) and not re.search(r"ESP", t)
    return False


def check_embedded(rel, text, ioc_dirs=()):
    out = []
    s = _c_strip(text)
    funcs = _c_functions(s)
    wide = bool(EMB_WIDE.search(text))
    top = list(s)
    for _, _, f0, f1 in funcs:
        top[f0:f1 + 1] = [" "] * (f1 + 1 - f0)
    glob = _emb_globals("".join(top))
    isrs = _emb_isrs(s, text, funcs)
    isr_b0 = {b0 for _, b0 in isrs}

    def report(pos, kind, detail):
        add(out, rel, _line(text, pos), kind, detail)
    # 1 + 3 - variables shared between an interrupt and the rest of the program
    for name, (decl, base, dpos, is_arr) in glob.items():
        if re.search(r"\bconst\b|atomic|_Atomic", decl):
            continue
        isr_w, other = False, []
        for fname, params, b0, b1 in funcs:
            acc = _emb_access(s, b0, b1, name)
            if not acc:
                continue
            if b0 in isr_b0:
                isr_w = isr_w or any(w for _, w in acc)
            else:
                other.append((fname, b0, b1, acc))
        if not isr_w or not other:
            continue
        if is_arr and not re.search(r"\bvolatile\b", decl):
            continue                             # a ring buffer: the index must be volatile, the buffer need not be
        if not re.search(r"\bvolatile\b", decl):
            report(dpos, "emb-missing-volatile", "`%s` is changed inside an interrupt and read in %s(), but it is not `volatile`"
                   % (name, other[0][0]))
            continue
        multi = (EMB_WIDE64.match(base) if wide else not EMB_BYTE_TYPES.match(base)) and not is_arr
        if not multi:
            continue
        done = False
        for fname, b0, b1, acc in other:
            ons = [m.end() for m in EMB_CRIT_ON.finditer(s, b0, b1)]
            offs = [m.start() for m in EMB_CRIT_OFF.finditer(s, b0, b1)]
            spans = [(a, min([o for o in offs if o > a] or [b1])) for a in ons]
            for am in re.finditer(r"\bATOMIC_BLOCK\s*\(", s[b0:b1]):
                k = _match_close(s, b0 + am.end() - 1) + 1
                while k < b1 and s[k].isspace():
                    k += 1
                if s[k] == "{":
                    spans.append((k, _match_close(s, k)))
            start_ok = b1
            if fname == "setup":                 # before the interrupt is switched on, nothing can interrupt the read
                am = re.search(r"\b(?:attachInterrupt\w*|sei|interrupts|timerAlarmEnable|timerStart|gpio_isr_handler_add)\s*\(", s[b0:b1])
                start_ok = b0 + am.start() if am else b1
            for pos, w in acc:
                if fname == "setup" and pos < start_ok:
                    continue
                if any(a <= pos <= b for a, b in spans):
                    continue
                report(pos, "emb-torn-read", "`%s` (%s) is %s here while the interrupt can change it halfway: the %s is not one step on this "
                       "chip" % (name, base, "written" if w else "read", "change" if w else "read"))
                done = True
                break
            if done:
                break
    # 2 - slow or unsafe work inside an interrupt
    bodies = {fname: (b0, b1) for fname, params, b0, b1 in funcs if b0 not in isr_b0}
    for fname, params, b0, b1 in funcs:
        if b0 not in isr_b0:
            continue
        shown = set()
        for m in EMB_SLOW.finditer(s, b0, b1):
            call = re.sub(r"\s+", "", m.group(1) or m.group(2) or m.group(3))
            if call in shown:
                continue
            shown.add(call)
            report(m.start(), "emb-slow-isr", "`%s%s` inside the interrupt %s()" % (call, "" if call == "new" else "()", fname if fname != "ISR"
                                                                                          else "ISR(" + params.strip() + ")"))
        for cm in re.finditer(r"(?<![\w.>])([A-Za-z_]\w*)\s*\(", s[b0:b1]):
            h = cm.group(1)
            if h in bodies and h not in C_CTRL and h not in shown:
                hm = EMB_SLOW.search(s, bodies[h][0], bodies[h][1])
                if hm:
                    shown.add(h)
                    report(b0 + cm.start(), "emb-slow-isr", "`%s()` is called inside the interrupt, and it uses `%s`"
                           % (h, re.sub(r"\s+", "", hm.group(1) or hm.group(2) or hm.group(3))))
    # 4 - millis() / micros() checks that break when the counter rolls over
    clock = r"(?:millis|micros|HAL_GetTick)\s*\(\s*\)"
    for fname, params, b0, b1 in funcs:
        body = s[b0:b1]
        if not re.search(clock, body):
            continue
        targets = {m.group(1) for m in re.finditer(r"(?<![\w.>])([A-Za-z_]\w*)\s*=\s*%s\s*\+" % clock, body)}
        hits = []
        for cm in re.finditer(clock, body):      # look around each millis() / micros() call (linear, not a scan from every position)
            after = re.match(r"\s*(>=|>|<=|<)(?![<>=])\s*([^;&|?)]{1,120})", body[cm.end():cm.end() + 130])
            if after:
                hits.append((cm.start(), cm.end() + after.end(), after.group(2)))
                continue
            before = re.search(r"([^;&|(?!]{1,120}?)\s*(>=|>|<=|<)\s*$", body[max(0, cm.start() - 130):cm.start()])
            if before and not re.search(r"[<>]$", body[max(0, cm.start() - 130):cm.start()][:before.start(2)].rstrip()[-1:] or "x"):
                hits.append((max(0, cm.start() - 130) + before.start(1), cm.end(), before.group(1)))
        for start, end, other in hits:
            other = other.strip()
            m = type("M", (), {"start": lambda self, a=start: a, "end": lambda self, b=end: b})()
            if "+" in _c_top_level(other) or re.fullmatch(r"[A-Za-z_]\w*", other) and other in targets:
                shown = re.sub(r"\s+", " ", text[b0 + m.start():b0 + m.end()]).strip()[:50]
                micro = "micros" in shown
                clk = "micros()" if micro else "HAL_GetTick()" if "HAL_GetTick" in shown else "millis()"
                report(b0 + m.start(), "emb-millis-overflow", "`%s` stops working when %s rolls over to 0 (after about %s); "
                       "compare a difference instead" % (shown, clk, "71 minutes" if micro else "49 days"))
    for m in re.finditer(r"(?<![\w.>])((?:unsigned\s+)?(?:int|long|short|int16_t|int32_t|float|double|word|uint16_t))\s+([A-Za-z_]\w*)\s*=\s*"
                         r"(millis|micros)\s*\(", s):
        tp = re.sub(r"\s+", " ", m.group(1))
        if tp in ("unsigned long", "unsigned long int", "long", "int32_t") or (wide and tp in ("int", "unsigned int", "uint32_t")):
            continue                             # 32 bits: millis() - start still gives the right answer when it wraps
        span = "32 seconds" if (tp in ("int", "short", "int16_t") and not wide) else "65 seconds" if tp in ("unsigned int", "word", "uint16_t") \
            else "24.8 days" if tp in ("long", "int32_t", "int") else "a few hours (and gets less exact)"
        report(m.start(), "emb-millis-type", "`%s %s = %s()` - this type holds the time only for %s; use `unsigned long`" % (tp, m.group(2),
                                                                                                                      m.group(3), span))
    # 5 - waiting for the outside world with no way out
    for fname, params, b0, b1 in funcs:
        for m in re.finditer(r"(?<![\w.>])while\s*\(", s[b0:b1]):
            o = b0 + m.end() - 1
            c = _match_close(s, o)
            cond = s[o + 1:c]
            body = re.match(r"\s*(?:;|\{\s*\}|\{\s*(?:yield\s*\(\s*\)|delay\s*\(\s*\d+\s*\)|delayMicroseconds\s*\(\s*\d+\s*\)|"
                            r"vTaskDelay\s*\([^)]*\))\s*;\s*\})", s[c + 1:c + 80])
            if not body:
                continue
            k = b0 + m.start() - 1
            while k > b0 and s[k].isspace():
                k -= 1
            if s[k] == "}" and _c_block_head(s, _c_match_open_brace(s, k), b0) == "do":
                continue                         # the end of do { ... } while (x);
            if re.fullmatch(r"\s*(?:1|true|!\s*Serial\d?)\s*", cond) or re.search(r"(?i)millis|micros|timeout|tries|retr|count|deadline|"
                                                                               r"elapsed|Tick|--|\+\+", cond):
                continue
            if WIFI_COND.search(cond):
                continue                         # waiting for the network: rule 12 (emb-wifi-wait)
            if re.search(r"(?i)digitalRead\s*\(\s*(?:\w*(?:button|btn|switch|key|boot|reset|wake|gpio_?0)\w*|\d+)\s*\)|Serial\d?\s*\.\s*available|"
                         r"Serial\d?\s*\.\s*read\s*\(|"
                         r"\.\s*connected\s*\(|\b\w*(?:dma|busy|transfer|complete|done)\w*\b", cond):
                continue                         # waiting for a person (button held, text typed) or guarded by connected()
            if re.search(r"HAL_GPIO_ReadPin\s*\([^)]*(?:BTN|BUTTON|Button|B1_|KEY|USER)|HAL_GPIO_ReadPin\s*\(\s*GPIOC\s*,\s*GPIO_PIN_13\s*\)", cond):
                continue                         # waiting for a person to press the board's button
            outside = re.search(r"(?<![\w.>])(digitalRead|analogRead|HAL_GPIO_ReadPin|\w+\s*\.\s*(?:available|connected|status|isConnected|read))\s*\(", cond)
            flags = [g for g in re.findall(r"(?<![\w.>])([A-Za-z_]\w*)", cond) if g in glob and re.search(r"\bvolatile\b", glob[g][0])]
            if outside or flags:
                what = re.sub(r"\s+", "", outside.group(1)) + "()" if outside else "`%s`" % flags[0]
                report(b0 + m.start(), "emb-wait-forever", "`while (%s);` waits for %s with no time limit - if it never comes, the device "
                       "hangs here" % (re.sub(r"\s+", " ", text[o + 1:c]).strip()[:40], what))
    # 6 - String / malloc inside loop(): the heap breaks into small pieces
    strings = set(re.findall(r"(?<![\w.>])String\s+([A-Za-z_]\w*)", s))
    for fname, params, b0, b1 in funcs:
        if fname != "loop":
            continue
        body = s[b0:b1]
        reserved = set(re.findall(r"(?<![\w.>])([A-Za-z_]\w*)\s*\.\s*reserve\s*\(", s))
        hit = None if wide else re.search(r"(?<![\w.>])String\s+[A-Za-z_]\w*\s*[=(;]|(?<![\w.>])String\s*\(", body)
        if not hit and not wide:
            for v in strings - reserved:
                hit = re.search(r"(?<![\w.>])%s\s*(?:\+=|=[^=;]*\+)|(?<![\w.>])%s\s*\.\s*concat\s*\(" % (re.escape(v), re.escape(v)), body)
                if hit:
                    break
        if hit:
            report(b0 + hit.start(), "emb-string-in-loop",
                   "`%s` inside loop() asks for new heap memory on every turn" % re.sub(r"\s+", " ", text[b0 + hit.start():b0 + hit.end()]).strip()[:40])
        else:
            hm = re.search(r"(?<![\w.>])(malloc|calloc|realloc)\s*\(|(?<![\w.>])new\s+[A-Za-z_]", body)
            if hm and re.search(r"(?<![\w.>])(?:free\s*\(|delete\b)", body[hm.end():]):
                hm = None                         # given back in the same turn: nothing piles up
            if hm:
                report(b0 + hm.start(), "emb-heap-in-loop", "`%s` inside loop() asks for heap memory on every turn"
                       % re.sub(r"\s+", " ", text[b0 + hm.start():b0 + hm.end()]).strip()[:30])

    # 7 - (8-bit boards) numbers worked out as a 16-bit int: 60 * 1000 is -5536 on an Uno
    if not wide and not re.search(r"\bHAL_|stm32|\bUSER CODE\b", text):
        for m in re.finditer(r"(?<![\w.*)\]])\s*(\d+)((?:\s*\*\s*\d+)+)(?![\w.]|\s*[*/])", s):
            nums = [m.group(1)] + re.findall(r"\d+", m.group(2))
            tail = s[m.end():m.end() + 3]
            lead = s[:m.start() + len(m.group(0)) - len(m.group(0).lstrip())].rstrip()[-1:]
            if lead and (lead.isalnum() or lead in "_.*)]"):
                continue                         # part of a longer product: 5UL * 60 * 1000 is long from its first number
            if re.match(r"[uUlL]", tail):
                continue                         # 1000UL: the last number is long, so the whole product is long
            prod = 1
            for x in nums:
                prod *= int(x)
            if prod <= 32767:
                continue
            before = s[max(0, m.start() - 30):m.start()]
            if re.search(r"\(\s*(?:unsigned\s+)?long\s*\)\s*$|\(\s*u?int32_t\s*\)\s*$|\(\s*float\s*\)\s*$|\(\s*double\s*\)\s*$", before):
                continue
            shown = re.sub(r"\s+", " ", text[m.start():m.end()]).strip()
            report(m.start() + (len(m.group(0)) - len(m.group(0).lstrip())), "emb-int-overflow",
                   "`%s` = %s, but an int on this board stops at 32,767, so it is worked out as %d" % (shown, f"{prod:,}",
                                                                                                    ((prod + 32768) % 65536) - 32768))
    # 8 - attachInterrupt() given a pin number (8-bit boards: interrupt 0 is pin 2)
    if not wide:
        for m in re.finditer(r"(?<![\w.>])attachInterrupt\s*\(", s):
            args = _c_args(s, m.end() - 1)
            if not args:
                continue
            first = s[args[0][0]:args[0][1]].strip()
            if re.match(r"digitalPinToInterrupt\s*\(|NOT_AN_INTERRUPT", first):
                continue
            if re.fullmatch(r"\d+", first) and int(first) >= 2 or re.fullmatch(r"\w*(?:PIN|[Pp]in)\w*", first):
                report(m.start(), "emb-interrupt-number", "`attachInterrupt(%s, ...)` - on an Uno this is the interrupt number, not the "
                       "pin (interrupt 0 = pin 2, interrupt 1 = pin 3)" % first)
    # 9 - (ESP32 / ESP8266) an interrupt function outside IRAM
    if ESP_MARK.search(text):
        attached = set()
        for m in re.finditer(r"(?<![\w.>])(attachInterrupt|attachInterruptArg|timerAttachInterrupt|gpio_isr_handler_add)\s*\(", s):
            args = _c_args(s, m.end() - 1)
            if len(args) >= 2:
                attached.add(s[args[1][0]:args[1][1]].strip().lstrip("&").strip())
        for fname, params, b0, b1 in funcs:
            if fname not in attached:
                continue
            hdr_start = max(s.rfind(";", 0, b0), s.rfind("}", 0, b0), s.rfind("\n#", 0, b0), 0)
            hdr = s[hdr_start:b0]
            if re.search(r"\b(?:IRAM_ATTR|ICACHE_RAM_ATTR|ARDUINO_ISR_ATTR)\b", hdr):
                continue
            if _non_esp_branch(text, _line(text, b0)):
                continue                         # #if defined(ARDUINO_AVR_UNO) ... : this copy is for a board without flash cache
            fm = re.search(r"\b%s\s*\(" % re.escape(fname), s[hdr_start:b0])
            report(hdr_start + (fm.start() if fm else 0), "emb-isr-no-iram", "`%s()` runs as an interrupt but is not marked IRAM_ATTR" % fname)
    # 10 - STM32 HAL: a buffer inside the function handed to a call that keeps working after the function returns
    for fname, params, b0, b1 in funcs:
        if fname == "main":
            continue                             # main() never returns, so its buffers live forever
        body = s[b0:b1]
        local = {lm.group(1) for lm in re.finditer(r"(?<![\w.>])(?<!static )(?:u?int(?:8|16|32)_t|char|unsigned\s+char|uint8|u8)\s+"
                                                    r"([A-Za-z_]\w*)\s*\[[^\]]*\]", body)
                 if not re.search(r"\bstatic\s+(?:const\s+)?[\w ]*$", body[max(0, lm.start() - 40):lm.start()])}
        if not local:
            continue
        for cm in re.finditer(r"(?<![\w.>])(HAL_\w+_(?:Transmit|Receive|TransmitReceive|Write|Read|Start)\w*_(?:IT|DMA))\s*\(", body):
            args = _c_args(s, b0 + cm.end() - 1)
            for x, y in args[1:3]:
                a = re.sub(r"^\(\s*\w+\s*\*\s*\)\s*|^&|\[\s*0\s*\]$|\s+", "", s[x:y])
                if a in local:
                    report(b0 + cm.start(), "emb-dma-stack-buffer", "`%s(..., %s, ...)` - `%s` lives inside %s(), but the transfer goes "
                           "on after %s() returns" % (cm.group(1), a, a, fname, fname))
                    break
    # 11 - a Wi-Fi / MQTT password written in the code
    strings = dict(re.findall(r"(?<![\w.>])(?:const\s+)?(?:char\s*\*\s*|char\s+|String\s+|const\s+char\s+)(?:const\s+)?([A-Za-z_]\w*)\s*(?:\[\s*\])?\s*=\s*\"([^\"\n]*)\"", text))
    strings.update(re.findall(r"(?m)^\s*#\s*define\s+([A-Za-z_]\w*)\s+\"([^\"\n]*)\"", text))

    def literal(arg):
        a = text[arg[0]:arg[1]].strip()
        lm = re.fullmatch(r"\"([^\"\n]*)\"", a)
        if lm:
            return lm.group(1)
        if a in strings:
            return strings[a]
        return None
    for m in re.finditer(r"(?<![\w>])(WiFi\s*\.\s*begin|WiFiMulti\s*\.\s*addAP|\w+\s*\.\s*addAP|\w+\s*\.\s*connect|\w+\s*\.\s*setCredentials|"
                         r"\w+\s*\.\s*setUsernamePassword)\s*\(", s):
        call = re.sub(r"\s+", "", m.group(1))
        args = _c_args(s, m.end() - 1)
        idx = {"WiFi.begin": 1}.get(call, None)
        if call.endswith(".addAP"):
            idx = 1
        elif call.endswith((".setCredentials", ".setUsernamePassword")):
            idx = 1
        elif call.endswith(".connect") and call != "WiFi.connect":
            idx = 2 if len(args) >= 3 else None  # PubSubClient connect(id, user, pass)
        if idx is None or len(args) <= idx:
            continue
        pw = literal(args[idx])
        if pw is None or len(pw) < 4 or re.search(r"(?i)^(?:your|my|enter|insert|change|<|\*+$|x+$|password$|pass$|secret$|\.\.\.|todo|"
                                                  r"wifi[_ -]?pass|mqtt[_ -]?pass|ssid$)|^(?:test|demo|example|sample|dummy|fake)|"
                                                  r"^(?:pass)+(?:word)?\d*$|^1234|placeholder", pw):
            continue
        report(m.start(), "emb-wifi-password", "the password for `%s(...)` is written in the code" % call)
    # 12 - waiting for Wi-Fi / a server with no time limit (while (WiFi.status() != WL_CONNECTED) { delay(500); Serial.print("."); })
    for fname, params, b0, b1 in funcs:
        for m in re.finditer(r"(?<![\w.>])while\s*\(", s[b0:b1]):
            o = b0 + m.end() - 1
            c = _match_close(s, o)
            cond = s[o + 1:c]
            if not WIFI_COND.search(cond):
                continue
            if re.search(r"(?i)millis|micros|timeout|tries|retr|count|attempt|deadline|elapsed|Tick|--|\+\+|&&|\|\|", cond):
                continue
            k = c + 1
            while k < b1 and s[k].isspace():
                k += 1
            if s[k] == ";":
                stmts = ["delay(0)"]             # while (WiFi.status() != WL_CONNECTED);
            elif s[k] == "{":
                e = _match_close(s, k)
                stmts = [x.strip() for x in s[k + 1:e].split(";") if x.strip()] or ["delay(0)"]
            else:
                continue
            if stmts and all(re.fullmatch(r"(?:delay|yield|vTaskDelay|Serial\d?\s*\.\s*print\w*|digitalWrite|WiFi\s*\.\s*begin)\s*\(.*\)", x, re.S)
                             for x in stmts):
                report(b0 + m.start(), "emb-wifi-wait", "`while (%s)` waits for the network with no time limit"
                       % re.sub(r"\s+", " ", text[o + 1:c]).strip()[:40])
    if "USER CODE BEGIN" in text and _cubemx_project(rel, ioc_dirs):
        out += _cubemx_outside(rel, text, s, funcs)
    return out


CUBE_BLOCK = re.compile(r"/\*\s*USER CODE BEGIN\s+([^*]*?)\s*\*/.*?/\*\s*USER CODE END\s+\1\s*\*/", re.S)
CUBE_STMT = re.compile(r"(?:HAL_Init|SystemClock_Config|PeriphCommonClock_Config|MPU_Config|MX_\w+|HAL_\w+_IRQHandler|HAL_IncTick|"
                       r"HAL_SYSTICK_IRQHandler|HAL_GPIO_EXTI_IRQHandler|HAL_\w+_EXTI_IRQHandler|osKernelInitialize|osKernelStart|"
                       r"MX_FREERTOS_Init|osThreadNew|osDelay|Error_Handler|__disable_irq|__enable_irq|HAL_\w+_IRQHandler)\s*\([^;]*\)"
                       r"|return\s*\w*|(?:\w+Handle)\s*=\s*osThreadNew\s*\([^;]*\)")
CUBE_FUNC_OK = re.compile(r"^(?:main|SystemClock_Config|PeriphCommonClock_Config|MPU_Config|MX_\w+|Error_Handler|assert_failed|\w+_IRQHandler|"
                          r"\w+_Handler|HAL_\w+Msp(?:Init|DeInit)|HAL_MspInit|HAL_MspDeInit|StartDefaultTask|Start\w+Task|"
                          r"HAL_TIM_PeriodElapsedCallback|HAL_InitTick|HAL_SuspendTick|HAL_ResumeTick|SystemInit|"
                          r"SystemCoreClockUpdate|_\w+|configureTimerForRunTimeStats|getRunTimeCounterValue|vApplication\w+)$")


def _cubemx_project(rel, ioc_dirs):
    """Is there a CubeMX project file (.ioc) in this file's folder or a folder above it? Without one, Generate Code cannot
    run again, and the USER CODE markers are only leftovers."""
    return any(d == "" or rel.startswith(d + "/") for d in ioc_dirs)


def _cubemx_outside(rel, text, s, funcs):
    """Lines a person wrote in a CubeMX-generated file outside the USER CODE markers: Generate Code deletes them."""
    out = []
    keep = [(m.start(), m.end()) for m in CUBE_BLOCK.finditer(text)]
    if not keep:
        return out

    def kept(p):
        return any(a <= p < b for a, b in keep)
    for fname, params, b0, b1 in funcs:
        if kept(b0):
            continue                             # a function written inside a USER CODE block
        hdr = s[max(s.rfind(";", 0, b0), s.rfind("}", 0, b0), 0):b0]
        fm = re.search(r"\b%s\s*\(" % re.escape(fname), hdr)
        if not CUBE_FUNC_OK.match(fname):
            pos = max(s.rfind(";", 0, b0), s.rfind("}", 0, b0), 0) + (fm.start() if fm else 0)
            add(out, rel, _line(text, pos), "emb-cubemx-outside-user-code", "`%s()` is written outside the USER CODE markers - "
                "Generate Code deletes it" % fname)
            continue
        if fname != "main" and not fname.endswith("_IRQHandler") and not fname.endswith("_Handler"):
            continue                             # MX_*_Init() and friends: generated from the settings
        i = b0 + 1
        while i < b1:
            j = s.find(";", i, b1)
            if j < 0:
                break
            stmt_start = i
            while stmt_start < j and (s[stmt_start].isspace() or s[stmt_start] in "{}"):
                stmt_start += 1
            stmt = s[stmt_start:j].strip()
            # control words that open a block: while (1) { ... }
            head = re.match(r"(?:while\s*\(\s*1\s*\)|for\s*\(\s*;\s*;\s*\))\s*\{?\s*", stmt)
            if head:
                stmt_start += head.end()
                stmt = stmt[head.end():].strip()
            if stmt and not kept(stmt_start) and not CUBE_STMT.fullmatch(stmt) and not re.fullmatch(r"[{}\s]*", stmt):
                add(out, rel, _line(text, stmt_start), "emb-cubemx-outside-user-code", "`%s;` in %s() is outside the USER CODE markers - "
                    "Generate Code deletes it" % (re.sub(r"\s+", " ", text[stmt_start:j]).strip()[:50], fname))
                break
            i = j + 1
    return out


def check_embedded_project(texts):
    """Embedded checks that need the whole project: a callback in one file, the call that starts it in another."""
    out = []
    files = {r: t for r, t in texts.items() if r.lower().endswith((".c", ".h", ".ino", ".cpp")) and not C_TEST_FILE.search(r)
             and not VENDOR_HAL.search(r)}
    if not files:
        return out
    strip = {r: _c_strip(t) for r, t in files.items()}
    allcode = "\n".join(strip.values())
    # UART receive started with _IT, callback does not start it again
    rearm_elsewhere = False                      # started again from the main loop, after the callback raised a flag
    for r, cs in strip.items():
        for fname, params, b0, b1 in _c_functions(cs):
            for cm in re.finditer(r"(?<![\w.>])HAL_UART_Receive_(?:IT|DMA)\s*\(", cs[b0:b1]):
                if fname == "HAL_UART_RxCpltCallback":
                    continue
                if fname != "main" and not fname.startswith("MX_") and "Init" not in fname:
                    rearm_elsewhere = True
                elif fname == "main" and re.search(r"\b(?:while\s*\(\s*1\s*\)|for\s*\(\s*;\s*;\s*\))", cs[b0:b0 + cm.start()]):
                    rearm_elsewhere = True
    if re.search(r"(?<![\w.>])HAL_UART_Receive_IT\s*\(", allcode) and not rearm_elsewhere:
        for r, cs in strip.items():
            for fname, params, b0, b1 in _c_functions(cs):
                if fname != "HAL_UART_RxCpltCallback" or re.search(r"\b__weak\b|weak\s*\)\s*\)", cs[max(0, b0 - 200):b0].rsplit(";", 1)[-1]):
                    continue
                body = cs[b0:b1]
                helpers = {h for h in re.findall(r"(?<![\w.>])([A-Za-z_]\w*)\s*\(", body)}
                rearm = re.search(r"(?<![\w.>])HAL_UART_Receive_(?:IT|DMA)\s*\(", body) or any(
                    re.search(r"(?<![\w.>])HAL_UART_Receive_(?:IT|DMA)\s*\(", cs2[c0:c1])
                    for r2, cs2 in strip.items() for f2, _, c0, c1 in _c_functions(cs2) if f2 in helpers)
                if not rearm:
                    add(out, r, _line(files[r], cs.rfind("HAL_UART_RxCpltCallback", 0, b0)), "emb-uart-not-rearmed",
                        "HAL_UART_RxCpltCallback() does not call HAL_UART_Receive_IT() again - only the first message is received")
    # GPIO port initialised without its clock
    if "HAL_GPIO_Init" in allcode:
        macros = {}
        for t in files.values():
            for mm in re.finditer(r"(?m)^\s*#\s*define\s+(\w+)\s+\(?\s*(GPIO[A-K])\s*\)?\s*$", t):
                macros[mm.group(1)] = mm.group(2)
        enabled = set(re.findall(r"__HAL_RCC_GPIO([A-K])_CLK_ENABLE\s*\(", allcode))
        enabled |= set(re.findall(r"LL_AHB\d_GRP\d_EnableClock\s*\([^)]*GPIO([A-K])", allcode))
        if re.search(r"RCC->(?:AHB\d?|APB2)ENR\s*\|=", allcode):
            enabled |= set("ABCDEFGHIJK")        # clocks switched on by hand through the register: trust it
        for r, cs in strip.items():
            for mm in re.finditer(r"(?<![\w.>])HAL_GPIO_Init\s*\(\s*(\w+)", cs):
                port = macros.get(mm.group(1), mm.group(1))
                pm = re.fullmatch(r"GPIO([A-K])", port)
                if pm and pm.group(1) not in enabled:
                    add(out, r, _line(files[r], mm.start()), "emb-gpio-no-clock", "HAL_GPIO_Init(%s, ...) - but "
                        "__HAL_RCC_GPIO%s_CLK_ENABLE() is never called, so port %s has no clock" % (mm.group(1), pm.group(1), pm.group(1)))
    # watchdog started, never fed
    start = re.compile(r"(?<![\w.>])(HAL_IWDG_Init|HAL_WWDG_Init|wdt_enable|esp_task_wdt_add|IWatchdog\s*\.\s*begin|rp2040\s*\.\s*wdt_begin|"
                       r"watchdog_enable)\s*\(")
    feed = re.compile(r"(?<![\w.>])(?:HAL_IWDG_Refresh|HAL_WWDG_Refresh|wdt_reset|esp_task_wdt_reset|IWatchdog\s*\.\s*reload|"
                      r"rp2040\s*\.\s*wdt_reset|watchdog_update|LL_IWDG_ReloadCounter|__HAL_IWDG_RELOAD_COUNTER|IWDG->KR\s*=)\s*\(?")
    if not feed.search(allcode) and not feed.search("\n".join(files.values())):
        for r, cs in strip.items():
            sm = start.search(cs)
            if sm:
                add(out, r, _line(files[r], sm.start()), "emb-watchdog-not-fed", "`%s()` starts the watchdog, but nothing in the "
                    "project ever feeds it" % re.sub(r"\s+", "", sm.group(1)))
                break
    # MQTT client never given time
    for r, cs in strip.items():
        for mm in re.finditer(r"(?<![\w.>])(PubSubClient|MqttClient)\s+([A-Za-z_]\w*)\s*[(;{]", cs):
            kind, name = mm.group(1), mm.group(2)
            used = re.search(r"(?<![\w.>])%s\s*\.\s*(?:publish|subscribe|beginMessage)\s*\(" % re.escape(name), allcode)
            ran = re.search(r"(?<![\w.>])%s\s*\.\s*%s\s*\(" % (re.escape(name), "loop" if kind == "PubSubClient" else "poll"), allcode)
            if used and not ran:
                add(out, r, _line(files[r], mm.start()), "emb-mqtt-no-loop", "`%s %s` - %s.%s() is never called, so messages are not "
                    "read and the broker drops the connection" % (kind, name, name, "loop" if kind == "PubSubClient" else "poll"))
    return out


# ================================================================================================================
# C++ (and the leak checks C shares with it)
# ================================================================================================================
CPP_MARK = re.compile(r"\b(?:class|namespace|template\s*<|std::|public:|private:|protected:|virtual|nullptr|"
                      r"#\s*include\s*<(?:vector|string|map|memory|iostream|algorithm|thread)>)")
CPP_QUAL = re.compile(r"\s*(?:(?:const|volatile|override|final|mutable|try)\b|noexcept\b(?:\s*\([^()]*\))?|&&|&|"
                      r"->\s*[\w:<>,\s*&]+?(?=\s*\{|\s*;)|=\s*0\b|=\s*default\b|=\s*delete\b)")
CPP_ALLOC = r"(?:malloc|calloc|strdup|strndup|aligned_alloc)\s*\(|new\b"


def _cpp_functions(s):
    """[(name, params, body_start, body_end)] for C++: understands `) const {`, `) override {`, `-> T {`,
    constructor set-up lists `) : a(x), b{y} {` and out-of-class names like `Cart::~Cart`. Lambdas stay inside."""
    out, i, n = [], 0, len(s)
    ident = re.compile(r"(~?[A-Za-z_]\w*(?:\s*::\s*~?[A-Za-z_]\w*)*|operator\s*(?:\(\)|\[\]|[^\s(]+))\s*\($")
    while i < n:
        if s[i] != "(":
            i += 1
            continue
        m = ident.search(s[max(0, i - 120):i + 1])
        if not m or m.group(1).split("::")[-1].strip() in C_CTRL or m.group(1) in ("sizeof", "alignof", "decltype", "static_assert",
                                                                                     "__attribute__", "__declspec", "defined", "return"):
            i += 1
            continue
        close = _match_close(s, i)
        if close <= i:
            i += 1
            continue
        k = close + 1
        while True:                                  # qualifiers after the parameter list
            q = CPP_QUAL.match(s, k)
            if not q or q.end() == k:
                break
            k = q.end()
        while k < n and s[k].isspace():
            k += 1
        if k < n and s[k] == ":" and s[k:k + 2] != "::":   # constructor set-up list
            k += 1
            while k < n:
                mm = re.compile(r"\s*[A-Za-z_][\w:]*(?:\s*<[^;{}()]*>)?\s*([({])").match(s, k)
                if not mm:
                    break
                k = _match_close(s, mm.end(1) - 1) + 1
                mm = re.compile(r"\s*,").match(s, k)
                if not mm:
                    break
                k = mm.end()
            while k < n and s[k].isspace():
                k += 1
        if k < n and s[k] == "{":
            b1 = _match_close(s, k)
            name = re.sub(r"\s+", "", m.group(1))
            out.append((name, s[i + 1:close], k, b1))
            i = b1 + 1
            continue
        i = close + 1
    return out


def _brace_close(s, i):
    """s[i] is '{' - index of its matching '}' counting braces only (#if / #else can leave ( ) unbalanced)."""
    depth = 0
    for k in range(i, len(s)):
        if s[k] == "{":
            depth += 1
        elif s[k] == "}":
            depth -= 1
            if not depth:
                return k
    return len(s) - 1


def _cpp_classes(s):
    """name -> dict(body=(b0, b1), base=[names], final=bool, virtual=bool (has a virtual method), dtor=None|'virtual'|'plain',
    pointers={member: declared offset})."""
    out = {}
    for m in re.finditer(r"(?<![\w:])(class|struct)\s+(?:\w+\s+)*?([A-Za-z_]\w*)\s*(final\b)?\s*(?::\s*([^{;]*))?\{", s):
        b0 = m.end() - 1
        b1 = _brace_close(s, b0)
        name, body = m.group(2), s[b0 + 1:b1]
        flat = body
        while True:
            nxt = re.sub(r"\{[^{}]*\}", "\x01", flat)
            if nxt == flat:
                break
            flat = nxt                               # every { ... } inside the class (method bodies) becomes one marker
        bases = [re.sub(r"\b(?:public|private|protected|virtual)\b", "", b).strip().split("<")[0].split("::")[-1].strip()
                 for b in (m.group(4) or "").split(",") if b.strip()]
        d = re.search(r"(virtual\s+)?~\s*%s\s*\(" % re.escape(name), flat)
        dtor = ("virtual" if d.group(1) else "plain") if d else None
        if not d and re.search(r"(?<![\w:])%s\s*::\s*~\s*%s\s*\(" % (re.escape(name), re.escape(name)), s):
            dtor = "plain"
        ptrs = {}
        for pm in re.finditer(r"(?m)^[ \t]*(?!return\b|delete\b)(?:const\s+)?[A-Za-z_][\w:<>,\s]*?\s*\*\s*([A-Za-z_]\w*)\s*(?:=\s*(?:nullptr|NULL|0)\s*)?;", flat):
            ptrs[pm.group(1)] = b0 + 1
        out[name] = dict(body=(b0, b1), base=bases, final=bool(m.group(3)), virtual=bool(re.search(r"\bvirtual\b(?!\s*~)", flat)),
                         dtor=dtor, pointers=ptrs, kind=m.group(1))
    return out


def _uses_after(s, name, a, b):
    """First use of `name` in s[a:b] that is not a plain assignment to it (None if none)."""
    for m in re.finditer(r"(?<![\w.>:])%s\b" % re.escape(name), s[a:b]):
        after = s[a + m.end():a + m.end() + 4]
        if re.match(r"\s*=(?!=)", after):
            return None                              # given a new value before anyone looks at it
        return a + m.start()
    return None


C_NONOWNING = set("""strlen strnlen strcmp strncmp strcasecmp strncasecmp strchr strrchr strstr strcpy strncpy strcat strncat strdup
memcpy memmove memset memcmp memchr printf fprintf sprintf snprintf vsnprintf puts fputs fwrite fread fgets fgetc fputc fscanf sscanf
atoi atol atoll strtol strtoul strtod strtok toupper tolower isalpha isdigit isspace readdir rewinddir telldir seekdir dirfd read write
pread pwrite recv send recvfrom sendto recvmsg sendmsg connect bind listen setsockopt getsockopt getsockname getpeername fstat fcntl
ioctl lseek fsync fdatasync ftruncate fchmod fchown flock select poll shutdown memchr strspn strcspn strpbrk qsort bsearch""".split())


def _released(s, name, a, b):
    """True if `name` is freed, deleted, closed, returned, stored somewhere else or handed to a function in s[a:b]."""
    seg = s[a:b]
    n = re.escape(name)
    if re.search(r"(?<![\w.>])(?:free|closedir|close|fclose|kfree|g_free|delete\s*(?:\[\s*\])?)\s*\(?\s*%s\b|"
                 r"(?<![\w.>])delete\s*(?:\[\s*\])?\s*%s\b|(?<![\w.>])return\b[^;]*\b%s\b|\b%s\s*\.\s*(?:release|reset)\s*\("
                 % (n, n, n, n), seg):
        return True
    for m in re.finditer(r"([=,(])\s*(?:\([^()]*\)\s*)?&?\s*%s\s*[;,)]" % n, seg):
        if m.group(1) == "(" and re.search(r"(?<![\w.>])(?:if|while|switch|sizeof|assert)\s*$", seg[:m.start()]):
            continue                                 # if (p) / while (p) only looks at it
        call = _c_call_of(seg, m.end() - 1, 0) if m.group(1) in "(," else None
        if call and call.split("::")[-1] in C_NONOWNING:
            continue                                 # strlen(p), readdir(dir): only looks at it
        if m.group(1) == "=" and re.search(r"[=!<>]$", seg[:m.start()]):
            continue                                 # p == q
        return True
    return False


def _cpp_leak_checks(rel, text, s, funcs, out, cpp):
    """Leaks C and C++ share: a pointer given new memory before the old memory was freed, memory asked for on every
    turn of a loop but freed once, and directories / sockets / file descriptors that are never closed."""
    def report(pos, kind, detail):
        add(out, rel, _line(text, pos), kind, detail)
    alloc = re.compile(r"(?<![\w.>&\]])([A-Za-z_]\w*)\s*=\s*(?:\([^()]*\)\s*)?(%s)" % CPP_ALLOC)
    # macros that free or close something: FIND_RESTORE_HL -> { if (saved_hl) free(saved_hl); ... }
    macros = {}
    for mm in re.finditer(r"(?m)^[ \t]*#\s*define\s+([A-Za-z_]\w*)\b((?:[^\n]*\\\n)*[^\n]*)", text):
        for fv in re.findall(r"(?:free|close|closedir|fclose|delete)\s*\(?\s*([A-Za-z_]\w*)", mm.group(2)):
            macros.setdefault(fv, set()).add(mm.group(1))

    def freed_by_macro(var, a, b):
        return any(re.search(r"(?<![\w.>])%s\b" % re.escape(mac), s[a:b]) for mac in macros.get(var, ()))
    deref = re.compile(r"(?:^|[;{}(,=?:])\s*\*+\s*$")         # *result = new ...: writing through a pointer, not giving it memory
    for fname, params, b0, b1 in funcs:
        body_s = s[b0:b1]
        # 1 - the same pointer given new memory twice, with nothing freed in between
        seen = {}
        for m in alloc.finditer(s, b0, b1):
            var = m.group(1)
            if deref.search(s[_c_stmt_start(s, m.start(), b0):m.start()]):
                continue
            if var in seen and s[_c_stmt_start(s, m.start(), b0):m.start()].strip():
                seen[var] = m.end()                  # `T *p = new ...` declares a new variable (a new block): nothing is overwritten
                continue
            if var in seen:
                prev_end = seen[var]
                between_a, between_b = prev_end, m.start()
                guard = s[max(b0, m.start() - 120):m.start()]
                v = re.escape(var)
                retry = re.compile(r"\bif\s*\(\s*(?:!\s*%s|%s\s*==\s*(?:NULL|nullptr|0))\s*\)\s*\{?\s*$" % (v, v))
                blk = _c_enclosing_block(s, m.start(), b0)
                st = _c_stmt_start(s, m.start(), b0)
                in_retry = bool(retry.search(s[max(b0, st - 80):st])) or (blk > b0 and bool(retry.search(s[max(b0, blk - 80):blk + 1])))
                if re.search(r"(?m)^\s*#\s*(?:else|elif)\b", text[between_a:between_b]) or \
                        re.search(r"[\w>&*]\s+\**\s*%s\s*[;=,]" % re.escape(var), s[between_a:between_b]):
                    in_retry = True                  # #if ... #else, or declared again in a new block: not the same memory
                if not _released(s, var, between_a, between_b) and not in_retry and not freed_by_macro(var, between_a, between_b) \
                        and not re.search(r"\belse\b|\bcase\b|\bdefault\s*:", s[between_a:between_b]):
                    report(m.start(), "c-leak-overwrite", "`%s` gets new memory here, but the memory it was given on line %d was never "
                           "freed - that block is lost" % (var, _line(text, between_a)))
            seen[var] = m.end()
        # 2 - memory asked for on every turn of a loop and freed (at most) once
        for lm in re.finditer(r"(?<![\w.>])(for|while)\s*\(", body_s):
            lo = b0 + lm.end() - 1
            lc = _match_close(s, lo)
            k = lc + 1
            while k < b1 and s[k].isspace():
                k += 1
            if k >= b1 or s[k] != "{":
                continue
            l0, l1 = k, _match_close(s, k)
            for m in alloc.finditer(s, l0, l1):
                var = m.group(1)
                if deref.search(s[_c_stmt_start(s, m.start(), l0):m.start()]):
                    continue
                st = _c_stmt_start(s, m.start(), l0)
                if s[st:m.start()].strip():
                    continue                         # `char *p = malloc(...)` declared inside the loop: a new variable each turn
                v = re.escape(var)
                guard = re.compile(r"\bif\s*\(\s*(?:!\s*%s|%s\s*==\s*(?:NULL|nullptr|0))\s*\)\s*\{?\s*$" % (v, v))
                blk = _c_enclosing_block(s, m.start(), l0)
                if guard.search(s[max(l0, st - 80):st]) or (blk > l0 and guard.search(s[max(l0, blk - 80):blk + 1])):
                    continue                         # created once: `if (!p) p = new ...`
                if _released(s, var, l0, l1) or freed_by_macro(var, l0, l1) or re.search(r"\bbreak\b|\breturn\b|\bgoto\b", s[m.end():l1]):
                    continue
                if not re.search(r"(?<![\w.>])%s\b" % re.escape(var), s[b0:l0]):
                    continue                         # not declared before the loop (a member or a global: someone else's job)
                report(m.start(), "c-leak-loop", "`%s` gets new memory on every turn of this loop, but the memory from the turn before "
                       "is never freed - only the last block can still be freed" % var)
        # 3 - directories, sockets and file descriptors never closed (main(): the system closes them when it ends)
        for m in [] if fname == "main" else re.finditer(r"(?<![\w.>])(?:(?:DIR\s*\*\s*)|(?:int\s+))?([A-Za-z_]\w*)\s*=\s*(opendir|fdopendir|socket|accept|accept4|open|"
                             r"openat|creat|epoll_create1?|inotify_init1?|eventfd|timerfd_create|dup)\s*\(", body_s):
            var, how = m.group(1), m.group(2)
            pos = b0 + m.start()
            closer = "closedir" if "dir" in how else "close"
            if how == "open" and re.search(r"\.\s*$|->\s*$", s[pos - 3:pos]):
                continue
            rest_a = b0 + m.end()
            if not (re.match(r"(?:DIR\s*\*|int\s)", m.group(0)) or re.search(r"(?<![\w.>])(?:DIR\s*\*\s*|int\s+|SOCKET\s+|auto\s+)%s\s*[;=,]"
                                                                           % re.escape(var), s[b0:pos])):
                continue                             # a member or global: it is closed somewhere else (often the destructor)
            if re.search(r"(?<![\w.>])(?:%s|close|closedir|fclose)\s*\(\s*%s\b" % (closer, re.escape(var)), s[rest_a:b1]) or \
                    _released(s, var, rest_a, b1):
                continue
            if not re.search(r"(?<![\w.>])%s\b" % re.escape(var), s[rest_a:b1]):
                continue                             # never used at all: someone else's job (unused variable)
            report(pos, "c-handle-leak", "`%s = %s(...)` is never closed with %s() - every call keeps one more %s open until the "
                   "program runs out" % (var, how, closer, "directory" if "dir" in how else "file descriptor"))


def check_cpp(rel, text):
    out = []
    s = _c_strip(text)
    funcs = _cpp_functions(s)
    classes = _cpp_classes(s)

    def report(pos, kind, detail):
        add(out, rel, _line(text, pos), kind, detail)
    _cpp_leak_checks(rel, text, s, funcs, out, True)
    for fname, params, b0, b1 in funcs:
        body = s[b0:b1]
        # ---------------------------------------------------------------- memory
        # new[] / delete mismatch, malloc / delete, new / free
        kinds = {}
        for m in re.finditer(r"(?<![\w.>])([A-Za-z_]\w*)\s*=\s*(?:\([^()]*\)\s*|(?:static|reinterpret)_cast\s*<[^;<>]*>\s*\(\s*)?"
                             r"(new\b\s*(?:\([^()]*\)\s*)?[\w:]+(?:\s*<[^;{}()]*?>)?(?:\s+[\w:]+(?:\s*<[^;{}()]*?>)?)*\s*\**\s*(\[)?|(?:std\s*::\s*)?(?:malloc|calloc|realloc|strdup)\s*\()",
                             body):
            kinds[m.group(1)] = "new[]" if m.group(3) else "new" if m.group(2).startswith("new") else "malloc"
        for m in re.finditer(r"(?<![\w.>])[\w:]+(?:\s*<[^;{}()]*?>)?(?:\s+[\w:]+(?:\s*<[^;{}()]*?>)?)*\s*\*\s*([A-Za-z_]\w*)\s*=\s*new\b\s*[\w:]+(?:\s*<[^;{}()]*?>)?(?:\s+[\w:]+(?:\s*<[^;{}()]*?>)?)*\s*\**\s*(\[)?", body):
            kinds[m.group(1)] = "new[]" if m.group(2) else "new"
        for m in re.finditer(r"(?<![\w.>:])(delete\s*(\[\s*\])?|(?:std\s*::\s*)?free)\s*\(?\s*([A-Za-z_]\w*)\s*\)?\s*;", body):
            var, how = m.group(3), ("delete[]" if m.group(2) else "delete" if m.group(1).startswith("delete") else "free")
            got = kinds.get(var)
            want = {"new[]": "delete[]", "new": "delete", "malloc": "free"}.get(got)
            if want and how != want:
                report(b0 + m.start(), "cpp-delete-mismatch", "`%s` came from %s but is given back with %s - it must be %s; the wrong "
                       "one is undefined behaviour (crashes, corrupted memory, or only part of it freed)" % (var, got, how, want))
        # std::thread that is never joined or detached: the program ends with std::terminate
        for m in re.finditer(r"(?<![\w.>:])(?:std\s*::\s*)?(?:thread|jthread)\s+([A-Za-z_]\w*)\s*[({]", body):
            if "jthread" in body[m.start():m.end()]:
                continue
            var = m.group(1)
            rest = body[m.end():]
            if re.search(r"\b%s\s*\.\s*(?:join|detach)\s*\(|std\s*::\s*move\s*\(\s*%s\s*\)|return\s+%s\b" % ((re.escape(var),) * 3), rest):
                continue
            report(b0 + m.start(), "cpp-thread-not-joined", "the thread `%s` is never joined or detached - when it goes out of scope the "
                   "whole program stops with std::terminate()" % var)
        # ---------------------------------------------------------------- STL
        # erase(it) inside an iterator loop without taking the returned iterator
        for lm in re.finditer(r"(?<![\w.>])for\s*\(\s*(?:auto|[\w:<>,\s]*iterator)\s+([A-Za-z_]\w*)\s*=\s*([A-Za-z_][\w.]*?)\s*\.\s*"
                              r"(?:c?begin)\s*\(\s*\)\s*;([^;]*);([^)]*)\)", body):
            it, cont, step = lm.group(1), lm.group(2), lm.group(4)
            if not re.search(r"\+\+\s*%s|%s\s*\+\+" % (re.escape(it), re.escape(it)), step):
                continue
            k = b0 + lm.end()
            while s[k].isspace():
                k += 1
            if s[k] != "{":
                continue
            l1 = _match_close(s, k)
            for em in re.finditer(r"(?<![\w.>])%s\s*\.\s*erase\s*\(\s*%s\s*\)" % (re.escape(cont), re.escape(it)), s[k:l1]):
                pos = k + em.start()
                before = s[_c_stmt_start(s, pos, k):pos]
                if re.search(r"\b%s\s*=\s*$" % re.escape(it), before):
                    continue
                after = s[k + em.end():l1]
                if re.match(r"\s*;\s*(?:break|return\b[^;]*)\s*;", after):
                    continue
                report(pos, "cpp-erase-in-loop", "`%s.erase(%s)` makes `%s` invalid, then the loop does ++%s on it - undefined behaviour; "
                       "write `%s = %s.erase(%s);` and only ++%s when nothing was erased" % (cont, it, it, it, it, cont, it, it))
        # the same with a while loop: while (it != c.end()) { if (...) c.erase(it); ++it; }
        for lm in re.finditer(r"(?<![\w.>])while\s*\(\s*([A-Za-z_]\w*)\s*!=\s*([A-Za-z_][\w.]*?)\s*\.\s*c?end\s*\(\s*\)\s*\)\s*\{", body):
            it, cont = lm.group(1), lm.group(2)
            k = b0 + lm.end() - 1
            l1 = _match_close(s, k)
            loop = s[k:l1]
            if not re.search(r"(?:\+\+\s*%s|%s\s*\+\+)\s*;" % (re.escape(it), re.escape(it)), loop):
                continue
            for em in re.finditer(r"(?<![\w.>])%s\s*\.\s*erase\s*\(\s*%s\s*\)" % (re.escape(cont), re.escape(it)), loop):
                pos = k + em.start()
                if re.search(r"\b%s\s*=\s*$" % re.escape(it), s[_c_stmt_start(s, pos, k):pos]):
                    continue
                if re.match(r"\s*;\s*(?:break|return\b[^;]*)\s*;", loop[em.end():]):
                    continue
                inc = re.search(r"(?:\+\+\s*%s|%s\s*\+\+)\s*;" % (re.escape(it), re.escape(it)), loop[em.end():])
                if not inc or re.search(r"\belse\b", loop[em.end():em.end() + inc.start()]):
                    continue                         # erase in one branch, ++it only in the else branch: correct
                report(pos, "cpp-erase-in-loop", "`%s.erase(%s)` makes `%s` invalid, then the loop does ++%s on it - undefined behaviour; "
                       "write `%s = %s.erase(%s);` and only ++%s when nothing was erased" % (cont, it, it, it, it, cont, it, it))
        # changing a container while a range-for walks over it
        for lm in re.finditer(r"(?<![\w.>])for\s*\(\s*[^;:()]*?(?<!:):(?!:)\s*([A-Za-z_][\w.]*)\s*\)", body):
            cont = lm.group(1)
            k = b0 + lm.end()
            while s[k].isspace():
                k += 1
            l1 = _match_close(s, k) if s[k] == "{" else s.find(";", k)
            for mm in re.finditer(r"(?<![\w.>])%s\s*\.\s*(push_back|emplace_back|push_front|emplace_front|insert|emplace|erase|clear|"
                                  r"resize|reserve|assign|pop_back|pop_front|shrink_to_fit)\s*\(" % re.escape(cont), s[k:l1]):
                after = s[k + mm.end():l1]
                if re.match(r"[^;]*;\s*(?:break|return\b[^;]*)\s*;", after):
                    continue
                report(k + mm.start(), "cpp-modify-in-range-for", "`%s.%s()` changes `%s` while the for-loop is still walking over it - "
                       "the loop's hidden iterator becomes invalid (undefined behaviour)" % (cont, mm.group(1), cont))
                break
        # a reference / pointer / iterator into a vector kept across a call that can move the vector's memory
        for rm in re.finditer(r"(?<![\w.>])(?:(?:const\s+)?auto\s*&|(?:const\s+)?[\w:<>]+\s*&|[\w:<>]+\s*\*|auto\s*\*|auto)\s*"
                              r"([A-Za-z_]\w*)\s*=\s*(&\s*)?([A-Za-z_][\w.]*)\s*(\[[^\];]*\]|\.\s*(?:front|back|begin|end|data)\s*\(\s*\))\s*;",
                              body):
            ref, amp, cont, how = rm.group(1), rm.group(2), rm.group(3), rm.group(4)
            decl = rm.group(0)
            if not ("&" in decl.split(ref)[0] or "*" in decl.split(ref)[0] or "begin" in how or "end" in how or "data" in how or amp):
                continue                             # a copy, not a reference
            if not re.search(r"\b(?:std\s*::\s*)?vector\s*<[^;]*>\s*&?\s*%s\b|\bstd\s*::\s*string\s+%s\b" % (re.escape(cont), re.escape(cont)),
                             s[max(0, b0 - 4000):b1]) and not re.search(r"\b(?:std\s*::\s*)?vector\s*<[^;]*>\s*%s\b" % re.escape(cont), s):
                continue                             # only vectors (and strings) move their memory when they grow
            rest_a = b0 + rm.end()
            gm = re.search(r"(?<![\w.>])%s\s*\.\s*(push_back|emplace_back|insert|emplace|resize|reserve|assign|append|shrink_to_fit)\s*\(" %
                           re.escape(cont), s[rest_a:b1])
            if not gm:
                continue
            ga = rest_a + gm.end()
            stmt_end = s.find(";", ga)
            use = _uses_after(s, ref, stmt_end, b1)
            if use is None:
                continue
            if re.search(r"(?<![\w.>])%s\s*=(?!=)" % re.escape(ref), s[rest_a:use]):
                continue
            report(use, "cpp-dangling-element-ref", "`%s` points into `%s`, but `%s.%s()` on line %d may have moved all of `%s` to new "
                   "memory - `%s` now points at freed memory" % (ref, cont, cont, gm.group(1), _line(text, rest_a + gm.start()), cont, ref))
        # std::remove / remove_if / unique whose result is thrown away
        for m in re.finditer(r"(?:^|[;{}])\s*((?:std\s*::\s*)?(?:remove|remove_if|unique)\s*\()", body):
            pos = b0 + m.start(1)
            c = _match_close(s, b0 + m.end(1) - 1)
            nargs = len(_c_args(s, b0 + m.end(1) - 1))
            if nargs < (2 if "unique" in m.group(1) else 3):
                continue                             # std::remove("file.txt") deletes a file - a different function
            if re.match(r"\s*;", s[c + 1:c + 4]) and "std" in m.group(1) or re.match(r"\s*;", s[c + 1:c + 4]) and \
                    re.search(r"\.\s*begin\s*\(", s[pos:c]):
                report(pos, "cpp-remove-no-erase", "`%s...)` only moves the kept items to the front - the container keeps its old size and "
                       "the unwanted items are still at the end; use `v.erase(std::remove(...), v.end());`"
                       % re.sub(r"\s+", "", m.group(1)))
        # i <= v.size() with v[i] in the body
        for lm in re.finditer(r"(?<![\w.>])for\s*\([^;]*;\s*([A-Za-z_]\w*)\s*<=\s*([A-Za-z_][\w.]*)\s*\.\s*(?:size|length)\s*\(\s*\)\s*;", body):
            i, cont = lm.group(1), lm.group(2)
            cl = _match_close(s, b0 + body.index("(", lm.start()))
            k = cl + 1
            while s[k].isspace():
                k += 1
            l1 = _match_close(s, k) if s[k] == "{" else s.find(";", k)
            if re.search(r"\b%s\s*(?:<|==|!=)\s*%s\s*\.\s*(?:size|length)\s*\(" % (re.escape(i), re.escape(cont)), s[k:l1 + 1]):
                continue                             # every read is guarded: if (i < s.size() && s[i] ...)
            if re.search(r"(?<![\w.>])%s\s*\[\s*%s\s*\]|%s\s*\.\s*at\s*\(\s*%s\s*\)" % (re.escape(cont), re.escape(i), re.escape(cont), re.escape(i)),
                         s[k:l1 + 1]):
                report(b0 + lm.start(), "cpp-index-past-end", "`%s <= %s.size()` lets `%s` reach size(), one past the last item - "
                       "%s[%s] then reads memory that is not part of it" % (i, cont, i, cont, i))
        # v.size() - 1 in a loop condition: when v is empty this is a huge number, not -1
        for lm in re.finditer(r"(?<![\w.>])for\s*\(([^;]*);\s*[A-Za-z_]\w*\s*<=?\s*([A-Za-z_][\w.]*)\s*\.\s*(?:size|length)\s*\(\s*\)\s*-\s*\d+\s*;", body):
            cont = lm.group(2)
            if re.search(r"\b(?:DenseIndex|Index|ptrdiff_t|ssize_t|Eigen::Index|qsizetype|Py_ssize_t)\b", lm.group(1)):
                continue                             # a signed size type (Eigen, Qt): size() - 1 is really -1 there
            before = s[b0:b0 + lm.start()]
            c_ = re.escape(cont)
            if re.search(r"%s\s*\.\s*(?:empty\s*\(\s*\)|size\s*\(\s*\)\s*(?:==|<|<=|>|>=|!=)\s*\d)|\d\s*(?:<|<=|>|>=|==|!=)\s*%s\s*\.\s*size"
                         % (c_, c_), before):
                continue
            if re.search(r"%s\s*(?:\[\s*%s\s*\.\s*size\s*\(\s*\)\s*-|\.\s*(?:back|front)\s*\(|\[\s*0\s*\])" % (c_, c_), s[b0:b0 + lm.start()]):
                continue                             # it already read the last / first item: the code assumes it is not empty
            if "." in cont or not re.search(r"(?<![\w.>])%s\s*[,)=;{(]" % c_, "(" + params + ")") and not re.search(
                    r"[\w>&*]\s+&?%s\s*[;={(]" % c_, s[b0:b0 + lm.start()]):
                continue                             # a member: classes usually keep their own lists from being empty
            report(b0 + lm.start(), "cpp-size-minus-one", "`%s.size() - 1` - size() is unsigned, so when `%s` is empty this is about "
                   "18 quintillion, not -1, and the loop runs far past the end" % (cont, cont))
        # c_str() / string_view of a temporary string
        for m in re.finditer(r"(?<![\w.>])(?:const\s+)?(?:char\s*\*|auto\s*\*?|std\s*::\s*string_view|string_view)\s*([A-Za-z_]\w*)\s*=\s*([^;]+?)\s*;",
                             body):
            var, expr = m.group(1), m.group(2)
            temp = re.match(r"(.+)\.\s*(?:c_str|data)\s*\(\s*\)$", expr) if "char" in m.group(0) or "auto" in m.group(0) else None
            src = temp.group(1).strip() if temp else (expr.strip() if "string_view" in m.group(0) else None)
            if not src:
                continue
            if re.search(r"(?:std\s*::\s*)?(?:to_string|to_wstring|string)\s*\(|\.\s*substr\s*\(|\+\s*[\w\"]|^\(.*\+.*\)$", _c_top_level(src)
                         if not src.startswith("(") else src) or re.match(r"(?:std\s*::\s*)?(?:to_string|string)\s*\(", src):
                if _uses_after(s, var, b0 + m.end(), b1) is not None:
                    report(b0 + m.start(), "cpp-dangling-cstr", "`%s` points into a temporary string that is destroyed at the end of this "
                           "line - every later use of `%s` reads freed memory" % (var, var))
        # using a variable after std::move gave its contents away
        for m in re.finditer(r"std\s*::\s*move\s*\(\s*([A-Za-z_]\w*)\s*\)", body):
            var = m.group(1)
            pos = b0 + m.start()
            st = _c_stmt_start(s, pos, b0)
            if re.search(r"\breturn\b", s[st:pos]) or re.search(r"&&\s*%s\s*(?:[,)]|$)" % re.escape(var), params):
                continue                             # a return, or a move constructor / assignment taking it apart on purpose
            if re.search(r"\b(?:if|while)\s*\([^;{}]*$", s[st:pos]):
                continue                             # if (!insert(std::move(x))) - it is only taken when the insert works
            if not re.search(r"(?<![\w.>:])(?:[\w:<>]+\s*[&*]?\s+|auto\s*&?\s*)%s\s*[=;({]|[(,]\s*(?:const\s+)?[\w:<>]+\s*&?&?\s*%s\s*[,)=]"
                             % (re.escape(var), re.escape(var)), s[b0 - 400 if b0 > 400 else 0:pos] + " (" + params + ")"):
                continue                             # a member or global: moved-from members are often refilled elsewhere
            end = s.find(";", pos)
            blk = _c_enclosing_block(s, pos, b0)
            blk_end = _match_close(s, blk) if blk >= 0 else b1
            loop = _c_block_head(s, blk, b0) in ("for", "while", "do") if blk >= 0 else False
            use = None
            for um in re.finditer(r"(?<![\w.>:])%s\b" % re.escape(var), s[end:blk_end]):
                a = end + um.start()
                if re.search(r"(?m)^\s*#\s*(?:else|elif)\b", text[end:a]):
                    break                            # #if ... #else: the use is in the other branch
                if re.search(r"\b(?:break|return|continue|throw)\b[^;]*;\s*(?:\}\s*)*(?:case\b[^:]*|default\s*):", s[end:a]):
                    break                            # switch: moved in one case, used in another case that never runs after it
                aft = s[end + um.end():end + um.end() + 30]
                if re.match(r"\s*(?:=(?!=)|\.\s*(?:clear|assign|reset|emplace|swap)\s*\()", aft):
                    break                            # refilled before it is read: fine
                if re.match(r"\s*\.\s*(?:empty|size|length|capacity|get_size|get_capacity|is_empty|isEmpty|~)\b", aft) \
                        or re.search(r"(?:DoNotOptimize|UNUSED|\(void\))\s*\(?\s*$", s[end:a]):
                    continue
                use = a
                break
            if use is not None and not loop:
                report(use, "cpp-use-after-move", "`%s` is used after `std::move(%s)` on line %d gave its contents away - it is now in an "
                       "unspecified (usually empty) state" % (var, var, _line(text, pos)))
        # sort / set comparators that answer true for equal items
        for m in re.finditer(r"(?<![\w.>])(?:std\s*::\s*)?(sort|stable_sort|partial_sort|nth_element|make_heap|priority_queue|set|map|"
                             r"lower_bound|upper_bound|equal_range|binary_search|max_element|min_element)\b[^;]*?\[[^\]]*\]\s*\(([^)]*)\)\s*"
                             r"(?:->\s*bool\s*)?\{\s*return\s+([^;]+);", body):
            ret = m.group(3)
            if re.search(r"(?<![<>=!])(<=|>=)(?![=<>])", _c_top_level(ret)) and not re.search(r"&&|\|\||\?", ret):
                report(b0 + m.start(), "cpp-sort-nonstrict", "the comparator returns `%s` - it says true for two equal items, which breaks "
                       "std::%s's rules (strict weak ordering): it can crash or run past the end; use < or >"
                       % (re.sub(r"\s+", " ", ret).strip()[:40], m.group(1)))
        # std::accumulate with an int start value over floating-point numbers
        for m in re.finditer(r"(?<![\w.>])(?:std\s*::\s*)?accumulate\s*\(\s*([A-Za-z_][\w.]*)\s*\.\s*c?begin\s*\(\s*\)\s*,[^,]+,\s*(-?\d+)\s*[,)]", body):
            cont, init = m.group(1), m.group(2)
            if re.search(r"\b(?:std\s*::\s*)?(?:vector|array|list|deque|valarray)\s*<\s*(?:const\s+)?(?:double|float|long\s+double)\s*[,>][^;]*\b%s\b"
                         % re.escape(cont), s):
                report(b0 + m.start(), "cpp-accumulate-int", "std::accumulate starts from the int `%s`, so the running total is an int "
                       "and every number of `%s` is cut to a whole number; start from `%s.0`" % (init, cont, init))
        # map[key] used only to look: it quietly inserts the key
        for m in re.finditer(r"(?<![\w.>])(?:if|while)\s*\(\s*!?\s*([A-Za-z_][\w.]*)\s*\[([^\]]+)\]\s*(\)|==|!=|>|<)", body):
            cont = m.group(1)
            if re.search(r"\b(?:std\s*::\s*)?(?:unordered_)?map\s*<[^;]*>\s*&?\s*%s\b" % re.escape(cont), s):
                report(b0 + m.start(), "cpp-map-index-lookup", "`%s[%s]` inside a check inserts `%s` with an empty value when it is "
                       "missing; use %s.find() or %s.count() / contains() to only look" % (cont, m.group(2).strip(), m.group(2).strip(),
                                                                                          cont, cont))
    # ---------------------------------------------------------------- classes
    for cname, c in classes.items():
        b0, b1 = c["body"]
        # owns memory from `new` but has no destructor to give it back
        if c["pointers"] and not c["dtor"]:
            for p in c["pointers"]:
                nm = re.search(r"(?<![\w.>])(?:this\s*->\s*)?%s\s*(?:\(|=)\s*new\b" % re.escape(p), s[b0:b1]) or \
                    re.search(r"%s\s*::\s*[^;{]*\{[^}]*?\b%s\s*=\s*new\b|%s\s*\(\s*\)\s*:[^{]*\b%s\s*[({]\s*new\b"
                              % (re.escape(cname), re.escape(p), re.escape(cname), re.escape(p)), s)
                if nm:
                    report(b0 + 1 if nm.re.pattern.startswith("(?<!") else nm.start(), "cpp-no-destructor",
                           "class %s gets memory with `new` for `%s`, but has no destructor (~%s) - that memory is lost every time a "
                           "%s is destroyed" % (cname, p, cname, cname))
                    break
    return out


def cpp_project_checks(texts):
    """A base class with virtual functions but no virtual destructor, whose objects are deleted through a base pointer -
    the class is usually in a header and the `new Derived` / delete in a .cpp file, so this looks at the whole project."""
    out = []
    cpp = {r: t for r, t in texts.items() if r.lower().endswith((".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx", ".ino"))
           or (r.lower().endswith(".h") and CPP_MARK.search(t))}
    stripped = {r: _c_strip(t) for r, t in cpp.items()}
    classes = {}
    for r, s in stripped.items():
        for name, c in _cpp_classes(s).items():
            classes.setdefault(name, (r, c))
    every = "\n".join(stripped.values())
    for cname, (r, c) in classes.items():
        if not c["virtual"] or c["dtor"] == "virtual" or c["final"]:
            continue
        chain, todo, inherited = set(), list(c["base"]), False
        while todo:
            b = todo.pop()
            if b in chain:
                continue
            chain.add(b)
            if b not in classes or classes[b][1]["dtor"] == "virtual":
                inherited = True                     # the base has a virtual destructor (or is not ours to see): ours is virtual too
                break
            todo += classes[b][1]["base"]
        if inherited:
            continue
        kids = [k for k, (_, v) in classes.items() if cname in v["base"]]
        if not kids:
            continue
        k = "|".join(map(re.escape, kids))
        use = None
        for ur, us in stripped.items():
            use = re.search(r"(?<![\w:])%s\s*\*\s*[A-Za-z_]\w*\s*=\s*new\s+(?:%s)\b|(?:std\s*::\s*)?(?:unique_ptr|shared_ptr)\s*<\s*%s\s*>"
                            r"[^;]*?(?:make_unique|make_shared|new)\s*<?\s*(?:%s)\b|(?:std\s*::\s*)?(?:unique_ptr|shared_ptr)\s*<\s*%s\s*>\s*>"
                            r"[^;]*;[^}]*?(?:make_unique|make_shared)\s*<\s*(?:%s)\s*>" % (re.escape(cname), k, re.escape(cname), k,
                                                                                         re.escape(cname), k), us)
            if use:
                break
        if not use or not re.search(r"(?<![\w.>])delete\b|unique_ptr|shared_ptr", every):
            continue
        s = stripped[r]
        add(out, r, _line(cpp[r], c["body"][0]), "cpp-no-virtual-dtor",
            "class %s has virtual functions but no virtual destructor, and a %s is deleted through a %s pointer (%s line %d) - only "
            "~%s runs, so the %s part is never cleaned up" % (cname, kids[0], cname, ur, _line(cpp[ur], use.start()), cname, kids[0]))
    return out


C_TEST_FILE = re.compile(r"(?i)(^|/)(?:test[_-]?\w*|\w*[_-]tests?)\.(?:[ch]|cpp|cc|cxx|hpp)$|(^|/)\w*_?test\.(?:[ch]|cpp|cc|cxx|hpp)$")


def check(root):
    project = dedupe.Project(root)
    files = set(project.files)
    texts, found, pages = {}, [], {}
    for rel, size in project.files.items():
        ext = rel.rsplit(".", 1)[-1].lower() if "." in rel else ""
        if ext not in ("py", "js", "mjs", "cjs", "jsx", "ts", "tsx", "html", "htm", "css", "json", "md", "markdown", "vue", "svelte", "c", "h",
                       "ino", "cpp", "cc", "cxx", "hpp", "hh", "hxx") \
                or size > MAX_SIZE or rel.endswith((".min.js", ".min.css", ".d.ts")) or posixpath.basename(rel) in ("package-lock.json",):
            continue
        try:
            texts[rel] = (project.root / rel).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
    slugs_of = {r: _md_parts(t)[1] for r, t in texts.items() if r.lower().endswith((".md", ".markdown"))}
    # every class / id name the project's own pages and scripts can put on an element
    rendered = set()
    for r, t in texts.items():
        if not r.lower().endswith((".css", ".scss", ".less", ".md", ".markdown", ".json")):
            for vm in re.finditer(r"""\b(?:class|className|id|class:list)\s*=\s*["'{`]([^"'`}]*)|classList\.(?:add|toggle|replace)\(([^)]*)\)|"""
                                  r"""\.(?:id|className)\s*=\s*["'`]([^"'`]+)|setAttribute\(\s*["'](?:id|class)["']\s*,\s*["'`]([^"'`]+)""", t):
                rendered |= set(re.findall(r"[A-Za-z_][\w-]*", " ".join(g for g in vm.groups() if g)))
    # the project's own assert() that is never switched off (Redis serverAssert style): side effects in it are safe
    c_assert_on = any(re.search(r"(?m)^\s*#\s*define\s+assert\s*\(", t) for r, t in texts.items() if r.lower().endswith(".h"))
    desktop_app = _uses_electron(project.root)
    ioc_dirs = {posixpath.dirname(r) for r in project.files if r.lower().endswith(".ioc")}
    for rel, text in texts.items():
        ext = rel.rsplit(".", 1)[-1].lower()
        test = bool(TEST_PATH.search(rel))
        try:
            if ext == "py" and not test:
                found += check_python(rel, text)
            elif ext in ("js", "mjs", "cjs", "jsx", "ts", "tsx") and not test:
                found += check_js(rel, text)
            elif ext in ("html", "htm"):
                fs, page = check_html(rel, text)
                if desktop_app:             # an Electron window is a desktop window, not a phone screen
                    fs = [f for f in fs if f["kind"] != "html-no-viewport"]
                found += fs
                pages[rel] = page
            elif ext == "css":
                found += check_css(rel, text, rendered)
            elif ext == "json":
                found += check_json(rel, text, project.root, files)
            elif ext in ("md", "markdown"):
                found += check_md(rel, text, files, slugs_of)
            elif ext == "h" and not test and CPP_MARK.search(text):
                found += check_cpp(rel, text)          # a C++ header
            elif ext in ("c", "h") and not test and not C_TEST_FILE.search(rel):
                found += check_c(rel, text, c_assert_on)
                cs = _c_strip(text)
                _cpp_leak_checks(rel, text, cs, _c_functions(cs), found, False)
            elif ext in ("cpp", "cc", "cxx", "hpp", "hh", "hxx", "ino") and not test and not C_TEST_FILE.search(rel):
                found += check_cpp(rel, text)
            if ext in ("ino", "c", "h", "cpp", "cc", "cxx", "hpp") and not test and not C_TEST_FILE.search(rel) and EMB_MARK.search(text) \
                    and not VENDOR_HAL.search(rel):
                found += check_embedded(rel, text, ioc_dirs)
        except Exception as e:                      # one odd file must never stop the whole check
            print("  (skipped %s: %s)" % (rel, type(e).__name__))
            continue
    try:
        found += check_embedded_project(texts)
        found += cpp_project_checks({r: t for r, t in texts.items() if not TEST_PATH.search(r)})
        found += c_include_guards(texts)
    except Exception as e:
        print("  (C include-guard check skipped: %s)" % type(e).__name__)
    try:
        found += ts_project_checks(project.root, texts, project.files)
    except Exception as e:
        print("  (TypeScript / test-runner checks skipped: %s)" % type(e).__name__)
    try:
        found += check_project(texts, pages)
    except Exception:
        pass
    try:
        found += deep_checks(texts, pages, files)
    except Exception as e:
        print("  (page + script checks skipped: %s)" % type(e).__name__)
    for rel, t in texts.items():
        if rel.rsplit(".", 1)[-1].lower() in ("html", "htm", "md", "markdown", "json", "css", "js", "jsx", "ts", "tsx", "vue", "svelte") \
                and not TEST_PATH.search(rel):
            check_garbled(rel, t, found)
    # a form sent by a script (submit handler) reads its fields itself - names are not needed then
    if any(re.search(r"addEventListener\(\s*[\"'`]submit|onsubmit|preventDefault\s*\(|handleSubmit|@submit|\(ngSubmit\)|\.submit\(", t)
           for t in texts.values()):
        found = [f for f in found if f["kind"] != "html-field-no-name"]
    reads = set()
    for rel, t in texts.items():
        if rel.rsplit(".", 1)[-1].lower() in ("js", "mjs", "cjs", "jsx", "ts", "tsx", "html", "htm", "vue", "svelte"):
            reads |= set(re.findall(r"\bdataset\s*(?:\.\s*([A-Za-z_$][\w$]*)|\[\s*[\"'`]([^\"'`]+)[\"'`]\s*\])", t))
    reads = {a or b for a, b in reads}
    for rel, t in texts.items():
        if rel.rsplit(".", 1)[-1].lower() not in ("html", "htm") or CONTROL_FLOW.search(t):
            continue
        for m in re.finditer(r"\sdata-([a-z0-9]+(?:-[a-z0-9]+)*[A-Z][\w-]*)\s*=", t):
            name = m.group(1)
            camel = re.sub(r"-([a-z])", lambda x: x.group(1).upper(), name)
            if camel in reads and camel != re.sub(r"-([a-z])", lambda x: x.group(1).upper(), name.lower()):
                add(found, rel, _line(t, m.start()), "html-data-case", "data-%s is read as dataset.%s, which gives undefined" % (name, camel))
    # rows built by a script (createElement("tr") + appendChild) really can sit directly in a <table>
    try:
        found += css_variable_checks(texts)
    except Exception:
        pass
    builds_rows = any(re.search(r"createElement\(\s*[\"'`]tr[\"'`]", t) for t in texts.values())
    if builds_rows:
        found = [f for f in found if f["kind"] != "css-table-tr"]
    else:
        for rel, t in texts.items():
            if rel.rsplit(".", 1)[-1].lower() in ("js", "mjs", "cjs", "jsx", "ts", "tsx", "html", "htm", "vue", "svelte"):
                for m in re.finditer(r"(?:querySelector(?:All)?|closest|matches|\$|jQuery)\(\s*([\"'`])([^\"'`\n]*)\1", t):
                    if TABLE_TR.search(m.group(2)):
                        add(found, rel, _line(t, m.start()), "css-table-tr", "`%s`" % m.group(0)[:60])
    uniq, seen = [], set()
    for f in sorted(found, key=lambda f: (f["file"], f["line"], f["kind"])):
        key = (f["file"], f["line"], f["kind"], f["detail"])
        if key not in seen:
            seen.add(key)
            uniq.append(f)
    return len(texts), uniq


def main():
    ap = argparse.ArgumentParser(description="Arachnid bug hunter (looks only)")
    ap.add_argument("root", nargs="?", default=str(HERE.parent))
    ap.add_argument("--out", default=str(HERE / "reports" / "bugs-report.json"))
    ap.add_argument("--rules", action="store_true", help="list every rule")
    a = ap.parse_args()
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    if a.rules:
        for k, (pile, title, why, todo) in RULES.items():
            print("%-28s [%s] %s\n%30s%s\n" % (k, pile, title, "", why))
        return 0
    print("Arachnid bug hunter - looking at:", Path(a.root).resolve())
    n, found = check(a.root)
    ledger.reset("bugs")
    for f in found:
        pile, title, why, todo = RULES[f["kind"]]
        what = title + (": " + f["detail"] if f["detail"] else "")
        print("\n  %s  line %d   [%s]  %s" % (f["file"], f["line"], "DECISION" if pile == "decision" else "IDEA", f["kind"]))
        print("     %s" % what)
        ledger.record("bugs", "found" if pile == "decision" else "idea", "warning" if pile == "decision" else "info",
                      f["file"], f["line"], what, why, todo, f["kind"])
    dec = sum(1 for f in found if RULES[f["kind"]][0] == "decision")
    print("\n---------------- Summary ----------------")
    print("Files read: %d    Hidden bugs to decide on: %d    Small ideas: %d" % (n, dec, len(found) - dec))
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps({"root": str(Path(a.root).resolve()), "findings": found}, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
