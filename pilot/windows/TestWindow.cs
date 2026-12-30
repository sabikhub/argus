using System;
using System.Drawing;
using System.IO;
using System.Reflection;

namespace Argus.Attended
{
    internal sealed partial class Window
    {
        // Offline visual checks in Windows CI never restore a pairing or send reports.
        void Preview(string name)
        {
            string folder = Environment.GetEnvironmentVariable("ARGUS_UI_TEST_OUTPUT");
            if (String.IsNullOrWhiteSpace(folder)) return;
            Directory.CreateDirectory(folder);
            using (var image = new Bitmap(canvas.Width, canvas.Height))
            {
                canvas.DrawToBitmap(image, canvas.ClientRectangle);
                image.Save(Path.Combine(folder, name + ".png"), System.Drawing.Imaging.ImageFormat.Png);
            }
        }

        static int SelfTest()
        {
            try
            {
                Checks.Run().GetAwaiter().GetResult();
                using (var window = new Window(false))
                {
                    window.Show();
                    if (window.running || window.agree.Visible || window.timer.Enabled || window.tray.Visible) return 2;
                    window.Preview("connect");
                    if (Transport.Challenge(Transport.Proof()).Length != 64) return 8;
                    if (UsbCheck.Category("USBSTOR", "") != "storage") return 9;
                    window.ShowProfile(new Profile { company = "Example Office", employee = "Reception",
                        label = "PILOT-0000000000000000", minutes = 120, sheets = 1, usb = true, block = true });
                    if (window.primary.Enabled || !window.linkOnStart.Visible) return 3;
                    window.Preview("ready");
                    window.agree.Checked = true;
                    if (!window.primary.Enabled) return 4;
                    window.agree.Checked = false;
                    if (window.primary.Enabled) return 5;
                    if (Assembly.GetExecutingAssembly().GetManifestResourceInfo("bridge.js") == null) return 10;
                    if (IdleSeconds() < 0) return 6;
                    window.running = window.enrolled = true;
                    window.title.Text = "Session in progress";
                    window.Status("Reporting", false);
                    window.hint.Text = "Open your approved Sheet in the same browser. Select the Argus extension and agree to protect that tab. The status updates after the extension reports.";
                    window.state = "Active";
                    window.usbState = "Reporting";
                    window.RefreshControls();
                    window.UpdateLive();
                    window.Preview("running");
                    window.MoveToTray();
                    if (window.Visible || !window.tray.Visible || !window.trayStop.Enabled) return 11;
                    window.RestoreWindow();
                    if (!window.Visible) return 12;
                    window.Offline();
                    if (window.badge.Text != "Offline") return 13;
                    window.Finish("Session stopped", "Offline test complete.");
                    if (window.tray.Visible || window.timer.Enabled || window.trayStop.Enabled) return 14;
                }
                return 0;
            }
            catch (Exception ex)
            {
                string folder = Environment.GetEnvironmentVariable("ARGUS_UI_TEST_OUTPUT");
                if (!String.IsNullOrWhiteSpace(folder) && Directory.Exists(folder))
                    File.WriteAllText(Path.Combine(folder, "test-error.txt"), ex.ToString());
                return 1;
            }
        }
    }
}
