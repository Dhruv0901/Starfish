<div align="center">

# Starfish

**Describe it. Find it. Add it.**

A shopping list app for when you know what a product is for, but not what it's called.

[![Tests](https://github.com/Dhruv0901/Starfish/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/Dhruv0901/Starfish/actions/workflows/tests.yml)
![Android](https://img.shields.io/badge/Android-3DDC84?logo=android&logoColor=white)
![React Native](https://img.shields.io/badge/React%20Native-Expo%2058-20232A?logo=react&logoColor=61DAFB)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Claude](https://img.shields.io/badge/Claude-Haiku%205.5-D97757?logo=claude&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-pgvector-4169E1?logo=postgresql&logoColor=white)

<img src="assets/describe-it.jpg" width="100%" alt="Searching Starfish for 'cheese that keeps its shape in a curry' returns five cheeses, including Amul Paneer">

</div>

<table>
<tr>
<td width="50%"><img src="assets/any-language.jpg" alt="The same description in Spanish and in Chinese both find Vegemite Less Salt"></td>
<td width="50%"><img src="assets/shopping-list.jpg" alt="A Starfish shopping list with two items picked and two to get"></td>
</tr>
<tr>
<td><b>Use your own words.</b> Descriptions in Spanish and Chinese both found reduced-salt Vegemite.</td>
<td><b>One tap to add.</b> The list is saved on your phone, with no account.</td>
</tr>
</table>

```mermaid
flowchart LR
    A[Describe it] --> B[Starfish API]
    B --> C[Claude suggests<br/>up to 6 products]
    C --> D[Answer checked<br/>against a schema]
    D --> E[Tap to add<br/>to your list]
```

<details>
<summary><b>Run the app</b></summary>
<br>

The demo search is bundled with the app, so it needs no server and no API key.

```powershell
cd mobile
npm ci
npx expo start
```

</details>

<details>
<summary><b>Run the API</b></summary>
<br>

Mock mode is free and answers only the example request.

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
$env:PYTHONPATH = "src"
.venv\Scripts\python -m shopping_assistant --request examples/request.json --mode mock
```

For live answers from Claude, deployment and Android builds, see the [setup guide](docs/setup.md).

</details>

<details>
<summary><b>Results</b></summary>
<br>

Measured on a PC with test requests, not with real shoppers. The catalogue and the cache are optional and off by default.

| What was tested | Result |
|:--|:--|
| [Catalogue search](docs/step-3.1-retrieval.md), 40 descriptions | Right product in the top 6 for **38 of 40** |
| [Branded search](docs/step-3.2.1-retrieval.md), 96 new requests | **83 of 96** passed. The other 13 returned nothing |
| [Answering without Claude](docs/step-3.3-routing.md), 173 requests | **50 of 84** answerable requests, **0** wrong answers |
| [Search cache](docs/step-3.4-search-cache.md), 200 searches, half repeated | Claude calls cut from 200 to **157**, **0** wrong answers |

Search time on a real phone has [not been measured yet](docs/step-3.5-live-integration.md).

</details>

<details>
<summary><b>What's in the repo</b></summary>
<br>

| Folder | What it is |
|:--|:--|
| `mobile/` | The Android app |
| `src/shopping_assistant/` | The API, answer checks, catalogue search and cache |
| `prompts/`, `schemas/` | What Claude is told, and the shape its answers must have |
| `.starfish-local/inputs/`, `migrations/` | The product catalogue, test requests and database setup |
| `docs/` | The setup guide and a report for each step |
| `tests/` | API and search tests. The app's own are in `mobile/__tests__/` |

</details>

<details>
<summary><b>Limits</b></summary>
<br>

- Claude writes the suggestions and nobody verifies them. Check the label, especially for allergies.
- There are no prices, stock levels or store data.
- Starfish is Android only for now and is not on Google Play yet.
- The pictures above are rebuilt from the app's code, not photographed on a phone. The search results in them are real answers from Claude, and the other list items are samples.

</details>
