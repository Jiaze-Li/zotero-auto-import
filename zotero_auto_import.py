#!/usr/bin/env python3
"""
Lightweight Downloads -> Zotero auto-importer with TimeWeaver-style Review dialog.

Rules:
- Only touches PDFs in ~/Downloads that contain a valid PUBLISHED (non-preprint) DOI.
- AI (`claude` / `codex` / `gemini` / `ollama`) is called ONLY to pick the target Zotero
  collection (plus clean title + 1-sentence reason for display).
- Before importing or moving anything to Trash, opens the native SwiftUI Review dialog
  (matching TimeWeaver's AutoReviewWindowView).
- Accepted items are imported directly into the target collection via the local Zotero
  plugin (100% local, no cloud sync, triggers native Zotero auto metadata recognition).
- Ignored items are remembered in ignored.json and left untouched in Downloads.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

# ---------------- Configuration ----------------
SCRIPT_DIR = Path(__file__).resolve().parent
DOWNLOADS_DIR = Path(os.environ.get("DOWNLOADS_DIR", Path.home() / "Downloads"))
ZOTERO_DATA_DIR = Path(os.environ.get("ZOTERO_DATA_DIR", Path.home() / "Zotero"))
REVIEW_BINARY = SCRIPT_DIR / "build" / "ZoteroReviewDialog"
LOCAL_PLUGIN_HOST = "127.0.0.1"
LOCAL_PLUGIN_PORT = 23119
LOCAL_PLUGIN_PATH = "/zotero-auto-import/import"

DEFAULT_AGENT = os.environ.get("ZOTERO_CLI_AGENT", "auto")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "llama3.1")

STATE_DIR = Path.home() / ".local" / "state"
SEEN_FILE = STATE_DIR / "zotero_auto_import_seen.json"
IGNORED_FILE = STATE_DIR / "zotero_auto_import_ignored.json"
DIALOG_FAILED_FILE = STATE_DIR / "zotero_auto_import_dialog_failed"
TOKEN_FILE = STATE_DIR / "zotero_auto_import_token"
LOG_FILE = STATE_DIR / "zotero_auto_import.log"

DOI_REGEX = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b")
PREPRINT_DOI_PREFIXES = (
    "10.48550/",      # arXiv
    "10.1101/",       # bioRxiv / medRxiv
    "10.21203/",      # Research Square
    "10.26434/",      # ChemRxiv
    "10.31219/",      # OSF Preprints
    "10.2139/ssrn",   # SSRN
    "10.20944/",      # Preprints.org
)
# -----------------------------------------------


def log(msg: str) -> None:
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{timestamp}] {msg}"
    print(line)
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def notify(title: str, subtitle: str, message: str) -> None:
    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")

    script = (
        f'display notification "{esc(message)}" '
        f'with title "{esc(title)}" '
        f'subtitle "{esc(subtitle)}"'
    )
    try:
        subprocess.run(["osascript", "-e", script], check=False, timeout=5)
    except (FileNotFoundError, subprocess.SubprocessError):
        pass


def ensure_token() -> str:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    if TOKEN_FILE.exists():
        tok = TOKEN_FILE.read_text(encoding="utf-8").strip()
        if tok:
            return tok
    tok = secrets.token_hex(24)
    TOKEN_FILE.write_text(tok, encoding="utf-8")
    try:
        os.chmod(TOKEN_FILE, 0o600)
    except OSError:
        pass
    return tok


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_hash_set(path: Path) -> set[str]:
    if not path.exists():
        return set()
    try:
        return set(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError):
        return set()


def save_hash_set(path: Path, hashes: set[str]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(sorted(hashes), indent=2), encoding="utf-8")
    except OSError:
        pass


def extract_pdf_text_and_meta(pdf_path: Path, max_chars: int = 3500) -> tuple[str, str]:
    body_text = ""
    meta_parts: list[str] = []

    if shutil.which("pdftotext"):
        try:
            res = subprocess.run(
                ["pdftotext", "-f", "1", "-l", "2", str(pdf_path), "-"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                body_text = re.sub(r"\s+", " ", res.stdout.strip())
        except subprocess.SubprocessError:
            pass

    try:
        from pypdf import PdfReader  # type: ignore

        reader = PdfReader(str(pdf_path))
        if reader.metadata:
            for key, val in reader.metadata.items():
                if val:
                    meta_parts.append(f"{key}: {val}")
        if not body_text:
            chunks = [(page.extract_text() or "") for page in reader.pages[:2]]
            body_text = re.sub(r"\s+", " ", " ".join(chunks)).strip()
    except Exception:
        pass

    try:
        res = subprocess.run(
            [
                "mdls",
                "-name", "kMDItemTitle",
                "-name", "kMDItemAuthors",
                "-name", "kMDItemSubject",
                "-name", "kMDItemKeywords",
                str(pdf_path),
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            meta_parts.append(res.stdout.strip())
    except subprocess.SubprocessError:
        pass

    return body_text[:max_chars], "\n".join(meta_parts)


def extract_published_doi(body_text: str, meta_text: str) -> str | None:
    for source in (meta_text, body_text):
        for match in DOI_REGEX.finditer(source):
            doi = match.group(1).rstrip(".,;)]}>\"'")
            if any(doi.lower().startswith(p) for p in PREPRINT_DOI_PREFIXES) or "(issn)" in doi.lower():
                continue
            return doi
    return None


def fetch_collections_from_sqlite() -> list[dict[str, str]]:
    db_path = ZOTERO_DATA_DIR / "zotero.sqlite"
    if not db_path.exists():
        return []
    with tempfile.TemporaryDirectory() as tmp:
        tmp_db = Path(tmp) / "zotero.sqlite"
        shutil.copy2(db_path, tmp_db)
        for suffix in ("-wal", "-shm"):
            sidecar = db_path.with_name(db_path.name + suffix)
            if sidecar.exists():
                shutil.copy2(sidecar, tmp_db.with_name(tmp_db.name + suffix))
        conn = sqlite3.connect(f"file:{tmp_db}?mode=ro", uri=True)
        try:
            rows = conn.execute(
                """
                SELECT c.key, c.collectionName, p.key
                FROM collections c
                LEFT JOIN collections p ON c.parentCollectionID = p.collectionID
                """
            ).fetchall()
        finally:
            conn.close()

    by_key = {k: {"key": k, "name": name, "parent": parent} for k, name, parent in rows}
    cache: dict[str, str] = {}

    def resolve(key: str, seen: set[str]) -> str:
        if key in cache:
            return cache[key]
        if key in seen or key not in by_key:
            return ""
        seen.add(key)
        node = by_key[key]
        parent = node["parent"]
        path = f"{resolve(parent, seen)} / {node['name']}" if parent else node["name"]
        cache[key] = path
        return path

    out = [{"key": k, "path": resolve(k, set()), "name": v["name"]} for k, v in by_key.items()]
    out.sort(key=lambda x: x["path"].lower())
    return out


def detect_cli_agent(requested: str) -> str | None:
    if requested != "auto":
        return requested if shutil.which(requested) else None
    for candidate in ("claude", "codex", "gemini", "ollama"):
        if shutil.which(candidate):
            return candidate
    return None


def parse_json_object(raw: str) -> dict[str, Any]:
    raw = raw.strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{[\s\S]*\}", raw)
    if not match:
        raise ValueError(f"No JSON found in CLI agent output: {raw[:200]}")
    return json.loads(match.group(0))


def classify_with_agent(
    agent: str,
    pdf_path: Path,
    doi: str,
    preview_text: str,
    collections: list[dict[str, str]],
) -> dict[str, Any]:
    col_lines = "\n".join(f'- key="{c["key"]}" | path="{c["path"]}"' for c in collections)
    if not col_lines:
        col_lines = '(No existing collections found; set collection_key to "" and collection_path to "My Library")'

    prompt = f"""You are choosing the best Zotero collection for a published academic paper (DOI already verified).
