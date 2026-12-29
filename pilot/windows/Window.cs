using System;
using System.Diagnostics;
using System.IO;
using System.Drawing;
using System.Net.Http;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using System.Windows.Forms;
using System.Reflection;

[assembly: System.Runtime.Versioning.TargetFramework(".NETFramework,Version=v4.8")]
[assembly: AssemblyTitle("Argus Attended")]
[assembly: AssemblyCompany("Nexity")]
[assembly: AssemblyProduct("Argus Attended")]
[assembly: AssemblyVersion("1.0.0.0")]

namespace Argus.Attended
{
    internal sealed class Window : Form
    {
        [StructLayout(LayoutKind.Sequential)]
        struct LastInput { public uint size, tick; }
        [DllImport("user32.dll")]
        static extern bool GetLastInputInfo(ref LastInput last);
        static int IdleSeconds()
        {
            var last = new LastInput { size = (uint)Marshal.SizeOf(typeof(LastInput)) };
            if (!GetLastInputInfo(ref last)) throw new InvalidOperationException();
            return (int)(unchecked((uint)Environment.TickCount - last.tick) / 1000u);
        }

        readonly Button connect = new Button(), tests = new Button();
        readonly Label identity, description;
        readonly UsbCheck usb = new UsbCheck();
        Profile profile;
        bool broken, scanning;
        double nextScan;
        string usbState = "USB waiting";
        readonly CheckBox agree = new CheckBox();
        readonly ComboBox duration = new ComboBox();
        int sessionMinutes = 30;
        readonly Button start = new Button(), stop = new Button();
        readonly Timer timer = new Timer { Interval = 500 };
        readonly Stopwatch elapsed = new Stopwatch();
        readonly Pending queue = new Pending();
        readonly Label status, summary, remaining;
        readonly Transport api = new Transport(new HttpClientHandler { AllowAutoRedirect = false, UseCookies = false });
        DateTime last;
        bool busy, running, stopping, enrolled, ending;
        int sent;
        double retryAt;
        string state = "Starting";
        static readonly Color Navy = Color.FromArgb(21, 43, 67), Teal = Color.FromArgb(0, 106, 94);

