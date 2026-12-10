// Compiles the Unity examples (C# 9, as in Unity 2021) against UnityEngine stand-ins and
// checks DuelBot's logic and the client's requests. Run: dotnet run --project tests/unity
// This is not a Unity build: it cannot catch differences from the real Unity API.
using System;
using System.Collections.Generic;
using System.Threading.Tasks;
using BrainEngine.Unity;
using UnityEngine;
using UnityEngine.Networking;

public static class Tests
{
    private static int _failed;
    private static readonly List<(string method, string url, string body)> Requests = new List<(string, string, string)>();
    private static Queue<(long, string)> _responses = new Queue<(long, string)>();

    private static void Check(bool ok, string what)
    {
        Console.WriteLine((ok ? "PASS " : "FAIL ") + what);
        if (!ok) _failed++;
    }

    private static string Forecast(string top, float p, string zone) =>
        $"{{\"schema\":\"duel\",\"top_action\":\"{top}\",\"top_probability\":{p.ToString(System.Globalization.CultureInfo.InvariantCulture)},\"probabilities\":{{\"{top}\":{p.ToString(System.Globalization.CultureInfo.InvariantCulture)}}},\"zone\":\"{zone}\"}}";

    private static DuelBot NewBot(int lag = 0, float share = 1f, float commit = 0f, int window = 10)
    {
        var go = new GameObject();
        var client = go.AddComponent<BrainEngineNpcClient>();
        client.gameBackendUrl = "https://api.example-game.com/";
        client.SetPlayerSession("session-abc");
        var bot = go.AddComponent<DuelBot>();
        typeof(DuelBot).GetMethod("Awake", System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Instance).Invoke(bot, null);
        bot.perceptionLagDecisions = lag;
        bot.maxCounterShare = share;
        bot.counterCommitSeconds = commit;
        bot.shareWindow = window;
        return bot;
    }

    private static void Respond(params (long, string)[] responses)
    {
        Requests.Clear();
        _responses = new Queue<(long, string)>(responses);
    }

