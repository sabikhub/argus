using System;
using System.Collections.Generic;
using System.IO;
using System.Management;
using System.Security.Cryptography;
using System.Text;
using System.Threading.Tasks;

namespace Argus.Attended
{
    public sealed class Profile
    {
        public bool auto { get; set; }
        public string company { get; set; }
        public string employee { get; set; }
        public string label { get; set; }
        public int sheets { get; set; }
        public bool block { get; set; }
        public bool usb { get; set; }
        public int minutes { get; set; }
    }

    public sealed class Reply
    {
        public bool waiting { get; set; }
        public bool sheets_online { get; set; }
        public string device_id { get; set; }
        public string device_key { get; set; }
        public string label { get; set; }
        public string ticket { get; set; }
        public string code { get; set; }
    }

    internal sealed partial class Transport
    {
        const string Route = "/api/pilot/desktop";
        static readonly string Storage = Path.Combine(Environment.GetFolderPath(
            Environment.SpecialFolder.LocalApplicationData), "Nexity", "Argus", "pair.dat");
        string code;
        public bool SheetsOnline { get; private set; }
        public bool Paired { get { return key != null; } }
        public static string Proof()
        {
            byte[] random = new byte[32];
            using (var generator = RandomNumberGenerator.Create()) generator.GetBytes(random);
            return Convert.ToBase64String(random).TrimEnd('=').Replace('+','-').Replace('/','_');
        }
        public static string Challenge(string proof)
        {
            using (var sha = SHA256.Create())
                return BitConverter.ToString(sha.ComputeHash(Encoding.UTF8.GetBytes(proof))).Replace("-", "").ToLowerInvariant();
        }
        void Identify(Reply identity)
        {
            device = Guid.Parse(identity.device_id).ToString();
            if (String.IsNullOrEmpty(identity.device_key) || String.IsNullOrEmpty(identity.label))
                throw new InvalidDataException();
            label = identity.label;
            key = identity.device_key;
        }
        public void Restore()
        {
            if (!File.Exists(Storage)) return;
            byte[] bytes = ProtectedData.Unprotect(File.ReadAllBytes(Storage), null, DataProtectionScope.CurrentUser);
            Identify(json.Deserialize<Reply>(Encoding.UTF8.GetString(bytes)));
        }
        public async Task<bool> Claim(string proof)
        {
            string result = await Post("/api/pilot/claim", new { proof = proof }, false);
            var identity = json.Deserialize<Reply>(result);
            if (identity.waiting) return false;
            Directory.CreateDirectory(Path.GetDirectoryName(Storage));
            var temp = Storage + "." + Guid.NewGuid().ToString("N");
            File.WriteAllBytes(temp, ProtectedData.Protect(Encoding.UTF8.GetBytes(result), null,
                DataProtectionScope.CurrentUser));
            if (File.Exists(Storage)) File.Replace(temp, Storage, null);
            else File.Move(temp, Storage);
            Identify(identity);
            return true;
        }
        public async Task<Profile> ProfileInfo()
        {
            var p = json.Deserialize<Profile>(await Post(Route, new { action = "profile", version = "1.2.0" }, true));
            if (p.label != label || (p.minutes != 30 && p.minutes != 120 && p.minutes != 240 && p.minutes != 480))
                throw new Rejected("Check the PC assignment and app version.");
            return p;
        }
        public async Task Start(Profile profile)
        {
            var result = await Post(Route, new { action = "start", profile = profile,
                session = session, minutes = profile.minutes }, true);
            code = json.Deserialize<Reply>(result).code;
            if (!ValidToken(code)) throw new InvalidDataException();
            started = DateTime.UtcNow.ToString("o");
        }
        public async Task<string> Browser()
        {
            var response = await Post(Route, new { action = "browser", session = session, code = code }, true);
            string ticket = json.Deserialize<Reply>(response).ticket;
            if (!ValidToken(ticket)) throw new InvalidDataException();
            return "https://argus.nexityservices.com/connect-sheets#" + ticket;
        }
        public async Task Usb(object payload)
        {
            await Post("/api/pilot/protection", payload, false, code);
        }
    }

    internal sealed class UsbCheck
    {
        Dictionary<string,string> previous;
        readonly Queue<object> pending = new Queue<object>();
        public static string Category(string service, string kind)
        {
            if (service == "USBSTOR" || service == "UASPStor" || kind == "DiskDrive") return "storage";
            if (service.StartsWith("USBHUB", StringComparison.OrdinalIgnoreCase)) return "hub";
            switch (kind)
            {
                case "Keyboard": case "Mouse": case "HIDClass": return "input";
                case "WPD": return "phone";
                case "Net": return "network";
                case "Printer": case "PrintQueue": return "printer";
                default: return "other";
            }
        }
        public static Dictionary<string,string> Read()
        {
            var result = new Dictionary<string,string>();
            using (var query = new ManagementObjectSearcher(
                @"SELECT PNPDeviceID, Service, PNPClass FROM Win32_PnPEntity WHERE Present = TRUE AND PNPDeviceID LIKE 'USB\\VID_%'"))
            using (var rows = query.Get())
                foreach (ManagementObject row in rows)
                    using (row) result[(string)row["PNPDeviceID"]] =
                        Category(Convert.ToString(row["Service"]), Convert.ToString(row["PNPClass"]));
            return result;
        }
        void Add(string action, string category)
        {
            if (pending.Count >= 1000) throw new InvalidOperationException();
            pending.Enqueue(new { id = Guid.NewGuid().ToString(), action = action,
                source = category, recipients = new string[0] });
        }
        public async Task Scan(Transport api, Func<bool> active)
        {
            var current = await Task.Run(() => Read());
            if (!active()) return;
            foreach (var entry in current)
                if (previous == null || !previous.ContainsKey(entry.Key))
                    Add(previous == null ? "usb_present" : "usb_connected", entry.Value);
            if (previous != null)
                foreach (var entry in previous)
                    if (!current.ContainsKey(entry.Key)) Add("usb_removed", entry.Value);
            previous = current;
            while (active() && pending.Count > 0)
            {
                await api.Usb(pending.Peek());
                pending.Dequeue();
            }
            if (active()) await api.Usb(new { action = "usb_status" });
        }
    }
}
