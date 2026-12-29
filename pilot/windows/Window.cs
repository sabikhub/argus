using System;
using System.Diagnostics;
using System.Drawing;
using System.Net.Http;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using System.Windows.Forms;
using System.Reflection;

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

        readonly TextBox token = new TextBox();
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
            ClientSize = new Size(544, 452);
            AutoScaleDimensions = new SizeF(96, 96);
            AutoScaleMode = AutoScaleMode.Dpi;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            StartPosition = FormStartPosition.CenterScreen;
            MaximizeBox = MinimizeBox = false;
            Line("ARGUS    /    ATTENDED SESSION", 21, 24, 10, true).ForeColor = Teal;
            status = Line("Ready to begin", 48, 44, 19, true);
            Line("For the selected duration, this app sends a random PC label, timestamps and estimated active or idle time to argus.nexityservices.com. Your admin can link the label to you. No screen contents, typed text, URLs or app names are sent.", 98, 94, 10, false);
            Line("Single-use enrollment token", 197, 23, 10, true);
            duration.SetBounds(365, 187, 150, 28);
            duration.DropDownStyle = ComboBoxStyle.DropDownList;
            duration.AccessibleName = "Session duration";
            duration.Items.AddRange(new object[] { "30 minutes", "2 hours", "4 hours", "8 hours" });
            duration.SelectedIndex = 0;
            duration.SelectedIndexChanged += delegate { agree.Checked = false; };
            Controls.Add(duration);
            token.SetBounds(27, 224, 488, 30);
            token.UseSystemPasswordChar = true;
            token.MaxLength = 256;
            Controls.Add(token);
            agree.SetBounds(27, 259, 490, 32);
            agree.Text = "I agree to share my activity for this session.";
            Controls.Add(agree);
            summary = Line("The app only reports while this window is open.", 304, 25, 10, false);
            remaining = Line("Stop at any time. Unsent data is cleared on exit.", 332, 36, 10, false);
            ActionButton(start, "Start session", 27, Teal);
            ActionButton(stop, "Stop", 283, Navy);
            start.Enabled = stop.Enabled = false;
            agree.CheckedChanged += ValidateStart;
            token.TextChanged += ValidateStart;
            start.Click += async delegate { await Begin(); };
            stop.Click += delegate { if (ending) Close(); else RequestStop(); };
            timer.Tick += async delegate { await Tick(); };
            FormClosing += delegate(object sender, FormClosingEventArgs args) {
                if (running && args.CloseReason == CloseReason.UserClosing) {
                    args.Cancel = true;
                    RequestStop();
                }
            };
            FormClosed += delegate { timer.Dispose(); api.Dispose(); };
        }

        void ValidateStart(object sender, EventArgs args)
        {
            if (running || ending) return;
            string value = token.Text.Trim();
            bool valid = Transport.ValidToken(value);
            start.Enabled = agree.Checked && valid;
            if (value.Length > 0)
            {
                status.Text = valid ? "Ready to begin" : "Check token format";
                remaining.Text = valid ? "Confirm consent, then select Start session." :
                    "Paste the full 43-character token. Received " + value.Length + " characters.";
            }
        }

        async Task Begin()
        {
            if (running || ending || !start.Enabled) return;
            running = busy = true;
            sessionMinutes = new int[] { 30, 120, 240, 480 }[duration.SelectedIndex];
            duration.Enabled = start.Enabled = agree.Enabled = token.Enabled = false;
            stop.Enabled = true;
            status.Text = "Connecting...";
            try
            {
                IdleSeconds();
                var secret = token.Text.Trim();
                token.Clear();
                await api.Enroll(secret);
                enrolled = true;
                last = DateTime.UtcNow;
                elapsed.Start();
                summary.Text = "PC label   " + api.Label + "   |   Map it in Windows accounts";
                if (!stopping)
                {
                    timer.Start();
                    await api.Send(null, false);
                    status.Text = "Reporting";
                }
            }
            catch (Rejected e)
            {
                if (enrolled || stopping) Finish(e.Message, "Reporting stopped. Check enrollment with your admin.");
                else
                {
                    running = false;
                    duration.Enabled = token.Enabled = agree.Enabled = true;
                    agree.Checked = false;
                    stop.Enabled = start.Enabled = false;
                    status.Text = e.Message;
                    summary.Text = e.Message == "Token not accepted"
                        ? "Use Copy token on the newest unused token."
                        : "Check the free seat and single-use token in Settings.";
                    remaining.Text = "Paste the token again, confirm consent and select Start.";
                    token.Focus();
                }
            }
            catch (Exception)
            {
                if (!enrolled) Finish("Could not start", "Check the connection and enrollment status before retrying.");
                else Offline();
            }
            finally { busy = false; }
            if (stopping && running) await End();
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
            api.Dispose();
            status.Text = title;
            remaining.Text = message;
            stop.Text = "Close";
            stop.Enabled = true;
        }

        [STAThread]
        static int Main(string[] args)
        {
            if (args.Length == 1 && args[0] == "--self-test")
            {
                try
                {
                    Checks.Run().GetAwaiter().GetResult();
                    using (var window = new Window())
                    {
                        if (window.running || window.start.Enabled || window.timer.Enabled) return 2;
                        window.agree.Checked = true;
                        window.token.Text = "truncated";
                        if (window.start.Enabled) return 7;
                        window.agree.Checked = false;
                        window.token.Text = new string('a', 43);
                        if (window.start.Enabled) return 3;
                        window.agree.Checked = true;
                        if (!window.start.Enabled) return 4;
                        window.agree.Checked = false;
                        if (window.start.Enabled) return 5;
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
