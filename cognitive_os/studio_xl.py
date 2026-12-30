"""Local ComfyUI SDXL adapter. Only generated filenames and a fixed node graph."""
import json
import os
import re
import shutil

from . import studio_comfy as comfy
from .services import port_open
from .vault_candidate import plain, syncdir

ensure = comfy.ensure
WORKFLOW = "sdxl-v1"
FOLDERS = {"xl": "checkpoints", "lora": "loras"}


def classify(data, meta):
    """Conservative single-file candidates. Tensor names alone cannot prove inference."""
    def shape(name):
        return data.get(name, {}).get("shape", [])

    def prefix(name):
        return any(key.startswith(name) for key in data)

    unet = "model.diffusion_model."
    if (shape(unet+"input_blocks.0.0.weight") == [320,4,3,3] and
            shape(unet+"label_emb.0.0.weight")[-1:] == [2816] and
            any(k.startswith(unet) and k.endswith(".attn2.to_k.weight") and
                t["shape"][-1:] == [2048] for k,t in data.items()) and
            prefix("conditioner.embedders.0.transformer.text_model.") and
            prefix("conditioner.embedders.1.model.") and prefix("first_stage_model.decoder.")):
        return "xl"
    family = (meta.get("ss_base_model_version","")+" "+meta.get("modelspec.architecture","")).lower()
    if any(marker in family for marker in ("refiner","flux","sd_v1","sd_v2","sd3","stable-diffusion-v1")):
        return None
    if any(key.startswith("lora_") and key.endswith(".lora_down.weight") and
           key.removesuffix(".lora_down.weight")+".lora_up.weight" in data for key in data):
        if ("sdxl" in family or "stable-diffusion-xl" in family or
                                        prefix("lora_te2_") or prefix("lora_unet_") and
                                        any(k.endswith("attn2_to_k.lora_down.weight") and
                                            t["shape"][-1:] == [2048] for k,t in data.items())):
            return "lora"
    return None


