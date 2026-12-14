// Double-click with Windows Script Host. No console or preinstalled Python launcher needed.
var shell = new ActiveXObject("WScript.Shell");
var files = new ActiveXObject("Scripting.FileSystemObject");
var folder = files.GetParentFolderName(WScript.ScriptFullName);
var wizard = files.BuildPath(folder, "scripts\\setup_windows.pyw");
var download = "https://www.python.org/ftp/python/3.14.11/python-3.14.11-amd64.exe";
var versions = ["3.14", "3.13", "3.11", "3.10", "3.12"];
var hives = ["HKCU", "HKLM"];
var candidates = [];
var argumentsList = "";

function quote(path) {
    return '"' + path + '"';
}

for (var i = 0; i < versions.length; i++) {
    for (var j = 0; j < hives.length; j++) {
        var key = hives[j] + "\\Software\\Python\\PythonCore\\" + versions[i] + "\\InstallPath\\";
        try {
            var python = files.BuildPath(shell.RegRead(key), "python.exe");
            if (files.FileExists(python)) {
                candidates.push(python);
                argumentsList += " " + quote(python);
            }
        } catch (missingKey) {
            // This Python version is not registered for this user or computer.
        }
    }
}

function report(message, offerDownload) {
    var home = shell.ExpandEnvironmentStrings("%LOCALAPPDATA%\\SlideShowCreator");
    var log = files.BuildPath(home, "setup.log");
    try {
        if (!files.FolderExists(home)) files.CreateFolder(home);
        var stream = files.OpenTextFile(log, 8, true);
        stream.WriteLine(message);
        stream.Close();
        message += "\n\nSetup log: " + log;
    } catch (error) {
        message += "\n\nCannot write " + log + ". Check folder permissions and free space.";
    }
    if (offerDownload) message += "\n\nOpen the 64-bit Python 3.14 installer download now?";
    if (shell.Popup(message, 0, "SlideShowCreator setup", offerDownload ? 36 : 16) == 6) {
        shell.Run(download);
    }
    WScript.Quit(1);
}

var required = ["scripts\\setup_windows.pyw", "scripts\\windows_setup.py", "scripts\\setup_probe.py",
                "scripts\\requirements-windows.txt", "scripts\\install_resolve_launcher.py",
                "scripts\\SlideShowCreator.py", "src\\slideshow\\resolve_ui.py", "src\\slideshow\\resolve_bridge.py"];
for (var r = 0; r < required.length; r++) {
    if (!files.FileExists(files.BuildPath(folder, required[r]))) {
        report("Setup files are missing. Extract the entire SlideShowCreator ZIP, then open Setup.js there.", false);
    }
}
for (var k = 0; k < candidates.length; k++) {
    var windowed = candidates[k].replace(/python\.exe$/i, "pythonw.exe");
    if (!files.FileExists(windowed)) continue;
    var command = quote(windowed) + " -I -B " + quote(wizard) + argumentsList;
    try {
        if (shell.Run(command, 1, true) == 0) WScript.Quit(0);
    } catch (brokenPython) {
        // Continue to the next registered installation.
    }
}
report("No working Python with window support was found. Install or repair 64-bit Python 3.14 " +
       "with Tcl/Tk selected, then reopen Setup.js. Adding Python to PATH is not required.\n" + download, true);
