import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from cognitive_os import studio_comfy as comfy, studio_image_setup, studio_xl as xl
from cognitive_os import instance_archive as archive
from cognitive_os.model_assets import Assets
from cognitive_os.studio_server import dispatch, Studio
from init_instance import initialize
from test_studio import png


def fixture(path, addon=False):
    if addon:
        shapes = {'lora_te2_test.lora_down.weight':[1,2],'lora_te2_test.lora_up.weight':[2,1]}
    else:
        shapes = {'model.diffusion_model.input_blocks.0.0.weight':[320,4,3,3],
                  'model.diffusion_model.label_emb.0.0.weight':[1,2816],
                  'model.diffusion_model.block.attn2.to_k.weight':[1,2048],
                  'conditioner.embedders.0.transformer.text_model.test':[1],
                  'conditioner.embedders.1.model.test':[1],'first_stage_model.decoder.test':[1]}
    data = {}
    offset = 0
    import math
    for key,shape in shapes.items():
        end = offset+2*math.prod(shape)
        data[key] = dict(shape=shape,dtype="F16",data_offsets=[offset,end])
        offset = end
    header = json.dumps(data).encode()
    path.write_bytes(len(header).to_bytes(8,'little')+header+bytes(offset))


class XLTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.enterContext(patch.object(comfy,'BASE',root/'engine'))
        comfy.BASE.mkdir()
        self.app = Studio(initialize(root/'demo'))
        self.pid = self.app.project('images')
        self.a = self.app.assets = Assets(self.app.path.parent,self.app)
        paths = [root/'底模.safetensors',root/'风格.safetensors']
        fixture(paths[0])
        fixture(paths[1],True)
        with patch('cognitive_os.model_assets.pick',return_value=paths):
            token = self.job('files','ready')['token']
        self.job('import',token=token,source="fixture",license="test")
        self.rows = {r['role']:r for r in self.a.page()['items']}
        self.base,self.addon = self.rows['xl'],self.rows['lora']
        self.job('deploy',ident=[r['id'] for r in self.rows.values()])
        self.enterContext(patch.object(xl,'port_open',return_value=False))
        self.enterContext(patch('cognitive_os.studio_tools.inventory.probe_nvidia',
            return_value={'status':'ok','devices':[{'memory_free_mib':20000}]}))

    def job(self, action, expected='done', **kwargs):
        self.a.start(action,**kwargs)
        deadline = time.monotonic()+10
        while self.a.status()['state']=='busy':
            self.assertLess(time.monotonic(),deadline)
            time.sleep(.003)
        j=self.a.status()
        self.assertEqual(j['state'],expected,j)
        return j

    def path(self,role):
        row=self.rows[role]
        return xl.path_for(row['id'],row['sha'],role)

    def submit(self, addon=True, **extra):
        params=dict(name='cos-'+self.base['id'],minimum=12288,source='example',license_note='test',
                    pin=self.base['sha'],negative='avoid blur')
        if addon:
            params.update(lora='cos-'+self.addon['id'],lora_pin=self.addon['sha'],strength=0.65)
        params.update(extra)
        return self.app.submit(self.pid,uuid4().hex,'comfy',b'landscape',**params)

    def test_loopback(self):
        flows=[]
        releases=[]
        uid=str(uuid4())
        files = {role:self.path(role).name for role in self.rows}
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass

            def reply(self,obj,typ='application/json'):
                raw = obj if isinstance(obj,bytes) else json.dumps(obj).encode()
                self.send_response(200)
                self.send_header('Content-Length',str(len(raw)))
                self.send_header('Content-Type',typ)
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                if self.path=='/system_stats':
                    self.reply(dict(system=dict(argv=['--base-directory',str(comfy.BASE),*comfy.FLAGS],
                                                comfyui_version='0.48.0')))
                elif self.path.startswith('/object_info/'):
                    node=self.path.split('/')[-1]
                    role,key=('lora','lora_name') if node=='LoraLoader' else ('xl','ckpt_name')
                    self.reply({node:{'input':{'required':{key:[[files[role]],{}]}}}})
                elif self.path=='/prompt':
                    self.reply(dict(exec_info=dict(queue_remaining=0)))
                elif self.path=='/history/'+uid:
                    image=dict(filename='preview.png',type='temp',subfolder='')
                    self.reply({uid:dict(prompt=[0,uid,flows[-1]],status=dict(completed=True,status_str='success'),
                                         outputs={'10':dict(images=[image])})})
                elif self.path.startswith('/view?'):
                    self.reply(png(1024,1024),'image/png')
                else:
                    self.send_error(404)

            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                if self.path=='/free':
                    releases.append(body)
                    self.reply(b'')
                elif self.path=='/prompt':
                    flows.append(body['prompt'])
                    self.reply(dict(prompt_id=uid,node_errors={}))
                else:
                    self.send_error(404)
        http = ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.addCleanup(http.server_close)
        threading.Thread(target=http.serve_forever,daemon=True).start()
        self.addCleanup(http.shutdown)
        self.enterContext(patch.object(comfy,'PORT',http.server_port))
        with patch('cognitive_os.studio_tools.diagnostics',return_value={'comfy':[]}):
            data=dispatch(self.app,'diagnostics',{})
        self.assertEqual(data['comfy'][0]['digest'],self.base['sha'])
        self.assertEqual(data['loras'][0]['digest'],self.addon['sha'])
        with self.assertRaises(ValueError):
            self.submit(lora_pin='f'*64)
        task=self.submit()
        self.job('detach','failed',ident=self.addon['id'])
        self.job('detach','failed',ident=self.base['id'])
        self.app.run(task)
        flow=flows[0]
        self.assertEqual(flow['1']['inputs']['ckpt_name'],files['xl'])
        self.assertEqual(flow['2']['inputs']['lora_name'],files['lora'])
        self.assertEqual(flow['2']['inputs']['strength_clip'],.65)
        self.assertEqual(flow['4']['inputs'],dict(clip=['2',1],text='landscape'))
        self.assertEqual(flow['5']['inputs']['text'],'avoid blur')
        self.assertEqual(flow['8']['inputs']['model'],['2',0])
        receipt=self.app.snapshot()['tasks'][0]
        self.assertNotIn('avoid blur',receipt['spec'])
        self.assertEqual(receipt['comfy_prompt_id'],uid)
        self.assertEqual(receipt['comfy_workflow_sha256'],
                         hashlib.sha256(json.dumps(flow,sort_keys=True,separators=(',',':')).encode()).hexdigest())
        self.app.run(self.submit(False))
        self.assertNotIn('2',flows[1])
        self.assertEqual(flows[1]['8']['inputs']['model'],['1',0])
        dispatch(self.app,'freeComfy',{})
        self.assertEqual(releases,[dict(unload_models=True,free_memory=True)])
        self.job('detach',ident=[r['id'] for r in self.rows.values()])
        self.assertFalse(self.path('xl').exists())
        self.assertTrue(self.a.blob(self.base['sha']).exists())
        self.assertEqual(self.app.result(task,preview=True)[0],'png')
        # Historical receipts do not require a live deployment.
        package=self.app.root.parent/"detached"
        anchor=archive.build(self.app.root,package)
        self.assertEqual(archive.preflight(package,anchor)[1]["model_assets"]["copies"],2)

    def test_cold_backup_checks_queued_lora_without_contacting_engine(self):
        with patch.object(comfy,'engine_version',return_value='0.48.0'),patch.object(xl,'supports'):
            self.submit()
        with patch.object(xl,'path_for',side_effect=AssertionError), \
                patch.object(comfy,'request',side_effect=AssertionError):
            package=self.app.root.parent/"cold"
            anchor=archive.build(self.app.root,package)
            self.assertFalse(archive.preflight(package,anchor)[1]["model_assets"]["execution_authority"])
            with self.a.db() as db:db.execute("UPDATE image_bindings SET ready=0 WHERE role='lora'")
            package=self.app.root.parent/"lost-binding"
            anchor=archive.build(self.app.root,package)
            with self.assertRaisesRegex(archive.StudioUnavailable,"model_reference_changed"):
                archive.preflight(package,anchor)

    def test_cold_backup_incomplete_image_binding_can_be_preserved_without_queued_task(self):
        with self.a.db() as db:db.execute("UPDATE image_bindings SET ready=0 WHERE role='xl'")
        package=self.app.root.parent/"incomplete"
        anchor=archive.build(self.app.root,package)
        self.assertEqual(archive.preflight(package,anchor)[1]["model_assets"]["references"],2)
        with self.a.db() as db:db.execute("UPDATE image_bindings SET sha=? WHERE role='xl'",("1"*64,))
        package=self.app.root.parent/"mismatched"
        anchor=archive.build(self.app.root,package)
        with self.assertRaisesRegex(archive.StudioUnavailable,"invalid_model_index"):
            archive.preflight(package,anchor)

    def test_guard_and_reopen(self):
        self.job('trash','failed',ident=self.base['id'])
        self.a=self.app.assets=Assets(self.app.path.parent,self.app)
        with self.a.db() as db:
            self.assertEqual(len(xl.options(db)[0]),1)
        self.job('detach',ident=self.base['id'])
        self.job('trash',ident=self.base['id'])
        self.job('restore',ident=self.base['id'])
        self.job('deploy',ident=self.base['id'])
        self.assertTrue(self.path('xl').is_file())

    def test_tamper(self):
        self.path('xl').write_bytes(b'other')
        with patch.object(comfy,'engine_version',return_value='0.48.0'), self.assertRaises(ValueError):
            self.submit()
        self.job('detach','failed',ident=self.base['id'])
        self.assertEqual(self.path('xl').read_bytes(),b'other')

    def test_conflict(self):
        self.job('detach',ident=self.addon['id'])
        self.path('lora').write_bytes(b'owner')
        self.job('deploy','failed',ident=self.addon['id'])
        self.assertEqual(self.path('lora').read_bytes(),b'owner')

    def test_refuse_missing_or_wrong_node(self):
        with patch.object(comfy,'engine_version',return_value='0.48.0'), patch.object(comfy,'request',return_value={}):
            with self.assertRaisesRegex(ValueError,'节点'):
                self.submit()

    def test_release_busy(self):
        with patch.object(comfy,'engine_version'),patch.object(comfy,'request',return_value={
                "exec_info":{"queue_remaining":1}}) as request:
            with self.assertRaises(ValueError):
                xl.release(self.app)
            request.assert_called_once_with('/prompt')

    def test_invalid_strength(self):
        for value in [True,0,float('nan'),3]:
            with self.assertRaises(ValueError):
                self.submit(strength=value)

    def test_local_install_without_z(self):
        with patch.object(comfy,'ROOT',comfy.BASE.parent),patch.object(studio_image_setup,'HOME',comfy.BASE), \
                patch.object(studio_image_setup,'ENGINE',comfy.BASE/'ComfyUI_windows_portable'), \
                patch.object(studio_image_setup,'CACHE',comfy.BASE/'downloads'), \
                patch.object(studio_image_setup,'fetch') as fetch:
            studio_image_setup.install(True)
            fetch.assert_not_called()

    def test_wrong_family(self):
        self.assertIsNone(xl.classify({'lora_unet_x.lora_down.weight':{'shape':[1,768]},
                                       'lora_unet_x.lora_up.weight':{}},{'ss_base_model_version':'sd_v1'}))
        self.assertIsNone(xl.classify({'conditioner.embedders.1.model.test':{}},{}))

    def test_incomplete_copy_recovery(self):
        self.job('detach',ident=self.base['id'])
        with patch.object(self.a,'transfer',side_effect=InterruptedError):
            self.job('deploy','cancelled',ident=self.base['id'])
        self.a=self.app.assets=Assets(self.app.path.parent,self.app)
        self.assertTrue(self.path('xl').with_suffix('.part').exists())
        with self.a.db() as db:
            self.assertFalse(xl.options(db)[0])
        self.job('detach',ident=self.base['id'])
        self.assertFalse(self.path('xl').with_suffix('.part').exists())
        self.job('deploy',ident=self.base['id'])

    def test_duplicate_deployment(self):
        other=self.app.root.parent/'alias.safetensors'
        fixture(other)
        with patch('cognitive_os.model_assets.pick',return_value=[other]):
            token=self.job('files','ready')['token']
        self.job('import',token=token)
        alias=self.a.page(query='alias')['items'][0]
        self.job('deploy','failed',ident=alias['id'])
        self.assertEqual(alias['refs'],2)
        self.assertEqual(len(list(self.path('xl').parent.glob('*.safetensors'))),1)

    def test_engine_boundary(self):
        for flag in ['--models-directory','--extra-model-paths-config','--whitelist-custom-nodes']:
            args=['--base-directory',str(comfy.BASE),*comfy.FLAGS,flag,'elsewhere']
            with patch.object(comfy,'request',return_value={'system':{'argv':args,'comfyui_version':'0.48.0'}}):
                with self.assertRaises(ValueError):
                    comfy.engine_version()

    def test_refuse_running_release(self):
        with self.app.transaction() as db:
            db.execute("INSERT INTO tasks(id,fingerprint,spec,lane,state,created) VALUES('x','x','{}','gpu','unknown','')")
        with patch.object(comfy,'request') as req:
            with self.assertRaises(ValueError):
                xl.release(self.app)
            self.job('detach','failed',ident=self.base['id'])
            req.assert_not_called()

    def test_missing_engine_directory(self):
        self.job('detach',ident=self.base['id'])
        with patch.object(comfy,'BASE',comfy.BASE/'missing'):
            job=self.job('deploy','failed',ident=self.base['id'])
            self.assertIn('start-image-local.cmd',job['errors'][0])

    def test_excludes_known_other_families(self):
        data={'lora_te2_test.lora_down.weight':{},'lora_te2_test.lora_up.weight':{}}
        for family in ('flux','sd3','sdxl_refiner','sd_v1'):
            self.assertIsNone(xl.classify(data,{'ss_base_model_version':family}))
