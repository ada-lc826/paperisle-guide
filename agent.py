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
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import requests
from uagents import Context, Protocol
from uagents_core.contrib.protocols.chat import (
    ChatAcknowledgement,
    ChatMessage,
    EndSessionContent,
    MetadataContent,
    TextContent,
    chat_protocol_spec,
)

AGENT_NAME = "PaperIsle Guide · 纸屿向导"
ASI1_URL = "https://api.asi1.ai/v1/chat/completions"
ASI1_MODEL = os.getenv("ASI1_MODEL", "asi1-mini")
PLACES_URL = "https://places.googleapis.com/v1/places:searchText"
ROUTES_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"

# Whole reply must land well inside the 20 s judging window.
DEADLINE_S = 17
LLM_TIMEOUT_S = 6
GOOGLE_TIMEOUT_S = 5

SEARCH_FIELDS = ",".join([
    "places.id", "places.displayName", "places.formattedAddress", "places.shortFormattedAddress",
    "places.location", "places.types", "places.primaryTypeDisplayName", "places.rating",
    "places.userRatingCount", "places.businessStatus", "places.googleMapsUri", "places.editorialSummary",
    "places.currentOpeningHours", "places.utcOffsetMinutes", "places.priceLevel", "places.restroom",
    "places.reviews", "places.photos", "places.websiteUri",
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
    "time_limit": (r"time limit|(\d|one|two) ?hours? (max|limit)|(\d+|ninety) ?min(ute)?s? (max|limit)|限时|限制.*小时|低消",
                   "a time limit", "限时"),
    "group": (r"groups?\b|big table|large table|long table|communal table|with (my )?friends|study together|"
              r"meeting room|group study|小组|大桌|长桌|多人|朋友.{0,6}(一起|聚)|讨论", "good for groups / big tables", "适合多人或有大桌"),
    # Google has no event listings, but reviews say when a place regularly hosts readings or book clubs.
    "events": (r"book ?clubs?|reading groups?|author (talks?|events?|readings?|signings?|evenings?)|"
               r"book (launch|launches|signings?)|\bsignings?\b|poetry (nights?|readings?|evenings?)|open mic|"
               r"literary (events?|evenings?|festival)|(hosts?|holds?|runs?|organi[sz]es?) (regular |lots of |many |great )?"
               r"(events|talks|readings|workshops|book clubs?)|readings and events|events? (calendar|programme|program)|"
               r"读书会|签售|分享会|讲座|沙龙|朗读|诗会|新书发布", "events (readings, book clubs, talks)", "常办读书会、讲座等活动"),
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
    "• \"A bookshop with author talks or a book club in Bristol\" — I flag places whose reviews mention events\n"
    "• \"A Mrs Dalloway walk in London\" — a literary walk from a book, then tell me when you set off\n"
    "• \"Surprise route in London\" — I only tell you which station to go to, and reveal the place when you arrive\n"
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
    "• 「北京哪家书店常办读书会或讲座」——标出评论里提到常办活动的店，并给出官网\n"
    "• 「根据《达洛维夫人》设计一条伦敦路线」——按一本书走一遍城市，再告诉我几点出发\n"
    "• 「惊喜路线 伦敦」——我只告诉你到哪个车站，到了再揭晓目的地\n"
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
 "group": true|false,         // true if the user is going with other people (friends, classmates, a study group)
 "events": true|false,        // true if the user wants readings, book clubs, author talks, signings or other events
 "author": "...",             // the book's author if "book" is set, else ""
 "book": "...",               // English title if the user wants a route based on a book, novel or author
                              //   (e.g. "a Sherlock Holmes walk"), else ""
 "lang": "zh"|"en"}           // language the user wrote in"""

PICK_PROMPT = RULES + """
Task: from the numbered candidate list, pick 2-3 places (only 1 if nothing else fits) that best fit the request
(fit first, then independence, then whether one can stay a while; prefer variety; prefer places open now).
PURPOSE tells you what the user will do there: for "laptop" prefer libraries and places whose reviews
mention laptops, plugs or wifi, and avoid places whose reviews mention a no-laptop rule; for "read"
prefer quiet places; for "chat" quietness matters less.
If GROUP is true the user is going with other people: prefer places with room to sit together (reviews that
mention groups or big tables, libraries, larger cafés) over tiny shops, and say so in why when reviews support it.
If a pick's reviews mention a no-laptop rule or a time limit, say that plainly in its why.
Never pick a place whose own line goes against the request (noisy or cramped when the user wants to write, read or
work; no laptops when they bring one): pick fewer instead. A why explains why a place fits, never why it does not.
If EVENTS is true the user wants readings, book clubs or talks: prefer places whose reviews mention events.
You cannot see any event calendar: never name a specific event, date or time, only what reviews say happens there.
If EVENTS is true and a pick's line says nothing about events, say so in its why ("reviews don't mention events") instead of
stretching other facts to sound like events.
Reply ONLY with JSON: {"reply": "<one short sentence answering the user; do not list the place names>",
"picks": [{"n": <number>, "why": "<one sentence, 15-35 words (or 25-60 Chinese characters), why it fits,
using only facts in its line>"}]}
Only say a place is open if its line says "Open now".
Only call all picks quiet (or say the same good thing of all of them) if every pick's line supports it; if a line says
"busy or loud at times", do not call that place quiet.
"Closed now" only means closed at this moment: never say a place is closed today or all day, and never guess
why it is closed. If the best picks are outside the area the user named, say so plainly in reply.
Only name the district or neighbourhood of a place if it is written in that place's address; never guess it.
If GROUP is true, the reply must say in a few words how the picks suit a group (or that reviews do not say).
Write reply and why in the language given as LANG; if the request is in Traditional Chinese, use Traditional Chinese."""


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


def street_lead(query: str) -> list[str]:
    """The distinctive words before the first street word: 'Hyde Park Gate, London' -> ['hyde'], 'Bond Street' -> ['bond']."""
    words = re.findall(r"[a-z0-9']+", re.sub(r",.*", "", query).lower())
    lead = []
    for w in words:
        if STREET_WORDS.fullmatch(w):
            break
        lead.append(w)
    return [w for w in lead if len(w) >= 3 and w not in ("the", "new", "old", "st.")]


def _street_norm(s: str) -> str:
    s = re.sub(r"[^a-z0-9 ]", " ", s.lower())
    s = re.sub(r"\bst\b", "street", re.sub(r"\brd\b", "road", s))
    return re.sub(r"\s+", " ", s).strip()


def street_name_ok(query: str, name: str) -> bool:
    """The result must carry the whole street name asked for: 'Hyde Park Gate' is not 'Hyde Park' or
    'Victoria Gate', 'York Mews' is not 'York House'. 'Bond Street' is in 'New Bond Street'."""
    words, phrase, seen_street = _street_norm(re.sub(r",.*", "", query)).split(), [], False
    for w in words:
        if STREET_WORDS.fullmatch(w):
            phrase.append(w)
            seen_street = True
        elif seen_street:
            break
        else:
            phrase.append(w)
    phrase = [w for w in phrase if w != "the"]
    if len(phrase) < 2:
        return all(w in name.lower() for w in street_lead(query))
    return " ".join(phrase) in _street_norm(name)


def geocode_street(query: str, centre: dict | None) -> dict | None:
    """The street itself, from the Geocoding API ('Hyde Park Gate' had only businesses in text search).
    The key goes in the request to Google only. If Geocoding is not enabled for the key, this returns None."""
    key = os.getenv("GOOGLE_MAPS_API_KEY")
    if not key:
        return None
    params = {"address": query, "key": key}
    if centre:
        d = 0.06
        params["bounds"] = f"{centre['lat'] - d},{centre['lng'] - d * 1.6}|{centre['lat'] + d},{centre['lng'] + d * 1.6}"
    try:
        r = requests.get("https://maps.googleapis.com/maps/api/geocode/json", params=params, timeout=GOOGLE_TIMEOUT_S)
        data = r.json()
    except Exception:
        return None
    if data.get("status") != "OK":
        TRACE.append(f"book: geocoding unavailable ({data.get('status')})")
        return None
    for res in data.get("results") or []:
        if "route" not in (res.get("types") or []):
            continue
        loc = res["geometry"]["location"]
        name = next((c["long_name"] for c in res.get("address_components") or [] if "route" in c.get("types", [])), "")
        if (name and street_name_ok(query, name)
                and (not centre or metres(centre, {"lat": loc["lat"], "lng": loc["lng"]}) <= 6000)):
            return {"name": name, "type": "Street", "address": res.get("formatted_address", name),
                    "lat": loc["lat"], "lng": loc["lng"], "types": "route", "signals": [], "open_now": None,
                    "hours_en": "", "hours_zh": "", "photo_ref": "", "maps": "", "periods": None,
                    "utc_offset": None, "website": "", "rating": None, "reviews": None, "summary": "",
                    "free_entry": False, "restroom": None, "snippets": ""}
    return None


# ------------------------------------------------------------------ plan
EVENTS_ASK = re.compile(r"\bevents?\b|book ?clubs?|reading groups?|author (talks?|events?|readings?)|\bsignings?\b|"
                        r"poetry (night|reading)|open mic|literary events?|readings\b|活动|读书会|签售|分享会|讲座|沙龙|朗读|诗会", re.I)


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
                              low)) or walk or bool(EVENTS_ASK.search(text))
    return {"in_scope": in_scope, "walk": walk, "location": location,
            "purpose": "laptop" if laptop else "read", "free": free, "queries": queries[:2],
            "mood": "", "lang": "zh" if is_chinese(text) else "en",
            "group": bool(re.search(r"friends?|group|together|classmates?|colleagues?|\bwe\b|朋友|一起|小组|同学|同事|我们|几个人", low))}


def make_plan(text: str) -> dict:
    p = extract_json(asi1(PLAN_PROMPT, text)) or heuristic_plan(text)
    p.setdefault("lang", "zh" if is_chinese(text) else "en")
    p["lang"] = "zh" if p["lang"] == "zh" or is_chinese(text) else "en"
    p["queries"] = [q for q in (p.get("queries") or []) if isinstance(q, str) and q.strip()][:2] or ["independent bookshop"]
    p["location"] = (p.get("location") or p.get("area") or "").strip()
    p["purpose"] = p.get("purpose") if p.get("purpose") in ("read", "laptop", "chat", "browse") else "read"
    p["free"] = bool(p.get("free"))
    p["group"] = bool(p.get("group")) or bool(re.search(r"朋友|一起|小组|同学|同事|几个人|with (my |some |a )?friends|study group", text, re.I))
    p["events"] = bool(p.get("events")) or bool(EVENTS_ASK.search(text))
    if p["free"]:  # free means no purchase needed: libraries first, no cafés
        p["queries"] = ["public library"] + [q for q in p["queries"]
                                             if not re.search(r"caf|coffee|bar|tea", q, re.I)][:1]
    elif p["events"] and not any(re.search(r"event|club|talk|reading", q, re.I) for q in p["queries"]):
        p["queries"] = (p["queries"][:1] + ["bookshop author events book club"])[:2]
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
        if today.lower() == "closed" or today == "休息":  # "Closed now · today Closed" read badly
            status = "今天不开门" if zh else "Closed today"
        elif today:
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
OPEN_CLAIM = re.compile(r"open (right )?now|currently open|are (both |all )?open|is open|营业中|正在营业|开着|開著|營業中", re.I)
# Any word for quiet in the opening sentence. When a pick is tagged "busy or loud at times", the sentence must
# also say so; patterns for "both are quiet" missed "for their quiet atmospheres", so any quiet word counts.
QUIET_WORD = re.compile(r"安静|安靜|清静|宁静|寧靜|quiet|calm|peaceful|tranquil", re.I)
NOISE_WORD = re.compile(r"吵|人多|热闹|熱鬧|busy|loud|noisy|crowded", re.I)
# Sites Google sometimes lists for a shop that are not the shop's own (a Zhihu question was once given as
# a Beijing bookshop's website).
NOT_OWN_SITE = re.compile(r"zhihu\.com|baidu\.com|dianping\.com|meituan\.com|tripadvisor\.|yelp\.|wikipedia\.org|"
                          r"google\.|timeout\.com|foursquare\.com|mafengwo\.|xiaohongshu\.com", re.I)


