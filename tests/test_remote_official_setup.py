"""Bounded official installer, real filesystem and synthetic network/GPU fixtures."""
from contextlib import contextmanager
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock
from zipfile import ZipFile, ZipInfo
from cognitive_os import official_model_setup as setup

def sha(data):return hashlib.sha256(data).hexdigest()

class Response(io.BytesIO):
    status=200
    def __init__(self, data,url,length=None):
        super().__init__(data);self.url=url
        self.headers={'Content-Length':str(len(data) if length is None else length)}
    def geturl(self):return self.url

class OfficialSetupFiles(unittest.TestCase):
    def test_download_requires_origin_size_and_full_sha(self):
        data=b'fixture weight'
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp);progress=[]
            for label,url,source,checksum,cap,code in (
                ('ok',setup.MODEL_URL,setup.MODEL_URL,sha(data),100,None),
                ('bad-redirect',setup.MODEL_URL,'https://example.invalid/weight',sha(data),100,'download_response'),
                ('bad-sha',setup.MODEL_URL,setup.MODEL_URL,'0'*64,100,'download_checksum'),
                ('too-big',setup.MODEL_URL,setup.MODEL_URL,sha(data),1,'download_size')):
                with patch.object(setup,'build_opener') as opener:
                    opener.return_value.open.return_value=Response(data,source)
                    args=(url,checksum,cap,setup.MODEL_HOSTS,base/label,lambda:None,
                          lambda n,t:progress.append((n,t)))
                    if code:
                        with self.assertRaisesRegex(setup.SetupError,code):setup.download(*args)
                    else:
                        setup.download(*args)
                        self.assertEqual((base/label).read_bytes(),data)
                        self.assertEqual(progress[-1],(len(data),len(data)))
            self.assertFalse(setup.allowed_url('https://user@huggingface.co/path',setup.MODEL_HOSTS))
            self.assertFalse(setup.allowed_url('https://huggingface.co:444/path',setup.MODEL_HOSTS))
            self.assertFalse(setup.allowed_url('http://huggingface.co/path',setup.MODEL_HOSTS))
            with self.assertRaisesRegex(setup.SetupError,'unexpected_download_origin'):
                setup.FixedRedirect(setup.MODEL_HOSTS).redirect_request(None,None,302,None,{},'https://other.invalid/x')

    def test_documented_xet_and_regional_cdn_redirects_only(self):
        for host in ('transfer.xethub.hf.co','transfer.xethub-eu.hf.co',
                     'us.aws.cdn.hf.co','ap-southeast-1.aws.cdn.hf.co',
                     'us.gcp.cdn.hf.co','asia-southeast1.us.gcp.cdn.hf.co'):
            with self.subTest(host=host):
                self.assertTrue(setup.allowed_url('https://'+host+'/file',setup.MODEL_HOSTS))
                self.assertFalse(setup.allowed_url('https://'+host+'/file',setup.ENGINE_HOSTS))
        for url in ('https://evil.hf.co/file','https://us.aws.cdn.hf.co.evil.invalid/file',
                    'https://s3.us-east-1.amazonaws.com/file','http://transfer.xethub.hf.co/file',
                    'https://user@us.aws.cdn.hf.co/file'):
            self.assertFalse(setup.allowed_url(url,setup.MODEL_HOSTS))

    def archive(self,entries):
        out=io.BytesIO()
        with ZipFile(out,'w') as z:
            for name,body in entries:z.writestr(name,body)
        out.seek(0);return out

    def test_archive_rejects_traversal_links_conflicts(self):
        for invalid in ('../bad.exe','/outside.exe','C:/outside.exe','lib/a:stream','lib/COM1','lib/a.'):
            with self.subTest(invalid=invalid),ZipFile(self.archive([('ollama.exe',b'ok'),(invalid,b'bad')])) as z:
                with self.assertRaises(setup.SetupError):setup.archive_entries(z)
        # Patch both ZIP headers so even Windows' ZipInfo writer cannot
        # quietly normalize the intentionally invalid fixture before reading.
        raw=self.archive([('ollama.exe',b'ok'),('lib/bad',b'bad')]).getvalue()
        raw=raw.replace(b'lib/bad',b'lib\\bad')
        with ZipFile(io.BytesIO(raw)) as z:
            self.assertEqual(z.infolist()[1].orig_filename,'lib\\bad')
            with self.assertRaises(setup.SetupError):setup.archive_entries(z)
        symlink=ZipInfo('lib/link');symlink.create_system=3;symlink.external_attr=0o120777<<16
        for entries in ([('ollama.exe',b'ok'),(symlink,b'target')],
                        [('ollama.exe',b'ok'),('OLLAMA.EXE',b'bad')],
                        [('ollama.exe',b'ok'),('lib',b'file'),('lib/x',b'bad')],
                        [('not-ollama.exe',b'bad')]):
            with ZipFile(self.archive(entries)) as z:
                with self.assertRaises(setup.SetupError):setup.archive_entries(z)

    def test_atomic_install_and_never_overwrite(self):
        data=self.archive([('ollama.exe',b'official'),('lib/ollama/test.dll',b'fixture')]).getvalue()
        def dl(url,digest,cap,hosts,target,authorized,progress):
            target.write_bytes(data);progress(len(data),len(data))
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            with patch.object(setup,'download',side_effect=dl) as download, \
                 patch.object(setup.shutil,'disk_usage',return_value=Mock(free=100*setup.GIB)):
                dest=root/'Software/Ollama';dest.mkdir(parents=True)
                (dest/'user-file.txt').write_text('keep')
                with self.assertRaisesRegex(setup.SetupError,'engine_path_conflict'):
                    setup.install_engine(root,lambda:None,lambda *a:None)
                self.assertEqual((dest/'user-file.txt').read_text(),'keep');download.assert_not_called()
                (dest/'user-file.txt').unlink()
                self.assertTrue(setup.install_engine(root,lambda:None,lambda *a:None))
                self.assertEqual((dest/'ollama.exe').read_bytes(),b'official')
                self.assertEqual((dest/'lib/ollama/test.dll').read_bytes(),b'fixture')
                self.assertFalse(setup.install_engine(root,lambda:None,lambda *a:None))
                download.assert_called_once()
                self.assertFalse(list((root/'Software').glob('.cos-engine-setup-*')))

    def test_existing_model_requires_weight_and_manifest_checks(self):
        data=b'GGUFfixture';digest=sha(data)
        with tempfile.TemporaryDirectory() as temp,patch.object(setup,'MODEL_SHA',digest):
            root=Path(temp);base=root/'Resources/Models/Ollama'
            manifest=base/'manifests/registry.ollama.ai/library'/setup.MODEL_NAME.split(':')[0]/'latest'
            manifest.parent.mkdir(parents=True);(base/'blobs').mkdir()
            blob=base/'blobs'/('sha256-'+digest);blob.write_bytes(data)
            raw=json.dumps({'layers':[{'mediaType':'application/vnd.ollama.image.model','digest':'sha256:'+digest,'size':len(data)}]}).encode()
            manifest.write_bytes(raw);model=dict(name=setup.MODEL_NAME,digest=sha(raw))
            self.assertEqual(setup.pinned_model(root,model,lambda:None),sha(raw))
            modern=base/'manifests-v2/ollama.com/library'/setup.MODEL_NAME.split(':')[0]/'latest'
            modern.parent.mkdir(parents=True)
            manifest.rename(modern)
            with patch.object(setup.studio_tools,'catalog',return_value=[model]), \
                 patch.object(setup,'download',side_effect=AssertionError('unexpected download')):
                self.assertEqual(setup.import_model(root,lambda:None,lambda *_:None),sha(raw))
            # A conflicting active manifest must never fall back to a valid legacy copy.
            manifest.write_bytes(raw)
            modern.write_bytes(b'{}')
            with self.assertRaises(setup.SetupError):setup.pinned_model(root,model,lambda:None)
            modern.write_bytes(raw)
            blob.write_bytes(b'GGUFtamper!')
            with self.assertRaises(setup.SetupError):setup.pinned_model(root,model,lambda:None)
            with self.assertRaises(setup.SetupError):setup.pinned_model(root,dict(model,digest='0'*64),lambda:None)

    def test_real_receipt_requires_completed_exact_answer_and_gpu(self):
        pin='a'*64
        output=dict(model=setup.MODEL_NAME,done=True,response='12',eval_count=2)
        cases = [({},2048,True), (dict(response='13'),2048,False), ({},0,False),
                 (dict(done_reason='stop',eval_duration=11),2048,True),
                 (dict(done_reason='length'),2048,False), (dict(done_reason=None),2048,False),
                 (dict(response=None),2048,False), (dict(eval_count=True),2048,False),
                 (dict(eval_count=2**53),2048,False), ({},2**53,False),
                 (dict(eval_duration=-1),2048,True)]
        for fields,vram,pass_ in cases:
            with self.subTest(fields=fields,vram=vram), patch.object(setup.studio_tools,'describe',return_value=dict(digest=pin,version='fixture')), \
                 patch.object(setup.studio_tools,'catalog',return_value=[dict(name=setup.MODEL_NAME,digest=pin)]), \
                 patch.object(setup.studio_tools,'resident',side_effect=[{}, {setup.MODEL_NAME:dict(digest=pin,bytes=vram)}, {}]), \
                 patch.object(setup.inventory,'probe_nvidia',return_value=dict(status='ok',devices=[dict(memory_free_mib=8192)])), \
                 patch.object(setup.ollama_adapter,'request_json',side_effect=[dict(output,**fields),{}]) as api:
                if pass_:
                    receipt=setup.inference(pin,lambda:None)
                    self.assertEqual(receipt['gpu_bytes'],vram)
                    self.assertEqual(receipt['done_reason'],fields.get('done_reason'))
                    self.assertEqual(receipt['eval_duration_ns'],11 if fields.get('eval_duration')==11 else None)
                else:
                    with self.assertRaises(setup.SetupError):setup.inference(pin,lambda:None)
                self.assertEqual(api.call_count,2)
                self.assertEqual(api.call_args.args[1],dict(model=setup.MODEL_NAME,keep_alive=0))

    def test_inference_rechecks_authority_before_send_and_version_before_release(self):
        pin = 'a'*64
        name = setup.MODEL_NAME
        model = dict(name=name, digest=pin)
        same = {name: dict(digest=pin, bytes=2048)}
        moved = {name: dict(digest='b'*64, bytes=2048)}
        reply = dict(model=name, done=True, response='12', eval_count=2)
        for change, expected in (('revoked', 0), ('catalog_before', 0), ('catalog_after', 1),
                                 ('replacement', 1), ('shared', 1), ('not_released', 2)):
            first = dict(model, digest='b'*64) if change == 'catalog_before' else model
            second = dict(model, digest='b'*64) if change == 'catalog_after' else model
            live = moved if change == 'replacement' else same
            if change == 'shared':
                live = dict(same, other=dict(digest=pin, bytes=2048))
            def authorize():
                if change == 'revoked' and gpu.called:
                    raise setup.SetupError('withdrawn')
            with self.subTest(change=change), \
                 patch.object(setup.studio_tools, 'describe', return_value=dict(model, version='fixture')), \
                 patch.object(setup.studio_tools, 'catalog', side_effect=[[first], [second], [model]]), \
                 patch.object(setup.studio_tools, 'resident', side_effect=[{}, live] + [same]*10), \
                 patch.object(setup.inventory, 'probe_nvidia', return_value=dict(status='ok', devices=[dict(memory_free_mib=8192)])) as gpu, \
                 patch.object(setup.time, 'sleep'), \
                 patch.object(setup.ollama_adapter, 'request_json', side_effect=[reply, {}]) as api:
                with self.assertRaises(setup.SetupError):
                    setup.inference(pin, authorize)
                self.assertEqual(api.call_count, expected)

    def test_inference_lost_response_or_delayed_release(self):
        name, pin = setup.MODEL_NAME, 'a'*64
        live = {name: dict(digest=pin, bytes=2048)}
        ok = dict(model=name, done=True, response='12', eval_count=2)
        for result, error in ((TimeoutError(), TimeoutError), (dict(ok, done=False), setup.SetupError),
                              (dict(ok, model='different'), setup.SetupError), (ok, None)):
            with self.subTest(result=result), \
                 patch.object(setup.studio_tools, 'describe', return_value=dict(digest=pin, version='fixture')), \
                 patch.object(setup.studio_tools, 'catalog', return_value=[dict(name=name, digest=pin)]), \
                 patch.object(setup.studio_tools, 'resident', side_effect=[{}, live, live, {}]), \
                 patch.object(setup.inventory, 'probe_nvidia', return_value=dict(status='ok', devices=[dict(memory_free_mib=8192)])), \
                 patch.object(setup.time, 'sleep') as sleep, \
                 patch.object(setup.ollama_adapter, 'request_json', side_effect=[result, {}]) as api:
                if error:
                    with self.assertRaises(error):
                        setup.inference(pin, lambda: None)
                    self.assertEqual(api.call_count, 1)
                else:
                    self.assertEqual(setup.inference(pin, lambda: None)['answer'], '12')
                    sleep.assert_called_once_with(0.1)
                    self.assertEqual(api.call_count, 2)
