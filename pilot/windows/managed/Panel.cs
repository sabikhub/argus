using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.ServiceProcess;
using System.Threading.Tasks;
using System.Windows.Forms;

[assembly: System.Runtime.Versioning.TargetFramework(".NETFramework,Version=v4.8")]
[assembly: AssemblyTitle("Argus Pilot")]
[assembly: AssemblyCompany("Nexity")]
[assembly: AssemblyProduct("Argus Pilot")]
[assembly: AssemblyVersion("1.3.1.0")]

namespace Argus.Attended
{
    internal sealed class PilotWindow : Form
    {
        [StructLayout(LayoutKind.Sequential)]
        struct LastInput { public uint size, tick; }
        [DllImport("user32.dll")]
        static extern bool GetLastInputInfo(ref LastInput input);

        readonly Color ink = Color.FromArgb(16,38,53), teal = Color.FromArgb(0,109,94);
        readonly Timer timer = new Timer { Interval = 4000 };
        readonly NotifyIcon tray = new NotifyIcon();
        readonly Label heading, detail, body, note, badge;
        readonly Button primary, folder, work;
        WorkWindow review;
        readonly Recorder recorder = new Recorder();
        readonly Timer watch = new Timer { Interval = 1000 };
        bool sampling, announced;
        readonly CheckBox agree;
        Status status = new Status("Opening");
        bool busy;
        DateTime sampleAt;

