"""Optional CI browser checks, no runtime browser dependency for the application."""
from pathlib import Path
import os
from tempfile import TemporaryDirectory
from threading import Thread
from playwright.sync_api import sync_playwright
from cognitive_os.dashboard import make_server

def main():
    with TemporaryDirectory() as temp:
        root=Path(temp)
        instance=root/'instance'/'instance.toml'
        instance.parent.mkdir()
        instance.write_text('schema_version = 1\n')
        source=root/'source'
        source.mkdir()
        (source/'資料.txt').write_text('<script>alert(1)</script>',encoding='utf-8')
        with make_server(instance,port=0,vault_research_copy=True) as server:
            thread=Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                url=f'http://127.0.0.1:{server.server_port}/vault'
                with sync_playwright() as pw:
                    with pw.chromium.launch(executable_path=os.environ.get('TEST_CHROMIUM')) as browser:
                        for width,height in ((1440,900),(768,1024),(390,844)):
                            p=browser.new_page(viewport={'width':width,'height':height})
                            errors=[]
                            p.on('pageerror',lambda e:errors.append(str(e)))
                            p.goto(url)
                            assert p.get_by_role('heading',name='私人储物间').is_visible()
                            assert p.evaluate('document.documentElement.scrollWidth <= innerWidth')
                            batch=f'fixture-{width}'
                            p.locator('input[name=batch]').fill(batch)
                            p.locator('input[name=source]').fill(str(source))
                            p.get_by_role('button',name='导入或继续').click()
                            p.get_by_role('heading',name='本次操作回执').wait_for()
                            p.get_by_role('link',name='查看本次批次').click()
                            p.get_by_role('link',name='資料.txt').click()
                            assert p.locator('pre').inner_text()=='<script>alert(1)</script>'
                            assert p.evaluate('document.documentElement.scrollWidth <= innerWidth')
                            p.get_by_role('button',name='校验整个批次').click()
                            p.get_by_role('heading',name='本次操作回执').wait_for()
                            p.get_by_role('link',name='返回储物间').click()
                            p.locator('input[name=q]').fill('資料')
                            p.get_by_role('button',name='搜索').click()
                            assert p.get_by_role('link',name=batch,exact=True).is_visible()
                            p.get_by_role('link',name='储物间首页').click()
                            p.locator('input[name=destination]').fill(str(root/f'backup-{width}'))
                            p.get_by_role('button',name='生成并核对备份').click()
                            p.get_by_role('heading',name='本次操作回执').wait_for()
                            assert (root/f'backup-{width}'/'manifest.json').is_file()
                            p.goto(url)
                            p.locator('input[name=batch]').fill(f'drop-{width}')
                            drop=p.evaluate_handle("""() => {
                              const d=new DataTransfer();
                              d.items.add(new File(['<em>fixture</em>'], '拖入.txt',{type:'text/plain'}));
                              return d;
                            }""")
                            p.locator('#drop').dispatch_event('drop',{'dataTransfer':drop})
                            assert p.locator('#chosen').inner_text()=='拖入.txt'
                            p.locator('#background').click()
                            p.locator('#status a').click(timeout=10000)
                            p.get_by_role('link',name='拖入.txt').click()
                            assert p.locator('pre').inner_text()=='<em>fixture</em>'
                            assert p.get_by_role('cell',name='文本',exact=True).is_visible()
                            assert p.evaluate('document.documentElement.scrollWidth <= innerWidth')
                            assert not errors,errors
                            print(f'Chromium {width}x{height}: intake, preview, verification, search, backup, drop, background, category, responsive width PASS',flush=True)
                            p.close()
            finally:server.shutdown();thread.join(5)

if __name__=='__main__':main()
