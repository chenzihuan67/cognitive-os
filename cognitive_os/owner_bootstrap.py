"""One-time local owner setup of an existing Windows Ship. No remote owner API."""
import argparse
import base64
import subprocess
import sys
from contextlib import closing
from getpass import getpass
import os
from pathlib import Path
import re
import sqlite3
import time

from .private_state import state_database
from .ship_update import ReleaseStore, supervisor_lease, unresolved
from .remote_identity import AccessVerifier
from .remote_tunnel import Tunnel, dpapi
from .vault_candidate import plain


def check_existing(db, now):
    row=db.execute("SELECT host,expires,resume,team,audience FROM settings WHERE id=1").fetchone()
    if not row or not all(row[i] for i in (0,3,4)):
        raise ValueError("Existing authenticated origin required")
    host,expires,resume,team,audience=row
    if not db.execute("SELECT 1 FROM accounts WHERE name='admin' AND enabled=1 AND role='personal' AND identity='service:domainless-owner'").fetchone():
        raise ValueError("Existing personal admin mapping required")
    return row


def enable_settings(db, expected, hours, now):
    """Caller holds exclusive local supervisor lease; no role, identity or test change."""
    if type(hours) is not int or not 1<=hours<=8760:
        raise ValueError("Invalid owner authorization period")
    if check_existing(db,now)!=expected:
        raise ValueError("Remote configuration changed; recheck")
    expires=max(expected[1],now+hours*3600)
    # Existing authorization remains at least as long; no test-account extension.
    db.execute("UPDATE settings SET resume=1,expires=? WHERE id=1",(expires,))
    db.execute("UPDATE accounts SET expires=max(expires,?) WHERE name='admin' AND enabled=1 AND role='personal' AND identity='service:domainless-owner'",(expires,))
    db.execute("INSERT INTO audit(stamp,actor,action,status) VALUES(?, 'owner','bootstrapResume','ok')",(now,))


def prepare_connector(tunnel, prompt=getpass, timeout=30):
    settings=tunnel.settings()
    if not settings or settings["sha"]!=tunnel.available():
        raise ValueError("Previously verified dedicated cloudflared required; no automatic trust change")
    if settings["resume"] and tunnel.secret.is_file():
        secret=plain(tunnel.secret)
        if secret.stat().st_nlink!=1 or secret.stat().st_size>32768:
            raise ValueError("Invalid saved connector credential")
        value=dpapi(secret.read_bytes(),True).decode()
        if not re.fullmatch(r"[A-Za-z0-9_+/=-]{40,8192}",value):
            raise ValueError("Saved connector credential invalid")
        return False
    token=prompt("Existing dedicated Tunnel token (only if not already saved; no echo): ").strip()
    if not re.fullmatch(r"[A-Za-z0-9_+/=-]{40,8192}",token):
        raise ValueError("Valid dedicated Tunnel token required")
    protected=dpapi(token.encode())
    # Verify edge readiness with the already trusted executable before persisting.
    try:
        tunnel.start(token)
        deadline=time.monotonic()+timeout
        while True:
            status=tunnel.status()
            if status["edge_connected"] and status["process_running"] and not status["error"]:
                break
            if status["error"] or not status["process_running"] or time.monotonic()>=deadline:
                raise ValueError("Connector did not reconnect; existing configuration preserved")
            time.sleep(.25)
    finally:
        tunnel.stop()
    # Both writes are atomic replacements; a partial failure leaves origin resume
    # unchanged. Retry locally with the same credential rather than deleting data.
    tunnel.put(tunnel.secret,protected)
    import json
    tunnel.put(tunnel.config,json.dumps(dict(sha=settings["sha"],resume=True)).encode())
    return True



def ps_literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def ps_encode(command):
    return base64.b64encode(command.encode("utf-16-le")).decode("ascii")


