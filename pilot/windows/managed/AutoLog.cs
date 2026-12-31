using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Windows.Automation;

namespace Argus.Attended
{
    // One stretch of time in one app and site. No titles, addresses beyond the site name, or copied text.
    public sealed class Use
    {
        public string app, domain, start, end;
        public bool idle;
        public int copies;
    }

    public sealed class Segment : Interval
    {
        public string url { get; private set; }
        public int copies { get; private set; }

        public Segment(Use use) : base(Pilot.Time(use.start), Pilot.Time(use.end), use.idle)
        {
            app = use.app;
            url = String.IsNullOrEmpty(use.domain) ? "" : "https://" + use.domain + "/";
            copies = use.copies;
        }

        public static bool Valid(Use use, DateTime after, DateTime now)
        {
            if (use == null || use.app == null || !Regex.IsMatch(use.app, @"\A[A-Za-z0-9 _.+-]{1,64}\z")) return false;
            if (!String.IsNullOrEmpty(use.domain) && !WorkOptions.ValidSite(use.domain)) return false;
            DateTime a, b;
            try { a = Pilot.Time(use.start); b = Pilot.Time(use.end); }
            catch (FormatException) { return false; }
            return a >= after && b > a && b <= now.AddSeconds(2) && (b - a).TotalSeconds <= 30 &&
                use.copies >= 0 && use.copies <= 100;
        }
    }

    // Runs in the signed-in user's session, only while the approved assignment includes automatic logging.
    internal sealed class Recorder
    {
        [DllImport("user32.dll")]
        static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll")]
        static extern uint GetWindowThreadProcessId(IntPtr window, out uint process);
        [DllImport("user32.dll")]
        static extern uint GetClipboardSequenceNumber();

        readonly object gate = new object();
        readonly List<Use> done = new List<Use>();
        Use current;
        uint clipboard;

        static string Site(IntPtr window)
        {
            try {
                var box = AutomationElement.FromHandle(window).FindFirst(TreeScope.Descendants,
                    new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Edit));
                object pattern;
                // A focused address bar holds what is being typed, not the page that is open.
                if (box == null || box.Current.HasKeyboardFocus ||
                    !box.TryGetCurrentPattern(ValuePattern.Pattern, out pattern)) return "";
                string text = ((ValuePattern)pattern).Current.Value.Trim();
                if (text.IndexOf(' ') >= 0) return "";
                if (text.IndexOf("://", StringComparison.Ordinal) < 0) text = "https://" + text;
                Uri address;
                if (!Uri.TryCreate(text, UriKind.Absolute, out address) ||
                    (address.Scheme != "https" && address.Scheme != "http")) return "";
                string host = address.Host.ToLowerInvariant();
                return WorkOptions.ValidSite(host) ? host : "";
            } catch (Exception) { return ""; }
        }

        public void Sample(bool idle)
        {
            lock (gate) {
                string app = "Unknown", domain = "";
                var window = GetForegroundWindow();
                uint id;
                if (window != IntPtr.Zero && GetWindowThreadProcessId(window, out id) != 0) {
                    try {
                        using (var process = Process.GetProcessById((int)id)) app = process.ProcessName + ".exe";
                    } catch (Exception) { /* The process has ended. */ }
                    if (!Regex.IsMatch(app, @"\A[A-Za-z0-9 _.+-]{1,64}\z")) app = "Unknown";
                    if (Regex.IsMatch(app, @"\A(chrome|msedge|brave|firefox|opera)\.exe\z", RegexOptions.IgnoreCase))
                        domain = Site(window);
                }
                var now = DateTime.UtcNow;
                uint sequence = GetClipboardSequenceNumber();
                bool copied = clipboard != 0 && sequence != 0 && sequence != clipboard;
                clipboard = sequence;
                if (current != null) {
                    var began = Pilot.Time(current.start);
                    // A long pause means sleep or lock. Do not count it as use.
                    bool paused = (now - Pilot.Time(current.end)).TotalSeconds > 15;
                    if (!paused) current.end = now.ToString("o");
                    if (paused || current.app != app || current.domain != domain || current.idle != idle ||
                        (now - began).TotalSeconds >= 20) Close();
                }
                if (current == null)
                    current = new Use { app = app, domain = domain, idle = idle,
                        start = now.ToString("o"), end = now.ToString("o") };
                if (copied && current.copies < 100) current.copies++;
            }
        }

        void Close()
        {
            if (current != null && current.end != current.start && done.Count < 200) done.Add(current);
            current = null;
        }

        public Use[] Take()
        {
            lock (gate) {
                int count = Math.Min(20, done.Count);
                var batch = done.GetRange(0, count).ToArray();
                done.RemoveRange(0, count);
                return batch;
            }
        }

        public void Clear()
        {
            lock (gate) { done.Clear(); current = null; clipboard = 0; }
        }
    }
}
