# Fashimi

The backend of an AI fashion app. You photograph the clothes you own or you wish, see them on your own avatar, and ask an AI stylist what to wear.

![Three try-ons on one avatar. Two outfits are picked by hand, and the third is suggested in the chat.](docs/media/preview.gif)

**Watch what happens behind every tap** (1:45, with sound): the requests, the SQL and the background jobs, next to the app.

[![A frame of the video: the app on the left, and the transaction behind a try-on on the right](docs/media/behind-every-tap.jpg)](docs/media/behind-every-tap.mp4)

I built the backend of this product: the API, the PostgreSQL schema, the render pipeline and the operations dashboard. This repository is a cleaned-up edition that anyone can run. A small web client with the screens of the mobile app shows the whole pipeline.

> **What is not here.** The product's in-house models are private: the diffusion model that generates avatars, the try-on model, and the fine-tuned recommender. Their code and weights are not published. Hosted models (OpenAI, Gemini) or open models on your own GPU (Qwen3-VL, FLUX.2 klein), and an open-source recommender, take their place behind the same interfaces. No production data, user photo or credential is in this repository or its history. The person in the preview is me.

## What it does

| Step | What happens | Hosted model | Open model |
|---|---|---|---|
| **Onboarding** | You add a selfie, your UK, EU or US sizes, and tape measurements if you have them | OpenAI checks the selfie | Qwen3-VL 8B |
| **Avatar** | Your sizes become body measurements, and the avatar is generated from those and the selfie | Gemini image model (Nano Banana) | FLUX.2 klein 4B |
| **Scan** | One photo can show a whole outfit. Every garment in it is found and described | OpenAI vision model | Qwen3-VL 8B |
| **Closet** | Each garment gets its own clean picture, drawn from the original photo and its description | OpenAI image model | FLUX.2 klein 4B |
| **Try-on** | A new picture of you in the chosen garments, in a pose that suits the outfit or one you pick | Gemini image model (Nano Banana) | FLUX.2 klein 4B |
| **Suggestions** | Outfits are ranked by an open-source fashion model and an explicit policy, with a score for each reason | Marqo FashionCLIP, on the CPU | The same |
| **Stylist** | Chat understands what you ask. The recommender picks the clothes, and the chat model words the answer | OpenAI | Qwen3-VL 8B |

Every role can be given to another provider, or to a private model, with one setting.

## Run it without an API key

On an NVIDIA GPU with 24 GB, such as an A10:

```bash
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up --build
```

