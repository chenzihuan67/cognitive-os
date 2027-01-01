"""Real browser and SQLite, simulated local engines. Never read a private instance."""
from pathlib import Path
import os
import json
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest.mock import patch
from playwright.sync_api import sync_playwright, expect
from cognitive_os import studio_tools as tools
from cognitive_os.studio_server import Studio, server
from init_instance import initialize


def check_width(page):
    for width in [320,375,768,1024,1440]:
        page.set_viewport_size(dict(width=width,height=900))
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), width


def screenshot(page,name):
    if os.getenv("STUDIO_SHOTS"):
        Path("screens").mkdir(exist_ok=True)
        page.screenshot(path=f"screens/{name}.png",full_page=True)


def test(page,app):
    errors=[]
    page.on("pageerror",lambda error:errors.append(str(error)))
    page.set_default_timeout(8000)
    page.on("dialog",lambda dialog:dialog.accept())
    expect(page.locator("#connection")).to_contain_text("已连接")
    expect(page.locator("#vaultLink")).to_have_attribute("href","http://127.0.0.1:8765/vault")
    expect(page.locator("#labLink")).to_have_attribute("href","http://127.0.0.1:8765/model-lab")
    page.click('[data-view="models"]')
    source=app.root.parent/"候选.safetensors"
    source.write_bytes(b"invalid")
    with patch("cognitive_os.model_assets.pick",return_value=[source]):
        page.click("#assetFiles")
        expect(page.locator("#assetCommit")).to_be_visible()
        page.fill("#assetSource","fixture")
        page.fill("#assetLicense","demo")
        with patch.object(app.assets,"require_space",side_effect=ValueError("fixture full")):
            page.click("#assetCommit")
            retry=page.get_by_role("button",name="重新核对未完成的 1 项")
            expect(retry).to_be_visible()
        retry.click()
        expect(page.locator("#assetSource")).to_have_value("fixture")
        expect(page.locator("#assetLicense")).to_have_value("demo")
        assert not app.assets.page()["items"]
        gate=Event()
        check=app.assets.check
        def slow_disk():
            if app.assets.status().get("phase_bytes")==3:
                gate.wait(15)
            check()
        with patch("cognitive_os.model_assets.CHUNK",3),patch.object(app.assets,"check",slow_disk):
            try:
                page.click("#assetCommit")
                bar=page.get_by_role("progressbar",name="暂存新副本")
                expect(bar).to_have_attribute("value","3")
                expect(bar).to_have_attribute("max","7")
                expect(page.locator("#assetJob")).to_contain_text("3 B / 7 B")
                check_width(page)
            finally:
                gate.set()
        rows=page.locator("#assetRows")
        expect(rows).to_contain_text("结构异常")
        rows.get_by_label("全选本页").check()
        query=page.locator("#assetQuery")
        # Check synchronously before the debounce can run.
        assert query.evaluate("""input => {
            input.value = "safetensorsSafeTensors";
            input.dispatchEvent(new Event("input", {bubbles:true}));
            return !document.querySelector("#assetRows article, #assetRows button, #assetPages button");
        }""")
        expect(rows).to_contain_text("没有匹配项")
        query.fill("候选")
        expect(rows).to_contain_text(source.name)
        expect(rows.get_by_label("全选本页")).not_to_be_checked()
        query.fill("")
        expect(rows).to_contain_text(source.name)
        check_width(page)
        rows.get_by_role("button",name="移入回收站",exact=True).click()
        expect(rows).to_contain_text("尚未登记")
        page.click("#assetTrash")
        rows.get_by_role("button",name="校验并恢复",exact=True).click()
        expect(rows).to_contain_text("回收站为空")
        page.click("#assetTrash")
        expect(rows).to_contain_text(source.name)
        rows.get_by_label("全选本页").check()
        rows.get_by_text("批量移入回收站").click()
        expect(rows).to_contain_text("尚未登记")
        page.click("#assetTrash")
        rows.get_by_role("button",name="永久删除",exact=True).click()
        expect(rows).to_contain_text("回收站为空")
        assert source.read_bytes()==b"invalid"
    page.click('[data-view="studio"]')
    if page.locator("#customProject").get_attribute("open") is None:
        page.locator("#customProject > summary").click()
    page.fill("#title","创意笔记")
    page.click("#create")
    expect(page.locator("#editor")).to_be_visible()
    expect(page.locator('[data-kind="text"]')).to_have_attribute("aria-pressed","true")
    page.fill("#input","保留草稿")
    page.click('[data-kind="report"]')
    expect(page.locator("#input")).to_have_value("")
    page.click("#sample")
    page.click("#queue")
    page.get_by_role("button",name="执行",exact=True).click()
    expect(page.locator("#panel")).to_be_visible()
    expect(page.locator("#preview td").nth(1)).to_have_text("12")
    expect(page.locator("#preview td").nth(2)).to_have_text("1")
    check_width(page)
    page.get_by_text("确认验收并保留").click()
    with page.expect_download() as download:
        page.get_by_text("下载成果").click()
    assert '"missing": 1' in download.value.path().read_text()
    page.click('[data-kind="text"]')
    expect(page.locator("#input")).to_have_value("保留草稿")
    page.click("#newProject")
    if page.locator("#customProject").get_attribute("open") is None:
        page.locator("#customProject > summary").click()
    page.fill("#title","脚本工作室")
    page.click("#create")
    expect(page.locator("#projectName")).to_have_text("脚本工作室")
    expect(page.locator("#input")).to_have_value("")
    page.get_by_role("button",name="创意笔记").click()
    expect(page.locator("#input")).to_have_value("保留草稿")
    page.click("#close")
    expect(page.locator("#status")).to_contain_text("已结项")
    expect(page.locator("#compose")).to_be_hidden()
    page.reload()
    # Reopen the archived project explicitly; normal startup resumes an active one.
    page.get_by_role("button",name="创意笔记").click()
    page.get_by_text("下载成果").wait_for()
    page.get_by_role("button",name="脚本工作室").click()
    pid=app.snapshot()["projects"][0]["id"]
    model=dict(name="qwen3.5:9b",digest="a"*64,bytes=6550825550)
    devices=dict(models=[dict(name="other",digest="b"*64),model],
                 gpu=dict(status="ok",devices=[dict(name="NVIDIA GeForce RTX 3090",memory_total_mib=24576,memory_free_mib=16700)]),
                 loaded={model["name"]:dict(bytes=5800000000,digest=model["digest"])},images=None,ffmpeg=False)
    with patch.object(tools,"describe",return_value=model),patch.object(tools,"preflight"),patch.object(
            tools,"diagnostics",return_value=devices),patch.object(tools,"api",side_effect=TimeoutError):
        tid=app.submit(pid,"c"*32,"text",b"synthetic",model["name"],10240,"source","license",model["digest"])
        try:
            app.run(tid)
        except TimeoutError:
            pass
        page.click("#refresh")
        expect(page.locator("#blocker")).to_be_visible()
        expect(page.locator("#submit")).to_be_disabled()
        app.decide(tid,"stopped","test fixture stopped")
        page.click("#refresh")
        page.get_by_text("恢复为文本草稿").click()
        expect(page.locator("#input")).to_have_value("synthetic")
        page.click("#scan")
        expect(page.locator("#status")).to_contain_text("设备已刷新")
        expect(page.locator("#model")).to_have_value(model["name"])
        expect(page.locator("#source")).to_have_value("source")
        expect(page.locator("#minimum")).to_have_value("10240")
        assert app.snapshot()["tasks"][0]["state"]=="abandoned"
        with patch.object(tools,"resident",return_value=devices["loaded"]), patch.object(tools,"api",return_value=dict(done=True,model=model["name"],done_reason="stop",
                    response="### 分镜草稿\n**夜行** <script>alert(1)</script>")):
            page.click("#submit")
            expect(page.locator("#preview h3")).to_have_text("分镜草稿")
            expect(page.locator("#preview strong")).to_have_text("夜行")
            expect(page.locator("#preview script")).to_have_count(0)
            page.get_by_text("确认验收并保留").click()
            expect(page.locator("#status")).to_contain_text("已保留")
        page.reload()
        expect(page.locator("#model")).to_have_value(model["name"])
        expect(page.locator("#source")).to_have_value("source")
        expect(page.locator("#grant")).not_to_have_attribute("open","")
        page.fill("#input","将这段笔记整理成三组分镜，分别描述场景、光线与镜头运动。")
        check_width(page)
        screenshot(page,"desktop")
        page.set_viewport_size(dict(width=390,height=844))
        screenshot(page,"mobile")
        page.click("#menu")
        page.click('[data-view="models"]')
        page.click('[data-model-tab="runtime"]')
        expect(page.locator("#inventory .modelCard")).to_have_count(2)
        page.click('[data-kind="unload"]')
        expect(page.locator("#model")).to_have_value(model["name"])
        page.set_viewport_size(dict(width=1280,height=900))
        screenshot(page,"models")
        page.click('[data-kind="import"]')
        expect(page.locator("#pin")).to_be_visible()
        check_width(page)
        page.click('[data-view="studio"]')
        page.click('[data-kind="comfy"]')
        expect(page.locator("#renderer")).to_have_value("comfy")
        expect(page.locator("#availability")).to_contain_text("start-image.cmd")
        page.select_option("#renderer","image")
        expect(page.locator("#submit")).to_be_disabled()
        page.click('[data-kind="video"]')
        expect(page.locator("#file")).to_be_visible()
        page.click('[data-kind="text"]')
        expect(page.locator("#input")).to_have_value("将这段笔记整理成三组分镜，分别描述场景、光线与镜头运动。")
        devices["models"][1]=dict(model,digest="d"*64)
        page.click("#scan")
        expect(page.locator("#model")).to_have_value("")
        expect(page.locator("#source")).to_have_value("")
        page.click('[data-view="tasks"]')
        page.fill("#search","unknown-query")
        expect(page.locator("#tasks")).to_contain_text("没有匹配")
        page.click('[data-view="library"]')
        expect(page.locator("#tasks article")).to_have_count(1)
    # A value beyond Number.MAX_SAFE_INTEGER must stay exact in the table.
    page.click('[data-view="studio"]')
    page.click('[data-kind="report"]')
    page.fill("#input","id,amount\n001,9007199254740993")
    page.click("#submit")
    expect(page.locator("#preview td").nth(1)).to_have_text("9007199254740993")
    page.keyboard.press("Escape")
    expect(page.locator("#panel")).not_to_be_visible()
    page.click('[data-kind="text"]')
    # Explicit refresh must sample again if an older, in-flight request started first.
    page.evaluate("""() => {
        const base = window.fetch;
        let n = 0;
        window.fetch = async (url, options) => {
          if(JSON.parse(options.body).action !== 'diagnostics')return base(url,options);
          const first = ++n === 1;
          if(first) await new Promise(resolve=>setTimeout(resolve,250));
          return new Response(JSON.stringify({models:first?[]:[{name:'fresh',digest:'a'.repeat(64)}]}));
        };
    }""")
    page.evaluate("() => Promise.all([scan(false,false),scan(true)])")
    expect(page.locator("#model")).to_contain_text("fresh")
    assert not errors,errors
    print("PASS: studio UI, explicit consent, drafts, project boundaries, trusted model identity, safe preview, 320–1440px")