Use an exact `key` and `path` from the list below. If none fits well, set collection_key to "" and collection_path to "My Library".

Filename: {pdf_path.name}
DOI: {doi}
First-pages preview:
{preview_text if preview_text else "(text preview unavailable)"}

Available Zotero collections:
{col_lines}

Respond ONLY with a single JSON object (no markdown fences, no extra text):
{{"title": "paper title", "collection_key": "...", "collection_path": "...", "reason": "brief 1-sentence reason"}}
"""

    if agent == "claude":
        cmd = ["claude", "-p", prompt]
    elif agent == "codex":
        cmd = ["codex", "exec", prompt]
    elif agent == "gemini":
        cmd = ["gemini", "-p", prompt]
    elif agent == "ollama":
        cmd = ["ollama", "run", OLLAMA_MODEL, prompt]
    else:
        raise ValueError(f"Unsupported CLI agent: {agent}")

    res = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"{agent} exited {res.returncode}: {res.stderr.strip()[:300]}")
    return parse_json_object(res.stdout)


def import_via_local_plugin(pdf_path: Path, title: str, doi: str, collection_key: str) -> dict[str, Any]:
    token = ensure_token()
    endpoint = f"http://{LOCAL_PLUGIN_HOST}:{LOCAL_PLUGIN_PORT}{LOCAL_PLUGIN_PATH}"
    body = json.dumps(
        {
            "pdf_path": str(pdf_path),
            "title": title,
            "doi": doi,
            "collection_key": collection_key,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-Auto-Import-Token": token,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def wait_for_local_storage_ingest(pdf_size: int, before_files: set[str], timeout_s: int = 30) -> bool:
    storage_dir = ZOTERO_DATA_DIR / "storage"
    if not storage_dir.exists():
        time.sleep(3)
        return True
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        for p in storage_dir.glob("*/*.pdf"):
            if str(p) not in before_files:
                try:
                    if p.stat().st_size == pdf_size:
                        return True
                except OSError:
                    continue
        time.sleep(1.0)
    return False


def import_via_open_app(pdf_path: Path) -> bool:
    storage_dir = ZOTERO_DATA_DIR / "storage"
    before = {str(p) for p in storage_dir.glob("*/*.pdf")} if storage_dir.exists() else set()
    subprocess.run(["open", "-a", "Zotero", str(pdf_path)], check=True)
    return wait_for_local_storage_ingest(pdf_path.stat().st_size, before, timeout_s=30)


def cleanup_pdf(pdf_path: Path, permanent_delete: bool, archive_dir: Path | None) -> str:
    if archive_dir:
        archive_dir.mkdir(parents=True, exist_ok=True)
        dest = archive_dir / pdf_path.name
        if dest.exists():
            dest = archive_dir / f"{pdf_path.stem}_{int(time.time())}{pdf_path.suffix}"
        shutil.move(str(pdf_path), str(dest))
        return f"archived to {dest}"

    if permanent_delete:
        pdf_path.unlink()
        return "deleted"

    trash_dir = Path.home() / ".Trash"
    trash_dir.mkdir(exist_ok=True)
    dest = trash_dir / pdf_path.name
    if dest.exists():
        dest = trash_dir / f"{pdf_path.stem}_{int(time.time())}{pdf_path.suffix}"
    shutil.move(str(pdf_path), str(dest))
    return "moved to Trash"


def review_binary_version() -> str:
    try:
        return str(REVIEW_BINARY.stat().st_mtime_ns)
    except OSError:
        return ""


def review_dialog_is_broken() -> bool:
    """True if the installed dialog already failed; rebuilding it clears this."""
    try:
        return DIALOG_FAILED_FILE.read_text(encoding="utf-8") == review_binary_version() != ""
    except OSError:
        return False


def report_dialog_failure(detail: str) -> None:
    log(f"ERROR: Review dialog failed ({detail}); paused until it is rebuilt.")
    try:
        DIALOG_FAILED_FILE.write_text(review_binary_version(), encoding="utf-8")
    except OSError:
        pass
    notify("Zotero 审核窗口打不开", "已暂停自动导入，原文件未动", "重新运行 install_background_check.sh 后恢复。")


def run_review_dialog(
    items: list[dict[str, str]], collections: list[dict[str, str]], mode_label: str
) -> tuple[set[str], set[str], dict[str, str]]:
    """Return accepted ids, ignored ids and the collection key chosen for each accepted id."""
    if not REVIEW_BINARY.exists():
        log("Review dialog binary not found; falling back to osascript confirm.")
        lines = "\n".join(f"• {it['title']} → {it['collectionPath']} ({it['doi']})" for it in items)
        script = (
            f'display dialog "{lines.replace(chr(34), chr(39))}" '
            f'with title "Review Zotero Paper Imports" '
            f'buttons {{"Ignore All", "Accept All"}} default button "Accept All"'
        )
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, check=False)
        all_ids = {it["id"] for it in items}
        if res.returncode == 0 and "Accept All" in res.stdout:
            return all_ids, set(), {}
        return set(), all_ids, {}

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tmp:
        json.dump(
            {
                "items": items,
                "collections": [{"key": c["key"], "path": c["path"]} for c in collections],
                "modeLabel": mode_label,
            },
            tmp,
        )
        tmp_path = tmp.name

    try:
        res = subprocess.run([str(REVIEW_BINARY), tmp_path], capture_output=True, text=True, check=False)
        if res.returncode in (-signal.SIGTERM, -signal.SIGKILL):  # e.g. logging out
            return set(), set(), {}
        try:
            if res.returncode != 0:
                raise ValueError(f"exit code {res.returncode}")
            parsed = json.loads(res.stdout)
            return (
                set(parsed["acceptedIds"]),
                set(parsed["ignoredIds"]),
                dict(parsed.get("collectionKeys", {})),
            )
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            report_dialog_failure(f"{type(exc).__name__}: {exc}")
            return set(), set(), {}
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Auto-import published PDFs (with a non-preprint DOI) from Downloads to Zotero."
    )
    parser.add_argument("--dry-run", action="store_true", help="Classify and log without dialog or importing.")
    parser.add_argument("--no-review", action="store_true", help="Skip the Review dialog and accept all matched papers.")
    parser.add_argument("--agent", default=DEFAULT_AGENT, help="auto | claude | codex | gemini | ollama")
    parser.add_argument("--delete", action="store_true", help="Permanently delete instead of moving to Trash.")
    parser.add_argument("--archive-dir", type=Path, default=None, help="Archive processed PDFs here instead of Trash.")
    parser.add_argument("--ignore-seen", action="store_true", help="Re-process previously seen/ignored files.")
    args = parser.parse_args()

    pdfs = sorted(p for p in DOWNLOADS_DIR.glob("*.pdf") if p.is_file() and not p.name.startswith((".", "~$")))
    if not pdfs:
        return 0

    seen_hashes = set() if args.ignore_seen else load_hash_set(SEEN_FILE)
    ignored_hashes = set() if args.ignore_seen else load_hash_set(IGNORED_FILE)

    # Step 1: Deterministic published-DOI filter (no AI involved).
    candidates: list[tuple[Path, str, str, str]] = []
    for pdf in pdfs:
        digest = file_sha256(pdf)
        if digest in seen_hashes or digest in ignored_hashes:
            continue
        body_text, meta_text = extract_pdf_text_and_meta(pdf)
        doi = extract_published_doi(body_text, meta_text)
        if not doi:
            log(f"Leave untouched (no published DOI): {pdf.name}")
            continue
        candidates.append((pdf, digest, doi, body_text))

    if not candidates:
        return 0

    if not (args.dry_run or args.no_review) and review_dialog_is_broken():
        print("Review dialog failed earlier; run install_background_check.sh to rebuild it.")
        return 1

    agent = detect_cli_agent(args.agent)
    if not agent:
        log(f"ERROR: No CLI agent found (requested: {args.agent}).")
        notify("Zotero Auto-Import", "未找到 CLI agent", "请检查 PATH 或使用 --agent 指定。")
        return 1

    collections = fetch_collections_from_sqlite()
    log(f"Found {len(candidates)} published paper(s); agent={agent}; Zotero collections={len(collections)}.")

    # Step 2: AI ONLY decides the collection (+ clean title & 1-sentence reason).
    proposals: list[dict[str, Any]] = []
    for pdf, digest, doi, body_text in candidates:
        try:
            decision = classify_with_agent(agent, pdf, doi, body_text, collections)
            title = str(decision.get("title") or pdf.stem).strip()
            col_key = str(decision.get("collection_key") or "").strip()
            col_path = str(decision.get("collection_path") or "My Library").strip()
            reason = str(decision.get("reason") or "").strip()
            log(f"Match: {pdf.name} | DOI={doi} -> [{col_path}] (key={col_key or 'none'}) | {reason}")
            proposals.append(
                {
                    "pdf": pdf,
                    "id": digest,
                    "filename": pdf.name,
                    "title": title,
                    "doi": doi,
                    "collectionKey": col_key,
                    "collectionPath": col_path,
                    "reason": reason,
                }
            )
        except Exception as exc:
            log(f"ERROR classifying {pdf.name}: {exc}")

    if not proposals or args.dry_run:
        return 0

    # Step 3: TimeWeaver-style Review dialog before any import or Trash move.
    if args.no_review:
        accepted_ids = {p["id"] for p in proposals}
        newly_ignored: set[str] = set()
    else:
        review_items = [
            {k: p[k] for k in ("id", "filename", "title", "doi", "collectionKey", "collectionPath", "reason")}
            for p in proposals
        ]
        accepted_ids, newly_ignored, chosen = run_review_dialog(review_items, collections, f"Classified by {agent}")
        paths = {c["key"]: c["path"] for c in collections}
        for p in proposals:
            key = chosen.get(p["id"], p["collectionKey"])
            if key != p["collectionKey"]:
                p["collectionKey"], p["collectionPath"] = key, paths.get(key, "My Library")
                log(f"Collection changed in review: {p['filename']} -> [{p['collectionPath']}]")

    if newly_ignored:
        ignored_hashes.update(newly_ignored)
        save_hash_set(IGNORED_FILE, ignored_hashes)
        log(f"Ignored {len(newly_ignored)} paper(s); originals left untouched in Downloads.")

    if not accepted_ids:
        return 0

    # Step 4: Import accepted items (prefer local Zotero plugin; fallback to open -a Zotero).
    summary: list[str] = []
    for p in proposals:
        if p["id"] not in accepted_ids:
            continue
        pdf: Path = p["pdf"]
        used_plugin = False
        try:
            try:
                res = import_via_local_plugin(pdf, p["title"], p["doi"], p["collectionKey"])
                if not res.get("ok"):
                    raise RuntimeError(res.get("error", "plugin returned ok=false"))
                used_plugin = True
                ingested = True
                mode = f"plugin -> {res.get('collection', p['collectionPath'])}"
            except (urllib.error.URLError, TimeoutError, RuntimeError) as pe:
                log(f"Local plugin unavailable ({pe}); falling back to open -a Zotero.")
                ingested = import_via_open_app(pdf)
                mode = "open -a Zotero"

            if not ingested:
                log(f"WARNING: Timed out waiting for Zotero ingest for {pdf.name}; keeping original PDF.")
                notify("Zotero 导入未确认", pdf.name, "未检测到 Zotero 入库，原文件已保留。")
                continue

            cleanup_status = cleanup_pdf(pdf, args.delete, args.archive_dir)
            seen_hashes.add(p["id"])
            summary.append(f"{p['title'][:30]} → {p['collectionPath']}")
            log(f"Imported ({mode}) and {cleanup_status}: {pdf.name}")

            subtitle = p["collectionPath"] if used_plugin else f"建议文件夹: {p['collectionPath']}"
            notify("已导入 Zotero", subtitle, f"{p['title'][:70]} [{p['doi']}]")
        except Exception as exc:
            log(f"ERROR importing {pdf.name}: {exc}")
            notify("Zotero 导入失败", pdf.name, str(exc)[:100])

    save_hash_set(SEEN_FILE, seen_hashes)
    if len(summary) > 1:
        notify("Zotero 批量完成", f"共导入 {len(summary)} 篇", "; ".join(summary)[:160])

    return 0


if __name__ == "__main__":
    sys.exit(main())