        Label Line(string text, int y, int height, float size, bool bold)
        {
            var label = new Label { Text = text, Left = 26, Top = y, Width = 490, Height = height,
                Font = new Font("Segoe UI", size, bold ? FontStyle.Bold : FontStyle.Regular) };
            Controls.Add(label);
            return label;
        }
        void ActionButton(Button button, string caption, int x, Color color)
        {
            button.SetBounds(x, 377, 232, 46);
            button.Text = caption;
            button.BackColor = color;
            button.ForeColor = Color.White;
            button.FlatStyle = FlatStyle.Flat;
            button.FlatAppearance.BorderSize = 0;
            Controls.Add(button);
        }
        public Window()
        {
            Text = "Argus Attended  |  Nexity  |  " + Assembly.GetExecutingAssembly().GetName().Version;
            Font = new Font("Segoe UI", 10);
            BackColor = Color.White;
            ForeColor = Navy;
            ClientSize = new Size(544, 542);
            AutoScaleDimensions = new SizeF(96, 96);
            AutoScaleMode = AutoScaleMode.Dpi;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            StartPosition = FormStartPosition.CenterScreen;
            MaximizeBox = MinimizeBox = false;
            Line("ARGUS    /    ATTENDED SESSION", 21, 24, 10, true).ForeColor = Teal;
            var folder = new LinkLabel { Text = "Sheets extension folder", Left = 343, Top = 19, Width = 180 };
            Controls.Add(folder);
            folder.BringToFront();
            folder.Click += delegate {
                try { Process.Start(ExtensionFolder()); }
                catch { MessageBox.Show("Cannot prepare extension files. Check folder access."); }
            };
            status = Line("Connect this PC", 48, 43, 17, true);
            identity = Line("Approve once in the dashboard. This app remembers your Windows account.", 95, 55, 10, true);
            description = Line("Your administrator chooses the employee and protection settings. Check the matching value before approving.", 153, 95, 10, false);
            ActionButton(connect, "Connect to Argus", 27, Teal);
            ActionButton(tests, "Run all checks", 283, Navy);
            connect.Top = tests.Top = 255;
            duration.SetBounds(365, 319, 150, 28);
            duration.DropDownStyle = ComboBoxStyle.DropDownList;
            duration.AccessibleName = "Session duration";
            duration.Items.AddRange(new object[] { "30 minutes", "2 hours", "4 hours", "8 hours" });
            duration.SelectedIndex = 0;
            duration.SelectedIndexChanged += delegate { agree.Checked = false; };
            Controls.Add(duration);
            agree.SetBounds(27, 315, 330, 42);
            agree.Text = "I agree to these checks for this session.";
            Controls.Add(agree);
            summary = Line("Reporting starts only when you select Start.", 365, 46, 10, false);
            remaining = Line("Stop at any time. Unsent data is cleared on exit.", 414, 45, 10, false);
            ActionButton(start, "Start session", 27, Teal);
            ActionButton(stop, "Stop", 283, Navy);
            start.Top = stop.Top = 470;
            agree.Enabled = start.Enabled = stop.Enabled = false;
            agree.CheckedChanged += delegate { start.Enabled = profile != null && !running && agree.Checked; };
            connect.Click += async delegate {
                if (running) { await ConnectBrowser(); return; }
                if (profile != null || broken)
                {
                    if (MessageBox.Show("Remove the saved pairing here? Revoke this PC in the dashboard to free its seat.",
                        "Forget this PC", MessageBoxButtons.YesNo) != DialogResult.Yes) return;
                    try { api.Forget(); Close(); } catch { status.Text = "Could not remove pairing"; }
                    return;
                }
                await Connect();
            };
            tests.Click += async delegate { await Check(); };
            start.Click += async delegate { await Begin(); };
            stop.Click += delegate { if (ending) Close(); else RequestStop(); };
            timer.Tick += async delegate { await Tick(); };
            Shown += async delegate {
                try { api.Restore(); }
                catch { broken = true; connect.Text = "Forget damaged pairing"; status.Text = "Cannot read saved pairing"; return; }
                if (api.Paired) await Connect();
            };
            FormClosing += delegate(object sender, FormClosingEventArgs args) {
                if (running && args.CloseReason == CloseReason.UserClosing) {
                    args.Cancel = true;
                    RequestStop();
                }
            };
            FormClosed += delegate { timer.Dispose(); api.Dispose(); };
        }

        static string ExtensionFolder()
        {
            string path = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "Nexity", "Argus", "Sheets");
            Directory.CreateDirectory(path);
            foreach (string name in new[] { "manifest.json", "check.html", "check.js", "worker.js", "bridge.js", "local.mjs", "guard.mjs" })
            {
                using (var resource = Assembly.GetExecutingAssembly().GetManifestResourceStream(name))
                using (var file = File.Create(Path.Combine(path, name))) resource.CopyTo(file);
            }
            return path;
        }

