using System;
using System.Collections.Generic;
using System.Security.Cryptography;
using System.Text;

namespace Argus.Attended
{
    public class Interval
    {
        public string type { get { return "activity"; } }
        public string app { get; protected set; }
        public string event_id { get; private set; }
        public string start { get; private set; }
        public string end { get; private set; }
        public bool idle { get; private set; }

        public Interval(DateTime a, DateTime b, bool inactive)
        {
            app = "Argus pilot timer";
            start = a.ToString("o");
            end = b.ToString("o");
            idle = inactive;
            event_id = Guid.NewGuid().ToString();
        }
    }

    public sealed class Batch
    {
        public readonly DateTime Begin;
        public readonly Interval[] Items;
        public Batch(DateTime start, Interval[] items)
        {
            Begin = start;
            Items = items;
        }

        public Batch(DateTime start, DateTime end, int secondsIdle)
        {
            Begin = start;
            var split = end.AddSeconds(-Math.Min(30, Math.Max(0, secondsIdle - 60)));
            var items = new List<Interval>();
            if (split > start) items.Add(new Interval(start, split, false));
            if (end > split) items.Add(new Interval(split < start ? start : split, end, true));
            Items = items.ToArray();
        }
    }

    // Keep only this session's most recent hour in RAM. The API rejects
    // intervals older than 65 minutes. Retry the same IDs until acknowledged.
    public sealed class Pending
    {
        readonly Queue<Batch> queue = new Queue<Batch>();
        public int Count { get { return queue.Count; } }
        public int Skipped { get; private set; }
        public void Add(DateTime start, DateTime end, int secondsIdle)
        {
            if (end <= start || (end - start).TotalSeconds > 30 || secondsIdle < 0)
            {
                Skipped++;
                return;
            }
            if (queue.Count == 360) { queue.Dequeue(); Skipped++; }
            queue.Enqueue(new Batch(start, end, secondsIdle));
        }
        public void Add(Batch batch)
        {
            if (queue.Count == 360) { queue.Dequeue(); Skipped++; }
            queue.Enqueue(batch);
        }
        public Batch Next(DateTime now)
        {
            while (queue.Count > 0 && (now - queue.Peek().Begin).TotalSeconds > 3600)
            {
                queue.Dequeue();
                Skipped++;
            }
            return queue.Count > 0 ? queue.Peek() : null;
        }
        public void Accept(Batch sent)
        {
            if (queue.Count > 0 && ReferenceEquals(sent, queue.Peek())) queue.Dequeue();
        }
    }

    public static class Protocol
    {
        static string Hex(byte[] bytes) { return BitConverter.ToString(bytes).Replace("-", "").ToLowerInvariant(); }
        public static string Sign(string key, string stamp, byte[] bytes, string path = "/api/agent/events")
        {
            using (var sha = SHA256.Create())
            using (var mac = new HMACSHA256(Encoding.UTF8.GetBytes(key)))
            {
                string text = "POST\n" + path + "\n" + stamp + "\n" + Hex(sha.ComputeHash(bytes));
                return Hex(mac.ComputeHash(Encoding.UTF8.GetBytes(text)));
            }
        }

        public static void Check()
        {
            var start = new DateTime(2026, 1, 1, 0, 0, 0, DateTimeKind.Utc);
            var q = new Pending();
            q.Add(start, start.AddSeconds(10), 63);
            var sent = q.Next(start.AddSeconds(10));
            if (sent.Items.Length != 2 || sent.Items[0].idle || !sent.Items[1].idle ||
                sent.Items[1].start != start.AddSeconds(7).ToString("o")) throw new Exception("Threshold");
            q.Add(start.AddSeconds(10), start.AddSeconds(20), 0);
            if (q.Next(start.AddSeconds(80)).Items[0].event_id != sent.Items[0].event_id)
                throw new Exception("Retry identity");
            q.Accept(sent);
            q.Accept(sent);
            if (q.Count != 1 || q.Next(start.AddSeconds(90)).Items[0].idle) throw new Exception("Recovery");
            if (q.Next(start.AddSeconds(3611)) != null || q.Skipped != 1) throw new Exception("Expiry");
            q.Add(start, start.AddHours(1), 0);
            if (q.Count != 0 || q.Skipped != 2) throw new Exception("Suspend");
            for (int i = 0; i < 362; i++) q.Add(start, start.AddSeconds(10), 90);
            if (q.Count != 360 || q.Skipped != 4 || !q.Next(start).Items[0].idle) throw new Exception("Queue limit");
            if (Sign("pilot-test", "1700000000", Encoding.UTF8.GetBytes("{}")) !=
                "161865ea96d38ecdb5b7ef791884bef5d279a81b6400f93eaf04c8fea8bf9d3b") throw new Exception("Signing");
        }
    }
}
