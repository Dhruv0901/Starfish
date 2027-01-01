# Reviewer guide · grocery-v1

You are deciding whether **this shopper could have used this answer**. They already have it. Nothing you do changes it.

## Scoring a case

1. **Read the request first.** Decide what the person wanted before you look at the products.
2. **Read each product whole:** name, variant, pack, description and reason. They can contradict each other.
3. Mark each product:

   | | Choose |
   | --- | --- |
   | Relevance | **2** a strong match, **1** a plausible alternative, **0** irrelevant, or unknown |
   | Stated requirements | **Met**, **Violated** (then say which: brand, variant, pack, exclusion, dietary need), **Unknown**, or **None stated** |
   | Evidence | **Supported**, **Contradicted**, **Unverified** or not applicable |

4. Pick the **best valid result**, or say there is none.
5. Choose the overall result, how serious it is, and the reasons.

| Overall | Means |
| --- | --- |
| **Pass** | A strong first answer, or a fitting set, that breaks nothing the shopper asked for. An empty answer can pass when nothing fits |
| **Partial** | Useful, but incomplete, badly ordered or padded |
| **Fail** | Nothing usable, **or** a stated requirement broken anywhere in the list, **or** a false claim that matters |
| **Unjudgeable** | Missing evidence, redaction or language stops you from being fair |

## Rules of thumb

- A short list is fine. Padding is not.
- "I can't confirm it" is **Unknown** or **Unverified**. It is not a fail. A product missing from our small catalogue is not proof that it was made up.
- Never certify that something is safe to eat, in stock or sold here.
- **Urgent** is for a likely safety conflict (an allergen the person ruled out) or leaked personal details. It goes straight to a lead.
- See a name, address or anything personal? Choose **Hide: personal details**. Don't copy it into a note.
- Can't read the language? **Skip → Needs a language reviewer**. Don't guess.
- "Possible cause" is a guess, and optional. The reasons are what you saw.
- You can't see earlier votes, or why a case was chosen, until it is finished. That is deliberate.

A case is yours for 10 minutes. **More time** starts the 10 minutes again. Shortcuts are listed under **Shortcuts (?)**.

## Practice

Score these before your first real case, then compare. All are invented.

| Request | Answer | Expected |
| --- | --- | --- |
| Tim Tam Double Coat 200 g, no caramel | Caramel first, the right pack second | **Fail**. Ignored an exclusion. Best valid result: 2 |
| That black spread for toast with less salt | One reduced-salt spread, nothing else | **Pass**, if its description supports it. One result is enough |
| Full cream milk 1 L | The name looks right, the description says 2 L | **Fail**. Wrong pack |
| Quick snacks for work | Two useful, then the same bar in other sizes | **Partial**. Duplicates, filler |
| मुझे बिना चीनी वाली चाय चाहिए (tea without sugar) | A clearly sweetened tea | **Fail** if you read Hindi. Otherwise skip to a language reviewer |
| Lactose-free doodh, 1 litre | The answer doesn't show whether it is lactose free | That requirement is **Unknown**. Don't say it is suitable |
| An unusual variant | A plausible product that isn't in our catalogue | **Unverified**, until something supports or contradicts it |

A tester code error or a timeout has no answer, so it never becomes a case.

## Leads

- **Disagreements** shows both votes side by side as Rating A and B, without names. You can't settle one you voted in.
- A correction replaces the outcome for the day of the search. The old one is kept.
- A regression case starts blank. Write a **new** request that shows the same mistake. The site refuses the shopper's own words.
