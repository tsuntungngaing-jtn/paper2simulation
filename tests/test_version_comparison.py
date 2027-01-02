"""Ordinary R7 CLI with an expired historical point and synthetic Windows Jobs."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import test_case_revision as fx
from server import case_flow, local_cases as local, science_workflow as wf
from server import version_comparison as vc


def patched_checkout(root, archive):
    with zipfile.ZipFile(archive) as z:
        old={n.removeprefix("paper2simu/"):z.read(n) for n in z.namelist()
             if n=="paper2simu/paper2simu/SKILL.md" or
             (n.startswith(("paper2simu/server/","paper2simu/scripts/")) and n.endswith(".py"))}
    new=dict(old)
    new["server/synthetic_extra.py"]=b"# module added by the fix"
    new["server/version_comparison.py"]+=b"\n# synthetic fix\n"
    for name,data in new.items():
        (root/name).parent.mkdir(parents=True,exist_ok=True)
        (root/name).write_bytes(data)
    (root/"RELEASE_MANIFEST.json").write_text(json.dumps(dict(files=[
        dict(path=n,sha256=hashlib.sha256(data).hexdigest()) for n,data in new.items()])))
    return patch.object(vc,"__file__",str(root/"server/version_comparison.py"))


class Repair(unittest.TestCase):
    def test_enrolled_resume_uses_host_release_and_preserves_original(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            archive=root/"old.zip"
            with zipfile.ZipFile(archive,"w") as z:
                z.writestr("paper2simu/server/version_comparison.py",b"# baseline")
                z.writestr("paper2simu/paper2simu/SKILL.md",b"skill")
                z.writestr("paper2simu/RELEASE_MANIFEST.json",b"{}")
            pin=local.fr._hash(archive)
            with patched_checkout(root,archive):
                with self.assertRaisesRegex(ValueError,"inventory"):
                    vc._version(archive,pin)
                with self.assertRaisesRegex(ValueError,"archive digest"):
                    vc._version(archive,"0"*64,repair={})
                receipt={}
                self.assertEqual(vc._version(archive,pin,repair=receipt),receipt["original_code"])
                self.assertNotEqual(receipt["active_code"],receipt["original_code"])
                extra=root/"server/synthetic_extra.py"
                extra.write_bytes(b"unpublished")
                with self.assertRaisesRegex(ValueError,"manifest"):
                    vc._version(archive,pin,repair={})
                extra.unlink()
                with self.assertRaisesRegex(ValueError,"manifest"):
                    vc._version(archive,pin,repair={})
                extra.write_bytes(b"# module added by the fix")
                (root/"paper2simu/SKILL.md").write_text("other")
                with self.assertRaisesRegex(ValueError,"manifest"):
                    vc._version(archive,pin,repair={})


@unittest.skipUnless(os.name == "nt", "Windows synthetic Job")
class Compare(unittest.TestCase):
    def setUp(self):
        r = self.r = fx.Revisions()
        r.setUp()
        self.addCleanup(r.doCleanups)
        self.fluent=self._testMethodName.startswith("test_numerical_") or self._testMethodName in (
            "test_legacy_sibling","test_fyp_compare","test_fyp_compare_mcp")
        if self.fluent:
            r.f.write(dict(r.f.plan,case_id="P008"))
        r.baseline(not self.fluent)
        external=self._testMethodName.startswith("test_numerical_external_")
        if not external:
            r.adjust(-5)
        self.root = r.f.root
        self.home = self.root / vc.HOME
        (self.home/"authorizations").mkdir(parents=True)
        self.original = dict(r.base)
        self.archive = self.root/"selected.zip"
        source = Path(__file__).resolve().parents[1]
        with zipfile.ZipFile(self.archive,"w") as z:
            for d in ("server","scripts"):
                for p in (source/d).rglob("*.py"):
                    z.write(p,"paper2simu/"+p.relative_to(source).as_posix())
            for name in ("paper2simu/SKILL.md","RELEASE_MANIFEST.json"):
                z.write(source/name,"paper2simu/"+name)
        if os.environ.get("P2S_TEST_ZIP"):
            self.archive.write_bytes(Path(os.environ["P2S_TEST_ZIP"]).read_bytes())
        if external:
            data=tempfile.TemporaryDirectory(dir=os.environ.get("P2S_TEST_SECOND_VOLUME"))
            self.addCleanup(data.cleanup)
            self.prepare("r7-p008",data_root=Path(data.name).resolve(strict=True))
            if os.environ.get("P2S_TEST_SECOND_VOLUME"):
                self.assertNotEqual(self.root.stat().st_dev,self.folder.stat().st_dev)
        else:
            self.prepare("r7-p008")

    def prepare(self,exp,*,data_root=None):
        d = self.folder = (self.home if data_root is None else data_root/vc.HOME)/exp
        d.mkdir(parents=True)
        self.task = d/"science.json"
        self.plan = d/"plan.json"
        self.auth = self.home/"authorizations"/(exp+".json")
        (d/"paper.txt").write_text("Synthetic P008 drawing and table")
        asset = self.asset = d/("new.cas.h5" if self.fluent else "recipe.java")
        asset.write_bytes(b"fresh paper build "+exp.encode())
        self.locators=self._testMethodName.endswith(("_initial_limit_locators","_reviewed_locators"))
        if self.locators:
            from test_fluent_settings import THREADS,write_settings_case
            write_settings_case(asset,THREADS,0)
        key = dict(paper="paper",case_id="P008",operation_id="p008")
        plan = dict(key,experiment_id=exp,recipe=asset.name,origin="NEW_FROM_PAPER",
                    case_sha256=local.fr._hash(asset),root="fixture-root")
        if self.fluent:
            plan=dict({**self.r.f.plan,**key},experiment_id=exp,origin="NEW_FROM_PAPER",
                      case_sha256=local.fr._hash(asset))
        self.plan.write_text(json.dumps(plan))
        metric = dict(mean_temperature_K=dict(reference=300,definition="mean",unit="K",source="T1"))
        if self.fluent:
            metric["bulk"]=metric.pop("mean_temperature_K")
        ref = dict(round_id="R7",authorization_ref="explicit synthetic comparison only",
                   built_sha256=local.fr._hash(asset),paper_sha256=local.fr._hash(d/"paper.txt"),
                   version_sha256=local.fr._hash(self.archive))
        grant = dict(ref,authorized=True,independent_version_experiment=True,experiment_id=exp,
                     cases=[key],pair_key=["paper","p008"],metrics_sha256=wf.digest(metric),
                     parent=vc._parent_key(self.original))
        selection="../authorizations/"+self.auth.name
        if data_root is not None:
            grant["experiment_root"]=str(d)
            selection=str(self.auth)
        self.auth.write_text(json.dumps(grant))
        doc = dict(key,plan="plan.json",paper_file="paper.txt",metrics=metric,
                   round_evidence=dict(ref,case_source="p1",metrics_source="T1",
                                       package=str(self.archive),selection=selection),
                   inputs=dict(x=dict(options=[dict(kind="reported",value=1,source="p1")])),
                   model=dict(required=["wall"],built=dict(wall="new")),physics=dict(wall="flux"))
        self.task.write_text(json.dumps(doc))

    def cli(self):
        output=subprocess.run([sys.executable,"-I","-B","-X","utf8",
            str(fx.fixtures.ROOT/"scripts/case_flow.py"),"compare",str(self.task)],
            capture_output=True,text=True,encoding="utf8",timeout=15)
        return output.returncode,json.loads(output.stdout)

    def start(self):
        with patch.object(local,"command",return_value=self.r.cmd) as launch:
            result=case_flow.run("compare",self.task,True)
            self.assertEqual(result["state"],"CLOSED",result)
            self.assertEqual(result["new_submissions"],1)
            self.assertEqual(result["deadline_ns"]-result["first_submit_ns"],local.FOUR_HOURS_NS)
            self.assertGreater(result["first_submit_ns"],self.original["deadline_ns"])
            launch.assert_called_once()
        return result

    def test_cli(self):
        code,receipt=self.cli()
        self.assertEqual(code,0,receipt)
        self.assertIsNone(receipt["first_submit_ns"])
        self.assertFalse(vc._ledger(self.folder).exists())
        self.assertEqual(case_flow.run("revise",self.r.task,True)["state"],"EXPIRED")
        with self.assertRaises(ValueError):
            case_flow.run("new",self.r.task)
        with self.assertRaises(ValueError):
            local.run(self.plan)
        first=self.start()
        self.assertEqual(case_flow.run("resume",self.task)["deadline_ns"],first["deadline_ns"])
        code,receipt=self.cli()
        self.assertEqual(receipt["state"],"REPLAY")
        self.assertEqual(receipt["new_submissions"],0)
        self.assertEqual(receipt["deadline_ns"],first["deadline_ns"])
        with sqlite3.connect(self.r.db) as db:
            self.assertEqual(json.loads(db.execute("select data from cases").fetchone()[0]),self.original)
        self.prepare("new-label")
        with self.assertRaisesRegex(ValueError,"duplicate"):
            case_flow.run("compare",self.task,True)

    def frozen(self):
        doc=wf.read(self.task)
        manifest=self.folder/"fyp.json"
        case=dict(case_id=doc["case_id"],operation_id=doc["operation_id"],
                  reference=dict(case_id=doc["case_id"],source="fixture",
                                 metrics_sha256=wf.digest(doc["metrics"])))
        manifest.write_text(json.dumps(dict(paper=doc["paper"],cases={self.task.name:case})))
        return manifest

    def test_fyp_compare(self):
        import contextlib, io
        from server import fyp
        self.frozen()
        def execute():
            buf=io.StringIO()
            with contextlib.redirect_stdout(buf):
                code=case_flow.main(["compare",str(self.task),"--execute"])
            return code,json.loads(buf.getvalue())
        with patch.object(local,"command",return_value=self.r.cmd) as launch:
            self.assertEqual(self.cli()[1]["state"],"COMPARISON_READY")
            with self.assertRaisesRegex(ValueError,"require compare"):
                fyp.dispatch(case_flow.run,"new",self.task,True,None)
            grant=wf.read(self.auth)
            self.auth.write_text(json.dumps(dict(grant,authorized=False)))
            self.assertEqual(execute()[0],2)
            launch.assert_not_called()
            self.assertFalse(vc._ledger(self.folder).exists())
            self.auth.write_text(json.dumps(grant))
            code,out=execute()
            self.assertNotEqual(code,2,out)
            self.assertEqual(out["native"]["new_submissions"],1)
            self.assertEqual(out["native"]["state"],"CLOSED")
            self.assertEqual(out["case"]["deadline_ns"]-out["case"]["first_submit_ns"],local.FOUR_HOURS_NS)
            code,replay=execute()
            if out["case"]["complete"]:
                self.assertIn("no resubmission",replay["error"])
            else:
                self.assertEqual(replay["native"]["new_submissions"],0,replay)
                self.assertEqual(replay["case"]["deadline_ns"],out["case"]["deadline_ns"])
            launch.assert_called_once()

    def test_failed_save_checkpoint(self):
        self.failed_checkpoint(False)

    def test_legacy_mesh_reader_recovery(self):
        self.failed_checkpoint(True)

    def failed_checkpoint(self,retry):
        """Real Windows ownership/guard + comparison replay, synthetic JVMs only."""
        import asyncio, contextlib, io, time
        from server import managed_workflow as m, comsol_checkpoint as cp
        file=self.root/"host.json"
        self.frozen()
        child=fx.fixtures.COMSOL.replace("w.worker('solve')",
            "with patch('server.managed_job.compile_reader'):\n        w.worker('independent')")
        java=fx.fixtures.JAVA.split('pathlib.Path("edited.mph")')[0]+"""
