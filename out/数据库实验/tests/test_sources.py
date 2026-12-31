"""正式批次、独立模型和命令行覆盖。写入只发生在临时目录。"""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
import console
import model
import prepare
import stage3


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.batch = root/'runs'/'formal'
        self.data = root/'work'
        self.data.mkdir()
        self.start_patch('prepare.DEFAULT_BATCH',self.batch)
        self.start_patch('model.ROOT',root)

    def start_patch(self,target,value):
        p = patch(target,value)
        p.start()
        self.addCleanup(p.stop)

    def make_baseline(self,folder):
        ref = folder/'data/c_top.csv'
        ref.parent.mkdir(parents=True)
        ref.write_bytes(b'user_id,movies\n1,2 3\n')
        digest = hashlib.sha256(ref.read_bytes()).hexdigest()
        (folder/'run.json').write_text(json.dumps({
            'dataset_sha256':prepare.SHA,'outputs':{'data/c_top.csv':digest}}))
        return ref

    def test_pinned_batch_beats_newer_run_and_supports_paired_stage2(self):
        ref = self.make_baseline(self.batch/'baseline')
        self.make_baseline(self.batch.parent/'another').write_bytes(b'bad')
        stage = self.batch/'stage2'
        stage.mkdir()
        digest = hashlib.sha256(ref.read_bytes()).hexdigest()
        (stage/'run.json').write_text(json.dumps({'reference_sha256':digest}))
        for source in (None,self.batch,stage,ref.parent.parent,ref.parent,ref):
            with self.subTest(source=source):
                model.copy_reference(self.data,source,required=True)
                self.assertEqual((self.data/'c_top.csv').read_bytes(),ref.read_bytes())
        (stage/'run.json').write_text(json.dumps({'reference_sha256':'0'*64}))
        self.assertRaisesRegex(ValueError,'不一致',model.copy_reference,self.data,stage)

    def test_source_only_project_requires_choice_when_ambiguous(self):
        ref = self.make_baseline(self.batch.parent/'baseline_one')
        model.copy_reference(self.data,required=True)
        self.assertEqual((self.data/'c_top.csv').read_bytes(),ref.read_bytes())
        self.make_baseline(self.batch.parent/'baseline_two')
        self.assertRaisesRegex(ValueError,'--input',model.copy_reference,self.data,required=True)

    def test_missing_or_changed_reference_does_not_fall_back(self):
        model.copy_reference(self.data)
        self.assertRaises(FileNotFoundError,model.copy_reference,self.data,required=True)
        ref = self.make_baseline(self.batch/'baseline')
        self.assertRaises(FileNotFoundError,model.copy_reference,self.data,self.batch/'absent')
        ref.write_bytes(b'user_id,movies\n1,3 2\n')
        self.assertRaisesRegex(ValueError,'不一致',model.copy_reference,self.data)
        self.assertFalse((self.data/'c_top.csv').exists())

    def test_cli_rejects_missing_input_before_model_or_database(self):
        target = self.data/'out'
        args = ['model.py','--sql','--input',str(self.batch),'--output',str(target)]
        with patch.object(sys,'argv',args),patch('prepare.prepare'), \
                patch('model.baseline') as train,contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as exc:
                model.main()
            self.assertNotEqual(exc.exception.code,0)
            train.assert_not_called()
        self.assertFalse(target.exists())


