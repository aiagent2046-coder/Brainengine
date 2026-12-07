"""Minimal FastAPI receiver verifying `X-Brain-Signature` on proactive BrainEngine webhooks."""

import os
from fastapi import FastAPI, Header, HTTPException, Request
from brainengine import verify_webhook_signature

app = FastAPI()
WEBHOOK_SECRET = os.environ["BRAINENGINE_WEBHOOK_SECRET"]


@app.post("/webhooks/brainengine-outreach")
async def on_proactive_outreach(
    request: Request,
    x_brain_signature: str | None = Header(default=None),
) -> dict[str, bool]:
    raw_body = await request.body()
    if not verify_webhook_signature(WEBHOOK_SECRET, raw_body, x_brain_signature):
        raise HTTPException(status_code=403, detail="Invalid X-Brain-Signature")

    event = await request.json()
    scope_id = event.get("scope_id")
    decision = (event.get("effective_decision") or {}).get("action")
    print(f"Verified outreach trigger for {scope_id}: {decision}")
    return {"ok": True}
