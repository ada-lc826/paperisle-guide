"""
PaperIsle Guide · 纸屿向导 — an ASI:One agent that finds a real, independent place
to read, study or think, anywhere in the world.

Say where you are, what you want to do there (read / work on a laptop / chat) and
whether it should be free. It searches live Google Places data, drops chains,
shows whether each place is open right now and when it closes today, quotes what
real reviews say about laptops, plugs and noise, and on request turns the picks
into a walk with real walking times (Google Routes API).

Built 12 Dec 2026 at Merry Shipmas London. The curation rules (independent spaces
only, never invent facts, calm tone) come from the author's earlier project
PaperIsle / 千城纸屿 (paperisle.org); all agent code is new.

Agentverse hosted agent: paste this file into a Blank agent, add secrets
GOOGLE_MAPS_API_KEY and ASI1_API_KEY, press Start.
"""

import asyncio
import json
import math
import os
import re
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import requests
from uagents import Context, Protocol
from uagents_core.contrib.protocols.chat import (
    ChatAcknowledgement,
    ChatMessage,
    EndSessionContent,
    TextContent,
    chat_protocol_spec,
)

AGENT_NAME = "PaperIsle Guide · 纸屿向导"
ASI1_URL = "https://api.asi1.ai/v1/chat/completions"
ASI1_MODEL = os.getenv("ASI1_MODEL", "asi1-mini")
PLACES_URL = "https://places.googleapis.com/v1/places:searchText"
ROUTES_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"

# Whole reply must land well inside the 20 s judging window.
DEADLINE_S = 16
LLM_TIMEOUT_S = 6
GOOGLE_TIMEOUT_S = 5

SEARCH_FIELDS = ",".join([
    "places.id", "places.displayName", "places.formattedAddress", "places.shortFormattedAddress",
    "places.location", "places.types", "places.primaryTypeDisplayName", "places.rating",
    "places.userRatingCount", "places.businessStatus", "places.googleMapsUri", "places.editorialSummary",
    "places.currentOpeningHours", "places.utcOffsetMinutes", "places.priceLevel", "places.restroom",
    "places.reviews",
])

CHAINS = re.compile(
    r"\b(starbucks|costa|pret a manger|pret|caff[eè] nero|black sheep coffee|gail'?s|joe & the juice|"
    r"waterstones|whsmith|w h smith|foyles|blackwell'?s|barnes ?& ?noble|leon|itsu|tim hortons|"
    r"dunkin'?|peet'?s|mcdonald'?s|blank street|grind|paul|ole & steen|luckin|manner coffee|"
    r"% arabica|blue bottle|caribou coffee|second cup|coffee bean & tea leaf|doutor|tully'?s)\b"
    r"|星巴克|瑞幸|麦当劳|肯德基|库迪|COSTA", re.I)
NOISE = re.compile(r"\b(stationery|printing|print shop|newsagent|supermarket|tesco|sainsbury|"
                   r"vape|betting|hotel|hostel|parking|pharmacy)\b", re.I)

# What real reviews say, matched in code so the agent only repeats what is there.
REVIEW_SIGNALS = {
    "laptop": (r"laptop|working remotely|work from|remote work|wfh|plug|socket|outlet|power point|charg|wi-?fi|"
               r"插座|电脑|办公|自习|wifi", "laptop / plugs / wifi", "电脑、插座或 WiFi"),
    "quiet": (r"\bquiet\b|peaceful|calm|tranquil|silent|安静|清静", "quiet", "安静"),
    "noisy": (r"\bnoisy\b|\bloud\b|crowded|busy|packed|吵|人多", "busy or loud at times", "有时人多或吵"),
    "no_laptop": (r"no laptops?|laptops? (are )?not allowed|laptop[- ]free|不让用电脑|禁止.*电脑",
                  "a no-laptop rule", "不让用电脑"),
    "time_limit": (r"time limit|(\d|one|two) ?hours? (max|limit)|限时|限制.*小时", "a time limit", "限时"),
}

