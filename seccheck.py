#!/usr/bin/env python3
"""
ARACHNID - SECURITY HUNTER  (looks only, never changes anything)
================================================================
    python seccheck.py [folder]
    python seccheck.py [folder] --rules        list every rule

Reads your code the way an attacker would, looking for the doors they try first:

  INJECTION       what a visitor types ends up INSIDE a database query, a shell command or eval() - so they can
                  run their own commands        cursor.execute(f"SELECT * FROM users WHERE name = '{name}'")
  XSS             visitor text is put into the page as HTML, so they can run their own script in other people's browsers
                  el.innerHTML = comment
  SECRETS         passwords, API keys and private keys written into the code (or a committed .env file)
  BROKEN TRUST    tokens accepted without checking their signature, passwords stored with a fast hash, guessable
                  "random" codes, files / redirects / requests chosen by the visitor
  OPEN API ROUTES routes that CHANGE data (POST, PUT, PATCH, DELETE) with no visible login or permission check
                  (Express, Next.js, Flask, FastAPI, Django REST framework)

How sure it is
  ALARM     the danger is clear: visitor input flows straight into a query / command, a real-looking key is in the code
  DECISION  a risky pattern - a person decides whether the value can ever come from a visitor
  IDEA      hardening that is good practice
Connections (certificate checks switched off, CORS for everyone, keys in URLs) are covered by netcheck.py, and
libraries with known holes by vulncheck.py - not repeated here.  Nothing is changed: a security fix changes behaviour.

Honest limits: it reads code, it does not attack a running app.  It cannot know your business rules (who may see whose
data), and authentication done somewhere it cannot see (a gateway, a proxy) looks like "no check" - mark those as intended.
"""
import argparse
import ast
import json
import posixpath
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import dedupe  # noqa: E402
import ledger  # noqa: E402
from bugcheck import TEST_PATH, _dotted, _line, _match_close, _split_top, js_lex  # noqa: E402
from bugcheck import C_TEST_FILE, _c_args, _c_functions, _c_literal, _c_strip, _c_types  # noqa: E402

MAX_SIZE = 1_500_000

# kind: (pile, title, why, what to do)
RULES = {
    "sec-c-command-injection": ("decision", "a shell command built from text from outside",
                                "system() and popen() hand the whole text to the shell; if part of it comes from the user, the command "
                                "line or the environment, they can add their own command after a `;` (`file.txt; rm -rf ~`)",
                                "do not use the shell: run the program directly with fork() + execv() / posix_spawn(), passing each value "
                                "as its own argument; or allow only a fixed list of safe values"),
    "sec-c-command-from-caller": ("idea", "a shell command that includes text it was given",
                                  "this function puts its caller's text into a command for the shell; if any caller ever passes text "
                                  "from a user, a `;` in it starts a second command of their choice",
                                  "run the program directly with fork() + execv() / posix_spawn(), passing the value as its own argument, "
                                  "or check it against a list of allowed values first"),
    "sec-c-insecure-random": ("decision", "a security code made with rand()",
                              "rand() is a simple formula, usually started from the time with srand(time(NULL)); anyone who knows "
                              "roughly when the code was made can work out the same \"random\" token or password",
                              "use the system's secure randomness: getrandom() or /dev/urandom on Linux, arc4random_buf() on BSD/macOS, "
                              "BCryptGenRandom() on Windows"),
    "sec-sql-injection": ("decision", "a database query built from text",
                          "if any part can come from a visitor, they can change the query - read or delete every row (SQL injection)",
                          "pass values separately: cursor.execute(\"... WHERE name = %s\", (name,)) / db.query(\"... = ?\", [name])"),
    "sec-command-injection": ("decision", "a shell command built from text",
                              "if any part can come from a visitor, they can add their own commands (`; rm -rf /`)",
                              "pass a list of arguments without shell=True: subprocess.run([\"convert\", path]) / execFile(cmd, [arg])"),
    "sec-code-injection": ("decision", "code built from text and run",
                           "eval / exec / new Function run whatever the text says - including a visitor's text",
                           "use json.loads / ast.literal_eval / JSON.parse, or a lookup table of allowed actions"),
    "sec-unsafe-deserialize": ("decision", "data loaded in a way that can run code",
                               "pickle, marshal and yaml.load (without SafeLoader) can run code hidden inside the data",
                               "use json, or yaml.safe_load; only unpickle data you created yourself"),
    "sec-secret-key": ("alarm", "a real-looking secret key in the code",
                       "anyone who can read the code (a public repo, a leaked laptop, the browser for front-end code) can use it",
                       "revoke this key now, create a new one, and read it from an environment variable"),
    "sec-hardcoded-password": ("decision", "a password or secret written in the code",
                               "secrets in code end up in git history, screenshots and every copy of the project",
                               "read it from an environment variable or a secrets manager"),
    "sec-env-committed": ("alarm", "a .env file with secrets is part of the project",
                          "it is shared with everyone who gets the code (and stays in git history even after deleting it)",
                          "add .env to .gitignore, remove it from git (git rm --cached .env), and change the secrets in it"),
    "sec-jwt-unverified": ("alarm", "login tokens accepted without checking their signature",
                           "anyone can write their own token saying \"I am the admin\"", "verify the signature and allow only the algorithms you use"),
    "sec-weak-password-hash": ("decision", "passwords stored with a fast hash",
                               "md5 / sha1 / sha256 can be guessed billions of times per second once the database leaks",
                               "use bcrypt, argon2 or scrypt (e.g. passlib, bcrypt, argon2-cffi / bcryptjs)"),
    "sec-insecure-random": ("decision", "a guessable security code",
                            "random / Math.random are predictable; tokens, OTPs and reset codes made with them can be guessed",
                            "use secrets.token_urlsafe() / secrets.randbelow() in Python, crypto.randomUUID() / crypto.getRandomValues() in JS"),
    "sec-path-traversal": ("decision", "a file chosen by the visitor",
                           "`../../etc/passwd` in the name walks out of the folder and reads (or deletes) any file",
                           "keep only the file name (os.path.basename / path.basename) and check it against an allowed folder"),
    "sec-open-redirect": ("decision", "a redirect to an address chosen by the visitor",
                          "attackers send links to YOUR site that bounce people to a fake login page", "only redirect to your own paths, or a list of allowed addresses"),
    "sec-ssrf": ("decision", "the server fetches an address chosen by the visitor",
                 "they can make your server read internal addresses (cloud keys at 169.254.169.254, admin panels)",
                 "allow only known hosts, and block private addresses"),
    "sec-xss": ("decision", "text put into the page as HTML",
                "if it can contain visitor text, they can run their own script in other people's browsers (XSS) and steal sessions",
                "use textContent / normal {value} rendering, or clean it with DOMPurify.sanitize(...)"),
    "sec-xxe": ("decision", "an XML reader that loads outside files",
                "a visitor's XML can say \"include /etc/passwd\" (or an internal address) and the server reads it out (XXE)",
                "switch off entity loading: defusedxml in Python, noent: false in libxmljs"),
    "sec-redos": ("decision", "a text pattern that can freeze the server",
                  "a nested repeat like ([0-9]+)+ takes forever on a crafted input - one request blocks everyone (ReDoS)",
                  "remove the outer repeat (e.g. /([0-9]+)#/), or limit the input length first"),
    "sec-template-injection": ("decision", "a page template built from text",
                               "template code inside visitor text gets run on the server", "pass values to render_template(...) instead of building the template"),
    "sec-nosql-injection": ("decision", "a database filter taken straight from the request",
                            "a visitor can send {\"$ne\": null} instead of a password and match every user", "pick the exact fields: { email: String(req.body.email) }"),
    "sec-mass-assignment": ("decision", "a record created from the whole request",
                            "a visitor can add fields you did not expect, like isAdmin: true or balance: 99999",
                            "copy only the allowed fields into the record"),
    "sec-debug-on": ("decision", "debug mode switched on in code",
                     "the debug page shows code and can even run commands for anyone who triggers an error",
                     "read it from an environment variable and keep it off in production"),
    "sec-csrf-off": ("decision", "form protection (CSRF) switched off",
                     "other websites can submit this form in the name of a logged-in visitor", "keep CSRF protection on, or protect the route with a token header"),
    "sec-token-storage": ("idea", "a login token kept in localStorage",
                          "any script on the page (including an injected one) can read localStorage", "prefer an HttpOnly cookie"),
    "sec-cookie-flags": ("idea", "a session cookie readable by scripts",
                         "without HttpOnly, an injected script can steal the session; without Secure it can travel unencrypted",
                         "set httpOnly: true, secure: true, sameSite"),
    "api-open-route": ("decision", "an API route that changes data, with no visible login check",
                       "anyone who finds the address can call it - create, change or delete data without logging in",
                       "add your login / permission check (middleware, decorator or dependency) - or mark it as intended if it is public"),
    "api-allow-any": ("decision", "an API view that explicitly allows everyone",
                      "permission_classes = [AllowAny] on a view that creates, changes or deletes data",
                      "use IsAuthenticated (or your own permission) unless the route is meant to be public"),
}

TAINT = re.compile(r"\brequest\.(args|form|values|json|data|files|get_json|GET|POST|body|query_params|params|headers|cookies|view_args|path_params|query)\b"
                   r"|\breq\.(query|params|body|headers|cookies|url|files?)\b|\binput\s*\(|\bsys\.argv\b|\bevent\s*\[\s*['\"](body|queryStringParameters|pathParameters)"
                   r"|\b(searchParams|URLSearchParams|location\.(search|hash|href))\b|\bctx\.(query|params|request)\b")
SQL_WORDS = re.compile(r"(?i)\b(select\b[\s\S]*\bfrom|insert\s+into|update\s+[\w\"`.]+\s+set|delete\s+from|drop\s+table|create\s+table|alter\s+table|\bwhere\b\s+\w)")
SECRET_NAME = re.compile(r"(?i)(passw(or)?d|passwd|pwd|secret|api_?key|apikey|access_?key|auth_?token|private_?key|client_?secret|token|credential|"
                         r"(secret|signing|encryption|jwt|session|app|master)_?key)s?$")
PLACEHOLDER = re.compile(r"(?i)^(x+|\*+|changeme|change_me|your[_-].*|<.*>|\{.*\}|\$\{.*\}|%\(.*|example.*|sample.*|dummy.*|test.*|fake.*|placeholder|"
                         r"password|secret|none|null|undefined|todo|xxx.*|\.\.\.|replace.*|insert.*|enter.*|my[_-]?(secret|password|key).*|"
                         r"admin|root|guest|demo.*|default|dev.*|local.*|[a-z_]+)$")
