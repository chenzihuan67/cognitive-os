"""Actual TLS edge, real role/session/task ledger; synthetic local engine."""
import os,json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from playwright.sync_api import sync_playwright,expect
from tests_browser.remote_smoke import edge,RemoteTests,PASSWORD,drop_reply
from cognitive_os import studio_tools as tools

def main():
    test=RemoteTests()
    try:
        test.setUp()
        access=test.studio.remote_access
        model=dict(name="fixture:latest",digest="7"*64,bytes=1000000000)
        devices=dict(models=[model],gpu=dict(status="ok",devices=[dict(name="GPU-TEST",memory_total_mib=24576,memory_free_mib=16700)]),loaded={},images=None,comfy=None,loras=None,ffmpeg=False)
        with access.db() as db:
            db.execute('UPDATE settings SET models=?',(json.dumps({'personal':{model['name']:model['digest']},'test':{}}),))
        prompts=[]
        def execute(spec,raw,**kwargs):
            prompts.append(raw.decode())
            return ('远程合成回答 '+str(len(prompts))).encode()
        with TemporaryDirectory() as folder,sync_playwright() as pw:
            http,thread=edge(test,Path(folder),'private-owner')
            try:
                with patch.object(access,"pins",return_value={model['name']:model['digest']}),patch.object(tools,"describe",return_value=model),patch.object(tools,"diagnostics",return_value=devices),patch.object(tools,"preflight"),patch.object(tools,"execute",side_effect=execute):
                    browser=pw.chromium.launch(executable_path=os.getenv('STUDIO_CHROMIUM_EXECUTABLE'))
                    context=browser.new_context(ignore_https_errors=True,viewport={'width':1280,'height':900})
                    page=context.new_page()
                    try:
                        page.goto(f'https://127.0.0.1:{http.server_port}/')
                        page.locator('input[name=name]').fill('private-owner');page.locator('input[name=password]').fill(PASSWORD+'p')
                        page.get_by_role('button',name='登录').click();expect(page.locator('#connection')).to_contain_text('私人远程已连接')
                        page.get_by_role('button',name='开始对话 提问、写作、翻译').click()
                        expect(page.locator('#chatMode')).to_be_checked()
                        page.click('#scan');page.select_option('#model',model['name'],timeout=5000)
                        if page.locator('#grant').get_attribute('open') is None:page.locator('#grant summary').click()
                        page.fill('#source','fixture');page.fill('#license','fixture');page.fill('#minimum','10240')
                        page.fill('#input','remote one');page.click('#submit')
                        turns=page.locator('#chatTurns');expect(turns).to_contain_text('远程合成回答 1')
                        page.fill('#input','remote two');page.click('#submit')
                        expect(turns).to_contain_text('远程合成回答 2')
                        assert 'remote one' in prompts[1] and '远程合成回答 1' in prompts[1]
                        # A committed run with a lost response remains the same
                        # task; explicit read-back obtains the reply once.
                        page.fill('#input','remote lost response');drop_reply(page,'run');page.click('#submit')
                        expect(page.locator('#chatCheck')).to_be_visible()
                        page.click('#chatCheck');expect(turns).to_contain_text('远程合成回答 3')
                        assert len(prompts)==3
                        rows=test.api(test.personal,'snapshot')['tasks']
                        assert len(rows)==3 and len({json.loads(t['spec'])['model']['chat_receipts']['thread'] for t in rows})==1
                        assert all(json.loads(t['spec'])['model']['chat_receipts']['role']=='personal' for t in rows)
                        assert not test.api(test.test,'snapshot')['tasks']
                        page.reload();expect(page.locator('#chatMode')).not_to_be_checked()
                        expect(page.locator('#chatTurns')).not_to_contain_text('remote one')
                        anchor=rows[0]['id']
                        page.click('#scan');page.locator('#chatAnchor').select_option(anchor)
                        page.click('#chatResume');expect(turns).to_contain_text('远程合成回答 3')
                        expect(page.locator('#chatNotice')).to_contain_text('尚未发送任何消息')
                        assert len(prompts)==3
                        page.fill('#input','remote after resume');page.click('#submit')
                        expect(turns).to_contain_text('远程合成回答 4')
                        assert 'remote lost response' in prompts[3] and len(prompts)==4
                    finally:context.close();browser.close()
            finally:http.shutdown();thread.join();http.server_close()
    finally:test.doCleanups()
    print('UNIFIED_REMOTE_CHAT_BROWSER_OK')
if __name__=='__main__':main()
