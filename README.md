# Sparring Partner

A human-AI tool for preparing negotiations. You write your strategy in your own
words; the system points out the passages that rest on questionable assumptions,
opens the case documents that bear on them, and collects what you learn in a
separate, clearly labelled AI space. It asks questions instead of writing your
strategy for you.

**Current scope.** This version focuses on the interface between a person and
the case material: reading and understanding the documents, testing one's own
reasoning against them, and finding where claims are unsupported, contested or
inconsistent, both within one's notes and across sources. Rehearsing the
negotiation against a simulated counterpart (role play / replay) is planned for
a later version and is not part of this release.

![Sparring Partner: strategy notes with highlighted passages and a source document with its chat (screenshot from an earlier version, before the board was removed)](docs/images/overview.png)

## How it works

The app opens straight into one negotiation: the FWB delegate in the Alpha refugee-camp
case, with the Camp Commander as counterpart. (There is no start screen, case menu or
Live/Demo toggle for now; `FIXED_START` in `web/js/main.js` brings them back.) It runs in
Live mode whenever a model is configured, and otherwise as passage search over the
documents. The screen has three columns:

| Column | Who writes there | What it does |
|---|---|---|
| **Your strategy notes** (centre) | only you | Free-flow notes, in plain text. *Find gaps* reads them against the documents and highlights passages in three colours: **green** the documents support it, **red** the documents conflict with it (*conflicting information*) or show it leaves something out (*incomplete analysis*), **amber** the documents give no reliable basis either way (uncertain). Red states the conflicting information and links to it; amber says *No reliable evidence* or what is genuinely balanced. Red and amber each also come with a question rather than a verdict. There is no limit on how many gaps it returns. After editing, press it again: the whole notes are analysed afresh. A highlight you edited (or whose sentence, or the sentence right after it, you edited) gets a new card if the analysis still raises that passage (marked *Updated after your edit* when the card changed), and disappears if it no longer does; gaps in sentences you did not touch stay as they are, and new gaps are added. *Not a gap* is remembered for as long as that text stays unchanged. The notes start with four bold questions, each followed by a `-` to start a list of answers: **What are my core interests and pressures (and why)?**, **What are the other side’s interests and pressures? What makes me believe that?**, **What am I unsure about, and what do I still need to find out?** (what is written there is treated as acknowledged uncertainty, not flagged) and **What will I propose, and why might the other side accept it? What will I do if we can’t agree?** |
| **Source Documents** (right) | — | Click a highlight to open the documents behind it, with the paragraphs that bear on it highlighted in the passage's colour, each document with its own chat (*Rabbit Hole*). Clicking a green passage opens a card showing where in the documents it is supported. Browse the full **Library**, or **Ask all documents** for questions that are not about one passage. Answers cite paragraphs. |
| **AI-Synthesis** (left) | AI | A **live preparation sheet** with three tabs: *Sides & needs* (each side's stated position and what lies underneath it: needs, fears, values, motives), *Agreement & conflict* (shared and contested facts, shared and clashing values) and *Deal options* (options on the table, each side's alternative if there is no agreement, red lines). It starts empty and fills in by itself, in the background, from the answers of the Rabbit Hole and "Ask all documents" chats and from passages of your notes that the documents confirm (green). Every entry says where it came from, links to the paragraphs it rests on, and can be edited or deleted. It needs Live mode. |

Drag the borders between the columns to give each one the width you want (double-click
a border to reset; arrow keys work when it is focused). Your widths are remembered in the
browser. The side columns can also be collapsed with their arrow buttons.

Every AI claim links back to a document and paragraph, and so does every entry on the
worksheet.

## Quick start

**Scripted demo (no install).** Serve the `web/` folder with any static server:

```bash
python3 -m http.server 8000 --directory web
# open http://localhost:8000
```

Without a model this is passage search over the FWB documents. The scripted demo (the
Mayor of Qiso, with prepared gaps and answers) is part of the code but hidden while
`FIXED_START` is set; set it to `null` in `web/js/main.js` to get the case picker and the
demo back.

