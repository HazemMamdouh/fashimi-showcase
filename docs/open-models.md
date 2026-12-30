# Run on open models, without an API key

Three open models replace OpenAI and Gemini. All three are Apache-2.0.

| Job | Model | Runs in |
|---|---|---|
| Find and describe garments, check the selfie, chat | Qwen3-VL 8B Instruct, 4-bit | [Ollama](https://ollama.com) |
| Draw each garment, the avatar and the try-on | FLUX.2 klein 4B | the image server in [`gpu/`](../gpu) |
| Rank the outfits | Marqo FashionCLIP and a policy | the backend, on the CPU |

## Which GPU

| GPU | Memory | Image model | Setup |
|---|---|---|---|
| A10, L4, 3090, 4090 | 24 GB | `balanced`: text encoder in 4-bit, transformer in full 16-bit. Pictures of 1024 x 1536 | Docker, below |
| T4 (free Colab) | 16 GB | `small`: both parts in 4-bit. Pictures of 768 x 1152 | [the notebook](../notebooks/fashimi_colab.ipynb) |

The server chooses the mode from the size of the GPU. Set `FLUX_MODE` to `small`, `balanced` or `full` to choose it yourself. You need an NVIDIA GPU, and about 40 GB of free disk space.

## On an A10 with Docker

1. Check that Docker sees the GPU. If this fails, install the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html).

   ```bash
   docker run --rm --gpus all ubuntu nvidia-smi
   ```

2. Start everything. The first start downloads about 22 GB of models. Later starts take a minute or two.

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.gpu.yml up --build
   ```

3. Open http://localhost:8000. If the GPU is in another machine, open a tunnel from your laptop first, and keep it running:

   ```bash
   ssh -L 8000:localhost:8000 user@gpu-machine
   ```

## On an A10 without Docker

You need PostgreSQL, Ollama and Python 3.10 or newer on the machine.

```bash
# Terminal 1: the language and vision model
OLLAMA_CONTEXT_LENGTH=8192 OLLAMA_NUM_PARALLEL=1 ollama serve
ollama pull qwen3-vl:8b-instruct     # once, in another terminal

# Terminal 2: the image model
python3 -m venv .gpu && .gpu/bin/pip install -r gpu/requirements.txt
PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True .gpu/bin/python gpu/server.py

# Terminal 3: the backend
make install
export FASHIMI_DATABASE_URL=postgresql://USER:PASSWORD@localhost:5432/DATABASE
export FASHIMI_OPEN_TEXT_URL=http://localhost:11434/v1
export FASHIMI_OPEN_IMAGE_URL=http://localhost:8100
export FASHIMI_WORKER_THREADS=1
.venv/bin/fashimi serve
```

## The whole flow in one command

With the servers running, this signs up a local account, walks through every step and saves each picture, plus one board with all of them:

```bash
fashimi demo --selfie me.jpg --photo outfit.jpg --name Sam --birthdate 1990-05-01 --gender male \
  --height 180 --weight 80 --top M --bottom 32 --shoes 9 --pose walking
```

`--photo` can be repeated. Add `.venv/bin/` in front when the command is not found. Only use photos of yourself, or of an adult who has agreed.

## When something goes wrong

| What you see | What to do |
|---|---|
| `No NVIDIA GPU found` | Run `nvidia-smi`. If it works, the driver is too old for the installed PyTorch: update the driver, or install the PyTorch build for your CUDA version from [pytorch.org](https://pytorch.org/get-started/locally/) |
| `out of GPU memory` in the image server's log | It retries at half the size by itself. If it happens often, set `FLUX_MODE=small` |
| Qwen is slow on the first question | Ollama is loading the model. `ollama ps` shows whether it fits on the GPU |
| A photo is refused by the safety check | Try another photo. There is no override |

## Mixing providers

Each job has its own setting, so you can compare. This keeps everything open except the try-on:

```
FASHIMI_OPEN_TEXT_URL=http://localhost:11434/v1
FASHIMI_OPEN_IMAGE_URL=http://localhost:8100
FASHIMI_TRY_ON_PROVIDER=gemini
FASHIMI_GEMINI_API_KEY=...
```

With the open addresses set, `auto` uses them first.

## What the image server will not do

OpenAI and Gemini refuse misuse of a person's photo. A self-hosted model does not, so the server has its own limits:

- It accepts three tasks, not free prompts: a garment, an avatar, a try-on.
- People appear only in a plain studio, dressed, in one of the listed poses. Underwear and swimwear are not used in a try-on.
- Every picture that goes in or comes out is checked for nudity. There is no setting that turns this off. The check can be wrong: it refused 1 of 200 ordinary clothing photos in a test.
- The backend accepts a selfie only when the vision model sees one clear face of an adult.

The server has no accounts. It listens on `127.0.0.1` only. Keep it that way, or behind the backend.

## What to expect

- A 4B model is less exact than the hosted ones. Small logos, text and fine prints change most, and a face in a full-length picture is small.
- Sizes reach the image model as words, such as "tall, with a sturdy build", because image models do not read centimetres.
- With more than three garments, the smaller ones share one reference picture and keep less detail.
- The GPU draws one picture at a time. A photo with four garments takes four turns.
