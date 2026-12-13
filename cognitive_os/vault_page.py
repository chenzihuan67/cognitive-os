"""Local copy-only vault UI; no public file-serving or active restoration."""
from html import escape
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs,urlencode
import hashlib
import codecs
from collections import Counter
import re
import sqlite3
from .vault_cli import opened,run,disjoint
from .vault_candidate import key,plain

PAGE=50
PREVIEW=65536

def esc(v):
    return escape(str(v),quote=True)

def link(**fields):
    return '/vault'+('?' + urlencode(fields) if fields else '')

def fields(query):
    if len(query)>4096:raise ValueError('query too long')
    f=parse_qs(query,keep_blank_values=True,strict_parsing=True,max_num_fields=5)
    if set(f)-{'q','batch','offset','entry','category'} or any(len(v)!=1 for v in f.values()):
        raise ValueError('invalid query')
    result={k:v[0] for k,v in f.items()}
    if len(result.get('q',''))>300:raise ValueError('query too long')
    offset=result.get('offset','0')
    if not re.fullmatch('[0-9]{1,7}',offset):raise ValueError('bad offset')
    result['offset']=int(offset)
    if 'batch' in result:key(result['batch'])
    if 'entry' in result and ('batch' not in result or not re.fullmatch('[0-9]{1,8}',result['entry'])):
        raise ValueError('bad entry')
    return result

def shell(body):
    return """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>私人储物间 · Cognitive OS</title>
<style>
*{box-sizing:border-box}body{margin:0;color:#e6eaf1;background:#10141c;font:15px/1.6 system-ui,sans-serif}
main,header{max-width:1180px;margin:auto;padding:20px}header{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
h1{font-size:26px;margin:0}h2{font-size:18px;margin:0 0 12px}p{margin:5px 0;overflow-wrap:anywhere}a{color:#a6d5ff}
section{padding:18px;border:1px solid #344155;border-radius:10px;background:#191f2b;margin:0 0 16px;min-width:0}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}.muted{color:#b7c6d8;font-size:13px}
label{display:block;margin:8px 0 2px}input,button{font:inherit;color:inherit;border:1px solid #52637a;border-radius:6px;background:#10141c;padding:8px}
input:not([type=checkbox]){width:100%;min-width:0}button{cursor:pointer;background:#284a68;margin:10px 0 0}a:focus-visible,input:focus-visible,button:focus-visible{outline:3px solid #99d5ff;outline-offset:2px}
table{width:100%;border-collapse:collapse;font-size:13px}th,td{text-align:left;padding:8px;border-bottom:1px solid #344155;overflow-wrap:anywhere}th{color:#b7c6d8}.scroll{overflow:auto}
pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#10141c;padding:12px;border-radius:6px;max-height:400px;overflow:auto}
.notice{border-left:4px solid #e6b970;padding-left:12px}.nav{display:flex;gap:16px;flex-wrap:wrap}
@media(max-width:760px){.grid{grid-template-columns:1fr}main,header{padding:14px}}
</style></head><body><header><div><p class="muted">COGNITIVE OS / STORAGE</p><h1>私人储物间</h1></div><nav class="nav"><a href="/">控制台</a><a href="/vault">储物间首页</a></nav></header><main>"""+body+"</main></body></html>"

def form(token,action,body,label):
    attr = ' id="intake"' if action=='ingest' else ''
    return ('<form'+attr+' method="post" action="/vault/actions"><input type="hidden" name="token" value="'+esc(token)+'">'
            '<input type="hidden" name="action" value="'+esc(action)+'">'+body+'<button type="submit">'+esc(label)+'</button></form>')

def input_field(name,label,value='',required=True):
    return '<label>'+esc(label)+'<input name="'+esc(name)+'" value="'+esc(value)+'" '+('required' if required else '')+'></label>'

def table(headers,rows):
    return '<div class="scroll"><table><thead><tr>'+''.join('<th scope="col">'+esc(x)+'</th>' for x in headers)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+x+'</td>' for x in r)+'</tr>' for r in rows)+'</tbody></table></div>'

def category(e):
    if e['kind']=='dir':return '文件夹'
    suffix=Path(e['path']).suffix.lower()
    for label,extensions in [('文本','.txt .md .csv .json .log .toml'),('文档','.docx .pdf .xlsx .pptx'),('图片','.png .jpg .jpeg .gif .webp'),('音视频','.wav .mp3 .mp4 .mov .mkv'),('压缩包','.zip .gz .7z .tar')]:
        if suffix in extensions.split():return label
    return '其他文件'