TRACE: list[str] = []  # notes for the Agentverse log, written by the pipeline, printed after each answer
GENERIC = {"book", "books", "bookshop", "bookstore", "shop", "store", "the", "and", "cafe", "coffee", "library",
           "london", "paris", "tokyo", "new", "york", "city", "house", "company", "ltd"}


def own_site(url: str, name: str = "") -> str:
    """Only a site that is plainly the place's own. Google often lists a portal or an article for small shops
    (a Zhihu question, a news site's book channel, a science-site article for three Beijing bookshops), so the
    web address has to carry the place's name: a word of it, or its initials (welbooks for West End Lane Books).
    A name with no Latin letters cannot be checked this way, so no link is given."""
    if not url or NOT_OWN_SITE.search(url):
        return ""
    m = re.match(r"https?://([^/?#]+)(/[^?#]*)?", url, re.I)
    if not m:
        return ""
    host, path = m.group(1).lower(), (m.group(2) or "").lower()
    words = [w for w in re.findall(r"[a-z0-9]+", name.lower().replace("'", ""))]
    keys = [w for w in words if len(w) >= 4 and w not in GENERIC]
    initials = "".join(w[0] for w in words)[:3]
    social = re.search(r"(instagram|facebook|linktr)\.", host)
    where = path if social else host
    if any(k in where for k in keys) or (len(initials) == 3 and initials in re.sub(r"^www\.", "", host)):
        return url
    return ""


def drop_open_claim(why: str) -> str:
    """Remove only the clause that calls a place open when the live data says it is not, keep the rest
    ("X is open now until 6 PM, and reviews call it peaceful" keeps "reviews call it peaceful")."""
    out = []
    for sent in re.split(r"(?<=[.。!！?？])\s*", why):
        if not sent or not OPEN_CLAIM.search(sent):
            out.append(sent)
            continue
        bits = [b for b in re.split(r",\s*|;\s*|\s+and\s+|\s+but\s+|，|；|并且|而且|但", sent)
                if b.strip() and not OPEN_CLAIM.search(b)]
        if bits:
            s = ", ".join(b.strip().rstrip(".。") for b in bits)
            s = s[0].upper() + s[1:]
            out.append(s + ("。" if re.search(r"[\u4e00-\u9fff]", s) else "."))
    return " ".join(out).strip()


KIND_WORDS = (("librar", "图书馆", "圖書館"), ("book", "书店", "書店"), ("café", "cafe", "coffee", "tea house", "咖啡"), ("park", "garden", "公园"))


def kind_of(c: dict) -> str:
    """Rough kind from Google's type label: book, library, cafe, park, or '' (anything else)."""
    t = (c.get("type") or "").lower()
    for k, words in zip(("library", "book", "cafe", "park"), KIND_WORDS):
        if any(w in t for w in words):
            return k
    return ""


def laptop_tip(picks: list[dict], zh: bool) -> str:
    """The laptop reminder fits what was picked: a library is not a café (a tester got the café line under two libraries)."""
    if picks and all(kind_of(p) == "library" for p in picks):
        return ("带电脑的话：图书馆一般可以用电脑，但插座座位常常先到先得，有的馆要预约或限时，请以馆内规定为准。" if zh
                else "Bringing a laptop: libraries usually allow them, but seats with plugs go first and some need booking.")
    return ("带电脑的话：很多咖啡馆会限时或限制笔记本，插座和规定请以店内为准。" if zh
            else "Bringing a laptop: many cafés limit laptop time or seats, so check the house rules on arrival.")


def code_why(c: dict, zh: bool) -> str:
    """A reason made only from facts, for when the model gave none."""
    said = [REVIEW_SIGNALS[s][2 if zh else 1] for s in c.get("signals", []) if s != "noisy"]
    if said:
        return ("真实评论提到：" + "、".join(said) + "。") if zh else ("Reviews mention: " + ", ".join(said) + ".")
    return c.get("summary") or ""


# Country names as Google writes them in Chinese, for cleaning Latin-script addresses (and nothing else: a
# building name in Chinese at the end of an address must stay).
CN_COUNTRIES = "英国|英國|美国|美國|日本|法国|法國|德国|德國|中国|中國|台湾|台灣|香港|新加坡|韩国|韓國|意大利|西班牙|加拿大|澳大利亚|澳大利亞|荷兰|荷蘭|爱尔兰|愛爾蘭"


def clean_address(addr: str) -> str:
    """A place found only by the Chinese-language search comes back as "72 Heath St, London NW3 1DN英国": in a
    Latin-script address, drop the country name Google wrote in Chinese at either end."""
    if re.search(r"[A-Za-z]{3}", addr):
        addr = re.sub(rf"[,，\s]*(?:{CN_COUNTRIES})\s*$", "", addr)
        addr = re.sub(rf"^(?:{CN_COUNTRIES})[,，\s]*(?=[A-Za-z0-9])", "", addr)
    return addr.strip()


def to_candidate(p: dict) -> dict:
    loc = p.get("location", {})
    types = " ".join(p.get("types", []))
    return {
        "name": p.get("displayName", {}).get("text", ""),
        "type": p.get("primaryTypeDisplayName", {}).get("text", ""),
        "address": clean_address(p.get("formattedAddress") or p.get("shortFormattedAddress", "")),
        "rating": p.get("rating"), "reviews": p.get("userRatingCount"),
        "summary": p.get("editorialSummary", {}).get("text", ""),
        "maps": p.get("googleMapsUri", "").split("&g_mp=")[0],  # drop Google's long tracking suffix
        "lat": loc.get("latitude"), "lng": loc.get("longitude"),
        "open_now": (p.get("currentOpeningHours") or {}).get("openNow"),
        "hours_en": open_status(p, "en"), "hours_zh": open_status(p, "zh"),
        "free_entry": "library" in types or "museum" in types,
        "restroom": p.get("restroom"),
        "signals": review_signals(p),
        "snippets": review_snippets(p),
        "periods": (p.get("regularOpeningHours") or {}).get("periods"),
        "utc_offset": p.get("utcOffsetMinutes"),
        "photo_ref": ((p.get("photos") or [{}])[0]).get("name", ""),
        "website": own_site(p.get("websiteUri", ""), p.get("displayName", {}).get("text", "")),
        "types": types,
    }


def zh_query(q: str) -> str:
    q = q.lower()
    for pat, zh in (("second|used", "二手书店"), ("book", "独立书店"), ("librar", "图书馆"),
                    ("coffee|caf", "独立咖啡馆"), ("galler", "美术馆")):
        if re.search(pat, q):
            return zh
    return ""


def area_keys(location: str, area: dict | None) -> list[str]:
    """Ways a district's name shows up in an address: "jingan" for Jing'an / Jing An Qu, "静安" for 静安区."""
    keys = set()
    for s in (location.split(",")[0], (area or {}).get("name", "")):
        k = re.sub(r"(district|ward|qu)$", "", re.sub(r"[^a-z]", "", s.lower()))
        if len(k) >= 4:
            keys.add(k)
    keys.update(re.findall(r"([一-鿿]{2})新?[区區]", location))
    return sorted(keys)


def in_area(c: dict, keys: list[str]) -> bool:
    addr = c.get("address", "")
    flat = re.sub(r"[^a-z]", "", addr.lower())
    return any((k in flat) if k.isascii() else (k in addr) for k in keys)


def search_places(plan: dict) -> list[dict]:
    seen, out = set(), []
    searches = [(f"{q} in {plan['location']}", "en") for q in plan["queries"]]
    if plan.get("lang") == "zh":  # Chinese-language requests: also ask Google in Chinese, which finds more local shops
        searches += [(f"{plan['location']} {zh_query(q)}", "zh-CN") for q in plan["queries"] if zh_query(q)]
    # The named area is looked up first. When it is a neighbourhood or a city district rather than a whole city,
    # the searches lean towards it and picks must stay near it ("near Bloomsbury" once returned a shop by
    # Leicester Square; "Jing'an" twice came back with shops in Huangpu and Xuhui).
    area = find_place(plan["location"])
    types = area.get("types", "") if area else ""
    local = bool(area) and not re.search(r"locality|administrative_area|country|postal_town|colloquial_area", types)
    district = bool(area) and not local and re.search(r"sublocality|administrative_area_level_[23]", types) \
        and not re.search(r"\blocality\b|administrative_area_level_1|country", types)
    bias = None
    if local or district:
        bias = {"circle": {"center": {"latitude": area["lat"], "longitude": area["lng"]},
                           "radius": 1500.0 if local else 2500.0}}
    results = pmap(lambda s: google_post(PLACES_URL, dict({"textQuery": s[0], "languageCode": s[1], "pageSize": 12},
                                                          **({"locationBias": bias} if bias else {})),
                                         SEARCH_FIELDS) or {}, searches)
    for payload in results:
        for p in payload.get("places", []):
            name = p.get("displayName", {}).get("text", "")
            if (not name or p["id"] in seen or p.get("businessStatus") == "CLOSED_PERMANENTLY"
                    or CHAINS.search(name) or NOISE.search(name)):
                continue
            seen.add(p["id"])
            out.append(to_candidate(p))
    # Asked for books: a park or a mall is not an answer. Better to say nothing was found.
    if all(re.search(r"book|librar", q, re.I) for q in plan["queries"]):
        out = [c for c in out if re.search(r"book_store|library", c.get("types", ""))]
    if local and out:
        close = [c for c in out if c["lat"] is not None and metres(area, c) <= 1600]
        out = close if len(close) >= 2 else out
    elif district and out:
        close = [c for c in out if c["lat"] is not None and metres(area, c) <= 3500]
        out = close if len(close) >= 2 else out
    # Inside a named district means the address says so: 3.5 km from Jing'an's centre already reaches Huangpu.
    keys = area_keys(plan["location"], area) if district else []
    for c in out:
        c["in_area"] = bool(keys) and in_area(c, keys)
    # Asked for a café, a library or a bookshop by name: that kind first, and only that kind when two of them fit
    # ("a quiet café in Hampstead" had come back with a library on top; "a Jing'an bookshop" with a café).
    # The kind counts for more than the district line: a bookshop just over it beats a café inside it.
    want = plan.get("want")
    fits = (lambda c: kind_of(c) == want) if want else (lambda c: True)
    if district and sum(1 for c in out if c["in_area"] and fits(c)) >= 2:
        out = [c for c in out if c["in_area"]]
    if want:
        same = [c for c in out if fits(c)]
        out = same if len(same) >= 2 else same + [c for c in out if not fits(c)]
    if plan["free"]:
        free = [c for c in out if c["free_entry"]]
        out = free or out
    # Places open right now first; keep Google's relevance order otherwise. For laptop users, places whose
    # reviews mention a no-laptop rule or a time limit go last; for groups, places reviewed as group-friendly go first.
    laptop, group, events = plan.get("purpose") == "laptop", bool(plan.get("group")), bool(plan.get("events"))
    # Asked for events: places whose reviews mention readings or book clubs come first, open or not,
    # since an event is usually in the evening or on another day.
    out.sort(key=lambda c: (0 if c.get("in_area") or not keys else 1,
                            0 if not want or kind_of(c) == want else 1,
                            0 if events and "events" in c["signals"] else 1,
                            0 if c["open_now"] else (1 if c["open_now"] is None else 2),
                            1 if laptop and {"no_laptop", "time_limit"} & set(c["signals"]) else 0,
                            0 if group and "group" in c["signals"] else 1))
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
    user = (f"LANG: {plan['lang']}\nPURPOSE: {plan['purpose']}\nFREE ONLY: {plan['free']}\nGROUP: {plan.get('group', False)}\n"
            f"EVENTS: {plan.get('events', False)}\n"
            f"REQUEST: {text}\nMOOD: {plan.get('mood', '')}\nCANDIDATES:\n" + "\n".join(lines))
    data = extract_json(asi1(PICK_PROMPT, user)) or {}
    picks = []
    for item in data.get("picks", [])[:3]:
        try:
            c = dict(cands[int(item["n"]) - 1])
        except Exception:
            continue
        why = re.sub(r"[!！]", "。" if plan["lang"] == "zh" else ".", str(item.get("why", "")).strip())
        c["why"] = (drop_open_claim(why) if c.get("open_now") is not True else why) or code_why(c, plan["lang"] == "zh")
        if c["name"] not in [p["name"] for p in picks]:
            picks.append(c)
    # A reason that argues against the place ("not suited to long writing sessions") means it should not be
    # picked at all: a writer was once offered exactly that. Drop such picks unless nothing else is left.
    against = re.compile(r"不适合|不太适合|不適合|不建议|not (?:suit|ideal|great|recommended|a good)|isn't (?:suit|ideal|great)", re.I)
    kept = [p for p in picks if not against.search(p.get("why", ""))]
    if kept and len(kept) < len(picks):
        TRACE.append(f"pick: dropped {[p['name'] for p in picks if p not in kept]} (reason argued against the request)")
        picks = kept
    # The model sometimes stops at one place when others fit as well. Add the next best candidate, with a
    # reason made only from its own facts, so the user has a choice and the walk button means something.
    if len(picks) == 1 and len(cands) >= 2:
        zh = plan["lang"] == "zh"
        # Same kind as the model's pick: someone who asked for a bookshop should not get a restaurant as the extra.
        rest = [c for c in cands if c["name"] != picks[0]["name"] and code_why(c, zh)
                and kind_of(c) and kind_of(c) == kind_of(picks[0])]
        if rest:
            picks.append(dict(rest[0], why=code_why(rest[0], zh)))
    if not picks:  # model unavailable: open + well-reviewed first, honest default text
        ranked = sorted(cands, key=lambda c: ((c["open_now"] is True),
                                              (c.get("rating") or 0) * math.log((c.get("reviews") or 1) + 1)),
                        reverse=True)
        picks = [dict(c, why="") for c in ranked[:3]]
    reply = str(data.get("reply", "")).strip()
    # Opening status is a fact, so code checks the model's sentence against it ("both open now" was once said
    # of two shops the cards showed as closed). If the sentence claims open and a pick is not, code rewrites it.
    claims_open = OPEN_CLAIM.search(reply)
    if claims_open and any(p.get("open_now") is not True for p in picks):
        zh = plan["lang"] == "zh"
        shut = [p["name"] for p in picks if p.get("open_now") is False]
        if shut:
            reply = (f"这几处符合你的要求。现在关着的：{'、'.join(shut)}，卡片上有今天的营业时间。" if zh
                     else f"These fit what you asked for. Closed right now: {', '.join(shut)}; the cards show today's hours.")
        else:
            reply = "这几处符合你的要求，营业时间见卡片。" if zh else "These fit what you asked for; the cards show their hours."
    # Same for quietness: "both are quiet" was once said while a card showed "busy or loud at times".
    loud = [p["name"] for p in picks if "noisy" in (p.get("signals") or [])]
    if loud and QUIET_WORD.search(reply) and not NOISE_WORD.search(reply):
        zh = plan["lang"] == "zh"
        TRACE.append(f"pick: reply said quiet, but reviews of {loud} mention noise")
        reply = (f"这{'家' if len(picks) == 1 else '两处' if len(picks) == 2 else '几处'}符合你的要求；不过{'、'.join(loud)}的评论提到有时人多或吵。" if zh
                 else f"{'This fits' if len(picks) == 1 else 'These fit'} what you asked for, though reviews of {', '.join(loud)} mention it gets busy or loud at times.")
    return reply, picks