pathlib.Path("solved-before-results.mph").write_bytes(b"synthetic checkpoint")
print("java.io.IOException: saved result differs: mesh_element_count",file=sys.stderr)
sys.exit(1)
"""
        cmd=[sys.executable,"-I","-B","-c",child,str(fx.fixtures.ROOT),java]
        with (patch.object(m.standalone,"discover",return_value=self.root),
              patch.object(m.standalone,"version",return_value=(6,3,0,290)),
              patch.object(m.standalone,"observe",return_value=dict(processes=[],load=1,freeKiB=10**8)),
              patch.object(m,"boot_marker",return_value=dict(record=1,started_ns=1)),
              patch.object(local,"command",return_value=cmd) as launch):
            wf.run(self.task,False,True)
            key=m.prepare(self.task,file)
            service=m.Service(file,key)
            self.addCleanup(service.disconnect)
            api=m.create(service)
            def drive():
                asyncio.run(api.call_tool("workflow_run",dict(operation_id="p008",enrollment_sha256=key)))
                return service.future.result(timeout=20)
            first=drive()
            self.assertEqual(first["state"],"HOLD_RECONCILE",first)
            row,=m.campaign.ledger_rows(self.task)
            self.assertEqual(row["state"],"FAILED",row)
            folder=Path(row["ready"]["folder"])
            receipt={k:row[k] for k in ("operation_id","paper","case_id","job_root_pid","job_created",
                "state","terminal_sha256","first_submit_ns","deadline_ns","input_sha256","failed_checkpoint",
                "returned","exit_code","submissions","active_at_close","finished_ns")}
            receipt.update(task_sha256=m.sha(self.task),experiment_id=self.folder.name,
                fyp_sha256=m.sha(self.folder/"fyp.json"),metrics_sha256=wf.digest(wf.read(self.task)["metrics"]),
                native_sha256={"native.log":m.sha(folder/"native.log")},
                actual_model_files_sha256=[dict(file=n,sha256=m.sha(folder/n)) for n in (cp.BEFORE,cp.AFTER)])
            proof=self.root/"evidence.json"
            def read():
                proof.write_text(json.dumps(receipt))
                out=io.StringIO()
                with patch.object(sys,"argv",["checkpoint",str(proof),m.sha(proof)]),contextlib.redirect_stdout(out):
                    cp.main()
                return json.loads(out.getvalue())
            # Exercise the actual worker and JVM membership handshake with a stand-in executable.
            program="""import sys,os,pathlib,json,time
from pathlib import Path
Path('reader.json').write_text(json.dumps(dict(pid=os.getpid())))
while not Path('member.json').exists():time.sleep(.01)
for name in ['checkpoint.tsv','saved.tsv']:
    Path(name).write_text(sys.argv[1])
"""
            facts=dict(solver="sol1",component="c",geometry="g",mesh="mesh",dofs=7,vector="a",
                       coordinates="b",quality="volcircum",connectivity_tet="c",entities_tet="{1=3}")
            values="".join(f"fact.{k}\t{v}\n" for k,v in facts.items())
            values+="volume.mesh_cells_tet\t3\n"
            for name in ("recipe","volume"):
                values+=f"{name}.mesh_element_count\t3\n{name}.mesh_min_quality\t0.5\n"
            values+="recipe.heat_W\t2.0\n"
            mock=[sys.executable,"-I","-B","-c","import subprocess,sys;sys.exit(subprocess.call(sys.argv[1:]))",
                  sys.executable,"-I","-B","-c",program,values]
            with (tempfile.TemporaryDirectory() as d,patched_checkout(Path(d),self.archive),
                  patch.dict(os.environ,P2S_ENROLLMENT=str(file),P2S_ENROLLMENT_SHA256=key),
                  patch.object(cp,"command",return_value=mock) as reader):
                receipt["job_created"]+=1
                with self.assertRaisesRegex(ValueError,"different failed"):
                    read()
                receipt["job_created"]=row["job_created"]
                pair=receipt["actual_model_files_sha256"]
                saved=pair[1]["sha256"]
                pair[1]["sha256"]="b"*64
                with self.assertRaisesRegex(ValueError,"unbound model"):
                    read()
                pair[1]["sha256"]=saved
                reader.assert_not_called()
                if retry:
                    import hashlib
                    old=b"mock legacy mesh implementation"
                    self.enterContext(patch.object(cp,"LEGACY_MESH_SOURCE",hashlib.sha256(old).hexdigest()))
                    fail=program.split("for name in")[0]+"""
