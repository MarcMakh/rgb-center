// Tells RGB Center the CPU temperature. Runs elevated, because Windows only lets
// administrators read the sensor. It answers on 127.0.0.1 only, takes no input,
// and touches the sensor only when asked.
using System;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Text;

static class CpuTemp {
    const string Lib = @"C:\Program Files\PawnIO\PawnIOLib.dll";
    [DllImport(Lib)] static extern int pawnio_open(out IntPtr h);
    [DllImport(Lib)] static extern int pawnio_load(IntPtr h, byte[] blob, UIntPtr size);
    [DllImport(Lib, CharSet = CharSet.Ansi)] static extern int pawnio_execute(IntPtr h, string name,
        ulong[] input, UIntPtr inSize, ulong[] output, UIntPtr outSize, out UIntPtr returned);
    [DllImport(Lib)] static extern int pawnio_close(IntPtr h);
    static IntPtr handle;

    static ulong Msr(uint reg) {
        var o = new ulong[1]; UIntPtr n;
        int hr = pawnio_execute(handle, "ioctl_read_msr", new ulong[] { reg }, (UIntPtr)1, o, (UIntPtr)1, out n);
        if (hr != 0) throw new Exception("sensor read failed 0x" + hr.ToString("X8"));
        return o[0];
    }

    static string Read() {
        try {
            if (handle == IntPtr.Zero) {
                IntPtr h;
                int hr = pawnio_open(out h);
                if (hr != 0) throw new Exception("driver refused 0x" + hr.ToString("X8"));
                byte[] blob = File.ReadAllBytes(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "IntelMSR.bin"));
                hr = pawnio_load(h, blob, (UIntPtr)blob.Length);
                if (hr != 0) { pawnio_close(h); throw new Exception("sensor module refused 0x" + hr.ToString("X8")); }
                handle = h;
            }
            int max = (int)(Msr(0x1A2) >> 16 & 0xFF);       // the CPU's limit
            int below = (int)(Msr(0x1B1) >> 16 & 0x7F);     // degrees below it, whole package
            int t = max - below;
            if (t < 1 || t > 125) throw new Exception("unlikely reading " + t);
            return t.ToString();
        } catch (Exception e) {
            if (handle != IntPtr.Zero) { pawnio_close(handle); handle = IntPtr.Zero; }
            return "error: " + e.Message;
        }
    }

    static int Main(string[] a) {
        int port = a.Length > 0 ? int.Parse(a[0]) : 6744;
        var l = new TcpListener(IPAddress.Loopback, port) { ExclusiveAddressUse = true };
        try { l.Start(); } catch (SocketException) { return 1; }    // already running
        while (true) {
            try {
                using (var c = l.AcceptTcpClient()) {
                    c.SendTimeout = 1000;
                    var b = Encoding.ASCII.GetBytes(Read() + "\n");
                    c.GetStream().Write(b, 0, b.Length);
                }
            } catch (Exception) { }
        }
    }
}