def preview(v,b,e):
    if e['kind']!='file' or type(e.get('size')) is not int or not 0<=e['size']<=8*1024*1024:
        return '<p>支持 8 MiB 以内的 UTF-8 文本，最多显示开头 64 KiB。其他文件不在浏览器中直接打开。</p>'
    d=e.get('sha')
    if not isinstance(d,str) or not re.fullmatch('[0-9a-f]{64}',d):raise ValueError('invalid digest')
    p=plain(v.root/'objects'/b['scope']/d)
    digest=hashlib.sha256()
    decoder=codecs.getincrementaldecoder('utf-8')()
    prefix=''
    error=''
    with p.open('rb') as f:
        remaining=e['size']
        while remaining:
            chunk=f.read(min(remaining,PREVIEW))
            if not chunk:raise ValueError('short object')
            digest.update(chunk)
            remaining-=len(chunk)
            if not error:
                try:
                    part=decoder.decode(chunk,final=not remaining)
                    if remaining+len(chunk)==e['size']:prefix=part
                    if any(ord(c)<32 and c not in '\r\n\t' for c in part):
                        error='此文件包含二进制内容。'
                except UnicodeDecodeError:
                    error='此文件不是 UTF-8 文本。'
        if f.read(1) or digest.hexdigest()!=d:raise ValueError('damaged object')
    if error:return '<p>'+error+'</p>'
    notice='<p>全文摘要一致，仅显示开头 64 KiB。</p>' if e['size']>PREVIEW else ''
    return notice+'<pre>'+esc(prefix)+'</pre>'

def busy(token):
    return shell('<section><h2>正在后台导入</h2><p>导入结束后可返回储物间查看批次。</p>'
                 '<input id="busy-token" type="hidden" value="'+esc(token)+'">'
                 '<p role="status" id="status"></p><progress aria-label="归档进度" id="progress"></progress>'
                 '<p><a href="/vault">刷新储物间</a></p></section><script src="/vault/ui.js" defer></script>')

def render(instance,token,query=''):
    params=fields(query);q=params.get('q','');batch=params.get('batch');offset=params['offset']
    with opened(instance) as v:
        counts=dict(v.c.execute("SELECT CASE WHEN id IN (SELECT id FROM withdrawn) THEN 'withdrawn' ELSE state END,COUNT(*) FROM requests WHERE scope='private' GROUP BY 1"))
        body='<section><p class="notice">研究候选 · 仅使用副本。文件已接收、已校验、独立备份及恢复验收是不同状态。当前不支持正式恢复或物理删除。</p><p>已发布 '+esc(counts.get('published',0))+' · 待完成 '+esc(counts.get('pending',0))+' · 已撤销 '+esc(counts.get('withdrawn',0))+'</p></section>'
        body+='<div class="grid"><section><h2>导入本机资料</h2><p class="muted">输入服务器所在电脑的绝对路径。可以是文件或文件夹。不会移动来源。使用原批次编号重试同一来源。</p>'
        body+=form(token,'ingest',input_field('batch','批次编号（英文、数字、下划线或连字符）')+input_field('source','来源绝对路径')+input_field('previous','前序批次（可选）',required=False),'导入或继续')
        body+='''<div id="drop" style="border:1px dashed #7896bd;padding:12px;margin-top:16px;border-radius:8px">
<label>拖入或选择一个文件（最多 64 MiB）<input type="file" id="pick"></label>
<p id="chosen" class="muted">文件夹和大文件请使用上方路径。拖入后点击后台导入。</p>
<button id="background" type="button">后台导入</button> <button id="check" type="button">查看进度</button>
<p role="status" id="status"></p><progress aria-label="归档进度" id="progress" hidden></progress>
</div><script src="/vault/ui.js" defer></script>'''
        body+='</section><section><h2>整个候选库的备份</h2><p class="muted">包含所有范围的已发布资料及管理记录（含历史元数据），不只是当前搜索结果。仅指定实例和程序目录之外、尚不存在的可信本机目录。回执不代表独立物理介质已验收。</p>'
        body+=form(token,'backup',input_field('destination','备份绝对路径'),'生成并核对备份')+'</section></div>'
        if batch:
            row=v.c.execute("SELECT state,predecessor FROM requests WHERE id=? AND scope='private' AND id NOT IN (SELECT id FROM withdrawn)",(batch,)).fetchone()
            if row is None:raise ValueError('batch unavailable')
            state,previous=row
            body+='<section><h2>批次 '+esc(batch)+'</h2><p>状态：'+esc(state)+' · 前序：'+esc(previous or '无')+'</p>'
            if state=='published':
                m,h=v.manifest(batch)
                body+='<p class="muted">清单及索引一致，未在本次页面读取中校验全部内容。</p>'
                body+=form(token,'verify','<input type="hidden" name="batch" value="'+esc(batch)+'">','校验整个批次')
                rows=[]
                chosen=params.get('category','')
                totals=Counter(category(e) for e in m['entries'])
                if chosen and chosen not in totals:raise ValueError('unknown category')
                body+='<nav class="nav" aria-label="文件分类"><a href="'+esc(link(batch=batch))+'">全部</a>'
                for label,n in sorted(totals.items()):
                    body+='<a href="'+esc(link(batch=batch,category=label))+'">'+label+' ('+str(n)+')</a>'
                body+='</nav>'
                matched=0
                for i,e in enumerate(m['entries']):
                    if chosen and category(e)!=chosen:continue
                    matched+=1
                    if matched<=offset:continue
                    if matched>offset+PAGE:break
                    a=esc(e['path'])
                    if e['kind']=='file':
                        a='<a href="'+esc(link(batch=batch,entry=i,offset=offset,category=chosen))+'">'+a+'</a>'
                    rows.append([a,category(e),esc(e.get('size','—'))])
                body+=table(['相对路径','类型','字节'],rows)
                if offset>=PAGE:body+='<a href="'+esc(link(batch=batch,category=chosen,offset=offset-PAGE))+'">上一页</a> '
                if offset+PAGE<matched:body+='<a href="'+esc(link(batch=batch,category=chosen,offset=offset+PAGE))+'">下一页</a>'
                if 'entry' in params:
                    i=int(params['entry'])
                    if i>=len(m['entries']):raise ValueError('entry unavailable')
                    body+='<h2>文本预览</h2><p>'+esc(m['entries'][i]['path'])+'</p>'+preview(v,m,m['entries'][i])
            else:
                body+='<p>尚未正式发布。请使用相同批次与原来源继续导入。</p>'
            body+='</section>'
        else:
            body+='<section><h2>资料检索</h2><form method="get" action="/vault">'+input_field('q','按相对路径包含文字检索',q,False)+'<button type="submit">搜索</button></form>'
            if q:
                rows=v.c.execute("SELECT o.batch,o.path,o.kind,o.size FROM occurrences o JOIN requests r ON r.id=o.batch WHERE o.scope='private' AND r.scope='private' AND r.state='published' AND r.id NOT IN (SELECT id FROM withdrawn) AND instr(o.path,?)>0 ORDER BY o.id LIMIT ? OFFSET ?",(q,PAGE+1,offset)).fetchall()
                body+=table(['批次','相对路径','类型','字节'],[['<a href="'+esc(link(batch=i))+'">'+esc(i)+'</a>',esc(p),category(dict(kind=k,path=p)),esc(n if n is not None else '—')] for i,p,k,n in rows[:PAGE]])
                if not rows:body+='<p>没有匹配资料。</p>'
            else:
                rows=v.c.execute("SELECT id,state,predecessor FROM requests WHERE scope='private' AND id NOT IN (SELECT id FROM withdrawn) ORDER BY id LIMIT ? OFFSET ?",(PAGE+1,offset)).fetchall()
                body+=table(['批次','状态','前序'],[['<a href="'+esc(link(batch=i))+'">'+esc(i)+'</a>',esc(s),esc(p or '—')] for i,s,p in rows[:PAGE]])
                if not rows:body+='<p>暂无资料。</p>'
            if offset>=PAGE:body+='<a href="'+esc(link(q=q,offset=offset-PAGE))+'">上一页</a> '
            if len(rows)>PAGE:body+='<a href="'+esc(link(q=q,offset=offset+PAGE))+'">下一页</a>'
            body+='</section>'
        return shell(body)