Path("source").mkdir()
Path("source/NativeComsol.java").write_bytes(b"mock legacy mesh implementation")
Path("reader.log").write_bytes(b"ModelDb.mesh(x) ModelNodeDb.mesh(x)")
sys.exit(1)
"""
                    reader.return_value=[*mock[:-2],fail,values]
                    with self.assertRaisesRegex(ValueError,"unconfirmed checkpoint reader"):
                        read()
                    prior=folder.parent/"checkpoint-read"
                    terminal=(prior/"terminal.json").read_bytes()
                    log=prior/"reader.log"
                    raw=log.read_bytes()
                    log.write_bytes(b"unrelated failure")
                    with self.assertRaisesRegex(ValueError,"legacy mesh"):
                        read()
                    log.write_bytes(raw)
                    with patch.object(cp,"LEGACY_MESH_SOURCE","0"*64):
                        with self.assertRaisesRegex(ValueError,"legacy mesh"):
                            read()
                    reader.assert_called_once()
                    reader.return_value=mock
                result=read()
                if retry:
                    self.assertEqual((prior/"terminal.json").read_bytes(),terminal)
                    self.assertEqual(result["previous_terminal_sha256"],m.sha(prior/"terminal.json"))
                    self.assertEqual(result["previous_log_sha256"],m.sha(log))
                    self.assertEqual(result["deadline_ns"],row["deadline_ns"])
                    self.assertEqual(Path(result["folder"]),prior.parent/"checkpoint-read-mesh")
                    self.assertNotEqual(result["previous_source_sha256"],result["mesh_source_sha256"])
                    log.write_bytes(raw+b"changed")
                    with self.assertRaisesRegex(ValueError,"unconfirmed checkpoint reader"):
                        read()
                    log.write_bytes(raw)
                self.assertEqual(result["checkpoint_read"],"MATCHED_READS_ONLY")
                self.assertFalse(result["retry_authorized"])
                self.assertEqual(result["score"],"NOT_RUN")
                self.assertEqual(read(),result)
                self.assertEqual(reader.call_count,1+int(retry))
                self.assertEqual(drive()["state"],"HOLD_RECONCILE")
                self.assertEqual(m.campaign.ledger_rows(self.task),[row])
                changed=Path(result["folder"])/"saved.tsv"
                changed.write_text(values.replace("heat_W\t2.0","heat_W\t3.0"))
                with self.assertRaisesRegex(ValueError,"changed checkpoint read"):
                    read()
                with patch.object(time,"time_ns",return_value=row["deadline_ns"]+1):
                    with self.assertRaisesRegex(ValueError,"expired"):
                        read()
                    end=drive()
                    self.assertEqual(end["state"],"EXPIRED_UNMET",end)
                    self.assertFalse(end["case"]["physical_pass"])
                self.assertEqual(reader.call_count,1+int(retry))
                launch.assert_called_once()

    def test_fyp_compare_mcp(self):
        self.managed_comparison(False)

    def test_numerical_mcp(self):
        self.managed_comparison(True)

    def test_numerical_veto(self):
        self.managed_comparison("veto")

    def test_numerical_no_axis(self):
        self.managed_comparison("no-axis")

    def test_numerical_budget(self):
        self.managed_comparison("budget")

    def test_numerical_diagnostic(self):
        self.diagnostic_review(False)

    def test_numerical_pending_diagnostic_resumes_review_only(self):
        self.diagnostic_review(True)

    def test_numerical_saved_faces_replay_and_expiry(self):
        self.diagnostic_review(False,faces=True)

    def diagnostic_review(self,resume,*,faces=False):
        from server import research_agent
        calls=[]
        def research(packet,until,**kw):
            calls.append(packet["role"])
            if "options" in packet:
                asset,=packet["options"]
                if packet["role"]=="review":
                    return dict(asset=asset,decision="ACCEPT",reason="independent grid contrast")
            else:
                evidence=packet["diagnosis"]
                asset,=evidence["untried"]
                self.assertTrue(evidence["untried"][asset]["diagnostic_only"])
                self.assertFalse(evidence["untried"][asset]["eligible_for_review"])
                self.assertFalse(evidence["execution_authorized"])
                self.assertEqual([t["actual_iterations"] for t in evidence["trials"]],[3,3])
                if faces and len(calls)>4:
                    fields=evidence["saved_fields"]
                    self.assertIn("momentum",{c["axis"] for c in evidence["checks"]})
                    self.assertFalse(any(c["action"]=="missing local condition or branch: forward_flux"
                                         for c in evidence["checks"]))
                    for index,(job,trial) in enumerate(zip(fields["jobs"],evidence["trials"],strict=True)):
                        self.assertEqual(job["asset"],trial["asset"])
                        self.assertEqual(job["terminal_sha256"],trial["binding"]["terminal"])
                        for name,value in (("forward_flux",5.+index),("reverse_flux",1.)):
                            measure=job["observations"][name]
                            self.assertEqual((measure["unit"],measure["by_zone"]["feed"]),("kg/s",value))
                        self.assertEqual(job["observations"]["geometry"]["by_zone"]["feed"],1.5*(index+1))
            answer=dict(asset=asset,hypothesis="gradient",alternative="conductivity",
                        prediction="lower peak",falsifier="peak rises",
                        evidence="synthetic heated slab",next_check="read wall gradient")
            if "diagnosis" in packet:
                answer["reason"]="resolve input source before changing material"
                if resume and packet["role"]=="review" and calls.count("review")==2:
                    answer["reason"]="x"*1801
            return answer
        with patch.object(research_agent,"consult",research):
            self.managed_comparison("saved-faces" if faces else "diagnostic",resume=resume)
        self.assertEqual(calls,["propose","review"]*(3 if faces else 2)+(["review"] if resume else []))

    def test_numerical_omitted_plan(self):
        self.managed_comparison("omitted")

    def test_numerical_counter_repaired_by_independent_reader(self):
        self.managed_comparison("no-axis",counter="measured")

    def test_numerical_counter_still_missing_expires_unmet(self):
        self.managed_comparison("no-axis",counter="missing")

    def test_numerical_counter_disagrees_with_native_stream(self):
        self.managed_comparison("no-axis",counter="mismatch")

    def test_numerical_counter_expired_before_reconnect(self):
        self.managed_comparison("no-axis",counter="expired")

    def test_numerical_counter_clock_exhausted_before_resume(self):
        self.managed_comparison("no-axis",counter="suspended")

    def test_numerical_counter_recovery_resumes_eligible_revision(self):
        self.managed_comparison(True,counter="continue")

    def test_numerical_external_expiry(self):
        self.managed_comparison("no-axis",counter="missing")

    def test_numerical_external_iteration_limit(self):
        self.managed_comparison("stream-limit")

    def test_numerical_external_limit_then_solver(self):
        self.managed_comparison("stream-limit",resume=True)

    def test_numerical_external_limit_expired_before_upgrade(self):
        self.managed_comparison("stream-limit",expired_first=True)

    def test_numerical_external_initial_limit(self):
        self.initial_limit("ACCEPT")

    def test_numerical_external_initial_limit_locators(self):
        self.initial_limit("ACCEPT")

    def test_numerical_external_initial_limit_reviewed_locators(self):
        self.initial_limit("ACCEPT")

    def test_numerical_external_initial_limit_mixed(self):
        self.initial_limit("ACCEPT",mixed=True)

    def test_numerical_external_initial_limit_veto(self):
        self.initial_limit("VETO")

    def test_numerical_external_initial_limit_late_review(self):
        self.initial_limit("LATE")

    def test_numerical_external_initial_limit_expired(self):
        self.initial_limit("EXPIRED")

    def initial_limit(self,decision,*,mixed=False):
        calls=[]
        def consult(packet,until,**kw):
            design=dict(hypothesis="iteration instability",alternative="underresolved gradient",
                        prediction="reach native convergence",falsifier="limit reached again",
                        evidence="synthetic solver series",next_check="check native termination")
            if "options" not in packet:
                answer=dict(design,asset="NONE",reason="no measured parent contrast")
                return {k:answer[k] for k in kw["schema"]["required"]}
            calls.append(packet["role"])
            parent,*later=packet["attempts"]
            self.assertEqual((parent["decision"],parent["termination"],parent["actual_iterations"]),
                             ("INVALID","LIMIT_UNCONFIRMED",1000))
            self.assertIsNone(parent["measurement"])
            self.assertIsNone(parent["selected"])
            if mixed:
                axis=("solver","wall_mesh","local_mesh")[len(later)]
                asset,=[h for h,v in packet["options"].items() if v["experiment"]["axis"]==axis]
                if len(later)==2:
                    self.assertEqual(later[0]["decision"],"INVALID")
                    self.assertIsNone(later[0]["measurement"])
                    self.assertEqual(later[1]["decision"],"VERIFY")
                    self.assertEqual(later[1]["actual_iterations"],201)
                    self.assertEqual(later[1]["measurement"]["bulk"],116.2)
                    self.assertNotIn("parent_check",packet["options"][asset])
                    self.assertNotIn("accuracy/bulk/slot",packet["checks"])
            else:
                asset,=packet["options"]
            if packet["role"]=="review":
                if decision=="LATE":
                    raise TimeoutError("synthetic review timeout")
                return dict(asset=asset,decision=decision,reason="synthetic independent decision")
            return dict(design,asset=asset)
        with patch("server.research_agent.consult",consult):
            self.managed_comparison("mixed-limit" if mixed else "initial-limit",
                                    resume=decision=="ACCEPT",expired_first=decision=="EXPIRED")
        if decision=="LATE":
            self.assertTrue(calls and calls==["propose","review"]*calls.count("review"))
        else:
            self.assertEqual(calls,[] if decision=="EXPIRED" else ["propose","review"]*(3 if mixed else 1))

    def test_numerical_external_experiment(self):
        from scripts import managed_queue
        from server import campaign, recovery
        parent=Path(self.original["folder"])
        self.assertEqual(parent.parent,self.root/".paper2simu-local")
        self.assertNotEqual(self.folder.parent,self.home)
        sealed=[self.r.db,parent/"terminal-c2.json",self.archive,*(parent/n for n in self.original["saved"])]
        before={p:local.fr._hash(p) for p in sealed}
        self.assertFalse(vc._ledger(self.folder).exists())
        with self.assertRaisesRegex(ValueError,"enrolled comparison"):
            case_flow.run("compare",self.task,True)
        self.assertFalse(vc._ledger(self.folder).exists())
        result=self.managed_comparison(True,counter="continue")
        profile=self.root/"host.json"
        cfg=wf.read(profile)
        managed_queue.comparison_closed(profile,local.fr._hash(profile),cfg["operation_id"],result)
        plan,=local.selected(self.plan)
        record,=vc._records(self.home,plan)
        self.assertEqual(record["experiment_root"],cfg["root"])
        self.assertEqual(Path(cfg["root"]),self.folder)
        self.assertEqual(record["location"],cfg["comparison_location"])
        self.assertEqual(record["snapshot"]["selection_sha256"],wf.digest(wf.read(self.auth)))
        self.assertEqual(record["parent"],vc._parent_key(self.original))
        self.assertTrue((self.r.db.parent/"pair-locks"/(vc._pair(plan)+".sqlite")).is_file())
        self.assertFalse((self.home/self.folder.name).exists())
        self.assertFalse((self.folder.parent/"registry").exists())
        self.assertTrue((self.folder/".fyp.sqlite3").is_file())
        base,child=campaign.ledger_rows(self.task)
        self.assertGreater(base["first_submit_ns"],self.original["finished_ns"])
        self.assertEqual(base["deadline_ns"]-base["first_submit_ns"],local.FOUR_HOURS_NS)
        self.assertTrue((Path(base["folder"])/"counter-reopen"/"terminal.json").is_file())
        used=vc._others(self.home,plan,None)
        for row in (base,child):
            folder=Path(row["folder"])
            self.assertEqual(folder.parent,self.folder/".paper2simu-local")
            self.assertIn(row["input_sha256"],used)
            self.assertEqual(row["guard"]["receipt"]["reason"],"DISARMED")
            self.assertEqual(row["active_at_close"],0)
            self.assertEqual(row["saved"],{n:local.fr._hash(folder/n) for n in row["saved"]})
            (checkpoint,receipt),=recovery.sealed(folder)
            self.assertEqual(checkpoint.parent,folder/"checkpoints")
            self.assertEqual(receipt["step"],160)
            self.assertEqual(receipt["binding"]["deadline_ns"],base["deadline_ns"])
        self.assertEqual(before,{p:local.fr._hash(p) for p in sealed})
        with patch.object(vc,"_location",side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                managed_queue.comparison_closed(profile,local.fr._hash(profile),cfg["operation_id"],result)
        self.prepare("second-label")
        with self.assertRaisesRegex(ValueError,"duplicate"):
            case_flow.run("compare",self.task,False)

    def counter_reconnect(self,scenario,script,file,key,args,launch,first):
        import asyncio, threading
        from server import fluent_reopen, managed_workflow as m
        base,=m.campaign.ledger_rows(self.task)
        self.assertEqual(base["state"],"CLOSED")
        self.assertEqual(base["returned"]["telemetry"]["residual_rows"],316)
        self.assertEqual(base["readback"]["iteration_evidence"],"UNKNOWN")
        self.assertFalse(first.get("scientific_pass"))
        self.assertFalse(first.get("case",{}).get("verification"))
        if scenario=="continue":
            self.assertEqual(first["state"],"HOLD_RECONCILE")
            self.assertIn("unknown reopen count",str(first))
        else:
            self.assertEqual(first["control"]["step"],"REOPEN_COUNTER")
        folder=Path(base["folder"])
        supplement=folder/"counter-reopen"
        original={n:local.fr._hash(folder/n) for n in (*base["saved"],"readback.json","terminal-c2.json")}
        self.assertFalse(supplement.exists())
        # A second real Python process inside the synthetic Job runs the actual
        # read-only worker. Only PyFluent is mocked in this child.
        wrapper=[sys.executable,"-I","-B","-c",
                 "import sys,subprocess;sys.exit(subprocess.call(sys.argv[1:]))",
                 sys.executable,"-I","-B","-c",script,str(fx.fixtures.ROOT),"counter-reopen"]
        entered,release=threading.Event(),threading.Event()
        def command():
            entered.set()
            if scenario=="measured" and not release.wait(15):
                raise RuntimeError("test did not release synthetic reader")
            return wrapper
        with (tempfile.TemporaryDirectory() as d, patched_checkout(Path(d),self.archive),
              patch.object(m.standalone,"observe",return_value={"processes":[]}) as host,
              patch.object(fluent_reopen,"command",side_effect=command) as readers):
            def connect(*,concurrent=False,drift=False):
                service=m.Service(file,key)
                self.addCleanup(service.disconnect)
                api=m.create(service)
                before=readers.call_count
                status=asyncio.run(api.call_tool("workflow_status",args))
                self.assertEqual(readers.call_count,before)
                if drift:
                    self.assertIn("HOLD_RECONCILE",str(status))
                asyncio.run(api.call_tool("workflow_run",args))
                if concurrent:
                    try:
                        service.future.add_done_callback(lambda _:entered.set())
                        self.assertTrue(entered.wait(15))
                        if service.future.done():
                            self.fail(str(service.future.result())[:900])
                        self.assertIn("IN_PROGRESS",str(asyncio.run(api.call_tool("workflow_run",args))))
                        other=m.Service(file,key)
                        self.addCleanup(other.disconnect)
                        asyncio.run(m.create(other).call_tool("workflow_run",args))
                        self.assertIn("allocation occupied",other.future.result(timeout=10)["reason"])
                    finally:
                        release.set()
                out=service.future.result(timeout=45)
                service.disconnect()
                return out
            def reject_drift(name):
                path=folder/name
                data=path.read_bytes()
                try:
                    path.write_bytes(b"wrong archived asset")
                    self.assertEqual(connect(drift=True)["state"],"HOLD_RECONCILE")
                finally:
                    path.write_bytes(data)
            def expire():
                with patch("time.time_ns",return_value=base["deadline_ns"]+1):
                    expired=connect()
                    if self.folder.parent!=self.home:
                        from scripts import managed_queue
                        managed_queue.comparison_closed(file,key,args["operation_id"],expired)
                self.assertEqual(expired["state"],"EXPIRED_UNMET",str(expired)[:900])
                self.assertTrue(expired["case_complete"])
                self.assertFalse(expired["scientific_pass"])
                self.assertEqual(expired["case"]["deadline_ns"],base["deadline_ns"])
            if scenario=="expired":
                expire()
                readers.assert_not_called()
                launch.assert_called_once()
                self.assertFalse(supplement.exists())
                self.assertEqual([base],m.campaign.ledger_rows(self.task))
                return
            if scenario=="suspended":
                from server import case_revision
                with patch.object(case_revision,"RemainingWatch",side_effect=TimeoutError("original clock expired")):
                    self.assertEqual(connect()["state"],"HOLD_RECONCILE")
                self.assertFalse((supplement/"readback.json").exists())
                self.assertEqual(wf.read(supplement/"suspended.json")["active_at_close"],0)
                expire()
                readers.assert_called_once()
                launch.assert_called_once()
                return
            if scenario=="measured":
                reject_drift("result.cas.h5")
                host.return_value={"processes":[{"ProcessId":123,"Name":"fluent.exe"}]}
                busy=connect()
                self.assertIn("SIMULATION_BUSY",str(busy))
                host.return_value={"processes":[]}
                self.assertFalse(supplement.exists())
                readers.assert_not_called()
            result=connect(concurrent=scenario=="measured")
            self.assertEqual(readers.call_count,1,str(result)[:900])
            case=result["case"]
            self.assertEqual(case["comparison_repair"]["original_archive"],local.fr._hash(self.archive))
            self.assertEqual(case["owner"],key)
            for k in ("first_submit_ns","deadline_ns"):
                self.assertEqual(case[k],base[k])
            fresh=wf.read(supplement/"readback.json")
            expected={"missing":None,"mismatch":317}.get(scenario,316)
            self.assertEqual([fresh["iterations_before"],fresh["iterations_after"]],[expected]*2)
            proof=result["observation"]["counter_reopen"]
            self.assertEqual(proof["terminal_sha256"],local.fr._hash(supplement/"terminal.json"))
            self.assertEqual(proof["state"],"MEASURED_ZERO" if expected==316 else "UNVERIFIED")
            self.assertEqual(proof["reason"],{"missing":"UNKNOWN_REOPEN_COUNT","mismatch":"REOPEN_COUNT_MISMATCH"}.get(scenario))
            if scenario=="continue":
                self.assertEqual(result["state"],"CONDITIONAL_PASS",str(result)[:900])
                self.assertEqual([r["decision"] for r in case["rounds"]],["REVERT","KEEP"])
                self.assertTrue(connect()["case_complete"])
                readers.assert_called_once()
                self.assertEqual(launch.call_count,2)
                prior,child=m.campaign.ledger_rows(self.task)
                self.assertEqual(prior,base)
                self.assertEqual(child["deadline_ns"],base["deadline_ns"])
                self.assertEqual(child["readback"]["iteration_evidence"],"MEASURED_ZERO")
                return result
            self.assertFalse(case["complete"] or result["scientific_pass"])
            if scenario=="measured":
                self.assertEqual(case["verification"]["paper_scores"]["bulk"]["status"],"PASS")
                self.assertEqual(result["native"]["state"],"DIAGNOSE_ONLY")
                reject_drift("result.dat.h5")
                reject_drift("counter-reopen/readback.json")
                reject_drift("counter-reopen/terminal.json")
            else:
                self.assertEqual(result["state"],"BLOCKED_REDIAGNOSE")
                self.assertFalse(case.get("verification"))
            replay=connect()
            self.assertFalse(replay.get("scientific_pass") or replay.get("case_complete"))
            if scenario=="missing":
                moved=folder/"missing-counter-evidence"
                self.assertTrue(supplement.resolve().is_relative_to(self.folder))
                self.assertTrue(moved.resolve().is_relative_to(self.folder))
                supplement.rename(moved)
                try:
                    unavailable=connect()
                    self.assertEqual(unavailable["state"],"HOLD_RECONCILE")
                    self.assertFalse(unavailable.get("scientific_pass"))
                    self.assertFalse(supplement.exists())
                finally:
                    moved.rename(supplement)
                expire()
            readers.assert_called_once()
        launch.assert_called_once()
        self.assertEqual([base],m.campaign.ledger_rows(self.task))
        self.assertEqual(original,{n:local.fr._hash(folder/n) for n in original})

    def managed_comparison(self,verify,*,resume=False,counter=None,expired_first=False):
        import asyncio
        from server import managed_workflow as m, study_stop, fluent_reopen
        from test_improve_case import Loop
        # A timed-out observer can leave its worker running past the inner
        # mocks. Keep vendor commands disabled until all services disconnect.
        for module in (local, fluent_reopen):
            guard=patch.object(module,"command",side_effect=AssertionError("synthetic worker only"))
            guard.start()
            self.addCleanup(guard.stop)
        t=Loop()
        t.setUp()
        self.addCleanup(t.doCleanups)
        doc=wf.read(self.task)
        for key in ("inputs","metrics","diagnosis","revision","improvement"):
            doc[key]=t.doc[key]
        doc["metrics"]["bulk"]=doc["metrics"].pop("mean_temperature_K")
        doc["improvement"]["trial_policy"]="response-v1"
        doc["ordinary_recovery"]=True
        doc["revision"]["stop_receipt"]="stop-drill/stop.json"
        pool=doc["improvement"]["prepared"]=[]
        mixed=verify=="mixed-limit"
        for index,point in enumerate((0.2,0.8,0.6) if mixed else (0.2,0.8)):
            candidate=self.folder/f"candidate{index}.cas.h5"
            candidate.write_bytes((b"new",b"other",b"slot")[index])
            if self.locators:
                from test_fluent_settings import THREADS,write_settings_case
                write_settings_case(candidate,THREADS,index+1)
            pool.append(dict(point={"r":point},case=candidate.name,sha256=local.fr._hash(candidate),
                             source="fixture",origin="NEW_FROM_PAPER",parent_sha256=local.fr._hash(self.asset)))
        if verify:
            from test_numerical_verification import slab
            cfg=doc["improvement"]
            cfg["corrections"]=[dict({k:v for k,v in c.items() if k!="point"},domain="numerics")
                                for c in reversed(cfg.pop("prepared"))]
            p=doc["numerical_verification"]=slab(local.fr._hash(self.asset),*[c["sha256"] for c in pool])
            self.plan.write_text(json.dumps(dict(wf.read(self.plan),reports=["bulk",*p["signals"]])))
            p["experiments"]={c["sha256"]:dict(hypothesis="coarse grid",alternative="wall report",
                prediction="signed residual falls",falsifier="residual unchanged or larger",
                review="synthetic review",source="synthetic grid study",axis="space",veto=i!=0,addresses="balance/power")
                for i,c in enumerate(pool)}
            if verify=="veto":
                p["veto"]=True
            if verify=="initial-limit" or mixed:
                cfg.update(research_agent=True,max_revisions="until_deadline")
                stamp=pool[0]["sha256"]
                parent=pool[0]["parent_sha256"]
                p["builds"][stamp]["mesh"]=p["builds"][parent]["mesh"]
                p["experiments"][stamp].update(axis="solver",qoi="bulk",addresses="accuracy/bulk/iteration",
                    hypothesis="iteration instability",alternative="spatial error",source="solver sensitivity",
                    prediction="native convergence",falsifier="limit reached again")
                p["accuracy"]["bulk"]["iteration"]=dict(axis="solver",series=[parent,stamp],definition="mean")
                if self.locators:
                    for label,h in (("parent",parent),("solver",stamp)):
                        path=self.folder/label/"settings.json"
                        path.parent.mkdir()
                        path.write_text(json.dumps(dict(case_sha=h,boundaries=dict(velocity_inlet=dict(
                            feed=dict(thermal=dict(temperature=dict(option="value",value=90))))))))
                        build=p["builds"][h]
                        build["discretization"]=dict(native=h,setup_digest=local.fr._hash(path))
                        build["settings"]["cold"]["locator"]=label+"/settings.json boundaries.velocity_inlet.feed.thermal.temperature"
                    if self._testMethodName.endswith("_reviewed_locators"):
                        from test_fluent_settings import frozen_review
                        frozen_review(self.folder,doc,dict(parent=parent,solver=stamp),legacy=True)
                if mixed:
                    from test_numerical_verification import criterion
                    p["equations"].append("momentum")
                    p["accuracy"]["bulk"]={}
                    for item,label,axis in zip(pool,("damping","wall","slot"),("solver","wall_mesh","local_mesh"),strict=True):
                        h=item["sha256"]
                        address="accuracy/bulk/"+label
                        p["experiments"][h].update(axis=axis,qoi="bulk",addresses=address,veto=False,
                            source="synthetic temperature relaxation" if label=="damping" else "synthetic "+label+" grid")
                        p["accuracy"]["bulk"][label]=criterion(address,"K",.05,method="sensitivity",
                            definition="mean",window="steady",axis=axis,series=[parent,h])
            if verify=="stream-limit":
                p["balances"]["power"].pop("budget")
                cfg["max_revisions"]="until_deadline"
                if resume:
                    cfg["corrections"].reverse()
                    p["experiments"][pool[1]["sha256"]].update(veto=False,axis="solver",
                        hypothesis="iteration error",alternative="flux integration error",
                        source="independent solver sensitivity",prediction="power imbalance falls",
                        falsifier="power imbalance persists")
            if verify in ("diagnostic","saved-faces"):
                if verify=="saved-faces":
                    from test_numerical_verification import criterion
                    p["equations"].append("momentum")
                    p["required_observations"]=["forward_flux","reverse_flux","profile"]
                    p["signals"]["spread"]=dict(source="fluent_saved_face",expression="profile",
                        window="steady",selection="feed",normal="inward",unit="m/s")
                    p["conditions"]["profile"]=criterion("condition/profile","m/s",0,
                        role="realization",observed="spread",paper=0)
                    p["conditions"]["profile"].pop("budget")
                cfg.update(research_agent=True,max_revisions="until_deadline")
                p["conditions"]["cold"].pop("budget")
                cfg["corrections"][0]["domain"]="material"
                p["experiments"][pool[1]["sha256"]].update(veto=False,domain="material",
                    axis="material",qoi="bulk",addresses="condition/conductivity")
            if verify=="no-axis":
                cfg["max_revisions"]=0
            if verify=="omitted":
                doc.pop("numerical_verification")
                doc["trial_policy"]="response-v1"
            if verify=="budget":
                cfg["trial_costs"]={c["sha256"]:dict(elapsed_s=14400,source="synthetic cost",
                    prediction="recover signed balance",falsifier="residual unchanged") for c in pool}
        self.task.write_text(json.dumps(doc))
        self.auth.write_text(json.dumps(dict(wf.read(self.auth),metrics_sha256=wf.digest(doc["metrics"]))))
        if self._testMethodName!="test_fyp_compare_mcp":
            self.frozen()
        def drill(path):
            base,=local.run(self.plan,status=True)
            folder=self.folder/"stop-drill"
            folder.mkdir()
            fx.synthetic_stop(folder,base,wf.read(self.r.proof))
            (folder/"proof.json").rename(folder/"stop.json")
        script = fx.fixtures.FLUENT.replace(
            "session.rp_vars.return_value=12",
            """session.rp_vars.side_effect=[0,3] if sys.argv[2]=="solve" else [3,3]