def events_lines(picks: list[dict], plan: dict) -> list[str]:
    """Asked for events: Google has no calendars, so point to each place's own website and say so plainly."""
    if not plan.get("events"):
        return []
    zh = plan["lang"] == "zh"
    lines = ["", "我看不到具体的活动日历，下面是各家在 Google 上登记的网站，日期和报名以那里为准：" if zh
             else "I can't see event calendars, so here are the websites they list on Google, for dates and booking:"]
    sites = [f"• {p['name']}：{p['website']}" if zh else f"• {p['name']}: {p['website']}"
             for p in picks if p.get("website")]
    return lines + sites if sites else ["", (("这家" if len(picks) == 1 else "这几家") + "在 Google 上没有登记网站，活动信息可以到店问问。") if zh
                                        else ("It lists no website on Google" if len(picks) == 1 else "None of these list a website on Google") + ": ask in the shop about events."]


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
        lines.append(laptop_tip(picks, zh))
    lines += events_lines(picks, plan)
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


def format_walk(stops: list[dict], lang: str, card_out: list | None = None) -> str:
    zh = lang == "zh"
    route = order_stops([s for s in stops if s.get("lat") is not None])
    if len(route) < 2:
        # One place is not a walk (a tester got a one-stop "route" whose map link opened in North America).
        if not route:
            return ("还没有可以串成路线的地点。告诉我城市和街区，我先帮你找几家。" if zh else
                    "There are no places to put in a walk yet. Tell me a city and neighbourhood and I'll find some first.")
        s = route[0]
        link = s.get("maps") or f"https://www.google.com/maps/search/?api=1&query={s['lat']},{s['lng']}"
        return (f"这次附近只找到一家合适的：{s['name']}，一个地方串不成路线。\n地图：{link}\n\n"
                "想要一条路线的话，换个说法再找一次（比如“附近安静的书店或咖啡馆”），或者说“惊喜路线”加城市名。" if zh else
                f"Only one place fit this time ({s['name']}), and one place isn't a walk.\nMap: {link}\n\n"
                "For a walk, ask again a little wider (\"quiet bookshops or cafés nearby\"), or say \"surprise route\" and a city.")
    lines = ["按这个顺序走，回头路最少：" if zh else "Here's the walk, ordered to avoid back-tracking:", ""]
    kids = []
    total = longest = 0
    for i, s in enumerate(route):
        hours = s.get("hours_zh" if zh else "hours_en")
        lines.append(f"{i + 1}. {s['name']} — {s['address']}" + (f"（{hours}）" if zh and hours else
                                                                   f" ({hours})" if hours else ""))
        kids.append({"type": "heading", "value": f"{i + 1}. {s['name']}", "level": 3})
        kids.append({"type": "text", "value": " · ".join(x for x in [hours, s.get("address", "")] if x), "style": "muted"})
        if i + 1 < len(route):
            mins = walk_minutes(s, route[i + 1])
            if mins is not None:
                total += mins
                longest = max(longest, mins)
                nxt = route[i + 1]["name"]  # a tester read the old line as the time to reach this stop
                lines.append(f"   🚶 步行约 {mins} 分钟到 {nxt}" if zh else f"   🚶 about {mins} min walk to {nxt}")
                kids.append({"type": "badge", "variant": "info",
                             "label": f"↓ 步行约 {mins} 分钟到下一站" if zh else f"↓ {mins} min walk to the next stop"})
    if total:
        lines += ["", f"路上一共走约 {total} 分钟。" if zh else f"About {total} min of walking in total."]
    pts = "/".join(f"{s['lat']},{s['lng']}" for s in route)
    link = f"https://www.google.com/maps/dir/{pts}/data=!4m2!4m1!3e2"
    lines += ["", ("在 Google 地图里打开整条路线：" if zh else "Open the whole walk in Google Maps: ") + link]
    # A 50-minute leg is a trek, not a stroll (a tester got two Shanghai shops 50 minutes apart): say so,
    # and give the same stops by public transport.
    far = ""
    if longest > 25:
        transit = f"https://www.google.com/maps/dir/{pts}/data=!4m2!4m1!3e3"
        far = (f"有一段要走约 {longest} 分钟，嫌远可以坐公交或地铁：{transit}" if zh
               else f"One leg is about {longest} min on foot. By bus or train instead: {transit}")
        lines += ["", far]
    if card_out is not None and len(route) >= 2:
        if far:
            kids.append({"type": "text", "value": far, "style": "muted"})
        kids.append({"type": "button", "label": "再来一条惊喜路线" if zh else "Now surprise me", "primary": True,
                     "action": {"selection": {"action": "pi_surprise"}}})
        card_out.append(("custom", {"root": {
            "type": "section", "title": "你的步行路线" if zh else "Your walk",
            "subtitle": (f"共 {len(route)} 站 · 步行约 {total} 分钟" if zh
                         else f"{len(route)} stops · about {total} min on foot"), "children": kids}}))
        # The card carries the stops; the text only needs the map link.
        return (f"排好了，{len(route)} 站，一共步行约 {total} 分钟。\n\n在 Google 地图里打开：{link}" if zh
                else f"Here's your walk: {len(route)} stops, about {total} min on foot.\n\nOpen it in Google Maps: {link}") \
            + (f"\n\n{far}" if far else "")
    return "\n".join(lines)


def walk_reply(state: dict, stops: list[dict], lang: str) -> str:
    out = [] if CARDS_ON else None
    text = format_walk(stops, lang, out)
    if out:
        state["_card"] = out[0]
    return text


# ------------------------------------------------------------------ book walks
BOOK_HINT = re.compile(r"《[^》]+》|\b(based on|inspired by|novel|literary walk|book[- ]themed|from the book)\b"
                       r"|小说|书里|书中|(根据|按照|跟着).{0,15}(书|小说)(?![店馆])", re.I)


def pmap(fn, items):
    """Run blocking calls in parallel; fall back to one by one if threads are not allowed."""
    items = list(items)
    try:
        with ThreadPoolExecutor(max_workers=8) as ex:
            return list(ex.map(fn, items))
    except RuntimeError:
        return [fn(x) for x in items]


STAY_MIN = {"bookshop": 30, "cafe": 40, "park": 20, "landmark": 20, "museum": 20, "library": 30, "other": 20}
ROUTE_FIELDS = SEARCH_FIELDS + ",places.regularOpeningHours"

BOOK_PROMPT = RULES + """
Task: design a walk through a real city based on a book, using ONLY the SOURCE text below
(Wikipedia articles about the book and its author). Do not use your own memory of the book.
Reply ONLY with JSON:
{"city": "<city, country in English: the one the user named, otherwise where the book is mainly set>",
 "stops": [{"name": "<real place that still exists>", "query": "<Google Maps search query including the city>",
            "kind": "bookshop"|"cafe"|"park"|"landmark"|"museum"|"library"|"other",
            "quote": "<3-15 words copied character-for-character from SOURCE that name this place>",
            "link": "<one sentence in LANG saying how the place relates to the book or author, only what SOURCE says>"}]}
Up to 5 stops, all in the same city. Every stop MUST be named in SOURCE and its quote must be an exact
copy from SOURCE. Choose specific places (a street, park, square, building), not whole districts.
A landmark the characters see or hear counts (a clock tower whose chimes mark the day, a bridge they cross).
First take places from the BOOK ARTICLE where the story itself happens. Use places from the AUTHOR
ARTICLE only if the book article gives fewer than 3, and then say in "link" that it is about the
author's life, not the story. Skip places tied to the book only through films, stage plays, theme parks,
fan gatherings, shops or merchandise: the walk is about the book. When a station or building appears in
the story (for example a platform the characters leave from), the link must say what happens there in the
story. If SOURCE names fewer real places, return fewer; if none, return "stops": []."""

WIKI_API = "https://en.wikipedia.org/w/api.php"


def wiki_text(query: str, chars: int, exact: str = "") -> tuple[str, str]:
    """Plain text of an English Wikipedia article (free, no key): the page titled `exact` if it
    exists, otherwise the best search match for `query`."""
    base = {"action": "query", "prop": "extracts", "explaintext": 1, "redirects": 1, "format": "json"}
    tries = ([{"titles": exact}] if exact else []) + [{"generator": "search", "gsrsearch": query, "gsrlimit": 1}]
    for extra in tries:
        try:
            r = requests.get(WIKI_API, timeout=4, headers={"User-Agent": "PaperIsleGuide/0.4 (hackathon agent)"},
                             params={**base, **extra})
            for p in ((r.json().get("query") or {}).get("pages") or {}).values():
                body = p.get("extract") or ""
                if len(body) > 400 and "may refer to" not in body[:200]:
                    return p.get("title", ""), place_passages(body, chars)
        except Exception:
            pass
    return "", ""


PLACE_CUE = re.compile(r"\b(Street|Square|Park|Road|Bridge|Station|Abbey|Gardens?|Lane|Avenue|Cathedral|Church|Museum|"
                       r"Hotel|Caf[eé]|Market|Palace|Tower|Hill|Quay|Embankment|Circus|Boulevard|Rue|Place|Plaza|"
                       r"Temple|Library|Theatre|Cemetery|Harbou?r|Pier|District|Quarter|Ben|Gate|Mews|Row|Terrace|Crescent|"
                       r"Westminster|Whitehall|Piccadilly|Strand|Mayfair|Soho|Bloomsbury)\b")


