# vLLM як сервіс на VM 105

Встановлення (від користувача з sudo на VM 105):

```sh
scp vllm.service user@192.168.1.131:/tmp/   # або вставити текст через sudo tee
sudo cp /tmp/vllm.service /etc/systemd/system/vllm.service
sudo systemctl disable --now ollama          # Ollama і vLLM разом не вміщаються в 16 ГБ
sudo systemctl daemon-reload
sudo systemctl enable --now vllm
journalctl -u vllm -f                         # готово, коли "Application startup complete" (3–5 хв)
curl -s localhost:8000/v1/models
```

Агентам: `L2_LLM_ENGINE=vllm` (або `"engine": "vllm"` у `llm.json`); url/model/in_flight беруться з VLLM_DEFAULTS.

Відкат:

```sh
sudo systemctl disable --now vllm
sudo systemctl enable --now ollama
curl -s localhost:11434/api/chat -d '{"model":"qwen3.5:9b","messages":[{"role":"user","content":"hi"}],"think":false,"stream":false,"keep_alive":-1,"options":{"num_ctx":8192,"num_predict":4}}' >/dev/null
curl -s localhost:11434/api/ps                # context_length 8192
```
Агентам прибрати `L2_LLM_ENGINE` (за замовчуванням ollama).