def image_library(page,app,url):
    """Browser to actual library and job queue. Native selection and engine probes are fixtures."""
    root=app.root.parent
    engine=root/"engine"
    engine.mkdir()
    inputs=[]
    for name,shapes in [
        ("base", {"model.diffusion_model.input_blocks.0.0.weight":[320,4,3,3],
                  "model.diffusion_model.label_emb.0.0.weight":[1,2816],
                  "model.diffusion_model.test.attn2.to_k.weight":[1,2048],
                  "conditioner.embedders.0.transformer.text_model.x":[1],
                  "conditioner.embedders.1.model.x":[1],"first_stage_model.decoder.x":[1]}),
        ("style",{"lora_te2_test.lora_down.weight":[1,2],"lora_te2_test.lora_up.weight":[2,1]})]:
        import math
        path=root/(name+".safetensors")
        header={}
        offset=0
        for key,shape in shapes.items():
            end=offset+2*math.prod(shape)
            header[key]=dict(dtype="F16",shape=shape,data_offsets=[offset,end])
            offset=end
        raw=json.dumps(header).encode()
        path.write_bytes(len(raw).to_bytes(8,"little")+raw+bytes(offset))
        inputs.append(path)
    errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.on("dialog",lambda d:d.accept())
    page.set_viewport_size(dict(width=1440,height=1000))
    with patch.object(tools.comfy,"BASE",engine),patch.object(tools.comfy,"engine_version",return_value="0.48.0"),patch(
            "cognitive_os.studio_xl.supports"),patch("cognitive_os.model_assets.pick",return_value=inputs),patch.object(
            tools,"diagnostics",side_effect=lambda **kw:dict(models=[],comfy=[],loaded={},ffmpeg=False)):
        page.goto(url)
        expect(page.locator("#connection")).to_contain_text("已连接")
        page.click("#newProject")
        if page.locator("#customProject").get_attribute("open") is None:
            page.locator("#customProject > summary").click()
        page.fill("#title","图像工作流")
        page.click("#create")
        expect(page.locator("#projectName")).to_have_text("图像工作流")
        page.click('[data-view="models"]')
        page.click("#assetFiles")
        expect(page.locator("#assetCommit")).to_be_visible()
        page.fill("#assetSource","fixture")
        page.fill("#assetLicense","test")
        page.click("#assetCommit")
        rows=page.locator("#assetRows")
        for name in ("style","base"):
            item=rows.locator("article").filter(has_text=name+".safetensors")
            item.get_by_text("部署到 ComfyUI",exact=True).click()
            expect(item).to_contain_text("已部署")
        rows.get_by_text("用于创作",exact=True).click()
        expect(page.locator("#xlOptions")).to_be_visible()
        expect(page.locator("#source")).to_have_value("fixture")
        page.select_option("#xlLora",index=1)
        page.fill("#xlStrength","0.65")
        page.fill("#xlNegative","avoid blur")
        page.fill("#input","quiet landscape")
        check_width(page)
        screenshot(page,"sdxl")
        page.click("#queue")
        expect(page.locator("#status")).to_contain_text("已登记")
        row=next(t for t in app.snapshot()["tasks"] if
                 json.loads(t["spec"]).get("model",{}).get("workflow")=="sdxl-v1")
        assert row["state"]=="queued"
        task=json.loads(row["spec"])
        assert task["strength"]==0.65 and task["model"]["lora"]["label"]=="style.safetensors"
        assert not errors,errors
        print("PASS: SDXL and LoRA selection, deployment, draft and authorized queue")


with TemporaryDirectory() as tmp,sync_playwright() as pw:
    app=Studio(initialize(Path(tmp)/"demo"))
    http,url=server(app, companion_port=8765)
    Thread(target=http.serve_forever,daemon=True).start()
    try:
        local_exe=os.getenv("STUDIO_CHROMIUM_EXECUTABLE")
        browser=pw.chromium.launch(**({"executable_path":local_exe} if local_exe else {}))
        page=browser.new_page()
        page.goto(url)
        # No dependency on the runner's own local services or TCP refusal latency.
        with patch.object(tools,"diagnostics",return_value=dict(models=[],images=None,loaded={},ffmpeg=False)):
            test(page,app)
        image_library(browser.new_page(),app,url)
        browser.close()
    finally:
        http.shutdown()
        http.server_close()