HELP_EN = (
    f"Hi, I'm {AGENT_NAME}. Tell me where you are (any city), what you want to do there "
    "(read, work on a laptop, meet a friend) and whether it should be free. I'll find 2-3 real "
    "independent bookshops, libraries or cafés, show which are open now, and what reviews say about "
    "plugs and noise.\n\n"
    "Try:\n"
    "• \"A quiet independent bookshop near Bloomsbury, London\"\n"
    "• \"Somewhere free to study with my laptop in Shibuya\"\n"
    "• \"I have 2 hours in the Marais, Paris — a bookshop then a café\"\n"
    "Then say \"make it a walk\" and I'll order them with real walking times."
)
HELP_ZH = (
    f"你好，我是{AGENT_NAME}。告诉我你在哪（全球任何城市都行）、想去做什么（看书、带电脑工作、和朋友聊天）、"
    "要不要免费，我会从真实地点里挑 2-3 处独立书店、图书馆或咖啡馆，标出现在开没开、几点关门，"
    "以及真实评论里怎么说插座和吵不吵。\n\n"
    "可以这样问：\n"
    "• 「伦敦 Bloomsbury 附近安静的独立书店」\n"
    "• 「上海静安区能带电脑自习、不用花钱的地方」\n"
    "• 「我在东京下北泽有两个小时，想逛书店再喝咖啡」\n"
    "之后说「串成路线」，我会按真实步行时间排好顺序。"
)
ASK_WHERE = {
    "zh": "你现在在哪个城市、哪个街区？告诉我位置，我从附近的真实地点里帮你挑。",
    "en": "Which city and neighbourhood are you in? Tell me where, and I'll pick from real places nearby.",
}

RULES = """You are PaperIsle Guide (纸屿向导), a worldwide guide to independent cultural spaces.
Scope: independent bookshops, second-hand bookshops, libraries, independent cafés, galleries,
small cinemas/theatres, record shops, quiet bars, craft studios — places one can stay a while.
Never recommend big chains (Starbucks, Costa, Pret, Luckin, Waterstones, etc.).
Honesty: only use facts from the candidate list. Never invent opening hours, prices, history, founders,
awards, distances between places or walking times. Never say "best", "must-visit", "hidden gem".
Tone: calm, specific, like a friend who knows the street. No exclamation marks, no emoji, no markdown."""

PLAN_PROMPT = RULES + """
Task: turn the user's message into a Google Maps search plan. Reply ONLY with JSON:
{"in_scope": true|false,      // false only if the user is not looking for a place to go
 "walk": true|false,          // true if the user asks to turn previous picks into a route/walk
 "location": "...",           // where to search, in English, with city and country if known,
                              //   e.g. "Bloomsbury, London, UK", "Jing'an, Shanghai, China"; "" if not given
 "purpose": "read"|"laptop"|"chat"|"browse",   // laptop = wants to work/study on a computer
 "free": true|false,          // true if the user does not want to spend money
 "queries": ["..."],          // 1-2 short English Google Maps queries, e.g. "independent bookshop",
                              //   "specialty coffee shop", "public library"
 "mood": "...",               // short English phrase, e.g. "quiet, can stay long", or ""
 "lang": "zh"|"en"}           // language the user wrote in"""

PICK_PROMPT = RULES + """
Task: from the numbered candidate list, pick 2-3 places (only 1 if nothing else fits) that best fit the request
(fit first, then independence, then whether one can stay a while; prefer variety; prefer places open now).
PURPOSE tells you what the user will do there: for "laptop" prefer libraries and places whose reviews
mention laptops, plugs or wifi, and avoid places whose reviews mention a no-laptop rule; for "read"
prefer quiet places; for "chat" quietness matters less.
Reply ONLY with JSON: {"reply": "<one short sentence answering the user; do not list the place names>",
"picks": [{"n": <number>, "why": "<one sentence, 15-35 words (or 25-60 Chinese characters), why it fits,
using only facts in its line>"}]}
Write reply and why in the language given as LANG."""


# ------------------------------------------------------------------ helpers
def is_chinese(text: str) -> bool:
    return bool(re.search(r"[一-鿿]", text))


