// Apache-2.0 — BrainEngine Unity C# Client for Autonomous Game NPCs (Unity 2021+ / Unity 6)
// Drop onto any NPC GameObject. Zero external NuGet packages required.
//
// SECURITY: this component never holds a BrainEngine API key. Anything inside a game build
// (serialized fields, assets, IL2CPP metadata) and anything it sends can be extracted by
// players, and a `be_live_...` key grants access to every scope and the quota of your tenant.
// The component talks to YOUR game backend (see game_backend.py next to this file), which
// authenticates the player with your own game session and keeps the key on the server.

using System;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using UnityEngine;
using UnityEngine.Networking;

namespace BrainEngine.Unity
{
    [Serializable]
    public class NpcEventRequest
    {
        public string text;
        public string environment_cue;
        public string event_id;
        public float game_hour = -1f; // < 0: not set (JsonUtility cannot serialize null)
        public string reaction;       // curiosity | warmth | concern | frustration | neutral
        public float intensity = -1f; // [0, 1]; < 0: engine default
    }

    [Serializable]
    public class NpcBarkRequest
    {
        public float game_hour = -1f;
    }

    [Serializable]
    public class PlayerDecisionRequest
    {
        public string action;
        public string[] features; // "name=value" pairs (JsonUtility cannot serialize dictionaries)
    }

    [Serializable]
    public class PlayerForecastRequest
    {
        public string[] features;
    }

    /// <summary>The player's likely next move (engine 1.13.0+).</summary>
    [Serializable]
    public class PlayerForecast
    {
        public string schema;
        public string top_action;
        public float top_probability;
        public string zone; // "counter" | "mixed" | "default"
    }

    [Serializable]
    public class NpcBarkDecision
    {
        public string npc_id;
        public bool should_bark;
        public string intention;
        public bool trade_vetoed;
    }

    public class BrainEngineNpcClient : MonoBehaviour
    {
        [Header("Your game backend (holds the BrainEngine key server-side)")]
        [Tooltip("Base URL of your own backend, e.g. https://api.mygame.com. Never brain.drydock.co.")]
        public string gameBackendUrl = "https://api.example-game.com";

        [Tooltip("NPC id from the backend allow-list, e.g. tor_guard. Its character (temperament) is set on the backend.")]
        public string npcId = "tor_guard";

        /// <summary>
        /// Optional source of the in-game hour [0, 24), e.g. () => DayNightCycle.Hour.
        /// When set, every call carries it so NPCs with a game clock sleep when it is night in the game.
        /// </summary>
        [NonSerialized] public Func<float> GameHour;

        // Set at runtime after the player logs in. Not serialized, so it never lands in scenes or prefabs.
        [NonSerialized] private string _playerSessionToken;

        private static readonly Regex CjkLeakRegex =
            new Regex(@"[　-〿぀-ヿ㐀-䶿一-鿿豈-﫿＀-￯]+", RegexOptions.Compiled);

        /// <summary>
        /// Provide the player's game session token (from your own login flow). A BrainEngine key is rejected.
        /// </summary>
        public void SetPlayerSession(string sessionToken)
        {
            if (!string.IsNullOrEmpty(sessionToken) && sessionToken.Trim().StartsWith("be_live_", StringComparison.Ordinal))
            {
                throw new ArgumentException("Never put a BrainEngine API key in the game client; pass your game session token.");
            }
            _playerSessionToken = sessionToken;
        }

        /// <summary>
        /// Scrubs stray CJK tokens from multilingual LLM persona generations before UI subtitles/TTS.
        /// </summary>
        public static string SanitizeNpcLine(string rawLine)
        {
            if (string.IsNullOrEmpty(rawLine)) return string.Empty;
            return Regex.Replace(CjkLeakRegex.Replace(rawLine, " "), @"\s{2,}", " ").Trim();
        }

