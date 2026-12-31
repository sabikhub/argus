using System;
using System.IO;
using System.IO.Pipes;
using System.Net.Http;
using System.Security.AccessControl;
using System.Security.Principal;
using System.ServiceProcess;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;

namespace Argus.Attended
{
    internal static class Channel
    {
        const string Name = "Nexity.Argus.Pilot.v1";
        static readonly SecurityIdentifier Service = new SecurityIdentifier(WellKnownSidType.LocalServiceSid, null);
        public static NamedPipeServerStream Create()
        {
            var acl = new PipeSecurity();
            acl.SetOwner(Service);
            acl.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.NetworkSid, null),
                PipeAccessRights.FullControl, AccessControlType.Deny));
            acl.AddAccessRule(new PipeAccessRule(Service, PipeAccessRights.FullControl, AccessControlType.Allow));
            acl.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.AuthenticatedUserSid, null),
                PipeAccessRights.ReadWrite | PipeAccessRights.Synchronize, AccessControlType.Allow));
            return new NamedPipeServerStream(Name, PipeDirection.InOut, 1, PipeTransmissionMode.Byte,
                PipeOptions.Asynchronous, 8192, 16384, acl);
        }
        static async Task Read(Stream pipe, byte[] data)
        {
            for (int offset = 0; offset < data.Length;) {
                int read = await pipe.ReadAsync(data, offset, data.Length - offset);
                if (read == 0) throw new EndOfStreamException();
                offset += read;
            }
        }
        static async Task<string> Receive(Stream pipe, int limit)
        {
            var length = new byte[4];
            await Read(pipe, length);
            int count = BitConverter.ToInt32(length, 0);
            if (count < 1 || count > limit) throw new InvalidDataException();
            byte[] value = new byte[count];
            await Read(pipe, value);
            return Encoding.UTF8.GetString(value);
        }
        static async Task Send(Stream pipe, string value)
        {
            byte[] data = Encoding.UTF8.GetBytes(value);
            await pipe.WriteAsync(BitConverter.GetBytes(data.Length), 0, 4);
            await pipe.WriteAsync(data, 0, data.Length);
        }
        public static async Task<Status> Ask(string request)
        {
            using (var pipe = new NamedPipeClientStream(".", Name,
                PipeAccessRights.ReadWrite | PipeAccessRights.Synchronize, PipeOptions.Asynchronous,
                TokenImpersonationLevel.Identification, HandleInheritability.None))
            using (var timeout = new Timer(delegate { pipe.Dispose(); }, null, 25000, Timeout.Infinite)) {
                await Task.Run(() => pipe.Connect(2000));
                if (!Service.Equals(pipe.GetAccessControl().GetOwner(typeof(SecurityIdentifier))))
                    throw new UnauthorizedAccessException();
                await Send(pipe, request);
                var response = await Receive(pipe, 16384);
                return new JavaScriptSerializer().Deserialize<Status>(response);
            }
        }
        public static async Task Respond(NamedPipeServerStream pipe, Pilot pilot)
        {
            string sid = null, request;
            using (var timeout = new Timer(delegate { pipe.Dispose(); }, null, 3000, Timeout.Infinite))
                request = await Receive(pipe, 8192);
            pipe.RunAsClient(delegate {
                using (var user = WindowsIdentity.GetCurrent(true))
                    if (user != null) sid = user.User.Value;
            });
            var status = await pilot.Handle(sid, request);
            using (var timeout = new Timer(delegate { pipe.Dispose(); }, null, 3000, Timeout.Infinite)) {
                await Send(pipe, new JavaScriptSerializer().Serialize(status));
                // Let the client consume the reply before Windows releases this pipe instance.
                await pipe.ReadAsync(new byte[1], 0, 1);
            }
        }
    }

    internal sealed class PilotService : ServiceBase
    {
        volatile bool closing;
        volatile NamedPipeServerStream pipe;
        Task worker;
        public PilotService()
        {
            ServiceName = "ArgusPilot";
            AutoLog = false;
        }
        protected override void OnStart(string[] args)
        {
            var saved = Vault.Read();
            closing = false;
            worker = Task.Run(async delegate {
                using (var pilot = new Pilot(saved, Vault.Write, new HttpClientHandler {
                    AllowAutoRedirect = false, UseCookies = false })) {
                    while (!closing) {
                        try {
                            using (var connection = Channel.Create()) {
                                pipe = connection;
                                if (closing) break;
                                await connection.WaitForConnectionAsync();
                                await Channel.Respond(connection, pilot);
                            }
                            continue;
                        } catch (Exception) { /* Discard a broken local connection. */ }
                        if (!closing) await Task.Delay(250);
                    }
                }
            });
        }
        protected override void OnStop()
        {
            closing = true;
            var current = pipe;
            if (current != null) current.Dispose();
            if (worker != null) worker.Wait(3000);
        }
    }
}
