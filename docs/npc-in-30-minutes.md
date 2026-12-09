# A living NPC in 30 minutes

By the end of this guide one of your NPCs will:

- **remember how it feels about the player** between encounters: slap the guard today and he is still irritated tomorrow;
- **decide on its own whether to speak up** (a bark, a greeting, a warning), with cooldowns and daily limits;
- **refuse to trade during a crisis**, such as a brawl;
- **sleep at the game's night** and drift back to its own temperament.

What BrainEngine does **not** do: it does not write the NPC's lines and does not remember the facts of past quests. Your dialogue system, or your own LLM, writes the lines; BrainEngine gives it the NPC's mood and decides *whether* it speaks. The facts of what happened stay in your game.

You need Python 3.10+. Unity is optional (step 5).

---

## 1. Try it without a key (5 min)

```bash
pip install brainengine-sdk
git clone https://github.com/aiagent2046-coder/Brainengine
python Brainengine/examples/game_npc_tavern.py
```

Three NPCs (a blacksmith, a healer and a guard) live through a tavern evening: a stranger walks in, a brawl breaks out, the player provokes the guard. During the brawl `shop_veto=True`: nobody sells you anything. Without a key the demo runs in one public sandbox shared by everyone, so its numbers depend on who used it last and nothing is kept for you.

## 2. Get your key (5 min)