def path_for(ident, sha, role):
    ensure(comfy.BASE is not None, comfy.NO_ROOT)
    ensure(re.fullmatch("[0-9a-f]{32}", ident) and re.fullmatch("[0-9a-f]{64}", sha)
           and role in FOLDERS, "部署记录异常")
    return comfy.BASE/"models"/FOLDERS[role]/f"cos-{ident}-{sha}.safetensors"


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS image_bindings(
        id TEXT PRIMARY KEY, sha TEXT NOT NULL, role TEXT NOT NULL, ready INTEGER NOT NULL)""")


def options(db):
    models, loras = [], []
    if comfy.BASE is None:
        return models,loras
    for r in db.execute("""SELECT a.*, b.role FROM image_bindings b JOIN assets a ON
                        a.id=b.id AND a.sha=b.sha WHERE b.ready=1 AND a.trash=0 ORDER BY a.name,a.id"""):
        path = path_for(r["id"],r["sha"],r["role"])
        try:
            if comfy.identity(path)[2] != r["size"]:
                continue
        except (ValueError,OSError):
            continue
        item = dict(name="cos-"+r["id"], label=r["name"]+" · "+r["sha"][:8],
                    digest=r["sha"], source=r["source"], license=r["license"],
                    workflow=WORKFLOW, bytes=r["size"])
        (models if r["role"]=="xl" else loras).append(item)
    return models,loras


def engine_file(db, name, role, verify=True):
    ensure(isinstance(name,str) and re.fullmatch("cos-[0-9a-f]{32}",name), "模型编号异常")
    row = db.execute("""SELECT a.* FROM image_bindings b JOIN assets a ON a.id=b.id AND a.sha=b.sha
                        WHERE b.id=? AND b.role=? AND b.ready=1 AND a.trash=0""",(name[4:],role)).fetchone()
    ensure(row is not None, "图片模型已移除或部署未完成")
    path = path_for(row["id"],row["sha"],role)
    if verify:
        comfy.verify(path,row["sha"])
    return dict(name=name,file=path.name,digest=row["sha"],source=row["source"],license=row["license"],
                label=row["name"])


def bound(db, model):
    for key,role in (("base","xl"),("lora","lora")):
        if model.get(key):
            ensure(engine_file(db,model[key]["name"],role,False)==model[key],"模型绑定已变化")


def supports(node, field, value):
    schema = comfy.request("/object_info/"+node)
    field_info = schema.get(node,{}).get("input",{}).get("required",{}).get(field)
    choices = field_info[0] if isinstance(field_info,list) and field_info else None
    ensure(isinstance(choices,list) and value in choices,"ComfyUI 未发现所选文件或节点，请刷新图片引擎")


def profile(assets, name, lora=""):
    version = comfy.engine_version()
    ensure(version=="0.48.0","请使用已核对的 ComfyUI 0.48.0")
    with assets.db() as db:
        base = engine_file(db,name,"xl")
        addon = engine_file(db,lora,"lora") if lora else None
    supports("CheckpointLoaderSimple","ckpt_name",base["file"])
    if addon:
        supports("LoraLoader","lora_name",addon["file"])
    return dict(name=name, digest=base["digest"], source=base["source"], license=base["license"],
                engine="ComfyUI", version=version, workflow=WORKFLOW, base=base, lora=addon)


def check_idle(studio):
    ensure(not studio.execute("""SELECT 1 FROM tasks WHERE lane='gpu' AND
              state IN ('running','unknown') LIMIT 1""").fetchone(),"请先核实正在执行或状态未知的任务")


def release(app):
    with app.transaction() as studio:
        check_idle(studio)
        comfy.engine_version()
        comfy.idle()
        comfy.request("/free",dict(unload_models=True,free_memory=True))
    return "已请求 ComfyUI 卸载全部驻留模型。请刷新设备核对显存。"


def deploy(manager, db, row, role):
    from .model_assets import stamp
    ensure(role in FOLDERS and row["format"]=="SafeTensors" and not row["trash"], "此模型无法部署")
    ident, sha = row["id"],row["sha"]
    source = manager.blob(sha)
    target = path_for(ident,sha,role)
    ensure(not db.execute("SELECT 1 FROM image_bindings WHERE id=?",(ident,)).fetchone(),
           "已有部署记录，请先移除部署")
    ensure(not db.execute("SELECT 1 FROM image_bindings WHERE sha=?",(sha,)).fetchone(),
           "相同内容已有部署，请使用已有版本或先移除其部署")
    ensure(comfy.BASE.is_dir(),"请先双击 start-image-local.cmd 初始化独立引擎")
    plain(comfy.BASE)
    for folder in (comfy.BASE/"models",target.parent):
        folder.mkdir(exist_ok=True)
        plain(folder)
    tmp = target.with_suffix(".part")
    ensure(not os.path.lexists(target) and not os.path.lexists(tmp),"目标冲突，未覆盖")
    ensure(shutil.disk_usage(target.parent).free >= row["size"],"引擎磁盘空间不足")
    db.execute("INSERT INTO image_bindings VALUES(?,?,?,0)",(ident,sha,role))
    db.commit()
    manager.job.update(total=row["size"],current=row["name"],bytes=0)
    with tmp.open("xb") as out:
        digest = manager.transfer(source,stamp(source.stat()),out)
        ensure(digest==sha,"托管副本摘要变化")
        out.flush()
        os.fsync(out.fileno())
    manager.check()
    # Same-directory atomic publication, without replacing an existing pathname.
    if os.name=="nt":
        tmp.rename(target)
    else:
        os.link(tmp,target)
        tmp.unlink()
    syncdir(target.parent)
    manager.check()
    comfy.verify(target,sha)
    manager.check()
    db.execute("UPDATE image_bindings SET ready=1 WHERE id=?",(ident,))


def detach(manager, db, row):
    ident = row["id"]
    binding = db.execute("SELECT * FROM image_bindings WHERE id=?",(ident,)).fetchone()
    ensure(binding and binding["sha"]==row["sha"],"没有对应部署记录")
    target = path_for(ident,binding["sha"],binding["role"])
    tmp = target.with_suffix(".part")
    # Hash large cold copies before locking the project database.
    key = None
    if os.path.lexists(target) and not os.path.lexists(tmp):
        key = comfy.identity(target)
        comfy.verify(target,binding["sha"])
    with manager.studio.transaction() as studio:
        check_idle(studio)
        for task in studio.execute("SELECT spec FROM tasks WHERE state='queued' AND lane='gpu'"):
            model = json.loads(task["spec"]).get("model",{})
            ensure(all((model.get(key) or {}).get("name")!="cos-"+ident for key in ("base","lora")),
                   "排队任务仍需要此部署")
        if port_open(comfy.PORT):
            comfy.engine_version()
            comfy.idle()
        if os.path.lexists(tmp):
            ensure(not binding["ready"] and plain(tmp).is_file(),"临时路径异常")
            tmp.unlink()
        if os.path.lexists(target):
            if key is None:
                comfy.verify(target,binding["sha"])
            else:
                ensure(key==comfy.identity(target),"部署文件变化，未删除")
            target.unlink()
            syncdir(target.parent)
        db.execute("DELETE FROM image_bindings WHERE id=?",(ident,))
        db.commit()


def graph(spec,raw):
    model = spec["model"]
    prompts = json.loads(raw)
    def node(kind,**fields):
        return dict(class_type=kind,inputs=fields)
    graph = {"1":node("CheckpointLoaderSimple",ckpt_name=model["base"]["file"])}
    src = "1"
    if model["lora"]:
        strength = spec["strength"]
        graph["2"] = node("LoraLoader",model=["1",0],clip=["1",1],lora_name=model["lora"]["file"],
                          strength_model=strength,strength_clip=strength)
        src = "2"
    graph.update({
        "4":node("CLIPTextEncode",clip=[src,1],text=prompts["positive"]),
        "5":node("CLIPTextEncode",clip=[src,1],text=prompts["negative"]),
        "6":node("EmptyLatentImage",width=1024,height=1024,batch_size=1),
        "8":node("KSampler",model=[src,0],positive=["4",0],negative=["5",0],latent_image=["6",0],
                 seed=spec["seed"],steps=28,cfg=6.0,sampler_name="euler",scheduler="normal",denoise=1.0),
        "9":node("VAEDecode",samples=["8",0],vae=["1",2]),
        "10":node("PreviewImage",images=["9",0]),
    })
    return graph