# known key formats - (name, pattern)
KEY_FORMATS = [
    ("AWS access key", r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("GitHub token", r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}\b|\bgithub_pat_[A-Za-z0-9_]{60,}\b"),
    ("Stripe live secret key", r"\b(sk|rk)_live_[0-9a-zA-Z]{20,}\b"),
    ("Slack token", r"\bxox[abprs]-[0-9A-Za-z-]{20,}\b"),
    ("Google API key", r"\bAIza[0-9A-Za-z_\-]{35}\b"),
    ("OpenAI key", r"\bsk-(proj-|svcacct-)?[A-Za-z0-9_\-]{40,}\b"),
    ("Anthropic key", r"\bsk-ant-(api|admin)\d{2}-[A-Za-z0-9_\-]{60,}\b"),
    ("SendGrid key", r"\bSG\.[A-Za-z0-9_\-]{22}\.[A-Za-z0-9_\-]{43}\b"),
    ("Twilio key", r"\bSK[0-9a-f]{32}\b"),
    ("private key", r"-----BEGIN (RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY( BLOCK)?-----(\r?\n|\\r?\\n)+[A-Za-z0-9+/=]{40,}"),
    ("Razorpay live key", r"\brzp_live_[A-Za-z0-9]{14,}\b"),
    ("Discord bot token", r"\b[MN][A-Za-z\d]{23,25}\.[\w-]{6}\.[\w-]{27,38}\b"),
    ("npm token", r"\bnpm_[A-Za-z0-9]{36}\b"),
    ("Hugging Face token", r"\bhf_[A-Za-z0-9]{34,}\b"),
]
KEY_RE = re.compile("|".join("(?P<k%d>%s)" % (i, p) for i, (_, p) in enumerate(KEY_FORMATS)))
AUTH_WORDS = re.compile(r"(?i)auth|login|logged|protect|verify|jwt|passport|session|guard|admin|permission|acl|\brole|token|api_?key|signed|"
                        r"ensure|require|restrict|clerk|firebase|cognito|oauth|bearer|secure|private|owner|current_?user|getuser|isuser|"
                        r"identity|principal|can[A-Z_]|allow|policy|scope")
PUBLIC_PATH = re.compile(r"(?i)(log-?in|sign-?in|sign-?up|register|log-?out|auth|oauth|callback|webhook|hooks?\b|contact|subscribe|newsletter|"
                         r"forgot|reset|password|verify|confirm|health|ping|status|public|track|analytics|csp|report|feedback|graphql|"
                         r"token|refresh|session|otp|captcha|invite|waitlist|unsubscribe|stripe|razorpay|paypal|ipn)")


def add(out, rel, line, kind, detail, alarm=False):
    out.append({"file": rel, "line": int(line or 0), "kind": kind, "detail": detail, "alarm": alarm})


def is_test(rel):
    return bool(TEST_PATH.search(rel)) or bool(re.search(r"(?i)(^|/)(examples?|samples?|demo|docs?)/", rel))


# =================================================================================================== secrets (every text file)
def check_secrets(rel, text):
    out = []
    low = rel.lower()
    if low.endswith((".lock", "-lock.json", ".min.js", ".map", ".svg")) or "example" in low or "sample" in low or "template" in low:
        return out
    for m in KEY_RE.finditer(text):
        before = text[text.rfind("\n", 0, m.start()) + 1:m.start()]
        if re.search(r"://\S*[?&][\w.-]+=$", before):
            continue                                   # inside a web address: netcheck reports it as "secret in URL"
        name = next(KEY_FORMATS[int(k[1:])][0] for k, v in m.groupdict().items() if v)
        val = m.group(0)
        if re.search(r"(?i)x{6,}|0{8,}|1234567|abcdef|example|dummy|your", val):
            continue
        add(out, rel, _line(text, m.start()), "sec-secret-key", "%s: %s...%s" % (name, val[:6], val[-3:] if len(val) > 12 else ""), alarm=True)
    return out


def _secret_value(name, value):
    if not SECRET_NAME.search(name) or re.search(r"(?i)(_?(name|field|header|url|path|file|env|var|key_?name|label|prompt|"
                                                 r"type|id|length|len|min|max|hint|regex|pattern|placeholder|message|error|policy|reset))$", name):
        return False
    v = value.strip()
    if re.search(r"[\[\]\\|(){}<>\s^,;'\"]", v):
        return False                                  # patterns, lists and sentences are not secrets
    if len(v) < 8 or " " in v or PLACEHOLDER.match(v) or v.startswith(("http://", "https://", "/", "./", "$", "{{", "%")):
        return False
    return bool(re.search(r"\d", v) and re.search(r"[A-Za-z]", v)) or len(v) >= 16


def check_env_file(rel, text, root):
    out = []
    base = posixpath.basename(rel)
    if not re.fullmatch(r"\.env(\.(local|production|prod|development|dev|staging))?", base):
        return out
    secrets = [(i, ln) for i, ln in enumerate(text.splitlines(), 1)
               if re.match(r"\s*(export\s+)?([A-Z0-9_]+)\s*=\s*\S", ln) and SECRET_NAME.search(re.match(r"\s*(export\s+)?([A-Z0-9_]+)", ln).group(2).lower().replace("_", ""))
               or re.search(r"(?i)(KEY|SECRET|TOKEN|PASSWORD|PASS|PWD)\w*\s*=\s*\S{6,}", ln)]
    if not secrets:
        return out
    tracked = None
    try:
        r = subprocess.run(["git", "-C", str(root), "ls-files", "--error-unmatch", rel], capture_output=True, text=True, timeout=10)
        tracked = True if r.returncode == 0 else (None if "not a git repository" in (r.stderr or "").lower() else False)
        if tracked is False:
            ign = subprocess.run(["git", "-C", str(root), "check-ignore", "-q", rel], capture_output=True, timeout=10)
            if ign.returncode == 0:
                return out                             # ignored by git: it stays on this computer - fine
    except (OSError, subprocess.SubprocessError):
        pass
    if tracked is None:
        gi = Path(root) / ".gitignore"
        try:
            if re.search(r"(?m)^\s*/?\.env(\*|\.\*|\s*$)", gi.read_text(encoding="utf-8")):
                return out
        except OSError:
            pass
    add(out, rel, secrets[0][0], "sec-env-committed", "%d secret value(s), e.g. %s" % (len(secrets), secrets[0][1].split("=")[0].strip()[:30]), alarm=True)
    return out


# =================================================================================================== Python
def _dynamic_str(node):
    """The parts of a text built at run time (f-string, %, +, .format), or None if it is a plain constant."""
    if isinstance(node, ast.JoinedStr):
        vals = [v.value for v in node.values if isinstance(v, ast.FormattedValue)]
        return vals or None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod) and isinstance(node.left, ast.Constant) and isinstance(node.left.value, str):
        return [node.right]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        parts, stack = [], [node]
        has_str = False
        while stack:
            n = stack.pop()
            if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
                stack += [n.left, n.right]
            elif isinstance(n, ast.Constant) and isinstance(n.value, str):
                has_str = True
            elif isinstance(n, ast.JoinedStr):
                has_str = True
                parts += _dynamic_str(n) or []
            else:
                parts.append(n)
        return parts if has_str and parts else None
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format" and \
            isinstance(node.func.value, ast.Constant) and isinstance(node.func.value.value, str):
        return list(node.args) + [k.value for k in node.keywords] or None
    return None


def _const_text(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else " x " for v in node.values)
    if isinstance(node, ast.BinOp):
        return _const_text(node.left) + " x " + _const_text(node.right)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
        return _const_text(node.func.value)
    return ""


UPPER_NAME = re.compile(r"^_*[A-Z][A-Z0-9_]*$")


def _harmless(parts, assigned=None, depth=0, resolver=None, loop_safe=()):
    """Every inserted value is a constant, a number cast, or an UPPER_CASE setting - nothing a visitor controls."""
    again = lambda ps: _harmless(ps, assigned, depth + 1, resolver, loop_safe)
    for p in parts:
        if isinstance(p, ast.Name) and p.id in loop_safe:
            continue                        # for column in ("domain", "external_id"): only those fixed words
        if isinstance(p, ast.Name) and resolver and depth < 3:
            r = resolver(p)
            if r is not p and r is not None and again(_dynamic_str(r) or [r]):
                continue                    # marks = ",".join("?" * n) earlier in the same function
        if isinstance(p, ast.Name) and assigned and depth < 2 and len(assigned.get(p.id, [])) == 1 and \
                _harmless([assigned[p.id][0]], assigned, depth + 1):
            continue
        if isinstance(p, ast.Constant):
            continue
        if isinstance(p, ast.Name) and (p.id.isupper() or p.id in ("placeholders", "qmarks", "columns", "cols", "table", "tbl", "fields")):
            continue
        if isinstance(p, ast.Attribute) and UPPER_NAME.match(p.attr):
            continue                        # self._CURRENT_CTE: a fixed piece of SQL kept on the class
        if isinstance(p, ast.Subscript) and (isinstance(p.value, ast.Name) and UPPER_NAME.match(p.value.id) or
                                             isinstance(p.value, ast.Attribute) and UPPER_NAME.match(p.value.attr)):
            continue                        # _USAGE_LOG_COLUMN[provider]: picked from a fixed table
        if isinstance(p, ast.BinOp) and isinstance(p.op, ast.Mult) and \
                (isinstance(p.left, ast.Constant) and isinstance(p.left.value, str) or isinstance(p.right, ast.Constant) and isinstance(p.right.value, str)):
            continue                        # "?" * len(ids)
        if isinstance(p, ast.Call) and _dotted(p.func) in ("int", "float", "len", "bool"):
            continue
        if isinstance(p, ast.Call) and isinstance(p.func, ast.Attribute) and p.func.attr == "join" and \
                isinstance(p.func.value, ast.Constant) and set(str(p.func.value.value)) <= set(", ?%s") and len(p.args) == 1 and \
                (isinstance(p.args[0], ast.BinOp) and isinstance(p.args[0].op, ast.Mult) or
                 isinstance(p.args[0], ast.Name) and p.args[0].id in ("placeholders", "qmarks", "marks", "columns", "cols", "fields")):
            continue                        # ",".join("?" * n) / ", ".join(placeholders)
        if isinstance(p, ast.Call) and isinstance(p.func, ast.Attribute) and p.func.attr == "join" and \
                isinstance(p.func.value, ast.Constant) and len(p.args) == 1 and \
                isinstance(p.args[0], (ast.GeneratorExp, ast.ListComp)) and depth < 3 and \
                again(_dynamic_str(p.args[0].elt) or [p.args[0].elt]):
            continue                        # " OR ".join("(kind = ? AND value = ?)" for _ in chunk)
        return False
    return True


