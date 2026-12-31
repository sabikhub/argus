using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Net.Http;
using System.Security.Cryptography;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using Microsoft.Win32;

namespace Argus.Attended
{
    // Only the service handles device credentials. A new MSI installation cannot
    // inherit an old approval, even if Windows retained the service profile.
    public sealed class Assignment
    {
        public string install, owner, session, code, until;
        public Reply identity;
        public Profile policy;
        public bool ended;
    }

    internal static class Vault
    {
        const string Path = @"Software\Nexity\ArgusPilot";
        static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
        static string Installation()
        {
            string stamp = Registry.GetValue(@"HKEY_LOCAL_MACHINE\" + Path, "Installed", null) as string;
            if (String.IsNullOrEmpty(stamp)) throw new InvalidDataException();
            return stamp;
        }
        public static Assignment Read()
        {
            var stamp = Installation();
            var encrypted = Registry.GetValue(@"HKEY_CURRENT_USER\" + Path, "Pilot", null) as byte[];
            if (encrypted != null) {
                var bytes = ProtectedData.Unprotect(encrypted, null, DataProtectionScope.CurrentUser);
                var saved = Json.Deserialize<Assignment>(Encoding.UTF8.GetString(bytes));
                if (saved.install == stamp) return saved;
            }
            return new Assignment { install = stamp };
        }
        public static void Write(Assignment state)
        {
            var bytes = Encoding.UTF8.GetBytes(Json.Serialize(state));
            var data = ProtectedData.Protect(bytes, null, DataProtectionScope.CurrentUser);
            using (var key = Registry.CurrentUser.CreateSubKey(Path)) {
                key.SetValue("Pilot", data, RegistryValueKind.Binary);
                key.Flush();
            }
        }
    }

    public sealed class Lease
    {
        public string started { get; set; }
        public string until { get; set; }
    }

    internal sealed partial class Transport
    {
        const string Managed = "1.3.0-managed";
        public async Task<Reply> Approval(string proof)
        {
            var result = await Post("/api/pilot/claim", new { proof = proof, version = Managed }, false);
            var reply = json.Deserialize<Reply>(result);
            if (reply.waiting) return null;
            Identify(reply);
            return reply;
        }
        public async Task<Profile> WeeklyPolicy(Assignment state)
        {
            Identify(state.identity);
            var p = json.Deserialize<Profile>(await Post(Route, new { action = "profile", version = Managed }, true));
            if (p.label != label || p.minutes != 10080) throw new Rejected("Invalid assignment");
            return p;
        }
        public async Task<string> Resume(Assignment state)
        {
            Identify(state.identity);
            session = Guid.Parse(state.session).ToString();
            code = state.code;
            var lease = json.Deserialize<Lease>(await Post(Route, new { action = "managed_start",
                session = session, code = code, profile = state.policy, consent = true }, true));
            if (Pilot.Time(lease.until) - Pilot.Time(lease.started) != TimeSpan.FromDays(7) ||
                (state.until != null && state.until != lease.until)) throw new Rejected("Deadline changed");
            started = lease.started;
            return lease.until;
        }
    }

    // This is the entire local response. No raw approval proof, device key,
    // Windows identifier or session credential is available to the status app.
    public sealed class Status
    {
        public string phase, challenge, until, link, usb;
        public Profile policy;
        public bool sheets;
        public WorkOptions work;
        public Status() {}
        public Status(string phase) { this.phase = phase; }
    }

    internal sealed class Pilot : IDisposable
    {
        readonly Transport api;
        readonly Action<Assignment> save;
        readonly UsbCheck usb = new UsbCheck();
        readonly Pending pending = new Pending();
        readonly Stopwatch clock = Stopwatch.StartNew();
        Assignment state;
        string proof, applicant, usbStatus = "Waiting";
        DateTime claimUntil, previous, nextUsb;
        bool connected;
        TimeSpan remaining;
        public Pilot(Assignment state, Action<Assignment> save, HttpMessageHandler handler)
        {
            this.state = state;
            this.save = save;
            api = new Transport(handler);
        }
        public static DateTime Time(string value)
        {
            return DateTimeOffset.Parse(value, CultureInfo.InvariantCulture).UtcDateTime;
        }
        bool Active()
        {
            return connected && clock.Elapsed < remaining && DateTime.UtcNow < Time(state.until);
        }
        Status End()
        {
            connected = false;
            state = new Assignment { install = state.install, ended = true };
            save(state);
            api.Dispose();
            return new Status("Ended");
        }
        Status Result(string phase)
        {
            return new Status(phase) { policy = state.policy, until = state.until, usb = usbStatus,
                sheets = connected && api.SheetsOnline };
        }
        public async Task<Status> Handle(string sid, string request)
        {
            if (String.IsNullOrEmpty(sid)) return new Status("Unavailable");
            if (state.ended) return new Status("Ended");
            if (state.owner != null && sid != state.owner) return new Status("Other");
            if (state.until != null && (DateTime.UtcNow >= Time(state.until) ||
                (connected && !Active()))) return End();
            try {
                if (state.identity == null) {
                    if (claimUntil < DateTime.UtcNow) proof = null;
                    if (proof != null && applicant != sid) return new Status("Other");
                    if (request == "connect" && proof == null) {
                        applicant = sid;
                        proof = Transport.Proof();
                        claimUntil = DateTime.UtcNow.AddMinutes(10);
                    }
                    if (proof == null) return new Status("Ready");
                    if (request == "poll") {
                        var identity = await api.Approval(proof);
                        if (identity != null) {
                            state.identity = identity;
                            state.owner = sid;
                            proof = null;
                            save(state);
                        }
                    }
                    if (proof != null)
                        return new Status("Pair") { challenge = Transport.Challenge(proof) };
                }
                if (state.session == null) {
                    if (request != "agree" || state.policy == null) {
                        if (state.policy == null) state.policy = await api.WeeklyPolicy(state);
                        return Result("Consent");
                    }
                    state.session = Guid.NewGuid().ToString();
                    state.code = Transport.Proof();
                    // A lost response must replay exactly the same start request.
                    save(state);
                }
                if (!connected) {
                    var deadline = await api.Resume(state);
                    state.until = deadline;
                    remaining = Time(deadline) - DateTime.UtcNow;
                    if (remaining <= TimeSpan.Zero) return End();
                    save(state);
                    await api.Send(null, false);
                    previous = DateTime.UtcNow;
                    clock.Restart();
                    connected = true;
                }
                if (!Active()) return End();
                if (request == "work_options" || request.StartsWith("work_share ", StringComparison.Ordinal))
                    return await api.WorkRequest(request);
                if (request == "sheets" && state.policy.sheets > 0) {
                    var status = Result("Active");
                    status.link = await api.Browser();
                    return status;
                }
                if (request.StartsWith("track ", StringComparison.Ordinal) && state.policy.auto) {
                    Record(request.Substring(6));
                    var batch = pending.Next(DateTime.UtcNow);
                    if (batch != null) { await api.Send(batch, false); pending.Accept(batch); }
                    return Active() ? Result("Active") : End();
                }
                int idle;
                if (request.StartsWith("sample ", StringComparison.Ordinal) &&
                    Int32.TryParse(request.Substring(7), out idle) && idle >= 0) {
                    var now = DateTime.UtcNow;
                    if ((now - previous).TotalSeconds >= 9) {
                        // Automatic logging sends its own intervals. The timer would count the same time twice.
                        if (!state.policy.auto) pending.Add(previous, now, idle);
                        previous = now;
                        var batch = pending.Next(now);
                        await api.Send(batch, false);
                        if (batch != null) pending.Accept(batch);
                    }
                    if (state.policy.usb && now >= nextUsb && Active()) {
                        nextUsb = now.AddSeconds(10);
                        try {
                            await usb.Scan(api, Active);
                            usbStatus = "Connected";
                        } catch (Rejected) { throw; }
                        catch (Exception) { usbStatus = "Check USB access"; }
                    }
                }
                return Active() ? Result("Active") : End();
            } catch (Rejected) {
                if (state.identity == null) { proof = null; return new Status("Declined"); }
                return End();
            } catch (HttpRequestException) { return Retry(); }
              catch (TaskCanceledException) { return Retry(); }
        }
        void Record(string json)
        {
            Use[] uses;
            try { uses = new System.Web.Script.Serialization.JavaScriptSerializer().Deserialize<Use[]>(json); }
            catch (Exception) { return; }
            if (uses == null || uses.Length == 0 || uses.Length > 20) return;
            var now = DateTime.UtcNow;
            var items = new System.Collections.Generic.List<Interval>();
            foreach (var use in uses)
                if (Segment.Valid(use, Time(state.until).AddDays(-7), now)) items.Add(new Segment(use));
            if (items.Count > 0) pending.Add(new Batch(Time(items[0].start), items.ToArray()));
        }
        Status Retry()
        {
            connected = false;
            return Result("Retry");
        }
        public void Dispose() { api.Dispose(); }
    }
}
