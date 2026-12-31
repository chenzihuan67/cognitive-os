"""Use the actual workbench UI with synthetic lost-deletion receipts.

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
        const original=window.fetch, fx=window.cleanRetryFixture={calls:[],phase:'closed',record:null,unexpected:[]};
        const response=(data,status=200)=>new Response(JSON.stringify(data),{status,headers:{'Content-Type':'application/json'}});
        const state=()=>({paused:true,items:[{id:'a'.repeat(32),name:fx.record.name,pin:fx.record.expected,state:'needs_review',phase:'review',progress:{}}]});
        window.fetch=async(url,options)=>{
          let body;try{body=JSON.parse(options?.body)}catch{return original(url,options)}
          const op=body?.args?.operation;
          if(body.action==='remoteOwner'&&op==='personalModelStatus'){
            const r=await original(url,options),rows=await r.json();
            const cleanup=fx.phase==='closed'?null:{id:'c'.repeat(32),queue_id:'a'.repeat(32),pin:rows[0].expected,phase:fx.phase==='pending'?'requesting':'cleaned',kind:'named'};
            fx.record={...rows[0],installation:fx.phase==='pending'?'incomplete_pending':'closed_unapproved',current:null,cleanup,cleanup_engine:'stopped'};
            return response([fx.record,...rows.slice(1)]);
          }
          if(body.action==='remoteOwner'&&op==='personalModelQueueStatus')return response(state());
          if(body.action==='remoteOwner'&&op==='personalModelDiscardNamed'){
            fx.calls.push(body.args);fx.phase='pending';return response({error:'结果未核实'},500);
          }
          if(body.action==='remoteOwner'&&op==='personalModelDiscardCheck'){
            fx.calls.push(body.args);fx.phase='cleaned';return response({});
          }
          if(body.action==='remoteOwner'&&['personalModelEnqueue','personalModelQueueRecover','personalModelQueueResume','personalModel','personalModelClose','personalModelQueueRetryClean','personalModelDiscardEmptyOrphans'].includes(op))fx.unexpected.push(op);
          return original(url,options);
        };
    }''')
    page.click('#welcomeModels')
    queue=page.locator('.download-queue')
    queue.get_by_text('需要清理或从头下载？',exact=True).click()
    delete=queue.get_by_role('button',name='删除已结束的原型号',exact=True)
    expect(delete).to_be_visible()
    delete.click()
    verify=queue.get_by_role('button',name='核对删除结果',exact=True)
    expect(verify).to_be_visible()
    expect(delete).to_have_count(0)
    verify.click()
    expect(verify).to_have_count(0)
    expect(queue).to_contain_text('原型号清理已核实')
    retry=queue.get_by_role('button',name='确认清理后重新排队',exact=True)
    if not retry.is_visible():queue.get_by_text('需要清理或从头下载？',exact=True).click()
    expect(retry).to_be_visible()
    calls=page.evaluate('window.cleanRetryFixture.calls')
    assert [r['operation'] for r in calls]==['personalModelDiscardNamed','personalModelDiscardCheck']
    assert calls[0]['id']=='a'*32 and calls[1]['id']=='c'*32
    assert all(r['confirmed'] is True for r in calls)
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
    print('MODEL_NAMED_CLEANUP_BROWSER_OK')


if __name__=='__main__':main()
