# AI-Based Document Assistant

![A scanner reads an invoice in 3D and the key details lift off the page](docs/demo.gif)

A web app that reads invoices, ID cards, academic records and research papers. It pulls out
the key details, summarises each document, answers questions about it, and keeps everything
searchable. Built with Python, FastAPI, Tesseract OCR, SQLAlchemy, and the OpenAI or Gemini API.

- **Accounts:** each person sees only their own documents
- **Library:** search the full text, filter by type or status, export to CSV
- **Review:** every value is highlighted on the page and can be corrected
- **Questions:** answers come from the document, with quotes checked against its text
- **Background reading:** uploads return at once, and interrupted work resumes after a restart

| Library | Review |
|---|---|
| ![List of documents with type and status](docs/library.jpg) | ![An invoice with each value highlighted beside its details](docs/document.jpg) |

The documents shown are fictional samples from `samples/`.

## Run it on your computer

Needs Python 3.12+ and Tesseract:

```bash
brew install tesseract
```

```bash
./run.sh
```

Open http://localhost:8000 and create an account.

**Turn on AI:** sign in, open **Account**, choose Google Gemini or OpenAI, and paste your key. It is
checked, encrypted and used only for your account. No restart is needed.

- **Gemini** has a free tier. Get a key at https://aistudio.google.com/apikey and see your limits at
  https://aistudio.google.com/rate-limit. Limits are per model, so switch model if one runs out.
- **OpenAI** needs paid credit: https://platform.openai.com/api-keys

**Turn on "Continue with Google":** in [Google Cloud Console](https://console.cloud.google.com/auth/clients)
create an OAuth client of type *Web application*, with this authorised redirect URI:
`http://localhost:8000/api/auth/google/callback` (on a real site, use its https address instead). Then run
`.venv/bin/python -m docassist.admin google`, paste the client ID and secret, and restart. The button
appears once both are set. Open the app at `localhost`, not `127.0.0.1`, so the address matches.

**The 3D scene** on the sign-in page is `static/scene.js`. `scripts/make_scene.py` rebuilds its pictures from
the samples, and `scripts/three-entry.js` says how to rebuild the bundled three.js.

To share one key with everyone on a server, set `GEMINI_API_KEY` or `OPENAI_API_KEY` in `.env`
instead. All settings are explained in `.env.example`.

## Put it online

The Docker image includes Tesseract:

```bash
docker compose up -d --build
```

Before real people use it:

1. Put an HTTPS proxy (Caddy, nginx or your host's own) in front of port 8000.
2. In `.env`, set `ALLOWED_HOSTS` to your domain and `COOKIE_SECURE=true`.
3. Set `FORWARDED_ALLOW_IPS` to your proxy's address, so login limits see real visitors.
4. Create your accounts, then set `ALLOW_SIGNUP=false` unless anyone may join.
5. Back up the data volume. It holds the database, every uploaded file and `secret.key`, which
   decrypts saved API keys.
6. If you share a paid key, set a spending limit with the provider as well as `AI_DAILY_CALLS`.

Run **one** server process: the work queue and login limits live inside it. If you store other
people's ID documents, check which privacy laws apply to you.

There is no password-reset email. An administrator can reset one:

```bash
.venv/bin/python -m docassist.admin reset-password someone@example.com
```

## How it works

| File | Job |
|---|---|
| `main.py` | HTTP API and security headers |
| `auth.py` | Passwords (scrypt), sessions, login limits |
| `worker.py` | Background queue, daily AI limit, automatic deletion |
| `pipeline.py` | Read, classify, extract, fill gaps, check |
| `ocr.py` | PDF text or Tesseract, straightening turned and tilted pages |
| `rules.py` | Finds values beside or below their labels |
| `llm.py` | Async AI calls and ID-number masking |
| `ai.py`, `vault.py` | Each account's AI service, and key encryption |
| `library.py` | Corrections, search text, usage counts |
| `static/` | The interface, in plain JavaScript with no build step |

Rules run first. The AI service is asked only for fields the rules could not settle, at the same time
as the summary. If it fails, the rule-based result is kept and the document is flagged.

## Privacy

- Files, extracted details and questions are stored unencrypted in `data/`. Use disk encryption.
- **Gemini's free tier:** Google may use what is sent to improve its products, and people may review
  it. The app never sends documents it recognises as ID cards, but a blurry one can be missed. Do
  not use it for private documents.
- With OpenAI, a document's **text** is sent to OpenAI with `store=False`. On ID cards, ID
  numbers are masked first, but **names and dates of birth are sent**. Masking relies on
  recognising the number, so leave AI off for documents that must not leave the server.
- Deleting a document or account removes its files and records at once, but not from backups.

## Limits

- Rules expect English labels. For other languages set `OCR_LANGUAGES` and rely on AI.
- Very small or blurry scans lose fine print, so values may be missing or misread.
- Up to 20 MB and 30 pages per file.
- Tables are created automatically, but there are no migrations yet. Add Alembic before changing
  `db.py` on a live site. Only SQLite has been tested.

## Develop

```bash
.venv/bin/python -m pip install -r requirements-dev.txt
```

```bash
.venv/bin/python -m pytest
```

Tests use a fake AI server and a temporary data folder, so they need no key.
`scripts/benchmark.py` measures speed; adding `--ai` makes real, paid calls.
`requirements.lock` pins the exact versions used by Docker.