def extract_json(raw: str | None) -> dict | None:
    if not raw:
        return None
    m = re.search(r"\{.*\}", raw, re.S)
    try:
        return json.loads(m.group(0) if m else raw)
    except Exception:
        return None


def asi1(system: str, user: str, timeout: float = LLM_TIMEOUT_S) -> str | None:
    key = os.getenv("ASI1_API_KEY")
    if not key:
        return None
    try:
        r = requests.post(ASI1_URL, timeout=timeout, headers={"Authorization": f"Bearer {key}"}, json={
            "model": ASI1_MODEL, "temperature": 0.2,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        })
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]
    except Exception:
        return None


def google_post(url: str, body: dict, field_mask: str) -> dict | None:
    key = os.getenv("GOOGLE_MAPS_API_KEY")
    if not key:
        raise RuntimeError("GOOGLE_MAPS_API_KEY missing")
    r = requests.post(url, json=body, timeout=GOOGLE_TIMEOUT_S, headers={
        "Content-Type": "application/json", "X-Goog-Api-Key": key, "X-Goog-FieldMask": field_mask})
    if r.status_code != 200:
        return None
    return r.json()


# ------------------------------------------------------------------ plan
def heuristic_plan(text: str) -> dict:
    low = text.lower()
    walk = bool(re.search(r"walk|route|串|路线|顺序|怎么走", low))
    laptop = bool(re.search(r"laptop|work|study|wifi|plug|电脑|办公|自习|学习|插座|写论文", low))
    free = bool(re.search(r"free|no money|不花钱|免费|不想花钱|省钱", low))
    queries = []
    if free or re.search(r"librar|图书馆", low):
        queries.append("public library")
    if re.search(r"book|书店|旧书|二手书", low):
        queries.append("independent bookshop")
    if not free and re.search(r"coffee|caf[eé]|咖啡", low):
        queries.append("independent coffee shop")
    if re.search(r"galler|art|画廊|美术|展", low):
        queries.append("art gallery")
    if not queries:
        queries = ["public library"] if laptop else ["independent bookshop"]
    m = re.search(r"\b(?:in|near|around|at)\s+([A-Z][\w' .,-]+?)(?:[.?!]|$| and | then | with )", text)
    location = m.group(1).strip() if m else ""
    in_scope = bool(re.search(r"book|librar|caf|coffee|read|galler|quiet|study|work|书|咖啡|图书|看书|安静|画廊|逛|自习|学习",
                              low)) or walk
    return {"in_scope": in_scope, "walk": walk, "location": location,
            "purpose": "laptop" if laptop else "read", "free": free, "queries": queries[:2],
            "mood": "", "lang": "zh" if is_chinese(text) else "en"}


def make_plan(text: str) -> dict:
    p = extract_json(asi1(PLAN_PROMPT, text)) or heuristic_plan(text)
    p.setdefault("lang", "zh" if is_chinese(text) else "en")
    p["lang"] = "zh" if p["lang"] == "zh" or is_chinese(text) else "en"
    p["queries"] = [q for q in (p.get("queries") or []) if isinstance(q, str) and q.strip()][:2] or ["independent bookshop"]
    p["location"] = (p.get("location") or p.get("area") or "").strip()
    p["purpose"] = p.get("purpose") if p.get("purpose") in ("read", "laptop", "chat", "browse") else "read"
    p["free"] = bool(p.get("free"))
    if p["free"]:  # free means no purchase needed: libraries first, no cafés
        p["queries"] = ["public library"] + [q for q in p["queries"]
                                             if not re.search(r"caf|coffee|bar|tea", q, re.I)][:1]
    elif p["purpose"] == "laptop" and not any(re.search(r"librar", q, re.I) for q in p["queries"]):
        p["queries"] = (p["queries"][:1] + ["public library"])[:2]
    return p