def _source_getter(text):
    """Fast ast.get_source_segment: the file is split into lines ONCE (the standard one re-splits on every call)."""
    lines = [l.encode("utf-8") for l in text.splitlines(keepends=True)]

    def seg(node):
        try:
            l1, l2, c1, c2 = node.lineno - 1, node.end_lineno - 1, node.col_offset, node.end_col_offset
        except AttributeError:
            return ""
        if l1 < 0 or l2 >= len(lines) or c2 is None:
            return ""
        if l1 == l2:
            return lines[l1][c1:c2].decode("utf-8", "replace")
        return (lines[l1][c1:] + b"".join(lines[l1 + 1:l2]) + lines[l2][:c2]).decode("utf-8", "replace")
    return seg


def check_python(rel, text):
    out = []
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return out
    src = _source_getter(text)
    assigned = {}                                     # name -> value node, for one hop: q = f"..."; execute(q)
    parent = {}
    for n in ast.walk(tree):
        for ch in ast.iter_child_nodes(n):
            parent[ch] = n
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
            assigned.setdefault(n.targets[0].id, []).append(n.value)

    def scope_of(node):
        p = parent.get(node)
        while p is not None and not isinstance(p, (ast.FunctionDef, ast.AsyncFunctionDef)):
            p = parent.get(p)
        return p or tree
    loop_safe = set()                                 # (scope, name) of a for-loop over a fixed list of words
    for n in ast.walk(tree):
        if isinstance(n, (ast.For, ast.AsyncFor)) and isinstance(n.iter, (ast.Tuple, ast.List, ast.Set)) and n.iter.elts:
            elts = n.iter.elts
            if isinstance(n.target, ast.Name) and all(isinstance(e, ast.Constant) for e in elts):
                loop_safe.add((scope_of(n), n.target.id))
            elif isinstance(n.target, ast.Tuple) and all(isinstance(e, ast.Tuple) and len(e.elts) == len(n.target.elts) for e in elts):
                for i, t in enumerate(n.target.elts):
                    if isinstance(t, ast.Name) and all(isinstance(e.elts[i], ast.Constant) for e in elts):
                        loop_safe.add((scope_of(n), t.id))
    scoped = {}                                       # (scope, name) -> [(line, kind, value)]  kind: "=" or "+="
    for n in ast.walk(tree):
        if isinstance(n, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            targets = n.targets if isinstance(n, ast.Assign) else [n.target]
            if n.value is None:
                continue
            for t in targets:
                if isinstance(t, ast.Name):
                    k = "+=" if isinstance(n, ast.AugAssign) and isinstance(n.op, ast.Add) else "=" if not isinstance(n, ast.AugAssign) else None
                    if k:
                        scoped.setdefault((scope_of(n), t.id), []).append((n.lineno, k, n.value))
    imports_yaml_safe = "SafeLoader" in text or "CSafeLoader" in text
    md5_names = set(re.findall(r"from\s+hashlib\s+import\s+([\w, ]+)", text))
    md5_names = {x.strip() for grp in md5_names for x in grp.split(",")} & {"md5", "sha1", "sha256", "sha512", "sha224"}

    def code_of(node):
        """The code of an expression WITHOUT the text inside its quotes ("input(" written in a string is not input)."""
        parts = []
        for n in ast.walk(node):
            if isinstance(n, (ast.Attribute, ast.Subscript)):
                parts.append(src(n.value) + "." + (n.attr if isinstance(n, ast.Attribute) else "[]"))
            elif isinstance(n, ast.Call):
                parts.append(src(n.func) + "(")
            elif isinstance(n, ast.Name):
                parts.append(n.id)
        return " ".join(parts)

    def tainted_expr(node, depth=0, at=None):
        """Does this value come from the visitor - directly, or through variables set from request data?"""
        if TAINT.search(code_of(node)):
            return True
        if depth < 3:
            sc = scope_of(at if at is not None else node)
            for n in ast.walk(node):
                if isinstance(n, ast.Name):
                    vals = [v for _, _, v in scoped.get((sc, n.id), [])] or (assigned.get(n.id, []) if len(assigned.get(n.id, [])) == 1 else [])
                    if any(tainted_expr(v, depth + 1, at if at is not None else node) for v in vals):
                        return True
        return False

    def resolve(node, at=None):
        """The text a variable holds at this point: q = "SELECT ..." + name; q += " LIMIT 5"; execute(q)"""
        if not isinstance(node, ast.Name):
            return node
        hist = sorted(x for x in scoped.get((scope_of(at or node), node.id), []) if x[0] <= (at or node).lineno)
        if hist:
            start = max((i for i, h in enumerate(hist) if h[1] == "="), default=None)
            if start is not None:
                val = hist[start][2]
                for _, k, v in hist[start + 1:]:
                    val = ast.BinOp(left=val, op=ast.Add(), right=v)
                return val
        if node.id in assigned and len(assigned[node.id]) == 1:
            return assigned[node.id][0]
        return node

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = _dotted(node.func) or ""
            last = fn.rsplit(".", 1)[-1]
            line = node.lineno
            args = node.args
            kw = {k.arg: k.value for k in node.keywords if k.arg}
            tainted = bool(TAINT.search(code_of(node)))
            # --- SQL
            if last in ("execute", "executemany", "executescript", "raw", "text", "read_sql", "read_sql_query", "exec_driver_sql", "query") and args:
                q = resolve(args[0], node)
                parts = _dynamic_str(q)
                sc = scope_of(node)
                safe_here = {nm for (scp, nm) in loop_safe if scp is sc}
                if parts and SQL_WORDS.search(_const_text(q)) and \
                        not _harmless(parts, assigned, resolver=lambda x: resolve(x, node), loop_safe=safe_here):
                    t = tainted or any(tainted_expr(p, at=node) for p in parts)
                    add(out, rel, line, "sec-sql-injection", "`%s(...)` with %s" % (last, src(args[0])[:50]), alarm=bool(t))
            # --- shell commands
            shell_call = fn in ("os.system", "os.popen", "commands.getoutput", "subprocess.getoutput", "subprocess.getstatusoutput")
            sp = fn.startswith("subprocess.") and last in ("run", "call", "check_call", "check_output", "Popen") and \
                isinstance(kw.get("shell"), ast.Constant) and kw["shell"].value is True
            if (shell_call or sp) and args:
                c = resolve(args[0], node)
                parts = _dynamic_str(c)
                if parts and not _harmless(parts, assigned) or (isinstance(args[0], ast.Name) and c is args[0]):
                    add(out, rel, line, "sec-command-injection", "`%s(%s)`" % (fn, src(args[0])[:40]),
                        alarm=tainted or bool(parts and any(tainted_expr(p, at=node) for p in parts)) or tainted_expr(args[0], at=node))
            # --- eval / exec
            if fn in ("eval", "exec") and args and not isinstance(args[0], ast.Constant):
                if not (isinstance(args[0], ast.Name) and args[0].id in ("code", "compiled", "source_code") and not tainted):
                    add(out, rel, line, "sec-code-injection", "`%s(%s)`" % (fn, src(args[0])[:40]), alarm=tainted or tainted_expr(args[0], at=node))
            # --- deserialisation
            if fn in ("pickle.loads", "pickle.load", "cPickle.loads", "cPickle.load", "marshal.loads", "dill.loads", "dill.load",
                      "jsonpickle.decode", "yaml.unsafe_load", "joblib.load") or \
                    fn == "yaml.load" and not imports_yaml_safe and "Loader" not in kw and len(args) < 2 or \
                    fn in ("yaml.load", "yaml.load_all") and re.search(r"\b(Unsafe|Full)?Loader\b", src(kw.get("Loader") or (args[1] if len(args) > 1 else ast.Constant("")))) \
                    and not re.search(r"Safe|Base", src(kw.get("Loader") or (args[1] if len(args) > 1 else ast.Constant("")))):
                add(out, rel, line, "sec-unsafe-deserialize", "`%s(...)`" % fn, alarm=tainted or any(tainted_expr(a, at=node) for a in args))
            # --- JWT
            if fn in ("jwt.decode",) or last == "decode" and fn.startswith("jwt"):
                opts = kw.get("options")
                s = src(node)
                if re.search(r"""verify_signature['"]?\s*:\s*False|\bverify\s*=\s*False|algorithms\s*=\s*\[\s*['"]none['"]""", s):
                    add(out, rel, line, "sec-jwt-unverified", "`%s`" % s[:60], alarm=True)
            # --- password hashing
            stored = isinstance(parent.get(node), ast.Attribute) and parent[node].attr == "hexdigest"   # text kept in a database
            if (re.fullmatch(r"hashlib\.(md5|sha1|sha224|sha256|sha512|new)", fn) or fn in md5_names) and stored and \
                    re.search(r"(?i)pass(word|wd)?|pwd", src(node)):
                add(out, rel, line, "sec-weak-password-hash", "`%s(...)` on a password" % fn)
            # --- text patterns that can freeze the server
            if fn in ("re.compile", "re.match", "re.search", "re.fullmatch", "re.findall", "re.finditer", "re.sub", "re.split") and args and \
                    isinstance(args[0], ast.Constant) and isinstance(args[0].value, str) and REDOS.search(args[0].value):
                add(out, rel, line, "sec-redos", "`%s(%r)`" % (fn, args[0].value[:40]))
            # --- XML that may load outside files (XXE)
            if last == "setFeature" and len(args) == 2 and re.search(r"external_(ges|pes)|external-general|external-parameter", src(args[0])) and \
                    isinstance(args[1], ast.Constant) and args[1].value is True:
                add(out, rel, line, "sec-xxe", "`%s`" % src(node)[:60])
            if last == "XMLParser" and any(k in kw and isinstance(kw[k], ast.Constant) and kw[k].value is v for k, v in
                                           (("resolve_entities", True), ("no_network", False), ("load_dtd", True))):
                add(out, rel, line, "sec-xxe", "`%s`" % src(node)[:60])
            # --- template engines with escaping switched off
            if isinstance(kw.get("autoescape"), ast.Constant) and kw["autoescape"].value is False:
                add(out, rel, line, "sec-xss", "`%s(... autoescape=False)` - every value is put into pages as HTML" % fn[:30])
            # --- files / redirects / fetches chosen by the visitor
            sink = fn in ("open", "send_file", "os.remove", "os.unlink", "shutil.rmtree", "os.rmdir", "io.open", "FileResponse", "requests.get",
                          "requests.post", "requests.request", "urllib.request.urlopen", "httpx.get", "httpx.post", "urlopen") or \
                last in ("send_file", "read_text", "read_bytes", "write_text", "unlink", "redirect", "HttpResponseRedirect", "RedirectResponse") or \
                fn.endswith(("session.get", "client.get"))
            tainted = tainted or (sink and any(tainted_expr(a, at=node) for a in args[:1]))
            if tainted and (fn in ("open", "send_file", "os.remove", "os.unlink", "shutil.rmtree", "os.rmdir", "io.open", "FileResponse")
                            or last in ("send_file", "read_text", "read_bytes", "write_text", "unlink")) and \
                    not re.search(r"basename|secure_filename|safe_join|resolve\(\)\.is_relative_to", src(node)):
                add(out, rel, line, "sec-path-traversal", "`%s`" % src(node)[:60])
            if tainted and last in ("redirect", "HttpResponseRedirect", "RedirectResponse") and not re.search(r"url_for|reverse\(|is_safe_url|url_has_allowed", src(node)):
                add(out, rel, line, "sec-open-redirect", "`%s`" % src(node)[:60])
            if tainted and (fn in ("requests.get", "requests.post", "requests.request", "urllib.request.urlopen", "httpx.get", "httpx.post", "urlopen")
                            or fn.endswith(("session.get", "client.get"))) and args and tainted_expr(args[0], at=node):
                add(out, rel, line, "sec-ssrf", "`%s`" % src(node)[:60])
            # --- templates, debug
            if fn in ("render_template_string", "Template", "jinja2.Template", "Markup", "mark_safe") and args and \
                    (_dynamic_str(resolve(args[0])) or tainted) and not isinstance(args[0], ast.Constant):
                add(out, rel, line, "sec-template-injection" if fn != "Markup" and fn != "mark_safe" else "sec-xss", "`%s(%s)`" % (fn, src(args[0])[:40]), alarm=tainted)
            if last == "run" and isinstance(kw.get("debug"), ast.Constant) and kw["debug"].value is True and \
                    isinstance(node.func, ast.Attribute) and re.search(r"(?i)app|server", src(node.func.value)):
                add(out, rel, line, "sec-debug-on", "`%s`" % src(node)[:50])
            # --- mass assignment: Model(**request.json)
            for k in node.keywords:
                if k.arg is None and TAINT.search(src(k.value)) and re.match(r"[A-Z]", last or "x") or \
                        k.arg is None and TAINT.search(src(k.value)) and last in ("create", "update", "insert", "update_or_create", "get_or_create"):
                    add(out, rel, line, "sec-mass-assignment", "`%s(**%s)`" % (fn[:30], src(k.value)[:30]))
        # --- secrets in assignments / keywords
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            v = node.value
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                for t in targets:
                    name = t.id if isinstance(t, ast.Name) else t.attr if isinstance(t, ast.Attribute) else None
                    if name and _secret_value(name, v.value):
                        add(out, rel, node.lineno, "sec-hardcoded-password", "%s = \"%s...\"" % (name, v.value[:3]))
            if isinstance(v, ast.Call):
                fn = _dotted(v.func) or ""
                for t in targets:
                    name = t.id if isinstance(t, ast.Name) else t.attr if isinstance(t, ast.Attribute) else ""
                    if re.match(r"random\.(random|randint|choice|choices|randrange|getrandbits|sample|uniform)$", fn) and \
                            re.search(r"(?i)token|otp|passw|secret|nonce|salt|reset|verif|session|api_?key|code$", name):
                        add(out, rel, node.lineno, "sec-insecure-random", "`%s = %s(...)`" % (name, fn))
            if isinstance(v, (ast.JoinedStr,)) and any(isinstance(t, ast.Name) and re.search(r"(?i)token|otp|passw|secret|code$", t.id) for t in targets) \
                    and re.search(r"random\.(random|randint|choice|choices)", src(v)):
                add(out, rel, node.lineno, "sec-insecure-random", "built with random")
        if isinstance(node, ast.Call):
            for k in node.keywords:
                if k.arg and isinstance(k.value, ast.Constant) and isinstance(k.value.value, str) and _secret_value(k.arg, k.value.value) \
                        and not re.search(r"(?i)default|help|example", k.arg):
                    add(out, rel, k.value.lineno, "sec-hardcoded-password", "%s=\"%s...\"" % (k.arg, k.value.value[:3]))
        # --- decorators: csrf_exempt
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            for d in node.decorator_list:
                if (_dotted(d) or "").endswith("csrf_exempt"):
                    add(out, rel, d.lineno, "sec-csrf-off", "@csrf_exempt on %s" % node.name)
    # --- settings files
    base = posixpath.basename(rel)
    if base in ("settings.py", "config.py", "production.py", "prod.py") or rel.endswith(("settings/production.py", "settings/prod.py")):
        for m in re.finditer(r"(?m)^(DEBUG|WTF_CSRF_ENABLED)\s*=\s*(True|False)\b", text):
            if m.group(1) == "DEBUG" and m.group(2) == "True" and re.search(r"prod", rel):
                add(out, rel, _line(text, m.start()), "sec-debug-on", "DEBUG = True in a production settings file")
            if m.group(1) == "WTF_CSRF_ENABLED" and m.group(2) == "False":
                add(out, rel, _line(text, m.start()), "sec-csrf-off", "WTF_CSRF_ENABLED = False")
    out += check_python_routes(rel, text, tree)
    return out


def check_python_routes(rel, text, tree):
    """Flask / FastAPI routes that change data with no visible login check; DRF AllowAny."""
    out = []
    src = _source_getter(text)
    global_hook = bool(re.search(r"@\w+\.before_(app_)?request|APIRouter\([^)]*dependencies\s*=|FastAPI\([^)]*dependencies\s*=|"
                                 r"include_router\([^)]*dependencies\s*=|add_middleware\(\s*[\w.]*(?i:auth|jwt|session|guard|login)", text))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.decorator_list:
            route, method_change, path = None, False, ""
            for d in node.decorator_list:
                if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute):
                    m = d.func.attr.lower()
                    if m in ("route", "api_route", "post", "put", "patch", "delete", "websocket"):
                        route = d
                        path = d.args[0].value if d.args and isinstance(d.args[0], ast.Constant) and isinstance(d.args[0].value, str) else ""
                        if m in ("post", "put", "patch", "delete"):
                            method_change = True
                        meths = next((k.value for k in d.keywords if k.arg == "methods"), None)
                        if meths is not None and re.search(r"(?i)['\"](POST|PUT|PATCH|DELETE)['\"]", src(meths)):
                            method_change = True
                        if any(k.arg == "dependencies" for k in d.keywords) and AUTH_WORDS.search(src(d)):
                            route = None
            if route is None or not method_change or global_hook or PUBLIC_PATH.search(path or node.name):
                continue
            decos = " ".join(src(d) for d in node.decorator_list if d is not route)
            params = " ".join(src(a) for a in node.args.defaults + node.args.kw_defaults if a is not None) + " " + \
                " ".join(src(a.annotation) for a in node.args.args + node.args.kwonlyargs if a.annotation)
            body = "\n".join(src(s) for s in node.body)
            if AUTH_WORDS.search(decos) or re.search(r"Depends|Security", params) and AUTH_WORDS.search(params) or \
                    re.search(r"current_user|g\.user|session\[|session\.get|request\.user|Authorization|verify_jwt|get_jwt_identity|"
                              r"jwt_required|login_required|is_authenticated|request\.auth|get_current_user|require_|check_permission|abort\(\s*40[13]", body):
                continue
            meth = d.func.attr.upper() if route.func.attr.lower() != "route" else "POST/PUT/DELETE"
            add(out, rel, node.lineno, "api-open-route", "%s %s (%s)" % (route.func.attr.upper() if route.func.attr.lower() != "route" else "route",
                                                                          path or "?", node.name))
        if isinstance(node, ast.ClassDef):
            body = src(node)
            if re.search(r"permission_classes\s*=\s*[\[(]\s*(permissions\.)?AllowAny\s*,?\s*[\])]", body) and \
                    (re.search(r"def\s+(post|put|patch|delete|create|update|destroy|perform_create|perform_update)\b", body) or
                     re.search(r"\((\w+\.)?(ModelViewSet|CreateAPIView|UpdateAPIView|DestroyAPIView|ListCreateAPIView|RetrieveUpdateDestroyAPIView|"
                               r"CreateModelMixin|GenericViewSet)\b", src(node).split("\n")[0])) and not PUBLIC_PATH.search(node.name):
                add(out, rel, node.lineno, "api-allow-any", "class %s" % node.name)
    for m in re.finditer(r"@permission_classes\(\s*\[\s*(permissions\.)?AllowAny\s*\]\s*\)\s*\n(\s*@[^\n]+\n)*\s*def\s+(\w+)", text):
        if re.search(r"@api_view\(\s*\[[^\]]*(POST|PUT|PATCH|DELETE)", text[max(0, m.start() - 200):m.end()]) and not PUBLIC_PATH.search(m.group(3)):
            add(out, rel, _line(text, m.start()), "api-allow-any", "def %s" % m.group(3))
    return out


