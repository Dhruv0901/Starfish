# Starfish: brag plan

**What it is:** a grocery list app for Australian supermarket shoppers. Describe a product in your own words; it finds matches you add in one tap.
**Who it's for here:** older Australians, and people who have moved to Australia.
**Angle:** you can know exactly what a thing is *for* and still not know its name. That happens when a word slips your mind, and when you never learnt it here. Starfish starts from the description. One idea covers both groups, with no "old people" or accent jokes.
**Hook:** "Forgot what it's called?" / "Or never knew its name?"
**Highlights:** (1) paneer found from "cheese that keeps its shape in a curry", (2) Vegemite found from the same description in Spanish and in Chinese, (3) one tap puts it on the list.
**Punchline:** "Describe it. Find it. Add it."
**Tone:** `polished`, warmed up: plain English, very large type, high contrast, unhurried holds, soft waltz.
**Format:** 1920x1080 and 1080x1920, 30 fps, 26 s (780 frames; one second over the usual limit to fit two languages).
**Visual identity:** the app's own: #F4F6F8 background, #0F1B2D ink, #C2410C accent, Space Grotesk + Inter, the star. Screens use the style values read out of `mobile/App.tsx`.
**Music:** 90 BPM in 3/4, D major. One beat = 20 frames, one bar = 2 s. Every cut is on a bar line.

| Scene | Time | On screen |
|---|---|---|
| 1 Hook | 0-4 s | Orange. The two questions. Result rows with "?" tiles and blank names |
| 2 Describe | 4-10 s | Star wipe. "Just describe it." Types "cheese that keeps its shape in a curry"; five cheeses come back; tap on Amul Paneer, second in the list |
| 3 New here | 10-18 s | "New to Australia? No worries." Types the Spanish, then the Chinese; both quotes stay up; both find Vegemite Less Salt; tap |
| 4 List | 18-22 s | "One tap. It's on your list." New row flashes, an item is ticked off |
| 5 Outro | 22-26 s | Star wipe to orange. Logo, punchline |

## Where the claims come from
- Spanish and Chinese searches: run once each on 24 December 2026 through the live harness (claude-haiku-5-5). Both understood the request and put reduced-salt Vegemite first, named "Vegemite Less Salt [Yeast Extract Spread]", with 5 and 4 products in about 7 s. The video shows those live results exactly, with a shortened wait.
- The screens are rebuilt from the app's source, not recorded from a phone. List items are sample data.
- Not claimed: an interface in other languages, prices, stock, or that the app can be downloaded today.
- Paneer search, run live once on 24 December 2026: 5 products in 11 s, "Woolworths Halloumi Cheese" first and "Amul Paneer" second. The video shows those live results exactly, with a shortened wait.