def place_passages(extract: str, chars: int) -> str:
    """The article's opening plus the paragraphs that name places, so plot locations are not cut off."""
    paras = [p.strip() for p in extract.split("\n") if len(p.strip()) > 40]
    out, used = [], 0
    for i, p in enumerate(paras):
        if i < 2 or PLACE_CUE.search(p):
            p = p[:1500]
            if used + len(p) > chars:
                break
            out.append(p)
            used += len(p)
    return "\n".join(out)


def english_title(title: str) -> str:
    """A Chinese book title -> its English Wikipedia title, via zh.wikipedia language links."""
    try:
        r = requests.get("https://zh.wikipedia.org/w/api.php", timeout=3,
                         headers={"User-Agent": "PaperIsleGuide/0.4 (hackathon agent)"},
                         params={"action": "query", "generator": "search", "gsrsearch": title, "gsrlimit": 1,
                                 "prop": "langlinks", "lllang": "en", "redirects": 1, "format": "json"})
        for p in ((r.json().get("query") or {}).get("pages") or {}).values():
            for ll in p.get("langlinks") or []:
                return ll.get("*") or title
    except Exception:
        pass
    return title


def _norm(s: str) -> str:
    s = s.lower().replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", s).strip()


def grounded(stop: dict, source: str) -> bool:
    """The quote must really be in the Wikipedia text and must mention the place."""
    quote = _norm(str(stop.get("quote", "")))
    if len(quote) < 8 or quote not in source:
        return False
    words = [w for w in re.findall(r"[\w']+", _norm(str(stop.get("name", "")))) if len(w) >= 4
             and w not in ("street", "road", "square", "station", "london", "city")]
    return not words or any(w in quote for w in words)


PLACE_NAME = re.compile(r"\b((?:St\.? )?(?:[A-Z][a-z']+ ){1,3}(?:Street|Road|Square|Park|Gardens|Bridge|Gate|Lane|Place|Row|Terrace|"
                        r"Hill|Abbey|Cathedral|Station|Palace|Embankment|Market|Theatre|Mews|Circus|Ben|Tower|Hall))\b")


def code_places(book_text: str, city: str, lang: str) -> list[dict]:
    """Place names found by code in the book's own article ('Bond Street', 'Big Ben'), each with the sentence it
    appears in as its quote. Used when the model proposes too few stops: grounded by construction."""
    out, seen = [], set()
    for sent in re.split(r"(?<=[.!?])\s+", book_text):
        for m in PLACE_NAME.finditer(sent):
            # A capital at the start of a sentence is not part of the name ("As Big Ben towers over…").
            name = re.sub(r"^((The|A|An|As|In|On|At|When|While|Then|And|But|From|Of|To|Near|Like|Her|His|Their) )+", "",
                          m.group(1).strip())
            if len(name.split()) < 2 or name.lower() in seen or name.startswith("Project "):
                continue
            before = sent[: m.start(1)].rstrip()
            if re.search(r"(\bof|[\"'“])$", before):  # part of a story title ("The Problem of Thor Bridge")
                continue
            seen.add(name.lower())
            words = sent.split()
            i = next((k for k, w in enumerate(words) if name.split()[-1] in w), 0)
            quote = " ".join(words[max(0, i - 6): i + 4])  # up to ten words around the name, copied as written
            out.append({"name": name, "query": f"{name}, {city}", "kind": "landmark", "quote": quote,
                        "link": (f"维基百科书目条目里提到了这里：“{quote}”" if lang == "zh"
                                 else f"Named in the Wikipedia article on the book: “{quote}”")})
    return out[:4]


def book_meta(title: str) -> dict | None:
    """Check the book against Open Library (free, no key): real title, author, first year."""
    try:
        r = requests.get("https://openlibrary.org/search.json", timeout=3, params={
            "title": title, "limit": 1, "fields": "title,author_name,first_publish_year"},
            headers={"User-Agent": "PaperIsleGuide/0.3 (hackathon agent)"})
        docs = r.json().get("docs") or []
        if docs:
            d = docs[0]
            return {"title": re.sub(r"\s*[\[(][^\])]*[\])]\s*$", "", d.get("title") or ""), "author": (d.get("author_name") or [""])[0],
                    "year": d.get("first_publish_year")}
    except Exception:
        pass
    return None


STREET_WORDS = re.compile(r"\b(street|st|road|rd|lane|square|avenue|row|park|gardens?|bridge|court|place|mews|quay|gate|terrace|crescent|hill|close|way|green|walk|embankment|gardens)\b", re.I)
# A query that names a venue ("The Sherlock Holmes pub, Northumberland Street") asks for that venue, so the
# business is the answer even though a street is named.
VENUE_WORDS = re.compile(r"\b(shop|store|market|pub|inn|tavern|bar|caf[eé]|restaurant|hotel|museum|gallery|theatre|theater|"
                         r"cinema|library|bookshop|bookstore|church|cathedral|abbey|chapel|school|college|hospital|club)\b", re.I)


def find_place(query: str, centre: dict | None = None) -> dict | None:
    body = {"textQuery": query, "languageCode": "en", "pageSize": 6}
    street_like = bool(STREET_WORDS.search(query)) and not VENUE_WORDS.search(query)
    if centre and street_like:
        # Street names repeat across a big city, and the famous one is not always the one Google calls by that
        # exact name (Mayfair's is "New/Old Bond Street", so "Bond Street" matched Chiswick twice). So a street,
        # square or park is only searched for inside a box about 4.5 km around the city centre.
        dlat, dlng = 0.0405, 0.0405 / max(0.2, math.cos(math.radians(centre["lat"])))
        body["locationRestriction"] = {"rectangle": {
            "low": {"latitude": centre["lat"] - dlat, "longitude": centre["lng"] - dlng},
            "high": {"latitude": centre["lat"] + dlat, "longitude": centre["lng"] + dlng}}}
    elif centre:
        body["locationBias"] = {"circle": {"center": {"latitude": centre["lat"], "longitude": centre["lng"]},
                                           "radius": 6000.0}}
    payload = google_post(PLACES_URL, body, ROUTE_FIELDS) or {}
    places = [p for p in payload.get("places") or [] if p.get("businessStatus") != "CLOSED_PERMANENTLY"]
    if not places:
        return None
    # A street or square must not resolve to its tube station or to a company registered there.
    wants_station = bool(re.search(r"station|platform", query, re.I))
    stations = {"subway_station", "train_station", "transit_station", "bus_station", "bus_stop"}
    clean = [p for p in places if wants_station or not (
        set(p.get("types") or []) & stations
        or re.search(r"\b(ltd|llp|limited)\b",
                     p.get("formattedAddress", "") + " " + p.get("displayName", {}).get("text", ""), re.I))]
    # A street, square or park must not resolve to a shop that merely has the street in its name
    # ("Bond Street" once became a fashion store on New Bond Street).
    if street_like:
        # A street, square or park must resolve to the street, square or park itself, never to a business
        # that sits on it or carries its name: "Hyde Park Gate" became the Dutch embassy at No. 38, "York Mews"
        # a shop called "Mews" in Waterloo, "New Bond Street" an office on Conduit Street.
        # 1. A house number in the query ("221B Baker Street") asks for that address: take what is there.
        num = re.match(r"\s*(\d+[a-z]?)\b", query, re.I)
        if num:
            at = [p for p in places if re.match(rf"\s*{re.escape(num.group(1))}\b", p.get("formattedAddress", ""), re.I)]
            if at:
                clean = at
        if not num or not at:
            # 2. Otherwise only a street, park or square, or a landmark with no opening hours (a blue plaque,
            #    a monument). Anything with opening hours is a business, and a business is not a street.
            places_geo = {"route", "park", "plaza", "neighborhood", "sublocality", "natural_feature"}
            landmark = {"tourist_attraction", "historical_landmark", "point_of_interest_landmark", "monument"}
            real = [p for p in places if set(p.get("types") or []) & places_geo
                    or (set(p.get("types") or []) & landmark and not p.get("currentOpeningHours")
                        and not p.get("regularOpeningHours"))]
            # 3. Next best is the station named after the street: Google lists Mayfair's street only as New and
            #    Old Bond Street, but its "Bond Street" station stands at the top of it.
            base = re.sub(r",.*", "", query).strip().lower()
            named_station = [p for p in places if set(p.get("types") or []) & stations
                             and p.get("displayName", {}).get("text", "").lower().startswith(base)]
            # The name itself must match: the words before the street word ("Hyde" in "Hyde Park Gate") have to
            # be in the result's name ("Hyde Park Gate" had become Victoria Gate in Bayswater).
            lead = street_lead(query)
            real = [p for p in real if street_name_ok(query, p.get("displayName", {}).get("text", ""))]
            clean = real or named_station
            if not clean:
                # Text search found only businesses on that street. Ask Google's geocoder for the street itself.
                street = geocode_street(query, centre)
                if street:
                    return street
                TRACE.append(f"book: {query!r} matched only businesses on Google, left out")
                return None
    cands = [c for c in (to_candidate(p) for p in (clean or places)) if c["name"] and c["lat"] is not None]
    if centre and cands:
        near = [c for c in cands if metres(centre, c) <= 12000] or cands
        # A street or square name repeats across a big city (London has a Bond Street in Mayfair and one in
        # Stratford): take the one nearest the centre. Anything else keeps Google's best match inside the city.
        if street_like:
            near.sort(key=lambda c: metres(centre, c))
        cands = near
    best = cands[0] if cands else None
    if best and street_like:
        if num and at:  # call it by the address asked for, not Google's label ("Plaque: Sherlock Holmes")
            best["name"] = re.sub(r",.*", "", query).strip()
        elif "route" in best.get("types", "") or (STREET_WORDS.search(best["name"]) and not VENUE_WORDS.search(best["name"])):
            # a street's own address can read like a house ("New Bond Street" at "37 Conduit St")
            best["address"] = ", ".join([best["name"]] + best["address"].split(", ")[-2:])
    return best


def bookshop_near(stop: dict, taken: set) -> dict | None:
    payload = google_post(PLACES_URL, {
        "textQuery": "independent bookshop", "languageCode": "en", "pageSize": 8,
        "locationBias": {"circle": {"center": {"latitude": stop["lat"], "longitude": stop["lng"]},
                                    "radius": 1500.0}},
    }, ROUTE_FIELDS) or {}
    for p in payload.get("places") or []:
        c = to_candidate(p)
        if (c["name"] and c["name"] not in taken and c["lat"] is not None and not CHAINS.search(c["name"])
                and p.get("businessStatus") != "CLOSED_PERMANENTLY"
                and metres(stop, c) <= 2000):  # "near the end" has to be true
            return c
    return None


