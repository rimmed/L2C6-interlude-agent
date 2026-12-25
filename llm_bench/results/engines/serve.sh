#!/bin/sh
# serve.sh <model dir> <label>: vLLM for the bench (OpenAI API on :8000)
cd ~/vllm
exec .venv/bin/vllm serve "$1" --served-model-name qwen --host 0.0.0.0 --port 8000 \
  --max-model-len 8192 --gpu-memory-utilization 0.90 --enable-prefix-caching --max-num-seqs 64 \
  --limit-mm-per-prompt "{\"image\": 0, \"video\": 0}" > "logs/serve_$2.log" 2>&1
