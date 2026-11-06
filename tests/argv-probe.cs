using System;
using System.IO;
using System.Text;

public class MentorArgumentProbe {
    public static int Main(string[] args) {
        string target = Environment.GetEnvironmentVariable("MENTOR_PROBE_LOG");
        string[] lines = new string[args.Length];
        for (int i = 0; i < args.Length; i++) {
            lines[i] = Convert.ToBase64String(Encoding.UTF8.GetBytes(args[i]));
        }
        File.WriteAllLines(target, lines, new UTF8Encoding(false));
        int result;
        return Int32.TryParse(Environment.GetEnvironmentVariable("MENTOR_PROBE_EXIT"), out result) ? result : 0;
    }
}
