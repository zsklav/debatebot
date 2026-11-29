"""Code proof: look for each resume claim in the candidate's public GitHub repository.

Matching is exact text search, not a model: a claim's key terms (such as "redis" or
"pytest") are searched in the repository's README, config and source files, and the
matching line is returned with its file and line number. Every line shown exists in the
repository. A match shows the term is used in the code, not who wrote it or how well.
"""

import io
import ipaddress
import re
import zipfile
import socket
from urllib.parse import urlsplit

import httpx

REPO = re.compile(r"https?://(?:www\.)?github\.com/([A-Za-z0-9-]{1,39})/([A-Za-z0-9._-]{1,100}?)(?:\.git)?(?=[/#?\s)\]]|$)")
LINK = re.compile(r"https?://[^\s)\]>\"']+")
CODE = re.compile(r"\.(py|js|jsx|ts|tsx|java|go|rb|rs|kt|cs|php|sql|toml|ya?ml|json|cfg|ini|txt|md)$|(^|/)Dockerfile$", re.I)
SKIP = re.compile(r"(^|/)(node_modules|vendor|dist|build|\.git|venv|\.venv|__pycache__|site-packages)/|package-lock\.json$|\.min\.js$", re.I)
GENERIC = {
    "built", "build", "designed", "developed", "implemented", "led", "wrote", "created", "optimized", "optimised",
    "reduced", "improved", "deployed", "managed", "handled", "integrated", "automated", "migrated", "trained",
    "analyzed", "analysed", "architected", "launched", "scaled", "tested", "maintained", "refactored", "configured",
    "engineered", "owned", "mentored", "with", "from", "that", "this", "using", "for", "and", "the", "into", "over",
    "layer", "service", "services", "system", "systems", "product", "products", "team", "engineers", "time", "page",
    "load", "cut", "lookups", "lookup", "writes", "suites", "suite", "checkout", "orders", "users", "data", "api",
    "apis", "app", "application", "feature", "features", "project", "based", "across", "end", "real", "large",
}
MAX_FILES, MAX_FILE_BYTES, MAX_ARCHIVE_BYTES, TIMEOUT = 400, 60_000, 25_000_000, 15


def find_links(text):
    """GitHub repositories and other web links mentioned in the resume, de-duplicated, in order."""
    repos = list(dict.fromkeys(f"{owner}/{name}" for owner, name in REPO.findall(text)))
    others = [url.rstrip(".,;") for url in dict.fromkeys(LINK.findall(text)) if "github.com" not in url.lower()]
    return repos[:3], others[:3]


def repo_name(url):
    match = REPO.match(url.strip() + " ")
    if not match:
        raise ValueError("Use a link like https://github.com/owner/repository")
    return f"{match.group(1)}/{match.group(2)}"


def key_terms(claim):
    """Words in a claim that could appear in code: tool and technology names, not verbs or filler."""
    words = re.findall(r"[A-Za-z][A-Za-z0-9+#.\-]{2,}", claim)
    return list(dict.fromkeys(w.lower().rstrip(".") for w in words if w.lower().rstrip(".") not in GENERIC and not w.isdigit()))


def fetch_repo(name, client=None):
    """Repository metadata (one GitHub API call) and its small text files (one zip download)."""
    owns = client is None
    client = client or httpx.Client(timeout=TIMEOUT, follow_redirects=False, headers={"Accept": "application/vnd.github+json"})
    try:
        meta = client.get(f"https://api.github.com/repos/{name}")
        if meta.status_code == 404:
            raise ValueError(f"Repository not found: {name}")
        if meta.status_code in (403, 429):
            raise ValueError("GitHub rate limit reached. Try again later")
        meta.raise_for_status()
        info = meta.json()
        branch = info.get("default_branch") or "main"
        # One download of the whole branch as a zip, instead of one request per file.
        archive = bytearray()
        with client.stream("GET", f"https://codeload.github.com/{name}/zip/refs/heads/{branch}") as response:
            response.raise_for_status()
            for chunk in response.iter_bytes():
                archive.extend(chunk)
                if len(archive) > MAX_ARCHIVE_BYTES:
                    raise ValueError(f"{name} is too large to scan (over 25 MB)")
        files = {}
        with zipfile.ZipFile(io.BytesIO(bytes(archive))) as bundle:
            for item in bundle.infolist():
                path = item.filename.split("/", 1)[-1]  # Drop the "repo-branch/" folder GitHub adds.
                if item.is_dir() or not CODE.search(path) or SKIP.search(path) or item.file_size > MAX_FILE_BYTES:
                    continue
                files[path] = bundle.read(item).decode("utf-8", errors="replace")
                if len(files) == MAX_FILES:
                    break
        return {"name": name, "fork": bool(info.get("fork")), "language": info.get("language"),
                "pushed_at": info.get("pushed_at"), "files_scanned": len(files)}, files
    except httpx.HTTPError:
        raise ValueError(f"Could not read {name} from GitHub")
    finally:
        if owns:
            client.close()


def match_claims(claims, files):
    """For each claim, the best matching line: code files beat the README, more key terms beat fewer."""
    results = []
    for claim in claims:
        terms = key_terms(claim)
        best = None
        for path, text in files.items():
            # Documentation (README, docs, plans) describes intent; only source and config files count as code.
            readme = bool(re.search(r"readme|(^|/)docs?/|\.(md|rst)$", path, re.I)) or (
                path.lower().endswith(".txt") and "requirements" not in path.lower())
            for number, line in enumerate(text.splitlines(), 1):
                lower = line.lower()
                hits = [t for t in terms if re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", lower)]
                if hits:
                    rank = (not readme, len(hits))
                    if best is None or rank > best[0]:
                        best = (rank, path, number, line.strip()[:200], hits)
        if best is None:
            results.append({"claim": claim, "status": "not_found", "terms": terms})
        else:
            (in_code, count), path, number, line, hits = best
            # One shared word ("cache") is weak: in_code needs at least half the claim's key terms on one line.
            strong = count >= max(1, -(-len(terms) // 2))
            status = ("in_code" if strong else "partial") if in_code else "readme_only"
            results.append({"claim": claim, "status": status, "file": path, "line_number": number,
                            "line": line, "terms": hits, "of": len(terms)})
    return results


def _public(host):
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(host, 443)}
    except socket.gaierror:
        return False
    return bool(addresses) and all(ipaddress.ip_address(a).is_global for a in addresses)


def check_link(url, client=None):
    """Does a public https link open? Private and local addresses are refused, so the server cannot be used to probe them."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        return {"url": url, "ok": False, "detail": "only https links are checked"}
    if not _public(parts.hostname):
        return {"url": url, "ok": False, "detail": "not a public address"}
    owns = client is None
    client = client or httpx.Client(timeout=TIMEOUT, follow_redirects=False)
    try:
        response = client.get(url, headers={"User-Agent": "ReviewCouncil-link-check"})
        ok = response.status_code < 400
        return {"url": url, "ok": ok, "status": response.status_code,
                "detail": "opens" if ok else f"returned {response.status_code}"}
    except httpx.HTTPError:
        return {"url": url, "ok": False, "detail": "did not respond"}
    finally:
        if owns:
            client.close()
