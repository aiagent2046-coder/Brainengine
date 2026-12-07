from brainengine import BrainEngine

brain = BrainEngine(api_key="be_live_your_key_here")
brain.ingest("vip:guest_42", "Thank you, the late check-in went smoothly!", detected_timezone="Europe/Zurich")
tick = brain.heartbeat("vip:guest_42")  # evaluates only; commit_proactive_send=True after a real send
print("Proactive decision:", tick["effective_decision"]["action"])  # "none" (GABA silence) or "message"
