# n8n flows

This folder contains importable n8n workflows for FWAI Codex AI Call.

## Required env var in n8n
Set `FWAI_APP_URL` in n8n (Settings -> Environment Variables):
- Example: https://your-public-url

## Workflows
1) `fwai_start_call.json`
   - Webhook path: `/webhook/fwai_start_call`
   - Forwards payload to `{FWAI_APP_URL}/webhooks/start_call`

2) `fwai_call_end.json`
   - Webhook path: `/webhook/fwai_call_end`
   - Receives end-of-call summary + transcript

3) `fwai_call_turn.json`
   - Webhook path: `/webhook/fwai_call_turn`
   - Receives per-turn Q/A (optional)

## App env mapping
- `N8N_END_WEBHOOK_URL` -> `https://<n8n>/webhook/fwai_call_end`
- `N8N_TURN_WEBHOOK_URL` -> `https://<n8n>/webhook/fwai_call_turn`

## Sample start payload
```
{
  "phone_number": "+91XXXXXXXXXX",
  "client_name": "fwai",
  "customer_name": "Priya"
}
```