        async Task Connect()
        {
            connect.Enabled = tests.Enabled = false;
            try
            {
                if (!api.Paired)
                {
                    string proof = Transport.Proof();
                    string challenge = Transport.Challenge(proof);
                    status.Text = "Match   " + challenge.Substring(0, 12);
                    identity.Text = "Choose the employee and approve this PC in the browser. Only approve if the values match.";
                    Process.Start("https://argus.nexityservices.com/app/pair/" + challenge);
                    var wait = Stopwatch.StartNew();
                    while (!IsDisposed && wait.Elapsed.TotalMinutes < 5)
                    {
                        await Task.Delay(3000);
                        if (IsDisposed) return;
                        if (await api.Claim(proof)) break;
                    }
                    if (!api.Paired) { status.Text = "Approval timed out"; return; }
                }
                profile = await api.ProfileInfo();
                status.Text = "Ready to start";
                identity.Text = profile.company + "   /   " + profile.employee + Environment.NewLine + profile.label;
                description.Text = "Reports active and idle intervals" + (profile.usb ? " and USB device categories and changes." : ".") +
                    (profile.sheets > 0 ? " Optional extension for " + profile.sheets +
                    " Sheets reports sharing, visible recipient emails and copy attempts. Copy " +
                    (profile.block ? "blocking" : "warnings") + " enabled." : " No Sheets configured.") +
                    " No typed text or clipboard contents.";
                connect.Text = "Forget this PC";
                agree.Enabled = true;
            }
            catch (Rejected) { broken = api.Paired; status.Text = "Approval unavailable"; if (broken) connect.Text = "Forget this PC"; }
            catch { status.Text = "Connection failed"; connect.Text = "Retry connection"; }
            finally { connect.Enabled = tests.Enabled = true; }
        }

        async Task Check()
        {
            tests.Enabled = false;
            try
            {
                IdleSeconds();
                if (profile != null) await api.ProfileInfo();
                if (Assembly.GetExecutingAssembly().GetManifestResourceInfo("bridge.js") == null)
                    throw new InvalidDataException();
                if (profile == null || profile.usb) await Task.Run(() => UsbCheck.Read());
                summary.Text = "Idle timer OK" + (profile == null || profile.usb ? "   /   USB scan OK" : "   /   USB off") +
                    (profile != null ? "   /   Server OK" : "   /   Connect to test server") +
                    (profile != null && profile.sheets > 0 ? (api.SheetsOnline ? "   /   Sheets online" : "   /   Sheets waiting") : "");
            }
            catch { summary.Text = "Check failed. Verify PC permissions and server access."; }
            finally { tests.Enabled = !ending; }
        }

        async Task ConnectBrowser()
        {
            connect.Enabled = false;
            try
            {
                string url = await api.Browser();
                if (!stopping && !ending) Process.Start(url);
            }
            catch { summary.Text = "Sheets connection failed. Try again."; }
            finally { connect.Enabled = !ending && !stopping; }
        }

        async Task Begin()
        {
            if (running || ending || !start.Enabled || profile == null) return;
            running = busy = true;
            sessionMinutes = new int[] { 30, 120, 240, 480 }[duration.SelectedIndex];
            duration.Enabled = start.Enabled = agree.Enabled = connect.Enabled = false;
            stop.Enabled = true;
            status.Text = "Connecting...";
            try
            {
                IdleSeconds();
                await api.Start(profile, sessionMinutes);
                enrolled = true;
                last = DateTime.UtcNow;
                elapsed.Start();
                if (!stopping)
                {
                    timer.Start();
                    await api.Send(null, false);
                    status.Text = "Reporting";
                    connect.Text = profile.sheets > 0 ? "Connect Sheets" : "Sheets off";
                    connect.Enabled = profile.sheets > 0;
                }
            }
            catch (Rejected) { Finish("Session unavailable", "Check active sessions and settings with your admin, then reopen."); }
            catch (Exception)
            {
                if (!enrolled) Finish("Could not start", "Check the connection before retrying.");
                else Offline();
            }
            finally { busy = false; }
            if (stopping && running) await End();
        }

        async Task Scan()
        {
            scanning = true;
            try
            {
                await usb.Scan(api, () => running && !stopping);
                usbState = "USB connected";
            }
            catch { usbState = "USB unavailable"; }
            finally { scanning = false; }
        }

        void Offline()
        {
            status.Text = "Offline - retrying";
            retryAt = elapsed.Elapsed.TotalSeconds + 5;
        }