    public static async Task<int> Main()
    {
        UnityWebRequest.Handler = (method, url, body, headers) =>
        {
            Requests.Add((method, url, body));
            Check(headers.TryGetValue("Authorization", out var auth) && auth == "Bearer session-abc", "every request carries the player session");
            return _responses.Count > 0 ? _responses.Dequeue() : (200L, "{}");
        };

        // 1. Recording a decision posts the move and "name=value" features to the backend.
        var bot = NewBot();
        Respond((200, "{\"buffered\":1}"));
        await bot.OnPlayerMove("attack", true, false);
        Check(Requests.Count == 1 && Requests[0].url == "https://api.example-game.com/forecast/duel/decision", "decision goes to /forecast/duel/decision");
        Check(Requests[0].body.Contains("\"action\":\"attack\"") && Requests[0].body.Contains("distance=near") && Requests[0].body.Contains("ability=cooldown"), "decision body has action and features: " + Requests[0].body);

        // 2. Confident forecast -> counter from the table; mixed with Random < 0.5 -> counter; default zone -> default move.
        Respond((200, Forecast("attack", 0.9f, "counter")));
        string move = await bot.DecideNextMove(true, true);
        Check(move == "block", "counter zone plays the counter of the predicted move (attack -> block), got " + move);
        Check(Requests[0].url.EndsWith("/forecast/duel/next"), "forecast goes to /forecast/duel/next");
        Respond((200, Forecast("dodge", 0.6f, "mixed")));
        UnityEngine.Random.Next = 0.25f;
        Check(await bot.DecideNextMove(true, true) == "attack", "mixed zone counters when the coin says so (dodge -> attack)");
        Respond((200, Forecast("dodge", 0.6f, "mixed")));
        UnityEngine.Random.Next = 0.75f;
        Check(await bot.DecideNextMove(true, true) == bot.defaultMove, "mixed zone plays default otherwise");
        Respond((200, Forecast("heal", 0.3f, "default")));
        Check(await bot.DecideNextMove(true, true) == bot.defaultMove, "default zone plays the default move");
        Respond((200, Forecast("idle", 0.95f, "counter")));
        Check(await bot.DecideNextMove(true, true) == bot.defaultMove, "a predicted move without a counter rule plays default");

        // 3. Perception lag: acts on the forecast from `lag` decisions ago.
        var lagged = NewBot(lag: 1);
        Respond((200, Forecast("attack", 0.9f, "counter")), (200, Forecast("block", 0.9f, "counter")));
        Check(await lagged.DecideNextMove(true, true) == lagged.defaultMove, "lag 1: first decision has nothing perceived yet -> default");
        Check(await lagged.DecideNextMove(true, true) == "block", "lag 1: second decision acts on the FIRST forecast (attack -> block)");

        // 4. Counter-share cap: window 4, cap 0.5 -> no 4-move window holds more than 2 counters,
        //    and counters are spread out rather than played back to back at the start.
        var capped = NewBot(share: 0.5f, window: 4);
        var flags = new List<bool>();
        capped.MoveChosen += (m, c) => flags.Add(c);
        for (int i = 0; i < 20; i++)
        {
            Respond((200, Forecast("attack", 0.9f, "counter")));
            await capped.DecideNextMove(true, true);
        }
        bool within = true;
        for (int i = 0; i + 4 <= flags.Count; i++)
        {
            int n = 0;
            for (int j = i; j < i + 4; j++) if (flags[j]) n++;
            if (n > 2) within = false;
        }
        int total = 0;
        foreach (bool f in flags) if (f) total++;
        Check(within, "cap 0.5: no 4-move window holds more than 2 counters");
        Check(total == 10, $"cap 0.5 is actually used: 10 counters of 20 confident forecasts (got {total})");

        // 5. Commitment: within the window the committed counter is replayed without a network call.
        var committed = NewBot(commit: 1.0f);
        UnityEngine.Time.Now = 10f;
        Respond((200, Forecast("attack", 0.9f, "counter")));
        Check(await committed.DecideNextMove(true, true) == "block", "commits to the counter");
        Respond((200, Forecast("dodge", 0.9f, "counter")));
        UnityEngine.Time.Now = 10.5f;
        Check(await committed.DecideNextMove(true, true) == "block" && Requests.Count == 0, "within the commit window: same counter, no request (a feint can be punished)");
        UnityEngine.Time.Now = 11.5f;
        Check(await committed.DecideNextMove(true, true) == "attack" && Requests.Count == 1, "after the window: new forecast (dodge -> attack)");

        // 6. Backend failure: default move and a warning, no exception into the game loop.
        var failing = NewBot();
        Respond((502, "{\"detail\":\"NPC brain temporarily unavailable\"}"));
        Debug.Warnings.Clear();
        Check(await failing.DecideNextMove(true, true) == failing.defaultMove && Debug.Warnings.Count == 1, "backend 502 -> default move + warning");

        // 7. MoveChosen event fires with (move, isCounter).
        var evented = NewBot();
        (string m, bool c) last = (null, false);
        evented.MoveChosen += (m, c) => last = (m, c);
        Respond((200, Forecast("block", 0.9f, "counter")));
        await evented.DecideNextMove(true, true);
        Check(last == ("dodge", true), "MoveChosen(dodge, true) for a counter of block");

        // 8. The client refuses a BrainEngine key as the player session.
        var go = new GameObject();
        var client = go.AddComponent<BrainEngineNpcClient>();
        bool refused = false;
        try { client.SetPlayerSession("be_live_secret"); } catch (ArgumentException) { refused = true; }
        Check(refused, "SetPlayerSession rejects be_live_ keys");

        // 9. Schema names are escaped into the path.
        Respond((200, Forecast("attack", 0.9f, "counter")));
        client.SetPlayerSession("session-abc");
        await client.ForecastNextAsync("duel/../admin", "distance=near");
        Check(Requests[0].url == "https://api.example-game.com/forecast/duel%2F..%2Fadmin/next", "schema is URL-escaped: " + Requests[0].url);

        Console.WriteLine(_failed == 0 ? "ALL PASSED" : $"{_failed} FAILED");
        return _failed == 0 ? 0 : 1;
    }
}
