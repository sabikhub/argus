using System;
using System.Drawing;
using System.Windows.Forms;

namespace Argus.Attended
{
    internal sealed partial class Window
    {
        static readonly Color Navy = Color.FromArgb(16, 38, 53);
        static readonly Color Teal = Color.FromArgb(0, 103, 92);
        static readonly Color Muted = Color.FromArgb(71, 94, 109);
        static readonly Color Amber = Color.FromArgb(149, 75, 8);
        static readonly Color Paper = Color.FromArgb(241, 246, 248);
        static readonly Color Mint = Color.FromArgb(215, 246, 235);
        static readonly Color Warm = Color.FromArgb(255, 237, 212);
        static readonly Color Coral = Color.FromArgb(161, 49, 50);
        readonly Label badge = new Label(), title = new Label(), clock = new Label();
        readonly Label person = new Label(), device = new Label(), hint = new Label(), info = new Label();
        readonly Label activity = new Label(), usbStatus = new Label(), sheets = new Label();
        readonly CheckBox agree = new CheckBox(), linkOnStart = new CheckBox();
        readonly Button primary = new Button(), secondary = new Button();
        readonly LinkLabel tests = new LinkLabel(), setup = new LinkLabel(), trayLink = new LinkLabel();
        readonly NotifyIcon tray = new NotifyIcon();
        readonly ContextMenuStrip menu = new ContextMenuStrip();
        readonly ToolTip tips = new ToolTip();
        ToolStripMenuItem trayStop;
        readonly Panel canvas = new Panel();

        static void Place(Control parent, Control c, string text, int x, int y, int w, int h, float size, Color ink, bool bold)
        {
            c.SetBounds(x, y, w, h);
            c.Font = new Font("Segoe UI", size, bold ? FontStyle.Bold : FontStyle.Regular);
            c.Text = text;
            c.ForeColor = ink;
            parent.Controls.Add(c);
        }

        static void Caption(Control parent, Label label, string text, int x, int y, int w, int h, float size, Color ink, bool bold)
        {
            label.UseMnemonic = false;
            label.AutoEllipsis = true;
            label.TextAlign = ContentAlignment.MiddleLeft;
            Place(parent, label, text, x, y, w, h, size, ink, bold);
        }

        void Feature(string name, Label value, int y)
        {
            var row = new Panel { BackColor = Color.White };
            row.SetBounds(26, y, 528, 49);
            canvas.Controls.Add(row);
            Caption(row, new Label(), name, 16, 0, 196, 49, 10, Navy, true);
            Caption(row, value, "Waiting for setup", 218, 8, 294, 33, 10, Muted, false);
            value.TextAlign = ContentAlignment.MiddleRight;
        }

        void Link(LinkLabel link, string name, int x, int width)
        {
            Caption(canvas, link, name, x, 546, width, 31, 9.5f, Teal, true);
            link.LinkColor = link.ActiveLinkColor = Teal;
            link.LinkBehavior = LinkBehavior.HoverUnderline;
        }

        void ActionButton(Button button, int x, int w, bool fill)
        {
            button.FlatStyle = FlatStyle.Flat;
            button.FlatAppearance.BorderColor = Color.FromArgb(189, 205, 211);
            button.FlatAppearance.BorderSize = fill ? 0 : 1;
            button.BackColor = fill ? Teal : Color.White;
            button.UseVisualStyleBackColor = false;
            Place(canvas, button, "", x, 488, w, 45, 10.5f, fill ? Color.White : Navy, true);
        }

        void LayoutWindow()
        {
            SuspendLayout();
            AutoScaleDimensions = new SizeF(96, 96);
            AutoScaleMode = AutoScaleMode.Dpi;
            Text = "Argus  |  Windows";
            Icon = System.Drawing.Icon.ExtractAssociatedIcon(Application.ExecutablePath) ?? SystemIcons.Application;
            Font = new Font("Segoe UI", 10);
            BackColor = Paper;
            AutoScroll = true;
            ClientSize = new Size(580, 596);
            StartPosition = FormStartPosition.CenterScreen;
            FormBorderStyle = FormBorderStyle.FixedSingle;
            MaximizeBox = false;
            MinimizeBox = true;
            canvas.Size = ClientSize;
            Controls.Add(canvas);
            var top = new Panel { Width = 580, Height = 72, BackColor = Navy };
            canvas.Controls.Add(top);
            top.Controls.Add(new PictureBox { Left = 26, Top = 17, Width = 38, Height = 38,
                Image = Icon.ToBitmap(), SizeMode = PictureBoxSizeMode.Zoom });
            Caption(top, new Label(), "Argus", 75, 12, 96, 45, 19, Color.White, true);
            Caption(top, new Label(), "WINDOWS   /   " + Application.ProductVersion, 176, 16, 226, 40, 9,
                Color.FromArgb(180, 206, 212), true);
            Caption(top, badge, "", 406, 20, 148, 32, 9, Mint, true);
            badge.TextAlign = ContentAlignment.MiddleCenter;
            Caption(canvas, title, "", 23, 88, 388, 44, 18, Navy, true);
            Caption(canvas, clock, "", 410, 88, 146, 44, 15, Teal, true);
            clock.TextAlign = ContentAlignment.MiddleRight;
            Caption(canvas, person, "", 26, 136, 528, 24, 11, Navy, true);
            Caption(canvas, device, "", 26, 162, 528, 24, 9.5f, Muted, false);
            Feature("Activity timer", activity, 201);
            Feature("USB devices", usbStatus, 252);
            Feature("Google Sheets", sheets, 303);
            Caption(canvas, hint, "", 26, 359, 528, 62, 10, Muted, false);
            Place(canvas, agree, "I agree to these checks for this session.", 27, 424, 526, 25, 10, Navy, false);
            Place(canvas, linkOnStart, "Open the Sheets connection in my browser when I start.", 27, 451, 526, 25, 10, Navy, false);
            Caption(canvas, info, "", 26, 425, 528, 52, 10, Navy, false);
            ActionButton(primary, 26, 305, true);
            ActionButton(secondary, 343, 211, false);
            Link(tests, "Run checks", 26, 125);
            Link(setup, "Sheets extension folder", 163, 220);
            Link(trayLink, "Move to tray", 389, 165);
            trayLink.TextAlign = ContentAlignment.MiddleRight;
            tray.Icon = Icon;
            menu.Items.Add("Open Argus", null, delegate { RestoreWindow(); });
            trayStop = new ToolStripMenuItem("Stop session", null, delegate { RestoreWindow(); ConfirmStop(); });
            menu.Items.Add(trayStop);
            tray.ContextMenuStrip = menu;
            tray.DoubleClick += delegate { RestoreWindow(); };
            ResumeLayout(true);
            Load += delegate {
                var area = Screen.FromControl(this).WorkingArea;
                if (Height > area.Height || Width > area.Width)
                {
                    Size = new Size(Math.Min(Width + SystemInformation.VerticalScrollBarWidth, area.Width),
                                    Math.Min(Height, area.Height));
                    CenterToScreen();
                }
            };
        }

