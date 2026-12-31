# Starfish: brag plan

**What it is:** a grocery list app for Australian supermarket shoppers. Describe a product in your own words; it finds matches you add in one tap.
**Who it's for here:** older Australians, and people who have moved to Australia.
**Angle:** you can know exactly what a thing is *for* and still not know its name. That happens when a word slips your mind, and when you never learnt it here. Starfish starts from the description. One idea covers both groups, with no "old people" or accent jokes.
**Hook:** "Forgot what it's called?" / "Or never knew its name?"
**Highlights:** (1) baking paper found from its use, (2) Vegemite found from "that black spread", (3) one tap puts it on the list.
**Punchline:** "Describe it. Find it. Add it."
**Tone:** `polished`, warmed up: plain English, very large type, high contrast, unhurried holds, soft waltz.
**Format:** 1920x1080, 30 fps, 24 s (720 frames).
**Visual identity:** the app's own: #F4F6F8 background, #0F1B2D ink, #C2410C accent, Space Grotesk + Inter, the star. Screens use the style values read out of `mobile/App.tsx`.
**Music:** 90 BPM in 3/4, D major. One beat = 20 frames, one bar = 2 s. Every cut is on a bar line.

| Scene | Time | On screen |
|---|---|---|
| 1 Hook | 0-4 s | Orange. The two questions. Result rows with "?" tiles and blank names |
| 2 Describe | 4-10 s | Star wipe. "Just describe it." Types "the paper I put on a tray so my biscuits don't stick"; Baking paper comes first; tap |
| 3 New here | 10-16 s | "New to Australia? No worries." Types "that black spread for toast with less salt"; Vegemite 40% Salt Reduced comes first; tap |
| 4 List | 16-20 s | "One tap. It's on your list." New row flashes, an item is ticked off |
| 5 Outro | 20-24 s | Star wipe to orange. Logo, punchline, "For grocery shopping in Australia. Coming to Android." |

## Where the claims come from
- Search 1 results and order: `docs/retrieval-benchmark-2026-12-13.json` (hybrid). Search 2: `docs/au-benchmark-2026-12-14.json`. Both are the project's catalogue search. The live app normally asks Claude, whose wording and order can differ.
- The screens are rebuilt from the app's source, not recorded from a phone. List items are sample data.
- Not claimed: support for other languages, prices, stock, or that the app can be downloaded today.
