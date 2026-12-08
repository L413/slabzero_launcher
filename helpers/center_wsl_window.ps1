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
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct MonitorInfo {
        public int Size; public Rect Monitor, Work; public uint Flags;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string Device;
    }
    public delegate bool MonitorCallback(IntPtr monitor, IntPtr dc, ref Rect rect, IntPtr state);
    [DllImport("user32.dll")] public static extern bool EnumWindows(WindowCallback callback, IntPtr state);
    [DllImport("user32.dll")] public static extern bool EnumDisplayMonitors(IntPtr dc, IntPtr clip, MonitorCallback callback, IntPtr state);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr window, StringBuilder text, int length);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetClassName(IntPtr window, StringBuilder text, int length);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr window, out Rect rect);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern bool GetMonitorInfo(IntPtr monitor, ref MonitorInfo info);
    [DllImport("user32.dll", SetLastError = true)] public static extern bool SetWindowPos(IntPtr window, IntPtr after, int x, int y, int width, int height, uint flags);
    [DllImport("user32.dll", SetLastError = true)] public static extern int GetWindowLong(IntPtr window, int index);
    [DllImport("user32.dll", SetLastError = true)] public static extern int SetWindowLong(IntPtr window, int index, int value);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr window);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr window, IntPtr processId);
    [DllImport("user32.dll", SetLastError = true)] public static extern bool AttachThreadInput(uint attach, uint attachTo, bool attachInput);
    [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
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

    public static List<MonitorInfo> Monitors() {
        var result = new List<MonitorInfo>();
        if (!EnumDisplayMonitors(IntPtr.Zero, IntPtr.Zero,
            (IntPtr monitor, IntPtr dc, ref Rect rect, IntPtr state) => {
                var info = new MonitorInfo();
                info.Size = Marshal.SizeOf(info);
                if (!GetMonitorInfo(monitor, ref info)) return false;
                result.Add(info);
                return true;
            }, IntPtr.Zero))
            throw new InvalidOperationException("Cannot enumerate Windows monitors");
        return result;
    }

    public static MonitorInfo Primary(List<MonitorInfo> monitors) {
        foreach (var monitor in monitors)
            if ((monitor.Flags & 1) != 0) return monitor;
        throw new InvalidOperationException("Cannot find the primary monitor");
    }

    public static MonitorInfo? MatchingSecond(List<MonitorInfo> monitors) {
        foreach (var monitor in monitors) {
            int width = monitor.Monitor.Right - monitor.Monitor.Left;
            int height = monitor.Monitor.Bottom - monitor.Monitor.Top;
            if (monitor.Device == @"\\.\DISPLAY2" && (monitor.Flags & 1) == 0 &&
                width > 0 && height > 0 && Math.Abs((double)width / height / (800.0 / 480) - 1) <= 0.02)
                return monitor;
        }
        return null;
    }

    public static void Place(IntPtr window, MonitorInfo info, bool fullscreen) {
        Rect rect;
        if (!GetWindowRect(window, out rect)) throw new InvalidOperationException("Window no longer exists");
        int width = info.Monitor.Right - info.Monitor.Left;
        int height = info.Monitor.Bottom - info.Monitor.Top;
        int x = info.Monitor.Left + (width - (rect.Right - rect.Left)) / 2;
        int y = info.Monitor.Top + (height - (rect.Bottom - rect.Top)) / 2;
        uint flags = 0x15;
        if (fullscreen) {
            int style = GetWindowLong(window, -16);
            if (style == 0) throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
            if (SetWindowLong(window, -16, style & ~0x00CF0000) == 0)
                throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
            x = info.Monitor.Left;
            y = info.Monitor.Top;
            flags = 0x34;
        }
        if (!SetWindowPos(window, IntPtr.Zero, x, y, width, height, flags))
            throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
        if (!GetWindowRect(window, out rect) || Math.Abs(rect.Left - x) > 2 || Math.Abs(rect.Top - y) > 2 ||
            (fullscreen && (Math.Abs(rect.Right - (x + width)) > 2 || Math.Abs(rect.Bottom - (y + height)) > 2)))
            throw new InvalidOperationException("Windows did not place the window at the requested bounds");
    }

    public static void Focus(IntPtr window) {
        if (SetForegroundWindow(window) && GetForegroundWindow() == window) return;
        var foreground = GetForegroundWindow();
        uint currentThread = GetCurrentThreadId();
        uint foregroundThread = GetWindowThreadProcessId(foreground, IntPtr.Zero);
        if (foregroundThread == 0 || !AttachThreadInput(currentThread, foregroundThread, true))
            throw new InvalidOperationException("Windows did not allow the launcher to receive focus");
        try {
            if (!SetForegroundWindow(window) || GetForegroundWindow() != window)
                throw new InvalidOperationException("Windows did not allow the launcher to receive focus");
        } finally {
            AttachThreadInput(currentThread, foregroundThread, false);
        }
    }
}
'@

[SlabZeroWindows]::SetDpiAwareness()
$monitors = [SlabZeroWindows]::Monitors()
$target = [SlabZeroWindows]::MatchingSecond($monitors)
$primary = [SlabZeroWindows]::Primary($monitors)
$existing = @([SlabZeroWindows]::CompositorWindows())
if ($null -ne $target) {
    [Console]::Out.WriteLine("READY $($target.Monitor.Right - $target.Monitor.Left) $($target.Monitor.Bottom - $target.Monitor.Top)")
} else {
    [Console]::Out.WriteLine('READY 0 0')
}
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
        if ($null -ne $target) {
            [SlabZeroWindows]::Place($new[0], $target, $true)
        } else {
            [SlabZeroWindows]::Place($new[0], $primary, $false)
        }
        [SlabZeroWindows]::Focus($new[0])
        exit 0
    }
} while ([DateTime]::UtcNow -lt $deadline)
throw 'Timed out waiting for the new WSLg compositor window'