def register(cb):
    session.settings.solution.run_calculation.iterate.side_effect=lambda **kwargs: cb("! 3 solution is converged")
    return 1
session.transcript.register_callback.side_effect=register""",
        ).replace(
            '{"bulk":[298]}',
            '{"bulk":[100 if Path("current.cas.h5").read_bytes()==b"new" else 150]}',
        )
        if verify:
            script=script.replace('{"bulk":[100 if Path("current.cas.h5").read_bytes()==b"new" else 150]}',
                '{"bulk":[100.02 if Path("current.cas.h5").read_bytes()==b"new" else 100],"setpoint":[90],"wall":[90],"left":[10 if Path("current.cas.h5").read_bytes()==b"new" else 12],"right":[-10]}')
        if verify=="saved-faces":
            # Synthetic vendor writes genuine HDF5 pairs. The real managed reader must
            # use the distinct mesh and face values belonging to each Job.
            from test_face_observations import pair
            for i in (0,1):
                source=self.root/("synthetic"+str(i))
                source.mkdir()
                pair(source,index=i)
            script=script.replace("    Path(file_name).write_bytes(b'fake case')", f"""
    source=Path({str(self.root)!r})/("synthetic1" if Path("current.cas.h5").read_bytes()==b"new" else "synthetic0")
    for name in ("result.cas.h5","result.dat.h5"):
        Path(name).write_bytes((source/name).read_bytes())
    return""")
        if verify in ("stream-limit","initial-limit","mixed-limit"):
            self.plan.write_text(json.dumps(dict(wf.read(self.plan),iterations=1000,checkpoint_interval=250)))
            script=script.replace('session.rp_vars.side_effect=[0,3] if sys.argv[2]=="solve" else [3,3]',
                '''limited=Path("current.cas.h5").read_bytes()==b"new"
if limited:
    session.rp_vars.side_effect=[None,None] if sys.argv[2]=="solve" else [1000,1000]
else:
    session.rp_vars.side_effect=[0,3] if sys.argv[2]=="solve" else [3,3]''')
            script=script.replace('    session.settings.solution.run_calculation.iterate.side_effect=lambda **kwargs: cb("! 3 solution is converged")',
                r"""    def chunk(iter_count):
        end=session.settings.solution.run_calculation.iterate.call_count*iter_count
        cb("".join(f"{i} .01 .02 .03 0:00:01 {end-i}\n" for i in range(end-iter_count+1,end+1 if limited else 4)))
        if not limited:
            cb("! 3 solution is converged")
    session.settings.solution.run_calculation.iterate.side_effect=chunk""")
            script=script.replace("Path('result.dat.h5')","Path(file_name.replace('.cas.h5','.dat.h5'))")
            script=script.replace("call_count==(1 if","call_count==((4 if limited else 1) if")
            if verify=="initial-limit":
                script=script.replace('limited=Path("current.cas.h5").read_bytes()==b"new"',
                                      'limited=Path("current.cas.h5").read_bytes()!=b"new"')
                if self.locators:
                    script=script.replace('b"new"',f'Path({str(self.folder/pool[0]["case"])!r}).read_bytes()')
            if mixed:
                script=script.replace('limited=Path("current.cas.h5").read_bytes()==b"new"',
                                      'limited=Path("current.cas.h5").read_bytes() not in (b"other",b"slot")')
                script=script.replace('[0,3] if sys.argv[2]=="solve" else [3,3]',
                                      '[0,201] if sys.argv[2]=="solve" else [201,201]')
                script=script.replace('limited else 4','limited else 202').replace('! 3 solution','! 201 solution')
                script=script.replace('100.02 if Path("current.cas.h5").read_bytes()==b"new" else 100','116.2')
                script=script.replace('10 if Path("current.cas.h5").read_bytes()==b"new" else 12','10')
        if counter:
            plan=dict(wf.read(self.plan),iterations=320)
            if self.folder.parent!=self.home:
                # Simulate two iterate calls so the production checkpoint writer
                # must save a case/data pair on the experiment volume.
                plan["checkpoint_interval"]=160
                script=script.replace('    session.settings.solution.run_calculation.iterate.side_effect=lambda **kwargs: cb("! 3 solution is converged")',
                    r"""    def chunk(iter_count):
        end=session.settings.solution.run_calculation.iterate.call_count*iter_count
        cb("".join(f"{i} .01 .02 .03 0:00:01 {end-i}\n" for i in range(end-iter_count+1,min(end,316)+1)))
        if end>=316:
            cb("! 316 solution is converged")
    session.settings.solution.run_calculation.iterate.side_effect=chunk""")
                script=script.replace("Path('result.dat.h5')","Path(file_name.replace('.cas.h5','.dat.h5'))")
                script=script.replace("call_count==(1 if","call_count==(2 if")
            revision_script=script
            if "checkpoint_interval" in plan:
                revision_script=script.replace('[0,3] if sys.argv[2]=="solve" else [3,3]',
                                               '[0,316] if sys.argv[2]=="solve" else [316,316]')
            self.plan.write_text(json.dumps(plan))
            # The independent reader has only the archived pair.
            script=script.replace('Path("current.cas.h5").read_bytes()==b"new"','False')
            script=script.replace('session.rp_vars.side_effect=[0,3] if sys.argv[2]=="solve" else [3,3]',
                """session.rp_vars.side_effect=RuntimeError