def action(instance,fields):
    op=fields['action']
    expected={'ingest':{'token','action','batch','source','previous'},'backup':{'token','action','destination'},'verify':{'token','action','batch'}}
    if op not in expected or set(fields)!=expected[op]:raise ValueError('invalid vault action')
    args=SimpleNamespace(instance=instance,research_copy=True,vault_operation=op,private_only=True)
    if op in ('ingest','verify'):args.batch=key(fields['batch'])
    if op=='ingest':
        args.source=Path(fields['source'])
        if not args.source.is_absolute():raise ValueError('absolute source required')
        args.previous=key(fields['previous']) if fields['previous'] else None
        if not disjoint(args.source,Path(__file__).resolve().parents[1]) or not disjoint(args.source,instance.resolve().parent):
            raise ValueError('copy source overlaps instance or checkout')
    if op=='backup':
        args.destination=Path(fields['destination'])
        if not args.destination.is_absolute():raise ValueError('absolute destination required')
    result=run(args)
    # Receipt is derived from actual result, never from a caller-provided query string.
    labels={'batch':'批次（batch）','state':'状态（state）','copied_objects':'本次新增内容对象','manifest_sha256':'清单摘要（manifest_sha256）','backup_verified':'备份已验证（backup_verified）','independent_medium_verified':'独立介质已验收（independent_medium_verified）'}
    values={'verified':'本次校验通过','isolated-review-only':'仅供隔离检查'}
    def display(v):
        if isinstance(v,bool):return '是' if v else '否'
        return values.get(v,v) if isinstance(v,str) else v
    extra='<p><a href="'+esc(link(batch=args.batch))+'">查看本次批次</a></p>' if op in ('ingest','verify') else ''
    return shell('<section><h2>本次操作回执</h2><p class="muted">仅表示本次操作已通过相应校验。不代表可删除来源。</p>'+table(['项目','结果'],[[esc(labels.get(k,k)),esc(display(v))] for k,v in result.items()])+extra+'<p><a href="/vault">返回储物间</a></p></section>')
