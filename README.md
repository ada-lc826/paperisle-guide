# PaperIsle Guide · 纸屿向导

![tag:innovationlab](https://img.shields.io/badge/innovationlab-3D8BD3)
![tag:hackathon](https://img.shields.io/badge/hackathon-5F43F1)

**Find a real, independent place to read, study or think — anywhere in the world, in one message.**

- **Agent name:** PaperIsle Guide · 纸屿向导
- **Agent address:** `agent1qw90vu96c5kh8qpp9xzpcz9g3jsxgmrhg0cgsh5eu3ysymemy8t9w2g7k2s`
- **Handle:** `@paperisle-guide`
- **Chat on ASI:One:** https://asi1.ai/ai/agent1qw90vu96c5kh8qpp9xzpcz9g3jsxgmrhg0cgsh5eu3ysymemy8t9w2g7k2s
- **One-line prompt:** "A quiet independent bookshop near Bloomsbury, London"

## Try it

- "A quiet independent bookshop near Bloomsbury, London"
- "Somewhere free to study with my laptop in Shibuya, Tokyo"
- "上海静安区能带电脑自习、不用花钱的地方"
- then: "make it a walk" / 「串成路线」
- "A Mrs Dalloway walk in London" / 「根据《达洛维夫人》设计一条伦敦路线」 → then "3pm" / 「下午3点出发」

## The problem

People who want to read, study or work outside home keep hitting the same walls (from Xiaohongshu
threads with 1,000+ comments, and London café guides):

- **"Is it open, and can I stay?"** Lists are out of date; cafés close early or set time limits.
- **"Can I use my laptop? Are there plugs?"** Cafés increasingly block sockets, drop wifi or ban
  laptops — and you only find out after you've bought the drink.
- **"Is it quiet?"** A pretty café full of people taking photos is no place to read.
- **"I don't want to pay just to sit."** Young people want free third places; libraries are the
  obvious one but rarely show up in "cafés near me" searches.
- **Chains crowd out independents** in every map search.

## What it does

1. **Understands the request** (where, what you'll do there — read / laptop / chat — mood, free or not,
   language) with the ASI:One LLM. Works in any city Google Maps covers.
2. **Searches live, real places** with Google Places API (New).
3. **Filters out chains** in code (Starbucks, Costa, Pret, Luckin, Waterstones, …).
4. **Shows live facts, not guesses:** open now / closed, today's hours, free entry for libraries and
   museums, and what real Google reviews say about laptops, plugs, wifi, noise, time limits or
   no-laptop rules (matched in code from the review text).
5. **Picks 2-3** with the ASI:One LLM using only those facts, one sentence each on why it fits.
   Laptop users get libraries and laptop-friendly places first; "free" means no purchase needed.
6. **"Make it a walk"** orders the picks to avoid back-tracking and adds real walking times
   (Google Routes API), plus a one-tap Google Maps walking route.

Replies in the user's language (English or Chinese) in a few seconds, with an immediate
ChatAcknowledgement and a 16 s hard deadline. If a step fails it says so instead of hanging.

## Architecture

```
ASI:One chat ──Chat Protocol──▶ PaperIsle Guide (Agentverse hosted uAgent)
                                   ├─ ASI:One LLM (asi1-mini): plan + pick
                                   ├─ Google Places API (New): live places, hours, reviews
                                   ├─ Google Routes API: walking + public transport times
                                   ├─ Open Library API: book title, author, year
                                   └─ Wikipedia API: source text every literary link is quoted from
```

## Run it

**Agentverse (how it is deployed):** create a Blank hosted agent, paste `agent.py`,
add secrets `GOOGLE_MAPS_API_KEY` and `ASI1_API_KEY`, press Start.

**Locally:**
```bash
pip install uagents uagents-core requests
export GOOGLE_MAPS_API_KEY=...  ASI1_API_KEY=...  AGENT_SEED=<stable secret>
python agent.py   # mailbox agent; open the Agent Inspector link from the log
```
Needs a Google Cloud key with **Places API (New)** and **Routes API** enabled, and an ASI:One API key
(asi1.ai/developer).

## Honest disclosure

New agent built during Merry Shipmas (12 Dec 2026). The curation idea (independent spaces only,
no invented facts) comes from my earlier project **PaperIsle / 千城纸屿** (paperisle.org), a web
guide for Chinese cities. No code from it is reused.

## Changelog

- **v0.9.12 — 16 Dec 2026:** the Merry Shipmas user count now falls back to sending inline when no worker thread is available (as the official snippet does), and logs the HTTP status of each ping (never the key or the sender).
- **v0.9.11 — 16 Dec 2026:** the quietness check now catches any quiet wording ("for their quiet atmospheres"
  slipped past v0.9.10), and the rewritten sentence reads right for one pick.
- **v0.9.10 — 16 Dec 2026:** the opening sentence no longer calls every pick quiet when a card says "busy or loud
  at times" (the model is told so, and code rewrites the sentence if it still does).
- **v0.9.9 — 16 Dec 2026:** asking for a bookshop puts bookshops first, even one just outside the named district
  ahead of a café inside it; a pick whose reason argues against the request ("not suited to long writing") is
  dropped; a Chinese country name at the end of a Latin-script address ("NW3 1DN英国") is removed.
- **v0.9.8 — 16 Dec 2026:** a named district now biases the Google search towards it and prefers places whose
  address names it (3.5 km from Jing'an already reached Huangpu). Asking for a café puts cafés first; the laptop
  tip fits libraries; a walk with a leg over 25 min adds a public-transport link.
- **v0.9.7 — 15 Dec 2026:** a short English command in a Chinese chat ("make it a walk", "3pm") keeps the reply in
  Chinese. A city district (Jing'an, Shibuya) now keeps picks within about 3.5 km when at least two fit; a Jing'an
  request had come back with two Xuhui shops a 33-minute walk apart.
- **v0.9.6 — 15 Dec 2026:** from @qingqing03052026's feedback: "make it a walk" with only one place no longer builds a
  one-stop route (its map link had opened in North America). The agent says only one place fit, links that place,
  and suggests a wider search or a surprise route. Added AGENTVERSE_README.md for the Agentverse profile.
- **v0.9.5 — 14 Dec 2026:** surprise routes leave out places Google's own summary calls a chain; the Chinese walk line
  says "下车后" so it fits a bus stop as well as a station.
- **v0.9.4 — 14 Dec 2026:** surprise routes only draw places Google itself calls a bookshop, library or café (an office
  listed as "consultant" had slipped in, and the teaser described it). The stop to start from skips company names
  ("Masabi Ltd" carried a transit type) and prefers real bus stops. When the model picks one place and code adds a
  second, the second is the same kind, so a bookshop request no longer gets a restaurant.
- **v0.9.3 — 14 Dec 2026:** "Yard" no longer counts as a street word, so Scotland Yard is looked up as a place instead
  of being refused as "businesses only". Code skips place names that are part of a story title ("The Problem of
  Thor Bridge"). Mrs Dalloway now comes back the same twice running: Big Ben, New Bond Street, a bookshop.
- **v0.9.2 — 14 Dec 2026:** a street match must carry the whole street name, not just its first word ("Hyde Park
  Gate" had become Hyde Park, "York Mews" York House at St James's Palace). Paragraphs that name Big Ben, a gate, a
  mews or Westminster are now kept as source, so code can find Big Ben in the Mrs Dalloway article. The log lists only
  the code-found places actually added.
- **v0.9.1 — 14 Dec 2026:** the place names code finds in the book's article are now always offered, not only when the
  model gives fewer than two (it gave two for Mrs Dalloway, but never Big Ben). A street match must carry the
  street's own name ("Hyde" for Hyde Park Gate), so Victoria Gate in Bayswater can no longer stand in for it.
- **v0.9 — 14 Dec 2026:** when the model still proposes fewer than two stops for a book walk, code adds the place
  names it finds in the book's own Wikipedia article ("Bond Street", "Big Ben"), each quoting the words around it,
  so they pass the same quote check. Mrs Dalloway had come back with nothing about half the time.
- **v0.8.9 — 14 Dec 2026:** a street that text search only finds businesses on (Hyde Park Gate) is looked up with
  Google's Geocoding API, which returns the street itself; if Geocoding is not enabled for the key, the log says so
  and the stop is left out as before. Stops named like a street show a street address ("New Bond Street, London
  W1S 2YF, UK", not "37 Conduit St").
- **v0.8.8 — 14 Dec 2026:** from the v0.8.7 test run. A query that names a venue (a pub, museum, theatre, church…)
  asks for that venue, so the business-filter for streets no longer removes the Sherlock Holmes pub. A stop found
  by house number is called by that address ("221B Baker Street", not "Plaque: Sherlock Holmes"); a street shows
  a street address instead of Google's house-like one. A stop left out as businesses-only is logged once.
- **v0.8.7 — 14 Dec 2026:** from the v0.8.6 test run. A street, square or park in a book walk now resolves only to
  the street, square or park itself, a landmark with no opening hours (a blue plaque), or the station named after
  it; anything with opening hours is a business and is left out (Hyde Park Gate had become the Dutch embassy, York
  Mews a shop in Waterloo, New Bond Street an office). A house number in the query ("221B Baker Street") takes what
  is at that address. The walkability check now anchors on the stop the model named first, so one stray match can
  no longer push 221B Baker Street out of a Sherlock Holmes walk.
- **v0.8.6 — 14 Dec 2026:** when the model proposes no stops for a book walk it is asked once more, with a nudge to
  list every named place (Mrs Dalloway had been refused after an empty answer). The log now also records a stop
  left out as the same place as one already in the walk (the Sherlock Holmes Museum at 221B).
- **v0.8.5 — 14 Dec 2026:** the log also records which stops the model proposed for a book walk, so a short walk
  can be traced to the source (the Mrs Dalloway article names only Bond Street and Big Ben in London). A landmark
  the characters see or hear, such as a clock tower whose chimes mark the day, now counts as a stop.
- **v0.8.4 — 14 Dec 2026:** from the v0.8.3 test run. A website is shown only when its address carries the
  place's name or initials (Google had listed a news portal and a science-site article for two Beijing bookshops);
  names with no Latin letters get no link. Asked for events, a pick whose reviews say nothing about events now says
  so. The log now records why each book-walk stop was left out (quote not in source, not on the map, too far).
- **v0.8.3 — 13 Dec 2026:** from the v0.8.2 test run. A wrong "open now" is cut from a reason clause by clause, so
  the rest of the reason stays (it had shrunk to "Book store"); a reason left empty is rebuilt from review facts.
  When the model stops at one place, the next best candidate is added with a fact-only reason. "Gate", "Terrace",
  "Crescent" and similar count as street names ("Hyde Park Gate" had become the Dutch embassy at No. 38). The
  no-website line matches the number of places.
- **v0.8.2 — 13 Dec 2026:** from the v0.8.1 test run. Websites Google lists that are not the shop's own (Zhihu,
  Dianping, TripAdvisor, Yelp and the like) are dropped. A pick's reason is checked like the opening sentence:
  a sentence calling a closed place "open now" is removed.
- **v0.8.1 — 13 Dec 2026:** from the v0.7.4 test run. When a street exists in Google only under a longer name
  (Mayfair's "New/Old Bond Street"), the book walk uses the station named after it, so the Mrs Dalloway example works
  again instead of being refused. The pick sentence is checked against the opening data: if it says "open now"
  while a card says closed, code rewrites it.
- **v0.8 — 13 Dec 2026:** events, the light way. Google has no event listings, so the agent does not claim to
  know what is on tonight. Reviews that mention readings, book clubs, author talks or signings give a "Reviews: hosts
  events" badge; asking for events puts those places first, adds a search for event-hosting bookshops, and lists
  each place's own website for dates. The model is told it cannot see any calendar and must not name an event or date.
- **v0.7.4 — 13 Dec 2026:** from the v0.7.3 test run. A street, square or park in a book walk must resolve to a
  real street, square or park, never to a business that carries the name ("The Old Bond Street", a 5th-floor
  office). Book walks skip places linked only through films, stage plays or fan events. The book-walk text
  carries a Google Maps link to the whole walk; the timed plan card shows the stop photos; a place shut all
  day reads "Closed today".
- **v0.7.3 — 13 Dec 2026:** from the v0.7.2 test run. In Google, the only streets called exactly "Bond St" in
  London are in Chiswick and Stratford (Mayfair's is New/Old Bond Street), so picking the nearest match could not
  help. Streets, squares and parks for a book walk are now searched only inside a box about 4.5 km around the city
  centre, and a stop more than 3 km from the rest of the walk is dropped (York Mews had landed in Kentish Town).
  The book-walk card now shows Google's photo of each stop.
- **v0.7.2 — 13 Dec 2026:** from the v0.7.1 test run (Sunday 9pm in London). The timed plan after "Leave now"
  is now a card: each stop with its arrival time, stay and an open/closed badge, each leg with its walk or line.
  When most stops will be shut on arrival, it says so and suggests a daytime start. A street name found in more
  than one part of a city resolves to the one nearest the centre ("Bond Street" had landed in Stratford, so the
  closing bookshop was in Leyton). Picks for a named neighbourhood must be within about 1.6 km of it.
- **v0.7.1 — 13 Dec 2026:** from the v0.6 and v0.7 test runs: book-walk places are searched around the city
  centre, so a common street name stays in the right part of town ("Bond Street" had landed in Chiswick); the stop
  names stay in the text beside the card; the model may only name a district that is in the address, and must say
  how its picks suit a group.
- **v0.7 — 12 Dec 2026:** from the first two outside testers and the pain-point research. A tester read "about
  26 min walk" as the time to the first stop, so each leg now says where it leads ("4 min walk to Judd Books").
  Reviews that mention a **no-laptop rule or a time limit** now show as orange warning badges and a heads-up line,
  and such places drop to the back for laptop users. **Going with friends**: the agent notices a group, prefers
  places with room to sit together and marks "Good for groups" when reviews say so. Optional Merry Shipmas user
  count (the official snippet; sends a keyed hash, never the address) via secrets `MS_PROJECT_ID` and `MS_INGEST_KEY`.
- **v0.6 — 12 Dec 2026:** clean-up from the test log. Book walks: the closing bookshop must be within 2 km, a
  street no longer resolves to a shop named after it, and two names for the same spot count once; the walk has a
  card with a "Leave now" button. Traditional Chinese requests get Traditional Chinese wording on text and cards.
  Google Maps links lose their long tracking suffix.
- **v0.5.3 — 12 Dec 2026:** from the v0.5.2 test: the model may no longer turn "closed now" into "closed today",
  and must say when its picks fall outside the area asked for.
- **v0.5.2 — 12 Dec 2026:** a Shanghai bookshop request had returned a park. When the user asks for books, only
  places Google types as a bookshop or library are kept (otherwise the agent says it found nothing); requests
  written in Chinese are also searched in Chinese; a single pick no longer offers "Make it a walk".
- **v0.5.1 — 12 Dec 2026:** cards confirmed in ASI:One and on Agentverse. The walk now has its own card (stops,
  walking minutes, "Now surprise me"); with a card the text shrinks to one line plus the map links, so nothing is
  said twice; a surprise stop that is next to the destination says so instead of "0 min walk".
- **v0.5 — 12 Dec 2026:** **interactive cards** in ASI:One. Picks arrive as a carousel (photo from Google Places,
  rating, open-now badge, review signals) with a "Make it a walk" button; the surprise route is a sealed card with
  an "I'm here, open it" button, and the reveal card shows the place photo with "Draw another". The full text reply
  is still sent, so nothing is lost if a card is rejected. Set secret `PAPERISLE_CARDS=off` to send text only.
- **v0.4.2 — 12 Dec 2026:** from the v0.4.1 test run: the book's own Wikipedia page is looked up by exact
  title before falling back to search (a Holmes walk had quoted the Mycroft Holmes article); a street no
  longer resolves to its tube station; the surprise route never draws the same place twice in a row.

- **v0.4.1 — 12 Dec 2026:** testing showed book walks drifting to the author's biography and refusing Chinese
  titles. Now the Wikipedia source keeps the paragraphs that name places (plot locations first), the
  model must prefer places from the story, and Chinese titles are mapped to English via Wikipedia links.

- **v0.4 — 12 Dec 2026:** **surprise route** (from PaperIsle's daily blind box): name a city and the agent seals a
  random independent place that is open now, tells you only the nearest metro/bus stop (live Google data),
  the walking time and direction from it, and a teaser. Say "I'm here" / 「打开」 and it reveals the place.

- **v0.3.1 — 12 Dec 2026:** testing v0.3 showed the model inventing links between places and books
  (e.g. putting Clarissa Dalloway in Mayfair). Now **every literary link must be quoted from the book's
  and author's Wikipedia articles, and code checks the quote is really there** — otherwise the stop is
  dropped, and if too few remain the agent says so instead of making a route up. Also: a departure time
  that has just passed means "leave now"; bus vs tube lines are named; totals split walking and transit.
- **v0.3 — 12 Dec 2026:** **literary walks from any book** — the model proposes places from the book,
  every place is verified on Google Maps (unverifiable ones are dropped), the book is checked against
  Open Library, and an independent bookshop nearby is added as the last stop. **Tell it when you set
  off** ("3pm", "下午3点", "now") and it builds a timed itinerary: for each leg it compares walking and
  public transport (Routes API) and picks the fastest with the least walking, sets a stay per stop
  (bookshop 30 min, café 40, park/landmark 20), checks each place is open when you arrive, and trims
  the walk to your time budget ("I only have 2 hours").
- **v0.2.1 — 12 Dec 2026:** "make it a walk" is now detected in code (the model sometimes missed it);
  strips `@handle` prefixes ASI:One adds; asks for 2-3 picks instead of 1. Found by testing v0.2.
- **v0.2 — 12 Dec 2026:** worldwide; open-now and today's hours; purpose (read / laptop / chat);
  free-only mode; review signals for plugs, wifi, noise and laptop rules. Driven by user pain points
  researched on Xiaohongshu and London café guides.
- **v0.1 — 12 Dec 2026:** London only: live search, curated picks, walking route, English/Chinese.

## Demo video

[`video/paperisle-guide-demo.mp4`](video/paperisle-guide-demo.mp4) (2 min): a launch film built in code with Remotion, following the approach of [Leonxlnx/claude-launchvideo](https://github.com/Leonxlnx/claude-launchvideo) (MIT). Places, ratings and hours shown come from the agent's real replies in the 16 Dec test runs; the soundtrack is synthesized in code; the shop-front picture is a drawn illustration, not a photo.

[`video/paperisle-guide-asi1-recording.mp4`](video/paperisle-guide-asi1-recording.mp4) (3 min): a screen recording of the agent in ASI:One on 12 Dec 2026 — bookshops near Bloomsbury, make it a walk, a surprise route revealed on arrival, and free laptop-friendly places in Tokyo.

## Promo video

[`video/paperisle-guide-promo.mp4`](video/paperisle-guide-promo.mp4) (33 s). Every reply shown in it is real output from the 12 Dec test runs.
Rendered with ffmpeg; soundtrack from [Leonxlnx/claude-launchvideo](https://github.com/Leonxlnx/claude-launchvideo) (MIT).
