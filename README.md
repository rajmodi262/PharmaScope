# PharmaScope

Type a drug or a disease. Get its clinical trials, main sponsors, FDA status and reported side effects on one page.

![PharmaScope result for semaglutide](docs/images/semaglutide.png)

The data comes live from [ClinicalTrials.gov](https://clinicaltrials.gov) and [openFDA](https://open.fda.gov). On 19 December 2026 a search for semaglutide showed 863 registered trials. The 250 most recently updated of them came from 151 sponsors.

## How it works

1. The server asks both public services at the same time.
2. It counts trials by phase, status and sponsor.
3. Written rules turn the counts into short points: insights, opportunities and threats. No language model is used.
4. Answers are saved for 12 hours. If a service is down, the saved answer is shown.

## Ask by voice

A voice assistant answers questions about trials that are open for patients. It checks the drug name first, and after the call the server compares every number it spoke with the source. It needs your own Vapi keys. [How it works](VOICE.md) · [Test calls](VOICE_TESTS.md)

## Run it

```bash
git clone https://github.com/rajmodi262/PharmaScope.git
cd PharmaScope/backend
pip install -r requirements.txt
uvicorn app.main:app --port 8900
```

```bash
cd PharmaScope/frontend
npm install
npm run dev
```

Open http://localhost:5180. No API key is needed.

## How it works inside

```mermaid
flowchart LR
  U["React page"] --> A["FastAPI"]
  A --> C["ClinicalTrials.gov"] & O["openFDA"]
  C & O --> R["Written rules"] --> U
  A <--> K[("12-hour cache")]
  V["Voice assistant, Vapi"] --> W["Webhook"] --> C
  W --> X["RxNorm drug names"]
  W --> L[("Call log")] --> T["Number check after the call"]
```

## Limits

- Only "Registered trials" counts everything. Phases, activity, sponsors and starts per year come from the 250 most recently updated trials. For a big topic the "Research momentum" line therefore looks much steeper than the real growth.
- "Label found" means that openFDA has a label with this name. It is not proof of an FDA approval: homeopathic products have labels too.
- For some drugs, semaglutide among them, the side-effect box stays empty although reports exist. The search uses a field that is missing for them.
- Side-effect reports show what people reported. They do not prove that a drug caused it.
- 41 automatic tests cover the server. The web page has none.

## Older coursework in this repository

`app.py` is an earlier Streamlit app. It holds a drug-sales model and ten GDP models. **Do not use the GDP models:** the answer was among their inputs, and a data-cleaning step gave countries the numbers of other countries, so their near-perfect scores mean nothing. Sales for 2024 come from company reports. Earlier years and forecasts are modelled. It will move to its own repository.

Licence: [MIT](LICENSE)
