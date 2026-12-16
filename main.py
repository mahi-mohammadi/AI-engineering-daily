"""Daily curator. Live publication requires --publish."""
import argparse
import json
import logging
import os
import random
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from itertools import zip_longest

import requests

ROOT = Path(__file__).resolve().parent
CFG = json.loads((ROOT / "config.json").read_text())
TOPICS = json.loads((ROOT / "topics.json").read_text())
LOG = logging.getLogger("curator")
ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
HASHTAG = re.compile(r"^#[A-Za-z0-9_]{1,40}$")
REPO_LINK = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)(?=[/\s?#),]|$)")
YT = "https://www.googleapis.com/youtube/v3/"
SPENT = 0.0


def utcnow():
    return datetime.now(timezone.utc)


def today():
    return utcnow().astimezone(ZoneInfo("Europe/Berlin")).date().isoformat()


def duration_seconds(value):
    m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", value)
    if not m:
        return 0
    d, h, minute, s = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + minute * 60 + s


def round_robin(groups, limit=None):
    seen = set()
    result = []
    for row in zip_longest(*groups):
        for value in row:
            if value is not None and value not in seen:
                seen.add(value)
                result.append(value)
                if limit is not None and len(result) >= limit:
                    return result
    return result


def require_env(name):
    value = os.getenv(name)
    if not value:
        raise RuntimeError("Missing environment variable: " + name)
    return value


def youtube(endpoint, params):
    r = requests.get(YT + endpoint, params={**params, "key": require_env("YOUTUBE_API_KEY")}, timeout=25)
    r.raise_for_status()
    return r.json()["items"]


def search(query, order, now):
    days = CFG["recent_search_days"] if order == "date" else CFG["max_age_days"]
    return [
        item["id"]["videoId"]
        for item in youtube("search", {
            "part": "snippet", "q": query, "type": "video", "order": order,
            "publishedAfter": (now - timedelta(days=days)).isoformat(),
            "maxResults": CFG["results_per_search"], "relevanceLanguage": "en"
        })
        if ID.fullmatch(item.get("id", {}).get("videoId", ""))
    ]


def candidate(item, now, known):
    vid = item.get("id", "")
    if not ID.fullmatch(vid) or vid in known:
        return None
    sn = item.get("snippet", {})
    st = item.get("status", {})
    if st.get("privacyStatus") != "public" or st.get("uploadStatus", "processed") != "processed":
        return None
    if sn.get("liveBroadcastContent") in ("live", "upcoming"):
        return None
    try:
        date = datetime.fromisoformat(sn["publishedAt"].replace("Z", "+00:00"))
        seconds = duration_seconds(item.get("contentDetails", {}).get("duration", ""))
    except (ValueError, KeyError, TypeError):
        return None
    if not (now - timedelta(days=CFG["max_age_days"]) <= date <= now):
        return None
    if seconds < CFG["min_duration_minutes"] * 60:
        return None
    lang = sn.get("defaultAudioLanguage") or sn.get("defaultLanguage") or ""
    if lang and not lang.lower().startswith("en"):
        return None
    return {"id": vid, "title": sn.get("title", "")[:300],
            "channel": sn.get("channelTitle", "")[:200],
            "published": date.date().isoformat(), "seconds": seconds,
            "language_hint": lang, "description": sn.get("description", "")[:5000]}


def discover(known):
    now = utcnow()
    groups = []
    for topic in random.sample(list(TOPICS), CFG["topics_per_day"]):
        query = random.choice(TOPICS[topic])
        for order in ("relevance", "viewCount", "date"):
            try:
                groups.append(search(query, order, now))
            except (requests.RequestException, ValueError, KeyError):
                LOG.warning("YouTube search failed (%s, %s)", topic, order)
    ids = round_robin(groups)
    eligible = {}
    for start in range(0, len(ids), 50):
        try:
            batch = youtube("videos", {"part": "snippet,contentDetails,status", "id": ",".join(ids[start:start+50])})
            for item in batch:
                c = candidate(item, now, known)
                if c:
                    eligible[c["id"]] = c
        except (requests.RequestException, ValueError, KeyError):
            LOG.warning("YouTube metadata batch failed")
    ordered = [eligible[i] for i in ids if i in eligible][:CFG["max_candidates"]]
    LOG.info("Discovery: %d unique results, %d eligible, %d candidates", len(ids), len(eligible), len(ordered))
    return ordered


def object_schema(properties):
    return {"type": "object", "properties": properties,
            "required": list(properties), "additionalProperties": False}


STRING = {"type": "string"}
RESEARCH = object_schema({"shortlist": {"type": "array", "items":
    object_schema({"id": STRING, "reason": STRING})}})
EDITOR = object_schema({"decision": {"type": "string", "enum": ["publish", "skip"]},
                        "id": STRING, "recommendation": STRING,
                        "hashtags": {"type": "array", "items": STRING}})


def compact(c):
    return {**c, "description": c["description"][:CFG["description_chars"]]}


def ask(stage, schema, payload):
    global SPENT
    instructions = (ROOT / "prompts" / (stage + ".txt")).read_text()
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    # UTF-8 bytes conservatively proxy text tokens; prices are configurable estimates.
    size = len((instructions + data + json.dumps(schema)).encode("utf-8")) + 1000
    estimated = (size * CFG["input_price_per_million"] +
                 CFG["max_output_tokens"] * CFG["output_price_per_million"]) / 1e6
    reserve = 0.003 if stage == "researcher" else 0
    if SPENT + estimated + reserve > CFG["daily_estimated_budget_usd"]:
        LOG.warning("%s input exceeds conservative budget; skipping", stage)
        return None
    response = requests.post("https://api.openai.com/v1/responses",
        headers={"Authorization": "Bearer " + require_env("OPENAI_API_KEY")},
        json={"model": CFG["model"],
              "service_tier": "default",
              "reasoning": {"effort": CFG["reasoning"]},
              "instructions": instructions, "input": data, "store": False,
              "max_output_tokens": CFG["max_output_tokens"],
              "text": {"format": {"type": "json_schema", "name": stage,
                                  "strict": True, "schema": schema}}}, timeout=180)
    response.raise_for_status()
    body = response.json()
    usage = body.get("usage") or {}
    cost = (usage.get("input_tokens", 0) * CFG["input_price_per_million"] +
            usage.get("output_tokens", 0) * CFG["output_price_per_million"]) / 1e6
    SPENT += cost
    LOG.info("%s model=%s input=%s output=%s estimated_cost=$%.5f",
             stage, body.get("model"), usage.get("input_tokens"), usage.get("output_tokens"), cost)
    if body.get("status") != "completed":
        return None
    texts = [part["text"] for item in body.get("output", [])
             if item.get("type") == "message" for part in item.get("content", [])
             if part.get("type") == "output_text"]
    if not texts:
        return None
    return json.loads("".join(texts))


def enrich(c):
    result = compact(c)
    match = REPO_LINK.search(c["description"])
    if match:
        owner, repo = match.groups()
        repo = repo.removesuffix(".git")
        if owner not in (".", "..") and repo not in (".", "..", ""):
            url = f"https://api.github.com/repos/{owner}/{repo}/readme"
            try:
                with requests.get(url, headers={"Accept": "application/vnd.github.raw+json"},
                                  timeout=12, stream=True, allow_redirects=False) as r:
                    if r.status_code == 200:
                        chunk = next(r.iter_content(chunk_size=CFG["evidence_chars"] * 4), b"")
                        result["linked_repository"] = f"{owner}/{repo}"
                        result["repository_excerpt"] = chunk.decode("utf-8", errors="replace")[:CFG["evidence_chars"]]
            except requests.RequestException:
                LOG.warning("Optional repository evidence unavailable")
    return result


def shortlist_ids(answer, available):
    rows = (answer or {}).get("shortlist", [])
    return list(dict.fromkeys(x["id"] for x in rows if x.get("id") in available))[:CFG["max_finalists"]]


class TelegramError(RuntimeError):
    pass


def tg(method, data=None, files=None):
    token = require_env("TELEGRAM_BOT_TOKEN")
    url = f"https://api.telegram.org/bot{token}/{method}"
    r = requests.post(url, data=data if files else None, json=None if files else data,
                      files=files, timeout=25)
    try:
        body = r.json()
    except ValueError:
        raise TelegramError(f"{method}: HTTP {r.status_code}") from None
    if not r.ok or not body.get("ok"):
        # Only allow known diagnostic phrases in public logs, never raw API responses.
        description = str(body.get("description", "")).lower()
        known = ("chat not found", "bot is not a member", "bot was kicked",
                 "not enough rights", "need administrator rights", "forbidden",
                 "unauthorized", "message to edit not found", "message can\'t be edited",
                 "message to pin not found", "file is too big", "wrong file identifier")
        reason = next((x for x in known if x in description), "request rejected")
        raise TelegramError(f"{method}: HTTP {r.status_code}: {reason}")
    return body["result"]


def empty_state():
    return {"last_published": None, "published": {}}


def load_state():
    """Return state, pinned message ID, and whether safe to update."""
    channel = os.getenv("TELEGRAM_STORAGE_CHANNEL_ID")
    if not channel:
        return empty_state(), None, False
    try:
        pinned = tg("getChat", {"chat_id": channel}).get("pinned_message")
        if not pinned:
            return empty_state(), None, True
        doc = pinned.get("document", {})
        if doc.get("file_name") != "state.json":
            raise ValueError("Unexpected pinned message")
        f = tg("getFile", {"file_id": doc["file_id"]})
        path = f["file_path"]
        if not re.fullmatch(r"[A-Za-z0-9_./-]+", path) or ".." in path:
            raise ValueError("Invalid file path")
        token = require_env("TELEGRAM_BOT_TOKEN")
        with requests.get(f"https://api.telegram.org/file/bot{token}/{path}",
                          timeout=20, stream=True) as r:
            r.raise_for_status()
            raw = b""
            for chunk in r.iter_content(8192):
                raw += chunk
                if len(raw) > 65536:
                    raise ValueError("State too large")
        state = json.loads(raw)
        if not isinstance(state, dict) or not isinstance(state.get("published"), dict):
            raise ValueError("Invalid state")
        if state.get("last_published") is not None and not isinstance(state["last_published"], str):
            raise ValueError("Invalid state date")
        for key, value in state["published"].items():
            if not ID.fullmatch(key) or not isinstance(value, str):
                raise ValueError("Invalid history")
            datetime.strptime(value, "%Y-%m-%d")
        return state, pinned["message_id"], True
    except Exception as exc:
        LOG.warning("Telegram storage unavailable; continuing without history (%s)",
                    str(exc) if isinstance(exc, TelegramError) else type(exc).__name__)
        return empty_state(), None, False


def write_state(state, message_id):
    channel = require_env("TELEGRAM_STORAGE_CHANNEL_ID")
    if channel.strip() == require_env("TELEGRAM_CHANNEL_ID").strip():
        raise ValueError("Storage and destination channels must be distinct")
    payload = json.dumps(state, indent=2).encode()
    files = {"document": ("state.json", payload, "application/json")}
    if message_id is None:
        result = tg("sendDocument", {"chat_id": channel}, files)
        tg("pinChatMessage", {"chat_id": channel, "message_id": result["message_id"], "disable_notification": True})
    else:
        tg("editMessageMedia", {"chat_id": channel, "message_id": message_id,
             "media": json.dumps({"type": "document", "media": "attach://document"})}, files)


def check_storage(video_id=None, published_date=None):
    """Initialize or verify storage; optionally recover a confirmed publication."""
    channel = require_env("TELEGRAM_STORAGE_CHANNEL_ID")
    if channel.strip() == require_env("TELEGRAM_CHANNEL_ID").strip():
        raise ValueError("Storage and destination channels must be distinct")
    bot = tg("getMe")
    chat = tg("getChat", {"chat_id": channel})
    if chat.get("type") != "channel":
        raise ValueError("Storage must be a dedicated private channel")
    membership = tg("getChatMember", {"chat_id": channel, "user_id": bot["id"]})
    if membership.get("status") != "administrator" or not all(membership.get(p) for p in ("can_post_messages", "can_edit_messages")):
        raise TelegramError("Storage bot requires administrator posting and editing permissions")
    LOG.info("Storage channel and administrator permissions verified")
    state, message_id, safe = load_state()
    if not safe:
        raise TelegramError("Storage history unreadable; will not overwrite existing data")
    if video_id:
        if not ID.fullmatch(video_id):
            raise ValueError("Invalid confirmed video ID")
        date = datetime.strptime(published_date, "%Y-%m-%d").date().isoformat()
        state["published"][video_id] = date
        state["last_published"] = max(state.get("last_published") or date, date)
    if message_id is None or video_id:
        write_state(state, message_id)
    verified, pinned_id, safe = load_state()
    if not safe or pinned_id is None or verified != state:
        raise TelegramError("Storage read-back verification failed")
    LOG.info("Storage state.json pinned and verified; %d historical entries", len(verified["published"]))


def save_state(state, message_id, safe, vid):
    channel = os.getenv("TELEGRAM_STORAGE_CHANNEL_ID")
    if not channel:
        return
    try:
        if not safe:
            state, message_id, safe = load_state()
        if not safe:
            LOG.warning("Existing history unreadable; not overwriting")
            return
        cutoff = (utcnow() - timedelta(days=30)).date().isoformat()
        history = {i: d for i, d in state["published"].items() if d >= cutoff}
        history[vid] = today()
        state = {"last_published": today(), "published": history}
        write_state(state, message_id)
    except Exception as exc:
        LOG.warning("Post delivered but optional storage update failed (%s)",
                    str(exc) if isinstance(exc, TelegramError) else type(exc).__name__)


def format_post(c, decision):
    rec = decision.get("recommendation", "").strip()
    if not rec or len(rec) > 450 or re.search(r"https?://|t\.me/|@\w", rec, re.I):
        raise ValueError("Invalid editorial text")
    tags = decision.get("hashtags", [])
    if len(tags) > 3 or not all(HASHTAG.fullmatch(t) for t in tags):
        raise ValueError("Invalid hashtags")
    return (f"{c['title']}\nBy {c['channel']} | {c['seconds']//60} min | Published {c['published']}\n\n"
            f"Why watch (AI editorial recommendation): {rec}\n\n"
            f"https://www.youtube.com/watch?v={c['id']}\n\n" + " ".join(tags))


def main(publish=False):
    if CFG["model"] != "gpt-6-luna":
        raise RuntimeError("Only GPT-6 Luna is permitted by the cost policy")
    require_env("YOUTUBE_API_KEY")
    require_env("OPENAI_API_KEY")
    if publish:
        require_env("TELEGRAM_BOT_TOKEN")
        require_env("TELEGRAM_CHANNEL_ID")
        if os.getenv("TELEGRAM_STORAGE_CHANNEL_ID") == os.getenv("TELEGRAM_CHANNEL_ID"):
            raise RuntimeError("Storage and destination channels must be distinct")
    state, msg, safe = load_state()
    if publish and state.get("last_published") == today():
        LOG.info("Already published today; skipping")
        return
    candidates = discover(set(state["published"]))
    if not candidates:
        LOG.info("No eligible videos")
        return
    by_id = {c["id"]: c for c in candidates}
    reduced = [compact(c) for c in candidates]
    # Reduce descriptions uniformly first to keep balanced coverage.
    while len(json.dumps(reduced, ensure_ascii=False).encode()) > 20500:
        if any(len(c["description"]) > 180 for c in reduced):
            for c in reduced:
                c["description"] = c["description"][:max(180, len(c["description"]) // 2)]
        elif len(reduced) > 1:
            reduced.pop()
        else:
            break
    research = ask("researcher", RESEARCH, {"max_finalists": CFG["max_finalists"], "candidates": reduced})
    shortlist = shortlist_ids(research, {c["id"] for c in reduced})
    if not shortlist:
        LOG.info("Researcher found no suitable videos")
        return
    finalists = [enrich(by_id[i]) for i in shortlist]
    decision = ask("editor", EDITOR, {"finalists": finalists})
    if not decision or decision.get("decision") != "publish":
        LOG.info("Editor skipped publication")
        return
    vid = decision.get("id")
    if vid not in shortlist:
        raise ValueError("Invalid selected ID")
    # Recheck current public availability and eligibility immediately before posting.
    fresh = youtube("videos", {"part": "snippet,contentDetails,status", "id": vid})
    checked = candidate(fresh[0], utcnow(), set(state["published"])) if fresh else None
    if not checked or checked["id"] != vid:
        LOG.info("Selected video is no longer eligible")
        return
    post = format_post(checked, decision)
    if not publish:
        print("DRY RUN — not published:\n" + post)
        return
    # Never automatically retry this non-idempotent request.
    tg("sendMessage", {"chat_id": require_env("TELEGRAM_CHANNEL_ID"),
                       "message_thread_id": 4, "text": post})
    LOG.info("Published video %s", vid)
    save_state(state, msg, safe, vid)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--publish", action="store_true")
    mode.add_argument("--check-storage", action="store_true")
    parser.add_argument("--confirmed-video-id")
    parser.add_argument("--confirmed-publication-date")
    args = parser.parse_args()
    try:
        if args.check_storage:
            if bool(args.confirmed_video_id) != bool(args.confirmed_publication_date):
                raise ValueError("Supply both confirmed publication fields")
            check_storage(args.confirmed_video_id, args.confirmed_publication_date)
        else:
            main(args.publish)
    except Exception as exc:
        # HTTP exceptions can contain API keys in URLs; never print them.
        LOG.error("Run stopped (%s); check credentials, quotas and service status. If send was attempted, check channel before rerunning.",
                  str(exc) if isinstance(exc, TelegramError) else type(exc).__name__)
        sys.exit(1)