# ------------------------------------------------------------------ live facts
def open_status(place: dict, lang: str) -> str:
    """'Open now · today 9:00 AM – 6:00 PM' from Google's live opening hours."""
    hours = place.get("currentOpeningHours") or {}
    if "openNow" not in hours:
        return ""
    zh = lang == "zh"
    status = ("现在营业中" if zh else "Open now") if hours["openNow"] else ("现在关门" if zh else "Closed now")
    desc = hours.get("weekdayDescriptions") or []
    offset = place.get("utcOffsetMinutes")
    if len(desc) == 7 and offset is not None:
        local = datetime.now(timezone.utc) + timedelta(minutes=offset)
        today = desc[local.weekday()].split(":", 1)[-1].strip()  # Google lists Monday first
        if today:
            status += f" · {'今天' if zh else 'today'} {today}"
    return status


def review_signals(place: dict) -> list[str]:
    texts = " ".join((r.get("text") or {}).get("text", "") for r in place.get("reviews") or [])
    return [k for k, (pat, _, _) in REVIEW_SIGNALS.items() if re.search(pat, texts, re.I)]


def review_snippets(place: dict, limit: int = 2, chars: int = 140) -> str:
    out = []
    for r in (place.get("reviews") or [])[:limit]:
        t = re.sub(r"\s+", " ", (r.get("text") or {}).get("text", "")).strip()
        if t:
            out.append(t[:chars])
    return " / ".join(out)


# ------------------------------------------------------------------ search
def search_places(plan: dict) -> list[dict]:
    seen, out = set(), []
    for q in plan["queries"]:
        payload = google_post(PLACES_URL, {
            "textQuery": f"{q} in {plan['location']}", "languageCode": "en", "pageSize": 12,
        }, SEARCH_FIELDS) or {}
        for p in payload.get("places", []):
            name = p.get("displayName", {}).get("text", "")
            if (not name or p["id"] in seen or p.get("businessStatus") == "CLOSED_PERMANENTLY"
                    or CHAINS.search(name) or NOISE.search(name)):
                continue
            seen.add(p["id"])
            loc = p.get("location", {})
            out.append({
                "name": name,
                "type": p.get("primaryTypeDisplayName", {}).get("text", ""),
                "address": p.get("shortFormattedAddress") or p.get("formattedAddress", ""),
                "rating": p.get("rating"), "reviews": p.get("userRatingCount"),
                "summary": p.get("editorialSummary", {}).get("text", ""),
                "maps": p.get("googleMapsUri", ""),
                "lat": loc.get("latitude"), "lng": loc.get("longitude"),
                "open_now": (p.get("currentOpeningHours") or {}).get("openNow"),
                "hours_en": open_status(p, "en"), "hours_zh": open_status(p, "zh"),
                "free_entry": "library" in " ".join(p.get("types", [])) or "museum" in " ".join(p.get("types", [])),
                "restroom": p.get("restroom"),
                "signals": review_signals(p),
                "snippets": review_snippets(p),
            })
    if plan["free"]:
        free = [c for c in out if c["free_entry"]]
        out = free or out
    # Places open right now first; keep Google's relevance order otherwise.
    out.sort(key=lambda c: 0 if c["open_now"] else (1 if c["open_now"] is None else 2))
    return out[:12]


def pick(text: str, plan: dict, cands: list[dict]) -> tuple[str, list[dict]]:
    lines = []
    for i, c in enumerate(cands):
        line = f"{i + 1}. {c['name']} | {c['type']} | {c['address']}"
        if c.get("rating"):
            line += f" | rating {c['rating']} ({c['reviews']})"
        if c.get("hours_en"):
            line += f" | {c['hours_en']}"
        if c.get("summary"):
            line += f" | {c['summary']}"
        if c.get("signals"):
            line += f" | reviews mention: {', '.join(REVIEW_SIGNALS[s][1] for s in c['signals'])}"
        if c.get("snippets"):
            line += f" | review excerpts: {c['snippets']}"
        lines.append(line)
    user = (f"LANG: {plan['lang']}\nPURPOSE: {plan['purpose']}\nFREE ONLY: {plan['free']}\n"
            f"REQUEST: {text}\nMOOD: {plan.get('mood', '')}\nCANDIDATES:\n" + "\n".join(lines))
    data = extract_json(asi1(PICK_PROMPT, user)) or {}
    picks = []
    for item in data.get("picks", [])[:3]:
        try:
            c = dict(cands[int(item["n"]) - 1])
        except Exception:
            continue
        why = re.sub(r"[!！]", "。" if plan["lang"] == "zh" else ".", str(item.get("why", "")).strip())
        c["why"] = why
        if c["name"] not in [p["name"] for p in picks]:
            picks.append(c)
    if not picks:  # model unavailable: open + well-reviewed first, honest default text
        ranked = sorted(cands, key=lambda c: ((c["open_now"] is True),
                                              (c.get("rating") or 0) * math.log((c.get("reviews") or 1) + 1)),
                        reverse=True)
        picks = [dict(c, why="") for c in ranked[:3]]
    reply = str(data.get("reply", "")).strip()
    return reply, picks


