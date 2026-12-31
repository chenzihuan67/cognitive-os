"""Real browser checks for background queue interaction using synthetic queue receipts.

The full local UI and its original catalog/status APIs are live. Only the queue
receipt and cancellation response are fixtures; no actual model pull or grant.
"""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from playwright.sync_api import sync_playwright, expect
from cognitive_os.ship import workspaces


def check(page,url):
    errors=[]
    page.on('pageerror',lambda error:errors.append(str(error)))
    page.goto(url)
    expect(page.locator('#connection')).to_contain_text('本机已连接')
    page.evaluate('''() => {
      const now=Math.floor(Date.now()/1000), original=window.fetch;
      const items=[{id:'a'.repeat(32),name:'historical-fixture',state:'failed',phase:'not_started',updated:now,progress:{}},
        {id:'b'.repeat(32),name:'running-fixture',state:'running',phase:'downloading',updated:now,progress:{completed:20,total:100,last_progress:now}},
        {id:'c'.repeat(32),name:'waiting-fixture',state:'queued',phase:'queued',updated:now,progress:{}}];
      const fx=window.queueFixture={items,cancelCalls:0,reads:0,blockNext:false,pending:null,mutations:[]};
      const respond=data=>new Response(JSON.stringify(data),{status:200,headers:{'Content-Type':'application/json'}});
      window.fetch=async(url,options)=>{
        let body;try{body=JSON.parse(options?.body)}catch{return original(url,options)}
        const op=body?.args?.operation;
        if(body.action==='remoteOwner'&&op==='personalModelQueueStatus'){
          fx.reads++;const result={paused:false,items:structuredClone(fx.items)};
          if(fx.blockNext){fx.blockNext=false;return await new Promise(resolve=>{fx.pending=()=>resolve(respond(result))})}
          if(fx.readFailure)return new Response('{}',{status:500,headers:{'Content-Type':'application/json'}});
          return respond(result);
        }
        if(body.action==='remoteOwner'&&op==='personalModelQueueCancel'){
          fx.cancelCalls++;fx.items=fx.items.map(i=>i.id===body.args.id?{...i,state:'cancelled',phase:'cancelled'}:i);
          return respond({paused:false,items:fx.items});
        }
        if(body.action==='remoteOwner'&&['personalModelEnqueue','personalModelQueueRecover','personalModelQueueResume','personalModel'].includes(op))fx.mutations.push(op);
        return original(url,options);
      };
    }''')
    page.click('[data-view="models"]')
    queue=page.locator('.download-queue')
    expect(queue).to_contain_text('20.0%')
    history=queue.locator('details')
    history.locator('summary').click()
    expect(history).to_have_attribute('open','')
    expect(history).to_contain_text('historical-fixture')
    cancel=queue.get_by_role('button',name='取消排队',exact=True)
    cancel.focus()
    page.evaluate('window.queueFixture.items[1].progress.completed=60')
    expect(queue).to_contain_text('60.0%',timeout=8000)
    expect(history).to_have_attribute('open','')
    expect(cancel).to_be_focused()
    # No valid byte counts means no bogus progress bar; other controls survive.
    page.evaluate('window.queueFixture.items[1].progress.completed=101')
    expect(queue).to_contain_text('当前阶段未报告字节数',timeout=8000)
    expect(queue.locator('progress')).to_have_count(0)
    expect(history).to_have_attribute('open','')
    expect(cancel).to_be_focused()
    # A delayed old status response must not resurrect the already-cancelled row.
    page.evaluate('window.queueFixture.blockNext=true')
    page.wait_for_function('() => typeof window.queueFixture.pending === "function"')
    cancel.click()
    expect(cancel).to_have_count(0)
    page.evaluate('window.queueFixture.pending()')
    page.wait_for_function('() => window.queueFixture.reads>=5')
    expect(cancel).to_have_count(0)
    expect(history).to_have_attribute('open','')
    expect(history).to_contain_text('waiting-fixture')
    assert page.evaluate('window.queueFixture.cancelCalls')==1
    page.evaluate('window.queueFixture.readFailure=true')
    expect(queue.locator('.queue-read-status')).to_contain_text('上次确认的记录',timeout=8000)
    expect(history).to_have_attribute('open','')
    page.evaluate('window.queueFixture.readFailure=false')
    expect(queue.locator('.queue-read-status')).to_be_hidden(timeout=8000)
    assert page.evaluate('window.queueFixture.mutations')==[]
    assert not errors,errors


def main():
    with TemporaryDirectory() as folder, sync_playwright() as pw:
        with workspaces(Path(folder)/'private',observe_performance=False) as (server,url,_,_):
            thread=Thread(target=server.serve_forever);thread.start()
            try:
                binary=os.getenv('STUDIO_CHROMIUM_EXECUTABLE')
                browser=pw.chromium.launch(**({'executable_path':binary} if binary else {}))
                try:check(browser.new_page(viewport={'width':1280,'height':900}),url)
                finally:browser.close()
            finally:server.shutdown();thread.join()
    print('DOWNLOAD_QUEUE_INTERACTION_BROWSER_OK')


if __name__=='__main__':main()