Without a GPU, open [the Colab notebook](https://colab.research.google.com/github/HazemMamdouh/fashimi-showcase/blob/main/notebooks/fashimi_colab.ipynb), which runs the whole flow on a free T4. Both are explained in [open models](docs/open-models.md), with what to expect and the safety limits of the image server.

## Run it with hosted models

You need Docker, an [OpenAI key](https://platform.openai.com/api-keys) and a [Gemini key](https://aistudio.google.com/apikey). One key is enough: that provider then does everything.

```bash
cp .env.example .env     # add your keys
docker compose up
```

| Where | What |
|---|---|
| http://localhost:8000 | The client. Sign up, and the confirmation email appears on the page. The panel beside the phone shows every request and render step live |
| http://localhost:8000/docs | The interactive API reference |
| http://localhost:8000/dashboard | The operations dashboard, with invented activity |

Hosted models cost money per call. A photo with four garments makes one vision call and four image calls.

<details><summary>Without Docker</summary>

```bash
make install   # fetches Python 3.12 and locked packages, about a minute
make db        # or point FASHIMI_DATABASE_URL at your own PostgreSQL 14+
make run       # downloads FashionCLIP once, about 160 MB
```
</details>

## From one photo to several garments

```mermaid
sequenceDiagram
    participant App
    participant API
    participant V as Vision model
    participant PG as PostgreSQL
    participant W as Workers
    participant I as Image model
    App->>API: POST /closet/scan_item [photo]
    API->>PG: take one scan from the monthly quota
    API->>V: list and describe every garment
    V-->>API: shirt, trousers, blazer
    API->>PG: insert three garments and three jobs, in one transaction
    API-->>App: 202, three descriptions
    PG--)W: NOTIFY
    par for each garment
        W->>PG: claim a job (SKIP LOCKED, with a lease)
        W->>I: original photo + this garment's description
        I-->>W: a clean picture of that garment
        W->>W: remove the background, embed with FashionCLIP
        W->>PG: save the picture and complete the job together
    end
    App->>API: pictures appear one by one
```

The photo costs one scan, however many garments it shows. It is refunded when nothing was found or when every picture failed.

## What to look at

**The database does the guarding.** Rules that must never break are constraints, not application code.

| Rule | How it is enforced | Where |
|---|---|---|
| Parallel requests cannot overspend a quota | Check and increment in one `UPDATE ... RETURNING` | [`006_quotas.sql`](src/fashimi/migrations/006_quotas.sql) |
| The same outfit and pose is never rendered or charged twice | Partial unique index on user, avatar, sorted garment ids and pose | [`009_measurements_and_recommender.sql`](src/fashimi/migrations/009_measurements_and_recommender.sql) |
| A size label always means a real body | Size charts as data, and one SQL function that resolves tape, label or estimate | [`009_measurements_and_recommender.sql`](src/fashimi/migrations/009_measurements_and_recommender.sql) |
| One look is worn at a time | Partial unique index `WHERE is_active` | [`004_try_ons.sql`](src/fashimi/migrations/004_try_ons.sql) |
| A job exists exactly when its look does | Transactional enqueue in the same database | [`007_jobs.sql`](src/fashimi/migrations/007_jobs.sql) |
| Archiving never loses or duplicates a row | `DELETE ... RETURNING` into `INSERT`, one statement | [`db.py`](src/fashimi/db.py) |

**The job queue survives crashes.** Workers hold leases. A dead worker's job moves to another one, and the first worker's late result is rejected. Failed renders are retried with backoff, then refunded. See [`jobs.py`](src/fashimi/jobs.py).

**The recommender explains itself.** [`policy.py`](src/fashimi/recommender/policy.py) builds every wearable outfit in the closet, drops the ones that break a hard rule, and scores the rest on six signals: match with the request, your taste, formality, weather, colour and variety. Then it adds accessories that are as dressy as the occasion. The API returns each score with the outfit. The language model never chooses garments, so it cannot suggest one you do not own.

**Model output is treated as untrusted input.** Every answer is validated against a schema and gets one repair attempt. Text from the database goes to the models as labelled data, never as instructions.

**Any model fits.** Two small protocols in [`ai/base.py`](src/fashimi/ai/base.py) separate the product from the models. [`ai/inhouse.py`](src/fashimi/ai/inhouse.py) is where the private models plug in, from their own package.

**Analytics are plain SQL.** Weekly cohort retention, daily activity and pipeline percentiles are single queries in [`admin.py`](src/fashimi/services/admin.py).

More: [open models](docs/open-models.md), [architecture](docs/architecture.md), [database](docs/database.md), [API](docs/api.md).

## Tests

```bash
make test    # needs a PostgreSQL server; it creates and drops its own database
```

93 tests run against a real PostgreSQL and the real recommender. They cover parallel double taps, quota races, crashed workers, refunds, size conversion, outfit rules, access between users and dashboard roles. The hosted models are replaced by stand-ins in these tests, and the real OpenAI and Gemini SDKs are tested against a local server. No test needs a key.

## Compared with production

| | Production | This repository |
|---|---|---|
| Avatar and try-on | In-house models (private) | FLUX.2 klein on your GPU, Gemini, or OpenAI |
| Recommender | Fine-tuned in-house (private) | FashionCLIP and a policy |
| Client | Mobile app | Web client with the same screens |
| Deployment | Separate services on Google Cloud Run | One process, or split with `FASHIMI_SERVICES` |
| Background work | Request-bound tasks | Durable job queue |
| Storage and mail | Cloud Storage, SMTP | A folder and a local mailbox. The cloud versions are one setting away |

## License

All rights reserved. You may read the code and run it locally to evaluate it. See [LICENSE](LICENSE).

Built by **Hazem Hassan**: [portfolio](https://hazemmamdouh.github.io), [LinkedIn](https://www.linkedin.com/in/hmamdouh)
