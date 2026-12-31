using System;
using System.Net;
using System.Net.Http;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;

namespace Argus.Attended
{
    // Offline contract tests. Never connect to a real dashboard or read hardware.
    internal sealed class PilotChecks : HttpMessageHandler
    {
        readonly JavaScriptSerializer json = new JavaScriptSerializer();
        DateTime start = DateTime.UtcNow;
        string first;
        bool closed, drop = true;
        int calls;

        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage req, CancellationToken cancel)
        {
            calls++;
            string body = await req.Content.ReadAsStringAsync();
            object result;
            if (closed) return new HttpResponseMessage(HttpStatusCode.Forbidden);
            if (req.RequestUri.AbsolutePath == "/api/pilot/claim") {
                result = new Reply { device_id = Guid.NewGuid().ToString(), device_key = Transport.Proof(), label = "PILOT-test" };
            } else {
                if (req.Headers.Authorization == null) throw new Exception("Missing signature");
                if (body.Contains("\"action\":\"profile\""))
                    result = new Profile { company = "Example", employee = "Participant", label = "PILOT-test", minutes = 10080 };
                else if (body.Contains("\"action\":\"work_options\""))
                    result = new WorkOptions { counts=true, domains=new [] {"work.example.org"} };
                else if (body.Contains("\"action\":\"work_share\"")) {
                    Check(body.Contains("\"confirmed\":true") && body.Contains("\"changes\":2") &&
                          body.Contains("\"domain\":\"work.example.org\"") && body.Contains("\"event\":"));
                    result = new {shared=true};
                }
                else if (body.Contains("\"action\":\"managed_start\"")) {
                    if (!body.Contains("\"consent\":true") || (first != null && first != body))
                        throw new Exception("Consent or restart mismatch");
                    first = body;
                    if (drop) { drop = false; throw new HttpRequestException(); }
                    result = new Lease { started = start.ToString("o"), until = start.AddDays(7).ToString("o") };
                } else if (req.RequestUri.AbsolutePath == "/api/agent/events") result = new Reply();
                else throw new Exception("Unexpected request");
            }
            return new HttpResponseMessage(HttpStatusCode.OK) { Content = new StringContent(json.Serialize(result)) };
        }
        static void Check(bool condition)
        {
            if (!condition) throw new Exception("Managed pilot check failed");
        }
        public static async Task Run()
        {
            Protocol.Check();
            var json = new JavaScriptSerializer();
            string disk = null;
            Action<Assignment> save = delegate(Assignment a) { disk = json.Serialize(a); };
            var handler = new PilotChecks();
            using (var pilot = new Pilot(new Assignment(), save, handler)) {
                Check((await pilot.Handle("A","status")).phase == "Ready" && handler.calls == 0);
                Check((await pilot.Handle("A","connect")).challenge.Length == 64);
                Check((await pilot.Handle("B","poll")).phase == "Other" && handler.calls == 0);
                Check((await pilot.Handle("A","poll")).phase == "Consent");
                Check((await pilot.Handle("A","sample 23")).phase == "Consent" && handler.first == null);
                Check((await pilot.Handle("A","agree")).phase == "Retry" && disk != null);
            }
            var restart = new PilotChecks { start = handler.start, first = handler.first, drop = false };
            using (var pilot = new Pilot(json.Deserialize<Assignment>(disk), save, restart)) {
                Check((await pilot.Handle("B","status")).phase == "Other" && restart.calls == 0);
                Check((await pilot.Handle("A","status")).phase == "Active");
                Check((await pilot.Handle("A","sample 0")).phase == "Active");
                Check((await pilot.Handle("B","work_options")).phase == "Other");
                Check((await pilot.Handle("A","work_options")).work.counts);
                string prefix = "work_share " + Guid.NewGuid().ToString("N") + " 1800000000 60 2 ";
                Check((await pilot.Handle("A",prefix + "work.example.org/private")).phase == "Invalid");
                Check((await pilot.Handle("A",prefix + "work.example.org")).phase == "Shared");
            }
            using (var pilot = new Pilot(json.Deserialize<Assignment>(disk), save, new PilotChecks { closed = true })) {
                Check((await pilot.Handle("A","poll")).phase == "Ended");
                Check(json.Deserialize<Assignment>(disk).identity == null);
            }
            var past = new Assignment { owner = "A", until = DateTime.UtcNow.AddSeconds(-1).ToString("o") };
            using (var pilot = new Pilot(past, save, new PilotChecks()))
                Check((await pilot.Handle("A","poll")).phase == "Ended");
        }
    }
}
