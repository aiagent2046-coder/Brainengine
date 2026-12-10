// Minimal stand-ins for the UnityEngine API the examples use, with Unity's names and
// signatures. They let the examples compile and run outside Unity; they are not Unity.
using System;
using System.Collections.Generic;
using System.Text;
using System.Text.Json;

namespace UnityEngine
{
    [AttributeUsage(AttributeTargets.Field)] public sealed class HeaderAttribute : Attribute { public HeaderAttribute(string header) { } }
    [AttributeUsage(AttributeTargets.Field)] public sealed class TooltipAttribute : Attribute { public TooltipAttribute(string tooltip) { } }
    [AttributeUsage(AttributeTargets.Field)] public sealed class RangeAttribute : Attribute { public RangeAttribute(float min, float max) { } }
    [AttributeUsage(AttributeTargets.Class, AllowMultiple = true)] public sealed class RequireComponentAttribute : Attribute { public RequireComponentAttribute(Type t) { } }

    public class Object { }

    public class GameObject : Object
    {
        private readonly List<Component> _components = new List<Component>();
        public T AddComponent<T>() where T : Component, new()
        {
            var c = new T(); c.gameObject = this; _components.Add(c); return c;
        }
        public T GetComponent<T>() where T : class
        {
            foreach (var c in _components) if (c is T t) return t;
            return null;
        }
    }

    public class Component : Object
    {
        public GameObject gameObject { get; internal set; }
        public T GetComponent<T>() where T : class => gameObject.GetComponent<T>();
    }

    public class Behaviour : Component { }
    public class MonoBehaviour : Behaviour { }

    public static class Debug
    {
        public static readonly List<string> Warnings = new List<string>();
        public static void LogWarning(object message) => Warnings.Add(message?.ToString());
    }

    public static class Time
    {
        public static float Now; // test hook
        public static float time => Now;
    }

    public static class Random
    {
        public static float Next = 0.25f; // test hook
        public static float value => Next;
    }

    public static class JsonUtility
    {
        private static readonly JsonSerializerOptions Options = new JsonSerializerOptions { IncludeFields = true };
        public static string ToJson(object obj) => JsonSerializer.Serialize(obj, obj.GetType(), Options);
        public static T FromJson<T>(string json) => JsonSerializer.Deserialize<T>(json, Options);
    }
}

namespace UnityEngine.Networking
{
    public class UploadHandler { public byte[] data; }
    public sealed class UploadHandlerRaw : UploadHandler { public UploadHandlerRaw(byte[] data) { this.data = data; } }
    public class DownloadHandler { public string text { get; internal set; } }
    public sealed class DownloadHandlerBuffer : DownloadHandler { }

    public sealed class UnityWebRequestAsyncOperation { public bool isDone => true; }

    public sealed class UnityWebRequest : IDisposable
    {
        public enum Result { InProgress, Success, ConnectionError, ProtocolError, DataProcessingError }

        /// <summary>Test hook: (method, url, body, headers) -> (status code, response text).</summary>
        public static Func<string, string, string, Dictionary<string, string>, (long, string)> Handler;

        private readonly string _url;
        private readonly string _method;
        private readonly Dictionary<string, string> _headers = new Dictionary<string, string>();
        public UploadHandler uploadHandler { get; set; }
        public DownloadHandler downloadHandler { get; set; }
        public int timeout { get; set; }
        public long responseCode { get; private set; }
        public Result result { get; private set; }

        public UnityWebRequest(string url, string method) { _url = url; _method = method; }
        public void SetRequestHeader(string name, string value) => _headers[name] = value;

        public UnityWebRequestAsyncOperation SendWebRequest()
        {
            string body = uploadHandler?.data == null ? "" : Encoding.UTF8.GetString(uploadHandler.data);
            (long code, string text) = Handler(_method, _url, body, _headers);
            responseCode = code;
            if (downloadHandler != null) downloadHandler.text = text;
            result = code >= 200 && code < 300 ? Result.Success : code == 0 ? Result.ConnectionError : Result.ProtocolError;
            return new UnityWebRequestAsyncOperation();
        }

        public void Dispose() { }
    }
}