# =================================================================================================== JavaScript / TypeScript
JS_AUTH_BODY = re.compile(r"req\.(user|auth|session|isAuthenticated)|request\.(user|auth)|getServerSession|getSession\(|auth\(\)|currentUser|"
                          r"getToken\(|verifyToken|jwt\.verify|authorization|clerk|getAuth\(|requireAuth|withAuth|supabase\.auth|"
                          r"firebase\.auth|admin\.auth|res\.status\(\s*40[13]\)|status:\s*40[13]|unauthori[sz]ed|forbidden", re.I)


LIB_NAMES = re.compile(r"(?i)(^|/)(jquery|bootstrap|materialize|three|lodash|underscore|d3|chart|moment|angular|react(-dom)?|vue|"
                       r"popper|semantic|foundation|backbone|handlebars|mustache|highlight|prism|codemirror|ace|tinymce|ckeditor|"
                       r"leaflet|mapbox-gl|pdf|swiper|slick|select2|datatables|socket\.io|axios|bluebird|zepto|knockout|ember|"
                       r"mathjax|katex|marked|showdown|dompurify|plotly|echarts|fabric|konva|p5|phaser|pixi|babylon)([.-][\w.-]*)?\.js$")
REDOS = re.compile(r"\((?:\?:)?(?:\\.|\[[^\]]+\]|[^()\\|?*+{])[+*](?:(?:\\.|\[[^\]]+\]|[^()\\|?*+{])\?)*\)(?:[+*]|\{\d+,\})")