        async Task Tick()
        {
            if (stopping || !running || !enrolled) return;
            if (elapsed.Elapsed.TotalMinutes >= sessionMinutes) { RequestStop(); return; }
            var now = DateTime.UtcNow;
            if (now < last) { RequestStop(); return; }
            if ((now - last).TotalSeconds >= 10)
            {
                int idle;
                try { idle = IdleSeconds(); }
                catch { RequestStop(); return; }
                queue.Add(last, now, idle);
                state = idle > 60 ? "Idle" : "Active";
                last = now;
            }
            if (profile.usb && !scanning && elapsed.Elapsed.TotalSeconds >= nextScan)
            {
                nextScan = elapsed.Elapsed.TotalSeconds + 4;
                await Scan();
                if (stopping || !running) return;
            }
            if (tests.Enabled) summary.Text = (profile.usb ? usbState : "USB off") + "   /   " +
                (profile.sheets == 0 ? "Sheets off" : api.SheetsOnline ? "Sheets connected" : "Sheets waiting");
            var batch = queue.Next(now);
            remaining.Text = String.Format("{0:hh\\:mm\\:ss} left   |   Sent {1}   |   Pending {2}   |   Skipped {3}",
                TimeSpan.FromMinutes(sessionMinutes) - elapsed.Elapsed, sent, queue.Count, queue.Skipped);
            if (busy || batch == null || elapsed.Elapsed.TotalSeconds < retryAt) return;
            busy = true;
            try
            {
                await api.Send(batch, false);
                queue.Accept(batch);
                sent++;
                status.Text = state + "   /   Reporting";
            }
            catch (Rejected e) { Finish(e.Message, "Reporting stopped. Contact the administrator."); }
            catch (Exception) { Offline(); }
            finally { busy = false; }
            if (stopping && running) await End();
        }

        async void RequestStop()
        {
            if (stopping || !running) return;
            stopping = true;
            timer.Stop();
            stop.Enabled = false;
            status.Text = "Stopping...";
            remaining.Text = "Sampling has stopped. Closing the session.";
            if (!busy) await End();
        }

        async Task End()
        {
            bool closed = false;
            try { if (enrolled) { await api.Send(null, true); closed = true; } }
            catch (Exception) { closed = false; }
            Finish("Session stopped", (closed ? "Closure confirmed." : "Closure unconfirmed.") +
                "   Unsent: " + queue.Count + "   Skipped: " + queue.Skipped);
        }

        void Finish(string title, string message)
        {
            timer.Stop();
            running = false;
            ending = true;
            connect.Enabled = tests.Enabled = false;
            api.Dispose();
            status.Text = title;
            remaining.Text = message;
            stop.Text = "Close";
            stop.Enabled = true;
        }

        [STAThread]
        static int Main(string[] args)
        {
            // Standalone downloads have no .exe.config. Use Windows TLS defaults.
            System.Net.ServicePointManager.SecurityProtocol = System.Net.SecurityProtocolType.SystemDefault;
            if (args.Length == 1 && args[0] == "--self-test")
            {
                try
                {
                    Checks.Run().GetAwaiter().GetResult();
                    using (var window = new Window())
                    {
                        if (window.running || window.start.Enabled || window.timer.Enabled) return 2;
                        window.agree.Checked = true;
                        if (window.start.Enabled) return 7;
                        window.agree.Checked = false;
                        window.profile = new Profile();
                        if (Transport.Challenge(Transport.Proof()).Length != 64) return 8;
                        if (UsbCheck.Category("USBSTOR", "") != "storage") return 9;
                        if (window.start.Enabled) return 3;
                        window.agree.Checked = true;
                        if (!window.start.Enabled) return 4;
                        window.agree.Checked = false;
                        if (window.start.Enabled) return 5;
                        if (Assembly.GetExecutingAssembly().GetManifestResourceInfo("bridge.js") == null) return 10;
                        if (IdleSeconds() < 0) return 6;
                    }
                    return 0;
                }
                catch { return 1; }
            }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new Window());
            return 0;
        }
    }
}