def build_logon_registration(base, instance, gateway, software_root):
    # Current interactive user only, no stored login password or elevation.
    args=["-m","cognitive_os.ship_update","--instance",str(instance),
          "--software-root",str(software_root),"--remote-port","51191",
          "--no-browser","--follow-signed-releases","launch"]
    launch="$ErrorActionPreference='Stop'; $env:COGNITIVE_GATEWAY_PUBLIC_KEY_FILE="+ps_literal(gateway)
    launch+="; Set-Location -LiteralPath "+ps_literal(base)+"; & "+ps_literal(sys.executable)+" "+" ".join(map(ps_literal,args))+"; exit $LASTEXITCODE"
    encoded=ps_encode(launch)
    task_args="-NoProfile -NonInteractive -EncodedCommand "+encoded
    return """
$ErrorActionPreference='Stop'
$name='Cognitive OS Managed Ship'
$user=[Security.Principal.WindowsIdentity]::GetCurrent().Name
$exe=Join-Path $env:SystemRoot 'System32\\WindowsPowerShell\\v1.0\\powershell.exe'
$arg="""+ps_literal(task_args)+"""
$old=Get-ScheduledTask -TaskName $name -TaskPath '\\' -ErrorAction SilentlyContinue
if($old){
  if($old.Actions.Count -ne 1 -or $old.Actions[0].Execute -ne $exe -or $old.Actions[0].Arguments -ne $arg){ throw 'Existing task differs; will not overwrite' }
  if($old.Principal.UserId -ne $user -or $old.Principal.RunLevel -ne 'Limited' -or $old.Triggers.Count -ne 1 -or $old.Triggers[0].UserId -ne $user){ throw 'Existing task policy differs; will not overwrite' }
  Write-Output 'Existing exact logon task retained.'
} else {
  $action=New-ScheduledTaskAction -Execute $exe -Argument $arg
  $trigger=New-ScheduledTaskTrigger -AtLogOn -User $user
  $principal=New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
  $settings=New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable
  Register-ScheduledTask -TaskName $name -TaskPath '\\' -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description 'Cognitive OS owner-approved original instance, signed releases only, after user logon.' | Out-Null
  Write-Output 'Current-user logon task registered.'
}
"""


def register_logon(base, instance, gateway, software_root):
    command=build_logon_registration(base,instance,gateway,software_root)
    subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-EncodedCommand",ps_encode(command)],check=True)


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--instance",required=True,type=Path)
    p.add_argument("--public-key",required=True)
    p.add_argument("--hours",required=True,type=int)
    p.add_argument("--expected-host",required=True)
    p.add_argument("--gateway-key",required=True,type=Path)
    p.add_argument("--software-root",required=True,type=Path)
    p.add_argument("--launch-and-logon",action="store_true")
    a=p.parse_args(argv)
    if os.name!="nt" or not re.fullmatch("[a-f0-9]{64}",a.public_key) or not 1<=a.hours<=8760:
        p.error("Windows, 64-character public key and 1..8760 hours required")
    gateway=plain(a.gateway_key.absolute())
    if not gateway.is_file():p.error("Existing gateway public PEM required")
    os.environ["COGNITIVE_GATEWAY_PUBLIC_KEY_FILE"]=str(gateway)
    root=plain(a.instance.absolute())
    config=plain(root/"instance.toml")
    from check_instance import check_instance
    check_instance(config)
    path=state_database(config,"remote-access.sqlite3")
    if not path.is_file():
        p.error("Existing remote configuration required; will not create an instance")
    store=ReleaseStore(config)
    with supervisor_lease(store):
        if unresolved(config):
            p.error("Running or unresolved tasks: stop and reconcile existing task first")
        public=bytes.fromhex(a.public_key)
        if store.key.exists() and store.public_key()!=public:
            p.error("Existing signing trust differs; no automatic replacement")
        now=int(time.time())
        with closing(sqlite3.connect(path)) as db:
            expected=check_existing(db,now)
            if expected[0]!=a.expected_host:p.error("Existing remote hostname differs; will not change other configuration")
        # Validate the same existing gateway identity with the local PEM.
        AccessVerifier(expected[3],expected[4])
        prepare_connector(Tunnel(path.parent))
        with closing(sqlite3.connect(path)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            enable_settings(db,expected,a.hours,now)
        store.trust(public,True)
        print("Existing owner access, recovery and automatic signed-release trust configured.",flush=True)
    if a.launch_and_logon:
        base=Path(__file__).resolve().parents[1]
        try:register_logon(base,root,gateway,a.software_root.absolute())
        except (OSError,subprocess.CalledProcessError):
            print("Windows logon task not verified; launching now without claiming boot recovery.",flush=True)
        from .ship_update import managed_launch
        return managed_launch(store,root,base,software_root=a.software_root,follow_signed_releases=True)
    return 0


if __name__=="__main__":
    raise SystemExit(main())
