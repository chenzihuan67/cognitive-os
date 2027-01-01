"""Real Playwright client against local TLS edge fixture and live Ship origin.

The edge fixture injects a genuinely signed synthetic Access JWT. This does not
claim a real Cloudflare tunnel, a private host or GPU acceptance.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import ipaddress
import json
import time
import os
from pathlib import Path
import ssl
import sys
from threading import Thread
from tempfile import TemporaryDirectory
from unittest.mock import patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from playwright.sync_api import sync_playwright,expect

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tests'))
from test_remote_access import RemoteTests,HOST,PASSWORD,TEAM,AUD


class CheckedEdge(ThreadingHTTPServer):
    # Join all proxy workers before checking their results. A green browser
    # assertion must not hide a lost response in a background worker.
    daemon_threads = False

    def __init__(self, *args):
        self.failures = []
        super().__init__(*args)

    def handle_error(self, request, client_address):
        self.failures.append(type(sys.exc_info()[1]).__name__)
        super().handle_error(request, client_address)

    def verify(self):
        if self.failures:
            raise AssertionError(("TLS fixture worker failures", self.failures))


def edge(test,root,identity='company-test',*,delayed=False):
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'localhost')]);now=datetime.now(timezone.utc)
    cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=1))
          .not_valid_after(now+timedelta(hours=1))
          .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]),critical=False)
          .sign(key,hashes.SHA256()))
    crt=root/'edge.pem';pem=root/'key.pem'
    crt.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    pem.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def proxy(self):
            header={k:v for k,v in self.headers.items() if k.lower() not in
                    ('host','origin','connection','cf-access-jwt-assertion','accept-encoding')}
            header['Host']=HOST;header['Cf-Access-Jwt-Assertion']=test.tokens[identity]
            if self.headers.get('Origin')==f'https://127.0.0.1:{self.server.server_port}':header['Origin']='https://'+HOST
            body=self.rfile.read(int(self.headers.get('Content-Length','0')))
            conn=HTTPConnection('127.0.0.1',test.remote_port,timeout=30)
            try:
                conn.request(self.command,self.path,body or None,header)
                response=conn.getresponse()
                if (delayed and self.path == "/api" and self.command == "POST"
                        and json.loads(body).get("action") == "diagnostics"):
                    time.sleep(0.7)
                self.send_response(response.status)
                for k,v in response.getheaders():
                    if k.lower() not in ('date','server','connection'):self.send_header(k,v)
                self.end_headers()
                while data:=response.read(65536):self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError) as exc:
                # Identify the failed read without emitting request bodies or URLs.
                if self.path == "/api" and self.command == "POST":
                    action = json.loads(body).get("action")
                    if action in ("diagnostics", "snapshot", "updateStatus", "handoffStatus", "assetPage"):
                        exc.add_note("interrupted fixture read: " + action)
                raise
            finally:conn.close()
        do_GET=do_POST=proxy
    http=CheckedEdge(('127.0.0.1',0),Handler)
    tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);tls.load_cert_chain(crt,pem);http.socket=tls.wrap_socket(http.socket,server_side=True)
    t=Thread(target=http.serve_forever);t.start()
    return http,t


def owner_engine_readiness(browser,test,root,delayed):
    root.mkdir()
    http,thread=edge(test,root,'private-owner',delayed=delayed)
    service=dict(installed=True,owned=False,state='stopped',port_busy=False)
    def started():service.update(owned=True,state='starting')
    context=browser.new_context(ignore_https_errors=True,viewport={'width':390,'height':844})
    try:
        with patch.object(test.control.services,'status',return_value=service), \
             patch.object(test.control.runtime,'manual_start',side_effect=started) as start, \
             patch('cognitive_os.studio_tools.catalog',side_effect=ValueError('fixture offline')), \
             patch('cognitive_os.official_model_setup.supported',return_value=True):
            page=context.new_page()
            page.goto(f'https://127.0.0.1:{http.server_port}/')
            page.locator('input[name=name]').fill('private-owner')
            page.locator('input[name=password]').fill(PASSWORD+'p')
            with diagnostic_roundtrip(page):
                page.get_by_role('button',name='登录').click()
            expect(page.locator('#connection')).to_contain_text('私人远程已连接')
            page.click("#menu")
            expect(page.locator("#roomsButton")).to_be_visible()
            page.click("#roomsButton")
            expect(page.locator("#roomPreview")).to_be_visible()
            expect(page.locator("#roomExecute")).to_be_disabled()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.goto(f'https://127.0.0.1:{http.server_port}/remote-chat')
            expect(page.locator('#engineState')).to_contain_text('已安装，尚未启动')
            page.locator('#engineStart').click()
            expect(page.locator('#engineState')).to_contain_text('启动中')
            expect(page.locator('#engineStart')).to_be_hidden()
            expect(page.locator('#engineStart')).to_be_enabled(timeout=30000)
            expect(page.locator('#status')).to_have_text('已更新')
            start.assert_called_once_with()
            page.goto(f'https://127.0.0.1:{http.server_port}/remote-control')
            expect(page.locator('#officialSetup')).to_be_visible()
            expect(page.locator('#setupStatus')).to_contain_text('尚未执行')
            fixture=dict(supported=True,stage='completed',bytes=0,total=0,error='',
                         receipt=dict(answer='12',gpu_bytes=4096))
            with patch.object(test.studio.remote_access.setup,'start',return_value=fixture) as setup_start:
                page.locator('#setupStart').click()
                expect(page.locator('#setupStatus')).to_contain_text('GPU 推理验收通过')
                expect(page.locator('#setupReceipt')).to_contain_text('4096')
                expect(page.locator('#setupStart')).to_be_hidden()
                setup_start.assert_called_once()
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    finally:
        context.close();http.shutdown();thread.join();http.server_close()
    http.verify()


def drop_reply(page,action):
    # Drop a committed response, not the outbound POST. Preserve the TLS
    # proxy, identity check, real session, server and SQLite transactions.
    page.evaluate("""action=>{
      const original=window.fetch;
      window.fetch=async (url,opts)=>{
        const response=await original(url,opts);
        if(url==='/api' && JSON.parse(opts.body).action===action && response.ok){
          window.fetch=original;
          await response.arrayBuffer();
          throw new TypeError('fixture lost response');
        }
        return response;
      };
    }""",action)


def complete_handoff(handoff):
    expect(handoff.locator('#handoffState')).to_contain_text('尚未验收')
    expect(handoff.locator('#status')).to_have_text('资源和任务列表已刷新',timeout=30000)
    handoff.locator('#check').click()
    expect(handoff.locator('#checkResult')).to_contain_text('应用验收通过',timeout=20000)
    expect(handoff.locator('#handoffState')).to_contain_text('会话验收通过')
    # The receipt is visible before the background diagnostics finish.
    expect(handoff.locator('#check')).to_be_enabled(timeout=30000)
    expect(handoff.locator('#checkResult')).not_to_contain_text('状态刷新失败')


@contextmanager
def diagnostic_roundtrip(page):
    # A connection badge only proves the snapshot loaded. Wait for the
    # matching document's diagnostic response before the next navigation.
    def diagnostics(response):
        request = response.request
        return (request.method == "POST" and request.url.endswith("/api")
                and request.post_data_json.get("action") == "diagnostics")
    with page.expect_response(diagnostics, timeout=30000) as probe:
        yield
    response = probe.value
    assert response and response.ok and isinstance(response.json(), dict)


def lost_task_replies(page):
    page.set_viewport_size(dict(width=1280,height=900))
    page.click("#newProject")
    if page.locator("#customProject").get_attribute("open") is None:
        page.locator("#customProject > summary").click()
    page.fill('#title','断线测试')
    page.click('#create')
    page.click('[data-kind="report"]')
    page.click('#sample')
    drop_reply(page,'submit')
    page.click('#submit')
    expect(page.locator('#recovery')).to_contain_text('仍在排队')
    with diagnostic_roundtrip(page):
        page.reload()
    expect(page.locator('#recovery')).to_contain_text('仍在排队')
    before=page.evaluate("remoteTasks.api('snapshot')")['tasks']
    assert len(before)==2 and before[0]['state']=='queued'
    drop_reply(page,'run')
    # The lost run receipt is reconciled before Studio refreshes device state.
    with diagnostic_roundtrip(page):
        page.get_by_role('button',name='执行',exact=True).click()
    expect(page.locator('#recovery')).to_contain_text('等待验收')
    with diagnostic_roundtrip(page):
        page.reload()
    expect(page.locator('#recovery')).to_contain_text('等待验收')
    after=page.evaluate("remoteTasks.api('snapshot')")
    assert len(after['tasks'])==2 and after['tasks'][0]['id']==before[0]['id']
    assert after['tasks'][0]['state']=='review'
    assert sum(e['task']==before[0]['id'] and e['action']=='running' for e in after['events'])==1
    page.locator('#recovery').get_by_role('button',name='已核对，清除此提示',exact=True).click()
    with diagnostic_roundtrip(page):
        page.reload()
    expect(page.locator('#connection')).to_contain_text('远程测试已连接')
    expect(page.locator('#recovery')).to_be_hidden()



def lost_model_upload_reply(page):
    """Real browser + TLS origin: lost final chunk response, no duplicate upload."""
    payload=b'GGUF'+bytes([3])+bytes(30)
    name='resume-fixture.gguf'
    page.get_by_role('button',name='模型中心',exact=True).click()
    expect(page.locator('#remoteAssetPending')).to_contain_text('暂无未完成的上传')
    page.locator('#remoteAssetFile').set_input_files({'name':name,'mimeType':'application/octet-stream','buffer':payload})
    page.locator('#remoteAssetSha').fill(hashlib.sha256(payload).hexdigest())
    page.locator('#remoteAssetSource').fill('synthetic recovery fixture')
    page.locator('#remoteAssetLicense').fill('test fixture')
    drop_reply(page,'assetUploadChunk')
    page.locator('#remoteAssetStart').click()
    expect(page.locator('#remoteAssetPending')).to_contain_text(name)
    expect(page.locator('#remoteAssetPending')).to_contain_text('等待续传')
    with diagnostic_roundtrip(page):
        page.reload()
    expect(page.locator('#connection')).to_contain_text('远程测试已连接')
    page.get_by_role('button',name='模型中心',exact=True).click()
    expect(page.locator('#remoteAssetPending')).to_contain_text(name)
    page.locator('#remoteAssetPending').get_by_role('button',name='校验并登记',exact=True).click()
    expect(page.locator('#remoteAssetPending')).to_contain_text('已校验并登记',timeout=20000)
    expect(page.locator('#assetRows')).to_contain_text(name)
    rows=page.evaluate("remoteTasks.api('assetUploads')")
    assert len([r for r in rows if r['name']==name])==1
    assert next(r for r in rows if r['name']==name)['state']=='done'

def main(*, delayed=False):
    test=RemoteTests()
    try:
        test.setUp()
        with TemporaryDirectory() as temp:
            http,t=edge(test,Path(temp),delayed=delayed)
            try:
                with sync_playwright() as p:
                    browser=p.chromium.launch(executable_path=os.getenv('STUDIO_CHROMIUM_EXECUTABLE'))
                    owner_engine_readiness(browser,test,Path(temp)/'owner-edge',delayed)
                    context=browser.new_context(ignore_https_errors=True,accept_downloads=True,viewport={'width':390,'height':844})
                    page=context.new_page()
                    private_project=test.api(test.personal,'project',{'title':'PRIVATE_OVERVIEW_FIXTURE'})
                    test.report(test.personal,private_project)
                    page.goto(f'https://127.0.0.1:{http.server_port}/')
                    page.locator('input[name=name]').fill('company-test')
                    page.locator('input[name=password]').fill(PASSWORD)
                    with diagnostic_roundtrip(page):
                        page.get_by_role('button',name='登录').click()
                    expect(page.locator('#connection')).to_contain_text('远程测试已连接')
                    assert any(c['secure'] and c['httpOnly'] for c in context.cookies() if c['name']=='__Host-CognitiveRemote')
                    assert not page.locator('#remoteSettings').is_visible()
                    expect(page.locator("#roomsButton")).to_be_hidden()
                    expect(page.locator("#welcomeRooms")).to_be_hidden()
                    page.click("#menu")
                    page.click('[data-view="library"]')
                    expect(page.locator("#workspaceSummary")).to_be_visible()
                    expect(page.locator("#workspaceSummary")).not_to_contain_text("PRIVATE_OVERVIEW_FIXTURE")
                    expect(page.locator("#workspaceTotals")).to_have_text("0已保留")
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    page.goto(f'https://127.0.0.1:{http.server_port}/remote-vault')
                    page.locator('#upload').set_input_files({'name':'fixture.txt','mimeType':'text/plain','buffer':b'public fixture'})
                    page.locator('#send').click()
                    expect(page.locator('#items')).to_contain_text('fixture.txt')
                    with page.expect_download() as download:page.get_by_role('button',name='下载').click()
                    assert Path(download.value.path()).read_bytes()==b'public fixture'
                    fixture=Path(temp)/'大文件.txt'
                    fixture.write_bytes((b'line '*200+b'\n')*9000+'last hit in large file\n'.encode())
                    with page.expect_response(lambda r:'/vault-chunk/' in r.url) as first:
                        page.locator('#upload').set_input_files(fixture)
                        page.locator('#send').click()
                    assert first.value.status==200
                    expect(page.locator('#items')).to_contain_text(fixture.name,timeout=30000)
                    row=page.locator('#items article').filter(has_text=fixture.name)
                    row.locator('input').check()
                    page.locator('#contentQuery').fill('last hit')
                    page.locator('#contentSearch').click()
                    expect(page.locator('#contentResult')).to_contain_text('9001')
                    with page.expect_download() as download:row.get_by_role('button',name='下载').click()
                    assert download.value.suggested_filename==fixture.name
                    assert Path(download.value.path()).read_bytes()==fixture.read_bytes()
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    for route,heading in [('remote-chat','本地 AI 对话'),('remote-lab','多模型实验室'),('remote-control','控制台与资源')]:
                        page.goto(f'https://127.0.0.1:{http.server_port}/{route}')
                        expect(page.locator('#heading')).to_have_text(heading)
                        expect(page.locator('#status')).to_have_text('资源和任务列表已刷新' if route=='remote-control' else '已更新')
                        expect(page.locator('#enginePanel')).to_be_hidden()
                        expect(page.locator('#officialSetup')).to_be_hidden()
                    # A clean receiving browser must authenticate, never inherit the owner's cookie.
                    receiver=browser.new_context(ignore_https_errors=True,viewport={'width':390,'height':844})
                    handoff=receiver.new_page()
                    handoff.goto(f'https://127.0.0.1:{http.server_port}/handoff')
                    expect(handoff.locator('main')).to_contain_text('仅限测试账号')
                    handoff.locator('input[name=name]').fill('company-test')
                    handoff.locator('input[name=password]').fill(PASSWORD)
                    handoff.get_by_role('button',name='登录').click()
                    complete_handoff(handoff)
                    assert handoff.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    expect(page.locator('#handoffState')).to_contain_text('尚未验收')
                    receiver.set_offline(True)
                    handoff.locator('#refresh').click()
                    expect(handoff.locator('#status')).to_contain_text('连接中断')
                    expect(handoff.locator('#handoffState')).to_contain_text('会话验收通过')
                    receiver.set_offline(False)
                    handoff.reload()
                    expect(handoff.locator('#status')).to_have_text('资源和任务列表已刷新',timeout=30000)
                    expect(handoff.locator('#handoffState')).to_contain_text('会话验收通过')
                    assert len(test.api(test.test,'snapshot')['projects'])==1
                    owner=browser.new_page()
                    owner.goto(test.addr.geturl())
                    owner.locator('#remoteSettings').click()
                    expect(owner.locator('#handoff')).to_contain_text('已完成应用验收')
                    expect(owner.get_by_label('测试接手地址')).to_have_value('https://'+HOST+'/handoff')
                    owner.once('dialog',lambda d:d.accept())
                    owner.get_by_role('button',name='暂停全部测试访问').click()
                    expect(owner.get_by_label('测试接手地址')).to_have_count(0)
                    assert handoff.reload().status==401
                    assert page.reload().status==401
                    expect(page.locator('main')).to_contain_text('需要重新登录')
                    test.api(test.personal,'snapshot')
                    test.owner('account',name='company-test',password=PASSWORD,hours=1,role='test',identity='service:fixture.access')
                    page.goto(f'https://127.0.0.1:{http.server_port}/')
                    page.locator('input[name=name]').fill('company-test')
                    page.locator('input[name=password]').fill(PASSWORD)
                    with diagnostic_roundtrip(page):
                        page.get_by_role('button',name='登录').click()
                    expect(page.locator('#connection')).to_contain_text('远程测试已连接')
                    lost_task_replies(page)
                    lost_model_upload_reply(page)
                    page.goto(f'https://127.0.0.1:{http.server_port}/remote-control')
                    expect(page.locator('#handoffState')).to_contain_text('尚未验收')
                    expect(page.locator('#status')).to_have_text('资源和任务列表已刷新',timeout=30000)
                    drop_reply(page,'handoffConfirm')
                    page.locator('#check').click()
                    expect(page.locator('#checkResult')).to_contain_text('已从服务器核对',timeout=20000)
                    expect(page.locator('#check')).to_be_hidden()
                    test.owner('disable-account',name='company-test')
                    assert page.reload().status==401
                    # Exercise the real first-run owner form and browser login with
                    # a synthetic email identity in a separate blank instance.
                    test.close_ship()
                    test.instance=test.root/'new setup'
                    test.open_ship()
                    admin=browser.new_page(viewport={'width':1280,'height':840})
                    admin.goto(test.addr.geturl())
                    admin.locator('#remoteSettings').click()
                    form=admin.locator('#firstHandoff')
                    form.get_by_label('受保护的 HTTPS 地址').fill('https://'+HOST+'/')
                    form.get_by_label('Access 团队名').fill('https://'+TEAM+'.cloudflareaccess.com/')
                    form.get_by_label('Access 应用 AUD').fill(AUD)
                    form.get_by_label('测试身份邮箱').fill('operator@example.invalid')
                    form.get_by_label('独立测试密码').fill(PASSWORD)
                    form.get_by_role('button').click()
                    expect(admin.locator('#preview .error')).to_contain_text('请先核对')
                    assert not test.owner('status')['accounts']
                    form.get_by_role('checkbox').check()
                    form.get_by_role('button').click()
                    expect(admin.get_by_label('测试接手地址')).to_have_value('https://'+HOST+'/handoff')
                    test.remote_port=test.owner('status')['port']
                    test.tokens['company-test']=test.token('personal',sub='test-email',email='operator@example.invalid')
                    handoff.goto(f'https://127.0.0.1:{http.server_port}/handoff')
                    handoff.locator('input[name=name]').fill('handoff')
                    handoff.locator('input[name=password]').fill(PASSWORD)
                    handoff.get_by_role('button',name='登录').click()
                    complete_handoff(handoff)
                    admin.get_by_role('button',name='刷新接手状态').click()
                    expect(admin.locator('#handoff')).to_contain_text('1 / 1')
                    browser.close()
            finally:http.shutdown();t.join();http.server_close()
            http.verify()
    finally:test.doCleanups()
    print('REAL_BROWSER_SYNTHETIC_TLS_REMOTE_SMOKE_OK')


if __name__=='__main__':main()
