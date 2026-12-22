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
        string first;
        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage req, CancellationToken ct)
        {
            count++;
            var body = await req.Content.ReadAsStringAsync();
            if (count == 1)
            {
                if (req.RequestUri.AbsolutePath != "/api/agent/enroll") throw new Exception("URL");
                return new HttpResponseMessage(HttpStatusCode.Created) {
                    Content = new StringContent("{\"device_id\":\"00000000-0000-0000-0000-000000000001\",\"device_key\":\"local-test\"}")
                };
            }
            if (req.Headers.Authorization.Scheme != "Device" || body.Contains("local-test") || body.Contains("test-token"))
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
            var queue = new Pending();
            var now = DateTime.UtcNow;
            queue.Add(now.AddSeconds(-10), now, 90);
            using (var api = new Transport(new Checks()))
            {
                await api.Enroll("test-token");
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
