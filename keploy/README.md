# Keploy API regression suites

Keploy records real HTTP traffic and replays it as tests. It needs Linux eBPF, so on Windows run it in WSL2 or
Docker. Nothing is recorded in this folder yet: the recordings are made once on Linux and committed here.

## Suites to record

| Suite | Flow |
| --- | --- |
| `state-transitions` | Buyer page dispute on a paperwork case, then a supplier decision; `/api/cases/{id}` after each |
| `policy-limits` | Buyer proposes a plan with a waiver; the case shows `L-CONCESSION` refused and a card |
| `duplicate-webhook` | The same signed Razorpay `payment_link.paid` sent twice: one payment, `duplicate: true` |
| `dispute-blocks-reminder` | Dispute on a case with a queued reminder: the reminder is `blocked` with `H-04` |
| `conflicting-contact` | Case K-1077: nothing sent, `H-02` refusal, `low_conf_contact` card |

## Recording (WSL2 or Linux)

```bash
curl --silent -O -L https://keploy.io/install.sh && source install.sh
export OPS_TOKEN=keploy RAZORPAY_WEBHOOK_SECRET=whsec_keploy LLM_OFFLINE=1 DLRA_MODE=keyword DB_PATH=keploy.db
keploy record -c "uv run uvicorn dlra.serve:create_app --factory --port 8000"
# in another shell, drive each suite with curl (see tests/test_web.py for the exact requests), then stop recording
keploy test -c "uv run uvicorn dlra.serve:create_app --factory --port 8000" --delay 15
```

The database is rebuilt at boot, so every replay starts from the same demo state.

Until the recordings exist, `tests/test_web.py` covers the same five flows through FastAPI's test client
(duplicate webhook, refusals, dispute blocking a reminder, conflicting contact, buyer submissions).