        void Status(string text, bool warning)
        {
            badge.Text = text;
            badge.BackColor = warning ? Warm : Mint;
            badge.ForeColor = warning ? Amber : Teal;
            tray.Text = "Argus | " + text + (running ? " | " + title.Text : "");
        }

        void MoveToTray()
        {
            if (!running || !enrolled || stopping) return;
            tray.Visible = true;
            Hide();
            tray.ShowBalloonTip(3000, "Argus is still running",
                "Double-click the Argus icon to open it. Right-click to stop the session.", ToolTipIcon.Info);
        }

        void RestoreWindow()
        {
            if (IsDisposed) return;
            Show();
            WindowState = FormWindowState.Normal;
            Activate();
        }

        void ConfirmStop()
        {
            if (stopping || !running || confirming) return;
            confirming = true;
            DialogResult choice = MessageBox.Show(this,
                "Stop this session now? Early stops are shown to your administrator. To keep reporting, choose No and use Move to tray.",
                "Stop Argus session", MessageBoxButtons.YesNo, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2);
            confirming = false;
            if (choice == DialogResult.Yes) RequestStop();
        }

        void RefreshControls()
        {
            bool ready = profile != null && !running && !ending;
            bool live = running && enrolled && !stopping;
            bool browser = live && profile.sheets > 0;
            bool available = !connecting && !testing && !stopping;
            agree.Visible = ready;
            linkOnStart.Visible = ready && profile.sheets > 0;
            info.Visible = !ready;
            primary.Text = ending ? "Close Argus" : live ? (browser ? "Connect Sheets" : "Move to tray") :
                running ? "Starting..." : ready ? "Start session" : connecting ? "Connecting..." :
                repairing ? "Request new approval" : api.Paired ? "Retry connection" : "Connect to Argus";
            primary.Enabled = ending || (available && !linking && (running ? live : !ready || agree.Checked));
            primary.BackColor = primary.Enabled ? Teal : Color.FromArgb(205, 222, 224);
            secondary.Text = running ? "Stop session" : ending ? "Back to start" : "Close";
            secondary.Enabled = !stopping;
            secondary.ForeColor = running ? Coral : Navy;
            tests.Enabled = available && !ending && (!running || live);
            trayLink.Visible = browser;
            trayStop.Enabled = live;
            setup.Enabled = !ending && !stopping;
        }

        void ShowProfile(Profile value)
        {
            profile = value;
            person.Text = value.employee + "   /   " + value.company;
            device.Text = value.label + "    ·    Managed by your administrator";
            tips.SetToolTip(person, person.Text);
            clock.Text = value.minutes == 30 ? "30 min" : (value.minutes / 60) + " hr";
            activity.Text = "Active and idle time";
            usbStatus.Text = value.usb ? "Categories and connection changes" : "Off";
            sheets.Text = value.sheets == 0 ? "Off" : value.sheets + (value.sheets == 1 ? " file" : " files") +
                (value.block ? "  /  Copy blocking" : "  /  Copy warnings");
            title.Text = "Ready to start";
            Status("Connected", false);
            hint.Text = (value.sheets > 0 ?
                "The extension reports Sheet IDs, visible sharing addresses and copy attempts on tabs you protect. " : "") +
                "No clipboard contents or keystrokes. Early stops and connection gaps go to your admin.";
            agree.Checked = false;
            linkOnStart.Checked = value.sheets > 0;
            RefreshControls();
        }

        void UpdateLive()
        {
            var left = TimeSpan.FromMinutes(profile.minutes) - elapsed.Elapsed;
            clock.Text = left > TimeSpan.Zero ? left.ToString(@"hh\:mm\:ss") : "00:00:00";
            activity.Text = state;
            usbStatus.Text = profile.usb ? usbState : "Off";
            sheets.Text = profile.sheets == 0 ? "Off" : disconnected ? "Connection unknown" :
                api.SheetsOnline ? "Protected tab connected" : "Waiting for a protected tab";
            sheets.ForeColor = profile.sheets > 0 && !api.SheetsOnline ? Amber : Teal;
            info.Text = "Sent " + sent + "     /     Pending " + queue.Count + "     /     Skipped " + queue.Skipped +
                Environment.NewLine + "Session ends in " + clock.Text + ". Early stops are reported.";
        }
    }
}
