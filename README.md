# Tracefield

**Paid course edition:** `/account` for registration, `/enroll` for one-time Stripe Checkout, `/my-course` for student progress. See [DEPLOY.md](DEPLOY.md) for HTTPS deployment, Stripe events, persistent storage and backups.

A local digital-forensics field manual, exercise bench and source-grounded notebook. Start at the Field desk, take lesson checkpoints in the Learning atlas, then evaluate synthetic exhibits in the Evidence lab. The Reading room links primary references including SWGDE acquisition guidance and NIST IR 8354. Lesson examples and case exhibits are original instructional material, not records from real investigations.

## Start on Windows

From this folder, run `py -3.13 -m venv .venv`, then `.venv\Scripts\python -m pip install -r requirements.txt` and `.venv\Scripts\python app.py`. Open http://127.0.0.1:8174. Change the port with `PORT` if needed.

## Notebook

Connect a provider in AI settings. Supply the exact model ID offered by your account. OpenAI, Gemini and Anthropic use their respective APIs; Groq, DeepSeek, OpenRouter and custom OpenAI-compatible chat endpoints are also supported. Local compatible endpoints can use HTTP on loopback. Keys are kept in server memory, never in the database. Applying settings does not spend tokens; the first notebook request contacts the provider.

Import text-based PDFs or UTF-8 documents, or paste notes. Select sources and an output mode, ask a question and compare the response with its saved evidence register. Text retrieval ranks short passages, so a response need not cover an entire long document. Scanned images need external OCR. Provider charges and retention policies apply to submitted material.

## Storage

The default local server binds to loopback. Hosted course access is tied to an authenticated account and verified enrollment. Progress, imported text and generated answers are stored in `instance/study.db`; keep the session secret with a backup if you need to retain access. Use the same browser profile. The file comparison tool processes bytes entirely inside the browser.

## Design references

The exhibit-plate layout, restrained reading view and interaction states draw on [Taste Skill](https://github.com/leonxlnx/taste-skill), [Impeccable](https://github.com/pbakaus/impeccable) and [Astryx design specifications](https://github.com/meta/astryx/tree/main/docs/design). This implementation uses its own HTML, CSS, diagram and components.