class ReadOnlyTests(unittest.TestCase):
    def run_menu(self,*options):
        output=io.StringIO()
        with patch.object(sys,'argv',['console.py',*options]), \
                patch('builtins.input',side_effect=['4','9','7','8','0']), \
                contextlib.redirect_stdout(output):
            console.main()
        text=output.getvalue()
        self.assertIn('只读模式',text)
        self.assertIn('四结构计时',text)
        self.assertIn('五模型评估',text)
        self.assertNotIn('已重置评分',text)
        self.assertNotIn('已修改内存副本',text)
        return text

    def test_no_archive_uses_offline_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'folder'/'project'
            with patch.object(prepare,'ROOT',root),patch.object(console,'DATA',root/'data'), \
                    patch('prepare.urlopen',side_effect=AssertionError('不应联网')):
                self.assertIn('ml-100k.zip',self.run_menu())

    def test_explicit_results_only_skips_input_and_database(self):
        with patch('console.load_scores',side_effect=AssertionError('不应读取评分')):
            self.assertIn('ItemCF L=300',self.run_menu('--results-only','--profile','selected'))
        with patch.object(sys,'argv',['console.py','--sql','--results-only']), \
                contextlib.redirect_stderr(io.StringIO()),self.assertRaises(SystemExit):
            console.main()

    def test_console_parameters_follow_selected_split(self):
        for ds,L in [('ua',150),('ub',300)]:
            text = self.run_menu('--results-only','--profile','selected','--dataset',ds,
                                 '--method','ItemCF-IUF')
            self.assertIn(f'当前 ItemCF-IUF L={L}',text)
            self.assertIn(f'交互参数取自 {ds}',text)
            self.assertIn(f'{ds}  *ItemCF-IUF',text)
            self.assertNotIn(('ua' if ds=='ub' else 'ub')+'  *ItemCF-IUF',text)

    def test_prepared_csv_requires_the_original_pair(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(console,'DATA',Path(tmp)/'data'):
            prepare.prepare(Path(tmp),offline=True)
            titles,scores=console.load_scores(False)
            self.assertEqual((len(titles),len(scores)),(1682,100000))
            for name in console.CSV_SHA:
                path=console.DATA/name
                content=path.read_bytes()
                path.write_bytes(content[:-3]+b'X\r\n')
                self.assertRaisesRegex(ValueError,name,console.load_scores,False)
                path.unlink()
                self.assertRaisesRegex(ValueError,name,console.load_scores,False)
                path.write_bytes(content)


class BatchTests(unittest.TestCase):
    def test_explicit_and_default_folders(self):
        batch = prepare.DEFAULT_BATCH
        self.assertTrue((batch/'stage2/selection.json').is_file())
        for source in (None,batch):
            self.assertEqual(prepare.result_source(source),batch/'stage2')
            self.assertEqual(prepare.result_source(source,baseline=True),batch/'baseline')
        self.assertEqual(prepare.result_source(batch/'stage2'),batch/'stage2')

    def test_missing_current_never_chooses_historical(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(prepare,'FIVE_BATCH',Path(tmp)):
            for present in (False,True):
                if present:
                    (Path(tmp)/'stage2').mkdir()
                    (Path(tmp)/'stage2/run.json').write_text('{}')
                with self.assertRaisesRegex(FileNotFoundError,'五模型批次不完整'):
                    prepare.model_source()
                self.assertEqual(prepare.model_source(prepare.DEFAULT_BATCH),prepare.DEFAULT_BATCH/'stage2')
                self.assertEqual(prepare.model_source(baseline=True),prepare.DEFAULT_BATCH/'baseline')

    def test_both_console_menus_use_one_source(self):
        for options,part,timing,metrics in [
                ([], 'stage2','四结构计时','fixed10  当前 ItemCF L=10'),
                (['--profile','baseline'],'baseline','基线计时','基线评估'),
                (['--profile','selected'],'stage2','四结构计时','selected  当前 ItemCF L=300')]:
            output = io.StringIO()
            with self.subTest(args=options),patch.object(sys,'argv',['console.py',*options]), \
                    patch('console.load_scores',return_value=({},{})), \
                    patch('builtins.input',side_effect=['7','8','0']),contextlib.redirect_stdout(output):
                console.main()
                text = output.getvalue()
                self.assertIn(timing,text)
                self.assertIn(metrics,text)
                batch = prepare.FIVE_BATCH if part=='stage2' else prepare.DEFAULT_BATCH
                self.assertEqual(text.count(str(batch/part)),3)
                self.assertNotIn(str(prepare.DEFAULT_BATCH/('baseline' if part=='stage2' else 'stage2')),text)

    def test_stage3_uses_same_source(self):
        with tempfile.TemporaryDirectory() as tmp,patch('stage3.prepare'), \
                patch('interaction.benchmark',return_value={'ok':True}) as bench:
            out = Path(tmp)/'result'
            stage3.run(out,tasks=['console'])
            self.assertEqual(bench.call_args.kwargs['source'],prepare.model_source())
            self.assertEqual(json.loads((out/'run.json').read_bytes())['source'],str(prepare.model_source()))


if __name__=='__main__':
    unittest.main()
