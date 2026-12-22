using System;
using System.Net;
using System.Net.Http;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

namespace Argus.Attended
{
    // This handler has no connection to the network.
    internal sealed class Checks : HttpMessageHandler
    {
        int count;
        string refusal;
        internal Checks(string refusal = null) { this.refusal = refusal; }
        string first;
        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage req, CancellationToken ct)
        {
            count++;
            var body = await req.Content.ReadAsStringAsync();
            if (refusal != null) return new HttpResponseMessage(HttpStatusCode.Forbidden)
            {
                Content = new StringContent(refusal)
            };
            if (count == 1)
            {
                if (req.RequestUri.AbsolutePath != "/api/agent/enroll") throw new Exception("URL");
                return new HttpResponseMessage(HttpStatusCode.Created) {
                    Content = new StringContent("{\"device_id\":\"00000000-0000-0000-0000-000000000001\",\"device_key\":\"local-test\"}")
                };
            }
            if (req.Headers.Authorization.Scheme != "Device" || body.Contains("local-test") || body.Contains(new string('a', 41) + "-_"))
                throw new Exception("Unexpected credentials");
            if (count == 2)
            {
                first = body;
                return new HttpResponseMessage(HttpStatusCode.ServiceUnavailable);
            }
            if (count == 3 && (first != body || !body.Contains("\"app\":\"Argus pilot timer\"")))
                throw new Exception("Retry changed data");
            if (count == 4 && (!body.Contains("\"ended_at\":\"") || !body.Contains("\"events\":[]")))
                throw new Exception("Missing closure");
            if (count == 5) return new HttpResponseMessage(HttpStatusCode.Forbidden);
            return new HttpResponseMessage(HttpStatusCode.OK) { Content = new StringContent("{}") };
        }

        internal static async Task Run()
        {
            Protocol.Check();
            var sampleToken = new string('a', 41) + "-_";
            if (Transport.ValidToken(sampleToken.Substring(1)) || Transport.ValidToken(sampleToken + "X")
                || Transport.ValidToken(new string('a', 42) + "!")) throw new Exception("Token format");
            foreach (var reason in new[] { "", "Invalid or expired enrollment token." })
            {
                using (var failed = new Transport(new Checks(reason)))
                {
                    try { await failed.Enroll(sampleToken); throw new Exception("Expected refusal"); }
                    catch (Rejected ex)
                    {
                        if (ex.Message != (reason == "" ? "Check seat and pilot settings" : "Token not accepted"))
                            throw new Exception("Wrong refusal");
                    }
                }
            }
            var queue = new Pending();
            var now = DateTime.UtcNow;
            queue.Add(now.AddSeconds(-10), now, 90);
            using (var api = new Transport(new Checks()))
            {
                await api.Enroll(sampleToken);
                try { await api.Send(queue.Next(now), false); throw new Exception("Expected outage"); }
                catch (HttpRequestException) {}
                var retry = queue.Next(now);
                await api.Send(retry, false);
                queue.Accept(retry);
                if (queue.Count != 0) throw new Exception("Unacknowledged");
                await api.Send(null, true);
                try { await api.Send(null, false); throw new Exception("Expected rejection"); }
                catch (Rejected) {}
            }
        }
    }
}