def is_library(rel, text):
    """Someone else's bundled library (jquery.js, three.js, a file with a /*! licence banner) - not the project's own code."""
    return bool(LIB_NAMES.search(rel)) or ("/vendor/" in "/" + rel) or \
        (len(text) > 15000 and re.search(r"/\*!|@license|\(c\) \d{4}|Copyright \(c\)|MIT License", text[:800]))



def _top_split(expr, ch):
    """Positions of `ch` at the top level of expr (outside quotes, template literals and brackets)."""
    pos, depth, q, i = [], 0, None, 0
    while i < len(expr):
        c = expr[i]
        if q:
            if c == "\\":
                i += 2
                continue
            if q == "`" and expr.startswith("${", i):
                j = _brace_end(expr, i + 1)
                i = j + 1
                continue
            if c == q:
                q = None
        elif c in "'\"`":
            q = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == ch and depth == 0:
            pos.append(i)
        i += 1
    return pos


def _brace_end(expr, open_at):
    depth, q, i = 0, None, open_at
    while i < len(expr):
        c = expr[i]
        if q:
            if c == "\\":
                i += 2
                continue
            if c == q:
                q = None
        elif c in "'\"`":
            q = c
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return len(expr)


def fixed_html(expr, text, depth=0):
    """True when the HTML can only ever be text written in the code: string literals, a choice between them
    (a ? 'x' : 'y'), a CONSTANT, or a template whose ${...} parts are all of those.  Then no visitor's text
    can reach the page, so innerHTML is not an injection point."""
    e = expr.strip().rstrip(";").strip()
    while e.startswith("(") and e.endswith(")") and _brace_like_wrap(e):
        e = e[1:-1].strip()
    if depth > 6 or not e:
        return False
    if re.fullmatch(r"'(?:[^'\\\n]|\\.)*'|\"(?:[^\"\\\n]|\\.)*\"", e):
        return True
    if re.fullmatch(r"-?\d+(?:\.\d+)?", e):
        return True
    qs = _top_split(e, "?")
    if qs:
        cs = [c for c in _top_split(e, ":") if c > qs[0]]
        if cs:
            return fixed_html(e[qs[0] + 1:cs[0]], text, depth + 1) and fixed_html(e[cs[0] + 1:], text, depth + 1)
        return False
    if e.startswith("`") and e.endswith("`") and len(e) >= 2:
        i = 1
        while True:
            j = e.find("${", i)
            if j < 0:
                return True
            k = _brace_end(e, j + 1)
            if not fixed_html(e[j + 2:k], text, depth + 1):
                return False
            i = k + 1
    if re.fullmatch(r"[A-Z][A-Z0-9_]{1,}", e):
        return True                     # a CONSTANT the developer wrote
    if re.fullmatch(r"[A-Za-z_$][\w$]*", e) and re.search(r"\bfor\s*\(\s*(?:const|let|var)\s+%s\s+of\s+[A-Z][A-Z0-9_]+\s*\)" % re.escape(e), text):
        return True                     # for (const id of PET_IDS): each value comes from a CONSTANT list
    return False


def _brace_like_wrap(e):
    depth = 0
    for i, c in enumerate(e):
        depth += {"(": 1, ")": -1}.get(c, 0)
        if depth == 0 and i < len(e) - 1:
            return False
    return True

