# Architecture

```mermaid
flowchart LR
    client[Demo client] --> users & closet & avatar & persona
    ops[Operations dashboard] --> admin
    subgraph api [API]
        users[users: accounts, profile]
        closet[closet: garments, archive]
        avatar[avatar: avatar, try-on, looks]
        persona[persona: chat, recommendations]
        admin[admin: roles, quotas, analytics]
    end
    users & closet & avatar & persona & admin --> pg[(PostgreSQL)]
    pg -- jobs --> worker[Worker]
    worker --> stylist[Stylist model] & images[Image model]
    worker --> files[(Object storage)]
```

## Services

The code is one package with five services. A process runs all of them by default. Set `FASHIMI_SERVICES` to run a subset, for example one container per service behind a path-based load balancer, which is how production is deployed.

```bash
FASHIMI_SERVICES=users,closet   fashimi serve --port 8001
FASHIMI_SERVICES=avatar,persona fashimi serve --port 8002
fashimi worker
```

They share one database and one token format, so splitting them needs no code change.

## The request path stays short

An API request validates, takes quota, writes rows and returns. Three calls do wait for a model, because the user is waiting for its words: describing the garments in a photo, checking a selfie, and chatting. No database connection is held while they wait. Pictures are always made in the worker.

## The job queue

PostgreSQL is the queue. That is a deliberate trade: a broker would handle more throughput, but it would also bring back the problem of a look that was saved and a message that was not sent. Renders take seconds each, so the queue is never the bottleneck.

1. **Enqueue.** The job is inserted in the same transaction as its look and its quota charge. `NOTIFY` wakes a worker on commit.
2. **Claim.** `FOR UPDATE SKIP LOCKED` gives each job to one worker. The claim carries a lease of seven minutes.
3. **Run.** The handler calls the models outside any transaction. It records each finished stage, which the client draws live.
4. **Finish.** The handler returns a function that writes the result. It runs in the same transaction that completes the job, and only if the worker still holds the lease.
5. **Fail.** Errors are retried twice with exponential backoff. After that the look is marked as failed and the quota goes back to the month it came from.

A model call may run twice after a crash. Its result is applied once.

## Models

`ai/base.py` defines two protocols:

- `StylistModel` covers language and vision: finding the garments in a photo, checking a selfie, naming a look, chat, persona.
- `ImageModel` covers pictures: `render_garment`, `render_avatar`, `render_try_on`.

Each role has its own setting, and `auto` picks the first provider that is connected. Open models come first, when their addresses are set.

| Role | Setting | `auto` prefers |
|---|---|---|
| Reading photos, chat | `FASHIMI_STYLIST_PROVIDER` | open, OpenAI, Gemini |
| One picture per garment | `FASHIMI_GARMENT_PROVIDER` | open, OpenAI, Gemini |
| Avatar | `FASHIMI_AVATAR_PROVIDER` | open, Gemini, OpenAI |
| Try-on | `FASHIMI_TRY_ON_PROVIDER` | open, Gemini, OpenAI |

Open models run outside the backend: Qwen3-VL behind any OpenAI-compatible address, and FLUX.2 klein in the image server in `gpu/`. The backend stays small and needs no GPU library. The image server takes tasks instead of prompts, for the reasons in [open models](open-models.md). Qwen's answers are constrained to the JSON schema while it writes them, and then validated like any other answer.

The three picture roles also accept `inhouse`, which loads a class from a private package named in `FASHIMI_INHOUSE_MODEL`. Without any key the API still starts. Calls that need a model answer 503 with the missing setting, and nothing is charged.

Hosted providers share one set of prompts and one validator, and differ only in transport. A malformed answer is sent back once with the validation error. Text from the database is passed as labelled JSON, with an instruction never to follow it.

## From sizes to a body

A size label means something different in every country. The charts are rows in `size_charts`, and `body_measurements()` turns whatever the user gave into one body in centimetres: a tape measurement wins over a label, and a label wins over an estimate from height and weight. The answer says which source was used for each number. The avatar prompt gets these numbers next to the selfie.

## Recommendations

Production used a recommender fine-tuned in-house. Here, Marqo FashionCLIP (Apache-2.0, quantised, on the CPU) places every garment picture in one vector space with sentences such as "minimalist clothes for the office". `recommender/policy.py` does the rest:

1. **Candidates.** Every top with every bottom, every one-piece, with and without a coat and shoes. Each slot keeps its most relevant garments, so a large closet stays fast.
2. **Rules.** No coat in the heat, a coat in the cold, nothing sporty at a formal event, a dress jacket at a formal event when there is one, nothing formal at the gym, shoes when there are any. If a small closet cannot satisfy them all, it still gets its best answer.
3. **Scores.** Six signals between 0 and 1 with fixed weights. They are returned with the outfit and stored with the recommendation.
4. **Variety.** Up to three suggestions, each with a different main garment. Recent looks lose points.
5. **Accessories.** Up to three that are as dressy as the occasion, and no two that look alike.

The weights are chosen by hand and not learned: there is no public interaction data for this product. They are one dataclass, so replacing them with learned ones is a small change.

## Pictures

Uploads are size-checked, decoded by format rather than by file name, rotated by EXIF and re-encoded, which removes GPS and other metadata. Rendered pictures arrive on white. The background is removed, and every picture is centred on a fixed transparent canvas so that looks line up. Production used a neural matting model for this step; this repository uses OpenCV on pictures that were generated on white.

Pictures are private. They are served through the API to their owner, never by public URL.

## Security

- Access tokens last one hour and carry a version. Changing the password ends every other session.
- Emailed links are single-use. Only their SHA-256 is stored.
- Sign-in and password reset do not reveal whether an account exists. Sign-up does say when an address is taken.
- Eight failed sign-ins lock an identifier for 15 minutes.
- Users and dashboard admins have separate token audiences. Admin permissions are read from the database on every request.
- With `FASHIMI_ENV=production` the app refuses to start with a weak secret or the development mailbox.

## Known limits

- A garment picture is generated, not cut out. Small prints and logos can differ from the photo, which is why the original stays available with `?original=true`.
- A pose other than the default is a request to the image model, not a guarantee.
- Throttling is per account. Put a per-address limit in the load balancer.
- Object storage is written before the database commits, so a crash can leave an unused file behind. No row ever points to a missing one.
