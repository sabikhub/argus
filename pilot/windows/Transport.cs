using System;
using System.Globalization;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;

namespace Argus.Attended
{
    internal sealed class Rejected : Exception
    {
        public Rejected(string reason) : base(reason) {}
        public Rejected(int code) : base("Server refused the request (HTTP " + code + ").") {}
    }

    internal sealed partial class Transport : IDisposable
    {
        readonly JavaScriptSerializer json = new JavaScriptSerializer();
        readonly HttpClient client;
        readonly string session = Guid.NewGuid().ToString();
        string label = "PILOT-" + Guid.NewGuid().ToString("N").Substring(0, 8);
        string device, key, started;
        public string Label { get { return label; } }

        public Transport(HttpMessageHandler handler)
        {
            client = new HttpClient(handler);
            client.BaseAddress = new Uri("https://argus.nexityservices.com/");
            client.Timeout = TimeSpan.FromSeconds(6);
            client.MaxResponseContentBufferSize = 16384;
        }

        async Task<string> Post(string path, object payload, bool signed, string bearer = null)
        {
            var bytes = Encoding.UTF8.GetBytes(json.Serialize(payload));
            using (var req = new HttpRequestMessage(HttpMethod.Post, path))
            {
                req.Content = new ByteArrayContent(bytes);
                req.Content.Headers.ContentType = new MediaTypeHeaderValue("application/json");
                if (bearer != null) req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", bearer);
                if (signed)
                {
                    string stamp = DateTimeOffset.UtcNow.ToUnixTimeSeconds().ToString(CultureInfo.InvariantCulture);
                    req.Headers.Add("X-Timestamp", stamp);
                    req.Headers.Authorization = new AuthenticationHeaderValue("Device",
                        device + ":" + Protocol.Sign(key, stamp, bytes, path));
                }
                using (var res = await client.SendAsync(req))
                {
                    int status = (int)res.StatusCode;
                    if (status == 408 || status == 429 || status >= 500) throw new HttpRequestException();
                    if (signed && status == 409 && path == "/api/pilot/desktop")
                    {
                        string error = await res.Content.ReadAsStringAsync();
                        if (error.Contains("already_running"))
                            throw new Rejected("This PC already has an open session. Check the taskbar or tray. An admin can end a stale session in Protection.");
                        throw new Rejected("Settings changed. Return to start to load the current policy.");
                    }
                    if (!signed && status == 403)
                    {
                        // Never echo server bodies or any part of a participant's token.
                        var error = await res.Content.ReadAsStringAsync();
                        if (error.Contains("Invalid or expired enrollment token."))
                            throw new Rejected("Token not accepted");
                        if (error.Contains("Seat limit reached") || error.Trim().Length == 0)
                            throw new Rejected("Check seat and pilot settings");
                    }
                    if (status != (path == "/api/agent/enroll" ? 201 : 200)) throw new Rejected(status);
                    return await res.Content.ReadAsStringAsync();
                }
            }
        }

        public static bool ValidToken(string token)
        {
            return token != null && token.Length == 43 &&
                System.Text.RegularExpressions.Regex.IsMatch(token, @"\A[A-Za-z0-9_-]{43}\z");
        }

        public async Task Enroll(string token)
        {
            if (!ValidToken(token)) throw new Rejected("Invalid token format");
            // This is the attended wire protocol version accepted by the existing server.
            var response = await Post("/api/agent/enroll", new {
                token = token, hostname = label, os_version = "Windows pilot", agent_version = "0.1.0-pilot"
            }, false);
            var identity = json.DeserializeObject(response) as System.Collections.Generic.Dictionary<string, object>;
            device = Guid.Parse((string)identity["device_id"]).ToString();
            key = (string)identity["device_key"];
            if (String.IsNullOrEmpty(key)) throw new InvalidOperationException();
            started = DateTime.UtcNow.ToString("o");
        }

        public async Task Send(Batch batch, bool closing)
        {
            string response = await Post("/api/agent/events", new {
                session = new { client_session_id = session, sid = label, username = label, domain = "PILOT",
                    started_at = started, ended_at = closing ? DateTime.UtcNow.ToString("o") : null },
                events = batch == null ? new Interval[0] : batch.Items
            }, true);
            SheetsOnline = json.Deserialize<Reply>(response).sheets_online;
        }

        public void Dispose() { client.Dispose(); key = null; device = null; }
    }
}