**Full app.**

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[all]"
.venv/bin/sparring-partner serve          # http://127.0.0.1:8000
```

**Live mode** (any case, any notes) needs access to Claude, either through the
Claude API or through Amazon Bedrock:

```bash
cp .env.example .env     # then set ANTHROPIC_API_KEY, or AWS_BEARER_TOKEN_BEDROCK + AWS_REGION
.venv/bin/sparring-partner serve
```

Switch the top-bar toggle to *Live*. Without credentials the server still runs:
chats fall back to returning the best-matching passages.

## Cases

| Case | Roles |
|---|---|
| Qiso: refugees at the border town | Mayor of Qiso · Border Authority officer |
| Beta: detained surgical staff | HfA delegation · tribal council |
| Alpha: food access at the refugee camp | FWB delegate · Camp Commander |

Each case folder has a short introduction for newcomers: the situation, what
each role is preparing for, which documents to read first, and questions to keep
in mind ([Qiso](cases/qiso/README.md), [Beta](cases/beta-hospital/README.md),
[Alpha](cases/alpha-camp/README.md)). The same reading list appears in the app
under *Your role*.

Each role sees only its own documents plus the shared ones. When the Python
server is running, this barrier is enforced server-side for data, retrieval and
every model prompt. Built corpora are in `web/data/cases/`; to rebuild them from
the original files, place those under `cases_raw/` and run
`sparring-partner ingest`. To add a case, see
[docs/adding-a-case.md](docs/adding-a-case.md).

## Configuration

Set in the environment or in `.env`:

| Variable | Default | Purpose |
|---|---|---|
| `ANTHROPIC_API_KEY` | — | Enables live mode through the Claude API |
| `AWS_BEARER_TOKEN_BEDROCK` | — | Enables live mode through Amazon Bedrock (a Bedrock API key) |
| `AWS_REGION` | `us-east-1` | Bedrock region where the Claude models are enabled |
| `SPARRING_PROVIDER` | `auto` | `anthropic` or `bedrock`; `auto` uses Bedrock when only a Bedrock key is set |
| `SPARRING_LLM_MODE` | `auto` | `auto`, `anthropic` (require a model) or `offline` |
| `SPARRING_MODEL` | `claude-sonnet-5-5` (`anthropic.claude-sonnet-5-5` on Bedrock) | Model for all tasks |
| `SPARRING_EFFORT_GAPS` / `_CHAT` / `_STRUCTURE` / `_SUPPORT` / `_WORKSHEET` | `high` / `low` / `medium` / `medium` / `low` | Reasoning effort per task |
| `SPARRING_FALLBACKS` | `default` (`off` on Bedrock) | Server-side refusal fallback (`off` to disable) |
| `SPARRING_RAW_DIR` | `cases_raw` | Raw case files for ingestion |
| `SPARRING_ACCEPT_SESSION_LOGS` | `0` | `1` lets the browser post sessions to `/api/sessions` |

## Deploying

The repository is ready for [Vercel](https://vercel.com): `vercel.json` serves
`web/` as a static site and runs the API as a Python function from
`api/index.py`.

```bash
npx vercel login
npx vercel            # preview deployment; add --prod for production
```

Without credentials the deployment runs the scripted demo. For live mode, add
`AWS_BEARER_TOKEN_BEDROCK` and `AWS_REGION` (or `ANTHROPIC_API_KEY`) under the
project's environment variables and redeploy. Note that the static site also
serves the built corpora in `web/data/cases/`, so every role's documents are
publicly readable on a hosted copy; only deploy cases you are allowed to publish.

Any other static host works for the demo alone (serve `web/`).

## Research use

Sessions persist in the browser per case, role and mode. **Export session**
downloads the notes, open gaps, supported passages, passages marked
*not a gap*, chat threads, the worksheet and a timestamped interaction log as
JSON. For studies, enable `SPARRING_ACCEPT_SESSION_LOGS` to collect sessions on
the server.

## Project layout

```
sparring_partner/   Python package: ingestion, retrieval, agents, API, CLI
web/                browser app (ES modules, no build step) and built data
cases/              case manifests and starter notes
docs/               architecture, design notes, adding a case
prototypes/v1/      the first static prototype
tests/              unit, API and corpus tests
```

See [docs/architecture.md](docs/architecture.md) for how the pieces fit and
[docs/design-notes.md](docs/design-notes.md) for the design rationale.

## Development

```bash
make install
make test           # pytest
make serve          # auto-reload
```

Contributions are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md).

## License

Code is released under the [MIT License](LICENSE). The case materials are
teaching simulations and are not covered by it; see [cases/README.md](cases/README.md).