def build_book_route(text: str, lang: str, location: str, title: str, author: str) -> dict | None:
    # 1. Facts about the book come from Open Library and Wikipedia, fetched in parallel.
    if is_chinese(title):
        title = english_title(title)
    if is_chinese(author):
        author = ""
    jobs = [("meta", title), ("book", f"{title} {author}".strip())]
    if author:
        jobs.append(("wiki", author))
    jobs.append(("centre", location))
    got = pmap(lambda j: book_meta(j[1]) if j[0] == "meta" else
               (wiki_text(j[1], 7000, exact=title) if j[0] == "book" else
                ((find_place(j[1]) if j[1] else None) if j[0] == "centre" else wiki_text(j[1], 1800))), jobs)
    centre, got = got[-1], got[:-1]
    meta = got[0]
    if meta and author and author.split()[-1].lower() not in str(meta.get("author", "")).lower():
        meta = None  # Open Library found a different book
    wiki_titles = [t for t, body in got[1:] if body]
    labels = ["BOOK ARTICLE", "AUTHOR ARTICLE"]
    source = "\n\n".join(f"[{labels[min(i, 1)]}: {t}]\n{body}" for i, (t, body) in enumerate(got[1:]) if body)
    if not source:
        return None
    # 2. The model may only pick places the source names, quoting it.
    user = f"LANG: {lang}\nCITY GIVEN: {location}\nBOOK: {title}\nAUTHOR: {author}\nREQUEST: {text}\nSOURCE:\n{source}"
    data = extract_json(asi1(BOOK_PROMPT, user, timeout=8)) or {}
    proposed = [s for s in (data.get("stops") or []) if isinstance(s, dict) and s.get("query")][:5]
    if not proposed:  # the model sometimes returns nothing for a book it handled fine a minute earlier: ask once more
        TRACE.append("book: model proposed 0 stops, asking once more")
        user += ("\n\nNOTE: list every specific real place in SOURCE that the story or its title names, even if"
                 " only one or two; landmarks the characters see or hear count.")
        data = extract_json(asi1(BOOK_PROMPT, user, timeout=6)) or {}
        proposed = [s for s in (data.get("stops") or []) if isinstance(s, dict) and s.get("query")][:5]
    src = _norm(source)
    TRACE.append(f"book: model proposed {len(proposed)} stop(s): " + ", ".join(repr(s.get("query")) for s in proposed))
    if len(got) > 1 and got[1][1]:
        # Add the place names code finds in the book's own article (the model returned nothing for Mrs Dalloway
        # about half the time, and never Big Ben, though the article names Bond Street and Big Ben). They are
        # story places, quoted from the article, so they go through the same checks as the model's.
        have = " ".join(str(s.get("query", "")).lower() for s in proposed)
        extra = [s for s in code_places(got[1][1], data.get("city") or location or "", lang) if s["name"].lower() not in have]
        extra = extra[: max(0, 5 - len(proposed))]
        if extra:
            TRACE.append("book: added from the article by code: " + ", ".join(repr(s["name"]) for s in extra))
            proposed += extra
    wanted = [s for s in proposed if grounded(s, src)]  # 3. code checks every quote
    TRACE.extend(f"book: dropped {s.get('query')!r} (quote not in source)" for s in proposed if s not in wanted)
    if not wanted:
        return None
    # 4. Every place must also exist on Google Maps.
    found = pmap(lambda s: find_place(str(s["query"]), centre), wanted)
    TRACE.extend(f"book: dropped {s.get('query')!r} (not on the map)" for s, f in zip(wanted, found)
                 if not f and not any(f"{str(s.get('query'))!r} matched only" in t for t in TRACE))
    stops = []
    for s, f in zip(wanted, found):
        # Same name, or the same spot under another name (221B Baker St and the museum at 221B), counts once.
        if f and f["name"] not in [x["name"] for x in stops] and all(metres(f, x) > 80 for x in stops):
            f["kind"] = s.get("kind") if s.get("kind") in STAY_MIN else "other"
            f["link"] = str(s.get("link", "")).strip()
            stops.append(f)
        elif f:
            TRACE.append(f"book: dropped {s.get('query')!r} (same place as a stop already in the walk: {f['name']!r})")
    # A walk has to be walkable: a stop far from all the others is most likely the wrong place of that name
    # (York Mews in Kentish Town instead of the one by Baker Street). Keep the stops around the best anchor:
    # the one with most others within 2.5 km, and on a tie the one the model named first.
    if len(stops) >= 2:
        def score(s):
            # Most neighbours wins. On a tie, the stop the model named first: it lists the places where the
            # story happens first (a stray match such as a "Mews" shop in Waterloo must not become the anchor).
            return (-sum(1 for x in stops if x is not s and metres(s, x) <= 2500), stops.index(s))
        anchor = min(stops, key=score)
        TRACE.extend(f"book: dropped {s['name']!r} ({metres(anchor, s):.0f} m from {anchor['name']!r})"
                     for s in stops if s is not anchor and metres(anchor, s) > 3000)
        stops = [s for s in stops if s is anchor or metres(anchor, s) <= 3000]
    if not stops:
        return None
    data["book"], data["author"] = title, author
    stops = order_stops(stops)
    shop = bookshop_near(stops[-1], {x["name"] for x in stops})
    title = (meta or {}).get("title") or data.get("book") or ""
    if shop:
        shop["kind"] = "bookshop"
        shop["link"] = (f"一家独立书店，可以问问有没有《{title}》，带一本走。" if lang == "zh"
                        else f"An independent bookshop near the end: ask if they have {title} to take home.")
        stops.append(shop)
    return {"book": title, "author": (meta or {}).get("author") or data.get("author") or "",
            "year": (meta or {}).get("year"), "verified_book": bool(meta), "city": data.get("city") or location,
            "stops": stops, "dropped": len(proposed) - (len(stops) - (1 if shop else 0)),
            "wiki": wiki_titles}


def format_book_route(r: dict, lang: str, compact: bool = False) -> str:
    zh = lang == "zh"
    head = f"《{r['book']}》" if zh else r["book"]
    if r.get("author"):
        head += f" · {r['author']}"
    if r.get("year"):
        head += f"（{r['year']}）" if zh else f" ({r['year']})"
    n = len(r["stops"])
    lines = [head, (f"{r['city']} 的 {n} 站文学漫游，已按顺路排好：" if zh
                    else f"A {n}-stop literary walk in {r['city']}, ordered to avoid back-tracking:"), ""]
    if compact:  # the card carries the details; the names stay in the text for clients that show no card
        lines += [f"{i}. {s['name']}" for i, s in enumerate(r["stops"], 1)] + [""]
    for i, s in enumerate([] if compact else r["stops"], 1):  # with a card, the stops live on the card
        lines.append(f"{i}. {s['name']}")
        if s.get("link"):
            lines.append(f"   📖 {s['link']}")
        hours = s.get("hours_zh" if zh else "hours_en")
        if hours:
            lines.append(f"   🕒 {hours}")
        lines.append(f"   📍 {s['address']}")
        lines.append("")
    wiki = "、".join(r.get("wiki") or []) if zh else ", ".join(r.get("wiki") or [])
    note = (f"每一站和书的关联都出自维基百科条目（{wiki}）原文，代码逐句核对过引文；地点都已用 Google 地图核实"
            if zh else f"Every link to the book comes from the Wikipedia article(s) ({wiki}), with the quote "
                       "checked in code; every place is verified on Google Maps")
    if r.get("verified_book"):
        note += ("；书目信息来自 Open Library。" if zh else "; book details from Open Library.")
    else:
        note += "。" if zh else "."
    if r.get("dropped"):
        note += (f" 模型另外提的 {r['dropped']} 处在原文或地图上对不上，已删掉。" if zh
                 else f" {r['dropped']} other suggested place(s) didn't match the source or the map and were left out.")
    lines.append(note)
    pts = "/".join(f"{s['lat']},{s['lng']}" for s in r["stops"])
    lines.append(("在 Google 地图里看整条路线：" if zh else "See the whole walk in Google Maps: ")
                 + f"https://www.google.com/maps/dir/{pts}/data=!4m2!4m1!3e2")
    lines.append("你几点出发？回一个时间（比如「下午3点」或「现在」），我按最省时、少走路的方式排好每站几点到、待多久，"
                 "并核对到的时候还开不开门。" if zh else
                 "What time will you set off? Reply with a time (e.g. \"3pm\" or \"now\") and I'll plan when you reach "
                 "each stop, how long to stay, the fastest way between them, and check each is still open when you arrive.")
    return "\n".join(lines)


# ------------------------------------------------------------------ timed itinerary
CN_NUM = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
          "十": 10, "十一": 11, "十二": 12}


def parse_time(text: str):
    t = text.lower()
    if re.search(r"\bnow\b|right away|现在|马上|立刻|这就", t):
        return "now"
    m = re.search(r"(\d{1,2})[:：](\d{2})", t)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
    else:
        m = (re.search(r"(\d{1,2})\s*(am|pm|a\.m\.|p\.m\.|点|o'?clock)", t)
             or re.search(r"(十一|十二|十|[一两二三四五六七八九])\s*点", t))
        if not m:
            return None
        g = m.group(1)
        h = int(g) if g.isdigit() else CN_NUM[g]
        mi = 30 if "半" in t[m.end():m.end() + 2] else 0
    if re.search(r"pm|p\.m\.|下午|晚上|傍晚", t) and h < 12:
        h += 12
    if re.search(r"\bam\b|a\.m\.", t) and h == 12:
        h = 0
    return (h, mi) if 0 <= h < 24 and 0 <= mi < 60 else None


def parse_budget(text: str) -> int | None:
    m = re.search(r"(\d+(?:\.\d+)?)\s*(hours?|hrs?|个?小时)", text, re.I)
    if m:
        return int(float(m.group(1)) * 60)
    m = re.search(r"(一|两|二|三|四|五|六)\s*个?(小时|钟头)", text)
    return CN_NUM[m.group(1)] * 60 if m else None


def open_window(periods, dt: datetime):
    """(is_open, closes_at) at local time dt, from Google regularOpeningHours periods (0 = Sunday)."""
    if not periods:
        return None, None
    week_min = ((dt.weekday() + 1) % 7) * 1440 + dt.hour * 60 + dt.minute
    for p in periods:
        o, c = p.get("open"), p.get("close")
        if not o:
            continue
        if not c:
            return True, None  # open 24 hours
        om = o.get("day", 0) * 1440 + o.get("hour", 0) * 60 + o.get("minute", 0)
        cm = c.get("day", 0) * 1440 + c.get("hour", 0) * 60 + c.get("minute", 0)
        if cm <= om:
            cm += 7 * 1440
        for wm in (week_min, week_min + 7 * 1440):
            if om <= wm < cm:
                return True, dt + timedelta(minutes=cm - wm)
    return False, None


def route_info(a: dict, b: dict, mode: str, depart: datetime | None = None):
    body = {"origin": {"location": {"latLng": {"latitude": a["lat"], "longitude": a["lng"]}}},
            "destination": {"location": {"latLng": {"latitude": b["lat"], "longitude": b["lng"]}}},
            "travelMode": mode}
    mask = "routes.duration"
    if mode == "TRANSIT":
        if depart:
            body["departureTime"] = depart.strftime("%Y-%m-%dT%H:%M:%SZ")
        mask += (",routes.legs.steps.transitDetails.transitLine.nameShort"
                 ",routes.legs.steps.transitDetails.transitLine.name"
                 ",routes.legs.steps.transitDetails.transitLine.vehicle.type")
    try:
        payload = google_post(ROUTES_URL, body, mask)
        mins = round(int(payload["routes"][0]["duration"].rstrip("s")) / 60)
    except Exception:
        return None, []
    lines = []  # (line name, vehicle type) e.g. ("Central", "SUBWAY"), ("9", "BUS")
    for leg in payload["routes"][0].get("legs", []):
        for st in leg.get("steps", []):
            tl = (st.get("transitDetails") or {}).get("transitLine") or {}
            name = tl.get("nameShort") or tl.get("name")
            if name and name not in [n for n, _ in lines]:
                lines.append((name, (tl.get("vehicle") or {}).get("type", "")))
    return mins, lines


def describe_lines(lines: list, zh: bool) -> tuple[str, str]:
    """Icon and text for the transit lines of one leg."""
    parts, icon = [], "🚇"
    for name, vtype in lines[:2]:
        if vtype == "BUS":
            icon = "🚌" if icon == "🚇" and not parts else icon
            parts.append(f"{name} 路公交" if zh else f"bus {name}")
        elif vtype in ("SUBWAY", "METRO_RAIL", "TRAM", "LIGHT_RAIL"):
            parts.append(f"{name} 线" if zh else f"{name} line")
        else:
            parts.append(name)
    return icon, (" → ".join(parts))