1. Pick a plan at <https://brain.drydock.co/#pricing>.
2. Open the [key vault](https://brain.drydock.co/brainengine/claim), enter your checkout email and order id, and copy the `be_live_...` key. It is shown once.
3. Put it in your **server's** environment:

```bash
export BRAINENGINE_API_KEY=be_live_...
```

> **Never ship this key in a game build.** Anything inside a client can be extracted by players, and the key opens every NPC and the whole quota of your account. Step 4 shows how to keep it on your server.

## 3. Your first NPC in Python (10 min)

Save as `first_npc.py`:

```python
import os

from brainengine import BrainEngine

brain = BrainEngine(api_key=os.environ["BRAINENGINE_API_KEY"])

# 1. A character: one temperament, shared by every NPC you bind to it.
brain.set_character("stern_guard", {
    "template": "game_npc",
    "traits": {"extraversion": 0.2, "agreeableness": 0.25, "neuroticism": 0.6, "conscientiousness": 0.95},
    "proactive_threshold": 0.9,   # speaks up only when it really matters
    "clock": "game",              # night comes from the game's clock, not the server's
    "night_hours": [2, 5],
})

guard = "npc:tor_guard"           # the scope id is this NPC's memory


def mood() -> str:
    s = brain.state(guard)["fast_state"]["state"]
    return f"irritation={s['irritation']:.2f} anxiety={s['anxiety']:.2f} happiness={s['happiness']:.2f}"


# 2. The player meets the guard, then slaps him. The game says how it feels: `reaction`.
brain.ingest(guard, "The player greets the guard.", character_id="stern_guard", game_hour=21.5,
             event_id="meet-1")
print("after hello:", mood())
brain.ingest(guard, "The player slapped the guard in front of the whole tavern.",
             reaction="frustration", intensity=0.9, character_id="stern_guard", game_hour=21.6,
             event_id="slap-1")
print("after slap: ", mood())

# 3. Should the guard say something on his own right now? Evaluates only, commits nothing.
decision = brain.heartbeat(guard, game_hour=21.7)["effective_decision"]
print("speak up?  ", decision["action"], "| reason:", decision.get("reason"))

# 4. A line for your dialogue LLM: game time plus the current mood.
print("for_llm:   ", brain.state(guard)["fast_state"]["for_llm"])
```

```bash
python first_npc.py
```

You should see something like:

```text
after hello: irritation=0.16 anxiety=0.33 happiness=0.48
after slap:  irritation=0.32 anxiety=0.40 happiness=0.39
speak up?   none | reason: wants_space
for_llm:    Game time: 21:42 (day). Mood: energy=0.54, happiness=0.39, curiosity=0.65, anxiety=0.40, loneliness=0.24, creativity=0.64, irritation=0.32.
```

The stern guard keeps quiet. Try a chattier character (`"extraversion": 0.8, "proactive_threshold": 0.45`) and he will want to talk.

Events are deduplicated by `event_id`, so a second run changes nothing. To start over, use a new scope id, for example `npc:tor_guard_2`.

### The one rule: the game says how an event feels

BrainEngine does **not** read the event text. The text is kept as context, but only `reaction` moves the mood. Your game already knows what happened, so map your events to one of five reactions:

| `reaction` | Use it for |
| :--- | :--- |
| `warmth` | gifts, help, thanks, a quest done for the NPC |
| `frustration` | attacks, insults, theft, a broken promise |
| `concern` | danger nearby, someone hurt, bad news |
| `curiosity` | a stranger, news, a question, something new |
| `neutral` | routine and small talk (the default) |

`intensity` in [0, 1] says how strong it is: a shove is 0.4, a stab is 1.0. An unknown reaction raises an error instead of quietly doing nothing.

## 4. Your game backend (5 min)

The game talks to **your** backend; only the backend holds the key. The repository has a complete FastAPI backend for that:

```bash
pip install fastapi uvicorn
cd Brainengine/examples/unity
uvicorn game_backend:app --port 8000
```

It defines three tavern characters, maps each NPC to one, and passes everything through `NpcGateway`. The gateway accepts only your NPC ids, keeps a separate memory per player, rate-limits players and never exposes the key. Check it from another terminal:

```bash
curl -s -X POST localhost:8000/npc/tor_guard/events \
  -H "Authorization: Bearer test-player-session" -H "Content-Type: application/json" \
  -d '{"text": "Player slaps the guard", "reaction": "frustration", "intensity": 0.9, "game_hour": 21.5}'

curl -s -X POST localhost:8000/npc/tor_guard/bark/evaluate \
  -H "Authorization: Bearer test-player-session" -H "Content-Type: application/json" \
  -d '{"game_hour": 21.6}'
```

The second call answers like `{"npc_id": "tor_guard", "should_bark": false, "intention": null, "trade_vetoed": true}`: the guard stays silent and will not trade with you right now.

Before you ship, replace `current_player` in `game_backend.py` with your real session check (Steam ticket, PlayFab, JWT and so on).

## 5. Unity (5 min)

1. Copy `examples/unity/BrainEngineNpcClient.cs` into your project (Unity 2021+ or Unity 6; no packages needed).
2. Add the component to the NPC's GameObject. Set **Game Backend Url** to your backend and **Npc Id** to `tor_guard`.
3. Wire it up:

```csharp
using BrainEngine.Unity;
using UnityEngine;

public class TorGuard : MonoBehaviour
{
    BrainEngineNpcClient brain;

    void Start()
    {
        brain = GetComponent<BrainEngineNpcClient>();
        brain.SetPlayerSession(MyLogin.SessionToken);      // your game session, never a be_live_ key
        brain.GameHour = () => MyDayNightCycle.Hour;       // 0..24
        InvokeRepeating(nameof(MaybeBark), 10f, 15f);      // ask every 15 s, off the frame
    }

    public async void OnSlapped(string interactionId)
    {
        await brain.SendWorldEventAsync("Player slaps the guard", "tavern_night", interactionId,
                                        reaction: "frustration", intensity: 0.9f);
    }

    async void MaybeBark()
    {
        var decision = await brain.EvaluateBarkAsync();
        if (decision.should_bark)
        {
            PlayBark(decision.intention);                  // your line, voice and animation
            await brain.CommitBarkAsync();                 // start the cooldown only after it played
        }
        shopButton.interactable = !decision.trade_vetoed;
    }
}
```

`MyLogin`, `MyDayNightCycle`, `PlayBark` and `shopButton` are your game's own pieces.

## Before you launch

- **Do not wait for the brain inside a frame.** A call takes 10-20 ms on our side plus your network round trip to the server. All component calls are `async`: fire them and react when they return.
- **Ticks:** every event, every bark check (evaluate or commit) and every character update counts towards your plan's daily tick limit; reading state does not. Checking every 10-30 s per NPC near the player is plenty, and NPCs far away need no checks.
- **Scopes:** the backend keeps a separate memory per player and NPC, and each such pair is one scope of your plan's quota. For one shared memory per NPC, create the gateway with `per_player_memory=False`.
- **Pass a stable `event_id`** (your interaction id) so retries are not counted twice.
- **Keep ticking at the game's night** if you want NPCs to sleep and learn from the day.
- **One character, many NPCs:** fifty guards can share `stern_guard` and still remember the player separately.

More: the [README](../README.md) covers characters, the game clock, learning during sleep and error handling.
