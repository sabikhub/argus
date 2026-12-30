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
    internal sealed partial class Window : Form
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

        readonly UsbCheck usb = new UsbCheck();
        readonly Transport api = new Transport(new HttpClientHandler { AllowAutoRedirect = false, UseCookies = false });
        readonly Pending queue = new Pending();
        readonly Timer timer = new Timer { Interval = 500 };
        readonly Stopwatch elapsed = new Stopwatch();
        Profile profile;
        DateTime last;
        bool busy, connecting, repairing, testing, linking, confirming, disconnected;
        bool running, stopping, enrolled, ending, scanning, restart;
        int sent;
        double retryAt, nextScan;
        string state = "Starting", usbState = "Waiting for first scan";

        Window(bool interactive)
        {
            LayoutWindow();
            title.Text = "Connect this PC";
            Status("Set up", false);
            person.Text = "One approval from your administrator";
            device.Text = "This Windows user will remember the connection.";
            hint.Text = "Select Connect to Argus. An administrator signs in through the browser, compares the matching value and approves the assignment.";
            info.Text = "Reporting only starts after you agree and select Start session.";
            agree.CheckedChanged += delegate { RefreshControls(); };
            primary.Click += async delegate {
                if (ending) Close();
                else if (running && profile.sheets > 0) await ConnectBrowser();
                else if (running) MoveToTray();
                else if (profile != null) await Begin();
                else await Connect();
            };
            secondary.Click += delegate {
                if (running) ConfirmStop();
                else { restart = ending; Close(); }
            };
            tests.Click += async delegate { await Check(); };
            setup.Click += delegate {
                try { Process.Start(ExtensionFolder()); }
                catch { MessageBox.Show(this, "Cannot prepare the Sheets extension folder. Check folder access."); }
            };
            trayLink.Click += delegate { MoveToTray(); };
            timer.Tick += async delegate { await Tick(); };
            if (interactive) Shown += async delegate {
                try { api.Restore(); }
                catch {
                    repairing = true;
                    title.Text = "Pairing unavailable";
                    Status("Needs review", true);
                    hint.Text = "Ask the administrator to review this PC in Settings before approving a replacement. The existing pairing has been kept.";
                    RefreshControls();
                    return;
                }
                if (api.Paired) await Connect();
            };
            FormClosing += delegate(object sender, FormClosingEventArgs args) {
                if (running && args.CloseReason == CloseReason.UserClosing)
                {
                    args.Cancel = true;
                    ConfirmStop();
                }
            };
            RefreshControls();
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                timer.Dispose();
                api.Dispose();
                tray.Dispose();
                menu.Dispose();
                tips.Dispose();
            }
            base.Dispose(disposing);
        }

        async Task Connect()
        {
            connecting = true;
            title.Text = "Connecting...";
            Status("Connecting", false);
            RefreshControls();
            try
            {
                if (!api.Paired || repairing)
                {
                    string proof = Transport.Proof();
                    string challenge = Transport.Challenge(proof);
                    title.Text = "Waiting for approval";
                    person.Text = "Match    " + challenge.Substring(0, 12);
                    device.Text = "Approve only if this value matches the browser.";
                    hint.Text = "In the browser, choose the employee, session duration and protection settings. Approve this PC, then sign out of the dashboard on shared computers.";
                    Process.Start("https://argus.nexityservices.com/app/pair/" + challenge);
                    var wait = Stopwatch.StartNew();
                    bool approved = false;
                    while (!IsDisposed && wait.Elapsed.TotalMinutes < 5)
                    {
                        clock.Text = (TimeSpan.FromMinutes(5) - wait.Elapsed).ToString(@"mm\:ss");
                        await Task.Delay(3000);
                        if (IsDisposed) return;
                        try
                        {
                            if (await api.Claim(proof)) { approved = true; break; }
                            Status("Waiting", false);
                        }
                        catch (HttpRequestException) { Status("Retrying", true); }
                        catch (TaskCanceledException) { Status("Retrying", true); }
                    }
                    if (!approved) throw new Rejected("Approval timed out. Check the connection and request a fresh approval.");
                    repairing = false;
                }
                else
                {
                    person.Text = "Checking saved pairing";
                    device.Text = "Retrieving the assignment and session settings...";
                }
                for (int attempt = 0; ; attempt++)
                {
                    try { ShowProfile(await api.ProfileInfo()); break; }
                    catch (Exception e)
                    {
                        if (attempt >= 2 || (!(e is HttpRequestException) && !(e is TaskCanceledException))) throw;
                        Status("Retrying", true);
                    }
                    await Task.Delay(2000);
                    if (IsDisposed) return;
                }
            }
            catch (Exception e)
            {
                if (IsDisposed) return;
                bool rejected = e is Rejected;
                if (rejected && api.Paired) repairing = true;
                title.Text = "Connection unavailable";
                clock.Text = "";
                person.Text = rejected ? "Check approval and PC settings" : "Check the network and try again";
                device.Text = "No session is running.";
                Status(rejected ? "Needs review" : "Disconnected", true);
                hint.Text = rejected ? e.Message + " Ask your administrator to check the device in Settings." :
                    "Could not complete the connection. Check internet access, the default browser and Windows folder permissions.";
            }
            finally { connecting = false; if (!IsDisposed) RefreshControls(); }
        }

        async Task Check()
        {
            testing = true;
            RefreshControls();
            string step = "Activity timer";
            try
            {
                IdleSeconds();
                step = "Sheets extension files";
                if (Assembly.GetExecutingAssembly().GetManifestResourceInfo("bridge.js") == null)
                    throw new InvalidDataException();
                if (profile != null)
                {
                    step = "Server and pairing";
                    await api.ProfileInfo();
                    if (profile.usb) { step = "USB scan"; await Task.Run(() => UsbCheck.Read()); }
                }
                if (!IsDisposed && !ending)
                    MessageBox.Show(this, "Activity timer and extension files passed." + Environment.NewLine +
                        (profile == null ? "Connect to test server access and assigned checks." :
                            "Server connected. " + (profile.usb ? "USB scan passed." : "USB off.") +
                            (profile.sheets > 0 ? (api.SheetsOnline ? " Sheets contact received." : " No recent Sheets contact.") : "")),
                        "Argus checks");
            }
            catch
            {
                if (!IsDisposed && !ending) MessageBox.Show(this, step + " check failed. Check access and try again.", "Argus checks");
            }
            finally { testing = false; if (!IsDisposed) RefreshControls(); }
        }

        async Task ConnectBrowser()
        {
            if (linking || stopping || !running) return;
            linking = true;
            RefreshControls();
            try
            {
                string url = await api.Browser();
                if (running && !stopping)
                {
                    Process.Start(url);
                    hint.Text = "Open your approved Sheet in the same browser. Select the Argus extension and agree to protect that tab. The status updates after the extension reports.";
                }
            }
            catch { if (running && !stopping) hint.Text = "Browser connection failed. Check the network and choose Connect Sheets to retry."; }
            finally { linking = false; if (!IsDisposed) RefreshControls(); }
        }

        async Task Begin()
        {
            if (running || ending || !agree.Checked || profile == null) return;
            running = busy = true;
            title.Text = "Starting session";
            Status("Connecting", false);
            info.Text = "Confirming your saved pairing and session settings...";
            RefreshControls();
            try
            {
                IdleSeconds();
                await api.Start(profile);
                enrolled = true;
                last = DateTime.UtcNow;
                elapsed.Start();
                if (!stopping)
                {
                    timer.Start();
                    tray.Visible = true;
                    await api.Send(null, false);
                    if (!stopping)
                    {
                        title.Text = "Session in progress";
                        Status("Reporting", false);
                        hint.Text = "Minimize to the taskbar or move Argus to the tray. Double-click its icon to reopen. You can stop the session at any time.";
                    }
                }
            }
            catch (Rejected e) { Finish("Could not start", e.Message); }
            catch (Exception)
            {
                if (!enrolled) Finish("Connection failed", "Check the connection before retrying. If a session stayed open, your administrator can end it in Protection.");
                else Offline();
            }
            finally { busy = false; }
            if (stopping && running) { await End(); return; }
            if (!running) return;
            UpdateLive();
            RefreshControls();
            if (!disconnected && linkOnStart.Checked) await ConnectBrowser();
        }

        async Task Scan()
        {
            scanning = true;
            try
            {
                await usb.Scan(api, () => running && !stopping);
                usbState = "Reporting";
            }
            catch { usbState = "Unavailable · retrying"; }
            finally { scanning = false; }
        }

        void Offline()
        {
            disconnected = true;
            title.Text = "Reconnecting";
            Status("Offline", true);
            hint.Text = "The app is retrying. Activity waits in memory for up to one hour. Unsent data is discarded when you stop.";
            retryAt = elapsed.Elapsed.TotalSeconds + 5;
        }

        async Task Tick()
        {
            if (stopping || !running || !enrolled) return;
            if (elapsed.Elapsed.TotalMinutes >= profile.minutes) { RequestStop(); return; }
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
            UpdateLive();
            if (profile.usb && !scanning && elapsed.Elapsed.TotalSeconds >= nextScan)
            {
                nextScan = elapsed.Elapsed.TotalSeconds + 4;
                await Scan();
                if (stopping || !running) return;
            }
            if (busy || elapsed.Elapsed.TotalSeconds < retryAt) return;
            var batch = queue.Next(DateTime.UtcNow);
            if (batch == null) return;
            busy = true;
            try
            {
                await api.Send(batch, false);
                queue.Accept(batch);
                sent++;
                if (!stopping)
                {
                    if (disconnected) hint.Text = "Connection restored. Pending activity will be sent automatically.";
                    disconnected = false;
                    title.Text = "Session in progress";
                    Status("Reporting", false);
                }
            }
            catch (Rejected e) { Finish("Reporting stopped", e.Message + " Check the session in the dashboard."); }
            catch (Exception) { if (!stopping) Offline(); }
            finally { busy = false; }
            if (stopping && running) await End();
        }

        async void RequestStop()
        {
            if (stopping || !running) return;
            stopping = true;
            timer.Stop();
            title.Text = "Stopping...";
            Status("Stopping", false);
            info.Text = "Sampling has stopped. Closing the session.";
            RefreshControls();
            if (!busy) await End();
        }

        async Task End()
        {
            bool closed = false;
            try { if (enrolled) { await api.Send(null, true); closed = true; } }
            catch (Exception) { closed = false; }
            Finish("Session stopped", closed ? "The server confirmed the end of this session." :
                "Closure unconfirmed. Check Protection in the dashboard before starting another session.");
        }

        void Finish(string message, string detail)
        {
            timer.Stop();
            elapsed.Stop();
            running = stopping = false;
            ending = true;
            api.Dispose();
            title.Text = message;
            Status("Stopped", true);
            clock.Text = "";
            activity.Text = usbStatus.Text = sheets.Text = "Stopped";
            hint.Text = detail;
            info.Text = "Sent " + sent + "     /     Unsent " + queue.Count + "     /     Skipped " + queue.Skipped +
                Environment.NewLine + "Unsent data is discarded when you leave this screen.";
            RefreshControls();
            if (!Visible) RestoreWindow();
            tray.Visible = false;
        }

        [STAThread]
        static int Main(string[] args)
        {
            System.Net.ServicePointManager.SecurityProtocol = System.Net.SecurityProtocolType.SystemDefault;
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            if (args.Length == 1 && args[0] == "--self-test") return SelfTest();
            // Reopening the EXE should bring the paired window back from the tray.
            bool first;
            using (var show = new System.Threading.EventWaitHandle(false, System.Threading.EventResetMode.AutoReset,
                @"Local\Nexity.Argus.Attended.Show", out first))
            {
                if (!first) { show.Set(); return 0; }
                bool again;
                do
                {
                    using (var window = new Window(true))
                    using (var wake = new Timer { Interval = 500 })
                    {
                        wake.Tick += delegate { if (show.WaitOne(0)) window.RestoreWindow(); };
                        wake.Start();
                        Application.Run(window);
                        again = window.restart;
                    }
                } while (again);
            }
            return 0;
        }
    }
}