def check_js(rel, text):
    out = []
    lines_ = text.split("\n")
    if max((len(x) for x in lines_), default=0) > 2000 or len(text) / max(1, len(lines_)) > 200 or is_library(rel, text):
        return out
    code, strings = js_lex(text)
    destructured = bool(re.search(r"\(\s*\{[^}]*\b(params|query|body)\b[^}]*\}\s*(:\s*\w+)?\s*,\s*res\b", code))
    taint_re = re.compile(TAINT.pattern + (r"|\b(params|query|body)\.\w+" if destructured else ""))

    def value_of(expr, pos, depth=0):
        """The expression plus what its variables were set to just before pos: q = "SELECT" + x; db.query(q)"""
        txt = expr
        if depth >= 2:
            return txt
        for name in list(dict.fromkeys(re.findall(r"(?<![\w$.'\"`])([A-Za-z_$][\w$]*)(?![\w$]*\s*\()", expr)))[:8]:
            if name in ("req", "res", "this", "true", "false", "null", "undefined", "await", "new"):
                continue
            window = code[max(0, pos - 6000):pos]
            hits = list(re.finditer(r"(?:\b(?:const|let|var)\s+|[;{}\n]\s*)%s\s*=(?![=>])\s*" % re.escape(name), window))
            hits += list(re.finditer(r"\b(?:const|let|var)\s*\{[^}]*\b%s\b[^}]*\}\s*=\s*" % re.escape(name), window))
            if hits:
                h = max(hits, key=lambda x: x.end())
                a = max(0, pos - 6000) + h.end()
                e = a
                depth_ = 0
                while e < len(code) and e < a + 600:
                    ch = code[e]
                    if ch in "([{":
                        depth_ += 1
                    elif ch in ")]}":
                        if depth_ == 0:
                            break
                        depth_ -= 1
                    elif ch in ";\n" and depth_ == 0:
                        break
                    e += 1
                sub = text[a:e]
                txt += " " + value_of(sub, a, depth + 1) if sub.strip() else ""
        return txt

    def raw(a, b):
        return text[a:b]

    def call_args(open_paren):
        end = _match_close(code, open_paren)
        return open_paren + 1, end
    # --- XSS sinks
    for m in re.finditer(r"\.(innerHTML|outerHTML)\s*(\+?=)(?!=)\s*", code):
        end = code.find(";", m.end())
        nl = code.find("\n", m.end())
        end = min(x for x in (end, nl if nl >= 0 else len(code), len(code)) if x >= 0)
        val = raw(m.end(), end).strip()
        vcode = code[m.end():end].strip()
        if not val or re.fullmatch(r"(['\"])[^'\"]*\1|``|''|\"\"|`[^`$]*`", val) or re.search(r"(?i)sanitize|purify|escape|encode", val):
            continue
        if "${" not in val and not re.search(r"[A-Za-z_$]", re.sub(r"(['\"`])\s*\1", "", vcode)):
            continue
        if fixed_html(val, text):
            continue                    # only fixed text: 'Done' / CHECK / `${n === 1 ? '' : 's'}` - nothing a visitor typed
        add(out, rel, _line(text, m.start()), "sec-xss", "`.%s %s %s`" % (m.group(1), m.group(2), val[:40]), alarm=bool(taint_re.search(value_of(val, m.end()))))
    for m in re.finditer(r"\b(insertAdjacentHTML|document\.write(ln)?)\s*\(", code):
        a, b = call_args(m.end() - 1)
        val = raw(a, b)
        last_arg = _split_top(code[a:b], ",")[-1][1].strip()
        if (re.search(r"[A-Za-z_$]", last_arg) or "${" in val) and not re.search(r"(?i)sanitize|purify|escape", val):
            add(out, rel, _line(text, m.start()), "sec-xss", "`%s(%s)`" % (m.group(1), val[:40]), alarm=bool(TAINT.search(val)))
    for m in re.finditer(r"dangerouslySetInnerHTML\s*=\s*\{\s*\{\s*__html\s*:\s*", code):
        end = _match_close(code, code.rfind("{", 0, m.end()))
        val = raw(m.end(), end).strip().rstrip("}").strip()
        if val and not re.fullmatch(r"(['\"`])[^'\"`$]*\1", val) and not re.search(r"(?i)sanitize|purify|escape|marked\.parse\([^)]*sanitize", val):
            add(out, rel, _line(text, m.start()), "sec-xss", "dangerouslySetInnerHTML with `%s`" % val[:40], alarm=bool(TAINT.search(val)))
    for m in re.finditer(r"\bv-html\s*=\s*(['\"])([^'\"]+)\1", text):
        if not re.search(r"(?i)sanitize|purify", m.group(2)):
            add(out, rel, _line(text, m.start()), "sec-xss", "v-html=\"%s\"" % m.group(2)[:40])
    # --- eval
    for m in re.finditer(r"(?<![\w$.])(eval|Function)\s*\(|\bnew\s+Function\s*\(|\b(setTimeout|setInterval)\s*\(\s*(?=['\"`])", code):
        a, b = call_args(code.find("(", m.start()))
        args_ = _split_top(code[a:b], ",")
        first = (args_[-1] if "Function" in m.group(0) else args_[0])[1].strip()     # new Function(a, b, BODY): the body is last
        val = raw(a, b)
        if m.group(1) == "Function" and not m.group(0).startswith("new"):
            continue
        if not first or re.fullmatch(r"(['\"])\s*\1", first) and "+" not in first:
            if m.group(2) and ("+" in code[a:b].split(",")[0] or "${" in raw(a, b).split(",")[0]):
                add(out, rel, _line(text, m.start()), "sec-code-injection", "`%s(...)` with text built at run time" % m.group(2))
            continue
        add(out, rel, _line(text, m.start()), "sec-code-injection", "`%s(%s)`" % ((m.group(1) or "new Function"), val[:40]), alarm=bool(TAINT.search(val)))
    # --- SQL
    for m in re.finditer(r"\.(query|execute|raw|unsafe|\$queryRawUnsafe|\$executeRawUnsafe|queryRaw|run|all|get|prepare)\s*\(", code):
        a, b = call_args(m.end() - 1)
        first_off, first = _split_top(code[a:b], ",")[0]
        first_raw = raw(a + first_off, a + first_off + len(first)).strip()
        if re.fullmatch(r"[A-Za-z_$][\w$]*", first_raw):
            first_raw = value_of(first_raw, m.start()).split(" ", 1)[-1].strip() or first_raw   # const query = "..." + x; db.query(query)
        dynamic = ("${" in first_raw and first_raw.startswith("`")) or re.search(r"['\"`]\s*\+\s*[A-Za-z_$]|[A-Za-z_$][\w$.\]\)]*\s*\+\s*['\"`]", first_raw)
        if dynamic and SQL_WORDS.search(first_raw) and m.group(1) != "get" or (m.group(1) in ("$queryRawUnsafe", "$executeRawUnsafe") and dynamic):
            if re.match(r"\s*sql`|Prisma\.sql`", text[max(0, a - 6):a + 6]):
                continue
            add(out, rel, _line(text, m.start()), "sec-sql-injection", "`.%s(%s)`" % (m.group(1), first_raw[:50]), alarm=bool(taint_re.search(value_of(first_raw, m.start()))))
    # --- shell commands
    for m in re.finditer(r"\b(exec|execSync|spawn|spawnSync)\s*\(", code):
        before = code[max(0, m.start() - 20):m.start()]
        if re.search(r"\.\s*$", before) and not re.search(r"(child_process|cp|childProcess|proc)\s*\.\s*$", before):
            continue
        if not re.search(r"child_process", text):
            continue
        a, b = call_args(m.end() - 1)
        first_raw = raw(a, a + len(_split_top(code[a:b], ",")[0][1])).strip()
        shell = m.group(1).startswith("exec") or re.search(r"shell\s*:\s*true", raw(a, b))
        if shell and ("${" in first_raw or re.search(r"\+\s*[A-Za-z_$]|[A-Za-z_$][\w$]*\s*\+", first_raw)):
            add(out, rel, _line(text, m.start()), "sec-command-injection", "`%s(%s)`" % (m.group(1), first_raw[:50]), alarm=bool(taint_re.search(value_of(first_raw, m.start()))))
    # --- NoSQL / mass assignment
    for m in re.finditer(r"\.(find|findOne|findOneAndUpdate|updateOne|updateMany|deleteOne|deleteMany|countDocuments|where)\s*\(\s*(req\.(body|query|params)|\{\s*\.\.\.req\.(body|query))\s*[,)]", code):
        add(out, rel, _line(text, m.start()), "sec-nosql-injection", "`.%s(%s)`" % (m.group(1), m.group(2)), alarm=True)
    for m in re.finditer(r"\$where\b\s*['\"]?\s*:\s*", code):
        e = m.end()
        stop = min([x for x in (code.find(",", e), code.find("}", e), code.find("\n", e)) if x > 0] or [len(code)])
        val = text[e:stop]
        if "${" in val or re.search(r"['\"`]\s*\+|\+\s*['\"`]|^\s*[A-Za-z_$]", val):
            add(out, rel, _line(text, m.start()), "sec-nosql-injection", "$where built from text: %s" % val.strip()[:40],
                alarm=bool(taint_re.search(value_of(val, m.start()))))
    for m in re.finditer(r"\.(find|findOne|update|updateOne|updateMany|deleteOne|deleteMany|remove|count|countDocuments|findOneAndUpdate|"
                         r"findOneAndDelete|findOneAndRemove)\s*\(\s*\{[^{}]*?:\s*(req\.(body|query)\.[\w$.]+)\s*[,}]", code):
        obj_start = code.find("{", m.start())
        obj_end = _match_close(code, obj_start)
        if m.group(1).startswith(("update", "findOneAndUpdate")) and not re.match(r"\s*,", code[obj_end + 1:obj_end + 4]):
            continue                                # user.update({ name: ... }) sets data - it is not a filter
        add(out, rel, _line(text, m.start()), "sec-nosql-injection", "filter value `%s` straight from the request" % m.group(2))
    for m in re.finditer(r"\b(?:new\s+[A-Z]\w*|[A-Z]\w*\.(?:create|insertMany|insert|build|update|findByIdAndUpdate|findOneAndUpdate|upsert)|"
                         r"Object\.assign\s*\(\s*[\w$.]+)\s*\(?\s*,?\s*(req\.body)\s*[,)]", code):
        add(out, rel, _line(text, m.start()), "sec-mass-assignment", "`%s`" % " ".join(raw(m.start(), m.end()).split())[:50])
    # --- files, redirects, fetches chosen by the visitor
    for m in re.finditer(r"\b(res\.sendFile|res\.download|fs\.(readFile|readFileSync|createReadStream|unlink|unlinkSync|rm|rmSync|writeFile|writeFileSync)|"
                         r"fsp?\.(readFile|unlink|rm))\s*\(", code):
        a, b = call_args(m.end() - 1)
        first = raw(a, a + len(_split_top(code[a:b], ",")[0][1]))
        if taint_re.search(value_of(first, m.start())) and not re.search(r"basename|sanitize|normalize\([^)]*\)\.startsWith|root\s*:", raw(a, b)):
            add(out, rel, _line(text, m.start()), "sec-path-traversal", "`%s(%s)`" % (m.group(1), first.strip()[:40]))
    for m in re.finditer(r"\bres\.redirect\s*\(", code):
        a, b = call_args(m.end() - 1)
        if taint_re.search(value_of(raw(a, b), m.start())) and not re.search(r"(?i)allow|safe|startsWith\(['\"]/", text[max(0, m.start() - 300):m.start()]):
            add(out, rel, _line(text, m.start()), "sec-open-redirect", "`res.redirect(%s)`" % raw(a, b).strip()[:40])
    for m in re.finditer(r"\b(fetch|axios(\.(get|post|request))?|got|request|http\.get|https\.get|needle(\.(get|post|request))?|"
                         r"superagent(\.(get|post))?|bent|undici\.request|nodeFetch)\s*\(", code):
        a, b = call_args(code.find("(", m.start()))
        first = raw(a, a + len(_split_top(code[a:b], ",")[0][1]))
        if re.search(r"\breq\.(query|body|params)|\b(params|query|body)\.\w+", value_of(first, m.start())) and \
                (taint_re.search(value_of(first, m.start()))) and not re.search(r"(?i)allow|whitelist|safe", text[max(0, m.start() - 300):m.start()]):
            add(out, rel, _line(text, m.start()), "sec-ssrf", "`%s(%s)`" % (m.group(1), first.strip()[:40]))
    # --- more ways to run text as code, load unsafe data, read XML with outside files
    for m in re.finditer(r"\b(math|mathjs)\s*\.\s*(eval|evaluate)\s*\(", code):
        a, b = call_args(m.end() - 1)
        if re.search(r"[A-Za-z_$]", code[a:b]):
            add(out, rel, _line(text, m.start()), "sec-code-injection", "`%s.%s(%s)`" % (m.group(1), m.group(2), raw(a, b)[:40]),
                alarm=bool(taint_re.search(value_of(raw(a, b), m.start()))))
    for m in re.finditer(r"\bvm\.(runInContext|runInNewContext|runInThisContext|compileFunction)\s*\(|\bnew\s+vm\.Script\s*\(", code):
        a, b = call_args(code.find("(", m.start()))
        first = _split_top(code[a:b], ",")[0][1].strip()
        if first and not re.fullmatch(r"(['\"`])\s*\1", first):
            add(out, rel, _line(text, m.start()), "sec-code-injection", "`vm` runs `%s`" % raw(a, b)[:40], alarm=bool(taint_re.search(value_of(raw(a, b), m.start()))))
    if re.search(r"""require\(\s*['"]node-serialize['"]|from\s+['"]node-serialize['"]""", text):
        for m in re.finditer(r"\.unserialize\s*\(", code):
            a, b = call_args(m.end() - 1)
            add(out, rel, _line(text, m.start()), "sec-unsafe-deserialize", "node-serialize `unserialize(%s)` can run code inside the data" % raw(a, b)[:30],
                alarm=True)
    for m in re.finditer(r"\b(parseXml|parseXmlString|parseXmlAsync)\s*\(", code):
        a, b = call_args(m.end() - 1)
        if re.search(r"noent\s*:\s*true", raw(a, b)):
            add(out, rel, _line(text, m.start()), "sec-xxe", "`%s(..., { noent: true })`" % m.group(1), alarm=bool(taint_re.search(value_of(raw(a, b), m.start()))))
    for m in re.finditer(r"\bXML_PARSE_(NOENT|DTDLOAD)\b|\bParseOption\.(NOENT|DTDLOAD)\b", code):
        add(out, rel, _line(text, m.start()), "sec-xxe", "`%s` - the XML reader loads outside files" % m.group(0))
        break
    for m in re.finditer(r"\bautoescape\s*:\s*false\b", code):
        add(out, rel, _line(text, m.start()), "sec-xss", "`autoescape: false` - every value is put into pages as HTML")
    for m in re.finditer(r"\.bypassSecurityTrust(Html|Script|Style|Url|ResourceUrl)\s*\(", code):
        a, b = call_args(m.end() - 1)
        v = raw(a, b).strip()
        if v and not re.fullmatch(r"(['\"])[^'\"]*\1", v):
            add(out, rel, _line(text, m.start()), "sec-xss", "`bypassSecurityTrust%s(%s)` switches Angular's protection off" % (m.group(1), v[:30]),
                alarm=bool(taint_re.search(value_of(v, m.start()))))
    for m in re.finditer(r"""\b(createHmac|createCipheriv|createDecipheriv)\s*\(\s*(['"])[^'"]+\2\s*,\s*(['"])([^'"]{8,})\3""", text):
        if code[m.start():m.start() + 4] == text[m.start():m.start() + 4]:
            add(out, rel, _line(text, m.start()), "sec-hardcoded-password", "%s(..., \"%s...\") - the key is in the code" % (m.group(1), m.group(4)[:3]))
    for m in re.finditer(r"(?<![\w$)\]])/((?:\\.|\[[^\]\n]*\]|[^/\n\[])+)/[gimsuyd]*", text):
        if code[m.start()] == "/" and REDOS.search(m.group(1)) and not code[m.start() + 1:m.start() + 2].strip():
            add(out, rel, _line(text, m.start()), "sec-redos", "`/%s/`" % m.group(1)[:40])
    for m in re.finditer(r"""\bnew\s+RegExp\s*\(\s*(['"])((?:\\.|(?!\1).)+)\1""", text):
        if REDOS.search(m.group(2).replace("\\\\", "\\")):
            add(out, rel, _line(text, m.start()), "sec-redos", "`new RegExp(\"%s\")`" % m.group(2)[:40])
    # --- tokens
    for m in re.finditer(r"\b(?:const|let|var)\s+(\w*(?:token|otp|password|secret|code|nonce|salt|resetCode|apiKey)\w*)\s*=\s*[^;\n]*Math\.random\(\)", code, re.I):
        add(out, rel, _line(text, m.start()), "sec-insecure-random", "`%s` made with Math.random()" % m.group(1))
    for m in re.finditer(r"\bjwt\.verify\s*\(", code):
        a, b = call_args(m.end() - 1)
        if re.search(r"""algorithms\s*:\s*\[\s*['"]none['"]""", raw(a, b), re.I):
            add(out, rel, _line(text, m.start()), "sec-jwt-unverified", "algorithms: ['none']", alarm=True)
    for m in re.finditer(r"""\b(?:verifyToken|authenticate|auth\w*|requireAuth|protect)\b[^\n]{0,80}\bjwt\.decode\s*\(""", code):
        add(out, rel, _line(text, m.start()), "sec-jwt-unverified", "jwt.decode() reads a token WITHOUT checking it - use jwt.verify()", alarm=True)
    for m in re.finditer(r"""createHash\s*\(\s*(['"])\s*\1\s*\)\s*\.\s*update\s*\(\s*([^)]*)\)""", code):
        algo = raw(m.start(1) + 1, m.start(1) + 1 + 10).split(m.group(1))[0] if False else text[m.start(1) + 1:text.find(m.group(1), m.start(1) + 1)]
        if algo.lower() in ("md5", "sha1", "sha256", "sha512") and re.search(r"(?i)pass(word)?|pwd", raw(m.start(2), m.end(2))):
            add(out, rel, _line(text, m.start()), "sec-weak-password-hash", "createHash('%s') on a password" % algo)
    for m in re.finditer(r"""localStorage\.setItem\s*\(\s*(['"])""", code):
        s = text[m.end():text.find(m.group(1), m.end())]
        if re.search(r"(?i)token|jwt|session|auth", s):
            add(out, rel, _line(text, m.start()), "sec-token-storage", "localStorage.setItem(\"%s\", ...)" % s[:30])
    for m in re.finditer(r"""\bres\.cookie\s*\(\s*(['"])""", code):
        name = text[m.end():text.find(m.group(1), m.end())]
        a, b = call_args(code.find("(", m.start()))
        if re.search(r"(?i)token|session|jwt|auth|sid", name) and not re.search(r"httpOnly\s*:\s*true", raw(a, b)):
            add(out, rel, _line(text, m.start()), "sec-cookie-flags", "res.cookie(\"%s\") without httpOnly" % name[:30])
    # --- secrets in code
    for m in re.finditer(r"""\b(?:const|let|var|export\s+const)\s+([A-Za-z_$][\w$]*)\s*(?::\s*\w+\s*)?=\s*(['"])([^'"\n]{8,200})\2""", text):
        if _secret_value(m.group(1), m.group(3)) and code[m.start():m.start() + 5] == text[m.start():m.start() + 5]:
            add(out, rel, _line(text, m.start()), "sec-hardcoded-password", "%s = \"%s...\"" % (m.group(1), m.group(3)[:3]))
    for m in re.finditer(r"""(?<![\w$.])([A-Za-z_$][\w$]*)\s*:\s*(['"])([^'"\n]{8,200})\2""", text):
        if _secret_value(m.group(1), m.group(3)) and code[m.start():m.start() + 3].strip() and not re.search(r"(?i)process\.env", m.group(3)):
            add(out, rel, _line(text, m.start()), "sec-hardcoded-password", "%s: \"%s...\"" % (m.group(1), m.group(3)[:3]))
    for m in re.finditer(r"""\bjwt\.sign\s*\([^,]+,\s*(['"])([^'"]{1,200})\1""", text):
        add(out, rel, _line(text, m.start()), "sec-hardcoded-password", "jwt.sign(..., \"%s...\") - the signing secret is in the code" % m.group(2)[:3])
    out += check_js_routes(rel, text, code)
    return fold_html_builders(rel, text, out)


