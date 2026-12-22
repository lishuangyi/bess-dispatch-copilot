# Local models

The copilot and its brain use no API model: both run on the local GPU (a 6 GB RTX 2060 here). The one exception in
the repository is a comparison arm of experiment 7b, which called Claude Haiku 5.5
([operator_audit_experiment.md](operator_audit_experiment.md)). Replies are recorded, so the
recorded runs replay without a GPU.

| Key | Use | Backend | Pin |
| :--- | :--- | :--- | :--- |
| `qwen` | development: notice triage and note reading | Ollama 0.40.21, `qwen3.5:4b` | digest `2a654d98e6fb` |
| `tev1` | notice triage (choice with option probabilities) | Ollama 0.40.21, `tev1:4b-q4_K_M`, `/v1/systemone` | digest `608e3a13eec3` |
| `qwen_ls` | sealed runs: the same Qwen3.5-4B weights | llama.cpp `llama-server` v1.1.1 (commit `1579b02`) | GGUF SHA-256 `cce9a1a0…a4f8f` |

## The llama-server for sealed runs

The GGUF is the text part of Ollama's Qwen3.5-4B Q4_K_M file. The vision tower and MTP head are dropped, because
upstream llama.cpp does not load Ollama's combined file. It is produced by
`tools/ollama_to_textgguf.py`. The SHA-256 is pinned in `configs/site_battery.yaml`.

The server runs with:

```
llama-server -m <qwen3.5-4b-q4_k_m-text.gguf> -a qwen3.5-4b-text -c 4096 -ngl 99 \
  -np 1 -nocb --no-cache-prompt --cache-reuse 0 --cache-ram 0 -s 0 --reasoning off --host 127.0.0.1 --port 8081
```

`--cache-ram 0` turns off the server's prompt cache in system memory (8 GiB by default in this build). Prompt reuse
is already off, so the flag does not change replies, but without it the server grew to about 9 GB and the long
bidding run was stopped for low memory. The bidding brain (`docs/bidding_experiment.md`) uses the same server with
`-c 12288 --reasoning auto`, because it thinks before it answers.

Each request also sets:

- temperature 0;
- `presence_penalty` 0;
- seed 0;
- `cache_prompt: false`;
- `chat_template_kwargs: {enable_thinking: false}`;
- a strict JSON schema.

Before its first call, the adapter checks three things through `/props`:

- the server's build is `b1-1579b02`;
- it runs with one slot;
- the served model file has the pinned SHA-256.

**Agreement with Ollama, on the development sets, 2026-12-10.** `qwen_ls` makes exactly the same errors as `qwen`:

| Set | `qwen_ls` | `qwen` |
| :--- | ---: | ---: |
| Notices | 33/39 | 33/39 |
| Notes | 12/14 | 12/14 |

tev1 has no llama.cpp counterpart (its `/v1/systemone` API is Ollama's). It runs on the pinned Ollama digest in the
sealed runs too.

**GPU memory in use.**

| Loaded | GPU memory |
| :--- | ---: |
| llama-server with Qwen | 3.4 GB |
| Ollama with Qwen | 4.7 GB |
