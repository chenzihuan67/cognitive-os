import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock,patch
import unittest
from cognitive_os.owner_bootstrap import check_existing,enable_settings,prepare_connector

class OwnerBootstrapTests(unittest.TestCase):
    def fixture(self):
        db=sqlite3.connect(":memory:");self.addCleanup(db.close)
        db.executescript("""
          CREATE TABLE settings(id,host,expires,resume,team,audience,models);
          INSERT INTO settings VALUES(1,'fixture.example',100,0,'team','aud','unchanged');
          CREATE TABLE accounts(name,enabled,role,identity,expires);
          INSERT INTO accounts VALUES('admin',1,'personal','service:domainless-owner',100);
          INSERT INTO accounts VALUES('handoff',1,'test','service:domainless-handoff',50);
          CREATE TABLE audit(stamp,actor,action,status);
        """)
        return db
    def test_only_personal_expiry_and_resume_change(self):
        db=self.fixture();old=check_existing(db,101)
        with db: enable_settings(db,old,8760,101)
        self.assertEqual(db.execute("SELECT host,resume,team,audience,models FROM settings").fetchone(),
                         ("fixture.example",1,"team","aud","unchanged"))
        self.assertEqual(db.execute("SELECT expires FROM accounts WHERE name='handoff'").fetchone(),(50,))
        self.assertEqual(db.execute("SELECT expires FROM accounts WHERE name='admin'").fetchone(),(101+8760*3600,))
    def test_existing_identity_required(self):
        db=self.fixture();db.execute("UPDATE accounts SET identity='other' WHERE name='admin'")
        with self.assertRaises(ValueError):check_existing(db,101)
    def test_changed_configuration_rejected(self):
        db=self.fixture();old=check_existing(db,101)
        db.execute("UPDATE settings SET host='other'")
        with self.assertRaises(ValueError):enable_settings(db,old,1,101)
    def test_connector_preflight_and_no_write_after_failed_edge(self):
        t=Mock();t.settings.return_value={"sha":"a"*64,"resume":False};t.available.return_value="a"*64
        t.status.return_value=dict(edge_connected=False,process_running=False,error=False)
        with patch("cognitive_os.owner_bootstrap.dpapi",return_value=b"encrypted"):
            with self.assertRaises(ValueError):prepare_connector(t,lambda _: "x"*64)
        t.put.assert_not_called();t.stop.assert_called_once()
    def test_connector_saved_no_prompt(self):
        with TemporaryDirectory() as tmp:
            t=Mock();t.settings.return_value={"sha":"a"*64,"resume":True};t.available.return_value="a"*64
            t.secret=Path(tmp)/"token.dpapi";t.secret.write_bytes(b"encrypted")
            prompt=Mock()
            with patch("cognitive_os.owner_bootstrap.dpapi",return_value=b"x"*64):
                self.assertFalse(prepare_connector(t,prompt))
            prompt.assert_not_called();t.put.assert_not_called()
    def test_verified_connector_saved_encrypted_only(self):
        t=Mock();t.settings.return_value={"sha":"a"*64,"resume":False};t.available.return_value="a"*64
        t.status.return_value=dict(edge_connected=True,process_running=True,error=False)
        with patch("cognitive_os.owner_bootstrap.dpapi",return_value=b"encrypted"):
            self.assertTrue(prepare_connector(t,lambda _: "x"*64))
        self.assertEqual(t.put.call_args_list[0].args,(t.secret,b"encrypted"))
        self.assertNotIn(b"x"*64,t.put.call_args_list[1].args[1])

    def test_logon_registration_scoped_and_no_password(self):
        from cognitive_os.owner_bootstrap import build_logon_registration,ps_literal
        self.assertEqual(ps_literal("a'b"),"'a''b'")
        command=build_logon_registration(Path("D:/AI/Projects/example"),Path("D:/AI/Instances/example"),
            Path("C:/Users/user/public.pem"),Path("D:/AI"))
        self.assertIn("-LogonType Interactive -RunLevel Limited",command)
        self.assertIn("-MultipleInstances IgnoreNew",command)
        self.assertNotIn("-Password",command)
        self.assertNotIn("-Force",command)
