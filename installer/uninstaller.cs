using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

namespace TeleVaultUninstaller
{
    internal static class Program
    {
        [DllImport("user32.dll")]
        private static extern bool SetProcessDPIAware();

        [STAThread]
        private static int Main(string[] args)
        {
            try { SetProcessDPIAware(); } catch { }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            bool silent = false;
            bool removeData = false;
            foreach (string a in args)
            {
                if (a.Equals("--silent", StringComparison.OrdinalIgnoreCase) || a.Equals("/S", StringComparison.OrdinalIgnoreCase))
                    silent = true;
                if (a.Equals("--remove-data", StringComparison.OrdinalIgnoreCase))
                    removeData = true;
            }

            string selfExe = Application.ExecutablePath;
            string installDir = Path.GetDirectoryName(selfExe) ?? AppDomain.CurrentDomain.BaseDirectory;

            if (silent)
            {
                PerformUninstall(installDir, selfExe, removeData, null);
                ScheduleSelfDelete(selfExe, installDir);
                return 0;
            }

            Application.Run(new UninstallForm(installDir, selfExe));
            return 0;
        }

        internal static void PerformUninstall(
            string installDir,
            string selfExe,
            bool removeData,
            Action<int, string> report)
        {
            Action<int, string> emit = report ?? ((pct, msg) => { });

            emit(15, "Stopping running TeleVault processes...");
            foreach (Process proc in Process.GetProcessesByName("TeleVault"))
            {
                try
                {
                    proc.Kill();
                    proc.WaitForExit(3000);
                }
                catch { }
            }

            emit(35, "Removing Windows startup and uninstall entries...");
            try
            {
                Registry.CurrentUser.DeleteSubKeyTree(
                    @"Software\Microsoft\Windows\CurrentVersion\Uninstall\TeleVault", false);
            }
            catch { }

            try
            {
                using (RegistryKey runKey = Registry.CurrentUser.OpenSubKey(
                    @"Software\Microsoft\Windows\CurrentVersion\Run", true))
                {
                    if (runKey != null)
                        runKey.DeleteValue("TeleVault", false);
                }
            }
            catch { }

            emit(55, "Removing Desktop and Start Menu shortcuts...");
            string desktopLnk = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),
                "TeleVault.lnk");
            string startLnk = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
                @"Microsoft\Windows\Start Menu\Programs\TeleVault.lnk");
            DeleteFileQuiet(desktopLnk);
            DeleteFileQuiet(startLnk);

            emit(75, "Removing TeleVault application files...");
            DeleteFileQuiet(Path.Combine(installDir, "TeleVault.exe"));
            DeleteFileQuiet(Path.Combine(installDir, "uninstall_televault.bat"));
            DeleteDirQuiet(Path.Combine(installDir, "_internal"));

            if (removeData)
            {
                emit(90, "Removing saved Telegram session and local cache...");
                string[] dataFiles =
                {
                    "config.json",
                    "tgdrive.session",
                    "tgdrive.session-journal",
                    "index.db",
                    "index.db-shm",
                    "index.db-wal"
                };
                foreach (string f in dataFiles)
                    DeleteFileQuiet(Path.Combine(installDir, f));
                DeleteDirQuiet(Path.Combine(installDir, "cache"));
            }

            emit(100, "TeleVault has been uninstalled.");
        }

        internal static void ScheduleSelfDelete(string selfExe, string installDir)
        {
            try
            {
                string cmd = string.Format(
                    "/c ping 127.0.0.1 -n 2 >nul & del /f /q \"{0}\" & rmdir \"{1}\" 2>nul",
                    selfExe,
                    installDir);
                ProcessStartInfo psi = new ProcessStartInfo("cmd.exe", cmd)
                {
                    CreateNoWindow = true,
                    UseShellExecute = false,
                    WindowStyle = ProcessWindowStyle.Hidden
                };
                Process.Start(psi);
            }
            catch { }
        }

        private static void DeleteFileQuiet(string path)
        {
            try
            {
                if (File.Exists(path))
                    File.Delete(path);
            }
            catch { }
        }

        private static void DeleteDirQuiet(string path)
        {
            try
            {
                if (Directory.Exists(path))
                    Directory.Delete(path, true);
            }
            catch { }
        }
    }

    internal sealed class UninstallForm : Form
    {
        private readonly string _installDir;
        private readonly string _selfExe;
        private readonly CheckBox _removeDataCheck;
        private readonly ProgressBar _progress;
        private readonly Label _statusLabel;
        private readonly Button _actionBtn;
        private readonly Button _cancelBtn;
        private bool _completed;
        private bool _scheduled;

        public UninstallForm(string installDir, string selfExe)
        {
            _installDir = installDir;
            _selfExe = selfExe;

            Text = "TeleVault Uninstaller";
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            MinimizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            ClientSize = new Size(500, 310);
            BackColor = Color.FromArgb(248, 250, 252);
            Font = new Font("Segoe UI", 9.5f, FontStyle.Regular);

            try
            {
                Icon = Icon.ExtractAssociatedIcon(_selfExe);
            }
            catch { }

            Panel headerPanel = new Panel
            {
                Location = new Point(0, 0),
                Size = new Size(500, 78),
                BackColor = Color.White
            };
            headerPanel.Paint += (s, e) =>
            {
                using (Pen p = new Pen(Color.FromArgb(226, 232, 240)))
                    e.Graphics.DrawLine(p, 0, headerPanel.Height - 1, headerPanel.Width, headerPanel.Height - 1);
            };

            PictureBox iconBox = new PictureBox
            {
                Location = new Point(22, 19),
                Size = new Size(40, 40),
                SizeMode = PictureBoxSizeMode.Zoom
            };
            if (Icon != null)
                iconBox.Image = Icon.ToBitmap();

            Label titleLbl = new Label
            {
                Text = "Uninstall TeleVault",
                Location = new Point(74, 16),
                AutoSize = true,
                Font = new Font("Segoe UI", 13f, FontStyle.Bold),
                ForeColor = Color.FromArgb(15, 23, 42)
            };

            Label subLbl = new Label
            {
                Text = "Remove TeleVault application files, shortcuts, and registry entries.",
                Location = new Point(75, 44),
                AutoSize = true,
                Font = new Font("Segoe UI", 9f, FontStyle.Regular),
                ForeColor = Color.FromArgb(100, 116, 139)
            };

            headerPanel.Controls.Add(iconBox);
            headerPanel.Controls.Add(titleLbl);
            headerPanel.Controls.Add(subLbl);
            Controls.Add(headerPanel);

            Label locHeader = new Label
            {
                Text = "Install folder:",
                Location = new Point(24, 96),
                AutoSize = true,
                Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                ForeColor = Color.FromArgb(51, 65, 85)
            };

            Label locVal = new Label
            {
                Text = _installDir,
                Location = new Point(24, 118),
                Size = new Size(452, 22),
                AutoEllipsis = true,
                ForeColor = Color.FromArgb(71, 85, 105)
            };

            _removeDataCheck = new CheckBox
            {
                Text = "Also remove saved Telegram login, config, and local index",
                Location = new Point(24, 152),
                Size = new Size(452, 24),
                ForeColor = Color.FromArgb(15, 23, 42),
                Checked = false
            };

            _statusLabel = new Label
            {
                Text = "Ready to uninstall.",
                Location = new Point(24, 194),
                Size = new Size(452, 20),
                ForeColor = Color.FromArgb(71, 85, 105)
            };

            _progress = new ProgressBar
            {
                Location = new Point(24, 218),
                Size = new Size(452, 14),
                Minimum = 0,
                Maximum = 100,
                Value = 0
            };

            _cancelBtn = new Button
            {
                Text = "Cancel",
                Location = new Point(282, 256),
                Size = new Size(90, 34),
                FlatStyle = FlatStyle.Flat,
                BackColor = Color.White,
                ForeColor = Color.FromArgb(15, 23, 42)
            };
            _cancelBtn.FlatAppearance.BorderColor = Color.FromArgb(203, 213, 225);
            _cancelBtn.Click += (s, e) => Close();

            _actionBtn = new Button
            {
                Text = "Uninstall",
                Location = new Point(382, 256),
                Size = new Size(94, 34),
                FlatStyle = FlatStyle.Flat,
                BackColor = Color.FromArgb(220, 38, 38),
                ForeColor = Color.White,
                Font = new Font("Segoe UI", 9.5f, FontStyle.Bold)
            };
            _actionBtn.FlatAppearance.BorderSize = 0;
            _actionBtn.Click += OnActionClick;

            Controls.Add(locHeader);
            Controls.Add(locVal);
            Controls.Add(_removeDataCheck);
            Controls.Add(_statusLabel);
            Controls.Add(_progress);
            Controls.Add(_cancelBtn);
            Controls.Add(_actionBtn);

            FormClosing += (s, e) =>
            {
                if (_completed && !_scheduled)
                {
                    _scheduled = true;
                    Program.ScheduleSelfDelete(_selfExe, _installDir);
                }
            };
        }

        private void OnActionClick(object sender, EventArgs e)
        {
            if (_completed)
            {
                if (!_scheduled)
                {
                    _scheduled = true;
                    Program.ScheduleSelfDelete(_selfExe, _installDir);
                }
                Close();
                return;
            }

            _actionBtn.Enabled = false;
            _cancelBtn.Enabled = false;
            _removeDataCheck.Enabled = false;
            bool removeData = _removeDataCheck.Checked;

            Thread t = new Thread(() =>
            {
                Program.PerformUninstall(_installDir, _selfExe, removeData, (pct, msg) =>
                {
                    if (!IsDisposed)
                    {
                        BeginInvoke((Action)(() =>
                        {
                            _progress.Value = pct;
                            _statusLabel.Text = msg;
                        }));
                    }
                });

                if (!IsDisposed)
                {
                    BeginInvoke((Action)(() =>
                    {
                        _completed = true;
                        _actionBtn.Text = "Finish";
                        _actionBtn.BackColor = Color.FromArgb(15, 120, 240);
                        _actionBtn.Enabled = true;
                    }));
                }
            })
            {
                IsBackground = true
            };
            t.Start();
        }
    }
}
