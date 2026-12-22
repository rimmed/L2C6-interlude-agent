#!/bin/bash
# Runs the whole comparison one model at a time:
#   the systemd Ollama (OLLAMA_NUM_PARALLEL auto = 1 slot): think off x2 reps, think on x1 rep;
#   then a hand-started `ollama serve` as the VM user with OLLAMA_NUM_PARALLEL=8 on 11435 (tunnel 21435):
#   4 and 8 requests at once, think off and on.
# The models are already pulled. Nothing on the VM's system configuration is changed.
set -u
cd "$(dirname "$0")"
KEY=/home/agent/.ssh/id_claude
VM=user@192.168.1.131
SSH="ssh -i $KEY -o BatchMode=yes $VM"
REPO=/home/agent/workspace/wt-llm-bench
B="python3 bench.py --repo $REPO --ssh \"-i $KEY $VM\""
MODELS=${MODELS:-"qwen3.5:9b qwen3.5:4b gemma4:12b qwen3:14b ministral-3:14b qwen3.5:35b-a3b"}
SKIP_MAIN=${SKIP_MAIN:-"qwen3.5:9b"}   # already measured on the main server
SKIP_PAR_OFF=${SKIP_PAR_OFF:-""}     # parallel think-off already measured

par_server() {  # start / stop the parallel server
  if [ "$1" = start ]; then
    $SSH 'cd ~/bench_pull && (OLLAMA_HOST=127.0.0.1:11435 OLLAMA_MODELS=/usr/share/ollama/.ollama/models OLLAMA_NOPRUNE=true OLLAMA_NUM_PARALLEL=8 OLLAMA_KEEP_ALIVE=30m nohup ollama serve > userserve.log 2>&1 &) ; sleep 5; curl -s 127.0.0.1:11435/api/version'
    ssh -i $KEY -o BatchMode=yes -o ExitOnForwardFailure=yes -fN -L 21435:127.0.0.1:11435 $VM
  else
    pkill -f "[L] 21435:127.0.0.1:11435"
    $SSH 'pkill -u user -x ollama; pkill -u user -x llama-server; sleep 3; pgrep -u user -a ollama; pgrep -u user -a llama-server; echo stopped'
  fi
}

for m in $MODELS; do
  echo "######## $m $(date)"
  if ! echo " $SKIP_MAIN " | grep -q " $m "; then
    eval $B --url http://127.0.0.1:21434 --model $m --think off --reps 2 --conc=,
    eval $B --url http://127.0.0.1:21434 --model $m --think on --reps 1 --conc=,
  fi
  par_server start
  echo " $SKIP_PAR_OFF " | grep -q " $m " ||
    eval $B --url http://127.0.0.1:21435 --model $m --suffix __par8 --runner-log '~/bench_pull/userserve.log' --think off --reps 0 --conc 4,8
  eval $B --url http://127.0.0.1:21435 --model $m --suffix __par8 --runner-log '~/bench_pull/userserve.log' --think on --reps 0 --conc 4,8
  scp -i $KEY -o BatchMode=yes $VM:bench_pull/userserve.log "results/userserve_${m//[:\/]/_}.log"
  par_server stop
  python3 summarize.py > results/table.md
done
echo "ALL DONE $(date)"