ESC_HELPER = re.compile(r"(?:function\s+|(?:const|let|var)\s+)(esc\w*|escape\w*|html[Ee]scape\w*|sanitize\w*)\s*(?:\(|=)")


def fold_html_builders(rel, text, out):
    """A page that draws every screen with innerHTML and has its own escape helper (escHtml) gives 100+ identical
    'decision' lines.  Keep every alarm (visitor text reaching it), fold the rest into one line for the file."""
    plain = [f for f in out if f["kind"] == "sec-xss" and not f["alarm"] and "innerHTML" in f["detail"]]
    if len(plain) < 10:
        return out
    helpers = set(ESC_HELPER.findall(text))
    uses = sum(len(re.findall(r"\b%s\s*\(" % re.escape(h), text)) - 1 for h in helpers)
    if not helpers or uses < len(plain) // 2:
        return out
    first = min(f["line"] for f in plain)
    keep = [f for f in out if f not in plain]
    add(keep, rel, first, "sec-xss", "`.innerHTML` in %d places - the file escapes values with its own %s() (%d uses); "
        "check that every value from outside goes through it" % (len(plain), "/".join(sorted(helpers)), uses))
    return keep


def check_js_routes(rel, text, code):
    out = []
    # global protection: app.use(auth) / router.use(requireAuth) / middleware.ts with auth
    global_auth = bool(re.search(r"\b\w+\.use\s*\(\s*(['\"`][^'\"`]*['\"`]\s*,\s*)?[^)]*?(auth|jwt|passport|protect|session|verify|guard|clerk|requireUser|ensure)", code, re.I))
    for m in re.finditer(r"\b(app|router|[\w$]*[Rr]outer|api|server|r)\s*\.\s*(post|put|patch|delete|del)\s*\(\s*(['\"`])", code):
        start = code.find("(", m.start() + len(m.group(1)))
        end = _match_close(code, start)
        parts = _split_top(code[start + 1:end], ",")
        path_raw = text[start + 1 + parts[0][0]:start + 1 + parts[0][0] + len(parts[0][1])].strip().strip("'\"`")
        if len(parts) < 2 or PUBLIC_PATH.search(path_raw):
            continue
        middle = " ".join(text[start + 1 + o:start + 1 + o + len(p)] for o, p in parts[1:-1])
        handler = text[start + 1 + parts[-1][0]:end]
        if AUTH_WORDS.search(middle) or JS_AUTH_BODY.search(handler) or global_auth:
            continue
        add(out, rel, _line(text, m.start()), "api-open-route", "%s %s" % (m.group(2).upper().replace("DEL", "DELETE").replace("DELETEETE", "DELETE"), path_raw[:50]))
    # Next.js API routes: app/**/route.ts exporting POST/PUT/PATCH/DELETE, pages/api/*
    if re.search(r"(^|/)(app/.*route\.[jt]sx?|pages/api/.+\.[jt]sx?)$", rel):
        for m in re.finditer(r"export\s+(?:async\s+)?(?:function\s+|const\s+)(POST|PUT|PATCH|DELETE)\b", code):
            body = text[m.start():m.start() + 4000]
            if not JS_AUTH_BODY.search(body) and not PUBLIC_PATH.search(rel):
                add(out, rel, _line(text, m.start()), "api-open-route", "%s %s" % (m.group(1), "/" + re.sub(r"^.*?(app|pages)/|/route\.[jt]sx?$|\.[jt]sx?$", "", rel)))
        if "pages/api/" in rel and re.search(r"req\.method\s*===?\s*['\"](POST|PUT|PATCH|DELETE)", text) and not JS_AUTH_BODY.search(text) \
                and not PUBLIC_PATH.search(rel):
            mm = re.search(r"req\.method\s*===?\s*['\"](POST|PUT|PATCH|DELETE)", text)
            add(out, rel, _line(text, mm.start()), "api-open-route", "%s /api/%s" % (mm.group(1), rel.split("pages/api/")[-1].rsplit(".", 1)[0]))
    return out


# =================================================================================================== templates
TEMPLATE_EXT = ("ejs", "hbs", "handlebars", "mustache", "pug", "jade", "njk", "j2", "jinja", "jinja2", "twig", "html", "htm")


def check_template(rel, text, ext):
    """Places where a template prints a value WITHOUT escaping it - visitor text there becomes HTML/script."""
    out = []
    pats = []
    if ext == "ejs" or "<%-" in text:
        pats.append((r"<%-\s*(?!include\b|partial\b|body\b|block\b|-|\s*%>)([^%]{1,80})%>", "<%%- %s %%> prints it as HTML"))
    if ext in ("hbs", "handlebars", "mustache") or "{{{" in text:
        pats.append((r"\{\{\{\s*(?![>#/!])([^}]{1,60})\}\}\}", "{{{%s}}} prints it as HTML"))
    if ext in ("pug", "jade"):
        pats.append((r"!\{([^}]{1,60})\}|\w!=\s*([^\n]{1,60})", "!{%s} prints it as HTML"))
    if ext in ("html", "htm", "njk", "j2", "jinja", "jinja2", "twig"):
        pats.append((r"\{\{\s*([^{}|]{1,60}?)\s*\|\s*safe\s*\}\}", "{{ %s|safe }} prints it as HTML"))
        pats.append((r"\{%-?\s*autoescape\s+(off|false)\s*-?%\}", "{%% autoescape %s %%} switches escaping off"))
    for pat, msg in pats:
        for m in re.finditer(pat, text):
            val = next((g for g in m.groups() if g), "").strip()
            if re.search(r"(?i)csrf|tojson|json_script|\bjson\b|stylesheet|static|svg_icon|icon\b|^ ?include|^ ?body$|^ ?content_for", val):
                continue
            add(out, rel, _line(text, m.start()), "sec-xss", msg % val[:40])
    return out

# =================================================================================================== C
C_SEC_RAND_NAME = re.compile(r"(?i)(?:^|_)(?:token|passw(?:or)?d|pwd|otp|pin|salt|nonce|secret|session(?:_?id)?|sid|csrf|captcha|ticket|"
                             r"(?:secret|private|session|api|enc|aes|crypt|sign|hmac|master|auth)_?key|iv|"
                             r"(?:reset|verify|verification|auth|login|otp|invite|coupon|voucher|confirm)_?(?:code|token|id|link))s?$"
                             r"|(token|password|passwd|otp|salt|nonce|session_?id|captcha)")


def _c_name_like(v):
    """".prop.lockdiscovery.activelock.locktoken.href", "x-auth-token": a name or path, not a secret value."""
    return bool(re.fullmatch(r"[A-Za-z._/:-]+", v) and len(re.findall(r"[._/:-]", v)) >= 2)


