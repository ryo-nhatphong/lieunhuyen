"""Build transparent, unpacked .NET launcher with the Windows compiler. No downloads."""
import hashlib
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]

def main():
    framework = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Microsoft.NET"
    compiler = framework / "Framework64/v4.0.30319/csc.exe"
    if not compiler.exists():
        compiler = framework / "Framework/v4.0.30319/csc.exe"
    if not compiler.exists():
        raise SystemExit("Windows .NET Framework compiler not found.")
    output = ROOT / "CineWeaveStudio.exe"
    subprocess.run([str(compiler), "/nologo", "/target:winexe", "/optimize+",
                    "/reference:System.Windows.Forms.dll", f"/win32icon:{ROOT / 'cineweave.ico'}",
                    f"/out:{output}", str(ROOT / "tools/launcher/Program.cs")], check=True)
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    (ROOT / "SHA256SUMS.txt").write_text(f"{digest}  CineWeaveStudio.exe\n", encoding="ascii")
    print(f"Built {output.name}: {digest}. Unsigned unless signed separately by the publisher.")

if __name__ == "__main__":
    main()
