# Loyal 6GB on llama.cpp vs Qwen3.5-9B AWQ on vLLM

Date: 2026-12-27, 22:11–22:33 UTC. VM 105 has an RTX 5070 Ti 16 GB. vLLM was stopped for the test and then started again.

## What was tested

- Model: LoyalAI/loyal-6gb, one file `loyal-6gb.gguf`.
  - 27B ternary model (TQ1_0, 1.69 bpw), 5.73 GiB, based on Qwen3.8-27B.
  - It is a hybrid of attention and recurrent state (arch `qwen35`).
  - SHA-256 verified.
- Engine: llama.cpp at commit 1f1e6cb26 with the model's `runtime/llama-cpp-explicit-post.patch`.
  - Built with CUDA sm_120 without sudo: nvcc and the CUDA libraries come from the vLLM venv wheels.
  - `llama-server --jinja --flash-attn on --reasoning-format deepseek`, temperature 0.7, top-p 0.95, top-k 20.
  - Thinking is off for each request via `chat_template_kwargs.enable_thinking=false`.
- Bench: `engines.py run --engine llamacpp`. It uses the same 400 real agent prompts as `vllm_vs_ollama.md` and the same checks (the agent's validator, Cyrillic, the language filter).

## Capabilities

| | llama-server + Loyal 6GB |
|---|---|
| `response_format` json_schema | works: valid JSON on every request, 100% valid commands |
| `tools` (OpenAI tool_calls) | works: correct `tool_calls` with arguments |
| thinking off | works via `chat_template_kwargs` |
| prompt prefix cache | per slot only. The recurrent state can't be rolled back, so a shared prefix doesn't help the way vLLM `--enable-prefix-caching` does |

## Memory and slots (ctx 8k per slot)

| slots × ctx | VRAM |
|---|---|
| 4 × 8192 | 9.1 GB |
| 8 × 8192 | 11.2 GB |
| 16 × 8192 | does not fit: OOM allocating 2.4 GB for the recurrent state cache (rs cache) |

12 slots might fit, but more slots wouldn't help: throughput doesn't grow with parallelism (see below). vLLM AWQ keeps 16+ requests at once in 14.5 GB.

## Raw kernel speed (llama-bench, one sequence)

| test | ubatch 512 | ubatch 2048 |
|---|---|---|
| prompt pp512 | 1230 tok/s | 1220 tok/s |
| prompt pp2048 | 1225 tok/s | 1731 tok/s |
| generation tg128 | 57 tok/s | 57 tok/s |

In the server, one request generates 25–57 tok/s. With 4 requests at once, each slot gets only 5–7 tok/s (130–200 ms per token), so the total is lower than a single request. The ternary kernel doesn't benefit from batches.

## Bench (8 slots; `loyal_6gb_np4` = 4 slots, ubatch 2048)

| engine | kind | at once | requests/s | one request p50 / p90 s | TTFT p50 s | valid | filter (language) | Cyrillic | GPU SM % | GPU MiB |
|---|---|---|---|---|---|---|---|---|---|---|
| vllm_awq | plans | 1 | 0.74 | 1.44 / 1.76 | 0.45 | 100% | 7% | 86% | 98 | 14404 |
| vllm_awq | plans | 8 | 1.48 | 4.63 / 5.31 | 2.27 | 100% | 6% | 94% | 100 | 14404 |
| vllm_awq | plans | 16 | 1.95 | 7.59 / 7.96 | 3.6 | 100% | 7% | 93% | 100 | 14500 |
| loyal_6gb | plans | 1 | 0.24 | 4.07 / 5.97 | 2.67 | 100% | 0% | 87% | 83 | 11518 |
| loyal_6gb | plans | 4 | 0.24 | 30.07 / 32.73 | 20.0 | 100% | 0% | 100% | 85 | 11526 |
| loyal_6gb | plans | 8 | 0.25 | 28.27 / 31.52 | 18.15 | 100% | 0% | 73% | 82 | 11526 |
| loyal_6gb | plans | 16 | 0.27 | 51.8 / 58.31 | 27.74 | 100% | 4% | 79% | 82 | 11526 |
| loyal_6gb_np4 | plans | 1 | 0.25 | 3.79 / 5.42 | 2.28 | 100% | 17% | 83% | - | - |
| loyal_6gb_np4 | plans | 4 | 0.27 | 13.83 / 23.76 | 7.21 | 100% | 0% | 94% | - | - |
| vllm_awq | chat | 1 | 3.15 | 0.29 / 0.4 | 0.13 | - | 0% | 100% | 95 | 14404 |
| vllm_awq | chat | 8 | 8.04 | 0.89 / 0.99 | 0.44 | - | 0% | 100% | 100 | 14500 |
| vllm_awq | chat | 16 | 9.44 | 1.6 / 1.75 | 0.96 | - | 7% | 90% | 97 | 14500 |
| loyal_6gb | chat | 1 | 0.62 | 1.64 / 2.05 | 1.38 | - | 6% (0%) | 88% | 77 | 11518 |
| loyal_6gb | chat | 4 | 0.60 | 13.08 / 13.94 | 11.13 | - | 19% (6%) | 81% | 70 | 11526 |
| loyal_6gb | chat | 8 | 0.73 | 10.45 / 11.47 | 9.72 | - | 0% | 93% | 73 | 11526 |
| loyal_6gb | chat | 16 | 0.66 | 22.74 / 24.29 | 12.37 | - | 6% | 90% | 73 | 11526 |
| loyal_6gb_np4 | chat | 1 | 0.70 | 1.4 / 1.59 | 1.1 | - | 12% (0%) | 94% | - | - |
| loyal_6gb_np4 | chat | 4 | 0.77 | 4.96 / 7.19 | 3.5 | - | 6% (6%) | 81% | - | - |

There are only 8–16 requests per batch, so the percentages for one level are noisy.

Lines from Loyal (8 at once):

- «іронхантер, трімайся, я вже білю!»
- «SS вже зкінчились, я в місто за шотами, чекайте на мій місці»
- «arti, не тягни двох одразу, я іде хилити»
- «х'ю, шоти закінчуються, в'ю його як можна швидше»
- «тихише, я вже на дорозі, не паникуй»

The Ukrainian has more errors than Qwen3.5-9B: wrong forms and agreement («трімайся», «білю», «я іде», «на мій місці») and russisms («паникуй»).

## Conclusion

- Throughput is 7–8 times lower than vLLM AWQ for plans (0.25 vs 1.9 per second) and 13–14 times lower for chat (0.7 vs 9.4 per second). More slots or a bigger ubatch don't help.
- Latency of one request without a queue: plan 4 s vs 1.4 s, chat line 1.4–1.6 s vs 0.3 s.
- The synthetic load at the pace of 100 agents was 44 requests/min, about 0.73/s, mostly chat. Loyal can serve about 0.25–0.7 requests/s, which is fewer than the load needs. Estimate: Loyal handles roughly 30–40 agents at that pace; this was not measured with the synthetic load.
- Quality: valid by schema; json_schema and tools work. The Ukrainian is weaker than Qwen3.5-9B.
- It uses less memory (11.2 GB with 8 slots), but that doesn't help with one GPU and one model.
- Verdict: it does not replace Qwen3.5-9B AWQ on vLLM for the living world. It could be reconsidered if llama.cpp gets a batched kernel for TQ1_0, or if vLLM gets support for this format.