        Label Line(int y, int height, float points, bool bold)
        {
            var label = new Label { Left = 30, Top = y, Width = 484, Height = height,
                Font = new Font("Segoe UI", points, bold ? FontStyle.Bold : FontStyle.Regular),
                ForeColor = ink, AutoEllipsis = true, UseMnemonic = false };
            Controls.Add(label);
            return label;
        }
        Button ActionButton(string text, int x, bool main)
        {
            var button = new Button { Left = x, Top = 400, Width = 230, Height = 44,
                FlatStyle = FlatStyle.Flat, ForeColor = main ? Color.White : teal,
                BackColor = main ? teal : Color.FromArgb(224,244,240), Text = text, Cursor = Cursors.Hand,
                Font = new Font("Segoe UI", 10, FontStyle.Bold) };
            button.FlatAppearance.BorderSize = 0;
            Controls.Add(button);
            return button;
        }
        PilotWindow()
        {
            AutoScaleDimensions = new SizeF(96,96);
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(544,470);
            BackColor = Color.White;
            FormBorderStyle = FormBorderStyle.FixedSingle;
            StartPosition = FormStartPosition.CenterScreen;
            MaximizeBox = false;
            Text = "Argus Pilot";
            Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            var top = new Panel { Dock = DockStyle.Top, Height = 65, BackColor = ink };
            top.Controls.Add(new PictureBox { Image = Icon.ToBitmap(), Bounds = new Rectangle(28,16,33,33),
                SizeMode = PictureBoxSizeMode.Zoom });
            top.Controls.Add(new Label { Text = "Argus Pilot", Bounds = new Rectangle(70,16,214,40),
                ForeColor = Color.White, Font = new Font("Segoe UI",16, FontStyle.Bold) });
            badge = new Label { Bounds = new Rectangle(300,19,212,27), TextAlign = ContentAlignment.MiddleRight,
                ForeColor = Color.FromArgb(87,230,198), Font = new Font("Segoe UI",10, FontStyle.Bold) };
            top.Controls.Add(badge);
            Controls.Add(top);
            heading = Line(87,43,20,true);
            detail = Line(137,48,11,true);
            detail.ForeColor = teal;
            body = Line(193,103,10.5f,false);
            note = Line(304,80,10,false);
            note.ForeColor = Color.FromArgb(66,86,98);
            agree = new CheckBox { Bounds = new Rectangle(30,342,483,46),
                Font = new Font("Segoe UI",10,FontStyle.Bold), ForeColor = ink, BackColor = Color.White,
                Text = "I agree to seven days of checks, resuming at sign-in." };
            Controls.Add(agree);
            agree.BringToFront();
            agree.CheckedChanged += delegate { primary.Enabled = agree.Checked && !busy; };
            primary = ActionButton("Connect",30,true);
            folder = ActionButton("Open Sheets folder",284,false);
            work = ActionButton("Optional work summary",30,false);
            work.Top = 456;
            work.Width = 484;
            work.Click += async delegate {
                work.Enabled = false;
                try {
                    var reply = await Channel.Ask("work_options");
                    if (IsDisposed || status.phase != "Active") return;
                    var options = reply.work;
                    if (options == null || options.domains == null ||
                        (!options.counts && options.domains.Length == 0)) {
                        MessageBox.Show(this, "Work summaries are not available for this assignment.");
                        return;
                    }
                    using (review = new WorkWindow(options, Pilot.Time(status.until))) review.ShowDialog(this);
                } catch (Exception) {
                    if (!IsDisposed) MessageBox.Show(this, "Could not open a work summary. Check your connection.");
                } finally {
                    review = null;
                    if (!IsDisposed) work.Enabled = true;
                }
            };
            folder.Click += delegate {
                try { Process.Start(Path.Combine(Application.StartupPath, "Sheets")); }
                catch { MessageBox.Show(this,"Ask IT to repair the installed Sheets folder."); }
            };
            primary.Click += async delegate {
                switch (status.phase) {
                    case "Ready": case "Pair": case "Declined": await UpdateStatus("connect"); break;
                    case "Consent": if (agree.Checked) await UpdateStatus("agree"); break;
                    case "Active":
                        if (status.policy.sheets > 0) await UpdateStatus("sheets");
                        else ToTray();
                        break;
                    case "Ended": case "Other": Close(); break;
                    default: await UpdateStatus("poll"); break;
                }
            };
            tray.Icon = Icon;
            tray.DoubleClick += delegate { RestoreWindow(); };
            tray.ContextMenuStrip = new ContextMenuStrip();
            tray.ContextMenuStrip.Items.Add("Open Argus Pilot", null, delegate { RestoreWindow(); });
            tray.ContextMenuStrip.Items.Add("How to end checks", null, delegate {
                RestoreWindow();
                MessageBox.Show(this, "Ask your administrator to end this PC in Argus > Protection. " +
                    "Windows administrators can also stop the Argus Pilot service or uninstall the app. " +
                    "Use Stop in the Sheets banner to finish a tab check.");
            });
            tray.Visible = true;
            FormClosing += delegate(object sender, FormClosingEventArgs e) {
                if (e.CloseReason == CloseReason.UserClosing && (status.phase == "Active" || status.phase == "Retry")) {
                    e.Cancel = true;
                    ToTray();
                }
            };
            watch.Tick += async delegate {
                if (sampling || status.phase != "Active" || status.policy == null || !status.policy.auto) return;
                sampling = true;
                var input = new LastInput { size = (uint)Marshal.SizeOf(typeof(LastInput)) };
                bool idle = GetLastInputInfo(ref input) &&
                    unchecked((uint)Environment.TickCount - input.tick) >= 60000u;
                // Reading the address bar can be slow, so it runs off the window's thread.
                try { await Task.Run(() => recorder.Sample(idle)); }
                finally { sampling = false; }
            };
            watch.Start();
            FormClosed += delegate { watch.Dispose(); timer.Dispose(); tray.Visible = false; tray.Dispose(); };
            timer.Tick += async delegate {
                string request = "poll";
                if (status.phase == "Active") {
                    if (DateTime.UtcNow < sampleAt) return;
                    var input = new LastInput { size = (uint)Marshal.SizeOf(typeof(LastInput)) };
                    if (!GetLastInputInfo(ref input)) { Display(new Status("Unavailable")); return; }
                    request = "sample " + (unchecked((uint)Environment.TickCount - input.tick) / 1000u).ToString();
                    sampleAt = DateTime.UtcNow.AddSeconds(10);
                }
                await UpdateStatus(request);
                if (status.phase == "Active" && status.policy != null && status.policy.auto && !busy) {
                    var uses = recorder.Take();
                    if (uses.Length > 0)
                        await UpdateStatus("track " + new System.Web.Script.Serialization.JavaScriptSerializer().Serialize(uses));
                }
            };
            Shown += async delegate { await UpdateStatus("status"); if (!IsDisposed) timer.Start(); };
            Display(status);
        }
        void RestoreWindow()
        {
            Show();
            WindowState = FormWindowState.Normal;
            Activate();
        }
        void ToTray()
        {
            Hide();
            tray.ShowBalloonTip(5000,"Argus Pilot",tray.Text + ". Double-click to open.", ToolTipIcon.Info);
        }
        void Display(Status next)
        {
            bool changed = status.phase != next.phase;
            status = next;
            bool active = next.phase == "Active", consent = next.phase == "Consent";
            var p = next.policy;
            if (changed) agree.Checked = false;
            agree.Visible = consent;
            if (!active && review != null && !review.IsDisposed) review.Close();
            work.Visible = active && (p == null || !p.auto);
            if (next.phase == "Ended" || next.phase == "Ready" || next.phase == "Other") recorder.Clear();
            if (active && p.auto && !announced) {
                announced = true;
                tray.ShowBalloonTip(10000, "Argus is running",
                    "This company PC is monitored. Apps, websites and copy activity are recorded.", ToolTipIcon.Info);
                if (IsHandleCreated) BeginInvoke(new Action(Hide));
            }
            if (changed) ClientSize = new Size(ClientSize.Width, work.Bottom + 14 - (active && (p == null || !p.auto) ? 0 : 44));
            folder.Visible = active && p.sheets > 0;
            primary.Enabled = !consent || agree.Checked;
            badge.Text = "NOT REPORTING";
            heading.Text = "Connect this PC";
            detail.Text = "Seven-day pilot   /   Step 1 of 2";
            body.Text = "Sign in to Windows as the assigned employee. Select Connect and ask your administrator to approve this PC in the browser. Compare the matching values in both windows.";
            note.Text = "Argus starts only after you confirm the assignment. No password or enrollment code is needed in this app.";
            primary.Text = "Connect";
            switch (next.phase) {
                case "Opening": heading.Text = "Checking this PC"; primary.Enabled = false; break;
                case "Ready": break;
                case "Declined": heading.Text = "Approval declined"; note.Text = "Ask an administrator to check available seats and approve this PC again."; break;
                case "Pair":
                    heading.Text = "Compare the two values";
                    detail.Text = "Match     " + next.challenge.Substring(0,12);
                    body.Text = "Your administrator should see this same value on argus.nexityservices.com. Approve only if it matches, then sign out of the dashboard. This window updates automatically.";
                    primary.Text = "Open approval again";
                    break;
                case "Consent": case "Active":
                    heading.Text = active ? "Pilot is running" : "Review your assignment";
                    detail.Text = p.company + "   /   " + p.employee + Environment.NewLine + p.label;
                    body.Text = "Argus reports estimated active and idle time" + (p.usb ? " and USB device categories" : "") +
                        " to your administrator. " + (p.sheets > 0 ? p.sheets + " approved Sheet(s) can report sharing actions, recipient addresses and copy attempts" +
                        (p.block ? " with copy blocking." : ".") : "Sheets checks are off.") +
                        " No keystrokes, screen images or clipboard contents.";
                    if (p.auto)
                        body.Text = "This company PC is monitored. Your company sees the apps and websites you use, time spent, " +
                            "idle time, when you copy (not what you copy)" + (p.usb ? ", USB devices" : "") +
                            (p.sheets > 0 ? " and Google Sheets sharing" : "") + ". No keystrokes or screen images.";
                    if (active) {
                        badge.Text = "REPORTING";
                        note.Text = "Ends " + Pilot.Time(next.until).ToLocalTime().ToString("g") + "   /   USB " + (p.usb ? next.usb : "off") +
                            (p.sheets > 0 ? "   /   Sheets " + (next.sheets ? "connected" : "waiting") : "") +
                            Environment.NewLine + "Closing moves Argus to the tray. Ask your administrator to end checks in Protection.";
                        primary.Text = p.sheets > 0 ? "Connect Sheets" : "Move to tray";
                    } else {
                        note.Text = "Your administrator can end this pilot early in Protection.";
                        primary.Text = "Start seven days";
                    }
                    break;
                case "Ended": case "Other":
                    heading.Text = next.phase == "Other" ? "Another Windows account" : "Pilot closed";
                    detail.Text = "Reporting is off for this Windows user.";
                    body.Text = "Contact your administrator to check the assignment, deadline or access. A new pilot requires approval.";
                    note.Text = "";
                    primary.Text = "Close";
                    break;
                default:
                    heading.Text = "Waiting to reconnect";
                    detail.Text = next.phase == "Retry" ? "Check the internet connection." : "Check the Argus Pilot service.";
                    body.Text = "Activity sampling is paused. Argus will retry automatically. Ask IT to check the connection if this continues.";
                    note.Text = "An interruption does not extend the seven-day deadline.";
                    primary.Text = "Retry now";
                    break;
            }
            tray.Text = active && p.auto ? "Argus is monitoring this PC" : "Argus Pilot | " + badge.Text;
            if (changed && !Visible && (next.phase == "Ended" || next.phase == "Unavailable" || next.phase == "Retry"))
                tray.ShowBalloonTip(5000,"Argus Pilot",heading.Text,ToolTipIcon.Info);
        }
        async Task UpdateStatus(string request)
        {
            if (busy) return;
            busy = true;
            try {
                var result = await Channel.Ask(request);
                if (IsDisposed) return;
                Display(result);
                if (request == "connect" && result.phase == "Pair" &&
                    System.Text.RegularExpressions.Regex.IsMatch(result.challenge, @"\A[0-9a-f]{64}\z"))
                    Process.Start("https://argus.nexityservices.com/app/managed/approve/" + result.challenge);
                if (request == "sheets" && result.link != null &&
                    System.Text.RegularExpressions.Regex.IsMatch(result.link, @"\Ahttps://argus\.nexityservices\.com/connect-sheets#[a-zA-Z0-9_-]{43}\z"))
                    Process.Start(result.link);
            } catch (Exception) {
                if (!IsDisposed) Display(new Status("Unavailable"));
            } finally { busy = false; }
        }
        [STAThread]
        static int Main(string[] args)
        {
            System.Net.ServicePointManager.SecurityProtocol = System.Net.SecurityProtocolType.Tls12;
            if (args.Length == 1 && args[0] == "--service") {
                ServiceBase.Run(new PilotService());
                return 0;
            }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            if (args.Length == 1 && args[0] == "--probe") {
                try { return Channel.Ask("status").GetAwaiter().GetResult().phase == "Ready" ? 0 : 1; }
                catch (Exception e) { return e.HResult; }
            }
            if (args.Length == 1 && args[0] == "--self-test") {
                try { PilotChecks.Run().GetAwaiter().GetResult(); return 0; }
                catch (Exception e) { return e.HResult; }
            }
            bool first;
            using (var mutex = new System.Threading.Mutex(true, @"Local\Nexity.Argus.Pilot", out first)) {
                if (first) Application.Run(new PilotWindow());
                else MessageBox.Show("Open the Argus Pilot icon in your Windows notification area.");
            }
            return 0;
        }
    }
}