def check_c(rel, text):
    """22 - system()/popen() with outside text, 23 - passwords written into C code, 24 - rand() for security codes."""
    out = []
    s = _c_strip(text)
    # 23 - #define API_KEY "..." / const char *password = "..." / .password = "..." / strcmp(pass, "...")
    for m in re.finditer(r'(?m)^[ \t]*#[ \t]*define[ \t]+([A-Za-z_]\w*)[ \t]+(?:L|u8)?"((?:[^"\\\n]|\\.)*)"[ \t]*$', text):
        if _secret_value(m.group(1).lower(), m.group(2)) and not _c_name_like(m.group(2)):
            add(out, rel, _line(text, m.start()), "sec-hardcoded-password", "#define %s \"%s...\"" % (m.group(1), m.group(2)[:3]))
    for m in re.finditer(r'(?<![\w>])\.?([A-Za-z_]\w*)\s*(?:\[\s*\w*\s*\])?\s*=\s*(?:\(\s*[\w\s*]+\)\s*)?(?:L|u8)?"', s):
        q = text.find('"', m.end() - 1)
        lit = re.match(r'"((?:[^"\\\n]|\\.)*)"', text[q:]) if q >= 0 else None
        if lit and _secret_value(m.group(1).lower(), lit.group(1)) and not _c_name_like(lit.group(1)):
            add(out, rel, _line(text, m.start()), "sec-hardcoded-password", "%s = \"%s...\"" % (m.group(1), lit.group(1)[:3]))
    for m in re.finditer(r"(?<![\w.>])(strcmp|strncmp|strcasecmp|memcmp)\s*\(", s):
        args = _c_args(s, m.end() - 1)
        if len(args) < 2:
            continue
        a, b = (s[x:y].strip() for x, y in args[:2])
        la, lb = _c_literal(text, *args[0]), _c_literal(text, *args[1])
        name, lit = (a, lb) if lb is not None else (b, la)
        name = re.sub(r".*(?:->|\.)", "", name)
        if lit is not None and re.fullmatch(r"[A-Za-z_]\w*", name) and _secret_value(name.lower(), lit) and not _c_name_like(lit):
            add(out, rel, _line(text, m.start()), "sec-hardcoded-password", "`%s` is compared with the password \"%s...\" written in the code"
                % (name, lit[:3]))
    for fname, params, b0, b1 in _c_functions(s):
        body = s[b0:b1]
        types, _ = _c_types(params, body)
        pnames = {n for n in re.findall(r"([A-Za-z_]\w*)\s*(?:\[\s*\])?\s*(?=,|$)", params) if n in types and types[n][0] in ("char", "wchar_t")}
        envs = {m.group(1) for m in re.finditer(r"(?<![\w.>])([A-Za-z_]\w*)\s*=\s*(?:\([^()]*\)\s*)?(?:secure_)?getenv\s*\(", body)}
        typed = {m.group(1) for m in re.finditer(r"(?<![\w.>])(?:fgets|gets)\s*\(\s*([A-Za-z_]\w*)", body)}
        typed |= {m.group(1) for m in re.finditer(r"(?<![\w.>])(?:read|recv)\s*\(\s*[^,()]+,\s*([A-Za-z_]\w*)", body)}
        outside = pnames | envs | typed

        def outside_expr(e):
            e = e.strip()
            if re.fullmatch(r"argv\s*\[[^\]]+\]", e) or re.fullmatch(r"(?:secure_)?getenv\s*\(.*\)", e, re.S):
                return e
            m = re.fullmatch(r"(?:\(\s*[\w\s*]+\)\s*)?([A-Za-z_]\w*)", e)
            return m.group(1) if m and m.group(1) in outside else None

        def where(src):
            if src.startswith("argv"):
                return "the command line"
            if "getenv" in src or src in envs:
                return "an environment variable"
            if src in typed:
                return "what the user typed"
            return "the caller (any text)"
        # buffers filled with outside text: snprintf(cmd, n, "... %s", folder) / strcat(cmd, item) / strcpy(cmd, item)
        built = {}
        for m in re.finditer(r"(?<![\w.>])(sprintf|snprintf|strcpy|strcat|strncpy|strncat)\s*\(", body):
            args = _c_args(s, b0 + m.end() - 1)
            if len(args) < 2:
                continue
            dst = s[args[0][0]:args[0][1]].strip()
            srcs = args[1:2] if m.group(1) in ("strcpy", "strcat", "strncpy", "strncat") else args[(2 if m.group(1) == "sprintf" else 3):]
            for x, y in srcs:
                src = outside_expr(s[x:y])
                if src:
                    built.setdefault(dst, src)
        # 22 - system(cmd) / popen(cmd, "r") / execl("/bin/sh", "sh", "-c", cmd, NULL) with that text in it
        for m in re.finditer(r"(?<![\w.>])(system|popen|_popen|execl|execlp)\s*\(", body):
            fn = m.group(1)
            args = _c_args(s, b0 + m.end() - 1)
            if fn in ("execl", "execlp"):
                lits = [_c_literal(text, x, y) for x, y in args]
                if not (len(args) >= 4 and lits[0] and re.search(r"(^|/)(ba|da|z|k)?sh$", lits[0]) and lits[2] == "-c"):
                    continue                     # execlp("tar", "tar", ...): no shell in between, each value stays one argument
                x, y = args[3]
            else:
                if not args:
                    continue
                x, y = args[0]
            if _c_literal(text, x, y) is not None:
                continue
            e = s[x:y].strip()
            src = outside_expr(e) or built.get(e)
            if not src or src in pnames and re.search(r"(?i)(cmd|command|shell|script|prog|exe|line)", src):
                continue                         # run_command(const char *cmd): running the caller's command is the point
            if src in pnames:
                add(out, rel, _line(text, b0 + m.start()), "sec-c-command-from-caller",
                    "`%s(%s)` - the command contains `%s`, passed in by the caller" % (fn, e[:30], src[:30]))
            else:
                add(out, rel, _line(text, b0 + m.start()), "sec-c-command-injection",
                    "`%s(%s)` - the command contains `%s`, which comes from %s" % (fn, e[:30], src[:30], where(src)))
        # 24 - rand() making a token, password, PIN, salt, session id ...
        for m in re.finditer(r"(?<![\w.>])(rand|random|lrand48|mrand48|drand48|rand_r)\s*\(", body):
            pos = b0 + m.start()
            st = max(s.rfind(";", b0, pos), s.rfind("{", b0, pos), s.rfind("}", b0, pos)) + 1
            stmt = s[st:pos]
            lhs = re.search(r"([A-Za-z_][\w.\->]*)\s*(?:\[[^\]]*\])?\s*[-+*/%^|&]?=(?!=)", stmt)
            who = re.sub(r".*(?:->|\.)", "", lhs.group(1)) if lhs else ""
            if (who and C_SEC_RAND_NAME.search(who)) or (not who and re.match(r"\s*return\b", stmt) and C_SEC_RAND_NAME.search(fname)) \
                    or (who and C_SEC_RAND_NAME.search(fname) and not re.search(r"(?i)^(i|j|k|n|idx|index|tmp|r)$", who)):
                add(out, rel, _line(text, pos), "sec-c-insecure-random", "`%s` made with %s()" % (who or fname + "()", m.group(1)))
                break
    return out


# =================================================================================================== run
def check(root):
    project = dedupe.Project(root)
    found, n = [], 0
    next_mw = ""
    for cand in ("middleware.ts", "middleware.js", "src/middleware.ts", "src/middleware.js"):
        if cand in project.files:
            try:
                next_mw = (project.root / cand).read_text(encoding="utf-8")
            except OSError:
                pass
    for rel, size in project.files.items():
        if size > MAX_SIZE:
            continue
        ext = rel.rsplit(".", 1)[-1].lower() if "." in rel else ""
        base = posixpath.basename(rel)
        textual = ext in ("py", "js", "mjs", "cjs", "jsx", "ts", "tsx", "vue", "svelte", "json", "yml", "yaml", "toml", "ini", "cfg", "c", "h",
                          "conf", "env", "properties", "xml", "sh", "ps1", "rb", "php", "go", "java", "kt", "cs", "swift", "dart", "tf",
                          "html", "md", "txt") + TEMPLATE_EXT or base.startswith(".env") or base in ("Dockerfile", "docker-compose.yml")
        if not textual:
            continue
        try:
            text = (project.root / rel).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        n += 1
        test = is_test(rel)
        try:
            if not test:
                found += check_secrets(rel, text)
            found += check_env_file(rel, text, project.root)
            if test or rel.endswith((".min.js", ".d.ts")):
                continue
            if ext == "py":
                found += check_python(rel, text)
            elif ext in ("c", "h") and not C_TEST_FILE.search(rel):
                found += check_c(rel, text)
            elif ext in TEMPLATE_EXT:
                found += check_template(rel, text, ext)
            elif ext in ("js", "mjs", "cjs", "jsx", "ts", "tsx", "vue", "svelte"):
                fs = check_js(rel, text)
                if next_mw and AUTH_WORDS.search(next_mw):
                    fs = [f for f in fs if f["kind"] != "api-open-route" or not re.search(r"(^|/)(app|pages)/", rel)]
                found += fs
        except Exception as e:                      # one odd file must never stop the whole check
            print("  (skipped %s: %s)" % (rel, type(e).__name__))
            continue
    keyed = {(f["file"], f["line"]) for f in found if f["kind"] == "sec-secret-key"}
    found = [f for f in found if not (f["kind"] == "sec-hardcoded-password" and (f["file"], f["line"]) in keyed)]
    uniq, seen = [], set()
    for f in sorted(found, key=lambda f: (f["file"], f["line"], f["kind"])):
        k = (f["file"], f["line"], f["kind"])
        if k not in seen:
            seen.add(k)
            uniq.append(f)
    return n, uniq


def main():
    ap = argparse.ArgumentParser(description="Arachnid security hunter (looks only)")
    ap.add_argument("root", nargs="?", default=str(HERE.parent))
    ap.add_argument("--out", default=str(HERE / "reports" / "security-report.json"))
    ap.add_argument("--rules", action="store_true")
    a = ap.parse_args()
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    if a.rules:
        for k, (pile, title, why, todo) in RULES.items():
            print("%-24s [%s] %s\n%26s%s\n" % (k, pile, title, "", why))
        return 0
    print("Arachnid security hunter - looking at:", Path(a.root).resolve())
    n, found = check(a.root)
    ledger.reset("security")
    for f in found:
        pile, title, why, todo = RULES[f["kind"]]
        level = "alarm" if f["alarm"] or pile == "alarm" else pile
        what = title + (": " + f["detail"] if f["detail"] else "")
        print("\n  %s  line %d   [%s]  %s" % (f["file"], f["line"], level.upper(), f["kind"]))
        print("     %s" % what)
        if level == "alarm":
            why = why + " - and here the value comes straight from the visitor" if f["alarm"] and pile != "alarm" else why
        ledger.record("security", "idea" if level == "idea" else "found", {"alarm": "critical", "decision": "warning", "idea": "info"}[level],
                      f["file"], f["line"], what, why, todo, f["kind"])
    al = sum(1 for f in found if f["alarm"] or RULES[f["kind"]][0] == "alarm")
    print("\n---------------- Summary ----------------")
    print("Files read: %d    Security findings: %d   (alarms %d)" % (n, len(found), al))
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps({"root": str(Path(a.root).resolve()), "findings": found}, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
