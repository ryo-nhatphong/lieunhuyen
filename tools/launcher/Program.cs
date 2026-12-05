using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;

[assembly: AssemblyTitle("CineWeave Studio")]
[assembly: AssemblyDescription("Local video translation and publishing workspace launcher")]
[assembly: AssemblyProduct("CineWeave Studio")]
[assembly: AssemblyVersion("3.1.0.0")]
[assembly: AssemblyFileVersion("3.1.0.0")]

internal static class Program {
    [STAThread]
    private static int Main() {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string script = Path.Combine(root, "control_panel.py");
        string[] candidates = {"venv\\Scripts\\pythonw.exe", "runtime\\python\\pythonw.exe"};
        try {
            if (!File.Exists(script)) throw new FileNotFoundException("Missing control_panel.py. Extract the complete application first.");
            foreach (string relative in candidates) {
                string python = Path.Combine(root, relative);
                if (!File.Exists(python)) continue;
                ProcessStartInfo info = new ProcessStartInfo(python, "\"" + script + "\"");
                info.WorkingDirectory = root;
                info.UseShellExecute = false;
                info.EnvironmentVariables["PYTHONUTF8"] = "1";
                Process.Start(info);
                return 0;
            }
            throw new FileNotFoundException("Python environment is missing. Run Cai_Dat_Tat_Ca.bat first.");
        } catch (Exception e) {
            MessageBox.Show(e.Message, "CineWeave Studio", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
