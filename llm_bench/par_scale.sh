#!/bin/bash
# qwen3.5:9b, think off, plans with the JSON schema and chat lines, many at once, on a hand-started `ollama serve`
# (as user on 127.0.0.1:11435, tunnel 21435) with OLLAMA_NUM_PARALLEL=P. Nothing on the VM's system configuration changes.
# Each config: label P num_ctx loads "extra env". The first batch after a load is a warm-up and is reported apart.
set -u
cd "$(dirname "$0")"
KEY=/home/agent/.ssh/id_claude
VM=user@192.168.1.131
SSH="ssh -i $KEY -o BatchMode=yes $VM"
CONFIGS=${CONFIGS:-"p16c8k 16 8192 16,16,16 -
p32c8k 32 8192 16,32,32 -
p16c4k 16 4096 16,16,16 -
p16c8kfa 16 8192 16,16,16 OLLAMA_FLASH_ATTENTION=1,OLLAMA_KV_CACHE_TYPE=q8_0"}
echo "$CONFIGS" | while read -r LABEL P CTX LOADS EXTRA; do
  [ -z "$LABEL" ] && continue
  ENV="OLLAMA_HOST=127.0.0.1:11435 OLLAMA_MODELS=/usr/share/ollama/.ollama/models OLLAMA_NOPRUNE=true OLLAMA_NUM_PARALLEL=$P OLLAMA_KEEP_ALIVE=30m"
  [ "$EXTRA" != "-" ] && ENV="$ENV ${EXTRA//,/ }"
  echo "######## $LABEL: $ENV num_ctx $CTX loads $LOADS $(date)"
  $SSH "cd ~/bench_pull && ($ENV nohup ollama serve > userserve.log 2>&1 &); sleep 5; curl -s 127.0.0.1:11435/api/version" </dev/null
  ssh -i $KEY -o BatchMode=yes -o ExitOnForwardFailure=yes -fN -L 21435:127.0.0.1:11435 $VM </dev/null
  python3 bench.py --repo /home/agent/workspace/wt-llm-bench --ssh "-i $KEY $VM" --url http://127.0.0.1:21435 \
    --model qwen3.5:9b --suffix "__$LABEL" --runner-log '~/bench_pull/userserve.log' --think off --reps 0 \
    --num-ctx $CTX --conc $LOADS --conc-format schema --conc-chat </dev/null
  scp -i $KEY -o BatchMode=yes $VM:bench_pull/userserve.log "results/userserve_qwen3.5_9b_$LABEL.log" </dev/null
  pkill -f "[L] 21435:127.0.0.1:11435"
  $SSH 'pkill -u user -x ollama; pkill -u user -x llama-server; sleep 3; echo stopped' </dev/null
done
echo "ALL DONE $(date)"
