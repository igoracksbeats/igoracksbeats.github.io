"""Publish catalog MP3s in reverse display order, with a durable delivery journal."""
import hashlib
import json
import os
from pathlib import Path
from html.parser import HTMLParser
import subprocess
import sys
import time
import urllib.request
import urllib.error
import urllib.parse
import re
import uuid

CHAT = "@igoracksbeats"
SITE = "https://igoracksbeats.github.io"
JOURNAL = Path(".github/telegram-published.json")
ROOT = Path.cwd().resolve()

class Catalog(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tracks = []
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "track" in a.get("class", "").split() and a.get("data-src", "").lower().endswith(".mp3"):
            self.tracks.append((a["data-src"], a.get("data-title", ""), a.get("data-info", "")))

def git(*args):
    subprocess.run(["git", *args], check=True)

def save(state):
    JOURNAL.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    git("add", str(JOURNAL))
    git("commit", "-m", "Record Telegram delivery state [skip ci]")
    git("push", "origin", "HEAD:main")

def api(token, method, fields, audio=None):
    boundary = uuid.uuid4().hex
    parts = []
    for key, value in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
    if audio:
        parts += [f'--{boundary}\r\nContent-Disposition: form-data; name="audio"; filename="beat.mp3"\r\nContent-Type: audio/mpeg\r\n\r\n'.encode(), audio.read_bytes(), b"\r\n"]
    parts.append(f"--{boundary}--\r\n".encode())
    if audio is None:
        req = urllib.request.Request("https://api.telegram.org/bot" + token + "/" + method,
            data=urllib.parse.urlencode(fields).encode(), headers={"Content-Type": "application/x-www-form-urlencoded"})
    else:
        req = urllib.request.Request("https://api.telegram.org/bot" + token + "/" + method,
            data=b"".join(parts), headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    print("Telegram API:", method, flush=True)
    try:
        with urllib.request.urlopen(req, timeout=120) as response:
            body = json.load(response)
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read())
        except Exception:
            raise RuntimeError(f"{method}: HTTP {e.code}, non-JSON response") from None
        if not body.get("ok") and 400 <= e.code < 500:
            print(f"{method}: Telegram rejected request, code {e.code}", flush=True)
            return body
        raise RuntimeError(f"{method}: HTTP {e.code}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"{method}: network error ({type(e.reason).__name__})") from None
    except Exception as e:
        raise RuntimeError(f"{method}: {type(e).__name__}") from None
    print(f"{method}: {'OK' if body.get('ok') else 'rejected'}", flush=True)
    return body
        raise RuntimeError(f"Telegram HTTP {e.code}; delivery status uncertain") from None
    except Exception:
        raise RuntimeError("Telegram connection failed; delivery status uncertain") from None
    return body

def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        sys.exit("Missing repository secret TELEGRAM_BOT_TOKEN. Nothing was sent.")
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        sys.exit("TGTOKEN contains an invalid format. Expected only the bot token, without labels or quotation marks.")
    count = int(os.environ.get("BEAT_COUNT", "2"))
    if not 1 <= count <= 11:
        sys.exit("Count must be 1–11.")
    parser = Catalog()
    parser.feed(Path("index.html").read_text(encoding="utf-8"))
    state = json.loads(JOURNAL.read_text(encoding="utf-8")) if JOURNAL.exists() else {}
    if any(v.get("status") == "pending" for v in state.values()):
        sys.exit("A previous delivery is uncertain. Check the channel before editing the journal; no automatic resend.")
    bot = api(token, "getMe", {})
    if not bot.get("ok"):
        sys.exit("Bot token was rejected. Nothing was sent.")
    member = api(token, "getChatMember", {"chat_id": CHAT, "user_id": bot["result"]["id"]})
    rights = member.get("result", {})
    if not member.get("ok") or not (rights.get("status") == "creator" or (rights.get("status") == "administrator" and rights.get("can_post_messages"))):
        sys.exit("The bot needs administrator permission to post in @igoracksbeats. Nothing was sent.")
    git("config", "user.name", "github-actions[bot]")
    git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    sent = 0
    for src, title, info in reversed(parser.tracks):
        if sent >= count:
            break
        path = (ROOT / src).resolve()
        if not path.is_relative_to(ROOT / "audio") or not path.is_file():
            sys.exit("Invalid or missing catalog audio: " + src)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if src in state or any(v.get("sha256") == digest for v in state.values()):
            continue
        # Reserve before calling Telegram. If delivery is ambiguous, stop rather than duplicate.
        state[src] = {"status": "pending", "sha256": digest, "title": title}
        save(state)
        result = api(token, "sendAudio", {
            "chat_id": CHAT,
            "title": title,
            "performer": "IgoRacks",
            "caption": "\n".join(filter(None, [title.upper(), info, SITE])),
        }, path)
        if not result.get("ok"):
            del state[src]
            save(state)
            sys.exit("Telegram rejected audio; error code " + str(result.get("error_code", "unknown")))
        state[src].update(status="sent", message_id=result["result"]["message_id"])
        save(state)
        print("Published:", title, "message", result["result"]["message_id"], flush=True)
        sent += 1
        if sent < count:
            time.sleep(3)
    print(f"Published {sent} new beat(s).")

if __name__ == "__main__":
    try:
        main()
    except RuntimeError as e:
        sys.exit(str(e))
    except Exception as e:
        # Avoid a traceback with potentially sensitive request context.
        sys.exit("Publisher stopped: " + type(e).__name__ + ". Check the delivery journal before retrying.")