if sys.argv[2]=="reopen":
    def unavailable(session,obs):
        obs.extend([dict(source="rp_vars(iteration)",status="RuntimeError",value=None),
                    dict(source="residual-history",status="MONITOR_PENDING",value=None)])
    w.fr.iteration_count=unavailable
if sys.argv[2]=="counter-reopen":
    session.scheme.eval.return_value="""+repr({"missing":None,"mismatch":317}.get(counter,316)))
            script=script.replace('cb("! 3 solution is converged")',
                'cb("".join(f"{i} .01 .02 .03 0:00:01 {320-i}\\n" for i in range(1,317))+"!  316 solution is converged")')
            script+="""
if sys.argv[2]=="counter-reopen":
    session.settings.file.read_case_data.assert_called_once_with(file_name=str(Path.cwd().parent/"result.cas.h5"))
    session.settings.file.write_case_data.assert_not_called()
    session.settings.solution.initialization.hybrid_initialize.assert_not_called()
    session.settings.solution.run_calculation.iterate.assert_not_called()
"""
        cmd=[sys.executable,"-I","-B","-c",script,str(fx.fixtures.ROOT),"solve",script]
        with (patch.object(m,"boot_marker",return_value=dict(record=1,started_ns=1)),
              patch.object(study_stop,"ensure",drill),
              patch.object(local,"command",return_value=cmd) as launch):
            wf.run(self.task,False,True)
            file=self.root/"host.json"
            if self._testMethodName=="test_fyp_compare_mcp":
                from scripts.managed_queue import register_comparison
                file,key=register_comparison(self.task,m.sha(self.task),drill=True)
                self.assertEqual(wf.read(self.folder/"fyp.json")["cases"][self.task.name]["reference"]["metrics_sha256"],
                                 wf.digest(wf.read(self.task)["metrics"]))
                self.assertEqual((file,key),register_comparison(self.task,m.sha(self.task),drill=True))
            else:
                key=m.prepare(self.task,file,drill=True)
            service=m.Service(file,key)
            self.addCleanup(service.disconnect)
            api=m.create(service)
            args=dict(operation_id="p008",enrollment_sha256=key)
            from contextlib import nullcontext
            # Reproduce the previous host's persisted HOLD on an otherwise valid terminal.
            old=patch.object(m.clinic_reconcile,"inspect_pair_member",
                             return_value=dict(classification="HOLD_RECONCILE",reason="unknown reopen count"))
            if verify=="stream-limit":
                inspect=m.clinic_reconcile.inspect_pair_member
                def previous(row,folder):
                    if row.get("revision_of"):
                        return dict(classification="HOLD_RECONCILE",reason="unverified iteration stream")
                    return inspect(row,folder)
                old=patch.object(m.clinic_reconcile,"inspect_pair_member",previous)
            prior_hold=verify=="initial-limit" and (expired_first or resume)
            if prior_hold:
                old=patch.object(m.clinic_reconcile,"inspect_pair_member",
                    return_value=dict(classification="HOLD_RECONCILE",reason="unbound iteration limit"))
            if mixed:
                # Emulate only the previous release's missing sibling eligibility.
                from server import numerical_verification as nv
                permitted=nv.permitted
                def before_upgrade(*args,**kwargs):
                    return len(kwargs.get("history",()))<3 and permitted(*args,**kwargs)
                old=patch.object(nv,"permitted",before_upgrade)
            with (old if counter=="continue" or verify=="stream-limit" or prior_hold or mixed else nullcontext(),
                  patch("server.saved_face_review.collect",return_value=None) if verify=="saved-faces" else nullcontext(),
                  patch("server.fluent_reopen.command",side_effect=AssertionError) as premature):
                self.assertIn("QUEUED_ONLY",str(asyncio.run(api.call_tool("workflow_run",args))))
                result=service.future.result(timeout=80)
                premature.assert_not_called()
            if verify=="initial-limit" or mixed:
                from server import fluent_trace
                service.disconnect()
                if prior_hold or mixed:
                    original=m.campaign.ledger_rows(self.task)
                    if mixed:
                        self.assertEqual(result["state"],"BLOCKED_REDIAGNOSE",str(result)[:1200])
                        self.assertEqual(len(original),3)
                        self.assertFalse(result["case"]["next_review"]["untried"][pool[2]["sha256"]]["eligible_for_review"])
                    else:
                        self.assertEqual(result["state"],"HOLD_RECONCILE")
                        self.assertEqual(result["reason"],"unbound iteration limit")
                        self.assertEqual(len(original),1)
                    if resume:
                        with tempfile.TemporaryDirectory() as d, patched_checkout(Path(d),self.archive):
                            upgraded=m.Service(file,key)
                            self.addCleanup(upgraded.disconnect)
                            asyncio.run(m.create(upgraded).call_tool("workflow_run",args))
                            result=upgraded.future.result(timeout=80)
                            upgraded.disconnect()
                            self.assertEqual(result["case"]["comparison_repair"]["original_archive"],
                                             local.fr._hash(self.archive))
                rows=m.campaign.ledger_rows(self.task)
                base=rows[0]
                if prior_hold or mixed:
                    self.assertEqual(rows[:len(original)],original)
                self.assertEqual(fluent_trace.verified(base,complete_limit=True),(1000,False))
                self.assertEqual(base["readback"]["iteration_evidence"],"MEASURED_ZERO")
                self.assertEqual(len(rows),4 if mixed else 1+int(resume),str(result)[:1400])
                if mixed:
                    self.assertEqual([r["input_sha256"] for r in rows[1:]],[c["sha256"] for c in pool])
                    for row,step in zip(rows,(1000,1000,201,201),strict=True):
                        rb=row["readback"]
                        self.assertEqual((rb["iterations_before"],rb["iterations_after"]),(step,step))
                        self.assertEqual(rb["iteration_evidence"],"MEASURED_ZERO")
                if not expired_first:
                    self.assertEqual(result["state"],"BLOCKED_REDIAGNOSE",str(result)[:1000])
                if resume:
                    self.assertEqual(rows[1]["input_sha256"],pool[0]["sha256"])
                    self.assertEqual(rows[1]["revision_of"],base["input_sha256"])
                for row in rows:
                    self.assertEqual(row["workflow_owner"],key)
                    self.assertEqual(row["deadline_ns"],base["deadline_ns"])
                    self.assertEqual(row["first_submit_ns"],base["first_submit_ns"])
                with tempfile.TemporaryDirectory() as d, patched_checkout(Path(d),self.archive):
                    for expiry in ([True] if expired_first else [False,True]):
                        host=m.Service(file,key)
                        self.addCleanup(host.disconnect)
                        with patch("time.time_ns",return_value=base["deadline_ns"]+1) if expiry else nullcontext():
                            asyncio.run(m.create(host).call_tool("workflow_run",args))
                            result=host.future.result(timeout=30)
                            host.disconnect()
                        self.assertEqual(result["state"],"EXPIRED_UNMET" if expiry else "BLOCKED_REDIAGNOSE",str(result)[:1200])
                        first,*later=result["case"]["rounds"]
                        self.assertEqual((first["decision"],first["reason"],first["selected_after"]),
                                         ("INVALID","LIMIT_UNCONFIRMED",None))
                        self.assertFalse(first["verification"].get("sample"))
                        self.assertFalse(any(s["status"] in ("PASS","FAIL") for s in first["scores"].values()))
                        if mixed:
                            self.assertEqual([t["decision"] for t in later],["INVALID","VERIFY","VERIFY"])
                            self.assertFalse(later[0]["verification"].get("sample"))
                            for trial,label in zip(later[1:],("wall","slot"),strict=True):
                                self.assertEqual(trial["scores"]["bulk"]["status"],"FAIL")
                                checks=trial["verification"]["checks"]
                                self.assertEqual(checks["balance/momentum"]["status"],"NEEDS_EVIDENCE")
                                test=checks["accuracy/bulk/"+label]
                                self.assertEqual(test["assets"],[trial["asset"]])
                                self.assertEqual(test["missing"],"need comparable observations")
                                self.assertNotIn("differences",test)
                                review=trial["trial_plan"]["research"]["review"]
                                self.assertEqual((review["asset"],review["decision"]),(trial["asset"],"ACCEPT"))
                        else:
                            self.assertEqual([t["decision"] for t in later],["VERIFY"] if resume else [])
                        if later and not mixed:
                            self.assertEqual(later[0]["trial_plan"]["research"]["review"]["decision"],"ACCEPT")
                            self.assertFalse(later[0]["verification"]["checks"]["accuracy/bulk/iteration"].get("differences"))
                        self.assertFalse(result["scientific_pass"])
                        self.assertEqual(result["case_complete"],expiry)
                        self.assertEqual(m.campaign.ledger_rows(self.task),rows)
                        self.assertEqual(launch.call_count,len(rows))
                return
            if counter:
                service.disconnect()
                launch.return_value=[sys.executable,"-I","-B","-c",revision_script,str(fx.fixtures.ROOT),"solve",revision_script]
                return self.counter_reconnect(counter,script,file,key,args,launch,result)
            if verify=="stream-limit":
                from scripts import managed_queue
                from server import fluent_trace
                from contextlib import closing
                def journal():
                    uri=(self.folder/".fyp.sqlite3").as_uri()+"?mode=ro"
                    with closing(sqlite3.connect(uri,uri=True)) as db:
                        return list(db.execute("SELECT * FROM journal ORDER BY rowid"))
                rows=m.campaign.ledger_rows(self.task)
                self.assertEqual(len(rows),2,str(result)[:800])
                base,child=rows
                self.assertEqual(fluent_trace.verified(child),(1000,False))
                self.assertEqual(child["readback"]["iteration_evidence"],"MEASURED_ZERO")
                self.assertEqual(child["readback"]["iterations_before"],1000)
                self.assertEqual(child["deadline_ns"],base["deadline_ns"])
                self.assertEqual(result["state"],"HOLD_RECONCILE",str(result)[:800])
                self.assertEqual(result["reason"],"unverified iteration stream")
                service.disconnect()
                previous=journal()
                self.assertEqual(json.loads(previous[-1][2])["missing"],result["reason"])
                with tempfile.TemporaryDirectory() as d, patched_checkout(Path(d),self.archive):
                    steps=[] if expired_first else [(None,"BLOCKED_REDIAGNOSE")]
                    for now,expected in steps+[(base["deadline_ns"]+1,"EXPIRED_UNMET")]:
                        resumed=m.Service(file,key)
                        self.addCleanup(resumed.disconnect)
                        with patch("time.time_ns",return_value=now) if now else nullcontext():
                            asyncio.run(m.create(resumed).call_tool("workflow_run",args))
                            replay=resumed.future.result(timeout=30)
                            resumed.disconnect()
                            self.assertEqual(replay["state"],expected,str(replay)[:800])
                            first,last,*remaining=replay["case"]["rounds"]
                            self.assertEqual([first["decision"],last["decision"]],["VERIFY","INVALID"])
                            self.assertEqual(last["reason"],"LIMIT_UNCONFIRMED")
                            self.assertIn("LIMIT_UNCONFIRMED",last["verification"]["next_action"])
                            self.assertNotIn("sample",last["verification"])
                            if not remaining and expected=="BLOCKED_REDIAGNOSE":
                                packet=replay["case"]["next_review"]
                                self.assertFalse(packet["execution_authorized"])
                                self.assertTrue(any(c.get("asset")==first["asset"] and "balance/power" in c["action"]
                                                    for c in packet["checks"]))
                            self.assertEqual(first["selected_after"],last["selected_after"])
                            self.assertEqual([t["asset"] for t in remaining],[pool[1]["sha256"]] if resume else [])
                            self.assertFalse(replay["scientific_pass"])
                            self.assertEqual(replay["case_complete"],expected=="EXPIRED_UNMET")
                            if expected=="EXPIRED_UNMET":
                                managed_queue.comparison_closed(file,key,args["operation_id"],replay)
                self.assertEqual(journal()[:len(previous)],previous)
                self.assertEqual(launch.call_count,3 if resume else 2)
                rows=m.campaign.ledger_rows(self.task)
                self.assertEqual(rows[:2],[base,child])
                for row in rows:
                    self.assertEqual(local.fr._hash(Path(row["folder"])/"terminal-c2.json"),row["terminal_sha256"])
                    self.assertEqual(row["deadline_ns"],base["deadline_ns"])
                    self.assertEqual(row["workflow_owner"],key)
                if resume:
                    self.assertEqual(rows[-1]["input_sha256"],pool[1]["sha256"])
                    self.assertEqual(rows[-1]["revision_of"],base["input_sha256"])
                return
            if verify in ("diagnostic","saved-faces"):
                if resume:
                    self.assertEqual(result["control"]["step"],"RECOVER_RESEARCH_TOOL")
                    previous=result["case"]
                    pending=previous["next_review"]["research"]
                    self.assertEqual(pending["state"],"PENDING")
                    proposal,=pending["reviews"]
                    self.assertEqual(proposal["role"],"propose")
                    rows=m.campaign.ledger_rows(self.task)
                    calls=launch.call_count
                    service.disconnect()
                    # The older release retained the proposal in its journal only.
                    for cache in self.folder.glob(".paper2simu-science/*/next-review-proposal-*.json"):
                        cache.unlink()
                    with tempfile.TemporaryDirectory() as d, patched_checkout(Path(d),self.archive):
                        resumed=m.Service(file,key)
                        self.addCleanup(resumed.disconnect)
                        asyncio.run(m.create(resumed).call_tool("workflow_run",args))
                        result=resumed.future.result(timeout=30)
                    case=result["case"]
                    self.assertEqual(case["comparison_repair"]["original_archive"],local.fr._hash(self.archive))
                    self.assertEqual(case["owner"],key)
                    for name in ("first_submit_ns","deadline_ns","operation"):
                        self.assertEqual(case[name],previous[name])
                    initial,review=case["next_review"]["research"]["reviews"]
                    self.assertEqual(initial,proposal)
                    self.assertEqual(review["answer"]["asset"],proposal["answer"]["asset"])
                    self.assertEqual(launch.call_count,calls)
                    self.assertEqual(m.campaign.ledger_rows(self.task),rows)
                    self.assertFalse(case["complete"] or result["scientific_pass"])
                self.assertEqual(result["state"],"BLOCKED_REDIAGNOSE",str(result)[:800])
                trials=result["case"]["rounds"]
                self.assertEqual([t["decision"] for t in trials],["REVERT","VERIFY"])
                self.assertEqual(trials[-1]["asset"],pool[0]["sha256"])
                self.assertEqual(result["case"]["next_review"]["research"]["state"],"REVIEWED")
                self.assertFalse(result["case"]["physical_pass"])
                self.assertEqual(len(m.campaign.ledger_rows(self.task)),2)
                if verify=="saved-faces":
                    rows=m.campaign.ledger_rows(self.task)
                    calls=launch.call_count
                    old_review=result["case"]["next_review"]
                    self.assertNotIn("saved_fields",old_review)
                    profile=old_review["verification"]["checks"]["condition/profile"]
                    self.assertIn("actual",profile)
                    self.assertEqual(profile["status"],"NEEDS_EVIDENCE")
                    self.assertIn("numerical error budget",profile["missing"])
                    service.disconnect()
                    # Re-enter the unchanged enrollment. A competing owner must
                    # never be able to publish evidence or advance the queue.
                    service=m.Service(file,key)
                    self.addCleanup(service.disconnect)
                    with m.standalone.exclusive():
                        asyncio.run(m.create(service).call_tool("workflow_run",args))
                        self.assertIn("allocation occupied",service.future.result(timeout=10)["reason"])
                    self.assertFalse(list(self.folder.glob(".paper2simu-science/*/saved-faces-*.json")))
                    asyncio.run(m.create(service).call_tool("workflow_run",args))
                    result=service.future.result(timeout=30)
                    self.assertEqual(result["state"],"BLOCKED_REDIAGNOSE")
                    self.assertNotEqual(result["case"]["next_review"]["record"],old_review["record"])
                    fields=result["case"]["next_review"]["saved_fields"]
                    receipt,=self.folder.glob(".paper2simu-science/*/saved-faces-*.json")
                    self.assertEqual(receipt.name,fields["record"])
                    self.assertEqual(local.fr._hash(receipt),fields["sha256"])
                    sealed=wf.read(receipt)
                    self.assertEqual(sealed["owner"],key)
                    self.assertFalse(sealed["execution_authorized"])
                    self.assertEqual(sealed["jobs"],fields["jobs"])
                    from server import setting_review, saved_face_review, round_events
                    snapshot=setting_review.packet_for(self.task)[0]
                    self.assertFalse(snapshot["execution_authorized"])
                    for item,job in zip(snapshot["trials"],fields["jobs"],strict=True):
                        self.assertEqual(item["terminal"],job["terminal_sha256"])
                        self.assertEqual(item["saved_fields"]["forward_flux"],job["observations"]["forward_flux"])
                        self.assertEqual(item["conditions"]["condition/forward_flux"]["status"],"NEEDS_EVIDENCE")
                        self.assertEqual(item["conditions"]["condition/profile"]["actual"],
                                         job["observations"]["profile"]["by_zone"]["feed"])
                    first=snapshot["trials"][0]["binding"]
                    second=snapshot["trials"][1]["binding"]
                    for field in ("terminal","readback","verification","job","checkpoint"):
                        with self.subTest(field=field),self.assertRaises(ValueError):
                            saved_face_review.measured(wf.read(self.task),rows[0],round_events.describe(rows[0]),
                                                       {**first,field:second[field] if field!="verification" else "0"*64})
                    for job,row in zip(fields["jobs"],rows,strict=True):
                        self.assertEqual(job["terminal_sha256"],row["terminal_sha256"])
                        self.assertEqual(job["saved"],row["saved"])
                        self.assertEqual(job["reader_sha256"],wf.digest(row["readback"]))
                        self.assertEqual(job["reader"]["additional_iterations"],0)
                    service.disconnect()
                    for expired in (False,True):
                        resumed=m.Service(file,key)
                        self.addCleanup(resumed.disconnect)
                        clock=patch("time.time_ns",return_value=rows[0]["deadline_ns"]+1)
                        with clock if expired else nullcontext():
                            asyncio.run(m.create(resumed).call_tool("workflow_run",args))
                            replay=resumed.future.result(timeout=30)
                            resumed.disconnect()
                        self.assertEqual(replay["state"],"EXPIRED_UNMET" if expired else "BLOCKED_REDIAGNOSE")
                        self.assertEqual(replay["case"]["next_review"]["saved_fields"],fields)
                        self.assertEqual(replay["case"]["first_submit_ns"],rows[0]["first_submit_ns"])
                        self.assertEqual(replay["case"]["deadline_ns"],rows[0]["deadline_ns"])
                        self.assertEqual(replay["case"]["owner"],key)
                        self.assertEqual(replay["case_complete"],expired)
                        self.assertFalse(replay["scientific_pass"])
                        self.assertEqual(launch.call_count,calls)
                        self.assertEqual(m.campaign.ledger_rows(self.task),rows)
                        self.assertEqual(local.fr._hash(receipt),fields["sha256"])
                    closed=m.Service(file,key)
                    self.addCleanup(closed.disconnect)
                    with patch("server.saved_face_review.collect",side_effect=AssertionError):
                        asyncio.run(m.create(closed).call_tool("workflow_run",args))
                        self.assertTrue(closed.future.result(timeout=30)["case_complete"])
                    self.assertEqual(launch.call_count,calls)
                return
            if isinstance(verify,str):
                rows=m.campaign.ledger_rows(self.task)
                self.assertEqual(len(rows),1,str(result)[:800])
                self.assertFalse(result["scientific_pass"])
                self.assertFalse(result["case"]["complete"])
                self.assertEqual(result["case"]["verification"]["paper_scores"]["bulk"]["status"],"PASS")
                self.assertEqual(result["native"]["state"],{"veto":"DIAGNOSE","budget":"INSUFFICIENT_TIME","omitted":"DIAGNOSE",
                    "no-axis":"DIAGNOSE_ONLY"}[verify])
                calls=launch.call_count
                if verify=="veto":
                    with tempfile.TemporaryDirectory() as d, patched_checkout(Path(d),self.archive):
                        asyncio.run(api.call_tool("workflow_run",args))
                        resumed=service.future.result(timeout=30)
                        self.assertIn("case",resumed,str(resumed)[:500])
                        self.assertEqual(resumed["case"]["comparison_repair"]["original_archive"],
                                         local.fr._hash(self.archive))
                        self.assertFalse(resumed["scientific_pass"])
                        self.assertEqual(resumed["native"]["state"],"DIAGNOSE")
                asyncio.run(api.call_tool("workflow_status",args))
                self.assertEqual(launch.call_count,calls)
                self.assertEqual(rows,m.campaign.ledger_rows(self.task))
                return
            if verify:
                self.assertEqual(result["state"],"CONDITIONAL_PASS",str(result)[-2500:])
                first,last=result["case"]["rounds"]
                self.assertEqual(first["scores"]["bulk"]["status"],"PASS")
                self.assertEqual(first["verification"]["status"],"CONFLICT")
                self.assertEqual(last["verification"]["status"],"SUPPORTED")
                self.assertEqual(last["asset"],pool[0]["sha256"])
                self.assertEqual(first["decision"],"REVERT")
                from server.next_review import archive
                replay=archive(self.task)
                self.assertEqual(replay["retained"],last["asset"])
                self.assertEqual([t["decision"] for t in replay["attempts"]],["REVERT","KEEP"])
                self.assertFalse(replay["execution_authorized"])
                from server.numerical_verification import archive_matches
                base,child=m.campaign.ledger_rows(self.task)
                self.assertFalse(archive_matches(doc,base,[],dict(first["verification"],status="SUPPORTED")))
                p["balances"]["power"]["budget"]["absolute"]=5
                self.assertFalse(archive_matches(doc,base,[child],last["verification"]))
            self.assertEqual(result["state"],"CONDITIONAL_PASS",str(result)[:1200])
            rows=m.campaign.ledger_rows(self.task)
            self.assertGreater(len(rows),1)
            self.assertTrue(all(r["deadline_ns"]==rows[0]["deadline_ns"] and
                                r["workflow_owner"]==key and r["active_at_close"]==0 for r in rows))
            self.assertTrue(result["case"]["complete"])
            self.assertEqual(result["case"]["rounds"][-1]["decision"],"KEEP")
            self.assertEqual(result["case"]["owner"],key)
            self.assertTrue(result["workflow_complete"])
            self.assertTrue(all(r["terminal_sha256"] for r in rows))
            from scripts import managed_queue
            if verify:
                # Emulate loss of the projection after the FYP commit. Recover
                # from that exact terminal without writing a second event.
                record=next(self.folder.glob(".paper2simu-science/*/workflow-*.json"))
                before=local.fr._hash(self.folder/".fyp.sqlite3")
                record.write_text(json.dumps(dict(enrollment=key,identity=list(local.identity(doc)),
                                                  step="DISPATCH")))
                calls=launch.call_count
                asyncio.run(api.call_tool("workflow_run",args))
                recovered=service.future.result(timeout=30)
                self.assertTrue(recovered.get("case_complete"),str(recovered)[:800])
                self.assertEqual(launch.call_count,calls)
                self.assertEqual(before,local.fr._hash(self.folder/".fyp.sqlite3"))
            # A fresh stdio host reads the sealed result, never the simulated
            # vendor command from this process. It must not issue a second Job.
            self.assertEqual(asyncio.run(managed_queue.supervise([(file,key)],once=True)),0)
            calls=launch.call_count
            asyncio.run(api.call_tool("workflow_status",args))
            asyncio.run(api.call_tool("workflow_run",args))
            service.future.result(timeout=30)
            self.assertEqual(launch.call_count,calls)
            self.assertEqual(rows,m.campaign.ledger_rows(self.task))

    def test_bound(self):
        original=wf.read(self.auth)
        for k,v in dict(independent_version_experiment=False,authorized=False,
                        parent={},pair_key=["paper","wrong"],metrics_sha256="bad",
                        authorization_ref="different",built_sha256="bad",experiment_id="other").items():
            with self.subTest(k=k),self.assertRaises(ValueError):
                self.auth.write_text(json.dumps(dict(original,**{k:v})))
                case_flow.run("compare",self.task)
        self.auth.write_text(json.dumps(original))
        self.archive.write_bytes(b"different")
        self.assertEqual(self.cli()[0],2)

    def test_old_input(self):
        self.asset.write_bytes(b"test double only")
        h=local.fr._hash(self.asset)
        self.assertEqual(h,self.original["input_sha256"])
        for path,k in [(self.task,"round_evidence"),(self.auth,None),(self.plan,None)]:
            row=wf.read(path)
            (row[k] if k else row)["case_sha256" if path==self.plan else "built_sha256"]=h
            path.write_text(json.dumps(row))
        with self.assertRaisesRegex(ValueError,"reused"):
            case_flow.run("compare",self.task)

    def test_owner(self):
        with vc._mutex(self.home, local.selected(self.plan)[0]):
            self.assertEqual(self.cli()[0],2)
            with self.assertRaises(sqlite3.OperationalError):
                case_flow.run("revise",self.r.task,True)
        with sqlite3.connect(self.r.db) as db:
            db.execute("update cases set data=?",(json.dumps(dict(self.original,state="SUBMITTED")),))
        code,result=self.cli()
        self.assertEqual(code,2)
        self.assertIn("baseline, state=SUBMITTED",result["error"])
        self.assertIn(str(self.original["deadline_ns"]),result["error"])
        self.assertIn("missing=terminal_state",result["error"])

    def test_simultaneous(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading
        entered, done = threading.Event(), threading.Event()
        def hold(*args):
            entered.set()
            if not done.wait(10):
                raise RuntimeError("fixture timeout")
            return self.r.cmd
        with patch.object(local,"command",side_effect=hold) as launch, ThreadPoolExecutor(1) as pool:
            first=pool.submit(case_flow.run,"compare",self.task,True)
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(self.cli()[0],2)
                with self.assertRaises(sqlite3.OperationalError):
                    case_flow.run("compare",self.task,True)
            finally:
                done.set()
            self.assertEqual(first.result()["new_submissions"],1)
            launch.assert_called_once()

    def test_revision(self):
        first=self.start()
        base=local.run(self.plan,True)[0]
        proof=wf.read(self.r.proof)
        fx.synthetic_stop(self.folder,base,proof)
        new=self.folder/"child.java"
        new.write_bytes(b"correction from paper")
        task=self.folder/"child.json"
        stamp=local.fr._hash(new)
        (self.folder/"child-plan.json").write_text(json.dumps(
            dict(wf.read(self.plan),recipe=new.name,case_sha256=stamp)))
        task.write_text(json.dumps(dict(wf.read(self.task),plan="child-plan.json",
            revision=dict(authorized=True,reason="synthetic correction",parent_sha256=base["input_sha256"],
                          input_sha256=stamp,stop_receipt="proof.json"))))
        with patch.object(local,"command",return_value=self.r.cmd) as launch:
            r=case_flow.run("revise",task,True)
            self.assertEqual(r["state"],"CLOSED",r)
            self.assertEqual(r["deadline_ns"],first["deadline_ns"])
            self.assertEqual(case_flow.run("revise",task,True)["new_submissions"],0)
            launch.assert_called_once()
        with patch("server.case_revision.time.time_ns",return_value=first["deadline_ns"]):
            new.write_bytes(b"new point after deadline")
            pl=self.folder/"child-plan.json"
            pl.write_text(json.dumps(dict(wf.read(pl),case_sha256=local.fr._hash(new))))
            self.assertEqual(case_flow.run("revise",task,True)["state"],"EXPIRED")

    def test_legacy_sibling(self):
        import time
        from server import legacy_pair as legacy
        root=self.home/"old"
        run=root/".paper2simu-local"/"run-synthetic"
        run.mkdir(parents=True)
        plan,=local.selected(self.plan)
        asset=run/"current.cas.h5"
        asset.write_bytes(b"historical")
        old=dict(plan,experiment_id="old",case_sha256=local.fr._hash(asset))
        staged=dict(old,case=str(root/old["case"]),round=1)
        ready=dict(pid=77,version="Ansys Fluent 2024 R2")
        end=self.original["deadline_ns"]
        row=dict(self.original,state="SUBMITTED",folder=str(run),ready=ready,
                 input_sha256=old["case_sha256"],plan_sha256=local.fr.content_digest(old))
        for k in ("guard","finished_ns","terminal_sha256","exit_code","active_at_close","workflow_boot",
                  "saved","readback","returned"):
            row.pop(k,None)
        release=dict(operation_id=row["operation_id"],deadline_ns=end)
        for name,obj in (("release",release),("ready",ready),("plan",staged)):
            (run/(name+".json")).write_text(json.dumps(obj))
        (run/"fluent-x.trn").write_bytes(
            f'Current Directory: "{run}"\nHost spawning Node 0 on machine "NODE" (win64).'.encode())
        with sqlite3.connect(vc._ledger(root)) as db:
            db.execute("CREATE TABLE cases(paper TEXT,id TEXT,op TEXT,data TEXT,PRIMARY KEY(paper,id))")
            local.store(db,old,row)
        reg=self.home/"registry"/vc._pair(plan)
        reg.mkdir(parents=True)
        record=dict(experiment_id="old",parent=vc._parent_key(self.original),built_sha256=row["input_sha256"],round_id="old",
                    code_sha256="1"*64,version_sha256="0"*64,identity=list(local.identity(old)),
                    snapshot=dict(plan_sha256=wf.digest(old)))
        (reg/"old.json").write_text(json.dumps(record))
        time.sleep(.03)
        stamp=time.time_ns()
        boot=dict(record=2,started_ns=stamp)
        before=vc._ledger(root).read_bytes()
        with (patch.object(legacy,"kernel",return_value=("NODE",boot,stamp)) as kernel,
              patch.object(legacy,"time") as clock,
              patch.object(legacy,"live_birth",return_value=None) as live):
            clock.time_ns.return_value=stamp+1
            for bad in (("NODE",boot,end),("NODE",dict(record=0,started_ns=stamp),stamp),
                        ("OTHER",boot,stamp),("NODE",dict(record=1,started_ns=end),stamp)):
                kernel.return_value=bad
                with self.assertRaises(ValueError):
                    case_flow.run("compare",self.task)
            kernel.return_value=("NODE",boot,stamp)
            live.return_value=row["job_created"]
            with self.assertRaisesRegex(ValueError,"active"):
                case_flow.run("compare",self.task)
            live.return_value=None
            for changed in (dict(guard={}),dict(submissions=2),dict(ready=dict(pid=3)),
                            dict(plan_sha256="wrong"),dict(deadline_ns=end+1)):
                with self.assertRaises(ValueError):
                    legacy.inspect(root,dict(row,**changed),record)
            result=case_flow.run("compare",self.task)
            self.assertEqual(result["legacy_nonoverlap"][0]["legacy_state"],"SUBMITTED")
            with patch.object(local,"command",return_value=self.r.cmd) as launch:
                first=case_flow.run("compare",self.task,True)
                self.assertEqual(first["state"],"CLOSED",first)
                self.assertEqual(first["deadline_ns"]-first["first_submit_ns"],local.FOUR_HOURS_NS)
                self.assertEqual(case_flow.run("compare",self.task,True)["state"],"REPLAY")
                launch.assert_called_once()
            from server import campaign, comparison_audit
            from scripts.history_stdio import History
            from server.managed_workflow import create
            import asyncio
            task=root/"science.json"
            task.write_text(json.dumps(old))
            prior=reg/"r7-p008.json"
            pin=local.fr._hash(prior)
            cmd=[sys.executable,"-B",str(Path(__file__).resolve().parents[1]/"scripts/managed_queue.py"),
                 "--pair-audit",str(prior),"0"*64]
            proc=subprocess.run(cmd,capture_output=True,text=True,timeout=60)
            self.assertEqual(proc.returncode,3,proc.stderr)
            self.assertIn("digest changed",json.loads(proc.stdout)["reason"])
            # A shared original project has more than one frozen case. Exercise
            # both the on-wire veto and the positive FastMCP tools below.
            parent=vc._ledger(self.root)
            other=dict(self.original,case_id="other",operation_id="other-op",job_root_pid=901,
                       input_sha256="7"*64)
            with sqlite3.connect(parent) as db:
                db.execute("INSERT INTO cases VALUES(?,?,?,?)",(*local.identity(other),json.dumps(other)))
                db.execute("CREATE TABLE IF NOT EXISTS case_revisions(paper TEXT,case_id TEXT,"
                           "input_sha256 TEXT,data TEXT,PRIMARY KEY(paper,case_id,input_sha256))")
                for idx,origin in enumerate((self.original,other)):
                    revision=dict(origin,revision_of=origin["input_sha256"],job_root_pid=902+idx,
                                  input_sha256=str(8+idx)*64)
                    db.execute("INSERT INTO case_revisions VALUES(?,?,?,?)",
                               (*local.identity(origin)[:2],revision["input_sha256"],json.dumps(revision)))
            def change(table,where,item):
                with sqlite3.connect(parent) as db:
                    db.execute("UPDATE "+table+" SET data=? WHERE "+where,(json.dumps(item),))
            change("case_revisions","case_id='other'",dict(revision,state="SUBMITTED"))
            proc=subprocess.run(cmd[:-1]+[pin],capture_output=True,text=True,timeout=60)
            self.assertEqual(proc.returncode,3,proc.stderr)
            blocked=json.loads(proc.stdout)
            self.assertIn("unresolved parent",blocked["reason"])
            self.assertIn("other-op",blocked["reason"])
            self.assertEqual(blocked["new_submissions"],0)
            change("case_revisions","case_id='other'",dict(revision,revision_of="wrong"))
            self.assertFalse(campaign.clear_to_advance(task))
            change("case_revisions","case_id='other'",revision)
            change("cases","id='other'",dict(other,active_at_close=1))
            self.assertFalse(campaign.clear_to_advance(task))
            change("cases","id='other'",other)
            with sqlite3.connect(parent) as db:
                db.execute("ALTER TABLE cases RENAME TO original_cases")
                db.execute("CREATE TABLE cases AS SELECT * FROM original_cases")
                db.execute("INSERT INTO cases SELECT * FROM original_cases WHERE id!='other'")
            with self.assertRaisesRegex(ValueError,"duplicate comparison"):
                comparison_audit.audit(prior,pin)
            with sqlite3.connect(parent) as db:
                db.execute("DROP TABLE cases")
                db.execute("ALTER TABLE original_cases RENAME TO cases")
            original_bytes=parent.read_bytes()
            receipt=comparison_audit.audit(prior,pin)
            self.assertEqual(receipt["legacy_state"],"SUBMITTED")
            self.assertEqual(receipt["consumer_state"],"CLOSED")
            self.assertEqual(receipt["deadline_ns"],end)
            self.assertEqual(receipt["consumer_deadline_ns"],first["deadline_ns"])
            self.assertFalse(receipt["new_submissions"])
            self.assertTrue(campaign.clear_to_advance(task))
            self.assertFalse(receipt["case_complete"])
            self.assertFalse(receipt["release_authorized"])
            api=create(History(prior,pin,None))
            for tool in ("workflow_status","workflow_run"):
                reply=asyncio.run(api.call_tool(tool,dict(operation_id="history-"+pin,enrollment_sha256=pin)))
                self.assertEqual(json.loads(reply[0].text)["state"],"LEGACY_NONOVERLAP_ONLY")
            spec=dict(authorized=True,tasks=[dict(old,task="old/science.json")])
            with patch.object(campaign,"one") as invoke:
                for _ in range(2):
                    self.assertEqual(campaign.run(self.home/"batch.json",spec,True,True),1)
                invoke.assert_not_called()
            self.assertEqual(parent.read_bytes(),original_bytes)
            self.assertEqual(receipt["parent_pid"],self.original["job_root_pid"])
            file=vc._ledger(self.folder)
            with sqlite3.connect(file) as db:
                raw,=db.execute("SELECT data FROM cases").fetchone()
                db.execute("UPDATE cases SET data=?",(json.dumps(dict(json.loads(raw),active_at_close=1)),))
            self.assertFalse(campaign.clear_to_advance(task))
            with sqlite3.connect(file) as db:
                db.execute("UPDATE cases SET data=?",(raw,))
            self.assertTrue(campaign.clear_to_advance(task))
            kernel.side_effect=PermissionError("System log denied")
            self.assertFalse(campaign.clear_to_advance(task))
            denial=History(prior,pin,None).call("history-"+pin,pin,True)
            self.assertEqual(denial["state"],"HOLD_RECONCILE")
            self.assertIn("System log denied",denial["reason"])
            kernel.side_effect=None
            live.return_value=row["job_created"]
            self.assertFalse(campaign.clear_to_advance(task))
            live.return_value=None
            with self.assertRaisesRegex(ValueError,"digest changed"):
                comparison_audit.audit(prior,"0"*64)
            saved=prior.read_bytes()
            modified=wf.read(prior)
            modified["legacy_nonoverlap"][0]["row_sha256"]="0"*64
            prior.write_text(json.dumps(modified))
            self.assertFalse(campaign.clear_to_advance(task))
            prior.write_bytes(saved)
            (run/"fluent-x.trn").write_bytes(b"replaced transcript")
            self.assertFalse(campaign.clear_to_advance(task))
            self.assertEqual(vc._ledger(root).read_bytes(),before)
            # A different authorized version references the unique consumer.
            (run/"fluent-x.trn").write_bytes(
                f'Current Directory: "{run}"\nHost spawning Node 0 on machine "NODE" (win64).'.encode())
            stamp=time.time_ns()+10**9
            kernel.return_value=("NODE",dict(record=3,started_ns=stamp),stamp)
            clock.time_ns.return_value=stamp+1
            self.prepare("other-experiment")
            grant=wf.read(self.auth)
            doc=wf.read(self.task)
            grant["round_id"]=doc["round_evidence"]["round_id"]="R8"
            grant["version_sha256"]=doc["round_evidence"]["version_sha256"]="a"*64
            self.auth.write_text(json.dumps(grant))
            self.task.write_text(json.dumps(doc))
            with patch.object(vc,"_version",return_value="different-code"):
                ready=case_flow.run("compare",self.task)
                self.assertEqual(ready["legacy_consumer"],pin)
                self.assertNotIn("legacy_nonoverlap",ready)
                self.assertEqual(ready["state"],"COMPARISON_READY")
                self.assertEqual(vc._ledger(root).read_bytes(),before)
                prior.write_text(json.dumps(modified))
                with self.assertRaisesRegex(ValueError,"proof changed"):
                    case_flow.run("compare",self.task)
                prior.write_bytes(saved)
                with patch.object(local,"command",return_value=self.r.cmd) as launch:
                    child=case_flow.run("compare",self.task,True)
                    self.assertEqual(child["state"],"CLOSED")
                    self.assertEqual(child["deadline_ns"]-child["first_submit_ns"],local.FOUR_HOURS_NS)
                    self.assertEqual(case_flow.run("compare",self.task,True)["state"],"REPLAY")
                    launch.assert_called_once()
                self.assertEqual(local.fr._hash(prior),pin)
                self.assertEqual(vc._ledger(root).read_bytes(),before)
