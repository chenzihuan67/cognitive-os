"""Actual local workbench, actual task ledger, synthetic Ollama responses."""
import os
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch
from playwright.sync_api import sync_playwright, expect
from init_instance import initialize
from cognitive_os import studio_tools as tools
from cognitive_os.studio_server import Studio,server

def main():
    with TemporaryDirectory() as folder,sync_playwright() as pw:
        app=Studio(initialize(Path(folder)/'private'))
        http,url=server(app);thread=Thread(target=http.serve_forever);thread.start()
        model=dict(name="qwen3.5:9b",digest="a"*64,bytes=6550825550)
        devices=dict(models=[model],gpu=dict(status="ok",devices=[dict(name="GPU-TEST",memory_total_mib=24576,memory_free_mib=16700)]),
                     loaded={},images=None,ffmpeg=False)
        prompts=[]
        def generate(endpoint,payload):
            assert endpoint=="/api/generate"
            prompts.append(payload['prompt'])
            return dict(done=True,model=model['name'],done_reason="stop",response=f"合成回答 {len(prompts)}")
        try:
            with patch.object(tools,"describe",return_value=model),patch.object(tools,"preflight"),patch.object(tools,"diagnostics",return_value=devices),patch.object(tools,"resident",return_value={}),patch.object(tools,"api",side_effect=generate):
                binary=os.getenv('STUDIO_CHROMIUM_EXECUTABLE')
                browser=pw.chromium.launch(**({'executable_path':binary} if binary else {}))
                try:
                    page=browser.new_page(viewport={'width':1280,'height':900});errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
                    page.goto(url);expect(page.locator('#connection')).to_contain_text('本机已连接')
                    page.get_by_role('button',name='开始对话 提问、写作、翻译').click()
                    expect(page.locator('#chatMode')).to_be_checked()
                    page.click('#scan');page.select_option('#model',model['name']);expect(page.locator('#model')).to_have_value(model['name'])
                    if page.locator('#grant').get_attribute('open') is None:page.locator('#grant summary').click()
                    page.fill('#source','fixture');page.fill('#license','fixture');page.fill('#minimum','10240')
                    page.fill('#input','first question');page.click('#submit')
                    turns=page.locator('#chatTurns')
                    expect(turns).to_contain_text('合成回答 1')
                    expect(page.locator('#panel')).not_to_be_visible()
                    expect(page.locator('#input')).to_have_value('')
                    page.fill('#input','second question');page.click('#submit')
                    expect(turns).to_contain_text('合成回答 2')
                    if os.getenv('CHAT_SCREENSHOT_DIR'):
                        out=Path(os.environ['CHAT_SCREENSHOT_DIR']);out.mkdir(parents=True,exist_ok=True)
                        page.evaluate('document.fonts.ready')
                        page.screenshot(path=str(out/'desktop.png'),full_page=True)
                    assert len(prompts)==2 and prompts[0]=='first question' and 'first question' in prompts[1] and '合成回答 1' in prompts[1]
                    rows=app.snapshot()['tasks'];raw=[json.loads(t['spec'])['model']['chat_receipts'] for t in rows]
                    assert raw[0]['thread']==raw[1]['thread'] and len(raw[0]['turns'])==1 and raw[1]['turns']==[]
                    turns.get_by_role('button',name='确认验收并保留').first.click()
                    expect(turns).to_contain_text('已保留至成果库')
                    anchor=rows[0]["id"]
                    page.reload();expect(page.locator('#connection')).to_contain_text('本机已连接')
                    expect(page.locator('#chatMode')).not_to_be_checked()
                    page.click('#scan')
                    page.locator('#chatAnchor').select_option(anchor)
                    page.click('#chatResume');expect(turns).to_contain_text('合成回答 2')
                    expect(page.locator('#chatNotice')).to_contain_text('尚未发送任何消息')
                    assert len(prompts)==2
                    page.fill('#input','third after resume');page.click('#submit')
                    expect(turns).to_contain_text('合成回答 3')
                    assert 'first question' in prompts[2] and 'second question' in prompts[2]
                    page.click('#newChatThread');expect(turns).not_to_contain_text('first question')
                    page.fill('#input','fresh question');page.click('#submit')
                    expect(turns).to_contain_text('合成回答 4')
                    assert prompts[3]=='fresh question'
                    for width in (320,390,810,1280):
                        page.set_viewport_size({'width':width,'height':900})
                        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
                    assert not errors,errors
                finally:browser.close()
        finally:http.shutdown();thread.join();http.server_close()
    print('UNIFIED_CHAT_BROWSER_OK')
if __name__=='__main__':main()
