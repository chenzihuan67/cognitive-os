"""Use the actual workbench UI with synthetic closed-install/queue receipts.

No real model downloads, file deletion, engine startup, or grant issuance.
"""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from playwright.sync_api import sync_playwright,expect
from cognitive_os.ship import workspaces


def check(page,url):
    page.on('dialog',lambda d:d.accept())
    page.goto(url)
    expect(page.locator('#connection')).to_contain_text('本机已连接')
    page.evaluate('''() => {
        const original=window.fetch, fx=window.cleanRetryFixture={calls:[],done:false,record:null,unexpected:[]};
        const response=data=>new Response(JSON.stringify(data),{status:200,headers:{'Content-Type':'application/json'}});
        const state=()=>{
          const base={id:'a'.repeat(32),name:fx.record.name,pin:fx.record.expected,state:'needs_review',phase:'review',progress:{}};
          return fx.done?{paused:true,items:[{...base,state:'failed',phase:'clean_retry_replaced'},
            {...base,id:'b'.repeat(32),state:'queued',phase:'waiting_engine',progress:{reason:'external'}}]}:{paused:true,items:[base]};
        };
        window.fetch=async(url,options)=>{
          let body;try{body=JSON.parse(options?.body)}catch{return original(url,options)}
          const op=body?.args?.operation;
          if(body.action==='remoteOwner'&&op==='personalModelStatus'){
            const r=await original(url,options),rows=await r.json();
            fx.record={...rows[0],installation:fx.done?null:'closed_unapproved',current:null};
            return response([fx.record,...rows.slice(1)]);
          }
          if(body.action==='remoteOwner'&&op==='personalModelQueueStatus')return response(state());
          if(body.action==='remoteOwner'&&op==='personalModelQueueRetryClean'){
            fx.calls.push(body.args);fx.done=true;return response(state());
          }
          if(body.action==='remoteOwner'&&['personalModelEnqueue','personalModelQueueRecover','personalModelQueueResume','personalModel','personalModelClose'].includes(op))fx.unexpected.push(op);
          return original(url,options);
        };
    }''')
    page.click('#welcomeModels')
    queue=page.locator('.download-queue')
    queue.get_by_text('需要清理或从头下载？',exact=True).click()
    retry=queue.get_by_role('button',name='确认清理后重新排队',exact=True)
    expect(retry).to_be_visible()
    retry.click()
    expect(queue).to_contain_text('引擎未就绪，暂停等待')
    expect(queue).to_contain_text('本机端口由外部引擎占用')
    expect(retry).to_have_count(0)
    queue.locator('details summary').click()
    expect(queue).to_contain_text('原尝试已保留，新尝试已登记')
    calls=page.evaluate('window.cleanRetryFixture.calls')
    assert len(calls)==1 and calls[0]['id']=='a'*32 and calls[0]['confirmed'] is True
    assert calls[0]['pin']==page.evaluate('window.cleanRetryFixture.record.expected')
    assert page.evaluate('window.cleanRetryFixture.unexpected')==[]
    for width in (390,810,1280):
        page.set_viewport_size({'width':width,'height':900})
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')


def main():
    with TemporaryDirectory() as folder,sync_playwright() as pw:
        with workspaces(Path(folder)/'private',observe_performance=False) as (server,url,_,_):
            thread=Thread(target=server.serve_forever);thread.start()
            try:
                binary=os.getenv('STUDIO_CHROMIUM_EXECUTABLE')
                browser=pw.chromium.launch(**({'executable_path':binary} if binary else {}))
                try:check(browser.new_page(viewport={'width':390,'height':844}),url)
                finally:browser.close()
            finally:server.shutdown();thread.join()
    print('MODEL_CLEAN_RETRY_BROWSER_OK')


if __name__=='__main__':main()