def build_schedule(r: dict, when, budget: int | None, lang: str, card_out: list | None = None) -> str:
    zh = lang == "zh"
    kids, closed_n, reached = [], 0, 0  # the card version of the same plan, built alongside the text
    stops = r["stops"]
    off = stops[0].get("utc_offset") or 0
    now_local = (datetime.now(timezone.utc) + timedelta(minutes=off)).replace(tzinfo=None)
    tomorrow, passed = False, False
    now_min = now_local.replace(second=0, microsecond=0)
    if when == "now":
        start = now_min
    else:
        start = now_local.replace(hour=when[0], minute=when[1], second=0, microsecond=0)
        if start < now_local - timedelta(minutes=60):
            start += timedelta(days=1)
            tomorrow = True
        elif start < now_min:  # asked for a time that has just passed: leave now instead
            start, passed = now_min, True
    depart_utc = max((start - timedelta(minutes=off)).replace(tzinfo=timezone.utc), datetime.now(timezone.utc))
    pairs = list(zip(stops, stops[1:]))
    legs = pmap(lambda job: route_info(job[0], job[1], job[2], depart_utc if job[2] == "TRANSIT" else None),
                [(a, b, "WALK") for a, b in pairs] + [(a, b, "TRANSIT") for a, b in pairs])
    walks, transits = legs[:len(pairs)], legs[len(pairs):]

    head = ("明天" if tomorrow else "") if zh else ("tomorrow " if tomorrow else "")
    lines = [(f"{head}{start:%H:%M} 出发，行程如下（当地时间）：" if zh
              else f"Leaving {head}at {start:%H:%M} (local time):"), ""]
    if passed:
        lines.insert(0, "你说的时间刚过，就按现在出发来排。" if zh
                     else "That time has just passed, so this plan leaves now.")
    t, walked, rode, skipped = start, 0, 0, 0
    for i, s in enumerate(stops):
        if i > 0:
            (w, _), (tr, tl) = walks[i - 1], transits[i - 1]
            use_transit = tr is not None and tl and (w is None or (w > 15 and tr <= w - 5))
            mins = tr if use_transit else (w if w is not None else tr)
            if mins is None:
                mins = 15
            if use_transit:
                rode += mins
                icon, desc = describe_lines(tl, zh)
                lines.append(f"   {icon} 乘 {desc}，约 {mins} 分钟（含步行到站）" if zh
                             else f"   {icon} {desc}, about {mins} min door to door")
                leg = f"↓ {icon} {desc} · {mins} 分钟" if zh else f"↓ {icon} {desc} · {mins} min"
            else:
                walked += mins
                lines.append(f"   🚶 步行约 {mins} 分钟" if zh else f"   🚶 walk about {mins} min")
                leg = f"↓ 🚶 步行 {mins} 分钟" if zh else f"↓ 🚶 {mins} min walk"
            kids.append({"type": "badge", "label": leg, "variant": "info"})
            t += timedelta(minutes=mins)
        stay = STAY_MIN.get(s.get("kind", "other"), 20)
        if budget and i > 0 and (t - start).total_seconds() / 60 + stay > budget:
            skipped = len(stops) - i
            lines.pop()  # drop the leg to a stop we will not reach
            if kids:
                kids.pop()
            break
        reached += 1
        is_open, closes = open_window(s.get("periods"), t)
        if is_open is False:
            status = "⚠️ 到的时候没开门，建议跳过" if zh else "⚠️ closed when you arrive, consider skipping"
            badge = ("到时已关门" if zh else "Closed when you arrive", "warning")
            stay, closed_n = 0, closed_n + 1
        elif closes and closes < t + timedelta(minutes=stay):
            left = max(0, int((closes - t).total_seconds() // 60))
            status = (f"⚠️ {closes:%H:%M} 关门，只剩 {left} 分钟" if zh
                      else f"⚠️ closes {closes:%H:%M}, only {left} min")
            badge = ((f"{closes:%H:%M} 关门" if zh else f"Closes {closes:%H:%M}"), "warning")
            stay = left
        elif closes:
            status = f"营业到 {closes:%H:%M} ✓" if zh else f"open until {closes:%H:%M} ✓"
            badge = ((f"营业到 {closes:%H:%M}" if zh else f"Open until {closes:%H:%M}"), "success")
        else:
            status, badge = "", None
        lines.append(f"{t:%H:%M}  {s['name']}" + (f" · 待 {stay} 分钟" if zh else f" · stay {stay} min")
                     + (f" · {status}" if status else ""))
        if s.get("link"):
            lines.append(f"   📖 {s['link']}")
        if s.get("photo"):  # already fetched for the card the plan came from
            kids.append({"type": "image", "src": s["photo"], "alt": s["name"], "aspect_ratio": "16:9"})
        kids.append({"type": "heading", "value": f"{t:%H:%M}  {s['name']}", "level": 3})
        tags = [{"type": "badge", "label": f"待 {stay} 分钟" if zh else f"Stay {stay} min", "variant": "info"}]
        if badge:
            tags.append({"type": "badge", "label": badge[0], "variant": badge[1]})
        kids.append({"type": "group", "direction": "row", "gap": 8, "children": tags})
        if s.get("link"):
            kids.append({"type": "text", "value": s["link"], "style": "muted"})
        t += timedelta(minutes=stay)
    lines += ["", (f"大约 {t:%H:%M} 结束。路上步行约 {walked} 分钟" + (f"，乘车约 {rode} 分钟。" if rode else "。")
                   if zh else f"Done around {t:%H:%M}: about {walked} min walking"
                   + (f" and {rode} min on public transport." if rode else "."))]
    if skipped:
        lines.append(f"时间只够走到这里，还有 {skipped} 站下次再去。" if zh
                     else f"That's all that fits in your time; {skipped} stop(s) left for another day.")
    late = reached >= 2 and closed_n * 2 >= reached  # most stops shut by the time you get there
    if late:
        lines.append(f"{reached} 站里有 {closed_n} 站到的时候已经关门，不如改天再走：回我一个白天的时间，比如「明天上午10点」。"
                     if zh else f"{closed_n} of {reached} stops will be closed when you get there, so this is better "
                                f"another day: reply with a daytime start, e.g. \"10am\".")
    pts = "/".join(f"{s['lat']},{s['lng']}" for s in stops[:len(stops) - skipped])
    lines.append(("在 Google 地图里打开整条路线：" if zh else "Open the route in Google Maps: ")
                 + f"https://www.google.com/maps/dir/{pts}")
    if card_out is not None and kids:
        if late:
            kids.insert(0, {"type": "badge", "label": "大部分站到时已关门，建议改天" if zh
                            else "Most stops closed by then: try another day", "variant": "warning"})
        kids.append({"type": "button", "label": "来一条惊喜路线" if zh else "Surprise me instead", "primary": not late,
                     "action": {"selection": {"action": "pi_surprise"}}})
        card_out.append(("custom", {"root": {
            "type": "section", "title": ("明天的行程" if tomorrow else "你的行程") if zh else
                                        ("Tomorrow's plan" if tomorrow else "Your timed plan"),
            "subtitle": (f"{start:%H:%M} 出发 · 约 {t:%H:%M} 结束" if zh else f"Leave {start:%H:%M} · done around {t:%H:%M}"),
            "children": kids}}))
    return "\n".join(lines)


def schedule_reply(state: dict, r: dict, when, budget: int | None, lang: str) -> str:
    out = [] if CARDS_ON else None
    text = build_schedule(r, when, budget, lang, out)
    if out:
        state["_card"] = out[0]
    return text


# ------------------------------------------------------------------ surprise route
NEARBY_URL = "https://places.googleapis.com/v1/places:searchNearby"
SURPRISE_WORDS = re.compile(r"惊喜|盲盒|surprise|mystery|blind ?box", re.I)
ARRIVED_WORDS = re.compile(r"到了|打开|揭晓|拆开|i'?m here|i am here|arrived|open it|reveal|\bopen\b", re.I)
RAIL_TYPES = ("subway_station", "train_station", "light_rail_station")

TEASER_PROMPT = RULES + """
Task: write ONE teaser sentence (15-30 words, or 25-50 Chinese characters) for a surprise destination,
in the language given as LANG. Describe the kind of place and its mood using only FACTS.
Never give its name, street or anything that identifies it. Reply ONLY with JSON: {"teaser": "..."}"""


def compass(a: dict, b: dict, zh: bool) -> str:
    dy = b["lat"] - a["lat"]
    dx = (b["lng"] - a["lng"]) * math.cos(math.radians(a["lat"]))
    idx = int(((math.degrees(math.atan2(dx, dy)) % 360) + 22.5) // 45) % 8
    return (["北", "东北", "东", "东南", "南", "西南", "西", "西北"] if zh else
            ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"])[idx]


def nearest_station(place: dict) -> dict | None:
    """Closest metro/train station, else closest bus stop, from live Google data."""
    payload = google_post(NEARBY_URL, {
        "includedTypes": list(RAIL_TYPES) + ["transit_station", "bus_station", "bus_stop"],
        "maxResultCount": 10, "rankPreference": "DISTANCE", "languageCode": "en",
        "locationRestriction": {"circle": {"center": {"latitude": place["lat"], "longitude": place["lng"]},
                                           "radius": 1000.0}},
    }, "places.displayName,places.location,places.types") or {}
    found = []
    for p in payload.get("places") or []:
        loc = p.get("location") or {}
        if loc.get("latitude") is None:
            continue
        found.append({"name": p.get("displayName", {}).get("text", ""), "lat": loc["latitude"],
                      "lng": loc["longitude"], "rail": any(t in RAIL_TYPES for t in p.get("types", [])),
                      "bus": any(t in ("bus_stop", "bus_station") for t in p.get("types", []))})
    # A business can carry a transit type ("Masabi Ltd", a ticketing company): skip company names, and prefer
    # places Google marks as a bus stop or station over the bare "transit_station" type.
    found = [s for s in found if s["name"] and not re.search(r"\b(ltd|limited|inc|llp|plc|gmbh|company|co\.)\b", s["name"], re.I)]
    rail = [s for s in found if s["rail"]]
    bus = [s for s in found if s["bus"]]
    return (rail or bus or found or [None])[0]


def build_surprise(location: str, lang: str, exclude: list | None = None) -> dict | None:
    cands = search_places({"queries": ["independent bookshop", "second-hand bookshop", "independent coffee shop"],
                           "location": location, "free": False})
    # Only places Google itself calls a bookshop, library or café (a "consultant" office had slipped in).
    cands = [c for c in cands if kind_of(c) in ("book", "library", "cafe")]
    # PaperIsle is about independent places: leave out what Google's own summary calls a chain.
    cands = [c for c in cands if not re.search(r"\bchain\b|连锁|連鎖", c.get("summary") or "", re.I)]
    good = [c for c in cands if c.get("lat") is not None and c.get("open_now") is not False
            and (c.get("rating") or 0) >= 4.2]
    pool = [c for c in good if c.get("open_now")] or good or [c for c in cands if c.get("lat") is not None]
    if not pool:
        return None
    fresh = [c for c in pool if c["name"] not in (exclude or [])]  # never the same place twice in a row
    place = random.choice(fresh or pool)
    station = nearest_station(place)
    mins = walk_minutes(station, place) if station else None
    facts = (f"type: {place['type']}; rating: {place.get('rating')}; summary: {place.get('summary')}; "
             f"reviews mention: {', '.join(REVIEW_SIGNALS[s][1] for s in place.get('signals', []))}")
    teaser = str((extract_json(asi1(TEASER_PROMPT, f"LANG: {lang}\nFACTS: {facts}")) or {}).get("teaser", "")).strip()
    name_words = [w for w in re.findall(r"[\w']+", place["name"].lower()) if len(w) >= 4]
    if not teaser or any(w in teaser.lower() for w in name_words):  # no teaser, or it leaks the name
        said = [REVIEW_SIGNALS[s][2 if lang == "zh" else 1] for s in place.get("signals", [])]
        teaser = ("一处独立的阅读空间" + (f"，评论里提到{'、'.join(said)}" if said else "") + "。" if lang == "zh"
                  else "An independent place to read" + (f"; reviews mention {', '.join(said)}" if said else "") + ".")
    return {"place": place, "station": station, "mins": mins, "teaser": teaser, "city": location}


def format_surprise(s: dict, lang: str) -> str:
    zh = lang == "zh"
    st, place = s["station"], s["place"]
    lines = [f"{s['city']} 的惊喜路线已经封好。目的地先不告诉你。" if zh
             else f"Your surprise route in {s['city']} is sealed. I won't tell you where it leads yet.", ""]
    lines.append(f"💌 {s['teaser']}")
    hours = place.get("hours_zh" if zh else "hours_en")
    if hours:
        lines.append(f"🕒 {hours}")
    lines.append("")
    if st:
        kind = ("地铁/火车站" if st["rail"] else "公交站") if zh else ("station" if st["rail"] else "bus stop")
        lines.append(f"🚉 先到{kind}：{st['name']}" if zh else f"🚉 First get to the {kind}: {st['name']}")
        lines.append(f"   https://www.google.com/maps/search/?api=1&query={st['lat']},{st['lng']}")
        way = compass(st, place, zh)
        if s.get("mins") is not None and s["mins"] <= 1:
            lines.append("🚶 目的地就在这一站旁边。" if zh else "🚶 The place is right by this stop.")
        elif s.get("mins") is not None:
            lines.append(f"🚶 下车后往{way}方向步行约 {s['mins']} 分钟。" if zh
                         else f"🚶 From there it's about a {s['mins']} min walk, heading {way}.")
        else:
            lines.append(f"🚶 下车后往{way}方向走。" if zh else f"🚶 From there, head {way}.")
    else:
        lines.append("这附近没查到车站，到了市中心告诉我，我直接揭晓。" if zh
                     else "I couldn't find a station nearby; tell me when you're in the area and I'll reveal it.")
    lines += ["", "到了车站，回我一句「我到了」或「打开」，我就揭晓目的地和最后一段路。（聊天里我看不到你的位置，到没到由你说了算。）"
              if zh else "When you reach the station, reply \"I'm here\" or \"open it\" and I'll reveal the place and the "
                         "last stretch. (I can't see your location in chat, so I'll take your word for it.)"]
    return "\n".join(lines)


def format_reveal(s: dict, lang: str) -> str:
    zh = lang == "zh"
    p, st = s["place"], s["station"]
    lines = ["打开了。你的目的地是：" if zh else "Opened. Your destination is:", ""]
    lines.append(f"{p['name']}" + (f" · ★ {p['rating']}" if p.get("rating") else ""))
    hours = p.get("hours_zh" if zh else "hours_en")
    if hours:
        lines.append(f"🕒 {hours}")
    if p.get("summary"):
        lines.append(p["summary"])
    said = [REVIEW_SIGNALS[x][2 if zh else 1] for x in p.get("signals", [])]
    if said:
        lines.append("💬 真实评论提到：" + "、".join(said) if zh else "💬 Reviews mention: " + ", ".join(said))
    lines.append(f"📍 {p['address']}")
    if st:
        lines.append(("🚶 从车站走过去：" if zh else "🚶 Walk there from the station: ")
                     + f"https://www.google.com/maps/dir/{st['lat']},{st['lng']}/{p['lat']},{p['lng']}/data=!4m2!4m1!3e2")
    elif p.get("maps"):
        lines.append(p["maps"])
    lines += ["", "想再抽一次，就说「惊喜路线」加城市。" if zh else "Say \"surprise route\" and a city to draw another."]
    return "\n".join(lines)


# ------------------------------------------------------------------ Traditional Chinese
# The agent's own wording is written in Simplified Chinese. When the user writes Traditional
# Chinese, the finished reply and card are converted with this table (it covers every
# character the fixed wording uses).
TRAD_HINT = re.compile("[書這個們區會點來時說國學開關門鐵車館間靜獨為麼沒對請問還過進裡後發東讀寫買見覺樣聽讓給與現實體無線條邊遠嗎灣臺]")
S2T = dict(zip(
    "业东两个为么习书们会伦关写准几删刚办劳区发后图处够头学实对导屿带帮并库开当惊换据数旧时晓暂术条来标样没泽游点独现码类约纸线经结给维编联脑荐营规计让议记论设评诉试话询说请读费资达过还这进连适钟钮钱铁门问间阅静顺题馆马麦车边里内电画笔着",
    "業東兩個為麼習書們會倫關寫準幾刪剛辦勞區發後圖處夠頭學實對導嶼帶幫並庫開當驚換據數舊時曉暫術條來標樣沒澤遊點獨現碼類約紙線經結給維編聯腦薦營規計讓議記論設評訴試話詢說請讀費資達過還這進連適鐘鈕錢鐵門問間閱靜順題館馬麥車邊裡內電畫筆著"))


def to_trad(text: str) -> str:
    return "".join(S2T.get(ch, ch) for ch in text)


def metres(a: dict, b: dict) -> float:
    dy = (b["lat"] - a["lat"]) * 111320
    dx = (b["lng"] - a["lng"]) * 111320 * math.cos(math.radians(a["lat"]))
    return math.hypot(dx, dy)


# ------------------------------------------------------------------ cards (ASI:One interactive cards)
# Button taps come back as text: JSON when the user @mentions the agent, prose via the planner.
# The selection values are unusual tokens so they can be spotted in either form.
CARD_TOKENS = {"pi_walk": "walk", "pi_arrived": "arrived", "pi_surprise": "surprise", "pi_now": "now"}
CARDS_ON = os.getenv("PAPERISLE_CARDS", "on") != "off"  # set the secret to "off" for text-only replies


def photo_url(ref: str) -> str:
    """Resolve a Places photo to a plain image URL (no API key in it)."""
    key = os.getenv("GOOGLE_MAPS_API_KEY")
    if not ref or not key:
        return ""
    try:
        r = requests.get(f"https://places.googleapis.com/v1/{ref}/media", timeout=3,
                         params={"maxWidthPx": 800, "skipHttpRedirect": "true"},
                         headers={"X-Goog-Api-Key": key})
        return r.json().get("photoUri", "") if r.status_code == 200 else ""
    except Exception:
        return ""


def add_photos(places: list[dict]) -> None:
    need = [p for p in places if p.get("photo_ref") and not p.get("photo")]
    for p, url in zip(need, pmap(photo_url, [p["photo_ref"] for p in need])):
        p["photo"] = url


def place_badges(p: dict, zh: bool) -> list[dict]:
    out = []
    if p.get("rating"):
        out.append({"label": f"★ {p['rating']}", "variant": "info"})
    if p.get("open_now") is True:
        out.append({"label": "营业中" if zh else "Open now", "variant": "success"})
    elif p.get("open_now") is False:
        out.append({"label": "已关门" if zh else "Closed now", "variant": "warning"})
    if p.get("free_entry"):
        out.append({"label": "免费进入" if zh else "Free entry", "variant": "success"})
    # What people most complain about finding out too late: say it on the card.
    if "no_laptop" in p.get("signals", []):
        out.append({"label": "评论提到：不让用电脑" if zh else "Reviews: no-laptop rule", "variant": "warning"})
    if "time_limit" in p.get("signals", []):
        out.append({"label": "评论提到：限时" if zh else "Reviews: time limit", "variant": "warning"})
    if "group" in p.get("signals", []):
        out.append({"label": "适合多人" if zh else "Good for groups", "variant": "info"})
    if "events" in p.get("signals", []):
        out.append({"label": "评论提到：常办活动" if zh else "Reviews: hosts events", "variant": "info"})
    return out


def picks_card(picks: list[dict], lang: str) -> tuple[str, dict]:
    zh = lang == "zh"
    items = []
    for i, p in enumerate(picks):
        said = [REVIEW_SIGNALS[s][2 if zh else 1] for s in p.get("signals", [])]
        hours = p.get("hours_zh" if zh else "hours_en") or ""
        item = {"id": f"p{i + 1}", "title": p["name"], "subtitle": p.get("why") or p.get("type") or "",
                "badges": place_badges(p, zh),
                "secondary_text": " · ".join(x for x in [
                    hours, (("评论提到：" if zh else "Reviews mention: ") + ("、" if zh else ", ").join(said)) if said else "",
                    p.get("address", "")] if x),
                "primary_cta": ({"label": "串成路线" if zh else "Make it a walk", "selection": {"action": "pi_walk"}}
                                if len(picks) > 1 else
                                {"label": "来一条惊喜路线" if zh else "Surprise me nearby",
                                 "selection": {"action": "pi_surprise"}})}
        if p.get("photo"):
            item["image"] = p["photo"]
        items.append(item)
    return "carousel", {"title": "纸屿推荐" if zh else "PaperIsle picks",
                        "subtitle": "真实地点 · Google 实时数据" if zh else "Real places · live Google data",
                        "items": items}


def surprise_card(s: dict, lang: str) -> tuple[str, dict]:
    zh = lang == "zh"
    st, place = s["station"], s["place"]
    kids = [{"type": "badge", "label": "未拆封" if zh else "Sealed", "variant": "warning"},
            {"type": "text", "value": s["teaser"], "style": "emphasis"}]
    hours = place.get("hours_zh" if zh else "hours_en")
    if hours:
        kids.append({"type": "text", "value": hours, "style": "muted"})
    kids.append({"type": "divider"})
    if st:
        kind = ("地铁/火车站" if st["rail"] else "公交站") if zh else ("station" if st["rail"] else "bus stop")
        kids.append({"type": "heading", "value": (f"先到{kind}：" if zh else f"Get to the {kind}: ") + st["name"], "level": 3})
        way = compass(st, place, zh)
        if s.get("mins") is not None and s["mins"] <= 1:
            kids.append({"type": "text", "style": "body",
                         "value": "目的地就在这一站旁边" if zh else "The place is right by this stop"})
        elif s.get("mins") is not None:
            kids.append({"type": "text", "style": "body",
                         "value": f"下车后往{way}方向步行约 {s['mins']} 分钟" if zh
                         else f"Then about a {s['mins']} min walk, heading {way}"})
    kids.append({"type": "button", "label": "我到了，打开" if zh else "I'm here, open it", "primary": True,
                 "action": {"selection": {"action": "pi_arrived"}}})
    return "custom", {"root": {"type": "section",
                               "title": f"惊喜路线 · {s['city']}" if zh else f"Surprise route · {s['city']}",
                               "subtitle": "目的地到了才揭晓" if zh else "The destination is revealed on arrival",
                               "children": kids}}


def reveal_card(s: dict, lang: str) -> tuple[str, dict]:
    zh = lang == "zh"
    p = s["place"]
    kids = []
    if p.get("photo"):
        kids.append({"type": "image", "src": p["photo"], "alt": p["name"], "aspect_ratio": "16:9"})
    kids.append({"type": "heading", "value": p["name"], "level": 2})
    badges = [dict(b, type="badge") for b in place_badges(p, zh)]
    if badges:
        kids.append({"type": "group", "direction": "row", "gap": 8, "children": badges})
    hours = p.get("hours_zh" if zh else "hours_en")
    if hours:
        kids.append({"type": "text", "value": hours, "style": "body"})
    if p.get("summary"):
        kids.append({"type": "text", "value": p["summary"], "style": "body"})
    kids.append({"type": "text", "value": p.get("address", ""), "style": "muted"})
    kids.append({"type": "button", "label": "再抽一次" if zh else "Draw another", "primary": True,
                 "action": {"selection": {"action": "pi_surprise"}}})
    return "custom", {"root": {"type": "section", "title": "打开了" if zh else "Opened",
                               "subtitle": "你的目的地" if zh else "Your destination", "children": kids}}


def compact_picks(reply: str, picks: list[dict], plan: dict) -> str:
    """Short text to go with the carousel: the cards hold the details, the text holds the map links."""
    zh = plan["lang"] == "zh"
    lines = [reply or ("给你找了这几处：" if zh else "Here are a few places that fit:"), ""]
    for i, p in enumerate(picks, 1):
        lines.append(f"{i}. {p['name']}" + (f"：{p['maps']}" if zh and p.get("maps") else f": {p['maps']}" if p.get("maps") else ""))
    for p in picks:  # the warnings people asked for, in words as well as on the card
        warn = [REVIEW_SIGNALS[k][2 if zh else 1] for k in ("no_laptop", "time_limit") if k in p.get("signals", [])]
        if warn:
            lines += ["", (f"注意：{p['name']} 的评论提到{'、'.join(warn)}。" if zh
                           else f"Heads-up: reviews of {p['name']} mention {' and '.join(warn)}.")]
    if plan["purpose"] == "laptop":
        lines += ["", laptop_tip(picks, zh)]
    return "\n".join(lines + events_lines(picks, plan))


def compact_surprise(s: dict, lang: str) -> str:
    zh = lang == "zh"
    st = s["station"]
    lines = [f"{s['city']} 的惊喜路线已经封好，目的地先不告诉你。" if zh
             else f"Your surprise route in {s['city']} is sealed. I won't tell you where it leads yet."]
    if st:
        lines += ["", ("车站位置：" if zh else "Where the stop is: ")
                  + f"https://www.google.com/maps/search/?api=1&query={st['lat']},{st['lng']}"]
    lines += ["", "到了就点卡片上的按钮，或回一句「我到了」。（聊天里我看不到你的位置，到没到由你说了算。）" if zh
              else "When you get there, tap the button on the card or reply \"I'm here\". "
                   "(I can't see your location in chat, so I'll take your word for it.)"]
    return "\n".join(lines)


def compact_reveal(s: dict, lang: str) -> str:
    zh = lang == "zh"
    p, st = s["place"], s["station"]
    lines = [f"打开了，你的目的地是 {p['name']}。" if zh else f"Opened. Your destination is {p['name']}."]
    if st:
        lines += ["", ("从车站走过去：" if zh else "Walk there from the stop: ")
                  + f"https://www.google.com/maps/dir/{st['lat']},{st['lng']}/{p['lat']},{p['lng']}/data=!4m2!4m1!3e2"]
    elif p.get("maps"):
        lines += ["", p["maps"]]
    return "\n".join(lines)


def book_card(r: dict, lang: str) -> tuple[str, dict]:
    zh = lang == "zh"
    head = (f"《{r['book']}》" if zh else r["book"]) + (f" · {r['author']}" if r.get("author") else "")
    kids = []
    add_photos(r["stops"])  # Google's own photo of each stop, fetched in parallel
    for i, s in enumerate(r["stops"], 1):
        if s.get("photo"):
            kids.append({"type": "image", "src": s["photo"], "alt": s["name"], "aspect_ratio": "16:9"})
        kids.append({"type": "heading", "value": f"{i}. {s['name']}", "level": 3})
        if s.get("link"):
            kids.append({"type": "text", "value": s["link"], "style": "body"})
        hours = s.get("hours_zh" if zh else "hours_en")
        kids.append({"type": "text", "value": " · ".join(x for x in [hours, s.get("address", "")] if x), "style": "muted"})
    kids.append({"type": "button", "label": "现在出发" if zh else "Leave now", "primary": True,
                 "action": {"selection": {"action": "pi_now"}}})
    n = len(r["stops"])
    return "custom", {"root": {"type": "section", "title": head,
                               "subtitle": f"{r['city']} · {n} 站文学漫游" if zh else f"A {n}-stop literary walk · {r['city']}",
                               "children": kids}}


def card_command(text: str, state: dict) -> str:
    """Turn a card button tap into the plain command the pipeline already understands."""
    hit = next((v for k, v in CARD_TOKENS.items() if k in text), None)
    if not hit:
        return text
    zh = state.get("lang") == "zh"
    if hit == "walk":
        return "串成路线" if zh else "make it a walk"
    if hit == "arrived":
        return "我到了" if zh else "I'm here"
    if hit == "now":
        return "现在出发" if zh else "now"
    city = state.get("city") or ""
    return f"惊喜路线 {city}".strip() if zh else f"surprise route {city}".strip()


# ------------------------------------------------------------------ pipeline
WALK_WORDS = re.compile(r"make (it|them|this) (a|into a) (walk|route)|(walk|route) (it|them)|plan (a|the) (walk|route)"
                        r"|^\W*(walk|route|itinerary)\W*$|串|连成|排.{0,4}路线|怎么走|^\W*路线\W*$", re.I)
DEPART_WORDS = re.compile(r"出发|走起|leave|leaving|start|set off|depart|\bgo\b", re.I)


def handle(text: str, state: dict | None) -> tuple[str, dict]:
    state = dict(state or {})
    state.pop("_card", None)
    tapped = any(k in text for k in CARD_TOKENS)
    text = card_command(text, state)
    lang = state.get("lang", "en") if tapped else ("zh" if is_chinese(text) else "en")
    # A short English command in a Chinese conversation ("make it a walk", "3pm", "now") keeps the conversation's
    # language: a tester got an English route card in the middle of a Chinese chat.
    if lang == "en" and state.get("lang") == "zh" and len(text.split()) <= 5:
        lang = "zh"
    state["lang"] = lang
    if not tapped:
        # Reply in Traditional Chinese to Traditional Chinese; short follow-ups ("我到了") keep the script.
        state["tw"] = bool(TRAD_HINT.search(text)) or (bool(state.get("tw")) and is_chinese(text) and len(text) <= 12)
    last_picks, route = state.get("picks"), state.get("route")
    # Surprise route: sealed destination, revealed when the user says they have arrived.
    sealed = state.get("surprise")
    if sealed and ARRIVED_WORDS.search(text) and len(text) < 30 and not SURPRISE_WORDS.search(text):
        state.pop("surprise")
        state["picks"] = [sealed["place"]]
        add_photos([sealed["place"]])
        state["_card"] = reveal_card(sealed, lang)
        return (compact_reveal if CARDS_ON else format_reveal)(sealed, lang), state
    waiting_city = state.pop("await_surprise", False) and len(text) < 40
    if SURPRISE_WORDS.search(text) or waiting_city:
        city = SURPRISE_WORDS.sub("", text)
        city = re.sub(r"路线|route|walk|来一?[个条]|给我|我要|想要|please|give me|\bme\b|\ba\b|\bin\b|\bfor\b|[，。,.!！?？「」\"']",
                      " ", city, flags=re.I).strip()
        if not city:
            state["await_surprise"] = True
            return ("想在哪座城市拆惊喜？告诉我城市（最好带上街区）。" if lang == "zh"
                    else "Which city should the surprise be in? Tell me the city (a neighbourhood helps)."), state
        s = build_surprise(city, lang, state.get("drawn"))
        if not s:
            return ("这座城市我暂时没抽到合适的独立空间，换个城市或街区试试？" if lang == "zh"
                    else "I couldn't draw a fitting independent place there. Try another city or area?"), state
        state["surprise"] = s
        state["city"] = city
        state["_card"] = surprise_card(s, lang)
        state["drawn"] = (state.get("drawn") or [])[-9:] + [s["place"]["name"]]
        return (compact_surprise if CARDS_ON else format_surprise)(s, lang), state
    # Follow-ups are decided in code, not by the model.
    when = parse_time(text)
    is_departure = DEPART_WORDS.search(text) or len(text) <= (6 if when == "now" else 20)
    if route and when and is_departure and not BOOK_HINT.search(text):
        return schedule_reply(state, route, when, parse_budget(text) or route.get("budget"), lang), state
    if last_picks and WALK_WORDS.search(text) and len(text) < 40 and not BOOK_HINT.search(text):
        # "make it a walk" after a book route gives the plain walking order of the same stops.
        return walk_reply(state, last_picks, lang), state
    if not last_picks and WALK_WORDS.search(text) and len(text) < 40 and not BOOK_HINT.search(text):
        return ("我这边还没有你上一次的推荐。先告诉我你在哪、想找什么地方，我挑好后再帮你串成路线。" if lang == "zh"
                else "I don't have earlier picks for you yet. Tell me where you are and what you're looking for, "
                     "and I'll turn the picks into a walk."), state
    plan = make_plan(text)
    quoted = re.search(r"《([^》]+)》", text)
    title = str(plan.get("book") or "").strip() or (quoted.group(1) if quoted else "")
    if title or BOOK_HINT.search(text):
        if not title:
            return ("想按哪本书走？告诉我书名就行。" if lang == "zh" else "Which book would you like to walk through?"), state
        r = build_book_route(text, lang, plan.get("location", ""), title, str(plan.get("author") or "").strip())
        if not r:
            return ("这本书我没找到足够可靠的地点资料（维基百科原文里对得上、地图上也找得到的地方太少），"
                    "所以不硬编路线。换一本书试试？" if lang == "zh"
                    else "I couldn't find enough reliable places for that book (named in its Wikipedia article "
                         "and findable on the map), so I won't make one up. Try another book?"), state
        r["budget"] = parse_budget(text)
        state["route"], state["picks"] = r, r["stops"]
        reply = format_book_route(r, lang, compact=CARDS_ON)
        if CARDS_ON:
            state["_card"] = book_card(r, lang)
        if when:
            reply += "\n\n" + build_schedule(r, when, r["budget"], lang)
        return reply, state
    zh = plan["lang"] == "zh"
    if plan.get("walk") and last_picks:
        return walk_reply(state, last_picks, plan["lang"]), state
    if not plan.get("in_scope", True):
        return (HELP_ZH if zh else HELP_EN), state
    if not plan["location"]:
        return ASK_WHERE[plan["lang"]], state
    cafe = re.search(r"\bcaf[eé]s?\b|coffee|咖啡", text, re.I)
    library = re.search(r"librar|图书馆|圖書館", text, re.I)
    books = re.search(r"book|书店|書店", text, re.I)  # "a bookshop café" wants the bookshop, not any café
    plan["want"] = ("cafe" if cafe and not library and not books else
                    "library" if library and not cafe and not books else
                    "book" if books and not cafe and not library else "")
    cands = search_places(plan)
    if not cands:
        msg = ("这附近暂时没找到合适的独立空间，换个街区或类型试试？" if zh
               else "I couldn't find a fitting independent place there. Try another area or type?")
        return msg, state
    reply, picks = pick(text, plan, cands)
    state["picks"] = picks
    state["city"], state["lang"] = plan["location"], plan["lang"]
    add_photos(picks)
    state["_card"] = picks_card(picks, plan["lang"])
    state.pop("route", None)  # a new search replaces any earlier book walk
    return (compact_picks if CARDS_ON else format_picks)(reply, picks, plan), state


# ------------------------------------------------------------------ Merry Shipmas user count
# The hackathon's own snippet (nerdconf/shipmas-starter, fetch_users_ping.py), using requests.
# It sends a keyed hash of the sender, never the address itself, and never delays or breaks a reply.
# Needs the secrets MS_PROJECT_ID and MS_INGEST_KEY; without them it does nothing.
try:
    import hmac
except Exception:  # hosted runtimes can restrict imports; the agent must still start
    hmac = None


def _post_ping(sender: str) -> None:
    project_id = os.getenv("MS_PROJECT_ID", "").strip()
    ingest_key = os.getenv("MS_INGEST_KEY", "").strip()
    endpoint = (os.getenv("MS_USERS_ENDPOINT") or "https://app.merryshipmas.com/api/v1/public/users").strip()
    if not (hmac and project_id and ingest_key and sender):
        return
    try:
        digest = hmac.new(ingest_key.encode("utf-8"), f"{project_id}:fetch:{sender.strip()}".encode("utf-8"),
                          "sha256").hexdigest()
        r = requests.post(endpoint, timeout=3, allow_redirects=False,
                      headers={"Content-Type": "application/json", "X-MS-Ingest-Key": ingest_key},
                      json={"project_id": project_id, "channel": "fetch", "hashed_person_id": f"u_{digest[:24]}"})
        # Status only, never the key or the sender: shows in the log with this reply.
        TRACE.append(f"users ping: HTTP {r.status_code}")
    except Exception as e:
        TRACE.append(f"users ping failed: {type(e).__name__}")


def track_shipmas_user(sender: str) -> None:
    try:
        asyncio.get_running_loop().run_in_executor(None, _post_ping, sender)
    except Exception:
        _post_ping(sender)  # no executor here: send it inline, as the official snippet does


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
    track_shipmas_user(sender)
    started = time.time()
    store_key = f"state:{sender}"
    try:
        state = json.loads(ctx.storage.get(store_key) or "null") or {}
        if not state:  # picks saved by v0.2 before the upgrade
            old = json.loads(ctx.storage.get(f"picks:{sender}") or "null")
            state = {"picks": old} if old else {}
    except Exception:
        state = {}
    card = None
    try:
        reply, state = await asyncio.wait_for(run_blocking(handle, text, state), timeout=DEADLINE_S)
        card = state.pop("_card", None)
        ctx.storage.set(store_key, json.dumps(state, default=str))
    except asyncio.TimeoutError:
        reply = ("查询有点慢，请再发一次试试。" if is_chinese(text)
                 else "That took too long on my side. Please send it once more.")
    except Exception as e:
        ctx.logger.error(f"error: {e!r}")
        reply = ("出了点问题，请稍后再试。" if is_chinese(text)
                 else "Something went wrong on my side. Please try again in a moment.")
    ctx.logger.info(f"answered in {time.time() - started:.1f}s: {text[:80]!r}")
    while TRACE:  # why book-walk stops were left out, so a short walk can be explained from the logs
        ctx.logger.info(TRACE.pop(0))
    tw = isinstance(state, dict) and state.get("tw")
    if tw:
        reply = to_trad(reply)
    reply += f"\n\n— {AGENT_NAME}"
    content = [TextContent(type="text", text=reply)]
    if card and CARDS_ON:
        # If ASI:One rejects the card it falls back to the text above, so the text stays complete.
        try:
            kind, payload = card
            content.append(MetadataContent(type="metadata", metadata={
                "card_protocol_version": "1", "requires_card_interaction": "true",
                "card_kind": kind,
                "card_payload": (to_trad if tw else str)(json.dumps(payload, ensure_ascii=False))}))
        except Exception as e:
            ctx.logger.error(f"card error: {e!r}")
            content.append(EndSessionContent(type="end-session"))
    else:
        content.append(EndSessionContent(type="end-session"))
    await ctx.send(sender, ChatMessage(timestamp=datetime.now(timezone.utc), msg_id=uuid4(), content=content))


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
