using System;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace Argus.Attended
{
    public sealed class WorkOptions
    {
        public string[] domains;
        public bool counts;

        public static bool ValidSite(string site)
        {
            return site != null && site.Length <= 128 &&
                Regex.IsMatch(site, @"\A(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}\z");
        }
    }

    internal sealed partial class Transport
    {
        // A refused optional report must never terminate the Windows assignment.
        public async Task<Status> WorkRequest(string request)
        {
            try {
                if (request == "work_options") {
                    string reply = await Post(Route, new {action="work_options", session=session}, true);
                    return new Status("Options") { work = json.Deserialize<WorkOptions>(reply) };
                }
                string[] parts = request.Split(' ');
                Guid id;
                long start;
                int seconds, changes;
                if (parts.Length != 6 || parts[0] != "work_share" || !Guid.TryParseExact(parts[1], "N", out id) ||
                    !Int64.TryParse(parts[2], out start) || !Int32.TryParse(parts[3], out seconds) ||
                    seconds < 1 || seconds > 28800 || !Int32.TryParse(parts[4], out changes) ||
                    changes < -1 || changes > seconds + 1 ||
                    (parts[5] == "-" ? changes < 0 : !WorkOptions.ValidSite(parts[5])))
                    return new Status("Invalid");
                await Post(Route, new {action="work_share", session=session, confirmed=true,
                    started=start, seconds=seconds, @event=id.ToString(),
                    changes=changes < 0 ? (int?)null : changes, domain=parts[5] == "-" ? "" : parts[5]}, true);
                return new Status("Shared");
            } catch (Rejected) { return new Status("Refused"); }
        }
    }

    // No clipboard data, application inventory or browser history is requested.
    // The count exists only in this visible dialog until the participant sends it.
    internal sealed class WorkWindow : Form
    {
        [DllImport("user32.dll")]
        static extern uint GetClipboardSequenceNumber();

        readonly Timer timer = new Timer { Interval = 1000 };
        readonly ComboBox sites = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList };
        readonly CheckBox include = new CheckBox { Text = "Count clipboard changes during this session" };
        readonly Label summary = new Label();
        readonly Button action = new Button();
        readonly Button cancel = new Button { Text = "Discard" };
        readonly Stopwatch elapsed = new Stopwatch();
        readonly DateTime deadline;
        DateTimeOffset started;
        uint sequence;
        int count;
        string pending;
        bool sending;

        void Place(Control control, int y, int height)
        {
            control.SetBounds(24, y, 432, height);
            Controls.Add(control);
        }

        public WorkWindow(WorkOptions options, DateTime deadline)
        {
            this.deadline = deadline;
            Text = "Argus Pilot · Optional work summary";
            AutoScaleDimensions = new SizeF(96,96);
            AutoScaleMode = AutoScaleMode.Dpi;
            Font = new Font("Segoe UI", 10);
            ClientSize = new Size(480, 410);
            BackColor = Color.White;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            StartPosition = FormStartPosition.CenterParent;
            MaximizeBox = MinimizeBox = false;
            Place(new Label { Text = "Choose a work site to open or count changes only." }, 20, 30);
            Place(sites, 53, 32);
            if (options.counts) sites.Items.Add("No site");
            foreach (string domain in options.domains)
                if (WorkOptions.ValidSite(domain)) sites.Items.Add(domain);
            if (sites.Items.Count > 0) sites.SelectedIndex = 0;
            Place(include, 92, 32);
            include.Visible = options.counts;
            Place(new Label { Text = "The timer includes time away from the site. The optional counter " +
                "samples changes from any app once a second. No copied text or browsing history is read. " +
                "Only a summary you choose to share goes to your administrator." }, 132, 100);
            Place(summary, 236, 88);
            Place(action, 338, 44);
            action.Width = 265;
            sites.SelectedIndexChanged += delegate { SetStartLabel(); };
            SetStartLabel();
            action.BackColor = Color.FromArgb(0,109,94);
            action.ForeColor = Color.White;
            action.FlatStyle = FlatStyle.Flat;
            cancel.SetBounds(300,338,156,44);
            cancel.Click += delegate { Close(); };
            Controls.Add(cancel);
            action.Click += async delegate {
                if (elapsed.IsRunning) Review();
                else if (pending != null) await Share();
                else BeginSession();
            };
            timer.Tick += delegate {
                if (DateTime.UtcNow >= deadline) { Close(); return; }
                if (!Visible || WindowState == FormWindowState.Minimized || elapsed.Elapsed.TotalSeconds >= 28800) {
                    Review();
                    return;
                }
                if (include.Checked) {
                    uint next = GetClipboardSequenceNumber();
                    if (next == 0) { include.Checked = false; count = 0; }
                    else if (next != sequence) { count++; sequence = next; }
                }
                ShowTotals();
            };
            FormClosing += delegate(object sender, FormClosingEventArgs e) {
                if (sending && e.CloseReason == CloseReason.UserClosing) e.Cancel = true;
            };
            FormClosed += delegate { timer.Dispose(); };
        }

        string SelectedDomain { get { return WorkOptions.ValidSite(sites.Text) ? sites.Text : ""; } }

        void SetStartLabel()
        {
            action.Text = SelectedDomain == "" ? "Start timer" : "Open site and start timer";
        }

        void BeginSession()
        {
            if (SelectedDomain == "" && !include.Checked) {
                summary.Text = "Select a site or enable the counter first.";
                return;
            }
            if (include.Checked && (sequence = GetClipboardSequenceNumber()) == 0) {
                summary.Text = "Counter unavailable. No session started.";
                return;
            }
            if (SelectedDomain != "") {
                try { Process.Start(new ProcessStartInfo("https://" + SelectedDomain + "/") { UseShellExecute = true }); }
                catch (Exception) { summary.Text = "Could not open the site. Check your default browser."; return; }
            }
            sites.Enabled = include.Enabled = false;
            started = DateTimeOffset.Now;
            elapsed.Start();
            action.Text = "Stop and review";
            ShowTotals();
            timer.Start();
        }

        int Seconds { get { return Math.Min(28800, Math.Max(1, (int)elapsed.Elapsed.TotalSeconds)); } }

        void ShowTotals()
        {
            summary.Text = (elapsed.IsRunning ? "Running locally" : "Review before sharing") +
                " · " + started.ToString("g") + Environment.NewLine +
                (SelectedDomain == "" ? "No site" : SelectedDomain) + " · " + Seconds + " seconds" + Environment.NewLine +
                (include.Checked ? "Observed clipboard changes: " + count : "Clipboard count off");
        }

        void Review()
        {
            timer.Stop();
            elapsed.Stop();
            ShowTotals();
            if (SelectedDomain == "" && !include.Checked) {
                summary.Text = "Clipboard counter unavailable. Discard this session.";
                action.Enabled = false;
                return;
            }
            pending = String.Format(CultureInfo.InvariantCulture, "work_share {0:N} {1} {2} {3} {4}",
                Guid.NewGuid(), started.ToUnixTimeSeconds(), Seconds, include.Checked ? count : -1, SelectedDomain == "" ? "-" : SelectedDomain);
            action.Text = "Share with administrator";
        }

        async Task Share()
        {
            if (sending || DateTime.UtcNow >= deadline) { Close(); return; }
            sending = true;
            action.Enabled = cancel.Enabled = false;
            bool sent = false;
            try { sent = (await Channel.Ask(pending)).phase == "Shared"; }
            catch (Exception) { /* Keep the same event ID for a safe retry. */ }
            finally { sending = false; }
            if (IsDisposed) return;
            if (sent) {
                summary.Text = "Summary shared with your administrator.";
                action.Visible = false;
                cancel.Text = "Done";
            } else {
                action.Text = "Retry sharing";
                action.Enabled = true;
                MessageBox.Show(this, "Sharing was not confirmed. Retry or discard this summary.");
            }
            cancel.Enabled = true;
        }
    }
}
