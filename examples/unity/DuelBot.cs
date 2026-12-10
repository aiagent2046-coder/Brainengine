// Apache-2.0 — "Duel in the tavern": a bot that learns the player's habits (BrainEngine 1.13.0+).
// Requires BrainEngineNpcClient on the same GameObject and the /forecast routes of game_backend.py.
//
// The forecast tells the bot what the player is likely to do next and how sure the engine is
// (zone). This component turns that into a move and makes the bot beatable on purpose: a bot
// that always guesses right is no fun. The weakness knobs are all game-side:
//   - perceptionLagDecisions: the bot acts on what it predicted a few player moves ago, so a
//     player who changes style gets a window before the bot catches up;
//   - maxCounterShare: at most this share of recent moves may be counters, so a predictable
//     player can bait the bot (the cloud has its own cap as well);
//   - counterCommitSeconds: once the bot commits to a counter it cannot cancel it, so a feint
//     that draws the counter can be punished.
// Wire your input to OnPlayerMove and your bot's turn to DecideNextMove.

using System;
using System.Collections.Generic;
using System.Threading.Tasks;
using UnityEngine;

namespace BrainEngine.Unity
{
    [Serializable]
    public class CounterRule
    {
        public string playerMove;  // e.g. "attack"
        public string botResponse; // e.g. "block"
    }

    [RequireComponent(typeof(BrainEngineNpcClient))]
    public class DuelBot : MonoBehaviour
    {
        [Header("Forecast schema registered on the backend")]
        public string schema = "duel";

        [Header("Your counters: predicted player move -> bot move")]
        public List<CounterRule> counters = new List<CounterRule>
        {
            new CounterRule { playerMove = "attack", botResponse = "block" },
            new CounterRule { playerMove = "block", botResponse = "dodge" },
            new CounterRule { playerMove = "dodge", botResponse = "attack" },
            new CounterRule { playerMove = "heal", botResponse = "attack" },
        };

        [Tooltip("Move when the bot has no confident read on the player.")]
        public string defaultMove = "attack";

        [Header("Weakness (keeps the duel fun)")]
        [Range(0, 5)] public int perceptionLagDecisions = 1;
        [Range(0f, 1f)] public float maxCounterShare = 0.5f;
        [Range(0f, 3f)] public float counterCommitSeconds = 0.6f;
        [Range(1, 50)] public int shareWindow = 10;

        /// <summary>Raised with the move the bot decided on; play it in your combat system.</summary>
        public event Action<string, bool> MoveChosen; // (move, isCounter)

        private BrainEngineNpcClient _client;
        private readonly Queue<PlayerForecast> _perceived = new Queue<PlayerForecast>();
        private readonly Queue<bool> _recentCounters = new Queue<bool>();
        private float _committedUntil;
        private string _committedMove;

        private void Awake()
        {
            _client = GetComponent<BrainEngineNpcClient>();
        }

        /// <summary>Call on every move the player makes, with the context that drives it.</summary>
        public Task OnPlayerMove(string move, bool near, bool abilityReady)
        {
            return _client.RecordDecisionAsync(schema, move, Features(near, abilityReady));
        }

        /// <summary>Call when it is the bot's turn to act.</summary>
        public async Task<string> DecideNextMove(bool near, bool abilityReady)
        {
            if (Time.time < _committedUntil && _committedMove != null)
            {
                return Emit(_committedMove, true); // committed: a feint gets punished here
            }

            PlayerForecast fresh;
            try
            {
                fresh = await _client.ForecastNextAsync(schema, Features(near, abilityReady));
            }
            catch (Exception ex)
            {
                Debug.LogWarning($"DuelBot: forecast unavailable, playing default ({ex.Message})");
                return Emit(defaultMove, false);
            }

            // Perception lag: act on the forecast from a few moves ago.
            _perceived.Enqueue(fresh);
            if (_perceived.Count <= perceptionLagDecisions)
            {
                return Emit(defaultMove, false);
            }
            PlayerForecast seen = _perceived.Dequeue();

            string counter = CounterFor(seen.top_action);
            bool wantsCounter = counter != null && (seen.zone == "counter"
                || (seen.zone == "mixed" && UnityEngine.Random.value < 0.5f));
            if (wantsCounter && CounterAllowed())
            {
                _committedMove = counter;
                _committedUntil = Time.time + counterCommitSeconds;
                return Emit(counter, true);
            }
            return Emit(defaultMove, false);
        }

        private string Emit(string move, bool isCounter)
        {
            _recentCounters.Enqueue(isCounter);
            while (_recentCounters.Count > shareWindow) _recentCounters.Dequeue();
            MoveChosen?.Invoke(move, isCounter);
            return move;
        }

        // A counter is allowed if, counting it, the last shareWindow moves hold at most
        // maxCounterShare * shareWindow counters (the same rule the cloud's CounterPolicy uses).
        private bool CounterAllowed()
        {
            bool[] recent = _recentCounters.ToArray();
            int counters = 1; // this one
            for (int i = Math.Max(0, recent.Length - (shareWindow - 1)); i < recent.Length; i++)
            {
                if (recent[i]) counters++;
            }
            return counters <= maxCounterShare * shareWindow + 1e-6f;
        }

        private string CounterFor(string playerMove)
        {
            foreach (CounterRule rule in counters)
            {
                if (rule.playerMove == playerMove) return rule.botResponse;
            }
            return null;
        }

        private static string[] Features(bool near, bool abilityReady)
        {
            return new[] { "distance=" + (near ? "near" : "far"), "ability=" + (abilityReady ? "ready" : "cooldown") };
        }
    }
}
