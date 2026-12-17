import hashlib,http.server,importlib.util,io,json,os,socket,subprocess,sys,tempfile,time,unittest
from pathlib import Path
from contextlib import redirect_stdout
from unittest.mock import patch
MODULE=Path(__file__).resolve().parents[1]/"zipvoice_native_control.py"
sys.path.insert(0,str(MODULE.parent))
spec=importlib.util.spec_from_file_location("native_control",MODULE);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
GUI=r'''
import argparse,hashlib,json,os,signal,subprocess,sys,time
from http.server import BaseHTTPRequestHandler,HTTPServer
from pathlib import Path
import http.server
def main():
 a=argparse.ArgumentParser();a.add_argument("--host");a.add_argument("--port",type=int);v=a.parse_args()
 mode=os.environ.get("NATIVE_TEST_MODE","")
 if mode=="fail":raise SystemExit(3)
 if mode=="delay":time.sleep(4)
 if mode=="ignore":signal.signal(signal.SIGTERM,signal.SIG_IGN)
 if mode=="leak":subprocess.Popen([sys.executable,"-c","import time;time.sleep(60)"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
 class Handler(BaseHTTPRequestHandler):
  def log_message(self,*a):pass
  def do_POST(self):
   self.send_response(200 if self.headers.get("Host") in ALLOWED_HOSTS and self.headers.get("Origin") in ALLOWED_ORIGINS else 403)
   self.end_headers()
  def do_GET(self):
   if self.path=="/health":body=b"ready"
   elif self.path=="/ready":body=json.dumps({"ready":True}).encode()
   else:body=json.dumps({"gui_source_hash":"wrong" if mode=="bad" else hashlib.sha256(Path(__file__).name.encode()+Path(__file__).read_bytes()).hexdigest(),"runtime_backend":"native-experimental","runtime_transport":"native"}).encode()
   self.send_response(200);self.end_headers();self.wfile.write(body)
 http.server.ThreadingHTTPServer((v.host,v.port),Handler).serve_forever()

'''
BOOTSTRAP=r'''
import os,sys
from pathlib import Path
assert sys.argv[1]=="exec"
os.execv(sys.executable,["python3",str(Path(__file__).with_name("zipvoice_gui.py")),*sys.argv[2:]])
'''
class ControlTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory(prefix="zvn-test-");self.root=Path(self.tmp.name)
  app=self.root/"app space's";app.mkdir();(app/"zipvoice_gui.py").write_text(GUI);(app/"zipvoice_bootstrap.py").write_text(BOOTSTRAP)
  with socket.socket() as s:s.bind(("127.0.0.1",0));port=s.getsockname()[1]
  self.cfg={"SchemaVersion":1,"Distro":"Ubuntu-24.04","AppRoot":str(app),"NativePython":sys.executable,"HostEnvironmentSource":str(self.root/"old-host"),
   "StateRoot":str(self.root/"state"),"JobStateRoot":str(self.root/"state/jobs"),"OutputRoot":str(self.root/"output"),"ScratchRoot":str(self.root/"scratch"),"Port":port,
   "EngineBuildTimeoutSeconds":7200,"StartupTimeoutSeconds":7500,"StopTimeoutSeconds":2,"LaunchBrowser":False,"PruneCompletedJobs":False}
  self.c=m.Controller(self.cfg);self.owned=[]
 def tearDown(self):
  r=self.c.load()
  if r:
   self.owned += [{"pid":r["pid"],"token":r["start_token"]}]+r.get("observed_children",[])
  for x in self.owned:
   p=m.process_stat(x["pid"])
   if p and p["token"]==x["token"]:
    os.kill(x["pid"],9)
   try:os.waitpid(x["pid"],0)
   except ChildProcessError:pass
  if self.c._child is not None:self.c._child.poll()
  self.tmp.cleanup()
 def start(self,mode=""):
  with patch.dict(os.environ,{"NATIVE_TEST_MODE":mode}),patch.object(self.c,"adopt_host_cache",return_value=Path(sys.executable)):
   return self.c.start()
 def ready(self):
  end=time.monotonic()+8
  while time.monotonic()<end:
   r=self.c.status()
   if r["ready"]:return r
   if r["phase"]=="stopped":self.fail("Owned fixture exited: "+self.c.log.read_text()[-1000:])
   time.sleep(.03)
  self.fail("Owned test GUI did not become ready: "+repr(r)+" "+self.c.log.read_text()[-1000:])
 def test_tls_readiness_identity_and_browser_origin(self):
  import http.client,ssl
  self.start();status=self.ready();identity=status["browser_tls"]
  folder=self.c.state/"control/browser-tls"
  port=self.cfg["Port"];host=identity["hostname"];authority=f"{host}:{port}"
  self.assertEqual(m.request(port,"/health",folder,host),b"ready")
  other=self.root/"separate";m.native_https.tls_identity(other)
  with self.assertRaises(ssl.SSLCertVerificationError):
   m.request(port,"/health",other/"browser-tls",host)
  for origin,expected in (("https://"+authority,200),("http://"+authority,403)):
   conn=http.client.HTTPSConnection("127.0.0.1",port,context=ssl.create_default_context(cafile=str(folder/"server.pem")))
   try:
    conn.request("POST","/fixture",body=b"",headers={"Host":authority,"Origin":origin})
    self.assertEqual(conn.getresponse().status,expected)
   finally:conn.close()
 def test_probe_rejects_large_response_and_obeys_deadline(self):
  from unittest.mock import MagicMock
  identity_dir=self.c.state/"control/browser-tls"
  conn=MagicMock();response=conn.getresponse.return_value
  response.status=200;response.read.return_value=b"x"*65537
  with patch.object(m.ssl,"create_default_context"),patch.object(m.http.client,"HTTPSConnection",return_value=conn):
   with self.assertRaises(m.ControlError):m.request(1234,"/health",identity_dir,"fixture.localhost")
   response.read.assert_called_once_with(65537)
   conn.getresponse.side_effect=lambda:time.sleep(4)
   started=time.monotonic()
   with self.assertRaises(TimeoutError):m.request(1234,"/health",identity_dir,"fixture.localhost")
   self.assertLess(time.monotonic()-started,3)
 def test_real_start_ready_stop_and_idempotency(self):
  first=self.start();r=self.ready();pid=r["pid"]
  self.assertRegex(first["created_session_id"],r"^[0-9a-f]{32}$")
  self.assertEqual(self.c.load()["session_id"],first["created_session_id"])
  second=self.start()
  self.assertEqual(second["pid"],pid);self.assertIsNone(second["created_session_id"])
  self.assertTrue(m.owns_port(pid,self.cfg["Port"]))
  self.assertEqual(self.c.stop()["phase"],"stopped");self.assertEqual(self.c.stop()["phase"],"stopped")
 def test_expected_session_guard_never_stops_a_different_session(self):
  started=self.start();self.ready();pid=started["pid"]
  with self.assertRaisesRegex(m.ControlError,"identity changed"):
   self.c.stop(expected_session_id="f"*32)
  self.assertIsNotNone(m.process(pid))
  self.assertTrue(self.c.load())
  self.assertEqual(self.c.stop(expected_session_id=started["created_session_id"])["phase"],"stopped")
 def test_start_cleans_its_owned_session_if_initial_status_fails(self):
  original_status=self.c.status;session_ids=[]
  def fail_first_status():
   if not session_ids:
    session_ids.append(self.c.load()["session_id"])
    raise m.ControlError("synthetic status failure after ownership was recorded")
   return original_status()
  with patch.object(self.c,"adopt_host_cache",return_value=Path(sys.executable)), \
       patch.object(self.c,"status",side_effect=fail_first_status), \
       patch.object(self.c,"stop",wraps=self.c.stop) as stop:
   with self.assertRaisesRegex(m.ControlError,"synthetic status failure"):
    self.c.start()
   stop.assert_called_once_with(expected_session_id=session_ids[0])
  record=self.c.load()
  self.assertEqual(record["session_id"],session_ids[0])
  self.assertIsNone(m.process(record["pid"]))
 def test_start_reaps_its_new_child_if_record_publication_fails(self):
  with patch.object(self.c,"adopt_host_cache",return_value=Path(sys.executable)), \
       patch.object(m,"atomic",side_effect=OSError("record storage unavailable")):
   with self.assertRaisesRegex(OSError,"record storage unavailable"):
    self.c.start()
  self.assertIsNotNone(self.c._child)
  self.addCleanup(self.c._child.wait, timeout=3)
  self.addCleanup(self.c._child.kill)
  self.assertIsNotNone(self.c._child.poll(), "child survived without a session record")
  self.assertFalse(self.c.record.exists())
 def test_cli_forwards_expected_session_identity_to_stop(self):
  expected="0123456789abcdef0123456789abcdef"
  output=io.StringIO()
  with patch.object(sys,"argv",["zipvoice_native_control.py","--action","stop","--expected-session-id",expected]), \
       patch.object(sys,"stdin",io.StringIO(json.dumps(self.cfg))), \
       patch.object(m.Controller,"stop",return_value={"phase":"stopped"}) as stop, \
       redirect_stdout(output):
   self.assertEqual(m.main(),0)
  stop.assert_called_once_with(expected)
  self.assertEqual(json.loads(output.getvalue())["phase"],"stopped")
 def test_start_preserves_record_while_recorded_resources_remain(self):
  variants=(
   ("worker",{"children_alive":[123]},True),
   ("socket",{"unix_sockets_open":["synthetic.sock"]},False),
   ("port",{"tcp_open":True},False),
  )
  for label,resource,needs_child in variants:
   with self.subTest(resource=label):
    record={"schema":1,"pid":999999,"start_token":"gone","observed_children":(
      [{"pid":123,"token":"owned-child"}] if needs_child else [])}
    m.atomic(self.c.record,record)
    socket_path=self.c.state/"synthetic.sock"
    listener=None
    if label=="socket":
     listener=socket.socket(socket.AF_UNIX);listener.bind(str(socket_path));listener.listen(1)
    tcp_values={"port":True}.get(label,False)
    try:
     with patch.object(self.c,"owned",return_value=None), \
          patch.object(m,"tcp_open",return_value=tcp_values), \
          patch.object(m,"process",return_value={"token":"owned-child"} if needs_child else None), \
          patch.object(self.c,"adopt_host_cache") as prepare:
      with self.assertRaises(m.ControlError):self.c.start()
      prepare.assert_not_called()
     self.assertEqual(self.c.load(),record)
     self.assertFalse(list(self.c.state.glob("native-gui.stale-*.json")))
    finally:
     if listener is not None:
      listener.close();socket_path.unlink(missing_ok=True)
 def test_stop_while_starting(self):
  self.start("delay");self.assertEqual(self.c.status()["phase"],"starting");self.assertEqual(self.c.stop()["phase"],"stopped")
 def test_health_cannot_override_wrong_source_identity(self):
  self.start("bad");time.sleep(.25);self.assertFalse(self.c.status()["ready"]);self.assertEqual(self.c.stop()["phase"],"stopped")
 def test_pid_token_mismatch_does_not_signal_process(self):
  self.start();self.ready();r=self.c.load();r["start_token"]="wrong";m.atomic(self.c.record,r)
  with self.assertRaises(m.ControlError):self.c.stop()
  self.assertIsNotNone(m.process(r["pid"]));r["start_token"]=m.process(r["pid"])["token"];m.atomic(self.c.record,r)
 def test_boot_identity_mismatch_does_not_signal_process(self):
  self.start();self.ready();r=self.c.load();saved=r["boot_id"];r["boot_id"]="wrong";m.atomic(self.c.record,r)
  with self.assertRaises(m.ControlError):self.c.stop()
  self.assertIsNotNone(m.process(r["pid"]));r["boot_id"]=saved;m.atomic(self.c.record,r)
 def test_wrong_approot_record_does_not_signal_process(self):
  self.start();self.ready();r=self.c.load();saved=r["app_root"];r["app_root"]="/different";m.atomic(self.c.record,r)
  with self.assertRaises(m.ControlError):self.c.stop()
  self.assertIsNotNone(m.process(r["pid"]));r["app_root"]=saved;m.atomic(self.c.record,r)
 def test_unmanaged_port_is_not_adopted_or_stopped(self):
  server=http.server.HTTPServer(("127.0.0.1",self.cfg["Port"]),http.server.BaseHTTPRequestHandler)
  try:
   with patch.object(self.c,"adopt_host_cache") as a:
    with self.assertRaises(m.ControlError):self.c.start()
    a.assert_not_called()
   with self.assertRaises(m.ControlError):self.c.stop()
   self.assertTrue(m.tcp_open(self.cfg["Port"]))
  finally:server.server_close()
 def test_ignore_signal_does_not_false_report_stopped(self):
  self.start("ignore");self.ready();self.c.c["StopTimeoutSeconds"]=.2
  with self.assertRaises(m.ControlError):self.c.stop()
  self.assertIsNotNone(m.process(self.c.load()["pid"]))
 def test_leftover_owned_child_prevents_false_stopped(self):
  self.start("leak");self.ready();self.c.c["StopTimeoutSeconds"]=.2
  with self.assertRaises(m.ControlError):self.c.stop()
  self.assertEqual(self.c.status()["phase"],"resources-outstanding")
 def test_exec_transition_is_reobserved_without_accepting_unknown_command(self):
  self.start("delay");r=self.c.load();good=m.process(r["pid"])
  bad=dict(good);bad["argv"]=["python3","/transient/exec-window"]
  with patch.object(m,"process",side_effect=[bad,good]) as inspect,patch.object(m.time,"sleep"):
   self.assertEqual(self.c.owned(r),good)
   self.assertEqual(inspect.call_count,2)
  self.assertEqual(self.c.stop()["phase"],"stopped")
 def test_unreadable_stat_is_unknown_not_stopped(self):
  with patch.object(m.Path,"read_text",side_effect=PermissionError("probe denied")):
   with self.assertRaises(m.ControlError):m.process(os.getpid())
 def test_unreadable_command_is_unknown_not_stopped(self):
  with patch.object(m.Path,"read_bytes",side_effect=PermissionError("probe denied")):
   with self.assertRaises(m.ControlError):m.process(os.getpid())
 def test_persistent_unknown_identity_never_signals_or_reports_stopped(self):
  self.start();self.ready()
  with patch.object(m,"process",side_effect=m.ProcessUnknown("unreadable")),patch.object(m.time,"sleep"),patch.object(m.os,"kill") as send:
   with self.assertRaises(m.ProcessUnknown):self.c.stop()
   send.assert_not_called()
 def test_confirmed_process_absence_is_stopped(self):
  with patch.object(m.Path,"read_text",side_effect=FileNotFoundError()):
   self.assertIsNone(m.process(os.getpid()))
 def test_descendants_do_not_read_unrelated_commands_or_executables(self):
  values={101:{"token":"parent","ppid":1},102:{"token":"child","ppid":101},103:{"token":"other","ppid":1}}
  with patch.object(m.Path,"iterdir",return_value=[Path("/proc/101"),Path("/proc/102"),Path("/proc/103")]),patch.object(m,"process_stat",side_effect=lambda pid:values[pid]),patch.object(m,"process",side_effect=AssertionError("full identity must not be read")):
   self.assertEqual(m.descendants(101),[{"pid":102,"token":"child"}])
 def test_recorded_child_unknown_cannot_be_reported_closed(self):
  with patch.object(m,"process_stat",side_effect=m.ProcessUnknown("child stat unreadable")):
   with self.assertRaises(m.ProcessUnknown):self.c.resources_open({"observed_children":[{"pid":123,"token":"owned"}]})
 def test_public_gui_hash_includes_filename_before_bytes(self):
  self.start("delay");r=self.c.load()
  expected=hashlib.sha256(self.c.gui.name.encode()+self.c.gui.read_bytes()).hexdigest()
  self.assertEqual(r["gui_source_hash"],expected)
  self.assertNotEqual(expected,hashlib.sha256(self.c.gui.read_bytes()).hexdigest())
 def test_config_paths_and_deadlines_are_validated(self):
  for key,value in [("StateRoot","/tmp/"+("x"*80)),("Port",8020),("EngineBuildTimeoutSeconds",float("inf")),("StopTimeoutSeconds",True),("JobStateRoot",str(self.root/"foreignjobs")),("ScratchRoot","/")]:
   c=dict(self.cfg);c[key]=value
   with self.assertRaises(m.ControlError,msg=key):m.Controller(c)
 def test_native_environment_is_separate_and_explicit(self):
  e=self.c.environment()
  self.assertEqual(e["ZIPVOICE_RUNTIME_BACKEND"],"native-experimental")
  self.assertEqual(e["ZIPVOICE_STATE_ROOT"],self.cfg["StateRoot"])
  self.assertEqual(e["ZIPVOICE_JOB_ROOT"],self.cfg["ScratchRoot"])
  self.assertEqual(e["ZIPVOICE_JOB_STATE_ROOT"],self.cfg["JobStateRoot"])
  self.assertEqual(e["ZIPVOICE_OUTPUT_ROOT"],self.cfg["OutputRoot"])
  self.assertEqual(e["ZIPVOICE_ENGINE_BUILD_TIMEOUT_SECONDS"],"7200")
  self.assertEqual(e["VOICE_JOB_PRUNE_ENABLED"],"0")
if __name__=="__main__":unittest.main(verbosity=2)
