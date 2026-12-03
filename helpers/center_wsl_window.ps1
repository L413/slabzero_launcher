$ErrorActionPreference = 'Stop'
Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;

public static class SlabZeroWindows {
    public delegate bool WindowCallback(IntPtr window, IntPtr state);
    [StructLayout(LayoutKind.Sequential)]
    public struct Rect { public int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)]
    public struct MonitorInfo { public int Size; public Rect Monitor, Work; public uint Flags; }
    [DllImport("user32.dll")] public static extern bool EnumWindows(WindowCallback callback, IntPtr state);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr window, StringBuilder text, int length);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetClassName(IntPtr window, StringBuilder text, int length);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr window, out Rect rect);
    [DllImport("user32.dll")] public static extern IntPtr MonitorFromWindow(IntPtr window, uint flags);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern bool GetMonitorInfo(IntPtr monitor, ref MonitorInfo info);
    [DllImport("user32.dll", SetLastError = true)] public static extern bool SetWindowPos(IntPtr window, IntPtr after, int x, int y, int width, int height, uint flags);
    [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr context);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();

    public static void SetDpiAwareness() {
        try {
            if (SetProcessDpiAwarenessContext(new IntPtr(-4))) return;
        } catch (EntryPointNotFoundException) { }
        SetProcessDPIAware();
    }

    public static List<IntPtr> CompositorWindows() {
        var result = new List<IntPtr>();
        EnumWindows((window, state) => {
            if (!IsWindowVisible(window)) return true;
            var title = new StringBuilder(512);
            var className = new StringBuilder(128);
            GetWindowText(window, title, title.Capacity);
            GetClassName(window, className, className.Capacity);
            if (className.ToString() == "RAIL_WINDOW" &&
                System.Text.RegularExpressions.Regex.IsMatch(title.ToString(), @"^wlroots - WL-\d+($| \()"))
                result.Add(window);
            return true;
        }, IntPtr.Zero);
        return result;
    }

    public static void Center(IntPtr window) {
        Rect rect;
        if (!GetWindowRect(window, out rect)) throw new InvalidOperationException("Window no longer exists");
        var monitor = MonitorFromWindow(window, 2);
        var info = new MonitorInfo();
        info.Size = Marshal.SizeOf(info);
        if (monitor == IntPtr.Zero || !GetMonitorInfo(monitor, ref info))
            throw new InvalidOperationException("Cannot find the window's monitor");
        int x = info.Monitor.Left + (info.Monitor.Right - info.Monitor.Left - (rect.Right - rect.Left)) / 2;
        int y = info.Monitor.Top + (info.Monitor.Bottom - info.Monitor.Top - (rect.Bottom - rect.Top)) / 2;
        if (!SetWindowPos(window, IntPtr.Zero, x, y, 0, 0, 0x15))
            throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
        if (!GetWindowRect(window, out rect) || Math.Abs(rect.Left - x) > 2 || Math.Abs(rect.Top - y) > 2)
            throw new InvalidOperationException("Windows did not move the window to the requested position");
    }
}
'@

[SlabZeroWindows]::SetDpiAwareness()
$existing = @([SlabZeroWindows]::CompositorWindows())
[Console]::Out.WriteLine('READY')
[Console]::Out.Flush()
$deadline = [DateTime]::UtcNow.AddSeconds(12)
do {
    Start-Sleep -Milliseconds 100
    $new = @([SlabZeroWindows]::CompositorWindows() | Where-Object { $_ -notin $existing })
    if ($new.Count -gt 1) { throw 'Multiple new WSLg compositor windows appeared; not moving any window' }
    if ($new.Count -eq 1) {
        Start-Sleep -Milliseconds 400
        $new = @([SlabZeroWindows]::CompositorWindows() | Where-Object { $_ -notin $existing })
        if ($new.Count -ne 1) { throw 'WSLg compositor window identification became ambiguous' }
        [SlabZeroWindows]::Center($new[0])
        exit 0
    }
} while ([DateTime]::UtcNow -lt $deadline)
throw 'Timed out waiting for the new WSLg compositor window'