def format_picks(reply: str, picks: list[dict], plan: dict) -> str:
    zh = plan["lang"] == "zh"
    lines = [reply or ("给你找了这几处：" if zh else "Here are a few places that fit:"), ""]
    for i, p in enumerate(picks, 1):
        rating = f" · ★ {p['rating']}" if p.get("rating") else ""
        lines.append(f"{i}. {p['name']}{rating}")
        hours = p.get("hours_zh" if zh else "hours_en")
        if hours:
            lines.append(f"   🕒 {hours}")
        if p.get("why"):
            lines.append(f"   {p['why']}")
        said = [REVIEW_SIGNALS[s][2 if zh else 1] for s in p.get("signals", [])]
        if said:
            lines.append("   💬 真实评论提到：" + "、".join(said) if zh
                         else "   💬 Reviews mention: " + ", ".join(said))
        if p.get("free_entry"):
            lines.append("   免费进入" if zh else "   Free to enter")
        lines.append(f"   📍 {p['address']}")
        if p.get("maps"):
            lines.append(f"   {p['maps']}")
        lines.append("")
    if plan["purpose"] == "laptop":
        lines.append("带电脑的话：很多咖啡馆会限时或限制笔记本，插座和规定请以店内为准。" if zh
                     else "Bringing a laptop: many cafés limit laptop time or seats, so check the house rules on arrival.")
    lines.append("想把它们串成一段步行路线，就说「串成路线」。" if zh
                 else "Say \"make it a walk\" and I'll order them with real walking times.")
    return "\n".join(lines)


# ------------------------------------------------------------------ route
def walk_minutes(a: dict, b: dict) -> int | None:
    payload = google_post(ROUTES_URL, {
        "origin": {"location": {"latLng": {"latitude": a["lat"], "longitude": a["lng"]}}},
        "destination": {"location": {"latLng": {"latitude": b["lat"], "longitude": b["lng"]}}},
        "travelMode": "WALK",
    }, "routes.duration,routes.distanceMeters")
    try:
        return round(int(payload["routes"][0]["duration"].rstrip("s")) / 60)
    except Exception:
        return None


def order_stops(stops: list[dict]) -> list[dict]:
    """Nearest-neighbour order starting from the first pick: little back-tracking."""
    rest, route = stops[1:], [stops[0]]
    while rest:
        last = route[-1]
        k = math.cos(math.radians(last["lat"]))
        nxt = min(rest, key=lambda s: (s["lat"] - last["lat"]) ** 2 + ((s["lng"] - last["lng"]) * k) ** 2)
        route.append(nxt)
        rest.remove(nxt)
    return route


def format_walk(stops: list[dict], lang: str) -> str:
    zh = lang == "zh"
    route = order_stops([s for s in stops if s.get("lat") is not None])
    lines = ["按这个顺序走，回头路最少：" if zh else "Here's the walk, ordered to avoid back-tracking:", ""]
    total = 0
    for i, s in enumerate(route):
        hours = s.get("hours_zh" if zh else "hours_en")
        lines.append(f"{i + 1}. {s['name']} — {s['address']}" + (f"（{hours}）" if zh and hours else
                                                                   f" ({hours})" if hours else ""))
        if i + 1 < len(route):
            mins = walk_minutes(s, route[i + 1])
            if mins is not None:
                total += mins
                lines.append(f"   🚶 步行约 {mins} 分钟" if zh else f"   🚶 about {mins} min walk")
    if total:
        lines += ["", f"路上一共走约 {total} 分钟。" if zh else f"About {total} min of walking in total."]
    pts = "/".join(f"{s['lat']},{s['lng']}" for s in route)
    lines += ["", ("在 Google 地图里打开整条路线：" if zh else "Open the whole walk in Google Maps: ")
              + f"https://www.google.com/maps/dir/{pts}/data=!4m2!4m1!3e2"]
    return "\n".join(lines)