        /// <summary>
        /// Feeds a player interaction or world event (brawl, provocation, trade offer) into the NPC memory.
        /// Pass a stable eventId (e.g. your interaction id) so retries are deduplicated.
        /// The cloud does not read the text: <paramref name="reaction"/> (curiosity, warmth, concern,
        /// frustration, neutral) and <paramref name="intensity"/> [0, 1] are what change the NPC's mood.
        /// </summary>
        public Task<string> SendWorldEventAsync(
            string text,
            string environmentCue = "tavern_day",
            string eventId = null,
            string reaction = null,
            float intensity = -1f)
        {
            var payload = new NpcEventRequest
            {
                text = text,
                environment_cue = environmentCue,
                event_id = eventId,
                game_hour = CurrentGameHour(),
                reaction = reaction,
                intensity = intensity
            };
            return PostJsonAsync($"/npc/{Uri.EscapeDataString(npcId)}/events", JsonUtility.ToJson(payload));
        }

        /// <summary>
        /// Asks whether the NPC should bark unprompted right now. Evaluates only; nothing is committed.
        /// </summary>
        public async Task<NpcBarkDecision> EvaluateBarkAsync()
        {
            string json = await PostJsonAsync($"/npc/{Uri.EscapeDataString(npcId)}/bark/evaluate", BarkBody());
            return JsonUtility.FromJson<NpcBarkDecision>(json);
        }

        /// <summary>
        /// Call after the bark was actually played: starts the NPC's cooldown on the server.
        /// </summary>
        public Task<string> CommitBarkAsync()
        {
            return PostJsonAsync($"/npc/{Uri.EscapeDataString(npcId)}/bark/commit", BarkBody());
        }

        /// <summary>
        /// Reports a move the player actually made, in the order it happened. The backend buffers
        /// moves and sends them in batches, so calling this on every player action is cheap.
        /// </summary>
        public Task<string> RecordDecisionAsync(string schema, string action, params string[] features)
        {
            var payload = new PlayerDecisionRequest { action = action, features = features ?? Array.Empty<string>() };
            return PostJsonAsync($"/forecast/{Uri.EscapeDataString(schema)}/decision", JsonUtility.ToJson(payload));
        }

        /// <summary>
        /// Asks for the player's likely next move and the bot's zone: "counter" (commit to your counter
        /// of top_action), "mixed" (hedge) or "default". Rate-limited per player on the backend.
        /// </summary>
        public async Task<PlayerForecast> ForecastNextAsync(string schema, params string[] features)
        {
            var payload = new PlayerForecastRequest { features = features ?? Array.Empty<string>() };
            string json = await PostJsonAsync($"/forecast/{Uri.EscapeDataString(schema)}/next", JsonUtility.ToJson(payload));
            return JsonUtility.FromJson<PlayerForecast>(json);
        }

        private float CurrentGameHour()
        {
            if (GameHour == null) return -1f;
            float hour = GameHour();
            return hour >= 0f && hour < 24f ? hour : -1f;
        }

        private string BarkBody()
        {
            return JsonUtility.ToJson(new NpcBarkRequest { game_hour = CurrentGameHour() });
        }

        private async Task<string> PostJsonAsync(string path, string jsonBody)
        {
            if (string.IsNullOrEmpty(_playerSessionToken))
            {
                throw new InvalidOperationException("Call SetPlayerSession() after the player logs in.");
            }
            string url = gameBackendUrl.TrimEnd('/') + path;
            byte[] bodyBytes = Encoding.UTF8.GetBytes(jsonBody);

            using var req = new UnityWebRequest(url, "POST");
            req.uploadHandler = new UploadHandlerRaw(bodyBytes);
            req.downloadHandler = new DownloadHandlerBuffer();
            req.timeout = 15;
            req.SetRequestHeader("Content-Type", "application/json");
            req.SetRequestHeader("Authorization", "Bearer " + _playerSessionToken);

            var op = req.SendWebRequest();
            while (!op.isDone)
            {
                await Task.Yield();
            }

            if (req.result != UnityWebRequest.Result.Success)
            {
                throw new Exception($"Game backend HTTP {req.responseCode}: {req.downloadHandler.text}");
            }
            return req.downloadHandler.text;
        }
    }
}
