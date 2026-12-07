// Apache-2.0 — BrainEngine Unity C# Client for Autonomous Game NPCs (Unity 2021+ / Unity 6)
// Drop onto any NPC GameObject. Zero external NuGet packages required.

using System;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using UnityEngine;
using UnityEngine.Networking;

namespace BrainEngine.Unity
{
    [Serializable]
    public class IngestEventRequest
    {
        public string scope_id;
        public string event_id;
        public string user_input;
        public string environment_cue;
    }

    [Serializable]
    public class HeartbeatTickRequest
    {
        public bool commit_proactive_send = false;
    }

    public class BrainEngineNpcClient : MonoBehaviour
    {
        [Header("BrainEngine Cloud Connection")]
        public string baseUrl = "https://brain.drydock.co";
        public string apiKey = "be_live_replace_me";
        public string npcScopeId = "npc:tor_guard";

        private static readonly Regex CjkLeakRegex =
            new Regex(@"[\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF]+", RegexOptions.Compiled);

        /// <summary>
        /// Scrubs stray CJK tokens from multilingual LLM persona generations before UI subtitles/TTS.
        /// </summary>
        public static string SanitizeNpcLine(string rawLine)
        {
            if (string.IsNullOrEmpty(rawLine)) return string.Empty;
            return CjkLeakRegex.Replace(rawLine, string.Empty).Trim();
        }

        /// <summary>
        /// Feeds a player interaction or world crisis (brawl, provocation, trade offer) into the NPC scope.
        /// </summary>
        public async Task<string> IngestWorldEventAsync(string stimulus, string environmentCue = "tavern_day")
        {
            var payload = new IngestEventRequest
            {
                scope_id = npcScopeId,
                event_id = "evt_" + Guid.NewGuid().ToString("N").Substring(0, 16),
                user_input = stimulus,
                environment_cue = environmentCue
            };
            return await PostJsonAsync("/v1/ingest", JsonUtility.ToJson(payload));
        }

        /// <summary>
        /// Evaluates biological GABA anti-spam & autonomy gate before the NPC initiates unprompted barks.
        /// Pass commitSend = true only when the NPC will actually play the bark: committing starts
        /// the cooldown and counts toward the daily limit.
        /// </summary>
        public async Task<string> EvaluateHeartbeatAsync(bool commitSend = false)
        {
            string encodedScope = Uri.EscapeDataString(npcScopeId);
            var payload = new HeartbeatTickRequest { commit_proactive_send = commitSend };
            return await PostJsonAsync($"/v1/heartbeat/{encodedScope}", JsonUtility.ToJson(payload));
        }

        private async Task<string> PostJsonAsync(string path, string jsonBody)
        {
            string url = baseUrl.TrimEnd('/') + path;
            byte[] bodyBytes = Encoding.UTF8.GetBytes(jsonBody);

            using var req = new UnityWebRequest(url, "POST");
            req.uploadHandler = new UploadHandlerRaw(bodyBytes);
            req.downloadHandler = new DownloadHandlerBuffer();
            req.timeout = 15;
            req.SetRequestHeader("Content-Type", "application/json");
            if (!string.IsNullOrWhiteSpace(apiKey))
            {
                req.SetRequestHeader("X-API-Key", apiKey.Trim());
            }

            var op = req.SendWebRequest();
            while (!op.isDone)
            {
                await Task.Yield();
            }

            if (req.result != UnityWebRequest.Result.Success)
            {
                throw new Exception($"BrainEngine HTTP {req.responseCode}: {req.downloadHandler.text}");
            }
            return req.downloadHandler.text;
        }
    }
}