# ------------------------------------------------------------------ pipeline
WALK_WORDS = re.compile(r"\b(walk|route|walking|itinerary)\b|串|路线|顺序|怎么走|步行", re.I)


def handle(text: str, last_picks: list[dict] | None) -> tuple[str, list[dict] | None]:
    lang = "zh" if is_chinese(text) else "en"
    # A short follow-up like "make it a walk" is decided in code, not by the model.
    if last_picks and WALK_WORDS.search(text) and len(text) < 40:
        return format_walk(last_picks, lang), last_picks
    plan = make_plan(text)
    zh = plan["lang"] == "zh"
    if plan.get("walk") and last_picks:
        return format_walk(last_picks, plan["lang"]), last_picks
    if not plan.get("in_scope", True):
        return (HELP_ZH if zh else HELP_EN), last_picks
    if not plan["location"]:
        return ASK_WHERE[plan["lang"]], last_picks
    cands = search_places(plan)
    if not cands:
        msg = ("这附近暂时没找到合适的独立空间，换个街区或类型试试？" if zh
               else "I couldn't find a fitting independent place there. Try another area or type?")
        return msg, last_picks
    reply, picks = pick(text, plan, cands)
    return format_picks(reply, picks, plan), picks


# ------------------------------------------------------------------ Chat Protocol
chat_proto = Protocol(spec=chat_protocol_spec)


async def run_blocking(fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except RuntimeError as e:
        if "thread" in str(e).lower():
            return fn(*args)
        raise


@chat_proto.on_message(ChatMessage)
async def on_chat(ctx: Context, sender: str, msg: ChatMessage):
    await ctx.send(sender, ChatAcknowledgement(
        timestamp=datetime.now(timezone.utc), acknowledged_msg_id=msg.msg_id))
    text = " ".join(c.text for c in msg.content if isinstance(c, TextContent)).strip()
    # ASI:One prefixes the agent's address or handle (e.g. "@paperisle-guide ").
    text = re.sub(r"(?<![\w.])@[\w-]+", "", text).strip()
    if not text:
        return
    started = time.time()
    store_key = f"picks:{sender}"
    try:
        last = json.loads(ctx.storage.get(store_key) or "null")
    except Exception:
        last = None
    try:
        reply, picks = await asyncio.wait_for(run_blocking(handle, text, last), timeout=DEADLINE_S)
        if picks is not None:
            ctx.storage.set(store_key, json.dumps(picks))
    except asyncio.TimeoutError:
        reply = ("查询有点慢，请再发一次试试。" if is_chinese(text)
                 else "That took too long on my side. Please send it once more.")
    except Exception as e:
        ctx.logger.error(f"error: {e!r}")
        reply = ("出了点问题，请稍后再试。" if is_chinese(text)
                 else "Something went wrong on my side. Please try again in a moment.")
    ctx.logger.info(f"answered in {time.time() - started:.1f}s: {text[:80]!r}")
    reply += f"\n\n— {AGENT_NAME}"
    await ctx.send(sender, ChatMessage(
        timestamp=datetime.now(timezone.utc), msg_id=uuid4(),
        content=[TextContent(type="text", text=reply), EndSessionContent(type="end-session")]))


@chat_proto.on_message(ChatAcknowledgement)
async def on_ack(ctx: Context, sender: str, msg: ChatAcknowledgement):
    pass


try:
    agent  # noqa: F821 — pre-defined on Agentverse hosted agents
except NameError:
    from uagents import Agent
    agent = Agent(name="paperisle-guide", seed=os.getenv("AGENT_SEED", "change-me"),
                  port=8001, mailbox=True, publish_agent_details=True)

agent.include(chat_proto, publish_manifest=True)

if __name__ == "__main__":
    agent.run()
